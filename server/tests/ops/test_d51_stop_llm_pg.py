"""D51 停 LLM 可见失能: AI entries degrade visibly on the production Worker (zero LLM).

Opt-in (PDOS_D51_ACCEPTANCE=1) inside this worktree's marked synthetic environment with
the self-hosted PostgreSQL-backed Temporal (tools/workflow_environment.py). The tenant
has no usable model: first no configuration at all, then a configuration that the
tenant administrator has switched off. The unmodified production Worker runs as a
subprocess with a tripwire on every provider entry point and real HTTP transport.

Observed for each AI entry (小Pai run started from the page/chat API):
- the run does not crash or hang: it ends in a stable state with a public error code;
- the run read gives the requester a cause and a next step in words (run_failure);
- the Temporal workflow ends normally (no workflow-task failure, no nondeterminism);
- the Worker process stays up, logs no traceback, and makes zero provider/HTTP calls;
- tenant maintenance and event delivery keep running on the same Worker.
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from temporalio.client import Client, WorkflowExecutionStatus

from pdos_next.agent.session.models import AgentRun
from pdos_next.agent.session.temporal_port import workflow_id
from pdos_next.api import create_app
from tests.agent.kernel.test_model_configuration_transactions import configured, submit

pytestmark = pytest.mark.skipif(
    os.environ.get("PDOS_D51_ACCEPTANCE") != "1", reason="D51 acceptance is explicit opt-in"
)
REPORT = os.environ.get("PDOS_D51_REPORT")
ACTIVE = {"queued", "accepted", "running", "starting"}


def wait_for(predicate, process, seconds=90):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        assert process.poll() is None, "production Worker exited"
        value = predicate()
        if value:
            return value
        time.sleep(0.3)
    raise AssertionError("did not reach the expected state")


async def temporal_view(tenant, run_ids):
    client = await Client.connect(
        os.environ["PDOS_TEMPORAL_ADDRESS"], namespace=os.environ["PDOS_TEMPORAL_NAMESPACE"]
    )
    runs = {}
    for identity in run_ids:
        handle = client.get_workflow_handle(workflow_id(tenant, identity))
        description = await handle.describe()
        history = await handle.fetch_history()
        activities = [
            e.activity_task_scheduled_event_attributes.activity_type.name
            for e in history.events
            if e.HasField("activity_task_scheduled_event_attributes")
        ]
        task_failures = sum(
            e.HasField("workflow_task_failed_event_attributes") for e in history.events
        )
        runs[str(identity)] = {
            "temporal_status": description.status.name,
            "events": len(history.events),
            "activities": activities,
            "workflow_task_failures": task_failures,
        }
    others = {}
    async for row in client.list_workflows(limit=2000):
        if str(tenant) in row.id:
            key = f"{row.workflow_type}|{row.status.name}"
            others[key] = others.get(key, 0) + 1
    return runs, others


def test_ai_entries_degrade_visibly_and_worker_makes_zero_model_calls(setup, tmp_path):
    assert os.environ["PDOS_TEMPORAL_ADDRESS"].startswith("127.0.0.1:")
    tripwire = tmp_path / "tripwire.log"
    (tmp_path / "objects").mkdir(mode=0o700)
    environment = dict(
        os.environ,
        PDOS_WORKFLOW_TENANTS=str(setup.tenant),
        PDOS_WORKFLOWS_ENABLED="1",
        PDOS_OBJECT_ROOT=str(tmp_path / "objects"),
        PDOS_OBJECT_LIFECYCLE_PROFILE="local-synthetic-v1",
        PDOS_FILE_SECURITY_PROFILE="local-synthetic-v1",
        PDOS_D51_TRIPWIRE_FILE=str(tripwire),
    )
    log_path = tmp_path / "worker.log"
    app = create_app(setup.engine, setup.auth, workflow_enabled=True)
    path = f"/v1/categories/{setup.category}/agent-runs"
    report = {"model_states": {}}
    started_at = time.monotonic()
    with log_path.open("wb") as log:
        worker = subprocess.Popen(
            [sys.executable, "-m", "tests.ops.d51_offline_worker"],
            env=environment, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            with TestClient(app) as api:

                def run_once(label, expected_reason):
                    payload = {
                        "goal": f"D51 停 LLM 合成问题（{label}）",
                        "idempotency_key": str(uuid4()),
                        "product_id": str(setup.product),
                    }
                    started = api.post(path, headers=setup.headers, json=payload)
                    assert started.status_code == 202, started.text
                    identity = UUID(started.json()["run_id"])
                    t0 = time.monotonic()

                    def settled():
                        read = api.get(f"{path}/{identity}", headers=setup.headers)
                        assert read.status_code == 200, read.text
                        return read.json() if read.json()["status"] not in ACTIVE else None

                    body = wait_for(settled, worker)
                    events = api.get(f"{path}/{identity}/events", headers=setup.headers).json()
                    report["model_states"][label] = {
                        "run_id": str(identity),
                        "seconds_to_settle": round(time.monotonic() - t0, 2),
                        "status": body["status"],
                        "error_code": body["error_code"],
                        "failure": body["failure"],
                        "event_types": [row["event"]["type"] for row in events["items"]],
                    }
                    # Visible, actionable degradation; never a silent success.
                    assert body["status"] != "completed"
                    assert body["error_code"], body
                    assert body["failure"] and body["failure"].get("cause"), body
                    assert "模型" in body["failure"]["cause"] + body["failure"].get("next_step", "")
                    # The registered reason survives: ask the administrator, retry won't help.
                    assert body["error_code"] == "SOURCE_UNAVAILABLE"
                    assert body["failure"]["reason"] == expected_reason, body["failure"]
                    assert body["failure"]["retry"] is False and "管理员" in body["failure"][
                        "next_step"]
                    return identity

                missing = run_once("未配置模型", "MODEL_NOT_CONFIGURED")
                client, _, command = configured(setup)
                saved, _ = submit(setup, client, command)
                assert saved.status_code == 200, saved.text
                command = {
                    **command,
                    "command_id": str(uuid4()),
                    "idempotency_key": str(uuid4()),
                    "payload": {**command["payload"], "expected_revision": 1, "enabled": False},
                }
                disabled, _ = submit(setup, client, command)
                assert disabled.status_code == 200, disabled.text
                client.close()
                switched_off = run_once("模型已停用", "MODEL_DISABLED")
                # The Worker keeps serving other work: maintenance and delivery discovery.
                time.sleep(5)
                assert worker.poll() is None
                runs, others = asyncio.run(temporal_view(setup.tenant, [missing, switched_off]))
                report["temporal_runs"] = runs
                report["tenant_workflows"] = others
                for value in runs.values():
                    assert value["temporal_status"] == WorkflowExecutionStatus.COMPLETED.name
                    assert value["workflow_task_failures"] == 0
                assert any(key.startswith("TenantMaintenance|") for key in others), others
                with Session(setup.admin) as s:
                    held = s.scalar(select(func.coalesce(func.sum(AgentRun.held_tokens), 0)).where(
                        AgentRun.tenant_id == setup.tenant))
                assert held == 0
                report["held_tokens"] = int(held)
        finally:
            worker.terminate()
            try:
                exit_code = worker.wait(timeout=90)
            except subprocess.TimeoutExpired:
                worker.kill()
                exit_code = worker.wait()
    text = log_path.read_text(errors="replace")
    blocked = tripwire.read_text().splitlines() if tripwire.exists() else []
    report.update(
        worker_exit_code=exit_code,
        worker_tracebacks=text.count("Traceback"),
        worker_expected_node_refusals=text.count(
            "ApplicationError: SOURCE_UNAVAILABLE: 执行节点未通过服务器核对"
        ),
        worker_unexpected_errors=text.count("Unexpected ") + text.count("INTERNAL_ERROR"),
        worker_nondeterminism=text.count("Nondeterminism"),
        blocked_provider_or_http_calls=blocked,
        elapsed_seconds=round(time.monotonic() - started_at, 1),
    )
    if REPORT:
        Path(REPORT).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    assert blocked == [], blocked
    # Every traceback is the Temporal SDK logging an expected non-retryable node refusal
    # (MODEL_NOT_CONFIGURED / MODEL_DISABLED); nothing unexpected, no nondeterminism.
    assert report["worker_tracebacks"] == report["worker_expected_node_refusals"], text[-4000:]
    assert report["worker_unexpected_errors"] == 0 and report["worker_nondeterminism"] == 0
    assert exit_code == 0
