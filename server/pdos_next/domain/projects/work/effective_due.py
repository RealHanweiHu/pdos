"""A task's due date as SQL (P253).

Since D853 there is no other source: internal commitments are gone from the code, so a task's
date is its own `due_at` and nothing else. One expression, used by the due-date reminders,
the cockpit exception count, the personal task list and project health.
"""

from sqlalchemy import DateTime, cast

from .models import WorkTaskVersion

# States whose passed due date makes a task overdue (D878: the overview count, project health
# and 小Pai's task read share this one list).
OVERDUE_STATES = ("assigned", "accepted", "in_progress")


def due_at(task=WorkTaskVersion):
    """The task version's own due date (NULL when it has none)."""
    return cast(task.body["due_at"].astext, DateTime(timezone=True))
