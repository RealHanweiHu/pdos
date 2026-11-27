"""Replace a worker while an unmarked pre-upgrade run is waiting for a retry signal."""

import asyncio
from pathlib import Path
from uuid import uuid4

from temporalio import activity, workflow

from pdos_next.workflows.graph_runtime import AnswerRefs
from pdos_next.workflows.xiaopai_graph import OPEN, XiaopaiGraphWork


@workflow.defn(name="XiaopaiGraphWork")
class OldWaitingRun:
    def __init__(self):
        self.answers = AnswerRefs()

    @workflow.signal
    def resume(self, answer_ref: str):
        self.answers.offer(answer_ref)

    @workflow.query
    def pending_input(self):
        return "waiting"

    @workflow.run
    async def run(self, reference: dict):
        while True:
            opened = await workflow.execute_activity(
                "open_xiaopai_graph_run",
                {**reference, "kind": "any"},
                **OPEN,
            )
            if opened["status"] != "waiting_input":
                return opened
            await workflow.wait_condition(lambda: bool(self.answers.queue))
            self.answers.queue.pop(0)


def test_old_wait_resumes_on_new_worker_and_both_histories_replay():
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Replayer, Worker

    async def exercise():
        env = await WorkflowEnvironment.start_local(
            dev_server_existing_path=str(
                Path(__file__).resolve().parents[3] / ".local/tools/temporal"
            )
        )
        calls = {}

        @activity.defn(name="open_xiaopai_graph_run")
        async def opening(reference: dict):
            key = reference["subject_id"]
            calls[key] = calls.get(key, 0) + 1
            return {"status": "waiting_input" if calls[key] == 1 else "completed"}

        queue = f"rolling-{uuid4()}"

        def worker(cls):
            return Worker(env.client, task_queue=queue, workflows=[cls], activities=[opening])

        async def start():
            ref = {
                k: str(uuid4())
                for k in ("tenant_id", "subject_id", "actor_id", "requester_id", "category_id")
            }
            h = await env.client.start_workflow(
                "XiaopaiGraphWork", ref, id=ref["subject_id"], task_queue=queue
            )
            while not any(
                e.HasField("activity_task_completed_event_attributes")
                for e in (await h.fetch_history()).events
            ):
                await asyncio.sleep(0.05)
            return h

        try:
            async with worker(OldWaitingRun):
                old = await start()
                await old.query("pending_input")
            async with worker(XiaopaiGraphWork):
                new = await start()
                assert await old.query("pending_input") is None
                assert await new.query("pending_input") == [{"type": "model_configuration"}]
                for handle in (old, new):
                    await handle.signal("resume", str(uuid4()))
                    assert await handle.result() == {"status": "completed"}
                    await Replayer(workflows=[XiaopaiGraphWork]).replay_workflow(
                        await handle.fetch_history()
                    )
            assert list(calls.values()) == [2, 2]
        finally:
            await env.shutdown()

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_release_replays_recorded_b3aac07b_history_with_worker_registry():
    from temporalio.client import WorkflowHistory
    from temporalio.worker import Replayer

    from pdos_next.workflows.worker import registered_graph_plugin, registered_workflows

    fixture = Path(__file__).parent / "fixtures" / "b3aac07b-model-retry.json"
    history = WorkflowHistory.from_json("w4-model-configuration-wait", fixture.read_text())
    assert any(
        event.HasField("workflow_execution_signaled_event_attributes") for event in history.events
    )
    asyncio.run(
        Replayer(
            workflows=registered_workflows(), plugins=[registered_graph_plugin()]
        ).replay_workflow(history)
    )


def test_continue_as_new_preserves_protocol_and_rejects_future_versions(monkeypatch):
    import pytest

    from pdos_next.workflows.definitions import graph_protocol

    monkeypatch.setattr(workflow, "patched", lambda _: True)
    assert graph_protocol(None) == 2
    assert graph_protocol({}) == 1
    assert graph_protocol({"graph_protocol": 2}) == 2
    with pytest.raises(RuntimeError, match="Unsupported"):
        graph_protocol({"graph_protocol": 3})
