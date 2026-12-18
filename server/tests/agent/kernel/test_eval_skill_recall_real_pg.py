"""Blind skill recall with the real model: does 小Pai load the right skill unprompted?

Opt-in only (paid, authorized per AGENTS.md): it runs when ``PDOS_SKILL_RECALL_REAL``
names the host's model runtime metadata file (the API key stays in the host's secure
store) and ``PDOS_SKILL_RECALL_OUTPUT_DIR`` names the arm's folder. Everything else is
the isolated ``pdos_test``, a local Temporal server and synthetic content.

The questions (``docs/evaluations/xiaopai-skill-recall-v0``; ``PDOS_SKILL_RECALL_CASES``
picks ``holdout.json`` instead of ``cases.json``) never name a skill. Each one is an
ordinary Run through the registered workflow with every skill enabled, watched until the
model has had ``TURNS`` main turns: the observation keeps the first skill loaded and the
first tools called, then the Run is cancelled, since what it would go on to do is not scored
here. ``tools/xiaopai_skill_recall.py`` scores a folder.

``PDOS_SKILL_RECALL_ARM`` (JSON) may set, inside this process only:

* ``tool_order``: ``alphabetical`` lists the first-turn tools by name, as before P291;
* ``prompt_version``: a registered main-prompt version other than the active one;
* ``stop_at``: ``load`` ends a Run at its first loaded skill, without the turn after it;
* ``reports``: ``last`` sends the two report tools after every business tool, as before.
"""

import asyncio
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from temporalio.client import WorkflowFailureError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.kernel.prompts import PromptCatalog
from pdos_next.agent.session.activities import KernelActivities
from pdos_next.agent.session.models import (
    AgentEvent,
    AgentRun,
    AgentToolCall,
    TenantSkillEnablement,
)
from pdos_next.agent.session.temporal_port import TemporalPort, workflow_id
from pdos_next.api import create_app
from pdos_next.providers import agent_client, agent_wire
from pdos_next.workflows.subtask_graph import SubtaskGraphWork
from pdos_next.workflows.worker import graph_plugin
from pdos_next.workflows.xiaopai_graph import XiaopaiGraphWork
from tests.agent.kernel.intake_eval_seed import seed as seed_project_world
from tests.agent.memory import test_eval_memory_timeline_real_pg as timeline_real

ROOT = Path(__file__).resolve().parents[4]
SOURCE = os.environ.get("PDOS_SKILL_RECALL_REAL")
OUTPUT = os.environ.get("PDOS_SKILL_RECALL_OUTPUT_DIR")
ARM = json.loads(os.environ.get("PDOS_SKILL_RECALL_ARM") or "{}")
REPEATS = int(os.environ.get("PDOS_SKILL_RECALL_REPEATS") or 1)
PARALLEL = int(os.environ.get("PDOS_SKILL_RECALL_PARALLEL") or 4)
COST_CAP = int(os.environ.get("PDOS_SKILL_RECALL_COST_CAP_MICRO_USD") or 400_000)
ONLY = set(filter(None, os.environ.get("PDOS_SKILL_RECALL_ONLY", "").split(",")))
CASES = json.loads((ROOT / "docs/evaluations/xiaopai-skill-recall-v0" / os.environ.get(
    "PDOS_SKILL_RECALL_CASES", "cases.json")).read_text())
PROBES = [item for item in CASES["probes"] if not ONLY or item["id"] in ONLY]
TURNS = 4
RUN_SECONDS = 180
TERMINAL = {"completed", "partial", "failed", "cancelled"}

pytestmark = pytest.mark.skipif(
    not SOURCE or not OUTPUT or not timeline_real.BINARY.is_file(),
    reason="Opt-in real-provider run: set PDOS_SKILL_RECALL_REAL and _OUTPUT_DIR",
)


def use_arm(registry, monkeypatch):
    if ARM.get("prompt_version"):
        monkeypatch.setattr(PromptCatalog, "active",
                            property(lambda self: self.version(ARM["prompt_version"])))
    if ARM.get("reports") == "last":
        monkeypatch.setattr(agent_client, "sent_tools",
                            lambda tools, schema: [*tools, *agent_wire.report_tools(schema)])
    if ARM.get("tool_order") == "alphabetical":
        for name, spec in list(registry._specs.items()):
            registry._specs[name] = replace(spec, rank=100)


def observed(setup, run_id):
    with Session(setup.admin) as session:
        run = session.get(AgentRun, run_id)
        calls = session.scalars(select(AgentToolCall).where(
            AgentToolCall.run_id == run_id).order_by(AgentToolCall.created_at)).all()
        events = session.scalars(select(AgentEvent).where(
            AgentEvent.run_id == run_id).order_by(AgentEvent.sequence)).all()
    main = [call for call in calls if call.tool == "model"
            and (call.execution_binding or {}).get("isolation") == "main"]
    answered = [call for call in main if isinstance(call.result, dict)]
    return {
        "state": run.state, "error_code": run.error_code,
        "skills": [event.body.get("key") for event in events
                   if event.body.get("type") == "skill_loaded"
                   and event.body.get("isolation", "main") == "main"],
        "asked": any(event.body.get("type") == "needs_input" for event in events),
        "turns": len(answered),
        # What each main turn asked for, with the provider's own token counts.
        "steps": [{
            "calls": [{"name": item.get("name"), "arguments": item.get("arguments")}
                      for item in call.result.get("calls") or []],
            "usage": call.result.get("usage"),
        } for call in answered],
        "failed": [{"tool": event.body.get("tool"), "code": event.body.get("code")}
                   for event in events if event.body.get("type") == "tool_failed"],
        "cost_micro_usd": int(sum(call.cost_charged_micro_usd or 0 for call in calls)),
        "tool_definitions": (run.versions or {}).get("tool_definitions", {}).get("main"),
    }


@pytest.mark.parametrize("setup", [{"test_authorization_hours": 4}], indirect=True)
def test_skill_recall(setup, tmp_path, monkeypatch):
    monkeypatch.setattr(timeline_real, "SOURCE", SOURCE)
    monkeypatch.setenv("PDOS_OBJECT_ROOT", str(tmp_path / "objects"))
    original = timeline_real.Bootstrap

    def arranged(*args, **kwargs):
        value = original(*args, **kwargs)
        use_arm(value.registry, monkeypatch)
        return value

    monkeypatch.setattr(timeline_real, "Bootstrap", arranged)
    ports, bootstrap, model = timeline_real.configure_model(
        setup, tmp_path, monkeypatch, "real", {"fault": None, "ideal": [], "unfinished": {}},
        budget_limits={"limit_micro_usd": 1_000_000, "input_token_limit": 50_000_000,
                       "output_token_limit": 5_000_000, "call_limit": 5_000})
    world = seed_project_world(setup)
    with Session(setup.admin) as session, session.begin():
        for item in SkillCatalog().index:
            session.add(TenantSkillEnablement(
                tenant_id=setup.tenant, skill_key=item["key"], enabled=True))
    folder = Path(OUTPUT)
    folder.mkdir(parents=True, exist_ok=True)
    spent = [sum(json.loads(path.read_text()).get("cost_micro_usd", 0)
                 for path in folder.glob("*-r*.json"))]

    async def one(environment, http, probe, repeat):
        path = folder / f"{probe['id']}-r{repeat}.json"
        if path.exists() or spent[0] >= COST_CAP:
            return
        endpoint = ("/v1/personal/agent-runs" if probe["scope"] == "personal"
                    else f"/v1/categories/{setup.category}/agent-runs")
        body = {"goal": probe["goal"], "idempotency_key": str(uuid4())}
        if probe["scope"] == "project":
            body.update(product_id=str(world["product_id"]), project_id=str(world["project_id"]))
        began = time.monotonic()
        started = await http.post(endpoint, headers=setup.headers, json=body)
        assert started.status_code == 202, started.text
        run_id = UUID(started.json()["run_id"])
        handle = environment.client.get_workflow_handle(workflow_id(setup.tenant, run_id))
        while True:
            await asyncio.sleep(1)
            facts = await asyncio.to_thread(observed, setup, run_id)
            # One more turn after the load shows what the wider tool list does to the cache.
            loaded_at = next((index for index, step in enumerate(facts["steps"], 1) if any(
                call["name"] == "skill.load" for call in step["calls"])), None)
            settled = facts["skills"] and loaded_at and (
                ARM.get("stop_at") == "load" or facts["turns"] > loaded_at)
            if (facts["state"] in TERMINAL or facts["asked"] or settled
                    or facts["turns"] >= TURNS or time.monotonic() - began > RUN_SECONDS):
                break
        if facts["state"] not in TERMINAL:
            await http.post(f"{endpoint}/{run_id}/cancel", headers=setup.headers,
                            json={"idempotency_key": "recall-stop:" + str(uuid4())})
            try:
                await asyncio.wait_for(handle.result(), 60)
            except (WorkflowFailureError, TimeoutError):
                pass
        final = await asyncio.to_thread(observed, setup, run_id)
        spent[0] += final["cost_micro_usd"]
        path.write_text(json.dumps({
            "probe": probe["id"], "repeat": repeat, "arm": ARM.get("name"),
            "model": model["model"], "seconds": round(time.monotonic() - began, 1),
            "run_id": str(run_id), "stopped_state": facts["state"], **final,
        }, ensure_ascii=False, indent=1) + "\n")
        print("PROBE", ARM.get("name"), probe["id"], repeat, final["skills"],
              [call["name"] for step in final["steps"] for call in step["calls"]][:5],
              final["cost_micro_usd"], flush=True)

    async def everything():
        environment = await WorkflowEnvironment.start_local(
            dev_server_existing_path=str(timeline_real.BINARY))
        try:
            port = TemporalPort(environment.client, task_queue="skill-recall-" + str(uuid4()))
            app = create_app(setup.engine, setup.auth, agent_runtime_ports=ports,
                             agent_api_ports=bootstrap.api_ports(port))
            plugin, activities = graph_plugin(setup.engine, technical_engine=setup.dispatch)
            legacy = KernelActivities(setup.engine, technical_engine=setup.dispatch)
            gate = asyncio.Semaphore(PARALLEL)

            async def limited(*args):
                async with gate:
                    try:
                        await one(*args)
                    except Exception as error:  # One broken probe must not lose the batch.
                        print("ERROR", args[2]["id"], type(error).__name__, str(error)[:300],
                              flush=True)

            with ThreadPoolExecutor(max_workers=PARALLEL * 2) as executor:
                async with Worker(
                    environment.client, task_queue=port.task_queue,
                    workflows=[XiaopaiGraphWork, SubtaskGraphWork],
                    activities=[*activities, legacy.reconcile],
                    plugins=[plugin], activity_executor=executor,
                ), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://synthetic.local", timeout=120) as http:
                    await asyncio.gather(*(
                        limited(environment, http, probe, repeat)
                        for repeat in range(1, REPEATS + 1) for probe in PROBES))
        finally:
            await environment.shutdown()

    asyncio.run(everything())
    with Session(setup.admin) as session:
        assert session.scalar(select(func.count()).select_from(AgentRun).where(
            AgentRun.tenant_id == setup.tenant)) > 0
    missing = [f"{probe['id']}-r{repeat}" for repeat in range(1, REPEATS + 1) for probe in PROBES
               if not (folder / f"{probe['id']}-r{repeat}.json").exists()]
    assert not missing, (spent, missing)
