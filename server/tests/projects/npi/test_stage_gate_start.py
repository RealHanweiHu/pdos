"""P258 / D858 step 2c: in a stage-gated plan a later stage's task waits for its gate.

Every plan item becomes a task at adoption; starting one whose stage has not opened is
refused. Plans that are not stage-gated, and tasks without a stage, are never held back."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.domain.projects.npi import execution

STAGES = [{"key": "concept"}, {"key": "evt"}, {"key": "dvt"}]


def _session(checked):
    plan = SimpleNamespace(proposal_id=uuid4())
    proposal = SimpleNamespace(input_snapshot={"npi": {"checked": checked}} if checked else {})
    return SimpleNamespace(
        get=lambda model, key: plan if model is execution.PlanRevision else proposal
    )


@pytest.fixture
def at_position(monkeypatch):
    def set_position(position):
        monkeypatch.setattr(execution, "events", lambda s, ctx, project_id: ())
        monkeypatch.setattr(execution, "state", lambda rows: {"position": position})

    return set_position


def test_later_stage_waits_for_its_gate_in_a_stage_gated_plan(at_position):
    project = SimpleNamespace(id=uuid4(), current_plan_id=uuid4())
    s = _session({"activation_mode": "stage_gated", "stages": STAGES})
    at_position(1)
    assert not execution.stage_closed(s, None, project, "concept")
    assert not execution.stage_closed(s, None, project, "evt")
    assert execution.stage_closed(s, None, project, "dvt")
    at_position(2)
    assert not execution.stage_closed(s, None, project, "dvt")


def test_nothing_waits_without_stage_gating_a_stage_or_a_plan(at_position):
    at_position(0)
    gated = SimpleNamespace(id=uuid4(), current_plan_id=uuid4())
    s_all = _session({"activation_mode": "all", "stages": STAGES})
    assert not execution.stage_closed(s_all, None, gated, "dvt")
    s_gated = _session({"activation_mode": "stage_gated", "stages": STAGES})
    assert not execution.stage_closed(s_gated, None, gated, None)
    assert not execution.stage_closed(_session(None), None, gated, "dvt")
    no_plan = SimpleNamespace(id=uuid4(), current_plan_id=None)
    assert not execution.stage_closed(s_gated, None, no_plan, "dvt")
