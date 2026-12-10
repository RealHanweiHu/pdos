"""P270: simplify D821 owner task relief — drop objection & delegation tables/functions.

Keeps P251 item 7's direct owner task revision (``assert_work_revision`` from s0_0987),
and replaces the extra ceremony added in s0_0987 with simpler rules for small teams:

- Drop ``work_task_objections`` and ``assert_work_task_objection()`` (communication uses
  notifications and ordinary project comments).
- Drop ``work_recipient_unavailable()`` and simplify ``assert_work_task`` review so the
  project owner may always review/accept any submitted task of their project directly.
- Drop ``project_status_delegations``, ``assert_project_status_delegation()``, and
  ``project_status_delegate()``; simplify ``assert_project_status_update`` so the project
  owner or any active ``project_members`` member may publish a weekly status update.
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0987_owner_task_relief import (
    _REVIEW_NEW as S0987_REVIEW,
)
from migrations.versions.s0_0987_owner_task_relief import (
    _STATUS_NEW as S0987_STATUS,
)
from migrations.versions.s0_0987_owner_task_relief import (
    DOWNGRADE_SQL as DROP_S0987_OBJECTS,
)
from migrations.versions.s0_0987_owner_task_relief import (
    SCHEMA_SQL as RESTORE_S0987_OBJECTS,
)
from migrations.versions.s0_0987_owner_task_relief import (
    _replace_fn,
)

revision = "s0_0988"
down_revision = "s0_0987"
branch_labels = depends_on = None

_REVIEW_SIMPLE = (
    "ELSIF v.action='review' AND prior.state='submitted'"
    " AND (prior.body->>'recipient_id'=v.actor_id::text"
    " OR (v.actor_id=v.owner_id AND v.requester_id=v.owner_id))\n"
)

_STATUS_SIMPLE = (
    "  OR (v.actor_id<>v.owner_id AND NOT EXISTS("
    "SELECT 1 FROM public.project_members m"
    " WHERE m.tenant_id=t AND m.project_id=v.project_id"
    " AND m.principal_id=v.actor_id AND m.left_at IS NULL))\n"
)

CHANGES = (
    ("assert_work_task(uuid,uuid)", S0987_REVIEW, _REVIEW_SIMPLE),
    ("assert_project_status_update(uuid,uuid)", S0987_STATUS, _STATUS_SIMPLE),
)


def upgrade() -> None:
    ordinary_owner()
    # Replace the guard functions before dropping the helper functions they called.
    for signature, before, after in CHANGES:
        _replace_fn(signature, before, after)
    for statement in DROP_S0987_OBJECTS:
        op.execute(statement)
    op.execute("SET LOCAL ROLE NONE")


def downgrade() -> None:
    ordinary_owner()
    for statement in RESTORE_S0987_OBJECTS:
        op.get_bind().exec_driver_sql(statement, execution_options={"no_parameters": True})
    for signature, before, after in CHANGES:
        _replace_fn(signature, after, before)
    op.execute("SET LOCAL ROLE NONE")
