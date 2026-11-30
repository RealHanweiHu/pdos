"""Actual model/read bindings and registered graphs with an offline synthetic provider."""

import json
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap, RuntimePorts
from pdos_next.agent.domain_bindings.host import BoundHost
from pdos_next.agent.domain_bindings.primitive_facades import resolve_call_target
from pdos_next.agent.kernel.types import ModelTurn, ToolCall
from pdos_next.agent.session.models import AgentToolCall
from pdos_next.agent.session.run_store import create_run
from pdos_next.agent.subtasks.assistant_extract_profile import AssistantExtractProfile
from pdos_next.agent.subtasks.research_adapter import ResearchArtifacts
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Artifact, Grant
from pdos_next.errors import DomainError
from pdos_next.providers.types import ProviderUsage
from tests.agent.enterprise_search.test_retrieval_pg import index, register
from tests.agent.kernel.graph_inline import advance
from tests.agent.kernel.test_gateway import configured_route
from tests.categories.preproject.test_g0 import post, request


class SyntheticClient:
    def __init__(self, *, after_extract=None, forged=False, alternate_shape=False):
        self.calls, self.child_calls, self.messages = 0, 0, []
        self.after_extract, self.forged = after_extract, forged
        self.alternate_shape = alternate_shape

    def close(self):
        pass

    def turn(self, _route, **kwargs):
        from pdos_agent_runtime.graph import in_registered_agent_graph

        assert in_registered_agent_graph()
        self.calls += 1
        messages = kwargs["messages"]
        names = {row["name"] for row in kwargs["tools"]}
        values = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
        self.messages.append((names, deepcopy(messages)))
        if names == {"assistant.passage.read", "result.read"}:
            self.child_calls += 1
            context = json.loads(messages[0]["content"])["context"]
            cid = context["citation_id"]
            if not values or values[-1].get("next_cursor") is not None:
                cursor = values[-1]["next_cursor"] if values else 0
                return ModelTurn(
                    calls=(
                        ToolCall(
                            id="synthetic-child-read",
                            name="assistant.passage.read",
                            arguments={"citation_id": cid, "cursor": cursor, "page_chars": 2000},
                        ),
                    ),
                    usage=ProviderUsage(10, 2),
                )
            payload = {
                "rows": [
                    {"citation_id": cid, "statement": "措施为更换密封圈。", "quote": "更换密封圈"}
                ]
            }
        else:
            assert "assistant.passage.read" not in names and "evidence.artifact.read" not in names
            assert "RAW_ONLY_CHILD_MARKER" not in str(messages)
            if not values:
                name, arguments = "assistant.search", {"query": "漏气"}
                if "workspace.search" in names:
                    name, arguments = "workspace.search", {"kind": "enterprise", **arguments}
                return ModelTurn(
                    calls=(ToolCall(id="synthetic-search", name=name, arguments=arguments),),
                    usage=ProviderUsage(10, 2),
                )
            if "items" in values[-1]:
                if not values[-1]["items"]:
                    payload = {"assistant": {"citation_ids": [], "sources": ["forged"]}}
                else:
                    return ModelTurn(
                        calls=(
                            ToolCall(
                                id="synthetic-extract",
                                name="assistant.extract",
                                arguments={"citation_ids": [values[-1]["items"][0]["citation_id"]]},
                            ),
                        ),
                        usage=ProviderUsage(10, 2),
                    )
            else:
                if self.after_extract:
                    self.after_extract()
                ids = [row["citation_id"] for row in values[-1].get("rows", [])]
                payload = {
                    "assistant": {
                        "citation_ids": [str(uuid4())] if self.forged else list(dict.fromkeys(ids)),
                        "sources": [{"title": "MODEL_FORGED_SOURCE"}],
                        "matched_count": 999,
                    }
                }
        schema_props = (kwargs.get("output_schema") or {}).get("properties") or {}
        if "rows" in payload and "rows" in schema_props:
            return ModelTurn(structured=payload, usage=ProviderUsage(10, 2))
        if self.alternate_shape:
            if "rows" in payload:
                payload = {"result": payload}
            else:
                payload["citation_ids"] = payload["assistant"].pop("citation_ids")
        return ModelTurn(
            structured={
                "status": "completed",
                "summary": "参考固定记录：更换密封圈。",
                "result": payload,
                "questions": [],
                "unfinished": [],
            },
            usage=ProviderUsage(10, 2),
        )


def fixture(
    setup, client, *, session_id=None, continued_from_id=None, project_id=None,
    product_id=None, read_sources=()
):
    owner = Bootstrap(
        setup.engine, ports=RuntimePorts(provider_client=client, preload=lambda _: ())
    )
    # This synthetic route exercises the complete disclosed tool/schema surface.
    # Unknown production routes retain the conservative 32k admission guard.
    owner.route_for = lambda _scope: replace(configured_route(), context_window_tokens=200_000)
    owner.provider_for = lambda *_args: "synthetic-assistant-no-egress"
    ctx = setup.ctx if project_id or read_sources else replace(setup.ctx, category_id=None)
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=setup.human,
        requester_id=setup.human,
        category_id=ctx.category_id,
    ) as session:
        binding = None
        if read_sources:
            from pdos_next.agent.session.api import StartInput

            binding = owner.binding_for(session, ctx, StartInput(
                goal="比较明确选择的固定资料", idempotency_key=str(uuid4()),
                product_id=product_id,
                sources=[{key: value for key, value in ref.items() if key != "product_id"}
                         for ref in read_sources],
            ))
        run = create_run(
            session,
            ctx,
            goal="以前漏气怎么处理？",
            writer_id=setup.agent,
            intent_key=str(uuid4()),
            token_limit=2_000_000,
            data_categories=binding.data_categories if binding else ("internal",),
            private_context=binding.private_context if binding else False,
            customer_identities=binding.customer_identities if binding else (),
            session_id=session_id,
            continued_from_id=continued_from_id,
            product_id=setup.product if project_id else product_id,
            project_id=project_id,
            read_sources=binding.read_sources if binding else read_sources,
        )
        identity = run.id
    scope = owner.store.scope(
        tenant_id=setup.tenant,
        requester_id=setup.human,
        writer_id=setup.agent,
        category_id=ctx.category_id,
        run_id=identity,
    )
    adapters = replace(
        owner.adapters(), cost_required=False,
        subtask_artifacts=ResearchArtifacts(setup.tmp_path, current=owner.store.current),
    )
    host = BoundHost(owner.store, adapters)
    adapter = owner._assistant_adapter
    # Only accounting is synthetic; the child retains the actual registry, read
    # bindings, gateway, source checks, server rows and production graph.
    adapter.graph = AssistantExtractProfile(host, adapter)
    from pdos_next.agent.subtasks.assistant_compare_profile import AssistantCompareProfile

    adapter.comparison_graph = AssistantCompareProfile(host, adapter)
    return owner, scope, host, adapter


def execute(owner, scope, host):
    engine = owner.store.engine
    with patch.object(engine, "_pdos_agent_kernel_adapters", host.adapters, create=True):
        terminal = advance(engine, {
            "tenant_id": str(scope.tenant_id), "actor_id": str(scope.requester_id),
            "requester_id": str(scope.requester_id), "subject_id": str(scope.run_id),
            "category_id": str(scope.category_id) if scope.category_id else "",
        })
    with owner.store.transaction(scope) as (_session, run):
        return run.result if run.result is not None else terminal


@pytest.mark.parametrize("alternate_shape", [False, True])
def test_actual_search_citation_isolated_extract_and_server_answer_are_replayable(
    setup, alternate_shape
):
    identity = register(
        setup, "D16 气密记录", "接口漏气。措施：更换密封圈。\nRAW_ONLY_CHILD_MARKER\n"
    )
    index(setup, identity)
    client = SyntheticClient(alternate_shape=alternate_shape)
    owner, scope, host, adapter = fixture(setup, client)
    output = execute(owner, scope, host)
    assert output["status"] == "completed", output
    assert "assistant" in output["result"], [
        row["content"]
        for _names, messages in client.messages
        for row in messages
        if row["role"] == "tool"
    ]
    answer = output["result"]["assistant"]
    assert answer["kind"] == "enterprise" and answer["lookup"] == "cited"
    assert answer["matched_count"] == 1 and answer["sources"][0]["quote"] == "更换密封圈"
    assert answer["sources"][0]["source_id"] == str(identity)
    assert "MODEL_FORGED_SOURCE" not in str(output)
    assert client.calls == 5 and client.child_calls == 2
    with owner.store.transaction(scope) as (session, _run):
        calls = session.scalars(
            select(AgentToolCall).where(
                AgentToolCall.run_id == scope.run_id,
                AgentToolCall.state == "completed",
            )
        ).all()
        search = next(row for row in calls
                      if resolve_call_target(session, row)[0] == "assistant.search")
        extraction = next(row for row in calls if row.tool == "assistant.extract")
        saved_search, saved_extract = deepcopy(search.result), deepcopy(extraction.result)
        assert all(row.execution_binding["kind"] in {"read", "model"} for row in calls)
        raw = next(row for row in calls if row.tool == "assistant.passage.read")
        assert raw.execution_binding["isolation"] == "assistant_extract"
        assert "RAW_ONLY_CHILD_MARKER" in raw.result["text"]
    assert adapter.restore_search(scope, {}, saved_search) == saved_search
    assert (
        adapter.restore_extract(scope, {"citation_ids": answer["citation_ids"]}, saved_extract)
        == saved_extract
    )
    assert client.calls == 5
    url = answer["sources"][0]["url"].removeprefix("/api")
    viewed = setup.client.get(url, headers=setup.headers, params={"page_chars": 20})
    assert viewed.status_code == 200 and len(viewed.json()["text"]) <= 20, viewed.text
    assert (
        setup.client.get(
            url, headers={"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
        ).status_code
        == 403
    )
    assert (
        setup.client.get(
            url, headers=setup.headers, params={"tenant_id": str(setup.tenant)}
        ).status_code
        == 422
    )
    assert client.calls == 5  # Opening a source has no model side effect.
    saved = setup.client.get(f"/v1/personal/agent-runs/{scope.run_id}", headers=setup.headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["result"]["result"]["assistant"] == answer
    with pytest.raises(DomainError):
        adapter.passage(scope, {"citation_id": answer["citation_ids"][0]})
    other_owner, other, _other_host, other_adapter = fixture(setup, SyntheticClient())
    with pytest.raises(DomainError):
        other_adapter._selected(other, [UUID(answer["citation_ids"][0])])
    other_owner.store.current(other)
    with pytest.raises(DomainError) as failure:
        adapter.guard_action(scope, "category.knowledge.add")
    assert failure.value.detail["reason_key"] == "assistant_source_carry_required"
    with pytest.raises(DomainError) as denied:
        adapter.guard_action(scope, "category.create")
    refused = {"tool": "category.create", "tier": "T1", "value": {"error": denied.value.payload()}}
    verified = owner.verify_result(scope, output, [refused, refused])
    assert verified["status"] == "partial"
    assert verified["result"]["category_draft_needs_sources"] is True
    assert "当前对话选择" in verified["unfinished"][-1]
    assert verified["summary"].startswith("尚未生成可确认的品类草稿")
    from tests.agent.memory import support

    continued, _ = support.start(
        setup, personal=True, goal="按所选资料继续起草", continue_from_run_id=str(scope.run_id),
        sources=[{"artifact_id": str(identity), "expected_revision": 1}],
    )
    continued_scope = support.scope(setup, continued, personal=True)
    with owner.store.transaction(continued_scope) as (_, child):
        assert child.session_id == scope.session_id and child.continued_from_id == scope.run_id
        assert any(ref["artifact_id"] == str(identity) for ref in child.read_sources)
    owner.project_context(continued_scope, "按所选资料继续起草")
    carried, _ = adapter._carried(continued_scope)
    assert any(item["source_id"] == str(identity) for item in carried.values())
    adapter.guard_action(continued_scope, "category.create")


def test_structured_knowledge_extract_uses_no_child_model_and_no_match_has_real_state(
    setup, monkeypatch, tmp_path,
):
    from tests.agent.kernel.xiaopai_graph_plugin_harness import finish_search_with_worker

    monkeypatch.setenv("PDOS_OBJECT_ROOT", str(tmp_path))
    response = post(
        setup,
        request(
            setup,
            "category.knowledge.add",
            {
                "kind": "boundary",
                "content": {"definition": "漏气时核对密封圈，已登记内部边界。"},
            },
        ),
    )
    assert response.status_code == 200, response.text
    from pdos_next.agent.enterprise_search.indexing import project
    from pdos_next.domain.categories.preproject.category_models import KnowledgeEntry
    from tests.agent.enterprise_search.test_retrieval_pg import session_for

    with session_for(setup) as session:
        row = session.scalar(
            select(KnowledgeEntry).where(
                KnowledgeEntry.lineage_id == UUID(response.json()["subject_id"]),
            )
        )
        project(session, setup.ctx, "knowledge", row.id)
    client = SyntheticClient()
    _owner, scope, host, _adapter = fixture(setup, client)
    output = finish_search_with_worker(setup, scope, host)
    assert output["status"] == "completed", output
    assert output["result"]["assistant"]["lookup"] == "cited"
    assert output["result"]["assistant"]["sources"][0]["source_type"] == "knowledge"
    assert client.calls == 3 and client.child_calls == 0
    changed = post(
        setup,
        request(
            setup,
            "category.knowledge.add",
            {
                "kind": "boundary",
                "content": {"definition": "漏气时采用新的复验流程。"},
                "supersedes": {"lineage_id": response.json()["subject_id"], "expected_version": 1},
            },
        ),
    )
    assert changed.status_code == 200, changed.text
    record = setup.client.get(f"/v1/personal/agent-runs/{scope.run_id}", headers=setup.headers)
    assert record.status_code == 200, record.text
    answer = record.json()["result"]["result"]["assistant"]
    assert answer["sources"][0]["currentness"] == "updated"
    assert "已登记内部边界" in answer["sources"][0]["quote"]
    assert "新的复验流程" not in str(answer)
    assert client.calls == 3


def test_final_source_withdrawal_removes_quotes_and_dependent_prose(setup):
    identity = register(setup, "漏气记录", "措施：更换密封圈。RAW_ONLY_CHILD_MARKER")
    index(setup, identity)

    def withdraw():
        with Session(setup.admin) as session, session.begin():
            session.get(Artifact, identity).status = "withdrawn"

    client = SyntheticClient(after_extract=withdraw)
    owner, scope, host, _adapter = fixture(setup, client)
    output = execute(owner, scope, host)
    assert output["status"] == "partial", output
    assert output["result"]["assistant"]["sources"] == []
    assert "更换密封圈" not in str(output)


@pytest.mark.parametrize("alternate_shape", [False, True])
def test_forged_citation_cannot_become_a_verified_company_source(setup, alternate_shape):
    index(setup, register(setup, "漏气记录", "措施：更换密封圈。RAW_ONLY_CHILD_MARKER"))
    client = SyntheticClient(forged=True, alternate_shape=alternate_shape)
    owner, scope, host, _adapter = fixture(setup, client)
    output = execute(owner, scope, host)
    assert output["status"] == "partial", output
    assert output["result"]["assistant"]["sources"] == []
    assert output["result"]["assistant"]["lookup"] == "uncited"


@pytest.mark.parametrize("printed_in_body", [False, True])
def test_version_metadata_is_citable_only_when_printed_on_a_read_page(setup, printed_in_body):
    version_text = '"source_revision": 1'
    first_line = version_text if printed_in_body else "修订信息另存"
    body = first_line.ljust(40, "。") + "\n漏气措施：更换密封圈。"
    index(setup, register(setup, "漏气记录", body))

    class VersionClient(SyntheticClient):
        def turn(self, route, **kwargs):
            turn = super().turn(route, **kwargs)
            if "assistant.passage.read" not in {tool["name"] for tool in kwargs["tools"]}:
                return turn
            if turn.calls:
                call = turn.calls[0]
                args = {**call.arguments, "page_chars": 40}
                return replace(turn, calls=(call.model_copy(update={"arguments": args}),))
            rows = (
                turn.structured["rows"]
                if "rows" in turn.structured
                else turn.structured["result"]["rows"]
            )
            rows.append({**rows[0], "statement": "记录中的版本标识", "quote": version_text})
            return turn

    client = VersionClient()
    owner, scope, host, _adapter = fixture(setup, client)
    output = execute(owner, scope, host)
    assert output["status"] == ("completed" if printed_in_body else "partial")
    child_messages = next(
        messages for names, messages in reversed(client.messages)
        if "assistant.passage.read" in names
    )
    context = json.loads(child_messages[0]["content"])["context"]
    assert "source_revision" not in context and "content_hash" not in context
    pages = [json.loads(m["content"]) for m in child_messages if m["role"] == "tool"]
    assert all(set(page) == {"citation_id", "text", "next_cursor"} for page in pages)
    assert [page["next_cursor"] for page in pages] == [40, None]
    assert "".join(page["text"] for page in pages) == body
    sources = output["result"]["assistant"]["sources"]
    assert {row["quote"] for row in sources} == (
        {"更换密封圈", version_text} if printed_in_body else {"更换密封圈"}
    )
    with owner.store.transaction(scope) as (session, _run):
        receipts = session.scalars(select(AgentToolCall).where(
            AgentToolCall.run_id == scope.run_id, AgentToolCall.tool == "assistant.passage.read",
        )).all()
        assert len(receipts) == 2
        for receipt in receipts:
            assert receipt.result["source_revision"] == sources[0]["source_revision"] == 1
            assert receipt.result["content_hash"] == sources[0]["content_hash"]
        extraction = session.scalar(select(AgentToolCall).where(
            AgentToolCall.run_id == scope.run_id, AgentToolCall.tool == "assistant.extract",
        )).result
        assert extraction["coverage"][0]["complete"]
        assert extraction["rejected"] == (
            [] if printed_in_body else [{"index": 1, "code": "unverified_evidence_row"}]
        )


def test_actual_no_match_is_not_mislabeled_as_no_lookup(setup):
    client = SyntheticClient()
    owner, scope, host, _adapter = fixture(setup, client)
    output = execute(owner, scope, host)
    assert output["status"] == "completed", output
    answer = output["result"]["assistant"]
    assert answer["lookup"] == "no_match" and answer["matched_count"] == 0
    assert "本人当前可读" in answer["notice"]


@pytest.mark.parametrize("change", ["updated", "withdrawn", "revoked"])
def test_saved_answer_and_carried_history_recheck_sources_without_inference(setup, change):
    identity = register(setup, "漏气历史记录", "更换密封圈。RAW_ONLY_CHILD_MARKER")
    index(setup, identity)
    client = SyntheticClient()
    owner, scope, host, adapter = fixture(setup, client)
    client.after_extract = lambda: host.emit(scope, {"type": "text_delta", "text": "更换密封圈"})
    output = execute(owner, scope, host)
    assert output["status"] == "completed", output
    source = output["result"]["assistant"]["sources"][0]
    with owner.store.transaction(scope) as (_session, run):
        session_id = run.session_id
    child_owner, child, _host, child_adapter = fixture(
        setup, SyntheticClient(), session_id=session_id, continued_from_id=scope.run_id
    )
    frozen = child_owner.project_context(child, "继续核对")
    assert frozen["conversation"]["turns"][0]["outcome_state"] == "current"
    assert source["citation_id"] in child_adapter._carried(child)[0]
    assert child_adapter.guard(child) == frozenset({"internal"})
    product = setup.client.post(
        "/v1/personal/work-products/from-run",
        headers=setup.headers,
        json={
            "run_id": str(scope.run_id),
            "kind": "document",
            "request_key": str(uuid4()),
        },
    )
    assert product.status_code == 201, product.text
    product_id = product.json()["id"]
    initial_events = setup.client.get(
        f"/v1/personal/agent-runs/{scope.run_id}/events", headers=setup.headers
    )
    assert initial_events.status_code == 200 and "更换密封圈" in initial_events.text
    with Session(setup.admin) as session, session.begin():
        if change == "revoked":
            session.delete(
                session.scalar(
                    select(Grant).where(
                        Grant.category_id == setup.category, Grant.principal_id == setup.human
                    )
                )
            )
        else:
            artifact = session.get(Artifact, identity)
            if change == "updated":
                # Synthetic version drift; neither current body nor old ledger is rewritten.
                artifact.revision += 1
            else:
                artifact.status = "withdrawn"
    saved = setup.client.get(f"/v1/personal/agent-runs/{scope.run_id}", headers=setup.headers)
    page = setup.client.get(source["url"].removeprefix("/api"), headers=setup.headers)
    events = setup.client.get(
        f"/v1/personal/agent-runs/{scope.run_id}/events", headers=setup.headers
    )
    document = setup.client.get(f"/v1/personal/work-products/{product_id}", headers=setup.headers)
    products = setup.client.get(
        "/v1/personal/work-products", headers=setup.headers, params={"session_id": str(session_id)}
    )
    assert page.status_code >= 400 and "RAW_ONLY_CHILD_MARKER" not in page.text
    if change == "updated":
        assert saved.status_code == 200, saved.text
        answer = saved.json()["result"]["result"]["assistant"]
        assert answer["sources"][0]["quote"] == "更换密封圈"
        assert answer["sources"][0]["currentness"] == "updated"
        assert "资料已更新" in answer["notice"]
        assert events.status_code == 200, events.text
        assert document.status_code == 200, document.text
        assert document.json()["source_currentness"] == "updated"
        assert "更换密封圈" in document.json()["body"]
        assert products.json()["items"][0]["source_currentness"] == "updated"
        assert child_adapter.guard(child) == frozenset({"internal"})
        child_owner.check_conversation(child)
        with pytest.raises(DomainError) as stale:
            adapter.restore_extract(scope, {"citation_ids": [source["citation_id"]]}, {"rows": []})
        assert stale.value.code == "SOURCE_STALE"
    else:
        # D757: the read keeps the owner's words in the hidden shape instead of a bare 403.
        assert saved.status_code == 200, saved.text
        hidden = saved.json()
        assert hidden["status"] == "hidden" and hidden["history_hidden"] is True
        assert hidden["hidden_reason"] == "source_unavailable" and hidden["result"] is None
        assert hidden["goal"] == "以前漏气怎么处理？" and hidden["created_at"] is None
        assert hidden["conversation"] == {
            "previous_run_id": None, "next_run_id": None, "links_unavailable": True,
        }
        assert "更换密封圈" not in saved.text
        assert events.status_code == document.status_code == 403
        assert "更换密封圈" not in events.text + document.text
        assert products.status_code == 200 and products.json()["items"] == []
        edit = setup.client.post(
            f"/v1/personal/work-products/{product_id}/revisions",
            headers=setup.headers,
            json={
                "expected_revision": 1,
                "title": "不可复用旧依据",
                "body": "更换密封圈",
                "request_key": str(uuid4()),
            },
        )
        assert edit.status_code == 403
        with pytest.raises(DomainError):
            child_adapter.guard(child)
        with pytest.raises(DomainError):
            child_owner.check_conversation(child)
    states = consistent_heads(setup, session_id)
    assert states[str(scope.run_id)] == ("completed" if change == "updated" else "hidden")
    assert client.calls == 5


def consistent_heads(setup, session_id):
    """D757: every list marks hidden exactly the runs whose own read is hidden."""
    def get(route, *, answer=False):
        response = setup.client.get(route, headers=setup.headers)
        assert response.status_code == 200, response.text
        if not answer:
            assert "更换密封圈" not in response.text
        return response.json()

    runs = get(f"/v1/personal/agent-sessions/{session_id}/runs")["items"]
    states = {item["run_id"]: item["status"] for item in runs}
    [latest] = [item["latest_run"] for item in get("/v1/personal/agent-sessions")["items"]
                if item["session_id"] == str(session_id)]
    history = {item["run_id"]: item for item in get("/v1/personal/agent-runs")["items"]}
    for item in [latest, *runs, *(history[identity] for identity in states)]:
        assert item["status"] == states[item["run_id"]]
        if item["status"] == "hidden":
            assert item["history_hidden"] is True and item["created_at"] is None
            assert item["recorded_at"] and item["goal"] == "以前漏气怎么处理？"
    for item in runs:
        if item["status"] == "hidden":
            assert item["conversation"] == {
                "previous_run_id": None, "next_run_id": None, "links_unavailable": True,
            }
        read = get(f"/v1/personal/agent-runs/{item['run_id']}",
                   answer=item["status"] != "hidden")
        assert (read["status"] == "hidden") == (item["status"] == "hidden")
    return states


def test_history_page_outside_frozen_recent_turns_retains_source_revocation_guard(setup):
    identity = register(setup, "漏气早期记录", "更换密封圈。RAW_ONLY_CHILD_MARKER")
    index(setup, identity)
    owner, first, host, _adapter = fixture(setup, SyntheticClient())
    answer = execute(owner, first, host)["result"]["assistant"]
    with owner.store.transaction(first) as (_session, run):
        session_id = run.session_id
    previous = first.run_id
    for _index in range(10):
        prior_owner, prior, _host, _adapter = fixture(
            setup, SyntheticClient(), session_id=session_id, continued_from_id=previous
        )
        prior_owner.store.finish(
            prior,
            {
                "status": "completed",
                "summary": "中间轮没有资料正文。",
                "result": {},
                "questions": [],
                "unfinished": [],
            },
        )
        previous = prior.run_id

    class HistoryClient(SyntheticClient):
        def turn(self, _route, **kwargs):
            values = [row for row in kwargs["messages"] if row["role"] == "tool"]
            if not values:
                name = "conversation.history"
                arguments = {"before": self.before, "page_size": 10}
                if "workspace.inspect" in {tool["name"] for tool in kwargs["tools"]}:
                    name, arguments = "workspace.inspect", {
                        "kind": "conversation_history", "params": arguments,
                    }
                return ModelTurn(
                    calls=(ToolCall(id="synthetic-history", name=name, arguments=arguments),),
                    usage=ProviderUsage(10, 2),
                )
            assert str(first.run_id) in values[-1]["content"]
            return ModelTurn(
                structured={
                    "status": "completed",
                    "summary": "已读早期处理记录。",
                    "result": {},
                    "questions": [],
                    "unfinished": [],
                },
                usage=ProviderUsage(10, 2),
            )

    client = HistoryClient()
    current_owner, scope, current_host, adapter = fixture(
        setup, client, session_id=session_id, continued_from_id=previous
    )
    frozen = current_owner.project_context(scope, "继续核对")
    turns = frozen["conversation"]["turns"]
    # D593 may recall the old user question off-page, without the answer or sources.
    for row in turns:
        if row["run_id"] == str(first.run_id):
            assert row.get("earlier_match") and row["historical_outcome"] is None
            assert row["sources"] == []
    client.before = frozen["conversation"]["next_before"]
    # The new turn already receives a reissued fixed-source preview, while the
    # original CID only enters context when the older history page is read.
    assert adapter._carried(scope)[0]
    assert answer["citation_ids"][0] not in adapter._carried(scope)[0]
    output = execute(current_owner, scope, current_host)
    assert output["status"] == "completed", output
    assert answer["citation_ids"][0] in adapter._carried(scope)[0]
    with Session(setup.admin) as session, session.begin():
        session.get(Artifact, identity).status = "withdrawn"
    with pytest.raises(DomainError):
        adapter.guard(scope)
    saved = setup.client.get(f"/v1/personal/agent-runs/{scope.run_id}", headers=setup.headers)
    assert saved.status_code == 200 and "更换密封圈" not in saved.text  # D757: hidden head
    assert saved.json()["status"] == "hidden" and saved.json()["result"] is None
