"""The one durable 小Pai workflow: the registered graph runs one Activity per node.

Temporal owns node execution, waiting, cancellation and recovery (P100). Questions and
confirmations resume the same graph by committed answer reference.
"""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

from pdos_next.workflows.definitions import GRAPHS_BY_PROTOCOL, graph_protocol
from pdos_next.workflows.graph_runtime import AnswerRefs, check_reference, close_run, drive

OPEN = {
    "start_to_close_timeout": timedelta(minutes=1),
    "retry_policy": RetryPolicy(maximum_interval=timedelta(minutes=1)),
}


@workflow.defn
class XiaopaiGraphWork:
    def __init__(self):
        self.answers = AnswerRefs()
        self.waiting = None

    @workflow.signal
    def resume(self, answer_ref: str):
        # A committed answer reference, never answer text or authorization.
        self.answers.offer(answer_ref)

    @workflow.query
    def pending_input(self):
        return self.waiting

    def _waiting(self, value):
        self.waiting = value

    def _rollover(self, reference, opened, protocol):
        def hand_over(values):
            workflow.continue_as_new(args=[reference, {
                "opened": opened,
                **({"graph_protocol": protocol} if protocol >= 2 else {}),
                "values": {**values, "rolled_at": values.get("turns", 0)},
                "answers": list(self.answers.queue),
                "seen": sorted(self.answers.seen),
            }])

        return hand_over

    @workflow.run
    async def run(self, reference: dict, carried: dict | None = None):
        protocol = graph_protocol(carried)
        hook_pipeline = workflow.patched("xiaopai-hook-pipeline-v1")
        check_reference(reference)
        if carried is not None:
            opened = carried["opened"]
            self.answers.queue = list(carried["answers"])
            self.answers.seen = set(carried["seen"])
        else:
            # A reference this workflow may not run fails here and leaves the run as
            # it was. A refusal after the envelope matched the run comes back closed
            # (status "failed", reason recorded at stage "open") and is returned below.
            while True:
                opened = await workflow.execute_activity(
                    "open_xiaopai_graph_run", {**reference, "kind": "any"}, **OPEN,
                )
                if opened["status"] != "waiting_input":
                    break
                # The worker has no model configuration: wait for the person to retry.
                if protocol >= 2:
                    self.waiting = [{"type": "model_configuration"}]
                await workflow.wait_condition(lambda: bool(self.answers.queue))
                self.answers.queue.pop(0)
                self.waiting = None
            if opened["status"] != "running":
                return opened
        try:
            state = await drive(
                GRAPHS_BY_PROTOCOL[protocol][opened["kind"]],
                {key: opened[key] for key in ("run_id", "cancel_epoch", "goal") if key in opened},
                {**reference, "writer_id": opened["writer_id"], "hook_pipeline": hook_pipeline},
                self.answers,
                waiting=self._waiting,
                carried=None if carried is None else {
                    "values": carried["values"], "after": "tools",
                },
                rollover=self._rollover(reference, opened, protocol),
            )
        except ActivityError as error:
            return await close_run(
                reference, error, grace_seconds=opened["reconcile_after_seconds"],
            )
        return {"run_id": reference["subject_id"], "status": state["output"]["status"]}
