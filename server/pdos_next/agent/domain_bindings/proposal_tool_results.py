"""Business results for the evidence-to-proposal tools, before context pagination."""

from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, TypeAdapter

from pdos_next.core.contracts import Command
from pdos_next.errors import DomainError


class LoadedSkill(BaseModel):
    skill: str
    version: str
    content: str


class SearchHit(BaseModel):
    citation_id: UUID
    source_type: str
    source_id: UUID
    source_revision: StrictInt
    locator: dict


class SearchCoverage(BaseModel):
    status: Literal["current", "partial"]


class SearchResult(BaseModel):
    items: list[SearchHit]
    returned: StrictInt
    coverage: SearchCoverage
    truncated: StrictBool


class EvidenceRow(BaseModel):
    citation_id: UUID
    statement: str
    quote: str
    locator: dict


class ExtractCoverage(BaseModel):
    citation_id: UUID
    complete: StrictBool


class ExtractResult(BaseModel):
    rows: list[EvidenceRow]
    row_count: StrictInt
    partial: StrictBool
    coverage: list[ExtractCoverage]
    failures: list[dict]
    rejected: list[dict]


class ProposalCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["candidate"]
    requires_human: Literal[True]
    write_tier: Literal["T1"]
    event_id: UUID
    command: Command


class PatchReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["committed"]
    id: UUID
    operation: Literal["proposal.item.patch"]
    subject_id: UUID
    subject_revision: StrictInt
    result: dict
    existing_result: Literal[True] | None = None


class RecoveryStep(BaseModel):
    action: str
    hint: str


class FailureDetail(BaseModel):
    code: str
    message: str
    detail: dict
    next_step: RecoveryStep | None = None


class ToolFailure(BaseModel):
    model_config = ConfigDict(extra="forbid")
    error: FailureDetail


SUCCESS = {
    "skill.load": LoadedSkill,
    "assistant.search": SearchResult,
    "assistant.extract": ExtractResult,
    "proposal.create": ProposalCandidate,
    "proposal.item.patch": ProposalCandidate | PatchReceipt,
}


@lru_cache
def output_schema(name):
    model = SUCCESS.get(name)
    return TypeAdapter(model | ToolFailure).json_schema() if model else {"type": "object"}


def checked(name, value):
    """Check a successful result at its owner. Never rewrite the payload or its digest."""
    if name not in SUCCESS:
        return value
    try:
        parsed = _adapter(name).validate_python(value)
        if isinstance(parsed, ProposalCandidate) and parsed.command.operation != name:
            raise ValueError("candidate operation")
        if isinstance(parsed, SearchResult) and parsed.returned != len(parsed.items):
            raise ValueError("search count")
        if isinstance(parsed, ExtractResult) and (
            parsed.row_count != len(parsed.rows)
            or parsed.partial
            != bool(
                parsed.failures
                or parsed.rejected
                or any(not row.complete for row in parsed.coverage)
            )
        ):
            raise ValueError("extract coverage")
    except ValueError:
        raise DomainError(
            "SOURCE_UNAVAILABLE",
            "工具返回内容未通过核对，请检查原调用记录。",
            detail={"reason_key": "tool_result_contract"},
        ) from None
    return value


@lru_cache
def _adapter(name):
    return TypeAdapter(SUCCESS[name])


def attach_actions(output, calls):
    """Report what this turn actually prepared or saved. Adoption is read live via candidates."""
    writes = [call for call in calls if call.get("tier") not in (None, "READ")]
    actions = []
    for call in writes:
        name = call.get("tool")
        if name not in {"proposal.create", "proposal.item.patch"}:
            continue
        value = call["value"]
        if value.get("state") == "candidate" and value.get("event_id"):
            action = {"operation": name, "state": "candidate", "event_id": value["event_id"]}
        elif (
            name == "proposal.item.patch"
            and value.get("operation") == name
            and value.get("id")
            and value.get("state") in (None, "committed")
        ):
            # Old graph histories have the verified receipt ID without the new state field.
            action = {"operation": name, "state": "committed", "receipt_id": value["id"]}
        else:
            action = {"operation": name, "state": "unconfirmed"}
        actions.append(action)
    if not actions and "proposal_actions" not in output.get("result", {}):
        return output
    body = dict(output.get("result", {}))
    body.pop("proposal_actions", None)
    result = {**output, "result": body}
    if not actions:
        return result
    body["proposal_actions"] = actions
    if len(actions) == len(writes) and output["status"] == "completed":
        counts = {
            key: sum(a["state"] == key for a in actions)
            for key in ("candidate", "committed", "unconfirmed")
        }
        notes = []
        if counts["candidate"]:
            notes.append(f"已准备 {counts['candidate']} 项提案候选，等待本人确认。")
        if counts["committed"]:
            notes.append(f"{counts['committed']} 项提案条目修改已有保存回执。")
        if counts["unconfirmed"]:
            notes.append(f"{counts['unconfirmed']} 次提案调用未取得可核对的办理结果。")
            result["status"] = "partial"
            result["unfinished"] = [*output.get("unfinished", []), notes[-1]]
        result["summary"] = "".join(notes)
    return result
