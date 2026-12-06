"""Closed operation identities; none is a T2 or external action."""

CREATE = "work.task.create"
ASSIGN = "work.task.assign"
ACCEPT = "work.task.accept"
COMMIT = "work.commitment.accept"
START = "work.task.start"
SUBMIT = "work.task.submit"
REVIEW = "work.task.review"
REVISE = "work.task.revise"
STATUS = "work.status_update.create"
# P250 / D816: work.task.revise action by which the assignee takes back their own accept/start.
STEP_BACK = "step_back"
OPERATIONS = {
    CREATE: ("T0", "task.created"),
    ASSIGN: ("T1", "task.assigned"),
    ACCEPT: ("T1", "task.accepted"),
    COMMIT: ("T1", "commitment.accepted"),
    START: ("T1", "task.started"),
    SUBMIT: ("T1", "task.submitted"),
    REVIEW: ("T1", "task.reviewed"),
    REVISE: ("T1", "task.revised"),
    STATUS: ("T1", "project.status_updated"),
}
TASK_OPERATIONS = frozenset({CREATE, ASSIGN, ACCEPT, START, SUBMIT, REVIEW, REVISE})
