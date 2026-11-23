"""Verify retained foreign-domain receipts during a named NPI partial withdrawal."""

# ruff: noqa: E501 -- exact installed SQL and complete retained-manifest predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0928"
down_revision = "s0_0927"
branch_labels = depends_on = None

ANCHOR = " SELECT coalesce(array_agg(receipt.id ORDER BY receipt.id),'{}'::uuid[]),"
PARTIAL = r"""
 -- A named planning withdrawal owns its NPI effects. Foreign-domain results
 -- remain intact and must appear individually in its confirmed retained set.
 IF EXISTS(SELECT 1 FROM project_planning_withdrawals f WHERE f.tenant_id=NEW.tenant_id
  AND f.run_id=NEW.id AND f.receipt_id=r.id AND f.actor_id=r.actor_id AND f.xmin=rx
  AND f.changes=r.result->'npi_changes' AND f.body->'retained'=r.result->'retained_items') THEN
  IF (SELECT coalesce(jsonb_agg(value ORDER BY value),'[]'::jsonb) FROM jsonb_array_elements(r.result->'receipt_ids'))
    IS DISTINCT FROM (SELECT coalesce(jsonb_agg(to_jsonb(source.id) ORDER BY source.id),'[]'::jsonb)
     FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id AND source.agent_run_id=NEW.id)
   OR EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id AND source.agent_run_id=NEW.id
     AND source.operation NOT IN ('work.task.create','work.task.assign','work.task.revise','work.plan.apply','work.stage.adopt','work.stage.milestone.bind')
     AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(r.result->'retained_items') item
      WHERE item->>'receipt_id'=source.id::text AND item->>'operation'=source.operation
       AND item->>'subject_id'=source.subject_id::text AND length(item->>'reason')>0))
   OR EXISTS(SELECT 1 FROM jsonb_array_elements(r.result->'retained_items') item
     WHERE NOT EXISTS(SELECT 1 FROM action_receipts source WHERE source.tenant_id=NEW.tenant_id
      AND source.agent_run_id=NEW.id AND source.id::text=item->>'receipt_id'
      AND source.operation=item->>'operation' AND source.subject_id::text=item->>'subject_id'))
  THEN RAISE EXCEPTION 'NPI partial withdrawal requires the complete actual retained receipt set' USING ERRCODE='23514'; END IF;
  RETURN NULL;
 END IF;
"""


def upgrade():
    ordinary_owner()
    _function("m3_evidence_run_revert_atom()", ANCHOR, PARTIAL + ANCHOR)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if op.get_bind().exec_driver_sql("""
      SELECT EXISTS(SELECT 1 FROM project_planning_withdrawals f
       JOIN action_receipts r ON r.tenant_id=f.tenant_id AND r.agent_run_id=f.run_id
       WHERE r.operation NOT IN ('work.task.create','work.task.assign','work.task.revise','work.plan.apply','work.stage.adopt','work.stage.milestone.bind'))
    """).scalar():
        raise RuntimeError("Preserve mixed-domain partial withdrawal history before downgrade")
    ordinary_owner()
    _function("m3_evidence_run_revert_atom()", PARTIAL + ANCHOR, ANCHOR)
    op.execute("SET LOCAL ROLE NONE")
