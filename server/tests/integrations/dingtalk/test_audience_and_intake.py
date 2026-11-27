"""DingTalk group audience on the shared check and single-message intake (D392, D687).

Offline: no database, no DingTalk call, no model. The group path must use the very
same `agent_delivery.audience_check` as shared threads (P62 第 3 项), withhold
citations when any member is unbound or any source is hidden from any member, and a
direct message with an intake word maps to the thread-excerpt original deterministically.
"""

from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.domain.projects.discussions import agent_delivery
from pdos_next.integrations.dingtalk import audience, intake, projection
from pdos_next.integrations.dingtalk.ports import Members, SingleMessage


class _Session:
    def __init__(self, bindings=(), people=None):
        self._bindings, self._people = list(bindings), people or {}

    def scalars(self, _query):
        return iter(self._bindings)

    def get(self, _model, identity):
        return self._people.get(identity)


def _patch_sessions(monkeypatch, module, session):
    @contextmanager
    def fake(*_args, **_kwargs):
        yield session

    monkeypatch.setattr(module, "tenant_session", fake)


def _setup():
    app = SimpleNamespace(id=uuid4(), service_principal_id=uuid4())
    ctx = SimpleNamespace(tenant_id=uuid4(), category_id=None)
    a, b = uuid4(), uuid4()
    members = Members(app.id, "conv-1", ("ext-a", "ext-b"), True, "v3")
    bindings = [
        SimpleNamespace(external_user_id="ext-a", owner_id=a),
        SimpleNamespace(external_user_id="ext-b", owner_id=b),
    ]
    return app, ctx, members, bindings, a, b


def test_bound_people_requires_every_member_bound(monkeypatch):
    app, ctx, members, bindings, a, b = _setup()
    _patch_sessions(monkeypatch, audience, _Session(bindings))
    assert audience.bound_people(None, ctx, app, members) == sorted({a, b}, key=str)
    _patch_sessions(monkeypatch, audience, _Session(bindings[:1]))
    assert audience.bound_people(None, ctx, app, members) is None
    incomplete = Members(app.id, "conv-1", ("ext-a",), False, "v3")
    assert audience.bound_people(None, ctx, app, incomplete) is None
    other_app = Members(uuid4(), "conv-1", ("ext-a",), True, "v3")
    assert audience.bound_people(None, ctx, app, other_app) is None


def test_group_check_is_the_thread_audience_check(monkeypatch):
    """Every source × every member, the requester skipped, counts only in the receipt."""
    _, ctx, _, _, a, b = _setup()
    seen = []

    @contextmanager
    def person_session(*_args, actor_id, **_kwargs):
        seen.append(actor_id)
        yield SimpleNamespace(person=actor_id)

    monkeypatch.setattr("pdos_next.core.database.tenant_session", person_session)
    hidden_for = {b}
    monkeypatch.setattr(
        "pdos_next.agent.session.conversation_acl.classify",
        lambda s, parts: {
            kind: ("hidden" if s.person in hidden_for else "visible") for kind in parts
        },
    )
    run = SimpleNamespace(requester_id=a, customer_identities=[], data_categories=["internal"])
    manifest = {"dependencies": [{"kind": "artifact", "id": "x"}]}
    covered, receipt = audience.check(None, ctx, run, manifest, [a, b])
    assert covered is False and seen == [b]  # the requester read these in this very run
    assert receipt["uncovered_members"] == 1 and receipt["uncovered_source_kinds"] == ["artifact"]
    assert receipt["result"] == "uncovered"
    hidden_for.clear()
    assert audience.check(None, ctx, run, manifest, [a, b])[0] is True
    # Unverified or missing manifests never pass, and unbound groups never pass.
    assert audience.check(None, ctx, run, None, [a, b])[0] is False
    assert audience.check(None, ctx, run, {**manifest, "unverified": ["web"]}, [a])[0] is False
    assert audience.check(None, ctx, run, manifest, None) == (
        False,
        {"result": "audience_unbound", "audience_size": None},
    )
    assert audience.check.__module__ == audience.__name__
    assert agent_delivery.audience_check.__name__ == "audience_check"


def _answer():
    return projection.Answer(
        "答案正文", ({"citation_id": "c1", "title": "T"},), {"c1": {"id": "x"}}, ("internal",)
    )


@pytest.mark.parametrize("covered", [True, False])
def test_group_citations_need_the_audience_check_and_the_footprint(monkeypatch, covered):
    app, ctx, members, _, a, b = _setup()
    monkeypatch.setattr(audience, "bound_people", lambda *args: [a, b])
    calls = []

    def fake_check(engine, ctx_, run, manifest, people):
        calls.append((run, manifest, people))
        return covered, {}

    monkeypatch.setattr(audience, "check", fake_check)
    people = {
        person: SimpleNamespace(active=True, kind="human") for person in (a, b)
    }
    _patch_sessions(monkeypatch, projection, _Session(people=people))
    monkeypatch.setattr(projection, "current", lambda session, footprint: (dict(footprint), []))
    run, manifest = SimpleNamespace(requester_id=a), {"dependencies": []}
    allowed = projection.group_citations(
        None, ctx, app, members, _answer(), run=run, manifest=manifest
    )
    assert allowed is covered
    assert calls == [(run, manifest, [a, b])]
    # Without the run's manifest the group never gets citations.
    assert projection.group_citations(None, ctx, app, members, _answer()) is False
    # A withheld answer never reaches the audience check.
    withheld = projection.Answer("x", (), {}, ("internal",), "customer_derived")
    assert projection.group_citations(None, ctx, app, members, withheld, run=run) is False


def _message(text, *, kind="direct", mentioned=False):
    return SingleMessage(
        application_id=uuid4(),
        corp_id="corp",
        external_user_id="ext-a",
        message_id="msg-42",
        conversation_kind=kind,
        conversation_id="conv",
        mentioned=mentioned,
        text=text,
        envelope_sha256="a" * 64,
    )


def test_single_message_intake_maps_to_the_thread_excerpt_format():
    sent = datetime(2026, 11, 26, 2, 5, tzinfo=UTC)  # 10:05 Beijing time
    event = _message("进展：泵壳 T1 样件今天到了 12 件\n供方说下周三补齐剩余 8 件")
    text = intake.excerpt(event, "胡工", sent)
    assert text.splitlines() == [
        "钉钉消息摘录：1 条消息。行首是发送时间（北京时间）和发送人，“我”是发这条消息的本人。",
        "[2026-11-26 10:05] 我（胡工）：泵壳 T1 样件今天到了 12 件",
        "[2026-11-26 10:05] 我（胡工）：供方说下周三补齐剩余 8 件",
    ]
    category, product, project = uuid4(), uuid4(), uuid4()
    first = intake.mapping(
        event, sender_name="胡工", received_at=sent, category_id=category,
        product_id=product, product_revision=3, project_id=project, visibility="category",
    )
    again = intake.mapping(
        event, sender_name="胡工", received_at=sent, category_id=category,
        product_id=product, product_revision=3, project_id=project, visibility="category",
    )
    # A redelivered callback maps to the same command: nothing is filed twice.
    assert first == again
    command = first["source_command"]
    assert command["operation"] == "evidence.artifact.register"
    assert command["payload"]["content"] == text
    assert command["payload"]["visibility"] == "category"
    assert command["payload"]["source_label"] == intake.SOURCE_LABEL
    assert first["start"]["skill"] == "progress_intake"
    assert first["start"]["project_id"] == str(project)


@pytest.mark.parametrize(
    "event",
    [
        _message("泵壳样件今天到了"),  # no intake word: an ordinary question to 小Pai
        _message("进展：   "),  # nothing after the word
        _message("进展：样件到了", kind="group", mentioned=True),  # others' words around it
    ],
)
def test_non_intake_messages_map_to_nothing(event):
    sent = datetime(2026, 11, 26, tzinfo=UTC)
    assert intake.excerpt(event, "胡工", sent) is None
    assert intake.mapping(
        event, sender_name="胡工", received_at=sent, category_id=uuid4(), product_id=uuid4(),
        product_revision=1, project_id=uuid4(), visibility="private",
    ) is None


def test_oversize_message_is_not_mapped():
    event = _message("记一下：" + "很长" * 12000)
    assert intake.excerpt(event, "胡工", datetime(2026, 11, 26, tzinfo=UTC)) is None
