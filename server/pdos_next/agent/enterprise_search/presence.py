"""Prune absent source families under ordinary RLS; never admit a candidate here."""

from functools import lru_cache

from sqlalchemy import bindparam, case, func, literal, or_, select, union_all
from sqlalchemy.dialects.postgresql import UUID

from pdos_next.core.database import require_context
from pdos_next.core.models import Artifact
from pdos_next.domain.builds.execution.models import ActualConfiguration, BuildLot
from pdos_next.domain.builds.models import Build
from pdos_next.domain.builds.start.models import BuildStart
from pdos_next.domain.categories.preproject.category_models import KnowledgeEntry
from pdos_next.domain.change.execution.models import ChangeRequestVersion
from pdos_next.domain.knowledge.models import DesignRuleVersion
from pdos_next.domain.manufacturing.supply_execution.models import SupplySnapshot
from pdos_next.domain.projects.external_wait.models import ExternalWaitVersion
from pdos_next.domain.quality.execution.models import QualityIssueVersion
from pdos_next.domain.quality.field_feedback.models import FieldFeedbackVersion, FieldResponseRecord
from pdos_next.domain.verification.launch.models import VerificationRunVersion
from pdos_next.domain.verification.results.models import TestResultActionFact

from .models import SearchSource
from .role_native_sources import MODELS as ROLE_MODELS

MODELS = {
    "artifact": (Artifact,),
    "knowledge": (KnowledgeEntry, DesignRuleVersion),
    "issue": (QualityIssueVersion,),
    "capa": (QualityIssueVersion,),
    "change": (ChangeRequestVersion,),
    "external_wait": (ExternalWaitVersion,),
    "supply": (SupplySnapshot,),
    "build": (Build, BuildStart, ActualConfiguration, BuildLot),
    "test_run": (VerificationRunVersion, TestResultActionFact),
    "field_feedback": (FieldFeedbackVersion, FieldResponseRecord),
    **ROLE_MODELS,
}


def source_families(session, ctx, requested, scope):
    require_context(session, ctx)
    values = {key: value for key, value in scope.items() if value is not None}
    statement = _presence_query(tuple(sorted(set(requested))), tuple(sorted(values)))
    rows = session.execute(statement, {"presence_tenant": ctx.tenant_id, **values}).all()
    # This is a superset: current pointers, roots, hashes, scans and audiences
    # still go through the full authority relation before metadata/counts return.
    return tuple(row.source_type for row in rows if row.present), rows[0].as_of


@lru_cache(maxsize=128)
def _presence_query(kinds, scope_fields):
    tenant = bindparam("presence_tenant", type_=UUID)
    scope = {key: bindparam(key, type_=UUID) for key in scope_fields}
    branches = []
    for kind in kinds:
        possible = []
        for model in MODELS[kind]:
            query = select(1).select_from(model).where(model.tenant_id == tenant)
            for key, value in scope.items():
                if hasattr(model, key):
                    query = query.where(getattr(model, key) == value)
            possible.append(query.exists())
        present = or_(*possible)
        if not scope.keys() - {"category_id"}:
            # A derived row may nominate a family but can never exclude one.
            # For an unindexed family still consult the native rows so coverage
            # sees missing projections. Only the final catalog can admit a row.
            indexed = select(1).select_from(SearchSource).where(
                SearchSource.tenant_id == tenant, SearchSource.source_type == kind
            )
            if "category_id" in scope:
                indexed = indexed.where(SearchSource.category_id == scope["category_id"])
            present = case((indexed.exists(), True), else_=present)
        branches.append(
            select(
                literal(kind).label("source_type"),
                present.label("present"),
                func.transaction_timestamp().label("as_of"),
            )
        )
    return union_all(*branches)
