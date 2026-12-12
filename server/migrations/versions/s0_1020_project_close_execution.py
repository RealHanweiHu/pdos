"""D970: physical trial and test work has to end before project closure."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1020"
down_revision = "s0_1019"
branch_labels = depends_on = None

# Called as the app for the review, and as the ordinary function owner inside the
# deferred guard. Only the former may return identifying information to the UI.
BLOCKERS = """
CREATE FUNCTION project_close_execution_blockers(t uuid, p uuid)
RETURNS TABLE(kind text, id uuid, title text, status text, build_id uuid, request_id uuid)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT 'build', b.id, b.name, coalesce(d.status,b.status), b.id, NULL::uuid
 FROM builds b LEFT JOIN build_lifecycle_decisions d
   ON d.build_id=b.id AND d.actual_configuration_id IS NULL
 WHERE b.tenant_id=t AND b.project_id=p
   AND coalesce(d.status,b.status) NOT IN ('completed','cancelled')
 UNION ALL
 SELECT 'test_run', v.run_id, coalesce(q.request_snapshot->>'title','测试运行'), v.status,
        v.build_id, v.request_id
 FROM verification_run_versions v JOIN verification_current_runs c ON c.run_version_id=v.id
 LEFT JOIN verification_formal_requests q ON q.id=v.request_version_id
 WHERE v.tenant_id=t AND v.project_id=p AND v.status IN ('planned','running')
$$;

-- A named project owner can learn that work still blocks closure after a handover,
-- even when the original trial is private. Never return a hidden title or identity.
CREATE FUNCTION project_close_execution_count(t uuid, p uuid) RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT CASE WHEN t=nullif(current_setting('pdos.tenant_id',true),'')::uuid AND EXISTS (
   SELECT FROM projects project WHERE project.tenant_id=t AND project.id=p
   AND project.category_id=nullif(current_setting('pdos.category_id',true),'')::uuid
   AND project.owner_id=scope_actor() AND scope_actor()=scope_requester()
   AND category_access(t,project.category_id,true)
   AND notification_subject_open(t,scope_actor(),'project',p,p)
 ) THEN (SELECT count(*) FROM project_close_execution_blockers(t,p)) ELSE 0 END
$$;

REVOKE ALL ON FUNCTION project_close_execution_blockers(uuid,uuid),
 project_close_execution_count(uuid,uuid) FROM PUBLIC,pdos_agent;
GRANT EXECUTE ON FUNCTION project_close_execution_blockers(uuid,uuid),
 project_close_execution_count(uuid,uuid) TO pdos_next_app;
"""

BEFORE = "  IF NEW.status<>'closed' OR OLD.trigger_type='sustaining'"
AFTER = (
    """  IF EXISTS(SELECT FROM project_close_execution_blockers(NEW.tenant_id,NEW.id)) THEN
   RAISE EXCEPTION 'End builds and finish or void open tests before closing the project'
    USING ERRCODE='23514', CONSTRAINT='project_close_open_execution';
  END IF;
"""
    + BEFORE
)


def upgrade():
    ordinary_owner()
    op.execute(BLOCKERS)
    _function("require_project_lifecycle()", BEFORE, AFTER)
    # Serialize creation with close, including when close acquired the project lock
    # first. Historical run versions may still be read and terminal results retained.
    op.execute("""
        CREATE TRIGGER project_close_work BEFORE INSERT ON builds
        FOR EACH ROW EXECUTE FUNCTION project_closed_work_guard('build','id');
        CREATE TRIGGER project_close_work BEFORE INSERT ON verification_run_versions
        FOR EACH ROW WHEN (NEW.status IN ('planned','running'))
        EXECUTE FUNCTION project_closed_work_guard('test_run','run_id');
    """)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("DROP TRIGGER project_close_work ON verification_run_versions")
    op.execute("DROP TRIGGER project_close_work ON builds")
    _function("require_project_lifecycle()", AFTER, BEFORE)
    op.execute("DROP FUNCTION project_close_execution_count(uuid,uuid)")
    op.execute("DROP FUNCTION project_close_execution_blockers(uuid,uuid)")
    op.execute("SET LOCAL ROLE NONE")
