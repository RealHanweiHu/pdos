"""Exercise short-form intake through the project's read ledger and candidate commands."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from projects.work_pg import test_workflow as flow

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.domain_bindings.host import BoundHost, KernelAdapters
from pdos_next.agent.domain_bindings.project_work_reads import ProjectWorkReads
from pdos_next.agent.kernel.bindings import execution_key
from pdos_next.agent.subtasks.extracted_progress import START, SUBMIT, SUPPLY, WAIT
from pdos_next.errors import DomainError
from tests.agent.kernel import test_execution_binding
from tests.agent.kernel.intake_eval_seed import seed
from tests.agent.kernel.test_progress_intake_pg import extracted, feed, intake_run
from tests.agent.kernel.test_snapshot_proof_transactions import model_for


def test_progress_rows_use_observed_versions_and_keep_their_own_citations(setup, monkeypatch):
    data = seed(setup)
    work = SimpleNamespace(setup=setup, project_id=UUID(data["project_id"]))
    make_scope = test_execution_binding.scope
    monkeypatch.setattr(test_execution_binding, "scope", lambda: replace(
        make_scope(), data_categories=frozenset({"internal"}),
    ))
    f = intake_run(work, groups=("task", "supply", "wait"))
    owner = Bootstrap(setup.engine)
    owner.route = lambda *_: f.route
    host = BoundHost(f.store, KernelAdapters(
        route_for=lambda _: f.route, project_context=None, verify_result=None,
        prepare_candidate=owner.prepare_candidate, execute_command=None,
        tool_registry=f.registry, skill_catalog=f.catalog,
    ))

    def read(tool, args, callback):
        source = model_for(f, tool, args)
        return host.read_callback(
            f.scope, f.registry.get(tool), args,
            execution_key(f.scope.run_id, source.model_call_id, 0),
            source=source, callback=callback,
        )

    def candidate(tool, ref, **decisions):
        args = {"extraction_ref": ref, **decisions}
        source = model_for(f, tool, args)
        card = owner.prepare_candidate(
            f.scope, f.registry.get(tool), args,
            execution_key(f.scope.run_id, source.model_call_id, 0),
        )
        assert card["intake_rows"] == [{**ref, "native_text": True}]
        assert card["requires_human"] and card["event_id"]
        return card["command"]["payload"]

    # A page may contain several facts, even the same kind with different assertions.
    fields = [("supplier_commitment", "claimed"), ("external_wait", "claimed"),
              ("task_progress", "planned"), ("task_progress", "actual")]
    declaration = {"kind": "progress_fact", "version": "1"}
    extraction = read("evidence.extract", {"row_schema": declaration}, lambda *_: {
        "row_schema": declaration, "project_id": data["project_id"], "proposal_id": "None",
        "rows": [{"artifact_id": f.artifact, "revision": 1, "locator": "line:1",
                  "quote": "exact source", "fields": {"kind": kind, "assertion": assertion,
                  "statement": f"Synthetic {kind}"}} for kind, assertion in fields],
        "rejected": [], "coverage": [], "failures": [],
    })
    call_id = extraction["execution_ref"]["call_id"]

    def ref(index):
        return {"call_id": call_id, "row_index": index}

    ports = ProjectWorkReads(f.store, owner.commands).handlers()
    supply = read("supply.commitment.read", {}, ports["supply.commitment.read"])
    [build] = supply["builds"]
    waits = read("work.external_wait.read", {"state": "open"}, ports["work.external_wait.read"])
    read("work.task.read", {}, ports["work.task.read"])
    clock = {"original_timezone": "Asia/Shanghai"}
    task = {"target_id": data["tasks"]["底座图纸修改"], "actual_at": "2026-11-23T10:00:00+08:00",
            **clock}
    # Unread id, malformed index, foreign call and attempts to override the quote never write.
    foreign = extracted(intake_run(work))
    for invalid_ref, args in (
        (ref(3), {**task, "target_id": str(uuid4())}), (ref(2), task), (ref(9), task),
        (ref(True), task), (ref(-1), task), ({**ref(3), "call_id": str(uuid4())}, task),
        (ref(1), task), (ref(3), {**task, "sources": []}),
        ({**ref(3), "call_id": str(foreign)}, task),
    ):
        with pytest.raises(DomainError):
            candidate(START, invalid_ref, **args)
    started = candidate(START, ref(3), **task)
    assert started["task"] == {"id": task["target_id"], "revision": 3}
    assert started["sources"][0]["position"].startswith("line:1;quote_sha256:")
    # The version bound above belongs to an accepted task; submit must still dry-run and fail.
    with pytest.raises(DomainError):
        candidate(SUBMIT, ref(3), **task, outcomes={"drawing": "present"})
    revised = candidate(SUPPLY, ref(0), action="revise",
                        target_id=build["commitments"][0]["commitment_id"], **clock)
    assert revised["record"]["quantity"] == build["commitments"][0]["quantity"]
    assert revised["record"]["text"] == "exact source"
    created = candidate(SUPPLY, ref(0), action="create",
                        target_id=str(data["materials"]["气嘴铜件"]),
                        supplier_ref="supplier", **clock)
    assert created["record"]["build_id"] == data["build_id"]
    wait = candidate(WAIT, ref(1), action="commitment", target_id=waits["items"][0]["id"], **clock)
    assert wait["record"]["promised_at"] is None and wait["record"]["text"] == "exact source"
    with pytest.raises(DomainError) as duplicate:
        candidate(WAIT, ref(1), action="details", target_id=waits["items"][0]["id"],
                  closure_condition="response")
    assert duplicate.value.detail["reason_key"] == "intake_same_target"
    new_wait = candidate(WAIT, ref(1), action="create", target="supplier",
                         closure_condition="response", blocking=False, **clock)
    assert new_wait["record"]["request_content"] == "exact source"
    pending = [item for item in feed(work, f) if item["state"] == "pending"]
    assert len(pending) == 5
    start = next(item["command"] for item in pending if item["operation"] == START)
    confirmed = flow.send(work, flow.preview(work, start))
    assert confirmed.status_code == 200, confirmed.text
    # A new model call cannot silently rebase to the post-start version.
    with pytest.raises(DomainError):
        candidate(SUBMIT, ref(3), **task, outcomes={"drawing": "present"})
    read("work.task.read", {"state": "in_progress"}, ports["work.task.read"])
    submitted = candidate(SUBMIT, ref(3), **task, outcomes={"drawing": "present"})
    assert submitted["task"]["revision"] == started["task"]["revision"] + 1
    assert submitted["results"] == [{"key": "drawing", "text": "exact source",
                                     "status": "present", "sources": submitted["sources"]}]


@pytest.mark.parametrize("all_groups", [False, True], ids=["supplier", "all-groups"])
def test_two_turn_intake_on_registered_worker(setup, tmp_path, monkeypatch, all_groups):
    import json
    import shutil
    from pathlib import Path
    from time import perf_counter

    from sqlalchemy.orm import Session

    from pdos_next.agent.kernel.context_budget import estimate_tokens
    from pdos_next.agent.kernel.types import ModelTurn, ToolCall
    from pdos_next.agent.session.models import TenantSkillEnablement
    from pdos_next.agent.subtasks import isolation_registration
    from pdos_next.providers.types import ProviderUsage
    from tests.agent.kernel import xiaopai_graph_plugin_harness as harness
    from tests.agent.kernel.test_eval_progress_intake_real_pg import GOAL, observed, source_artifact

    if not harness.BINARY.is_file():
        binary = shutil.which("temporal")
        if not binary:
            pytest.skip("Local Temporal binary required for the registered extract child")
        monkeypatch.setattr(harness, "BINARY", Path(binary))
    monkeypatch.setenv("PDOS_OBJECT_ROOT", str(tmp_path / "objects"))
    stack = harness.prepare(setup, monkeypatch, [])
    data = seed(setup)
    skill = stack.bootstrap.catalog.configuration("progress_intake")
    with Session(setup.admin) as session, session.begin():
        session.add(TenantSkillEnablement(
            tenant_id=setup.tenant, skill_key=skill.key, enabled=True,
        ))
    adapters = replace(setup.engine._pdos_agent_kernel_adapters, preload=lambda _: ())
    # Bind the child's gateway to the same offline provider as the main graph.
    isolation_registration.register_agent_bindings(SimpleNamespace(
        owner=stack.bootstrap, adapters=adapters,
    ))
    monkeypatch.setattr(setup.engine, "_pdos_agent_kernel_adapters", adapters)
    quote = "外壳料改到12月2日交，数量不变"
    case = {"id": "offline", "case_type": "供方", "text": quote}
    artifact = source_artifact(setup, tmp_path, case)
    usage = ProviderUsage(20, 10)

    def calls(*items):
        return ModelTurn(calls=tuple(ToolCall(id=name.replace(".", "_"), name=name, arguments=args)
                                     for name, args in items), usage=usage)

    def prepare_card(client):
        read = {msg["tool_call_id"]: json.loads(msg["content"]) for msg in client.requests[-1]
                if msg.get("role") == "tool"}
        block, = read["workspace_inspect"]["builds"]
        target = next(c["commitment_id"] for c in block["commitments"]
                      if c["material_name"] == "外壳料")
        return calls((SUPPLY, {
            "target_id": target, "action": "revise", "original_timezone": "Asia/Shanghai",
            "promised_at": "2026-12-02T00:00:00+08:00",
            "extraction_ref": {"call_id": read["evidence_extract"]["execution_ref"]["call_id"],
                               "row_index": 0},
        }))

    stack.client.steps = [
        calls(("evidence.extract", {"row_schema": {"kind": "progress_fact", "version": "1"}}),
              ("workspace.inspect", {"kind": "supply_commitment"}),
              ("skill.load", {"name": "progress_intake/supply"})),
        calls(("evidence.artifact.read", {"artifact_version_id": artifact})),
        ModelTurn(structured={"status": "completed", "summary": "一条供方声称", "questions": [],
                              "unfinished": [], "result": {"rows": [{
                                  "artifact_version_id": artifact, "locator": "line:1",
                                  "quote": quote, "statement": quote, "kind": "supplier_commitment",
                                  "assertion": "claimed", "date_text": "12月2日",
                              }]}}, usage=usage),
        prepare_card,
    ]
    if all_groups:
        first = stack.client.steps[0]
        extra = (
            ToolCall(
                id="accepted",
                name="workspace.inspect",
                arguments={"kind": "work_task", "params": {"state": "accepted", "page_size": 10}},
            ),
            ToolCall(
                id="started",
                name="workspace.inspect",
                arguments={
                    "kind": "work_task",
                    "params": {"state": "in_progress", "page_size": 10},
                },
            ),
            ToolCall(
                id="open",
                name="workspace.inspect",
                arguments={
                    "kind": "work_external_wait",
                    "params": {"state": "open", "page_size": 10},
                },
            ),
            ToolCall(id="task", name="skill.load", arguments={"name": "progress_intake/task"}),
            ToolCall(id="wait", name="skill.load", arguments={"name": "progress_intake/wait"}),
        )
        stack.client.steps[0] = replace(first, calls=(*first.calls, *extra))
    sizes = []
    scripted_turn = stack.client.turn

    def measure(route, **request):
        turn = scripted_turn(route, **request)
        parts = {key: request[key] for key in ("tools", "messages", "output_schema")}
        result = turn.structured or [c.model_dump(mode="json") for c in turn.calls]
        sizes.append((
            estimate_tokens(request["system"]) + estimate_tokens(json.dumps(
                parts, separators=(",", ":"), ensure_ascii=False,
            )),
            estimate_tokens(json.dumps(result, separators=(",", ":"), ensure_ascii=False)),
        ))
        return turn

    monkeypatch.setattr(stack.client, "turn", measure)

    async def intake(context):
        began = perf_counter()
        response = await context.http.post(context.path, headers=setup.headers, json={
            "goal": GOAL, "idempotency_key": str(uuid4()), "product_id": data["product_id"],
            "project_id": data["project_id"],
            "sources": [{"artifact_id": artifact, "expected_revision": 1}],
            "requested_skills": [{"key": skill.key, "version": skill.version,
                                  "digest": skill.digest}],
        })
        assert response.status_code == 202, response.text
        run_id = UUID(response.json()["run_id"])
        await context.result(run_id, seconds=180)
        return run_id, perf_counter() - began

    run_id, seconds = harness.serve(stack, intake, timeout=240)
    run = observed(setup, run_id)
    print("registered_worker", "all_groups", all_groups, run["state"], run["main_turns"],
          run["tools"], "seconds", round(seconds, 3), "estimates", sizes)
    assert run["main_turns"] == 2 and stack.client.calls == 4
    assert run["state"] == "completed" and "备好 1 项候选" in run["answer"]
    assert not run["refused"] and [c["operation"] for c in run["candidates"]] == [SUPPLY]
