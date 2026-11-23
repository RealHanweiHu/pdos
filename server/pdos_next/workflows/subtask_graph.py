"""One durable isolated read, identified by its parent's claimed execution key."""

import hashlib

from temporalio import workflow

from .graph_runtime import AnswerRefs, drive, workflow_id


def child_id(run_id, execution_key):
    suffix = hashlib.sha256(execution_key.encode()).hexdigest()
    return f"xiaopai-subtask:{run_id}:{suffix}"


@workflow.defn
class SubtaskGraphWork:
    @workflow.run
    async def run(self, work, context, epoch):
        from temporalio.exceptions import ApplicationError

        info = workflow.info()
        if (
            not info.parent
            or info.parent.workflow_id != workflow_id(context["tenant_id"], context["subject_id"])
            or info.workflow_id != child_id(context["subject_id"], work["execution_key"])
        ):
            raise ApplicationError("Invalid subtask reference", non_retryable=True)
        result = await drive(
            "xiaopai-subtask", {"work": work, "epoch": epoch}, context, AnswerRefs()
        )
        return result["work"]
