"""D785 (P219): Generic RefProjectionSpec registry unifying Ref-First write projections.

Abstracts P175 (extracted_claim), P190 (extracted_spec), P208 (extracted_progress), and
P217 (research_knowledge) under one declarative ``RefProjectionSpec`` contract, and adds
full Ref-First projection coverage for ``rfq_extraction`` writes (``evidence.link.create``
and ``proposal.question.create``).
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.domain.categories.preproject.schemas import ExtractionRowRef
from pdos_next.errors import DomainError


@dataclass(frozen=True)
class RefProjectionSpec:
    """Declarative server-side projection from a verified read/subtask reference to a command."""

    id: str
    operation: str
    ref_key: str
    source_tool: str
    forces_candidate: bool = False
    nested_list_key: str | None = None
    schema_adapter: Callable[[dict], dict] | None = None
    command_projector: Callable[..., dict] | None = None


def _invalid_rfq_ref(message: str, **detail):
    raise DomainError(
        "VALIDATION_FAILED",
        message,
        422,
        detail={"reason_key": "rfq_projection_invalid", **detail},
    )


def _extract_row_ref(raw: Any) -> ExtractionRowRef:
    if isinstance(raw, str):
        from pdos_next.domain.categories.preproject.evidence_schemas import _object_text

        parsed = _object_text(raw)
        if parsed is None:
            _invalid_rfq_ref("extraction_ref 须写成对象 {call_id, row_index}。")
        raw = parsed
    if not isinstance(raw, dict) or type(raw.get("row_index")) is not int:
        _invalid_rfq_ref("extraction_ref 须含 call_id 和从零开始的整数 row_index。")
    return tool_arguments(ExtractionRowRef, raw)


def _verified_pinned_row(session, run, raw_ref: Any) -> tuple[Any, dict, ExtractionRowRef]:
    from .extracted_claim import settled_row

    ref = _extract_row_ref(raw_ref)
    call, row = settled_row(session, run, ref.call_id, ref.row_index)
    artifact_id = row.get("artifact_id")
    revision = row.get("revision")
    locator = row.get("locator")
    if not artifact_id or type(revision) is not int or not locator:
        _invalid_rfq_ref("已结算抽取行缺少原件版本或定位信息。")
    if not any(
        str(pin.get("artifact_id")) == str(artifact_id)
        and pin.get("expected_revision") == revision
        for pin in (run.read_sources or ())
    ):
        _invalid_rfq_ref("抽取行的原件版本不在本次运行的绑定范围。")
    return call, row, ref


def project_evidence_link_from_row(session, run, arguments: dict) -> dict:
    """D785: project compact ``extraction_ref`` into canonical ``EvidenceLinkCreate`` payload."""
    if not isinstance(arguments, dict) or arguments.get("extraction_ref") is None:
        return arguments
    if arguments.get("evidence") is not None:
        _invalid_rfq_ref("传 extraction_ref 时不要再手写 evidence，来源定位由服务器从行补全。")
    _call, row, _ref = _verified_pinned_row(session, run, arguments["extraction_ref"])
    projected = {k: v for k, v in arguments.items() if k != "extraction_ref"}
    projected["evidence"] = {
        "type": "artifact",
        "id": str(row["artifact_id"]),
        "version": row["revision"],
        "locator": str(row["locator"]),
    }
    return projected


def project_question_from_row(session, run, arguments: dict) -> dict:
    """D785: project compact ``extraction_ref`` into canonical ``QuestionCreate`` payload.

    Verifies the settled ``evidence.extract`` row against ``run.read_sources`` and fills
    ``question`` from the verified row's statement/missing gaps when omitted, stripping
    ``extraction_ref`` so stored command digests stay canonical.
    """
    if not isinstance(arguments, dict) or arguments.get("extraction_ref") is None:
        return arguments
    _call, row, _ref = _verified_pinned_row(session, run, arguments["extraction_ref"])
    fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
    projected = {k: v for k, v in arguments.items() if k != "extraction_ref"}
    if not projected.get("question"):
        statement = str(fields.get("statement") or "").strip()
        missing = [str(m).strip() for m in (fields.get("missing") or ()) if str(m).strip()]
        if not statement:
            _invalid_rfq_ref("抽取行缺少 statement，无法自动生成澄清问题。")
        gap = f"（缺：{'、'.join(missing)}）" if missing else ""
        projected["question"] = f"请确认原件 {row['locator']} 要求：{statement}{gap}"
    return projected


def _add_optional_extraction_ref(schema: dict, *, description: str, optional_fields=()) -> dict:
    updated = {**schema, "properties": dict(schema.get("properties", {}))}
    updated["properties"]["extraction_ref"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["call_id", "row_index"],
        "properties": {
            "call_id": {"type": "string", "format": "uuid"},
            "row_index": {"type": "integer", "minimum": 0},
        },
        "description": description,
    }
    if optional_fields and isinstance(schema.get("required"), list):
        updated["required"] = [
            field for field in schema["required"] if field not in set(optional_fields)
        ]
    return updated


class RefProjectionRegistry:
    """Single registry for Ref-First write projections, tool schemas, and candidate routing."""

    def __init__(self, specs: tuple[RefProjectionSpec, ...]):
        by_id: dict[str, RefProjectionSpec] = {}
        by_operation: dict[str, list[RefProjectionSpec]] = {}
        for spec in specs:
            if spec.id in by_id:
                raise ValueError(f"Duplicate ref projection id: {spec.id}")
            by_id[spec.id] = spec
            by_operation.setdefault(spec.operation, []).append(spec)
        self._by_id = by_id
        self._by_operation = {op: tuple(items) for op, items in by_operation.items()}

    @property
    def ids(self) -> frozenset[str]:
        return frozenset(self._by_id)

    def get(self, projection_id: str) -> RefProjectionSpec:
        if projection_id not in self._by_id:
            raise ValueError(f"Unknown ref projection id: {projection_id}")
        return self._by_id[projection_id]

    def for_operation(self, operation: str) -> tuple[RefProjectionSpec, ...]:
        return self._by_operation.get(operation, ())

    def projects_command(self, operation: str) -> bool:
        return any(spec.command_projector is not None for spec in self.for_operation(operation))

    def candidate_argument_keys(self, operation: str) -> frozenset[str]:
        return frozenset(
            spec.ref_key for spec in self.for_operation(operation) if spec.forces_candidate
        )

    def adapt_tool_schema(self, operation: str, raw_schema: dict) -> dict:
        schema = raw_schema
        for spec in self.for_operation(operation):
            if spec.schema_adapter is not None:
                schema = spec.schema_adapter(schema)
        return schema

    def project_arguments(self, session, run, operation: str, arguments: dict) -> dict:
        payload = arguments
        for spec in self.for_operation(operation):
            if spec.command_projector is not None:
                payload = spec.command_projector(session, run, payload)
        return payload


def default_ref_projections() -> RefProjectionRegistry:
    from .extracted_progress import KINDS as PROGRESS_KINDS
    from .extracted_progress import tool_schema as progress_tool_schema
    from .extracted_spec import project_spec_ops
    from .research_knowledge import OPERATION as RESEARCH_OP
    from .research_knowledge import tool_schema as research_tool_schema

    specs: list[RefProjectionSpec] = [
        RefProjectionSpec(
            id="rfq.claim_from_row",
            operation="evidence.claim.record",
            ref_key="extraction_ref",
            source_tool="evidence.extract",
        ),
        RefProjectionSpec(
            id="rfq.spec_from_row",
            operation="proposal.item.patch",
            ref_key="extraction_ref",
            source_tool="evidence.extract",
            nested_list_key="ops",
            command_projector=project_spec_ops,
        ),
        RefProjectionSpec(
            id="rfq.link_from_row",
            operation="evidence.link.create",
            ref_key="extraction_ref",
            source_tool="evidence.extract",
            schema_adapter=lambda raw: _add_optional_extraction_ref(
                raw,
                description=(
                    "D785 Ref-First：传已核对的 evidence.extract 行引用 {call_id, row_index}，"
                    "服务器自动核对原件版本并补全 evidence，省略 evidence。"
                ),
                optional_fields=("evidence",),
            ),
            command_projector=project_evidence_link_from_row,
        ),
        RefProjectionSpec(
            id="rfq.question_from_row",
            operation="proposal.question.create",
            ref_key="extraction_ref",
            source_tool="evidence.extract",
            schema_adapter=lambda raw: _add_optional_extraction_ref(
                raw,
                description=(
                    "D785 Ref-First：可选传已核对的 evidence.extract 行引用 {call_id, row_index}，"
                    "服务器核对原件版本并在省略 question 时按该行与缺项自动生成澄清问题。"
                ),
                optional_fields=("question",),
            ),
            command_projector=project_question_from_row,
        ),
        RefProjectionSpec(
            id="research.knowledge_from_fanout",
            operation=RESEARCH_OP,
            ref_key="research_ref",
            source_tool="research.fanout",
            forces_candidate=True,
            schema_adapter=lambda raw: research_tool_schema(RESEARCH_OP, raw),
        ),
    ]
    for op in sorted(PROGRESS_KINDS):
        specs.append(
            RefProjectionSpec(
                id=f"progress.{op}",
                operation=op,
                ref_key="extraction_ref",
                source_tool="evidence.extract",
                forces_candidate=op in {"supply.commitment.record", "work.external_wait.record"},
                schema_adapter=lambda raw, target=op: progress_tool_schema(target, raw),
            )
        )
    return RefProjectionRegistry(tuple(specs))
