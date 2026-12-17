"""P269: a test Run starts against its planned window; the start promise is retired.

`verification.schedule.promise` (D917) made the tester record a named promise of the
start time before `test.run.start` was allowed. The command, its kernel branch and the 我的工作
承诺 views are gone; this revision only relaxes the request row check that tied
`timeline.promised_start` to every executing/reported/disposed request, so a request can go
from accepted straight to executing.

- `scheduled` still requires a promise (old rows; nothing new reaches that status);
- executing/reported/disposed may carry an old promise or none;
- draft/offered/accepted still carry none.

The unnamed baseline check is found by its pinned live definition (as captured at s0_0982), so
a drifted database fails loudly instead of losing a different check. Old promise facts,
receipts, audit entries and outbox events stay as written; the operation stays allowed in
`verification_launch_facts` and the state/operation check so those rows remain valid.
Downgrade restores the old check and refuses while any request started without a promise.
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

import sqlalchemy as sa
from alembic import op

revision = "s0_0984"
down_revision = "s0_0982"
branch_labels = depends_on = None

TABLE = "verification_formal_requests"

# pg_get_constraintdef of the check at s0_0982.
PINNED = (
    "CHECK (COALESCE(\n"
    "CASE\n"
    "    WHEN ((status)::text = ANY ((ARRAY['scheduled'::character varying, 'executing'::character varying, 'reported'::character varying, 'disposed'::character varying])::text[])) THEN (jsonb_typeof(((request_snapshot -> 'timeline'::text) -> 'promised_start'::text)) = 'object'::text)\n"
    "    ELSE (((request_snapshot -> 'timeline'::text) -> 'promised_start'::text) = 'null'::jsonb)\n"
    "END, false))"
)
# The same check as deparsed on databases whose baseline was built before the reset chain
# settled its literal form (pdos-live, 12-17 cutover rehearsal): identical meaning, the
# varchar-to-text casts are written per element instead of on the array.
LEGACY = (
    "CHECK (COALESCE(\n"
    "CASE\n"
    "    WHEN ((status)::text = ANY (ARRAY[('scheduled'::character varying)::text, ('executing'::character varying)::text, ('reported'::character varying)::text, ('disposed'::character varying)::text])) THEN (jsonb_typeof(((request_snapshot -> 'timeline'::text) -> 'promised_start'::text)) = 'object'::text)\n"
    "    ELSE (((request_snapshot -> 'timeline'::text) -> 'promised_start'::text) = 'null'::jsonb)\n"
    "END, false))"
)
OLD = (
    "COALESCE(CASE WHEN status IN ('scheduled','executing','reported','disposed') THEN "
    "jsonb_typeof(request_snapshot->'timeline'->'promised_start')='object' ELSE "
    "request_snapshot->'timeline'->'promised_start'='null'::jsonb END, false)"
)
NEW = (
    "COALESCE(CASE WHEN status='scheduled' THEN "
    "jsonb_typeof(request_snapshot->'timeline'->'promised_start')='object' "
    "WHEN status IN ('executing','reported','disposed') THEN "
    "jsonb_typeof(request_snapshot->'timeline'->'promised_start') IN ('object','null') ELSE "
    "request_snapshot->'timeline'->'promised_start'='null'::jsonb END, false)"
)


def _named(definition_matches):
    rows = op.get_bind().execute(
        sa.text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'public.verification_formal_requests'::regclass "
            "AND contype = 'c' AND pg_get_constraintdef(oid) LIKE '%promised_start%'"
        )
    ).all()
    names = [name for name, definition in rows if definition_matches(definition)]
    if len(rows) != 1 or len(names) != 1:
        raise RuntimeError("Expected the one pinned promised_start request check")
    return names[0]


def upgrade():
    name = _named(lambda definition: definition in (PINNED, LEGACY))
    op.drop_constraint(name, TABLE, type_="check")
    op.create_check_constraint(name, TABLE, NEW)


def downgrade():
    op.execute(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE")
    op.execute(
        f"""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM {TABLE} WHERE NOT ({OLD})) THEN
        RAISE EXCEPTION 'A test Run started without a promise requires this revision'
          USING ERRCODE='23514';
      END IF;
    END $$"""
    )
    name = _named(lambda definition: "'null'" in definition and "'object'" in definition)
    op.drop_constraint(name, TABLE, type_="check")
    op.create_check_constraint(name, TABLE, OLD)
