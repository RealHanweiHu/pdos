"""Personal category T1 in the marked PostgreSQL fixture; synthetic model ledger only."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap, RuntimePorts
from pdos_next.agent.domain_bindings.host import BoundHost, KernelAdapters
from pdos_next.agent.kernel.bindings import ReadSource, SkillBinding, execution_key
from pdos_next.agent.kernel.disclosure import disclosure, skill_operations
from pdos_next.agent.research.types import ReadPage, Snapshot
from pdos_next.agent.session.model_binding import ModelBinding
from pdos_next.agent.session.models import (
    AgentEvent,
    AgentSession,
    PublicWebSnapshot,
    TenantSkillEnablement,
)
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.agent.subtasks.research_adapter import ResearchArtifacts
from pdos_next.agent.subtasks.research_read_ledger import page_result
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Audit, Category, Grant, Outbox, Receipt, RequestKey
from pdos_next.core.service import digest
from pdos_next.domain.categories.preproject.category_creation_models import (
    CategoryCreationConfirmation,
)
from pdos_next.domain.categories.preproject.category_models import KnowledgeEntry, ParameterVersion
from tests.agent.kernel.test_execution_binding import ledger


def personal_fixture(
    setup, tmp_path, *, sources=True, knowledge=None, goal="合成个人新品类研究", quote="公共证据 💡"
):
    f = ledger()
    f.scope = replace(
        f.scope,
        tenant_id=setup.tenant,
        requester_id=setup.human,
        writer_id=setup.agent,
        category_id=None,
        product_id=None,
        proposal_id=None,
    )
    for name in (
        "tenant_id",
        "requester_id",
        "writer_id",
        "category_id",
        "product_id",
        "proposal_id",
    ):
        setattr(f.run, name, getattr(f.scope, name))
    f.run.trigger, f.run.goal = f.scope.trigger, goal
    f.run.intent_key, f.run.intent_digest = str(uuid4()), digest(str(uuid4()))
    f.run.read_sources = []
    skill = f.catalog._skills["category_framing"]
    bound = SkillBinding(
        key=skill.key, version=skill.version, digest=skill.digest, load_event_id=uuid4()
    )
    binding = ModelBinding(
        model_version=f.route.version,
        model_route_digest=f.route.digest,
        tool_definitions_digest=digest(
            disclosure(f.registry, "main", skill_operations([skill]), scope=f.run)
        ),
        prompt_digest=digest("prefix"),
        isolation="main",
        cancel_epoch=0,
        loaded_skills=(bound,),
    )
    f.run.versions = {
        "model_version": f.route.version,
        "model_route_digest": f.route.digest,
        "tool_definitions": {
            "main": binding.tool_definitions_digest,
            "research": digest(f.registry.definitions("research")),
        },
        "prompt_prefixes": {"main": binding.prompt_digest, "research": digest("research prefix")},
    }
    with tenant_session(setup.admin, setup.tenant, actor_id=setup.human) as session:
        session.expire_on_commit = False
        session.add(
            AgentSession(
                id=f.scope.session_id,
                tenant_id=setup.tenant,
                owner_id=setup.human,
                category_id=None,
            )
        )
        session.flush()
        session.add(f.run)
        session.flush()
        session.add_all(
            [
                TenantSkillEnablement(
                    tenant_id=setup.tenant,
                    skill_key=skill.key,
                    enabled=True,
                    pilot=False,
                    qualification_revoked=True,
                ),
                AgentEvent(
                    id=bound.load_event_id,
                    tenant_id=setup.tenant,
                    run_id=f.run.id,
                    sequence=1,
                    body={
                        "type": "skill_loaded",
                        "key": bound.key,
                        "version": bound.version,
                        "digest": bound.digest,
                        "isolation": "main",
                    },
                ),
            ]
        )
    f.store = KernelStore(setup.engine)

    def current(scope):
        with f.store.transaction(scope) as (session, _):
            f.store.authority(session, scope)

    f.artifacts = ResearchArtifacts(tmp_path / "research", current=current)
    f.bootstrap = Bootstrap(setup.engine, ports=RuntimePorts(research_artifacts=f.artifacts))
    f.bootstrap.route = lambda *_: f.route
    f.spec = f.bootstrap.registry.get("category.create")
    f.arguments = {
        "key": "synthetic-" + uuid4().hex,
        "name": "合成品类",
        "purpose": "明确范围",
        "groups": {
            "knowledge": knowledge if knowledge is not None else [
                {"kind": "boundary", "content": {"definition": "范围"}},
            ],
            "parameters": [
                {
                    "key": "pressure",
                    "name": "压力",
                    "value_type": "number",
                    "direction": "higher",
                    "change_note": "合成初始参数",
                }
            ],
        },
    }
    if sources:
        body = f"Header\r\n{quote} repeat repeat\r\nUnread tail"
        f.snapshot = Snapshot(
            uuid4(),
            "https://example.test/article",
            "https://example.test/article",
            "Synthetic",
            "",
            datetime(2026, 10, 11, tzinfo=UTC),
            body,
            sha256(body.encode()).hexdigest(),
            "synthetic",
            "public_web",
        )
        research = replace(f.scope, isolation="research")
        f.artifacts.save_snapshot(research, f.snapshot)
        read_args = {"url": f.snapshot.url, "cursor": 8}
        read_binding = ModelBinding(
            model_version=f.route.version,
            model_route_digest=f.route.digest,
            tool_definitions_digest=f.run.versions["tool_definitions"]["research"],
            prompt_digest=f.run.versions["prompt_prefixes"]["research"],
            isolation="research",
            cancel_epoch=0,
        )
        model, _ = f.store.claim(
            research,
            "synthetic-read-model:" + str(uuid4()),
            "model",
            {},
            execution_binding=read_binding.model_dump(mode="json"),
        )
        f.store.settle(
            research, model, result={"calls": [{"name": "research.read", "arguments": read_args}]}
        )
        end = body.index("\r\n", 8)
        page = page_result(ReadPage(f.snapshot, f"chars:8:{end}", body[8:end], end))
        host = BoundHost(
            f.store,
            KernelAdapters(
                route_for=lambda *_: f.route,
                project_context=lambda *_: {},
                verify_result=lambda *a: a[1],
                prepare_candidate=lambda *_: None,
                execute_command=lambda *_: None,
                tool_registry=f.registry,
                read_tools={"research.read": lambda *_: page},
            ),
        )
        actual = host.read(
            research,
            f.registry.get("research.read"),
            read_args,
            execution_key(f.run.id, model, 0),
            source=ReadSource(model_call_id=model, response_index=0),
        )
        f.read_id = UUID(actual["execution_ref"]["call_id"])
        f.arguments["groups"]["snapshot_refs"] = [
            {"call_id": str(f.read_id), "content_hash": f.snapshot.content_hash}
        ]
        f.arguments["groups"]["knowledge"][0]["source_refs"] = [
            {
                "type": "snapshot",
                "id": str(f.snapshot.id),
                "version": 1,
                "line": 2,
                "quote": quote,
            }
        ]
    f.model_id, _ = f.store.claim(
        f.scope,
        "synthetic-category-model:" + str(uuid4()),
        "model",
        {},
        execution_binding=binding.model_dump(mode="json"),
    )
    f.store.settle(
        f.scope, f.model_id, result={"calls": [{"name": f.spec.name, "arguments": f.arguments}]}
    )
    f.key = execution_key(f.run.id, f.model_id, 0)
    f.candidate = f.bootstrap.prepare_candidate(f.scope, f.spec, f.arguments, f.key)
    return f


def adopted(setup, f, *, omit=()):
    payload = deepcopy(f.candidate["payload"])
    payload["deidentified_confirmed"] = True
    for group in omit:
        payload["groups"][group] = []
    preview = setup.client.post("/v1/categories/preview", headers=setup.headers, json=payload)
    assert preview.status_code == 200, preview.json()
    payload["confirmation_token"] = preview.json()["confirmation_token"]
    diagnostics = []

    def record_error(context):
        diagnostics.append(str(context.original_exception))

    event.listen(setup.engine, "handle_error", record_error)
    try:
        response = setup.client.post("/v1/categories", headers=setup.headers, json=payload)
    finally:
        event.remove(setup.engine, "handle_error", record_error)
    assert response.status_code == 201, (response.json(), diagnostics)
    return response.json(), payload


def counts(setup):
    with Session(setup.admin) as session:
        return tuple(
            session.scalar(
                select(func.count()).select_from(model).where(model.tenant_id == setup.tenant)
            )
            for model in (
                Category,
                KnowledgeEntry,
                ParameterVersion,
                PublicWebSnapshot,
                Receipt,
                Audit,
                Outbox,
                RequestKey,
            )
        )


def test_blank_segment_region_survives_candidate_and_human_confirmation(setup, tmp_path):
    f = personal_fixture(setup, tmp_path, sources=False, knowledge=[
        {"kind": "segment", "content": {"segment": "试用人群", "regions": ""}},
    ])
    assert f.candidate["requires_human"]
    assert f.arguments["groups"]["knowledge"][0]["content"]["regions"] == ""
    assert f.candidate["payload"]["groups"]["knowledge"][0]["content"]["regions"] == []
    receipt, _ = adopted(setup, f)
    assert receipt["result"]["groups"]["knowledge"][0]["content"]["regions"] == []


def test_personal_candidate_actual_t1_sources_signature_and_replay(setup, tmp_path):
    f = personal_fixture(setup, tmp_path)
    assert f.bootstrap.prepare_candidate(f.scope, f.spec, f.arguments, f.key) == f.candidate
    response = setup.client.get(
        f"/v1/personal/agent-runs/{f.run.id}/events", headers=setup.headers,
    )
    assert response.status_code == 200, response.json()
    event_view = next(item for item in response.json()["items"]
                      if item["event"]["type"] == "category_candidate")
    assert event_view["public_sources"] == [{
        "read_call_id": str(f.read_id), "snapshot_id": str(f.snapshot.id),
        "title": f.snapshot.title, "url": f.snapshot.final_url,
    }]
    assert "public_sources" not in event_view["event"]
    before = counts(setup)
    receipt, payload = adopted(setup, f)
    after = counts(setup)
    # Category creation and the registered policy original have separate audit trails.
    assert tuple(b - a for a, b in zip(before, after, strict=True)) == (1, 1, 1, 1, 2, 2, 2, 1)
    category_id = UUID(receipt["subject_id"])
    with Session(setup.admin) as session:
        category = session.get(Category, category_id)
        assert category.created_by_run_id == f.run.id and category.owner_id == setup.human
        for cls in (KnowledgeEntry, ParameterVersion):
            row = session.scalar(select(cls).where(cls.category_id == category_id))
            assert row.origin == "ai_draft" and row.run_id == f.run.id
            assert row.writer_id == setup.agent and row.confirmed_by == setup.human
        snapshot = session.get(PublicWebSnapshot, f.snapshot.id)
        assert snapshot.category_id == category_id and snapshot.markdown == f.snapshot.markdown
        assert snapshot.registered_by_run_id == f.run.id
        assert (
            session.scalar(
                select(Grant.id).where(
                    Grant.category_id == category_id, Grant.principal_id == setup.agent
                )
            )
            is None
        )
        persisted = session.get(Receipt, UUID(receipt["id"]))
        assert persisted.agent_run_id is None and persisted.result["proof_version"] == 1
        assert persisted.result["groups_digest"] == digest(payload["groups"])
    replay = setup.client.post("/v1/categories", headers=setup.headers, json=payload)
    assert replay.status_code == 201 and replay.json() == receipt
    assert counts(setup) == after


@pytest.mark.parametrize(
    "omit", [("knowledge",), ("parameters",), ("knowledge", "parameters", "snapshot_refs")]
)
def test_personal_candidate_whole_groups_may_be_omitted(setup, tmp_path, omit):
    f = personal_fixture(setup, tmp_path)
    receipt, payload = adopted(setup, f, omit=omit)
    assert receipt["result"]["groups"] == payload["groups"]


@pytest.mark.parametrize(
    "change", ["wrong_person", "name", "partial_group", "unread_quote", "cancelled"]
)
def test_actual_candidate_rejects_changed_identity_content_or_sources(setup, tmp_path, change):
    f = personal_fixture(setup, tmp_path)
    payload, headers = deepcopy(f.candidate["payload"]), setup.headers
    payload["deidentified_confirmed"] = True
    if change == "wrong_person":
        headers = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    elif change == "name":
        payload["name"] += "changed"
    elif change == "partial_group":
        payload["groups"]["parameters"][0]["name"] += "changed"
    elif change == "unread_quote":
        payload["groups"]["knowledge"][0]["source_refs"][0]["quote"] = "Unread tail"
    else:
        with f.store.transaction(f.scope, lock=True) as (_, run):
            run.state = "cancelled"
            run.cancel_epoch += 1
    before = counts(setup)
    response = setup.client.post("/v1/categories/preview", headers=headers, json=payload)
    assert response.status_code != 200
    assert counts(setup) == before


def test_category_transaction_failure_rolls_back_every_fact_and_confirmation(setup, tmp_path):
    f = personal_fixture(setup, tmp_path)
    payload = deepcopy(f.candidate["payload"])
    payload["deidentified_confirmed"] = True
    preview = setup.client.post("/v1/categories/preview", headers=setup.headers, json=payload)
    assert preview.status_code == 200
    payload["confirmation_token"] = preview.json()["confirmation_token"]
    before = counts(setup)

    def fail(session, *_):
        if any(isinstance(row, Outbox) and row.tenant_id == setup.tenant for row in session.new):
            raise RuntimeError("synthetic category outbox failure")

    event.listen(Session, "before_flush", fail)
    try:
        with pytest.raises(RuntimeError, match="category outbox"):
            setup.client.post("/v1/categories", headers=setup.headers, json=payload)
    finally:
        event.remove(Session, "before_flush", fail)
    assert counts(setup) == before
    with Session(setup.admin) as session:
        confirmation = session.scalar(
            select(CategoryCreationConfirmation).where(
                CategoryCreationConfirmation.token_hash == digest(payload["confirmation_token"])
            )
        )
        assert not confirmation.consumed
    assert (
        setup.client.post("/v1/categories", headers=setup.headers, json=payload).status_code == 201
    )


def test_sql_cannot_insert_ai_category_without_actual_receipt_or_change_run_identity(
    setup, tmp_path
):
    f = personal_fixture(setup, tmp_path, sources=False)
    with pytest.raises(DBAPIError):
        with tenant_session(setup.engine, setup.tenant, actor_id=setup.human) as session:
            session.add(
                Category(
                    tenant_id=setup.tenant,
                    owner_id=setup.human,
                    key="forged-" + uuid4().hex,
                    name="forged",
                    purpose="forged",
                    created_by_run_id=f.run.id,
                )
            )
    receipt, _ = adopted(setup, f)
    with pytest.raises(DBAPIError):
        with tenant_session(
            setup.engine,
            setup.tenant,
            actor_id=setup.human,
            category_id=UUID(receipt["subject_id"]),
        ) as session:
            row = session.get(Category, UUID(receipt["subject_id"]))
            row.created_by_run_id = None
            session.flush()


def test_editorial_fields_are_signed_applied_and_available_for_revision(setup, tmp_path):
    from pdos_next.agent.domain_bindings.category_revision import prepare_revision
    from pdos_next.agent.session.api import StartInput
    from pdos_next.core.service import Context

    f = personal_fixture(setup, tmp_path)
    payload = deepcopy(f.candidate["payload"])
    edits = {
        "name": payload["name"],
        "purpose": payload["purpose"],
        "changes": [
            {"group": "knowledge", "index": 0, "field": "includes", "value": ["电动桨板泵"]},
            {"group": "parameters", "index": 0, "field": "method", "value": "从空板充至额定压力"},
        ],
    }
    payload.update(deidentified_confirmed=True, human_edits=edits)
    view = setup.client.post("/v1/categories/preview", headers=setup.headers, json=payload)
    assert view.status_code == 200, view.text
    result = view.json()["payload"]["groups"]
    assert result["knowledge"][0]["content"]["includes"] == ["电动桨板泵"]
    assert result["parameters"][0]["method"] == edits["changes"][1]["value"]
    start = StartInput(
        goal="把测试条件讲清楚",
        idempotency_key=str(uuid4()),
        category_revision={
            "run_id": f.run.id,
            "candidate_digest": payload["candidate_digest"],
            "human_edits": edits,
        },
    )
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, requester_id=setup.human
    ) as s:
        ctx = Context(setup.tenant, setup.human, setup.human)
        s.info["category_candidate_owner"] = f.bootstrap
        baseline = prepare_revision(s, ctx, start)
        assert "从空板充至额定压力" in baseline and f.snapshot.final_url in baseline
    accepted = setup.client.post(
        "/v1/personal/agent-runs", headers=setup.headers, json=start.model_dump(mode="json")
    )
    assert accepted.status_code == 202, accepted.text
    from pdos_next.agent.domain_bindings.execution import scope_for_run
    from pdos_next.agent.session.models import AgentRun

    with Session(setup.admin) as s:
        revision_run = s.get(AgentRun, UUID(accepted.json()["run_id"]))
        revision_scope = scope_for_run(revision_run)
        assert revision_run.goal == start.goal
        assert (
            revision_run.versions["category_revision"]["candidate_digest"]
            == payload["candidate_digest"]
        )
    context = f.bootstrap.project_context(revision_scope, start.goal)
    assert "从空板充至额定压力" in context["goal"] and f.snapshot.final_url in context["goal"]
    payload["confirmation_token"] = view.json()["confirmation_token"]
    forged = deepcopy(payload)
    forged["human_edits"]["changes"][1]["value"] = "其他条件"
    assert (
        setup.client.post("/v1/categories", headers=setup.headers, json=forged).status_code != 201
    )
    invalid = deepcopy(payload)
    invalid["human_edits"]["changes"][0]["field"] = "source_refs"
    assert (
        setup.client.post("/v1/categories/preview", headers=setup.headers, json=invalid).status_code
        == 422
    )
    diagnostics = []

    def report(failure):
        diagnostics.append(str(failure.original_exception))

    event.listen(setup.engine, "handle_error", report)
    try:
        saved = setup.client.post("/v1/categories", headers=setup.headers, json=payload)
    finally:
        event.remove(setup.engine, "handle_error", report)
    assert saved.status_code == 201, (saved.text, diagnostics)
    receipt = saved.json()["result"]
    assert receipt["groups"] == result and receipt["edited_by"] == str(setup.human)
    with Session(setup.admin) as s:
        k = s.get(KnowledgeEntry, UUID(receipt["knowledge"][0]["entry_id"]))
        assert (
            k.content["includes"] == ["电动桨板泵"] and k.source_refs[0]["quote"] == "公共证据 💡"
        )


def test_stopped_draft_keeps_personal_edits_without_reopening_or_adopting_run(setup, tmp_path):
    from pdos_next.agent.session.models import AgentRun

    f = personal_fixture(setup, tmp_path, sources=False)
    with Session(setup.admin) as s, s.begin():
        run = s.get(AgentRun, f.run.id)
        run.state = "cancelled"
        run.cancel_epoch += 1
    root = f"/v1/personal/agent-runs/{f.run.id}"
    digest_value = f.candidate["payload"]["candidate_digest"]
    edits = {
        "name": "本人修订",
        "purpose": "核对已结束的工作",
        "changes": [
            {"group": "parameters", "index": 0, "field": "method", "value": "修改测试方法"}
        ],
    }
    request = {"candidate_digest": digest_value, "expected_revision": 0, "human_edits": edits}
    saved = setup.client.post(root + "/category-draft-edits", headers=setup.headers, json=request)
    assert saved.status_code == 200, saved.text
    assert (
        setup.client.post(
            root + "/category-draft-edits", headers=setup.headers, json=request
        ).json()
        == saved.json()
    )
    conflict = setup.client.post(
        root + "/category-draft-edits",
        headers=setup.headers,
        json={**request, "human_edits": {**edits, "name": "另一个版本"}},
    )
    assert conflict.status_code == 409
    restored = setup.client.get(root + "/events", headers=setup.headers).json()
    assert restored["status"] == "cancelled"
    assert (
        next(e for e in restored["items"] if e["event"]["type"] == "category_candidate")[
            "working_copy"
        ]
        == saved.json()
    )
    revision = setup.client.post(
        "/v1/personal/agent-runs",
        headers=setup.headers,
        json={
            "goal": "请根据草案修订",
            "idempotency_key": str(uuid4()),
            "category_revision": {
                "run_id": str(f.run.id),
                "candidate_digest": digest_value,
                "human_edits": edits,
            },
        },
    )
    assert revision.status_code == 202, revision.text
    assert revision.json()["run_id"] != str(f.run.id)
    payload = {**f.candidate["payload"], "human_edits": edits, "deidentified_confirmed": True}
    assert (
        setup.client.post("/v1/categories/preview", headers=setup.headers, json=payload).status_code
        != 200
    )


def test_discuss_open_draft_in_its_session_without_confirming_it(setup, tmp_path):
    from pdos_next.agent.session.models import AgentRun

    f = personal_fixture(setup, tmp_path, sources=False)
    with Session(setup.admin) as s, s.begin():
        s.get(AgentRun, f.run.id).state = "waiting_input"
    revision = {
        "run_id": str(f.run.id),
        "candidate_digest": f.candidate["payload"]["candidate_digest"],
        "human_edits": {"name": "手动修订的名称", "purpose": "核对指标"},
    }
    root = "/v1/personal/agent-runs"
    message = {
        "goal": "这个指标怎么测？",
        "session_id": str(f.scope.session_id),
        "category_revision": revision,
        "memory_turn_off": True,
        "idempotency_key": str(uuid4()),
    }
    other = {**message, "idempotency_key": str(uuid4()), "session_id": str(uuid4())}
    assert setup.client.post(root, headers=setup.headers, json=other).status_code == 403
    result = setup.client.post(root, headers=setup.headers, json=message)
    assert result.status_code == 202, result.text
    child = result.json()["run_id"]
    assert result.json()["session_id"] == message["session_id"]
    assert setup.client.post(root, headers=setup.headers, json=message).json()["run_id"] == child
    duplicate = {**message, "idempotency_key": str(uuid4())}
    assert setup.client.post(root, headers=setup.headers, json=duplicate).status_code == 409
    with Session(setup.admin) as s, s.begin():
        assert s.get(AgentRun, f.run.id).state == "waiting_input"
        edits = s.get(AgentRun, UUID(child)).versions["category_revision"]["human_edits"]
        assert edits["name"] == "手动修订的名称"
        s.get(AgentRun, UUID(child)).state = "completed"
    origin = setup.client.get(f"{root}/{f.run.id}", headers=setup.headers).json()
    turn = setup.client.get(f"{root}/{child}", headers=setup.headers).json()
    assert origin["conversation"]["next_run_id"] == child
    assert turn["conversation"]["previous_run_id"] == str(f.run.id)
    again = {**message, "continue_from_run_id": child, "idempotency_key": str(uuid4())}
    del again["session_id"]
    response = setup.client.post(root, headers=setup.headers, json=again)
    assert response.status_code == 202, response.text
    assert response.json()["continued_from_id"] == child
    assert response.json()["session_id"] == message["session_id"]

def test_competitor_analysis_is_saved_and_research_choice_survives_revision(setup, tmp_path):
    from pdos_next.agent.session.models import AgentRun

    quote = "Example X uses a 12 V car outlet."
    content = {"brand": "Example", "model": "X", "observation": "使用车载 12 V 插座供电",
               "comparison": "适合车旁补气，离车使用时需另配电源。"}
    f = personal_fixture(setup, tmp_path, goal="创建品类并调研竞品\n车载气泵", quote=quote,
                         knowledge=[{"kind": "competitor", "content": content}])
    data = f.candidate["payload"]
    row = data["groups"]["knowledge"][0]
    assert row["source_refs"][0]["quote"] == quote
    assert row["content"]["observation"] == content["observation"]
    revision = setup.client.post(
        "/v1/personal/agent-runs",
        headers=setup.headers,
        json={
            "goal": "修订适用场景",
            "idempotency_key": str(uuid4()),
            "category_revision": {
                "run_id": str(f.run.id),
                "candidate_digest": data["candidate_digest"],
            },
        },
    )
    assert revision.status_code == 202, revision.text
    with Session(setup.admin) as s:
        child = s.get(AgentRun, UUID(revision.json()["run_id"]))
        assert child.versions["category_research_required"] is True
    receipt, _ = adopted(setup, f)
    with Session(setup.admin) as s:
        saved = s.get(KnowledgeEntry, UUID(receipt["result"]["knowledge"][0]["entry_id"]))
        assert saved.content["comparison"] == content["comparison"]
        assert saved.source_refs[0]["quote"] == quote
