"""Physical sample material bound to one allocation and both current start authorizations."""

from sqlalchemy import text

from pdos_next.core.models import now
from pdos_next.domain.manufacturing.release.rules import _sources

from .material_owner import HandoffMaterialRead, _require
from .rules import semantic
from .schemas import SampleMaterial


def collect(s, ctx, pid, payload, owner):
    scope, _ = owner._scope(s, ctx, pid, payload.project_id)
    facts = s.scalar(
        text("SELECT external_sample_material(:t,:p,:project,:allocation)"),
        {
            "t": ctx.tenant_id,
            "p": pid,
            "project": payload.project_id,
            "allocation": payload.sample_allocation.id,
        },
    )
    _require(
        facts
        and facts["allocation"] == payload.sample_allocation.model_dump(mode="json")
        and facts["configuration"] == payload.subject_config.model_dump(mode="json"),
        "客户样品分配、实际配置或工程与制造开工授权不可用。",
    )
    scope_limit = payload.release_scope
    _require(
        scope_limit.quantity is not None
        and scope_limit.quantity == facts["quantity"]
        and scope_limit.unit == facts["unit"]
        and scope_limit.lots
        and [lot.model_dump(mode="json") for lot in scope_limit.lots] == [facts["lot"]],
        "外发范围须与固定的样件分配、单位及批次一致。",
    )
    sources = _sources(payload)
    reads, artifacts, private, _ = owner._evidence(s, ctx, pid, sources, payload.manifest)
    _require(
        payload.visibility == "private" or not (private or facts["restricted"]),
        "样件分配或原件不能扩大共享。",
        "FORBIDDEN_SCOPE",
        403,
    )
    proof = None
    if payload.mappings or payload.manifest:
        contract = owner.read_contract(s, ctx, pid, payload)
        _require(
            contract.contract_read
            and contract.mappings == payload.mappings
            and contract.files == payload.manifest
            and set(contract.required_mapping_refs) <= {m.ref for m in payload.mappings}
            and set(contract.required_manifest_refs) <= {f.artifact for f in payload.manifest}
            and owner.current(s, ctx, pid, contract),
            "随样件移交的文件和编号须匹配实际合同。",
        )
        proof = contract.source_basis
        sources, reads = contract.sources, contract.required_source_read_set
        artifacts = contract.source_basis["artifact_sources"]
    actual = SampleMaterial(
        scope=scope,
        category_id=ctx.category_id,
        facts=facts,
        sources=sources,
        required_source_read_set=reads,
    )
    basis = {
        "schema_version": "customer-sample-v1",
        "declaration": semantic(payload),
        "artifact_sources": artifacts,
        "contract_basis": proof,
    }
    return HandoffMaterialRead(
        actual, basis, actual.sources, actual.required_source_read_set, now()
    )
