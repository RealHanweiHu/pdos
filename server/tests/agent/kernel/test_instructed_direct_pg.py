"""P250 / D816 on real PostgreSQL: “说了就办” for the requester's own T1 work.

A team memo, or accepting a task assigned to the requester, asked for in their own
conversation is saved at once through the page's own command path (one receipt, candidate
reads back as adopted, no card), and the requester can take it back alone with the chat's
“撤回这一项” (memo withdraw; task step_back). Any missing fact keeps the ordinary candidate
card: outside content read in any Run of the conversation (D885) or the per-Run limit (on
PostgreSQL); a rule Run without an active admission (P267); a DingTalk or follow-up-action
Run, or a T2 / unlisted operation (Run facts the database will not let a test rewrite,
checked on ``eligible`` directly).
"""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings import instructed_direct
from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.kernel.bindings import execution_key
from pdos_next.agent.session.models import AgentEvent, AgentRun, AgentToolCall
from pdos_next.core.safety import verify_test_target
from pdos_next.domain.knowledge.scope_notes.models import ScopeNoteVersion
from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, START
from tests.agent.kernel.test_domain_candidates_pg import read
from tests.agent.kernel.test_generic_candidates_batch2_pg import _created, _feed, _prepare, _run
from tests.agent.kernel.test_generic_candidates_pg import scope_note_candidate
from tests.agent.kernel.test_snapshot_proof_transactions import model_for
from tests.categories.products.test_definition_item_commands_pg import confirmed
from tests.projects.work_pg.test_step_back_pg import _step_back


def _assigned(work):
    setup = work.setup
    proposed = _created(work)
    flow.execute(work, ASSIGN, flow.payload(
        work, task=proposed, assignee_id=str(setup.human), recipient_id=str(setup.peer),
        reason="分派给本人",
    ))
    return flow.task(work, "assigned")


def _change_run(work, f, change):
    with Session(work.setup.admin) as s, s.begin():
        change(s, s.get(AgentRun, f.scope.run_id))


def test_team_memo_asked_for_in_conversation_is_saved_and_can_be_withdrawn(setup):
    verify_test_target(setup.admin)
    f, done = scope_note_candidate(setup, trigger="conversation")
    assert done["state"] == "adopted" and done["requires_human"] is False
    assert done["adopted_by_instruction"] is True and done["undo"]
    [item] = read(setup, f).json()["items"]
    assert item["state"] == "adopted" and item["receipt"]["id"] == done["receipt"]["id"]
    receipt = done["receipt"]
    with Session(setup.admin) as s:
        version = s.scalar(
            select(ScopeNoteVersion).where(ScopeNoteVersion.receipt_id == UUID(receipt["id"]))
        )
        assert version.generated_by == "xiaopai_drafted" and version.run_id == f.scope.run_id
    # The one undo the chat offers (candidate-undo.tsx): withdraw it, as the requester alone.
    withdrawn, _ = confirmed(setup, {
        "command_id": str(uuid4()), "idempotency_key": str(uuid4()),
        "category_id": str(setup.category), "product_id": None,
        "operation": "scope_note.retire", "expected_revision": 1, "source_read_set": [],
        "payload": {
            "note": {"id": receipt["subject_id"], "revision": receipt["subject_revision"]},
            "action": "withdraw", "reason": "保存后本人就地撤回",
        },
    })
    assert withdrawn["operation"] == "scope_note.retire"


def test_team_memo_in_a_page_run_keeps_the_card(setup):
    verify_test_target(setup.admin)
    _, kept = scope_note_candidate(setup, trigger="page")
    assert kept["state"] == "candidate" and kept["requires_human"] is True


def test_team_memo_from_the_owners_active_rule_is_saved_and_marked_by_rule(setup, monkeypatch):
    """P267 (D825): activating the rule was the one confirmation; the write is the owner's own.

    Whether the rule is still active on the admitting version is checked on a real rule in
    ``tests/automations/pg/test_rule_writes_pg.py``; here it is held true.
    """
    verify_test_target(setup.admin)
    monkeypatch.setattr(instructed_direct, "_rule_still_active", lambda session, run: True)
    f, done = scope_note_candidate(setup, trigger="automation_manual")
    assert done["state"] == "adopted" and done["requires_human"] is False
    receipt = done["receipt"]
    with Session(setup.admin) as s:
        version = s.scalar(
            select(ScopeNoteVersion).where(ScopeNoteVersion.receipt_id == UUID(receipt["id"]))
        )
        assert version.run_id == f.scope.run_id
        adopted = s.scalars(
            select(AgentEvent).where(
                AgentEvent.run_id == f.scope.run_id,
                AgentEvent.body["type"].astext == "domain_candidate_adopted",
            )
        ).all()
    assert [event.body["by"] for event in adopted] == ["rule"]


def test_team_memo_from_a_rule_run_without_an_active_admission_keeps_the_card(setup):
    verify_test_target(setup.admin)
    _, kept = scope_note_candidate(setup, trigger="automation_manual")
    assert kept["state"] == "candidate" and kept["requires_human"] is True


def test_own_task_accept_in_conversation_is_adopted_like_the_page_and_steps_back(work):
    verify_test_target(work.setup.admin)
    assigned = _assigned(work)
    f = _run(work, ACCEPT)
    done = _prepare(work, f, ACCEPT, flow.payload(work, task=assigned, reason="我来接"))
    assert done["state"] == "adopted" and done["requires_human"] is False
    assert done["adopted_by_instruction"] is True and done["write_tier"] == "T1"
    assert done["operation"] == ACCEPT and done["undo"]
    accepted = flow.task(work, "accepted")
    [item] = _feed(work, f)
    assert item["state"] == "adopted" and item["receipt"]["id"] == done["receipt"]["id"]
    receipt = item["receipt"]
    assert receipt["subject_type"] == "work_task"
    assert receipt["result"]["task_id"] == accepted["id"]
    assert receipt["subject_revision"] == accepted["revision"]
    # D886: the Run records that the write came from the instruction, not a click on the card.
    from pdos_next.agent.session.models import AgentEvent

    with Session(work.setup.admin) as s:
        [marked] = s.scalars(select(AgentEvent).where(
            AgentEvent.run_id == f.scope.run_id,
            AgentEvent.body["type"].astext == "domain_candidate_adopted",
        )).all()
    assert marked.body["by"] == "instruction" and marked.body["operation"] == ACCEPT
    assert marked.body["receipt_id"] == done["receipt"]["id"]
    assert marked.body["candidate_event_id"] == done["event_id"]
    # The chat's “撤回这一项” (candidate-undo.tsx taskUndoCommand) takes it back.
    response = _step_back(work, accepted)
    assert response.status_code == 200, response.text
    assert flow.task(work, "assigned")


def test_own_task_start_in_conversation_is_adopted_and_steps_back(work):
    """D855: “我开工了” in the requester's own work conversation starts the task at once.

    Before D855 a start outside progress intake had no generic candidate event, so it was
    never considered for direct handling and always stayed a card.
    """
    verify_test_target(work.setup.admin)
    assigned = _assigned(work)
    flow.execute(work, ACCEPT, flow.payload(work, task=assigned, reason="我来接"))
    accepted = flow.task(work, "accepted")
    f = _run(work, ACCEPT)  # the work skill's delivery group discloses start as well
    done = _prepare(work, f, START, flow.payload(work, task=accepted, **flow.clock_fields()))
    assert done["state"] == "adopted" and done["requires_human"] is False
    assert done["adopted_by_instruction"] is True and done["operation"] == START
    assert done["undo"]
    started = flow.task(work, "in_progress")
    [item] = _feed(work, f)
    assert item["state"] == "adopted" and item["receipt"]["id"] == done["receipt"]["id"]
    # The chat's “撤回这一项” takes it back to the accepted version.
    response = _step_back(work, started)
    assert response.status_code == 200, response.text
    assert flow.task(work, "accepted")


def test_card_is_kept_after_outside_content_was_read(work):
    verify_test_target(work.setup.admin)
    assigned = _assigned(work)
    f = _run(work, ACCEPT)
    setup = work.setup

    def change(s, run):
        s.add(AgentToolCall(
            id=uuid4(), tenant_id=setup.tenant, run_id=f.scope.run_id, call_key=str(uuid4()),
            input_digest="0" * 64, tool="research.search", state="completed",
            result={"items": []},
        ))

    _change_run(work, f, change)
    kept = _prepare(work, f, ACCEPT, flow.payload(work, task=assigned, reason="我来接"))
    assert kept["state"] == "candidate" and kept["requires_human"] is True
    assert flow.task(work, "assigned")
    [item] = _feed(work, f)
    assert item["state"] == "pending"


def test_card_is_kept_after_an_earlier_turn_of_the_conversation_read_outside_content(work):
    """D885: turn 1 read a web page; turn 2 is clean; a bare "继续" must not act on that page."""
    from sqlalchemy import inspect

    verify_test_target(work.setup.admin)
    assigned = _assigned(work)
    f = _run(work, ACCEPT)
    setup = work.setup

    def change(s, run):
        earlier = AgentRun(**{
            column.key: getattr(run, column.key)
            for column in inspect(AgentRun).mapper.column_attrs
        })
        earlier.id, earlier.state, earlier.read_sources = uuid4(), "completed", []
        earlier.intent_key = f"earlier-{uuid4()}"
        s.add(earlier)
        s.flush()
        s.add(AgentToolCall(
            id=uuid4(), tenant_id=setup.tenant, run_id=earlier.id, call_key=str(uuid4()),
            input_digest="0" * 64, tool="research.read", state="completed",
            result={"items": []},
        ))

    _change_run(work, f, change)
    kept = _prepare(work, f, ACCEPT, flow.payload(work, task=assigned, reason="继续"))
    assert kept["state"] == "candidate" and kept["requires_human"] is True
    assert flow.task(work, "assigned")


def test_the_per_run_limit_counts_real_adoptions(work, monkeypatch):
    """A T1 candidate has no tool-call ledger row: the cap reads the Run's own adoptions.

    Before the fix the count read tool-call rows only, found none in production, and the
    cap of ``LIMIT`` direct writes per Run never applied.
    """
    verify_test_target(work.setup.admin)
    assigned = _assigned(work)
    f = _run(work, ACCEPT)
    arguments = flow.payload(work, task=assigned, reason="我来接")
    key = execution_key(f.scope.run_id, model_for(f, ACCEPT, arguments).model_call_id, 0)
    done = _prepare(work, f, ACCEPT, arguments, key=key)
    assert done["state"] == "adopted"
    owner = Bootstrap(work.setup.engine)
    owner.route = lambda *_: f.route
    spec, command = f.registry.get(ACCEPT), {"payload": arguments}
    with flow.scoped(work) as session:
        run = session.get(AgentRun, f.scope.run_id)
        assert instructed_direct.adopted_count(session, run) == 1
        # The same facts, one more adoption allowed: still eligible; at the cap: a card.
        monkeypatch.setattr(instructed_direct, "LIMIT", 2)
        assert instructed_direct.eligible(owner, session, f.scope, spec, key, command)
        monkeypatch.setattr(instructed_direct, "LIMIT", 1)
        assert not instructed_direct.eligible(owner, session, f.scope, spec, key, command)


class _Runs:
    def __init__(self, run):
        self.run = run

    def get(self, model, _):
        return self.run if model is AgentRun else None


@pytest.mark.parametrize("facts", [
    {"trigger": "automation_service"},
    {"trigger": "page"},
    {"versions": {"dingtalk": {"conversation": "synthetic"}}},
    {"versions": {"work_followup_action": "synthetic"}},
    {"state": "cancelled"},
])
def test_run_facts_outside_the_requesters_own_conversation_keep_the_card(facts):
    run = SimpleNamespace(**{
        "trigger": "conversation", "versions": {}, "reverted_at": None, "state": "running",
        # A rule Run gets past the trigger since P267; with no active person it keeps the card.
        "requester_id": uuid4(),
        **facts,
    })
    spec = SimpleNamespace(name="scope_note.save", tier="T1", prepare_only=False)
    scope = SimpleNamespace(isolation="main", run_id=uuid4())
    owner = SimpleNamespace(engine=object())
    assert instructed_direct.eligible(owner, _Runs(run), scope, spec, "k") is False


@pytest.mark.parametrize("spec", [
    SimpleNamespace(name="work.baseline.approve", tier="T2", prepare_only=False),
    SimpleNamespace(name="work.task.submit", tier="T1", prepare_only=False),
    SimpleNamespace(name="scope_note.save", tier="T1", prepare_only=True),
])
def test_only_the_closed_list_of_t1_operations_qualifies(spec):
    scope = SimpleNamespace(isolation="main", run_id=uuid4())
    owner = SimpleNamespace(engine=object())
    assert instructed_direct.eligible(owner, None, scope, spec, "k") is False
