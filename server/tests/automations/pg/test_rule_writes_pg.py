"""P252 item 6 / P267 (D825): a person's own rule writes on the conversation's tiers.

- The rule tool guard lets a rule prepare any T1 command as a candidate for its owner; T2,
  the server's status-update template and deterministic summaries stay as they were.
- Direct handling of the closed P250 list in a rule's Run holds only while the rule is still
  active on the version that admitted that Run: pausing it, or activating a changed version,
  puts the ordinary candidate card back (checked on a real activated manual rule).
"""

from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings import instructed_direct
from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.session.models import AgentRun
from pdos_next.core.safety import verify_test_target
from pdos_next.domain.automations import runtime
from pdos_next.domain.automations.schemas import ACTIVATE, DRAFT_SAVE, PAUSE
from pdos_next.errors import DomainError
from tests.agent.kernel import test_budget_management as budgets
from tests.agent.kernel import test_skill_management as skills
from tests.automations.pg.test_manual_workflow import new_trigger, reading, save, trigger


def _bound(monkeypatch, *, template=None, summary=None):
    spec = SimpleNamespace(template=template, personal_summary=summary, trigger_config={})
    monkeypatch.setattr(runtime, "scope_binding", lambda store, scope: (object(), spec))


def _prepare(name, tier):
    runtime.guard_tool(None, SimpleNamespace(), name, writing=True, preparing=True, tier=tier)


def test_rule_prepares_t1_candidates_but_never_t2(monkeypatch):
    _bound(monkeypatch)
    _prepare("work.task.submit", "T1")
    _prepare("scope_note.save", "T1")
    for name, tier in (("work.baseline.approve", "T2-prepare-only"), ("work.task.submit", None)):
        with pytest.raises(DomainError) as refused:
            _prepare(name, tier)
        assert refused.value.code == "FORBIDDEN_SCOPE"
    with pytest.raises(DomainError):
        runtime.guard_tool(None, SimpleNamespace(), "mcp.read")


def test_status_update_template_still_prepares_only_its_draft(monkeypatch):
    _bound(monkeypatch, template="status_update_draft")
    with pytest.raises(DomainError):
        _prepare("work.task.submit", "T1")
    _bound(monkeypatch, summary=object())
    with pytest.raises(DomainError):
        _prepare("work.task.submit", "T1")


def _run(setup, run_id):
    with Session(setup.admin) as s:
        return instructed_direct._rule_still_active(s, s.get(AgentRun, UUID(run_id)))


def test_direct_handling_lasts_only_while_the_admitting_version_is_active(setup):
    verify_test_target(setup.admin)
    skills.promote(setup)
    enabled = skills.post(setup, skills.preview(setup, skills.command(setup))["command"])
    assert enabled.status_code == 200, enabled.text
    _, wallet = budgets.allocate(setup)
    skill = SkillCatalog().configuration("public_research")
    spec = {
        "name": "每周五整理本周要点",
        "goal": "读取本品类本周的新资料，把需要团队记住的口径存成团队备忘",
        "purpose": "合成：规则直接办理的守卫",
        "stop_condition": "本周要点已整理",
        "trigger_kind": "manual",
        "product_id": str(setup.product),
        "skill_keys": [{"key": skill.key, "version": skill.version, "digest": skill.digest}],
        "validation_budget_id": wallet["subject_id"],
        "token_limit": 1000,
        "budget": {
            "limit_micro_usd": 100_000,
            "input_token_limit": 1000,
            "output_token_limit": 1000,
            "call_limit": 2,
        },
        "cooldown_seconds": 0,
        "max_runs": 3,
        "allow_network": False,
        "mcp_tools": [],
        "cross_object_write": False,
    }
    _, saved = save(setup, DRAFT_SAVE, {"expected_rule_revision": 0, "spec": spec})
    rule_id = saved["result"]["rule_id"]
    draft = reading(setup, rule_id)["rule"]
    save(setup, ACTIVATE, {
        "rule_id": rule_id, "expected_rule_revision": draft["revision"],
        "version_id": draft["draft"]["id"],
    })
    active = reading(setup, rule_id)["rule"]
    first = trigger(setup, rule_id, new_trigger(active))
    assert _run(setup, first["run_id"]) is True

    save(setup, PAUSE, {
        "rule_id": rule_id, "expected_rule_revision": active["revision"],
        "version_id": active["published"]["id"],
    })
    assert _run(setup, first["run_id"]) is False

    spec["goal"] = "读取本品类本周的新资料，只列出要点，不存备忘"
    paused = reading(setup, rule_id)["rule"]
    save(setup, DRAFT_SAVE, {
        "rule_id": rule_id, "expected_rule_revision": paused["revision"], "spec": spec,
    })
    edited = reading(setup, rule_id)["rule"]
    save(setup, ACTIVATE, {
        "rule_id": rule_id, "expected_rule_revision": edited["revision"],
        "version_id": edited["draft"]["id"],
    })
    changed = reading(setup, rule_id)["rule"]
    assert changed["state"] == "active"
    # The Run admitted on the old version no longer writes directly under the new one.
    assert _run(setup, first["run_id"]) is False
    second = trigger(setup, rule_id, new_trigger(changed))
    assert _run(setup, second["run_id"]) is True
