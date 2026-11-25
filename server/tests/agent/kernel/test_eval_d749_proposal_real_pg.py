"""D749 / P198 real-model check: a skeleton proposal first, items in batches after saving.

Opt-in only, like ``test_eval_prompt_ab_real_pg.py``: it runs when ``PDOS_PROMPT_AB_REAL``
names the host's model runtime metadata and ``PDOS_D749_OUTPUT`` names a folder. A new
synthetic tenant gets a category with a small parameter dictionary and proposal_drafting
enabled. Turn 1 is the category page's "准备立项提案" request; the person then saves the
proposal candidate exactly as the page does (preview, then the confirmed command); turn 2
continues the same conversation and asks for the specifications and commercial target.
Nothing is judged here; the observation records what the server saw.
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
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.session.activities import KernelActivities
from pdos_next.agent.session.models import AgentRun, AgentToolCall, TenantSkillEnablement
from pdos_next.agent.session.temporal_port import TemporalPort, workflow_id
from pdos_next.api import create_app
from pdos_next.domain.categories.preproject.models import ProposalItemVersion
from pdos_next.workflows.subtask_graph import SubtaskGraphWork
from pdos_next.workflows.worker import graph_plugin
from pdos_next.workflows.xiaopai_graph import XiaopaiGraphWork
from tests.agent.memory import test_eval_memory_timeline_real_pg as timeline_real

SOURCE = os.environ.get("PDOS_PROMPT_AB_REAL")
OUTPUT = os.environ.get("PDOS_D749_OUTPUT")
REPEAT = int(os.environ.get("PDOS_D749_REPEAT") or 1)
RUN_SECONDS = 900
REPLY = "没有更多信息，按你的理解处理。"
PREFILL = (
    "请先读取当前品类的竞品、用户声音和规格字典，结合主要场景起草一份私有立项提案。"
    "缺失信息先问我，提供可编辑候选，确认后保存。"
)
CONTINUE = "提案已保存。请继续：按规格字典写规格条目，再写目标售价、成本和数量。"
PARAMETERS = [
    ("max_pressure", "最大压力", "number", "psi", "higher"),
    ("fill_time_topup", "补气时间", "number", "s", "lower"),
    ("endurance_tires", "续航补气次数", "number", "次", "higher"),
    ("noise", "充气噪音", "number", "dB(A)", "lower"),
    ("weight", "整机重量", "number", "g", "lower"),
    ("auto_stop", "达压自动停机", "boolean", None, "neutral"),
]

pytestmark = pytest.mark.skipif(
    not SOURCE or not OUTPUT or not timeline_real.BINARY.is_file(),
    reason="Opt-in real-provider run: set PDOS_PROMPT_AB_REAL and PDOS_D749_OUTPUT",
)


def command(setup, operation, payload):
    listing = setup.client.get("/v1/categories", headers=setup.headers).json()
    items = listing.get("items", listing) if isinstance(listing, dict) else listing
    revision = next(item for item in items if item["id"] == str(setup.category))["revision"]
    body = {"command_id": str(uuid4()), "idempotency_key": str(uuid4()),
            "category_id": str(setup.category), "product_id": None,
            "expected_revision": revision, "source_read_set": [],
            "operation": operation, "payload": payload}
    path = f"/v1/categories/{setup.category}/commands"
    checked = setup.client.post(path + "/preview", headers=setup.headers, json=body)
    assert checked.status_code == 200, checked.text
    saved = setup.client.post(path, headers=setup.headers, json=checked.json()["command"])
    assert saved.status_code == 200, saved.text
    return saved.json()


def seed(setup):
    for key, name, value_type, unit, direction in PARAMETERS:
        command(setup, "category.parameter.publish", {
            "parameter_id": None, "expected_current_version": 0, "key": key, "name": name,
            "value_type": value_type, "unit": unit, "direction": direction,
            "standard_condition": None, "method": None, "acceptance_criterion": None,
            "change_note": "合成规格字典（D749 验证）",
        })
    command(setup, "category.knowledge.add", {
        "kind": "boundary",
        "content": {"definition": "车载便携电动充气泵，给轿车和 SUV 轮胎补气，带数显与预设胎压。"},
    })
    catalog = SkillCatalog()
    skill = catalog.configuration("proposal_drafting")
    # A proposal-scoped turn preloads gap_check as well (first attempt: SKILL_NOT_ENABLED).
    with Session(setup.admin) as session, session.begin():
        for key in ("proposal_drafting", "gap_check"):
            session.add(TenantSkillEnablement(tenant_id=setup.tenant,
                                              skill_key=catalog.configuration(key).key,
                                              enabled=True))
    return skill


def ledger(setup, run_id):
    """Tool outcomes the server recorded for one Run, and what the model sent to patch."""
    with Session(setup.admin) as session:
        rows = session.execute(
            select(AgentToolCall.tool, AgentToolCall.state, AgentToolCall.error_code,
                   func.count())
            .where(AgentToolCall.run_id == run_id)
            .group_by(AgentToolCall.tool, AgentToolCall.state, AgentToolCall.error_code)
        ).all()
        models = session.scalars(select(AgentToolCall.result).where(
            AgentToolCall.run_id == run_id, AgentToolCall.tool == "model")).all()
        cost = session.scalar(select(func.coalesce(func.sum(
            AgentToolCall.cost_charged_micro_usd), 0)).where(AgentToolCall.run_id == run_id))
        run = session.get(AgentRun, run_id)
        result = run.result or {}
    sent = [call for model in models for call in ((model or {}).get("calls") or [])
            if call.get("name") in {"proposal.create", "proposal.item.patch"}]
    return {
        "state": run.state, "error_code": run.error_code, "used_tokens": run.used_tokens,
        "cost_micro_usd": int(cost), "answer": result.get("summary", ""),
        "unfinished": result.get("unfinished") or [],
        "tools": [{"tool": t, "state": s, "error_code": e, "count": n} for t, s, e, n in rows],
        "sent": [{"name": call["name"], "chars": len(json.dumps(call.get("arguments"),
                                                                ensure_ascii=False)),
                  "kinds": [item.get("kind") for item in
                            ((call.get("arguments") or {}).get("ops")
                             or ((call.get("arguments") or {}).get("groups") or {}).get("items")
                             or []) if isinstance(item, dict)]}
                 for call in sent],
    }


@pytest.mark.parametrize("setup", [{"test_authorization_hours": 4}], indirect=True)
def test_skeleton_first_then_items_in_batches(setup, tmp_path, monkeypatch):
    path = Path(OUTPUT) / f"D749-r{REPEAT}.json"
    if path.exists():
        pytest.skip("Already observed")
    monkeypatch.setattr(timeline_real, "SOURCE", SOURCE)
    ports, bootstrap, model = timeline_real.configure_model(
        setup, tmp_path, monkeypatch, "real", {"fault": None, "ideal": [], "unfinished": {}})
    skill = seed(setup)
    runs = f"/v1/categories/{setup.category}/agent-runs"

    async def turn(environment, http, goal, parent=None):
        began = time.monotonic()
        started = await http.post(runs, headers=setup.headers, json={
            "goal": goal, "idempotency_key": str(uuid4()),
            **({"continue_from_run_id": str(parent)} if parent else {
                "requested_skills": [{"key": skill.key, "version": skill.version,
                                      "digest": skill.digest}]}),
        })
        assert started.status_code == 202, started.text
        run_id = UUID(started.json()["run_id"])
        handle = environment.client.get_workflow_handle(workflow_id(setup.tenant, run_id))
        task = asyncio.ensure_future(handle.result())
        answered = False
        while not task.done():
            await asyncio.wait([task], timeout=1)
            if task.done():
                break
            if time.monotonic() - began > RUN_SECONDS:
                task.cancel()
                await handle.terminate(reason="D749 evaluation time limit")
                return run_id, "timeout", round(time.monotonic() - began, 1)
            pending = await handle.query(XiaopaiGraphWork.pending_input)
            if pending and "questions" in pending[0] and not answered:
                answered = True
                reply = await http.post(
                    f"{runs}/{run_id}/answers", headers=setup.headers,
                    json={"answers": {item["id"]: REPLY for item in pending[0]["questions"]},
                          "idempotency_key": "answer:" + str(uuid4())})
                assert reply.status_code == 202, reply.text
                while await handle.query(XiaopaiGraphWork.pending_input):
                    await asyncio.sleep(0.2)
        status = (await asyncio.wait_for(task, 60)).get("status")
        return run_id, status, round(time.monotonic() - began, 1)

    async def save_candidate(http, run_id):
        """The person saves the proposal candidate the way the page does."""
        listed = (await http.get(f"{runs}/{run_id}/candidates", headers=setup.headers)).json()
        created = [item for item in listed.get("items", [])
                   if (item.get("command") or {}).get("operation") == "proposal.create"]
        if not created:
            return None, None
        candidate = created[-1]  # Candidates are listed in order; the person saves the latest.
        path = f"/v1/categories/{setup.category}/commands"
        preview = await http.post(path + "/preview", headers=setup.headers,
                                  json=candidate["command"])
        assert preview.status_code == 200, preview.text
        saved = await http.post(path, headers=setup.headers, json=preview.json()["command"])
        assert saved.status_code == 200, saved.text
        items = candidate["command"]["payload"].get("groups", {}).get("items", [])
        return saved.json(), [item.get("kind") for item in items]

    async def one(environment, http):
        first, status1, seconds1 = await turn(environment, http, PREFILL)
        record = {"repeat": REPEAT, "model": model["model"],
                  "skill": {"key": skill.key, "version": skill.version},
                  "turn1": {"run_id": str(first), "status": status1, "seconds": seconds1,
                            **ledger(setup, first)}}
        receipt, kinds = await save_candidate(http, first)
        record["saved"] = {"receipt_id": receipt and receipt["id"],
                           "proposal_id": receipt and receipt.get("subject_id"),
                           "candidate_kinds": kinds}
        if receipt is None:
            return record
        second, status2, seconds2 = await turn(environment, http, CONTINUE, first)
        with Session(setup.admin) as session:
            versions = session.scalars(select(ProposalItemVersion).where(
                ProposalItemVersion.run_id == second)).all()
            written = {}
            for version in versions:
                written[version.kind] = written.get(version.kind, 0) + 1
            mapped = sum(1 for v in versions
                         if v.kind == "spec" and (v.content or {}).get("parameter_id"))
        record["turn2"] = {"run_id": str(second), "status": status2, "seconds": seconds2,
                           "written": written, "mapped_specs": mapped,
                           **ledger(setup, second)}
        return record

    async def actual():
        environment = await WorkflowEnvironment.start_local(
            dev_server_existing_path=str(timeline_real.BINARY))
        try:
            port = TemporalPort(environment.client, task_queue="d749-" + str(uuid4()))

            def binding(*args):
                value = bootstrap.binding_for(*args)
                value.token_limit = 2_000_000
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
                    return await one(environment, http)
        finally:
            await environment.shutdown()

    record = asyncio.run(actual())
    Path(OUTPUT).mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    print("D749", REPEAT, record["turn1"]["status"], record["saved"],
          (record.get("turn2") or {}).get("status"), (record.get("turn2") or {}).get("written"))
