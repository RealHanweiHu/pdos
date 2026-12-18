"""P292: the reporter may withdraw their own project issue before anyone follows it up.

``work.issue.record`` (小Pai T1, done at once on the requester's instruction) needs a real
reverse in the issue's own state, not a side table (P276 item 2). The append-only issue log
gains a terminal ``withdraw`` event:

- shape: ``withdraw`` names a logged issue (``issue_id``), never a G0 risk;
- ``require_issue_withdraw()``: a withdraw is only by the issue's reporter and only while the
  issue has no other follow-up; after a withdraw nothing more may be appended to that issue.
  Follow-ups of one issue are serialized by a transaction advisory lock, so a concurrent
  update and withdraw cannot both land;
- ``project_open_close_items``: a withdrawn issue is not an open item that blocks closing;
- the guard runs as ``pdos_next_owner`` and the table forces row security, so the owner gets a
  read-only ``owner_internal`` policy (the same pattern as ``work_task_changes``). Without it the
  guard saw only the project owner's rows (``project_close_inventory``): a member who is not
  the owner could never withdraw, and the "nothing after a withdraw" check failed open (agy's
  P292 review, B.1);
- no withdraw on a closed project: closing (T2) fixed the open issues into its dispositions.

Readers fold the log in Python (``tracking.fold_issues``) and drop withdrawn issues there.
"""

# ruff: noqa: E501
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_1032"
down_revision = "s0_1031"
branch_labels = depends_on = None

TABLE = "project_tracking_entries"
SHAPE = "ck_project_tracking_shape"
OLD_SHAPE = (
    "kind IN ('issue','close','cost','update','reopen') "
    "AND (kind IN ('close','update','reopen'))=(num_nonnulls(issue_id,open_item_id)=1) "
    "AND num_nonnulls(issue_id,open_item_id)<=1 "
    "AND (kind='cost')=(cost_revision IS NOT NULL) AND cost_revision>0"
)
NEW_SHAPE = (
    "kind IN ('issue','close','cost','update','reopen','withdraw') "
    "AND (kind IN ('close','update','reopen','withdraw'))=(num_nonnulls(issue_id,open_item_id)=1) "
    "AND num_nonnulls(issue_id,open_item_id)<=1 "
    "AND (kind<>'withdraw' OR issue_id IS NOT NULL) "
    "AND (kind='cost')=(cost_revision IS NOT NULL) AND cost_revision>0"
)

GUARD = f"""
CREATE FUNCTION require_issue_withdraw() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 IF NEW.issue_id IS NULL THEN RETURN NEW; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('project_issue:'||NEW.issue_id::text, 0));
 IF EXISTS (SELECT FROM {TABLE} w WHERE w.tenant_id=NEW.tenant_id AND w.issue_id=NEW.issue_id
     AND w.kind='withdraw') THEN
  RAISE EXCEPTION 'A withdrawn issue takes no further entries' USING ERRCODE='23514';
 END IF;
 IF NEW.kind='withdraw' AND EXISTS (SELECT FROM projects p WHERE p.tenant_id=NEW.tenant_id
     AND p.id=NEW.project_id AND p.status='closed') THEN
  RAISE EXCEPTION 'A closed project keeps its issues; close the issue instead'
   USING ERRCODE='23514';
 END IF;
 IF NEW.kind='withdraw' AND (
     NOT EXISTS (SELECT FROM {TABLE} i WHERE i.tenant_id=NEW.tenant_id AND i.id=NEW.issue_id
       AND i.kind='issue' AND i.project_id=NEW.project_id AND i.actor_id=NEW.actor_id)
     OR EXISTS (SELECT FROM {TABLE} f WHERE f.tenant_id=NEW.tenant_id AND f.issue_id=NEW.issue_id)
     OR length(btrim(coalesce(NEW.body->>'reason','')))=0) THEN
  RAISE EXCEPTION 'Only the reporter withdraws an issue nobody has followed up'
   USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$
"""

OPEN_FUNCTION = "project_open_close_items(uuid)"
OPEN_BEFORE = "FROM (SELECT id FROM project_tracking_entries WHERE project_id=p AND kind='issue'\n"
OPEN_AFTER = (
    "FROM (SELECT id FROM project_tracking_entries WHERE project_id=p AND kind='issue'\n"
    "       AND NOT EXISTS (SELECT FROM project_tracking_entries w WHERE w.project_id=p\n"
    "         AND w.issue_id=project_tracking_entries.id AND w.kind='withdraw')\n"
)


def _replace_fn(regprocedure: str, before: str, after: str) -> None:
    bind = op.get_bind()
    body = bind.exec_driver_sql(
        f"SELECT pg_get_functiondef('{regprocedure}'::regprocedure)"
    ).scalar_one()
    if body.count(before) != 1:
        raise RuntimeError(f"Unexpected {regprocedure} definition; inspect before migrating")
    bind.exec_driver_sql(body.replace(before, after, 1), execution_options={"no_parameters": True})


OWNER_READ = (
    f"CREATE POLICY owner_internal ON {TABLE} FOR SELECT TO pdos_next_owner USING (true)"
)


def _shape(check):
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {SHAPE}")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {SHAPE} CHECK ({check})")


def upgrade():
    ordinary_owner()
    _shape(NEW_SHAPE)
    op.execute(OWNER_READ)
    op.execute(GUARD)
    op.execute("REVOKE ALL ON FUNCTION require_issue_withdraw() FROM PUBLIC")
    op.execute(
        f"CREATE TRIGGER project_issue_withdraw BEFORE INSERT ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION require_issue_withdraw()"
    )
    _replace_fn(OPEN_FUNCTION, OPEN_BEFORE, OPEN_AFTER)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    # The check must see every tenant's rows, not the migration session's empty scope.
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"""DO $$ BEGIN
      IF EXISTS (SELECT FROM {TABLE} WHERE kind='withdraw')
      THEN RAISE EXCEPTION 'Issue withdrawals recorded after s0_1032; downgrade refused'
        USING ERRCODE='23514'; END IF; END $$""")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    _replace_fn(OPEN_FUNCTION, OPEN_AFTER, OPEN_BEFORE)
    op.execute(f"DROP TRIGGER project_issue_withdraw ON {TABLE}")
    op.execute("DROP FUNCTION require_issue_withdraw()")
    op.execute(f"DROP POLICY owner_internal ON {TABLE}")
    _shape(OLD_SHAPE)
    op.execute("SET LOCAL ROLE NONE")
