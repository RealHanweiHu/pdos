"""P241 verification tests: reduced approvals, direct human execution, T0 draft freedom."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.agent.domain_bindings import private_drafts
from pdos_next.agent.domain_bindings.tools import command_tools
from pdos_next.agent.governance import policy, skill_quality
from pdos_next.agent.governance.skill_qualification import QualifySkill
from pdos_next.core.command_handlers import (
    CORE_T2_OPERATIONS,
    SIMPLIFIED_T2_OPERATIONS,
    T0_OPERATIONS,
    T1_OPERATIONS,
    T2_OPERATIONS,
    effective_tier_of,
    tier_of,
)
from pdos_next.core.contracts import Command
from pdos_next.core.service import Context, _auto_confirm_direct_human
from pdos_next.domain.automations import runtime as automation_runtime
from pdos_next.errors import DomainError
from pdos_next.integrations.dingtalk import guards as dingtalk_guards


def test_p241_t2_partition_and_effective_tier():
    assert CORE_T2_OPERATIONS | SIMPLIFIED_T2_OPERATIONS == T2_OPERATIONS
    assert CORE_T2_OPERATIONS & SIMPLIFIED_T2_OPERATIONS == frozenset()
    for op in CORE_T2_OPERATIONS:
        assert tier_of(op) == "T2"
        assert effective_tier_of(op) == "T2"
    for op in SIMPLIFIED_T2_OPERATIONS:
        assert tier_of(op) == "T2"
        assert effective_tier_of(op) == "T1"
    for op in T1_OPERATIONS:
        assert effective_tier_of(op) == "T1"
    for op in T0_OPERATIONS:
        assert effective_tier_of(op) == "T0"


def test_p241_command_tools_exposes_simplified_t2_as_t1():
    specs = {spec.name: spec for spec in command_tools()}
    assert specs["change.order.approve"].tier == "T2-prepare-only"
    assert specs["proposal.g0.decide"].tier == "T2-prepare-only"
    assert specs["release.engineering.approve"].tier == "T2-prepare-only"
    assert specs["release.manufacturing.approve"].tier == "T2-prepare-only"
    assert specs["change.selection.decide"].tier == "T1"
    assert specs["quality.issue.root_cause.decide"].tier == "T1"
    assert specs["test.run.review"].tier == "T1"
    assert specs["work.outcome.waive"].tier == "T1"
    assert specs["release.exception.withdraw"].tier == "T1"
    assert specs["build.engineering.authorize"].tier == "T1"
    assert specs["build.manufacturing.authorize"].tier == "T1"


def test_p241_direct_human_auto_confirm_skips_core_t2_and_runs_t1_and_simplified_t2(monkeypatch):
    actor_id = uuid4()
    tenant_id = uuid4()
    category_id = uuid4()
    human_actor = SimpleNamespace(kind="human")
    flushed = []

    class FakeSession:
        def get(self, _model, identity):
            return human_actor if identity == actor_id else None

        def flush(self):
            flushed.append(True)

    minted = []

    def fake_preview(_s, _ctx, cmd):
        token_field = "approval_token" if cmd.operation in T2_OPERATIONS else "confirmation_token"
        minted.append((cmd.operation, token_field))
        return {
            "command": {
                **cmd.model_dump(mode="json"),
                "payload": {**cmd.payload, token_field: "x" * 32},
            }
        }

    monkeypatch.setattr("pdos_next.core.service.preview_command", fake_preview)
    ctx = Context(
        tenant_id=tenant_id, actor_id=actor_id, requester_id=actor_id, category_id=category_id
    )

    class DummyPayload:
        def __init__(self, confirmation_token=None, approval_token=None):
            self.confirmation_token = confirmation_token
            self.approval_token = approval_token

        @classmethod
        def model_validate(cls, data):
            return cls(
                confirmation_token=data.get("confirmation_token"),
                approval_token=data.get("approval_token"),
            )

    # T1 direct human call auto-mints confirmation_token
    t1_cmd = Command(
        command_id=uuid4(),
        idempotency_key="idemp-t1-direct",
        operation="work.task.assign",
        category_id=category_id,
        expected_revision=1,
        payload={},
    )
    t1_out = _auto_confirm_direct_human(
        FakeSession(), ctx, t1_cmd, DummyPayload(), DummyPayload, None
    )
    assert t1_out.confirmation_token == "x" * 32

    # Simplified T2 direct human call auto-mints approval_token
    sim_cmd = Command(
        command_id=uuid4(),
        idempotency_key="idemp-sim-t2",
        operation="change.close",
        category_id=category_id,
        expected_revision=1,
        payload={},
    )
    sim_out = _auto_confirm_direct_human(
        FakeSession(), ctx, sim_cmd, DummyPayload(), DummyPayload, None
    )
    assert sim_out.approval_token == "x" * 32

    # Core T2 NEVER auto-confirms
    core_cmd = Command(
        command_id=uuid4(),
        idempotency_key="idemp-core-t2",
        operation="change.order.approve",
        category_id=category_id,
        expected_revision=1,
        payload={},
    )
    core_out = _auto_confirm_direct_human(
        FakeSession(), ctx, core_cmd, DummyPayload(), DummyPayload, None
    )
    assert core_out.approval_token is None
    assert core_out.confirmation_token is None

    # Agent runs NEVER auto-confirm
    agent_ctx = Context(
        tenant_id=tenant_id,
        actor_id=uuid4(),
        requester_id=actor_id,
        category_id=category_id,
        agent_run_id=uuid4(),
        agent_call_id=uuid4(),
    )
    agent_out = _auto_confirm_direct_human(
        FakeSession(), agent_ctx, t1_cmd, DummyPayload(), DummyPayload, None
    )
    assert agent_out.confirmation_token is None
    assert minted == [
        ("work.task.assign", "confirmation_token"),
        ("change.close", "approval_token"),
    ]


def test_p241_exempt_t0_draft_scope_and_withdrawal_only_gate():
    assert skill_quality.EXEMPT_GATING == (skill_quality.WITHDRAWAL,)
    # P270: modification rate never circuit-breaks any skill globally.
    assert skill_quality.MODIFICATION not in skill_quality.gating("work_management")
    assert skill_quality.WITHDRAWAL in skill_quality.gating("work_management")
    for op in (
        "proposal.item.patch",
        "product.definition.item.patch",
        "evidence.claim.record",
        "evidence.link.create",
        "research.snapshot.register",
        "category.knowledge.add",
        "scope_note.observation.record",
        "work.task.create",
        "work.external_wait.record",
    ):
        assert op in private_drafts.RULES
    # P276 / D935: human-only operations are never exempt.
    for op in (
        "quality.issue.create",
        "quality.capa.draft",
        "change.request.create",
        "product.definition.draft",
        "verification.request.create",
        "verification.schedule.propose",
        "work.plan.propose",
        "knowledge.candidate.create",  # D982: phantom; the owner submits it (P160).
        # D996: the named person computes these on the page; no agent run can.
        "build.readiness.compute",
        "change.impact.compute",
        "cost.estimate.compute",
        "supply.kit.compute",
        "test.result.compute",
    ):
        assert op not in private_drafts.RULES
    for op in CORE_T2_OPERATIONS:
        assert op not in private_drafts.RULES


def test_p241_qualify_skill_allows_optional_cases_and_prompt_digest():
    digest_hex = "a" * 64
    model = QualifySkill(
        skill_key="proposal_drafting",
        expected_revision=1,
        decision="批准",
        reason="管理员直接启用草稿直写",
        skill_digest=digest_hex,
        tool_digest=digest_hex,
        model_digest=digest_hex,
    )
    assert model.case_refs == []
    assert model.prompt_digest is None


def test_p241_mcp_read_admitted_without_per_tool_grant(monkeypatch):
    tenant_id = uuid4()
    connector_id = uuid4()
    connector = SimpleNamespace(
        id=connector_id,
        tenant_id=tenant_id,
        active=True,
        endpoint="https://mcp.example.internal",
        secret_ref="sec",
        tools={
            "search_docs": {"kind": "read", "input_schema": {}},
            "push_erp": {"kind": "write", "input_schema": {}},
        },
    )

    class FakeSession:
        def get(self, _model, identity):
            return connector if identity == connector_id else None

        def scalars(self, _query):
            return SimpleNamespace(all=lambda: [])

    monkeypatch.setattr("pdos_next.agent.subtasks.mcp_binding.connector_binding", lambda *_: "h")
    subtask_scope = SimpleNamespace(tenant_id=tenant_id, isolation="mcp")
    conn, reg, grants = policy.mcp_admission(
        FakeSession(),
        subtask_scope,
        connector_id,
        "search_docs",
        loaded_skills={"public_research"},
    )
    assert conn is connector
    assert reg["kind"] == "read"
    assert grants == []

    # External write still requires explicit McpToolGrant
    with pytest.raises(DomainError) as exc:
        policy.mcp_admission(
            FakeSession(),
            subtask_scope,
            connector_id,
            "push_erp",
            loaded_skills={"public_research"},
            external_write=True,
        )
    assert exc.value.code == "FORBIDDEN_SCOPE"


def test_p241_automation_guard_allows_t0_writes_and_blocks_t1_and_external(monkeypatch):
    spec = SimpleNamespace(
        personal_summary=None,
        template=None,
        trigger_config={},
        skill_keys=[SimpleNamespace(key="work_management", version="1", digest="old")],
    )
    monkeypatch.setattr(automation_runtime, "scope_binding", lambda _s, _sc: ("occ", spec))
    scope = SimpleNamespace(trigger="automation_service", project_id=uuid4())

    # Skill matching ignores digest drift
    assert automation_runtime.permitted_skill(
        None, scope, SimpleNamespace(key="work_management", version="2", digest="new")
    )
    # T0 reversible write is allowed
    automation_runtime.guard_tool(None, scope, "work.external_wait.record", writing=True)
    # T1 write is still blocked
    with pytest.raises(DomainError):
        automation_runtime.guard_tool(None, scope, "work.task.assign", writing=True)
    # External research/MCP remain blocked
    with pytest.raises(DomainError):
        automation_runtime.guard_tool(None, scope, "research.search")


def test_p241_dingtalk_direct_allows_t0_and_group_stays_read_only():
    run = SimpleNamespace(id=uuid4(), versions={"dingtalk": True})

    class FakeSession:
        def __init__(self, kind):
            self.kind = kind

        def scalar(self, _query):
            return SimpleNamespace(conversation_kind=self.kind)

    # Direct DM allows T0 writes
    dingtalk_guards.read_only(FakeSession("direct"), run, operation="scope_note.observation.record")
    # Direct DM blocks T1/T2 writes
    with pytest.raises(DomainError):
        dingtalk_guards.read_only(FakeSession("direct"), run, operation="work.task.assign")
    # Group chat stays strictly read-only even for T0
    with pytest.raises(DomainError):
        dingtalk_guards.read_only(
            FakeSession("group"), run, operation="scope_note.observation.record"
        )
    assert datetime.now(UTC) < datetime.now(UTC) + timedelta(hours=24)
