"""Reversible draft and deterministic compute T0 writes need no prior qualification (P165/P241).

Under P165 (2026-11-23) and P241 (2026-11-30), reversible T0 draft, additive record, and
deterministic compute writes run without requiring prior 10-20 case T2 qualification.
Each entry verifies its scope from stored rows and the run's own binding; nothing here
reads a model argument.

Everything else about a T0 write is unchanged: the actual model call, loaded skill,
tool disclosure and command digest are still verified by the caller, the write is
signed by 小Pai, a human value still falls back to one confirmation, and the run can
be reverted. An isolated subtask never qualifies.
"""

from sqlalchemy import select

from pdos_next.agent.session.models import TenantSkillEnablement


def _own_draft_proposal(session, scope, *, lock):
    """The run's proposal: owned by the requester, currently a draft, not under active review."""
    from pdos_next.domain.categories.preproject.models import Proposal

    if scope.proposal_id is None or scope.category_id is None:
        return False
    query = select(Proposal).where(
        Proposal.tenant_id == scope.tenant_id, Proposal.id == scope.proposal_id
    )
    row = session.scalar(query.with_for_update() if lock else query)
    return bool(
        row is not None
        and row.category_id == scope.category_id
        and row.owner_id == scope.requester_id
        and row.status == "draft"
        and row.current_submission_id is None
    )


def _category_bound(session, scope, *, lock):
    """Reversible T0 draft/additive/compute operation within a verified category scope."""
    del session, lock
    return scope.category_id is not None


def _product_bound(session, scope, *, lock):
    """Reversible T0 draft/additive/compute operation within a verified product scope."""
    del session, lock
    return scope.category_id is not None and scope.product_id is not None


def _project_team_member(session, scope, *, lock):
    """P246: verify from DB rows that the run's project is active and requester is on its team."""
    from pdos_next.domain.projects.models import Project
    from pdos_next.domain.projects.team.models import ProjectMember

    if scope.category_id is None or scope.product_id is None or scope.project_id is None:
        return False
    query = select(Project).where(
        Project.tenant_id == scope.tenant_id,
        Project.category_id == scope.category_id,
        Project.product_id == scope.product_id,
        Project.id == scope.project_id,
    )
    project = session.scalar(query.with_for_update() if lock else query)
    if project is None or project.status != "active":
        return False
    if project.owner_id == scope.requester_id:
        return True
    member = session.scalar(
        select(ProjectMember.id).where(
            ProjectMember.tenant_id == scope.tenant_id,
            ProjectMember.project_id == project.id,
            ProjectMember.principal_id == scope.requester_id,
            ProjectMember.left_at.is_(None),
        )
    )
    return member is not None


# P246 (Wave 4): closed allowlist of team-reversible T0 task operations for interactive main runs.
TEAM_REVERSIBLE_T0_OPERATIONS = frozenset(
    {"work.task.create", "work.task.assign", "work.task.revise"}
)

# P270: deterministic derived calculations are recomputable snapshots, not side-effecting drafts
# that require whole-run rollback.
DERIVED_COMPUTE_OPERATIONS = frozenset(
    {
        "build.readiness.compute",
        "change.impact.compute",
        "cost.estimate.compute",
        "supply.kit.compute",
        "test.result.compute",
    }
)


# operation -> rule(session, scope, *, lock) -> bool (P165 + P241).
RULES = {
    "proposal.item.patch": _own_draft_proposal,
    "product.definition.item.patch": _product_bound,
    "product.definition.draft": _product_bound,
    "evidence.claim.record": _category_bound,
    "evidence.link.create": _category_bound,
    "research.snapshot.register": _category_bound,
    "category.knowledge.add": _category_bound,
    "scope_note.observation.record": _category_bound,
    "quality.capa.draft": _product_bound,
    "quality.issue.create": _product_bound,
    "work.plan.propose": _product_bound,
    "work.task.create": _product_bound,
    "work.external_wait.record": _product_bound,
    "supply.commitment.record": _product_bound,
    "field.feedback.create": _category_bound,
    "knowledge.candidate.create": _category_bound,
    "change.request.create": _product_bound,
    "verification.request.create": _product_bound,
    "verification.schedule.propose": _product_bound,
    "release.package.assemble": _product_bound,
    "build.readiness.compute": _product_bound,
    "change.impact.compute": _product_bound,
    "cost.estimate.compute": _product_bound,
    "supply.kit.compute": _product_bound,
    "test.result.compute": _product_bound,
}


def _skill_gate_ok(session, scope, skill, *, model_version, lock):
    """Enforce admin enablement, revocation, quality hold, and D725 breach thresholds."""
    from pdos_next.agent.governance.skill_quality import exempt_breach

    skill_version = getattr(skill, "version", None)
    if scope.isolation != "main" or not skill_version or not model_version:
        return False
    query = (
        select(TenantSkillEnablement)
        .where(
            TenantSkillEnablement.tenant_id == scope.tenant_id,
            TenantSkillEnablement.skill_key == skill.key,
        )
        .execution_options(populate_existing=True)
    )
    row = session.scalar(query.with_for_update() if lock else query)
    # The administrator's switches still apply: off, revoked or on a quality hold.
    if row is None or not row.enabled or row.quality_paused or row.qualification_revoked:
        return False
    # D725: withdrawal (>5%/20) and modification (>30%/50) thresholds gate exempt writes too.
    if exempt_breach(session, scope.tenant_id, row, skill_version, model_version) is not None:
        return False
    return True


def exempt(session, scope, skill, operation, *, model_version=None, lock=False):
    """True when this write may run without a qualification. Fails closed."""
    rule = RULES.get(operation)
    if rule is None or not _skill_gate_ok(
        session, scope, skill, model_version=model_version, lock=lock
    ):
        return False
    return rule(session, scope, lock=lock)


def team_reversible_t0_eligible(
    session, scope, skill, operation, arguments=None, *, model_version=None, lock=False
):
    """P246: team-reversible T0 allowlist for interactive main-scope project members.

    Fails closed for T2 operations, destructive task revisions (cancel/split/merge),
    isolated subtasks, non-members, inactive projects, and paused/revoked skills.
    """
    if operation not in TEAM_REVERSIBLE_T0_OPERATIONS:
        return False
    if operation == "work.task.revise":
        payload = arguments.get("payload") if isinstance(arguments, dict) and isinstance(
            arguments.get("payload"), dict
        ) else arguments
        if not isinstance(payload, dict) or payload.get("action") != "edit":
            return False
    if not _skill_gate_ok(session, scope, skill, model_version=model_version, lock=lock):
        return False
    return _project_team_member(session, scope, lock=lock)
