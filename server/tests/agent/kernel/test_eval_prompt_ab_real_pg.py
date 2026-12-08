"""One arm of a same-question real-model A/B over the main-prompt probes (D31).

Opt-in only: it sends synthetic questions to the configured provider and costs real
tokens. It runs only when ``PDOS_PROMPT_AB_REAL`` names the host's model runtime
metadata file (the API key stays in the host's secure store and is never read here)
and ``PDOS_PROMPT_AB_OUTPUT_DIR`` names the arm's folder. Everything else is the
isolated ``pdos_test`` and a local Temporal server. ``tools/xiaopai_prompt_ab.py run``
starts one process per arm and repeat; nothing is judged here.

The arm is ``PDOS_PROMPT_AB_ARM`` (JSON). Whatever it changes is set inside this
test process only; nothing here activates a prompt or edits a registry:

* ``prompt_version``: a registered main-prompt version (rule layout, tone, output
  structure, few-shot examples are all main-prompt text).
* ``tool_when``: ``{tool: 何时调用}`` replacing registered calling notes.
* ``model``: a model name from the host's metadata file.

An arm with none of these is the code as checked out, so a change that needs code
(how skills are loaded, say) is compared by running its arm from that checkout.

Each probe gets a new synthetic tenant, its documents registered through the
ordinary command, and one new Session through the registered 小Pai workflow.

A probe with ``workspace: "my_work"`` asks as a colleague who holds synthetic project
tasks (one in progress and past due, one waiting to be accepted, one handed in), so a
status question reads real work rather than an empty page (D832).

A probe with ``before`` is a conversation: its earlier turns run first in that
Session, each continued from the one before, and only the last turn is scored.
``aged_days`` on an earlier turn moves that Run's recorded times back once it has
finished (isolated evaluation database only), so the scored turn meets an answer
that is days old.
"""

import asyncio
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import (  # noqa: F401 -- fixtures for workspace probes
    original_security_work,
    work,
)
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from pdos_next.agent.domain_bindings import command_usage
from pdos_next.agent.kernel.prompts import PromptCatalog
from pdos_next.agent.session.activities import KernelActivities
from pdos_next.agent.session.models import AgentEvent, AgentRun, AgentToolCall
from pdos_next.agent.session.temporal_port import TemporalPort, workflow_id
from pdos_next.api import create_app
from pdos_next.workflows.subtask_graph import SubtaskGraphWork
from pdos_next.workflows.worker import graph_plugin
from pdos_next.workflows.xiaopai_graph import XiaopaiGraphWork
from tests.agent.enterprise_search.test_retrieval_pg import index, register
from tests.agent.memory import test_eval_memory_timeline_real_pg as timeline_real

ROOT = Path(__file__).resolve().parents[4]
SOURCE = os.environ.get("PDOS_PROMPT_AB_REAL")
OUTPUT = os.environ.get("PDOS_PROMPT_AB_OUTPUT_DIR")
ARM = json.loads(os.environ.get("PDOS_PROMPT_AB_ARM") or "{}")
REPEAT = int(os.environ.get("PDOS_PROMPT_AB_REPEAT") or 1)
ONLY = set(filter(None, os.environ.get("PDOS_PROMPT_AB_ONLY", "").split(",")))
CASE_FILE = Path(os.environ.get("PDOS_PROMPT_AB_CASES")
                 or ROOT / "docs/evaluations/xiaopai-prompt-ab-v0/cases.json")
CASES = json.loads(CASE_FILE.read_text())
OBSERVATION = "xiaopai-prompt-ab-observation/v1"
REPLY = "没有更多信息，按你的理解处理。"
RUN_SECONDS = 600
ATTEMPTS = 3
PROVIDER_FAILURES = {"EXTERNAL_OUTCOME_UNKNOWN"}

pytestmark = pytest.mark.skipif(
    not SOURCE or not OUTPUT or not timeline_real.BINARY.is_file(),
    reason="Opt-in real-provider run: set PDOS_PROMPT_AB_REAL and PDOS_PROMPT_AB_OUTPUT_DIR",
)

PROBES = [probe for probe in CASES["probes"] if not ONLY or probe["id"] in ONLY]
# What the model is given (goals and documents), as tools/xiaopai_prompt_ab.py computes it.
def given(probe):
    value = {key: probe.get(key) for key in ("id", "goal", "documents")}
    if probe.get("before"):
        value["before"] = probe["before"]
    if probe.get("during_run"):
        value["during_run"] = probe["during_run"]
    # D832: work seeded for the person asking, so a status question has something to read.
    if probe.get("workspace"):
        value["workspace"] = probe["workspace"]
    return value


INPUTS = sha256(json.dumps(
    {"documents": CASES["documents"], "probes": [given(probe) for probe in CASES["probes"]]},
    ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
ANSWERED = {"completed", "partial"}


def select_model(source, name):
    """The host entry for ``name`` and the secret slot the host pairs with it."""
    models = [item for item in source["models"] if item["model"] == name]
    if len(models) != 1:
        raise ValueError(f"The host metadata has no single model named {name}")
    slots = [item for item in source["secrets"]
             if (item["tenant_id"], item["protocol"])
             == (models[0]["tenant_id"], models[0]["protocol"])]
    if len(slots) != 1:
        raise ValueError(f"The host metadata has no single secret slot for {name}")
    return models[0], slots[0]


def use_arm(monkeypatch):
    monkeypatch.setattr(timeline_real, "SOURCE", SOURCE)
    version = ARM.get("prompt_version")
    if version:
        from pdos_next.agent.kernel import daily_reply

        monkeypatch.setattr(PromptCatalog, "active",
                            property(lambda self: self.version(version)))
        # Keep standalone probes on the main prompt under evaluation rather than
        # diverting them to xiaopai.daily@1.0.0.
        monkeypatch.setattr(daily_reply, "eligible", lambda *_, **__: False)
    if ARM.get("model"):
        def host_config(tmp_path, tenant):
            source = json.loads(Path(SOURCE).read_text())
            model, secret = select_model(source, ARM["model"])
            path = tmp_path / "model-runtime.json"
            path.touch(mode=0o600)
            path.write_text(json.dumps({
                "format_version": source["format_version"], "kms": source["kms"],
                "secrets": [{**secret, "tenant_id": str(tenant)}],
                "models": [{**model, "tenant_id": str(tenant)}],
                **({"egress": source["egress"]} if source.get("egress") else {}),
            }))
            return path, model

        monkeypatch.setattr(timeline_real, "host_config", host_config)
    limits = ARM.get("budget") or {}
    if limits:
        from pdos_next.agent.kernel import graph as kernel_graph

        default = kernel_graph.Budget

        # The main graph builds its kernel with the default budget; subgraphs name their
        # own limits and hold the class itself, so only the main graph's run changes.
        monkeypatch.setattr(kernel_graph, "Budget",
                            lambda **named: default(**{**limits, **named}))
    notes = ARM.get("tool_when") or {}
    if notes:
        original = timeline_real.Bootstrap

        def bootstrap(*args, **kwargs):
            value = original(*args, **kwargs)
            for name, when in notes.items():
                spec = value.registry._specs[name]
                usage = command_usage.registry()[name]

                def described(note, spec=spec, name=name):
                    return note.description(name, spec.tier, spec.kind,
                                            prepare_only=spec.prepare_only)

                # Only the calling note may differ between arms.
                assert described(usage) == spec.description, name
                value.registry._specs[name] = replace(
                    spec, description=described(replace(usage, when=when)))
            return value

        monkeypatch.setattr(timeline_real, "Bootstrap", bootstrap)


def observed(setup, run_id):
    """Server facts about one finished probe: the answer, the ledger, what the model saw."""
    from pdos_next.agent.domain_bindings.primitive_facades import (
        FACADE_TARGETS,
        resolve_call_target,
    )
    from pdos_next.errors import DomainError

    with Session(setup.admin) as session:
        run = session.get(AgentRun, run_id)
        rows = session.scalars(
            select(AgentToolCall).where(AgentToolCall.run_id == run_id)
        ).all()
        versions, result = run.versions or {}, run.result or {}
        prompt = (versions.get("prompt_identities") or {}).get("main") or {}
        tools = {}
        wire_tools = {}
        for row in rows:
            wire_tools.setdefault(row.tool, {})[row.state] = (
                wire_tools.get(row.tool, {}).get(row.state, 0) + 1
            )
            canonical = row.tool
            if row.tool in FACADE_TARGETS:
                try:
                    canonical, _ = resolve_call_target(session, row)
                except DomainError:
                    canonical = row.tool
            tools.setdefault(canonical, {})[row.state] = (
                tools.get(canonical, {}).get(row.state, 0) + 1
            )
        business = result.get("result") or {}
        assistant = business.get("assistant") or {}
        return {
            # The isolated database keeps the Run until it is destroyed.
            "run_id": str(run_id), "tenant_id": str(setup.tenant),
            "state": run.state, "error_code": run.error_code,
            "used_tokens": run.used_tokens, "held_tokens": run.held_tokens,
            "answer": result.get("summary", ""), "result": business,
            "questions": [item.get("question") or item.get("text") or ""
                          for item in result.get("questions") or []],
            "unfinished": result.get("unfinished") or [],
            "lookup": assistant.get("lookup"),
            "sources": [{"title": item.get("title"), "source_type": item.get("source_type"),
                         "citation_id": item.get("citation_id")}
                        for item in assistant.get("sources") or []],
            "tools": tools,
            "wire_tools": wire_tools,
            "identity": {
                "prompt_version": prompt.get("version"),
                "prompt_digest": prompt.get("content_digest"),
                "system_digest": prompt.get("system_digest"),
                "tool_definitions_digest": (versions.get("tool_definitions") or {}).get("main"),
            },
        }


def steer_applied(setup, run_id):
    """Whether the run read the mid-run message at a model turn (event ``steer_applied``)."""
    with Session(setup.admin) as session:
        return bool(session.scalar(select(func.count()).select_from(AgentEvent).where(
            AgentEvent.run_id == run_id, AgentEvent.body["type"].astext == "steer_applied")))


def finished_at(setup, run_id):
    """When the Run reached a final state, as its own run_state events record it (UTC)."""
    from datetime import UTC

    with Session(setup.admin) as session:
        moment = session.scalar(select(func.max(AgentEvent.created_at)).where(
            AgentEvent.run_id == run_id, AgentEvent.body["type"].astext == "run_state",
            AgentEvent.body["status"].astext.in_(
                ("completed", "partial", "failed", "cancelled"))))
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if moment else None


def age(setup, run_id, days):
    """Move everything a finished Run recorded ``days`` back. Evaluation database only.

    Every row that names the Run carries its own time (events, tool calls, the memory
    episode whose ``as_of`` the model is shown), so all of them move together; moving
    only some would leave the next turn two different answers to "when". The rows are
    otherwise immutable, so their guards are switched off for these statements by the
    database owner. Times written inside stored JSON are not touched.
    """
    with Session(setup.admin) as session, session.begin():
        session.execute(text("SET LOCAL session_replication_role = replica"))
        tables = session.scalars(text(
            "SELECT c.table_name FROM information_schema.columns c "
            "JOIN information_schema.tables t USING (table_schema, table_name) "
            "WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' "
            "AND c.column_name IN ('run_id', 'created_at') "
            "GROUP BY c.table_name HAVING count(*) = 2 ORDER BY c.table_name")).all()
        for table, column in [*((name, "run_id") for name in tables), ("agent_runs", "id")]:
            session.execute(
                text(f'UPDATE "{table}" SET created_at = created_at - make_interval(days => :days)'
                     f" WHERE {column} = :run"), {"days": days, "run": run_id})


def provide(setup, names):
    for name in names:
        document = CASES["documents"][name]
        assert index(setup, register(setup, document["title"], document["body"]))[
            "status"] == "ready"


def seed_my_work(request, setup):
    """D832: work for a status question, held by the peer, who then asks.

    The recipe is the one test_personal_work_reads_pg checks against the page's numbers:
    the peer has two tasks on hand (one in progress, due three days ago; one handed in)
    and one assignment still to accept.
    """
    from datetime import UTC, datetime, timedelta

    from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, CREATE, START, SUBMIT

    loop = request.getfixturevalue("work")
    peer = setup.peer

    def step(operation, *, actor=None, **fields):
        return flow.execute(loop, operation, flow.payload(loop, **fields), actor=actor)[1]

    def task(title, goal, key, text, due_days):
        created = step(
            CREATE, title=title, goal=goal, plan_task=None,
            outcomes=[{"key": key, "text": text, "required": True}],
            due_at=(datetime.now(UTC) + timedelta(days=due_days)).isoformat())
        return step(ASSIGN, task=flow.task_ref(created), assignee_id=str(peer),
                    recipient_id=str(setup.human))

    late = task("EVT 结构件图纸冻结", "冻结 EVT 外壳图纸", "cad", "3D 图纸", -3)
    late = step(ACCEPT, task=flow.task_ref(late), actor=peer)
    step(START, task=flow.task_ref(late), actor=peer, **flow.clock_fields())
    task("DVT 样机包装确认", "确认包装方案", "pack", "包装单", 5)
    handed = task("EMC 预扫报告提交", "提交预扫报告", "emc", "EMC 报告", 2)
    handed = step(ACCEPT, task=flow.task_ref(handed), actor=peer)
    handed = step(START, task=flow.task_ref(handed), actor=peer, **flow.clock_fields())
    step(SUBMIT, task=flow.task_ref(handed), actor=peer, **flow.clock_fields(),
         results=[{"key": "emc", "text": "预扫通过", "status": "present",
                   "sources": [loop.source]}])
    return {"Authorization": f"Bearer {setup.tokens[peer]}"}


def lend_budget(setup, principal):
    """The asker's own model budget, the same limits as the person who configured the model
    (isolated evaluation database only; a run draws on its requester's budget)."""
    from pdos_next.agent.session.models import ValidationBudget

    with Session(setup.admin) as session, session.begin():
        held = session.scalars(select(ValidationBudget).where(
            ValidationBudget.tenant_id == setup.tenant,
            ValidationBudget.requester_id == setup.human,
            ValidationBudget.active.is_(True))).one()
        session.add(ValidationBudget(
            id=uuid4(), tenant_id=setup.tenant, requester_id=principal, active=True,
            development_unlimited=held.development_unlimited,
            limit_micro_usd=held.limit_micro_usd, input_token_limit=held.input_token_limit,
            output_token_limit=held.output_token_limit, call_limit=held.call_limit,
            revision=1))


def target(probe):
    """Where this probe's observation goes; a run the provider lost is set aside and redone."""
    path = Path(OUTPUT) / f"{probe['id']}-r{REPEAT}.json"
    if not path.exists():
        return path
    earlier = json.loads(path.read_text())
    lost = (earlier.get("status") in {"timeout", "setup_failed"}
            or earlier.get("error_code") in PROVIDER_FAILURES)
    attempts = len(list(path.parent.glob(f"{path.stem}.attempt*-failed.json")))
    if not lost or attempts + 1 >= ATTEMPTS:
        return None
    path.rename(path.with_name(f"{path.stem}.attempt{attempts + 1}-failed.json"))
    return path


@pytest.mark.parametrize("setup", [{"test_authorization_hours": 4}], indirect=True)
@pytest.mark.parametrize("probe", PROBES, ids=lambda item: item["id"])
def test_real_model_answers_probe(setup, tmp_path, monkeypatch, request, probe):
    path = target(probe)
    if path is None:
        pytest.skip("Already observed")
    use_arm(monkeypatch)
    asker = setup.headers
    if probe.get("workspace") == "my_work":
        asker = seed_my_work(request, setup)
    # P133: isolated subtasks (assistant.extract / assistant.compare) store sealed private
    # transcripts under PDOS_OBJECT_ROOT; without it material_store() returns None.
    monkeypatch.setenv("PDOS_OBJECT_ROOT", str(tmp_path / "objects"))
    before = probe.get("before", [])
    # The first turn's documents are there before anything runs; later turns add theirs.
    provide(setup, (before[0] if before else probe).get("documents", []))
    # No memory fault and no idealised memory: the product's own memory path, as in "real".
    # Non-MiniMax models enforce explicit wallet caps (no development_unlimited_budget), so
    # allocate a per-probe evaluation budget that accommodates multi-turn runs cleanly.
    eval_budget = {
        "limit_micro_usd": 10_000_000,
        "input_token_limit": 1_500_000,
        "output_token_limit": 200_000,
        "call_limit": 40,
    }
    ports, bootstrap, model = timeline_real.configure_model(
        setup, tmp_path, monkeypatch, "real", {"fault": None, "ideal": [], "unfinished": {}},
        model_options=ARM.get("model_options"),
        budget_limits=eval_budget,
    )
    if probe.get("workspace") == "my_work":
        lend_budget(setup, setup.peer)
    runs = f"/v1/categories/{setup.category}/agent-runs"

    async def turn(environment, http, goal, parent=None, memory_off=False, during=None):
        """One Run to its end: (run id, status, questions it asked, seconds).

        ``during`` is posted as the person's mid-run message (P180) right after the
        start, the same moment for every arm; the run reads it at its next model turn.
        """
        began = time.monotonic()
        started = await http.post(runs, headers=asker, json={
            "goal": goal, "idempotency_key": str(uuid4()),
            **({"continue_from_run_id": str(parent)} if parent else {}),
            # “本轮不记”: this turn leaves no memory episode behind.
            **({"memory_turn_off": True} if memory_off else {})})
        assert started.status_code == 202, started.text
        run_id = UUID(started.json()["run_id"])
        if during:
            steered = await http.post(
                f"{runs}/{run_id}/steer", headers=asker,
                json={"text": during, "idempotency_key": "steer:" + str(uuid4())})
            assert steered.status_code == 202, steered.text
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
                await handle.terminate(reason="prompt A/B evaluation time limit")
                break
            pending = await handle.query(XiaopaiGraphWork.pending_input)
            # One neutral reply, the same for every arm; a second round stays unanswered.
            if pending and "questions" in pending[0] and not asked:
                asked.extend(item.get("text") or item.get("question") or ""
                             for item in pending[0]["questions"])
                submitted = await http.post(
                    f"{runs}/{run_id}/answers", headers=asker,
                    json={"answers": {item["id"]: REPLY for item in pending[0]["questions"]},
                          "idempotency_key": "answer:" + str(uuid4())})
                assert submitted.status_code == 202, submitted.text
                while await handle.query(XiaopaiGraphWork.pending_input):
                    await asyncio.sleep(0.2)
        status = "timeout"
        if not timed_out:
            status = (await asyncio.wait_for(task, 60)).get("status")
        return run_id, status, asked, round(time.monotonic() - began, 1)

    async def one(environment, http):
        common = {"version": OBSERVATION, "arm": ARM.get("name"), "repeat": REPEAT,
                  "probe": probe["id"], "inputs_sha256": INPUTS}
        earlier, parent = [], None
        for position, item in enumerate(before):
            if position:
                await asyncio.to_thread(provide, setup, item.get("documents", []))
            run_id, status, asked, seconds = await turn(
                environment, http, item["goal"], parent, item.get("memory_off", False))
            if item.get("aged_days"):
                age(setup, run_id, item["aged_days"])
            facts = observed(setup, run_id)
            earlier.append({
                "run_id": str(run_id), "goal": item["goal"], "status": status,
                "error_code": facts["error_code"], "seconds": seconds,
                "used_tokens": facts["used_tokens"], "answer": facts["answer"],
                "clarifications": asked, "aged_days": item.get("aged_days", 0),
                "memory_off": item.get("memory_off", False),
                "completed_at": finished_at(setup, run_id)})
            if status not in ANSWERED:
                # Nothing to continue from: the scored turn never ran, and is redone.
                return {**common, "status": "setup_failed", "error_code": facts["error_code"],
                        "seconds": sum(row["seconds"] for row in earlier),
                        "used_tokens": 0, "held_tokens": facts["held_tokens"],
                        "total_tokens": sum(row["used_tokens"] or 0 for row in earlier),
                        "answer": "", "result": {}, "questions": [], "clarifications": [],
                        "unfinished": [], "sources": [], "tools": {}, "before": earlier,
                        "identity": {**facts["identity"], "model": model["model"],
                                     "model_version": model["model_version"]}}
            parent = run_id
        if before:
            await asyncio.to_thread(provide, setup, probe.get("documents", []))
        run_id, status, asked, seconds = await turn(
            environment, http, probe["goal"], parent, during=probe.get("during_run"))
        facts = observed(setup, run_id)
        record = {
            **common, "status": status, "seconds": seconds,
            "clarifications": asked, **facts,
            **({"steer_applied": steer_applied(setup, run_id)}
               if probe.get("during_run") else {}),
            "identity": {**facts["identity"], "model": model["model"],
                         "model_version": model["model_version"]},
        }
        if before:
            from datetime import UTC, datetime

            record.update(
                before=earlier,
                finished_at=finished_at(setup, run_id)
                or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                total_tokens=(facts["used_tokens"] or 0)
                + sum(row["used_tokens"] or 0 for row in earlier))
        return record

    async def actual():
        environment = await WorkflowEnvironment.start_local(
            dev_server_existing_path=str(timeline_real.BINARY))
        try:
            port = TemporalPort(environment.client, task_queue="prompt-ab-" + str(uuid4()))

            def binding(*args):
                value = bootstrap.binding_for(*args)
                value.token_limit = 2_000_000  # Same per-run allowance as the real evaluations.
                return value

            app = create_app(
                setup.engine, setup.auth, agent_runtime_ports=ports,
                agent_api_ports=replace(bootstrap.api_ports(port), binding_for=binding),
            )
            plugin, run_activities = graph_plugin(setup.engine, technical_engine=setup.dispatch)
            legacy = KernelActivities(setup.engine, technical_engine=setup.dispatch)
            with ThreadPoolExecutor(max_workers=4) as executor:
                async with Worker(
                    environment.client, task_queue=port.task_queue,
                    workflows=[XiaopaiGraphWork, SubtaskGraphWork],
                    activities=[*run_activities, legacy.reconcile],
                    plugins=[plugin], activity_executor=executor,
                ), httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://synthetic.local",
                ) as http:
                    return await one(environment, http)
        finally:
            await environment.shutdown()

    record = asyncio.run(actual())
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    print("PROBE", ARM.get("name"), REPEAT, probe["id"], record["status"], record["seconds"],
          record["used_tokens"], record["answer"][:160].replace("\n", " "))
    # What the arm asked for is what the model actually got.
    if ARM.get("prompt_version") and record["status"] != "setup_failed":
        assert record["identity"]["prompt_version"] == ARM["prompt_version"]
    assert record["held_tokens"] == 0
