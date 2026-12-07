"""Run-bound analysis of structured, versioned evidence in a local sandbox Activity."""

import json
import os
import subprocess
from functools import partial
from typing import Annotated
from uuid import UUID

from pydantic import StringConstraints

from pdos_next.agent.domain_bindings.execution import check_run_binding
from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError

from .analysis_sandbox import (
    CpkReadings,
    Reading,
    Readings,
    Rows,
    ToleranceDimensions,
    WhatIfItems,
    WhatIfScenarios,
    analyze_sealed,
)
from .extract_sources import seal_for

Unit = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=32)]


class BomSources(StrictModel):
    left_artifact_id: UUID
    right_artifact_id: UUID


class ArtifactSource(StrictModel):
    artifact_id: UUID


class BomFile(StrictModel):
    unit: Unit
    rows: Rows


class ReadingFile(StrictModel):
    unit: Unit
    values: Readings


class CpkFile(StrictModel):
    unit: Unit
    values: CpkReadings
    lsl: Reading
    usl: Reading


class ToleranceFile(StrictModel):
    unit: Unit
    dimensions: ToleranceDimensions
    target_min: Reading | None = None
    target_max: Reading | None = None


class WhatIfFile(StrictModel):
    unit: Unit
    items: WhatIfItems
    scenarios: WhatIfScenarios


SCHEMAS = {
    "analysis.bom.compare": BomSources,
    "analysis.readings.stats": ArtifactSource,
    "analysis.cpk.compute": ArtifactSource,
    "analysis.tolerance.stackup": ArtifactSource,
    "analysis.what_if.simulate": ArtifactSource,
}

FILE_SCHEMAS = {
    "analysis.bom.compare": BomFile,
    "analysis.readings.stats": ReadingFile,
    "analysis.cpk.compute": CpkFile,
    "analysis.tolerance.stackup": ToleranceFile,
    "analysis.what_if.simulate": WhatIfFile,
}


def _fitting_tools(sources):
    """The single-file analysis tools whose material format this one source matches."""
    if len(sources) != 1:
        return []
    try:
        data = json.loads(sources[0].text, object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError):
        return []
    fits = []
    for tool, schema in FILE_SCHEMAS.items():
        if tool == "analysis.bom.compare":
            continue
        try:
            schema.model_validate(data)
        except (ValueError, RecursionError):
            continue
        fits.append(tool)
    return fits


def _unique_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate fields")
    return data


class AnalysisReads:
    def __init__(self, store, commands):
        self.store = store
        self.commands = commands

    def _sources(self, scope, identities):
        if not scope.category_id or scope.isolation != "main":
            raise DomainError("FORBIDDEN_SCOPE", "数据分析须绑定当前品类运行。", 403)
        with self.store.transaction(scope) as (session, run):
            check_run_binding(run, scope, for_write=False)
            pins = {UUID(r["artifact_id"]): r["expected_revision"] for r in run.read_sources}
            ctx = self.commands.context(scope)
            sources = []
            for identity in identities:
                if identity not in pins:
                    raise DomainError("FORBIDDEN_SCOPE", "分析材料超出当前运行的原件范围。", 403)
                sealed, source = seal_for(session, ctx, scope.product_id, identity, pins[identity])
                if source.visibility == "private" and not run.private_context:
                    raise DomainError("FORBIDDEN_SCOPE", "私有材料须在私有运行内分析。", 403)
                if sealed.parse_status != "parsed" or len(sealed.text.encode()) > 512 * 1024:
                    raise DomainError("SOURCE_UNAVAILABLE", "原件未解析或超出单件分析容量。")
                sources.append(sealed)
            return sources

    def _build_job(self, name: str, files: list) -> tuple[str, dict]:
        unit = files[0].unit
        if name == "analysis.bom.compare":
            if files[1].unit != unit:
                raise ValueError("Incompatible units")
            return unit, {"operation": "bom.compare", "left": files[0].rows, "right": files[1].rows}
        if name == "analysis.readings.stats":
            return unit, {"operation": "readings.stats", "values": files[0].values}
        if name == "analysis.cpk.compute":
            f = files[0]
            return unit, {
                "operation": "cpk.compute",
                "values": f.values,
                "lsl": f.lsl,
                "usl": f.usl,
            }
        if name == "analysis.tolerance.stackup":
            f = files[0]
            return unit, {
                "operation": "tolerance.stackup",
                "dimensions": f.dimensions,
                "target_min": f.target_min,
                "target_max": f.target_max,
            }
        if name == "analysis.what_if.simulate":
            f = files[0]
            return unit, {
                "operation": "what_if.simulate",
                "items": f.items,
                "scenarios": f.scenarios,
            }
        raise ValueError(f"Unknown analysis tool: {name}")

    def call(self, scope, arguments, *, name):
        schema_cls = SCHEMAS[name]
        if (
            schema_cls is ArtifactSource
            and not arguments.get("artifact_id")
            and len(getattr(scope, "artifact_ids", ())) == 1
        ):
            arguments = {**arguments, "artifact_id": str(next(iter(scope.artifact_ids)))}
        payload = tool_arguments(schema_cls, arguments)
        bom = isinstance(payload, BomSources)
        identities = (
            (payload.left_artifact_id, payload.right_artifact_id) if bom else (payload.artifact_id,)
        )
        sources = self._sources(scope, identities)
        schema = FILE_SCHEMAS[name]
        try:
            files = [
                schema.model_validate(json.loads(s.text, object_pairs_hook=_unique_keys))
                for s in sources
            ]
            unit, job = self._build_job(name, files)
        except (ValueError, RecursionError):
            # D861: say which analysis the material does fit, if any (12-06 BIZ-12 asked
            # readings stats of a CPK file twice running).
            fits = _fitting_tools(sources) if not bom else []
            hint = (
                "；这份材料符合 " + "、".join(
                    f"kind={tool.replace('analysis.', 'analysis_').replace('.', '_')}"
                    for tool in fits
                ) + " 的格式，改用它"
                if fits else ""
            )
            raise DomainError(
                "VALIDATION_FAILED", f"分析材料须符合定量 JSON 格式且单位一致{hint}。", 422,
                detail={"reason_key": "analysis_material_shape",
                        **({"fits": fits} if fits else {})},
            ) from None
        try:
            value = analyze_sealed(job, image_id=os.getenv("PDOS_ANALYSIS_SANDBOX_IMAGE_ID", ""))
        except (OSError, ValueError, subprocess.SubprocessError):
            raise DomainError("SOURCE_UNAVAILABLE", "本机分析沙箱未能返回可核验的结果。") from None
        if self._sources(scope, identities) != sources:
            raise DomainError("SOURCE_STALE", "分析期间原件已变化。")
        return {
            "unit": unit,
            "sources": [
                {"artifact_id": s.artifact_id, "revision": s.revision, "sha256": s.content_hash}
                for s in sources
            ],
            **value,
        }

    def restore(self, scope, arguments, previous, *, name):
        current = self.call(scope, arguments, name=name)
        if current != previous:
            raise DomainError("SOURCE_STALE", "原件分析结果已变化。")
        return current

    def handlers(self):
        return {name: partial(self.call, name=name) for name in SCHEMAS}

    def restores(self):
        return {name: partial(self.restore, name=name) for name in SCHEMAS}
