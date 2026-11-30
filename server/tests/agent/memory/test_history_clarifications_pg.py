"""D742, P187: a later turn sees the questions an earlier turn asked and the owner's answers.

Preview run 6735be8a asked "which scenario" and "reuse or new", the owner answered both,
and the follow-up "你怎么停了" asked "reuse or new" again: its history held only the goal
and the final summary. No model or provider calls; real roles and row-level security.
"""

from uuid import uuid4

from sqlalchemy import update
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.session import conversation
from pdos_next.agent.session.models import AgentRun
from pdos_next.agent.session.run_store import KernelStore, record_answers
from pdos_next.agent.session.steering import record_steer
from pdos_next.core.database import tenant_session
from tests.agent.memory.support import finish, scope, start

QUESTIONS = [
    {"id": "use-scenario", "question": "这个锂电池自行车泵主要用在什么场景？",
     "why": "场景决定品类边界。", "allow_free_text": True, "depends_on": [],
     "options": [{"value": "portable", "label": "便携随身/随车补气"},
                 {"value": "garage", "label": "家庭车库或维修店"}]},
    {"id": "region", "question": "首发面向哪个市场？", "why": "决定竞品范围。",
     "allow_free_text": True, "depends_on": [], "options": []},
]


def _state(setup, run_id, state):
    with Session(setup.admin) as session, session.begin():
        session.execute(update(AgentRun).where(AgentRun.id == run_id).values(state=state))


def ask_and_answer(setup, run_id, answers):
    store, bound = KernelStore(setup.engine), scope(setup, run_id)
    store.emit(bound, {"type": "needs_input", "questions": QUESTIONS})
    store.emit(bound, {"type": "run_state", "status": "waiting_input", "error_code": None})
    _state(setup, run_id, "waiting_input")
    with tenant_session(setup.engine, setup.tenant, actor_id=setup.human,
                        requester_id=setup.human, category_id=setup.category) as session:
        record_answers(session, setup.ctx, run_id, answers=answers,
                       idempotency_key=str(uuid4()))
    # The route node emits the question again when it consumes the answer.
    store.emit(bound, {"type": "needs_input", "questions": QUESTIONS})
    store.emit(bound, {"type": "run_state", "status": "running", "error_code": None})
    _state(setup, run_id, "running")


EXPECTED = [
    "本轮问过你：这个锂电池自行车泵主要用在什么场景？ 你的回答：便携随身/随车补气",
    "本轮问过你：首发面向哪个市场？ 你的回答：先按欧洲市场",
]


def test_the_next_turn_and_other_sessions_see_the_answered_questions(setup):
    first, started = start(setup, goal="创建品类\n锂电池自行车泵")
    ask_and_answer(setup, first, {"use-scenario": "portable", "region": "先按欧洲市场"})
    finish(setup, first, status="partial")
    following, _ = start(setup, continue_from_run_id=str(first), goal="你怎么停了")

    with KernelStore(setup.engine).transaction(scope(setup, following)) as (session, run):
        page = conversation.memory(session, run, readers={}, recall=True, dated=True,
                                   boundaries=True)
    [turn] = page["turns"]
    notes = turn["historical_outcome"]["notes"]
    assert [note for note in notes if note.startswith("本轮问过你")] == EXPECTED

    # The same record through conversation.history from a new Session.
    reader, _ = start(setup, goal="上次那个自行车泵定了什么")
    history = Bootstrap(setup.engine).conversation_history(
        scope(setup, reader), {"session_id": started["session_id"], "page_size": 5})
    by_run = {item["run_id"]: item for item in history["turns"]}
    assert [note for note in by_run[str(first)]["historical_outcome"]["notes"]
            if note.startswith("本轮问过你")] == EXPECTED


def test_a_turn_without_questions_adds_no_notes(setup):
    first, _ = start(setup)
    finish(setup, first)
    with KernelStore(setup.engine).transaction(scope(setup, first)) as (session, _run):
        assert conversation.clarifications(session, [_run]) == {}


def test_follow_up_preserves_applied_corrections_in_order_and_excludes_pending_ones(setup):
    first, started = start(setup)
    store = KernelStore(setup.engine)
    bound = scope(setup, first)

    def send(text):
        with tenant_session(setup.engine, setup.tenant, actor_id=setup.human,
                            requester_id=setup.human, category_id=setup.category) as session:
            entry = record_steer(session, setup.ctx, first, text=text, idempotency_key=str(uuid4()))
            return str(entry.id)

    early = send("先按便携场景")
    store.emit(bound, {"type": "steer_applied", "input_ids": [early]})
    ask_and_answer(setup, first, {"use-scenario": "portable", "region": "先按欧洲市场"})
    late = send("市场改为北美")
    # A retried node may emit another applied event for the same inputs.
    store.emit(bound, {"type": "steer_applied", "input_ids": [early, late]})
    send("尚未读到的消息")
    finish(setup, first, status="partial")

    following, _ = start(setup, continue_from_run_id=str(first))
    with store.transaction(scope(setup, following)) as (session, run):
        page = conversation.memory(session, run, readers={})
    reader, _ = start(setup)
    history = Bootstrap(setup.engine).conversation_history(
        scope(setup, reader), {"session_id": started["session_id"]})
    for turns in (page["turns"], history["turns"]):
        prior = next(row for row in turns if row["run_id"] == str(first))
        assert prior["historical_outcome"]["notes"] == [
            "你在本轮处理中补充：先按便携场景", *EXPECTED, "你在本轮处理中补充：市场改为北美",
        ]


def test_the_run_read_gives_the_owner_their_answers_with_the_clicked_labels(setup):
    """D648: a clicked option used to leave nothing in the thread; the run read now carries it."""
    first, _ = start(setup, goal="创建品类\n锂电池自行车泵")
    ask_and_answer(setup, first, {"use-scenario": "portable", "region": "先按欧洲市场"})
    with KernelStore(setup.engine).transaction(scope(setup, first)) as (session, run):
        [answered] = conversation.answered(session, run)
    assert answered["items"] == [
        {"question_id": "use-scenario", "question": "这个锂电池自行车泵主要用在什么场景？",
         "answer": "便携随身/随车补气"},
        {"question_id": "region", "question": "首发面向哪个市场？", "answer": "先按欧洲市场"},
    ]
    assert isinstance(answered["question_sequence"], int) and answered["answered_at"]

    # The re-emitted question after the answer has no answer of its own and is not listed twice.
    unanswered, _ = start(setup)
    with KernelStore(setup.engine).transaction(scope(setup, unanswered)) as (session, run):
        assert conversation.answered(session, run) == []
