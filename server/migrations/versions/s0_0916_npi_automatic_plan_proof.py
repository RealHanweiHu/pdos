"""Bind automatic plan application and repair the installed event ledger name."""

# ruff: noqa: E501 -- complete SQL authority predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = 's0_0916'
down_revision = 's0_0915'
branch_labels = depends_on = None


def upgrade():
    ordinary_owner()
    _function('npi_automatic_receipt(uuid,uuid,uuid,text)', 'FROM agent_events e', 'FROM agent_run_events e')
    op.execute(r"""
CREATE FUNCTION public.assert_npi_automatic_plan() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE p plan_revisions; d plan_proposals; px xid; rx xid;
BEGIN
 IF NEW.operation<>'work.plan.apply' OR NEW.agent_run_id IS NULL THEN RETURN NULL; END IF;
 SELECT * INTO STRICT p FROM plan_revisions WHERE tenant_id=NEW.tenant_id AND id=NEW.subject_id;
 SELECT * INTO STRICT d FROM plan_proposals WHERE tenant_id=p.tenant_id AND id=p.proposal_id;
 SELECT xmin INTO px FROM plan_revisions WHERE tenant_id=p.tenant_id AND id=p.id;
 SELECT xmin INTO rx FROM action_receipts WHERE tenant_id=NEW.tenant_id AND id=NEW.id;
 IF NEW.subject_type<>'plan_revision' OR NEW.subject_revision<>p.revision OR px IS DISTINCT FROM rx
  OR d.input_snapshot #>> '{npi,checked,framework,id}' IS NULL
  OR NOT public.npi_automatic_receipt(NEW.tenant_id,NEW.id,p.project_id,NEW.operation)
  OR NOT EXISTS(SELECT 1 FROM audit_entries a WHERE a.tenant_id=NEW.tenant_id AND a.receipt_id=NEW.id AND a.xmin=rx)
  OR NOT EXISTS(SELECT 1 FROM outbox_events e WHERE e.tenant_id=NEW.tenant_id AND e.receipt_id=NEW.id AND e.xmin=rx)
 THEN RAISE EXCEPTION 'Automatic plan requires its exact checked qualified receipt atom' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION public.assert_npi_automatic_plan() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER npi_automatic_plan AFTER INSERT ON public.action_receipts
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.assert_npi_automatic_plan();
""")
    op.execute('SET LOCAL ROLE NONE')


def downgrade():
    ordinary_owner()
    op.execute('DROP TRIGGER npi_automatic_plan ON public.action_receipts')
    op.execute('DROP FUNCTION public.assert_npi_automatic_plan()')
    _function('npi_automatic_receipt(uuid,uuid,uuid,text)', 'FROM agent_run_events e', 'FROM agent_events e')
    op.execute('SET LOCAL ROLE NONE')
