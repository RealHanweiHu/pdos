"""P258 / D857: one project issue list — issues and risks share one append-only event log.

The pre-Build tracking log gains ``update`` and ``reopen`` events and may target a native
G0 risk (``open_item_id``) as well as a logged issue (``issue_id``). An issue can be closed
again after a reopen, so the one-close-per-issue uniqueness goes. Every member, and the person
the G0 decision named, may follow up a G0 risk. The old named follow-up history is copied over
as close/reopen events; the follow-up tables stay read-only until their retirement (D859).
"""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0977"
down_revision = "s0_0976"
branch_labels = depends_on = None

TABLE = "project_tracking_entries"
SHAPE = "ck_project_tracking_shape"
VISIBLE = """
tenant_id=nullif(current_setting('pdos.tenant_id',true),'')::uuid
AND public.scope_actor()=public.scope_requester()
AND EXISTS (SELECT FROM principals a WHERE a.id=public.scope_actor() AND a.active
 AND a.kind='human')
AND EXISTS (SELECT FROM projects p JOIN products m ON m.id=p.product_id
 WHERE p.tenant_id=project_tracking_entries.tenant_id AND p.id=project_tracking_entries.project_id
 AND p.product_id=project_tracking_entries.product_id
 AND p.category_id=project_tracking_entries.category_id)
"""
GRANTED = """
actor_id=public.scope_actor()
AND category_id=nullif(current_setting('pdos.category_id',true),'')::uuid
AND EXISTS (SELECT FROM grants g WHERE g.tenant_id=project_tracking_entries.tenant_id
  AND g.category_id=project_tracking_entries.category_id AND g.principal_id=actor_id
  AND g.can_write AND (g.expires_at IS NULL OR g.expires_at>statement_timestamp()))
"""
OWNER = """
EXISTS(SELECT FROM projects p WHERE p.id=project_tracking_entries.project_id
    AND p.owner_id=public.scope_actor())
"""
MEMBER = """
(kind<>'cost' AND EXISTS (SELECT FROM project_members m
    WHERE m.project_id=project_tracking_entries.project_id
    AND m.principal_id=public.scope_actor()
    AND m.left_at IS NULL))
"""
# P258: the person a G0 decision named for a risk may follow it up without being a member.
NAMED_RISK_OWNER = """
(kind IN ('update','close','reopen') AND EXISTS (SELECT FROM project_open_items o
  WHERE o.tenant_id=project_tracking_entries.tenant_id
  AND o.id=project_tracking_entries.open_item_id
  AND o.project_id=project_tracking_entries.project_id AND o.owner_id=public.scope_actor()))
"""
WRITER = f"{GRANTED} AND ({OWNER} OR {MEMBER})"
RISK_TARGET = """
(open_item_id IS NULL OR EXISTS (SELECT FROM project_open_items o
  WHERE o.tenant_id=project_tracking_entries.tenant_id
  AND o.id=project_tracking_entries.open_item_id
  AND o.project_id=project_tracking_entries.project_id AND o.kind='risk'))
"""
NEW_SHAPE = (
    "kind IN ('issue','close','cost','update','reopen') "
    "AND (kind IN ('close','update','reopen'))=(num_nonnulls(issue_id,open_item_id)=1) "
    "AND num_nonnulls(issue_id,open_item_id)<=1 "
    "AND (kind='cost')=(cost_revision IS NOT NULL) AND cost_revision>0"
)
OLD_SHAPE = (
    "kind IN ('issue','close','cost') AND (kind='close')=(issue_id IS NOT NULL) "
    "AND (kind='cost')=(cost_revision IS NOT NULL) AND cost_revision>0"
)


def _drop_checks():
    op.execute(f"""DO $$ DECLARE c record; BEGIN
      FOR c IN SELECT conname FROM pg_constraint
        WHERE conrelid='public.{TABLE}'::regclass AND contype='c' LOOP
        EXECUTE format('ALTER TABLE public.{TABLE} DROP CONSTRAINT %I', c.conname);
      END LOOP; END $$""")


def _append_policy(check):
    op.execute(f"DROP POLICY tracking_append ON {TABLE}")
    op.execute(f"""CREATE POLICY tracking_append ON {TABLE} FOR INSERT TO pdos_next_app
        WITH CHECK ({VISIBLE} AND {check})""")


def upgrade():
    ordinary_owner()
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN open_item_id uuid")
    op.execute(
        f"ALTER TABLE {TABLE} ADD CONSTRAINT fk_project_tracking_open_item "
        "FOREIGN KEY (open_item_id) REFERENCES project_open_items(id)"
    )
    op.execute(f"""DO $$ DECLARE c record; BEGIN
      FOR c IN SELECT conname FROM pg_constraint
        WHERE conrelid='public.{TABLE}'::regclass AND contype='u'
        AND pg_get_constraintdef(oid)='UNIQUE (project_id, issue_id)' LOOP
        EXECUTE format('ALTER TABLE public.{TABLE} DROP CONSTRAINT %I', c.conname);
      END LOOP; END $$""")
    _drop_checks()
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {SHAPE} CHECK ({NEW_SHAPE})")
    op.execute(f"CREATE INDEX ix_project_tracking_target ON {TABLE} (project_id, issue_id)")
    op.execute(f"CREATE INDEX ix_project_tracking_open_item ON {TABLE} (project_id, open_item_id)")
    _append_policy(f"{GRANTED} AND ({OWNER} OR {MEMBER} OR {NAMED_RISK_OWNER}) AND {RISK_TARGET}")
    # Copy the named follow-up history once; both tables force row security, so the owner
    # lifts it for this statement only.
    for table in (TABLE, "project_risk_followups"):
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"""
        INSERT INTO {TABLE} (id, tenant_id, category_id, product_id, project_id, created_at,
          actor_id, request_key, kind, open_item_id, body)
        SELECT gen_random_uuid(), f.tenant_id, f.category_id, f.product_id, f.project_id,
          f.created_at, f.actor_id, f.id,
          CASE WHEN f.action='close' THEN 'close' ELSE 'reopen' END, f.risk_id,
          CASE WHEN f.action='close'
            THEN jsonb_build_object('resolution', f.body->>'summary')
            ELSE jsonb_build_object('reason', f.body->>'summary') END
        FROM project_risk_followups f
        ORDER BY f.created_at, f.revision""")
    for table in (TABLE, "project_risk_followups"):
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"""DO $$ BEGIN
      IF EXISTS (SELECT FROM {TABLE} WHERE kind IN ('update','reopen') AND open_item_id IS NULL)
        OR EXISTS (SELECT FROM {TABLE} WHERE kind='close' AND issue_id IS NOT NULL
          GROUP BY issue_id HAVING count(*)>1)
        OR EXISTS (SELECT FROM {TABLE} e WHERE e.open_item_id IS NOT NULL
          AND NOT EXISTS (SELECT FROM project_risk_followups f WHERE f.id=e.request_key))
      THEN RAISE EXCEPTION 'Issue history recorded after s0_0977; downgrade refused'
        USING ERRCODE='23514'; END IF; END $$""")
    op.execute(f"DELETE FROM {TABLE} WHERE open_item_id IS NOT NULL")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    _append_policy(WRITER)
    op.execute("DROP INDEX ix_project_tracking_open_item")
    op.execute("DROP INDEX ix_project_tracking_target")
    _drop_checks()
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {SHAPE} CHECK ({OLD_SHAPE})")
    op.execute(
        f"ALTER TABLE {TABLE} ADD CONSTRAINT uq_project_tracking_one_close "
        "UNIQUE (project_id, issue_id)"
    )
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT fk_project_tracking_open_item")
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN open_item_id")
    op.execute("SET LOCAL ROLE NONE")
