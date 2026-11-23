"""P43 reference-only CEHub check items, including their original bindings."""

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field

from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError


class ChecklistInput(StrictModel):
    project_type: Literal["new_product", "npd", "derivative", "jdm", "eco", "obt", "idr"] | None = (
        None
    )
    phase_id: str | None = Field(default=None, min_length=1, max_length=80)
    query: str = Field(default="", max_length=160)
    cursor: int = Field(default=0, ge=0, le=1_000_000, strict=True)
    page_size: int = Field(default=15, ge=1, le=30, strict=True)
    manifest_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


@lru_cache(maxsize=1)
def manifest():
    raw = (
        Path(__file__).resolve().parents[5] / "assets/cehub/deliverable-guide-manifest.json"
    ).read_bytes()
    document = json.loads(raw)
    rows = [
        {"deliverable": name, **item}
        for name, value in document["deliverables"].items()
        for item in value.get("checkItems", ())
    ]
    return hashlib.sha256(raw).hexdigest(), document["templateVersions"], rows


def read(data):
    data = ChecklistInput.model_validate(data)
    fingerprint, versions, all_rows = manifest()
    if data.manifest_sha256 and data.manifest_sha256 != fingerprint:
        raise DomainError("SOURCE_STALE", "CEHub 参考清单版本已变化，请重新读取。")
    project_type = "npd" if data.project_type == "new_product" else data.project_type
    query = data.query.casefold().strip()
    rows = [
        item
        for item in all_rows
        if (
            (project_type is None and data.phase_id is None)
            or any(
                (project_type is None or binding["projectType"] == project_type)
                and (data.phase_id is None or binding["phaseId"] == data.phase_id)
                for binding in item["bindings"]
            )
        )
        and (not query or query in (item["requirement"] + " " + item["deliverable"]).casefold())
    ]
    if data.cursor > len(rows):
        raise DomainError("VERSION_CONFLICT", "分页位置已超出本次参考清单，请从首项重新读取。")
    end = data.cursor + data.page_size
    return {
        "reference_only": True,
        "hard_gate": False,
        "manifest_sha256": fingerprint,
        "template_versions": versions,
        "total_check_items": len(all_rows),
        "unbound_check_items": sum(not item["bindings"] for item in all_rows),
        "matched_count": len(rows),
        "items": rows[data.cursor : end],
        "next_cursor": end if end < len(rows) else None,
    }
