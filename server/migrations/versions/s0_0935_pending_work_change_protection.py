"""Pending named task changes protect their exact task versions from automatic writes."""

# ruff: noqa: E501 -- complete SQL authority and consumption predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0935"
down_revision = "s0_0934"
branch_labels = depends_on = None

SQL = r"""
CREATE FUNCTION pending_work_change_reference(t uuid,project uuid,task uuid,rev integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT EXISTS(SELECT 1 FROM work_task_changes request
  WHERE request.tenant_id=t AND request.project_id=project AND request.operation='work.task.change.propose'
   AND request.body->'tasks' @> jsonb_build_array(jsonb_build_object('id',task,'revision',rev))
   AND NOT EXISTS(SELECT 1 FROM work_task_changes decision WHERE decision.tenant_id=t AND decision.request_id=request.id AND decision.body->>'decision' IN ('returned','withdrawn')))
$$;
REVOKE ALL ON FUNCTION pending_work_change_reference(uuid,uuid,uuid,integer) FROM PUBLIC;
"""

AUTO = "  SELECT * INTO STRICT birth FROM work_task_versions WHERE tenant_id=NEW.tenant_id AND task_id=NEW.task_id AND revision=1;"
AUTO_NEXT = AUTO + "\n  IF pending_work_change_reference(NEW.tenant_id,NEW.project_id,prior.task_id,prior.revision) THEN RAISE EXCEPTION 'Pending named task change protects automatic maintenance' USING ERRCODE='23514'; END IF;"
WITHDRAW = "  THEN RAISE EXCEPTION 'Human task consumers prevent generated task withdrawal' USING ERRCODE='23514'; END IF;"
WITHDRAW_NEXT = "   OR pending_work_change_reference(NEW.tenant_id,p.id,prior.task_id,prior.revision)\n" + WITHDRAW


def upgrade():
    ordinary_owner()
    op.execute(SQL)
    _function("assert_npi_automatic_task()", AUTO, AUTO_NEXT)
    _function("assert_planning_withdrawal()", WITHDRAW, WITHDRAW_NEXT)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    _function("assert_npi_automatic_task()", AUTO_NEXT, AUTO)
    _function("assert_planning_withdrawal()", WITHDRAW_NEXT, WITHDRAW)
    op.execute("DROP FUNCTION pending_work_change_reference(uuid,uuid,uuid,integer)")
    op.execute("SET LOCAL ROLE NONE")
