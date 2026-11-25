"""progress_intake debug cases against the real model (P149, D687).

Opt-in only: it sends synthetic case texts to the configured provider and costs real
tokens. It runs only when ``PDOS_INTAKE_REAL`` names the host's model runtime metadata
file (the API key stays in the host's secure store) and ``PDOS_INTAKE_OUTPUT_DIR``
names the folder for observations. Everything else is the isolated ``pdos_test`` and a
local Temporal server, with the working-tree code.

Each case gets a new synthetic tenant and the seeded project from ``intake_eval_seed``.
The person registers the case text as their project source, then starts 小Pai with
``progress_intake`` on it, as the "整理一段进展" entry does. A file case (``file-cases.json``)
instead uploads the generated Excel, PDF or Word file; it is scanned by the synthetic
scanner and parsed by the ordinary isolated parser, as the "交一份文件" entry does. A
clarifying question is answered once with a neutral reply. Nothing is judged here: the
observation keeps the extracted rows, the prepared candidates and every refused tool call, and
``docs/reports/evidence/progress-intake-20261122/score.py`` scores them by rule.
"""

import asyncio
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from originals.test_original_security import parsed, uploaded
from projects.test_project_first_plan import cmd, post
from security_fixture import SyntheticScanner, synthetic_runtime
from sqlalchemy import select
from sqlalchemy.orm import Session
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.session.activities import KernelActivities
from pdos_next.agent.session.models import (
    AgentEvent,
    AgentRun,
    AgentToolCall,
    TenantSkillEnablement,
)
from pdos_next.agent.session.temporal_port import TemporalPort, workflow_id
from pdos_next.api import create_app
from pdos_next.originals.object_journal import JournaledLocalObjectStore
from pdos_next.workflows.subtask_graph import SubtaskGraphWork
from pdos_next.workflows.worker import graph_plugin
from pdos_next.workflows.xiaopai_graph import XiaopaiGraphWork
from tests.agent.kernel.intake_eval_seed import seed
from tests.agent.kernel.intake_file_cases import build
from tests.agent.kernel.intake_refusals import histories as workflow_histories
from tests.agent.kernel.intake_refusals import refusals
from tests.agent.memory import test_eval_memory_timeline_real_pg as timeline_real

ROOT = Path(__file__).resolve().parents[4]
SOURCE = os.environ.get("PDOS_INTAKE_REAL")
OUTPUT = os.environ.get("PDOS_INTAKE_OUTPUT_DIR")
ONLY = set(filter(None, os.environ.get("PDOS_INTAKE_ONLY", "").split(",")))
EVIDENCE = ROOT / "docs/reports/evidence/progress-intake-20261122"
CASES = [case for name in ("debug-cases.json", "file-cases.json")
         for case in json.loads((EVIDENCE / name).read_text())["cases"]]
GOAL = "把我刚贴入的这段内容整理进本项目：逐条抽出事实，能对上对象的准备候选，对不上的记为观察。"
# A discussion excerpt starts the way the thread's “交给小Pai整理” does
# (DISCUSSION_GOAL in web/src/lib/progress-intake.ts).
DISCUSSION_GOAL = ("把我从讨论里选出的这几条消息整理进本项目：逐条抽出事实，能对上对象的准备候选，"
                   "对不上的记为观察。别人说的事只记为观察，等他们本人确认。")
# Each run's own token budget; the rerun driver lowers it to cap one case.
RUN_TOKENS = int(os.environ.get("PDOS_INTAKE_RUN_TOKENS", "2000000"))
REPLY = "没有更多信息，请按原文现有内容整理，对不上的记为观察。"
RUN_SECONDS = 900
OBSERVATION = "progress-intake-real-observation/v1"

pytestmark = pytest.mark.skipif(
    not SOURCE or not OUTPUT or not timeline_real.BINARY.is_file(),
    reason="Opt-in real-provider run: set PDOS_INTAKE_REAL and PDOS_INTAKE_OUTPUT_DIR",
)
SELECTED = [case for case in CASES if not ONLY or case["id"] in ONLY]


def source_artifact(setup, tmp_path, case):
    """The case's project source: pasted text, or an uploaded, scanned and parsed file."""
    if "file" not in case:
        excerpt = case["case_type"] == "讨论摘录"
        registered = post(setup, cmd(setup, "evidence.artifact.register", {
            "title": f"{'讨论摘录' if excerpt else '进展原文'} · {case['id']}",
            "content": case["text"],
            "source_label": "本人从项目讨论选出的消息" if excerpt else "本人贴入的消息或纪要",
            "visibility": "category",
        }))
        assert registered.status_code == 200, registered.text
        return registered.json()["subject_id"]
    content, filename = build(case["file"])
    store = JournaledLocalObjectStore(tmp_path / "synthetic-originals")
    client = TestClient(create_app(setup.engine, setup.auth, object_store=store,
                                   security_runtime=synthetic_runtime(SyntheticScanner())))
    try:
        work = SimpleNamespace(setup=setup, store=store, client=client)
        original = uploaded(work, content=content, filename=filename, visibility="category",
                            title=filename, source_label="本人上传的进展文件")
        return str(parsed(work, original))
    finally:
        client.close()
        store.close()


def observed(setup, run_id):
    with Session(setup.admin) as session:
        run = session.get(AgentRun, run_id)
        calls = session.scalars(select(AgentToolCall).where(AgentToolCall.run_id == run_id)
                                .order_by(AgentToolCall.created_at)).all()
        events = session.scalars(select(AgentEvent).where(AgentEvent.run_id == run_id)
                                 .order_by(AgentEvent.sequence)).all()
        result = run.result or {}
        rows = []
        for call in calls:
            if call.tool == "evidence.extract" and call.state == "completed":
                for row in (call.result or {}).get("rows") or []:
                    rows.append({"locator": row.get("locator"), "quote": row.get("quote"),
                                 **(row.get("fields") or {})})
        candidates = [{
            "operation": event.body["command"]["operation"],
            "payload": event.body["command"]["payload"],
            "facts": event.body.get("facts") or [],
        } for event in events if event.body.get("type") == "domain_candidate"
            and event.body.get("kind") == "progress_intake"]
        refused = [{"tool": call.tool, "state": call.state, "error_code": call.error_code,
                    "detail": (call.result or {}).get("error") if isinstance(call.result, dict)
                    else None}
                   for call in calls if call.tool != "model" and (
                       call.error_code or call.state not in {"completed", "started"})]
        tools = {}
        for call in calls:
            tools.setdefault(call.tool, {}).setdefault(call.state, 0)
            tools[call.tool][call.state] += 1
        loaded = [{"key": event.body.get("key"), "version": event.body.get("version")}
                  for event in events if event.body.get("type") == "skill_loaded"]
        return {
            "run_id": str(run_id), "state": run.state, "error_code": run.error_code,
            "used_tokens": run.used_tokens, "held_tokens": run.held_tokens,
            "answer": result.get("summary", ""), "unfinished": result.get("unfinished") or [],
            "questions": [item.get("question") or item.get("text") or ""
                          for item in result.get("questions") or []],
            "rows": rows, "candidates": candidates, "refused": refused, "tools": tools,
            "loaded_skills": loaded, "failed_calls": failed_calls(calls, events),
            "main_turns": sum(1 for call in calls if call.tool == "model"
                              and (call.execution_binding or {}).get("isolation") == "main"),
        }


def failed_calls(calls, events):
    """Main-loop calls the model sent that never finished. A call refused before it runs
    (argument shape, scope, a repeated failure) leaves no tool-call row, only the model's
    request. The isolated extraction's own calls finish inside the subtask and are skipped."""
    finished = {event.body.get("call_id") for event in events
                if event.body.get("type") == "tool_finished"}
    return [{"tool": sent.get("name"), "call_id": sent.get("id"),
             "arguments": sent.get("arguments")}
            for call in calls if call.tool == "model"
            and (call.execution_binding or {}).get("isolation") == "main"
            for sent in (call.result or {}).get("calls") or []
            if sent.get("name") != "skill.load" and sent.get("id") not in finished]


@pytest.mark.parametrize("setup", [{"test_authorization_hours": 4}], indirect=True)
@pytest.mark.parametrize("case", SELECTED, ids=lambda item: item["id"])
def test_real_model_routes_case(setup, tmp_path, monkeypatch, case):
    path = Path(OUTPUT) / f"{case['id']}.json"
    if path.exists() and json.loads(path.read_text()).get("status") in {"completed", "partial"}:
        pytest.skip("Already observed")
    monkeypatch.setattr(timeline_real, "SOURCE", SOURCE)
    # The isolated extraction keeps its private working material here, as the API does.
    monkeypatch.setenv("PDOS_OBJECT_ROOT", str(tmp_path / "objects"))
    ports, bootstrap, model = timeline_real.configure_model(
        setup, tmp_path, monkeypatch, "real", {"fault": None, "ideal": [], "unfinished": {}})
    context = seed(setup)
    skill = SkillCatalog().configuration("progress_intake")
    with Session(setup.admin) as session, session.begin():
        session.add(TenantSkillEnablement(tenant_id=setup.tenant, skill_key=skill.key,
                                          enabled=True))
    # A file case installs the synthetic scan runtime on the engine; put back what was there.
    monkeypatch.setattr(setup.engine, "_pdos_security_runtime",
                        getattr(setup.engine, "_pdos_security_runtime", None), raising=False)
    artifact = source_artifact(setup, tmp_path, case)
    runs = f"/v1/categories/{setup.category}/agent-runs"

    async def one(environment, http):
        began = time.monotonic()
        started = await http.post(runs, headers=setup.headers, json={
            "goal": DISCUSSION_GOAL if case.get("case_type") == "讨论摘录" else GOAL,
            "idempotency_key": str(uuid4()), "product_id": context["product_id"],
            "project_id": context["project_id"],
            "sources": [{"artifact_id": artifact, "expected_revision": 1}],
            "requested_skills": [{"key": skill.key, "version": skill.version,
                                  "digest": skill.digest}],
        })
        assert started.status_code == 202, started.text
        run_id = UUID(started.json()["run_id"])
        handle = environment.client.get_workflow_handle(workflow_id(setup.tenant, run_id))
        task = asyncio.ensure_future(handle.result())
        asked, timed_out = [], False
        while not task.done():
            await asyncio.wait([task], timeout=1)
            if task.done():
                break
            if time.monotonic() - began > RUN_SECONDS:
                timed_out = True
                task.cancel()
                await handle.terminate(reason="progress intake evaluation time limit")
                break
            pending = await handle.query(XiaopaiGraphWork.pending_input)
            if pending and "questions" in pending[0] and not asked:
                asked.extend(item.get("text") or item.get("question") or ""
                             for item in pending[0]["questions"])
                submitted = await http.post(
                    f"{runs}/{run_id}/answers", headers=setup.headers,
                    json={"answers": {item["id"]: REPLY for item in pending[0]["questions"]},
                          "idempotency_key": "answer:" + str(uuid4())})
                assert submitted.status_code == 202, submitted.text
                while await handle.query(XiaopaiGraphWork.pending_input):
                    await asyncio.sleep(0.2)
        status = "timeout" if timed_out else (await asyncio.wait_for(task, 60)).get("status")
        return run_id, status, asked, round(time.monotonic() - began, 1)

    async def actual():
        environment = await WorkflowEnvironment.start_local(
            dev_server_existing_path=str(timeline_real.BINARY))
        try:
            port = TemporalPort(environment.client, task_queue="intake-eval-" + str(uuid4()))

            def binding(*args):
                value = bootstrap.binding_for(*args)
                value.token_limit = RUN_TOKENS
                return value

            app = create_app(setup.engine, setup.auth, agent_runtime_ports=ports,
                             agent_api_ports=replace(bootstrap.api_ports(port),
                                                     binding_for=binding))
            plugin, run_activities = graph_plugin(setup.engine, technical_engine=setup.dispatch)
            legacy = KernelActivities(setup.engine, technical_engine=setup.dispatch)
            with ThreadPoolExecutor(max_workers=4) as executor:
                async with Worker(
                    environment.client, task_queue=port.task_queue,
                    workflows=[XiaopaiGraphWork, SubtaskGraphWork],
                    activities=[*run_activities, legacy.reconcile],
                    plugins=[plugin], activity_executor=executor,
                ), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://synthetic.local") as http:
                    outcome = await one(environment, http)
                    # A refused call's reason lives only in this server's history.
                    return outcome, await workflow_histories(
                        environment.client, workflow_id(setup.tenant, outcome[0]))
        finally:
            await environment.shutdown()

    (run_id, status, asked, seconds), runs = asyncio.run(actual())
    record = {
        "version": OBSERVATION, "case": case["id"], "status": status, "seconds": seconds,
        "clarifications": asked, "model": model["model"], "model_version": model["model_version"],
        "skill": {"key": skill.key, "version": skill.version, "digest": skill.digest},
        "seeded": context["snapshot"],
        "seeded_ids": {"tasks": context["tasks"], "people": context["people"]},
        **observed(setup, run_id),
    }
    reasons = refusals(runs, [call["call_id"] for call in record["failed_calls"]])
    for call in record["failed_calls"]:
        call["reason"] = reasons.get(call["call_id"])
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    print("CASE", case["id"], status, seconds, record["used_tokens"],
          len(record["rows"]), len(record["candidates"]), len(record["refused"]))
    assert record["held_tokens"] == 0
