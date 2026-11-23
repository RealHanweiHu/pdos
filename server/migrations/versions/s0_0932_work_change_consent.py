"""Fixed task-change proposals, named assignee consent and guarded owner application."""

# ruff: noqa: E501 -- SQL consent and transition predicates remain complete.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0932"
down_revision = "s0_0931"
branch_labels = depends_on = None

SQL = r"""
CREATE TABLE work_task_changes (
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL, created_at timestamptz NOT NULL,
 product_id uuid NOT NULL, project_id uuid NOT NULL, request_id uuid, revision integer NOT NULL,
 operation text NOT NULL, actor_id uuid NOT NULL, body jsonb NOT NULL, command jsonb NOT NULL,
 confirmation_id uuid NOT NULL, receipt_id uuid NOT NULL,
 UNIQUE(tenant_id,id),
 FOREIGN KEY(tenant_id,product_id,project_id) REFERENCES projects(tenant_id,product_id,id),
 FOREIGN KEY(tenant_id,request_id) REFERENCES work_task_changes(tenant_id,id),
 FOREIGN KEY(tenant_id,actor_id) REFERENCES principals(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(tenant_id,confirmation_id) REFERENCES confirmations(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(tenant_id,receipt_id) REFERENCES action_receipts(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
 CHECK(revision>0 AND operation IN ('work.task.change.propose','work.task.change.decide'))
);
CREATE INDEX ix_work_task_changes_tenant_id ON work_task_changes(tenant_id);
CREATE INDEX ix_work_task_changes_category_id ON work_task_changes(category_id);
CREATE UNIQUE INDEX work_change_sequence ON work_task_changes(tenant_id,coalesce(request_id,id),revision);
CREATE UNIQUE INDEX work_change_request_key ON work_task_changes(tenant_id,project_id,(body #>> '{declaration,request_key}')) WHERE request_id IS NULL;
ALTER TABLE work_task_changes ENABLE ROW LEVEL SECURITY;
ALTER TABLE work_task_changes FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_internal ON work_task_changes TO pdos_next_owner USING(true) WITH CHECK(true);
CREATE POLICY named_read ON work_task_changes FOR SELECT TO pdos_next_app USING(
 category_access(tenant_id,category_id) AND upstream_row_visible(tenant_id,category_id,product_id,'projects',project_id));
CREATE POLICY named_insert ON work_task_changes FOR INSERT TO pdos_next_app WITH CHECK(
 category_access(tenant_id,category_id,true) AND actor_id=scope_actor() AND actor_id=scope_requester()
 AND upstream_row_visible(tenant_id,category_id,product_id,'projects',project_id));
GRANT SELECT,INSERT ON work_task_changes TO pdos_next_app;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON work_task_changes FOR EACH ROW EXECUTE FUNCTION protect_next_snapshot();

CREATE FUNCTION assert_work_change(t uuid,target uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE f work_task_changes; root work_task_changes; p projects; ref jsonb; v work_task_versions;
 actors jsonb; declaration jsonb;
BEGIN
 SELECT * INTO STRICT f FROM work_task_changes WHERE tenant_id=t AND id=target;
 SELECT * INTO STRICT p FROM projects WHERE tenant_id=t AND id=f.project_id;
 declaration=f.body->'declaration';
 IF f.actor_id<>scope_actor() OR f.actor_id<>scope_requester() OR NOT category_access(t,f.category_id,true)
  OR f.command->>'operation' IS DISTINCT FROM f.operation OR f.command->'payload' IS DISTINCT FROM declaration
  OR f.command->>'product_id' IS DISTINCT FROM f.product_id::text OR declaration->>'project_id' IS DISTINCT FROM p.id::text
  OR NOT EXISTS(SELECT 1 FROM principals person WHERE person.tenant_id=t AND person.id=f.actor_id AND person.active AND person.kind='human')
  OR NOT EXISTS(SELECT 1 FROM action_receipts r JOIN confirmations c ON c.tenant_id=r.tenant_id AND c.id=r.confirmation_id
   WHERE r.tenant_id=t AND r.id=f.receipt_id AND c.id=f.confirmation_id AND r.operation=f.operation
    AND r.category_id=f.category_id AND r.product_id=f.product_id AND r.subject_id=f.id AND r.subject_revision=f.revision
    AND r.subject_type='work_task_change' AND r.actor_id=f.actor_id AND r.requester_id=f.actor_id
    AND r.run_id IS NULL AND r.agent_run_id IS NULL AND r.command_id::text=f.command->>'command_id' AND r.xmin=(SELECT x.xmin FROM work_task_changes x WHERE x.tenant_id=t AND x.id=f.id)
    AND c.actor_id=f.actor_id AND c.operation=f.operation AND c.consumed AND c.snapshot=f.body
    AND c.subject_type='product' AND c.subject_id=f.product_id AND c.revision=(SELECT x.revision FROM products x WHERE x.tenant_id=t AND x.id=f.product_id)
    AND EXISTS(SELECT 1 FROM audit_entries a WHERE a.tenant_id=t AND a.receipt_id=r.id)
    AND EXISTS(SELECT 1 FROM outbox_events e WHERE e.tenant_id=t AND e.receipt_id=r.id))
 THEN RAISE EXCEPTION 'Task change requires its exact named confirmation and receipt atom' USING ERRCODE='23514'; END IF;
 IF f.operation='work.task.change.propose' THEN
  root=f;
  IF f.request_id IS NOT NULL OR f.revision<>1 OR f.actor_id<>p.owner_id
   OR f.body->>'owner_id' IS DISTINCT FROM p.owner_id::text OR f.body->>'plan_id' IS DISTINCT FROM p.current_plan_id::text
   OR f.body->>'operation' NOT IN ('work.task.assign','work.task.revise')
   OR (f.body->>'operation'='work.task.revise' AND f.body #>> '{change,action}' IS DISTINCT FROM 'merge')
   OR f.body->'change' IS DISTINCT FROM declaration->'change' OR f.body->'operation' IS DISTINCT FROM declaration->'operation'
   OR coalesce(f.body #> '{change,change_request}','null')<>'null'::jsonb
   OR jsonb_array_length(f.body->'tasks')<>1+coalesce(jsonb_array_length(f.body #> '{change,merge_from}'),0)
  THEN RAISE EXCEPTION 'Owner proposal must fix exact assignment or merge scope' USING ERRCODE='23514'; END IF;
 ELSE
  SELECT * INTO STRICT root FROM work_task_changes WHERE tenant_id=t AND id=f.request_id;
  IF root.operation<>'work.task.change.propose' OR root.project_id<>p.id
   OR f.revision<>(SELECT count(*)+1 FROM work_task_changes x WHERE x.tenant_id=t AND (x.id=root.id OR x.request_id=root.id) AND x.revision<f.revision)
   OR (declaration->>'expected_change_revision')::int<>f.revision-1
   OR declaration->'request' IS DISTINCT FROM jsonb_build_object('id',root.id,'revision',1)
   OR f.body->'request' IS DISTINCT FROM root.body OR f.body->'decision' IS DISTINCT FROM declaration->'decision'
   OR EXISTS(SELECT 1 FROM work_task_changes x WHERE x.tenant_id=t AND x.request_id=root.id AND x.revision<f.revision
      AND (x.body->>'decision' IN ('returned','withdrawn') OR (x.actor_id=f.actor_id AND f.body->>'decision'<>'withdrawn')))
   OR (f.body->>'decision'='withdrawn' AND (f.actor_id<>p.owner_id OR EXISTS(SELECT 1 FROM work_task_versions x WHERE x.tenant_id=t AND x.project_id=p.id AND x.command #>> '{envelope,payload,change_request,id}'=root.id::text)))
   OR (f.body->>'decision'<>'withdrawn' AND (f.body->>'decision' NOT IN ('accepted','returned') OR NOT root.body->'required_actors' ? f.actor_id::text))
  THEN RAISE EXCEPTION 'Decision needs its exact current proposal and affected named assignee' USING ERRCODE='23514'; END IF;
  IF f.body->>'decision'='withdrawn' THEN RETURN; END IF;
 END IF;
 actors='[]'::jsonb;
 FOR ref IN SELECT value FROM jsonb_array_elements(root.body->'tasks') LOOP
  SELECT x.* INTO v FROM work_task_currents c JOIN work_task_versions x ON x.tenant_id=c.tenant_id AND x.id=c.version_id
   WHERE c.tenant_id=t AND c.project_id=p.id AND c.task_id::text=ref->>'id' AND c.revision::text=ref->>'revision';
  IF v.id IS NULL OR v.id::text IS DISTINCT FROM ref->>'version_id' OR v.body_sha256 IS DISTINCT FROM ref->>'body_sha256'
   OR v.state NOT IN ('proposed','assigned','accepted','in_progress') OR v.state IS DISTINCT FROM ref->>'state'
   OR v.body->>'title' IS DISTINCT FROM ref->>'title' OR v.body->>'assignee_id' IS DISTINCT FROM ref->>'assignee_id'
   OR NOT ((root.body #> '{change,task}')=jsonb_build_object('id',v.task_id,'revision',v.revision)
      OR coalesce(root.body #> '{change,merge_from}','[]') @> jsonb_build_array(jsonb_build_object('id',v.task_id,'revision',v.revision)))
  THEN RAISE EXCEPTION 'Consent binds actual current task versions' USING ERRCODE='23514'; END IF;
  IF v.state IN ('accepted','in_progress') THEN actors=actors||jsonb_build_array(v.body->>'assignee_id'); END IF;
 END LOOP;
 SELECT coalesce(jsonb_agg(value ORDER BY value),'[]') INTO actors FROM (SELECT DISTINCT value FROM jsonb_array_elements(actors)) all_actors;
 IF jsonb_array_length(actors)=0 OR actors IS DISTINCT FROM root.body->'required_actors'
  OR root.body->>'owner_id' IS DISTINCT FROM p.owner_id::text OR root.body->>'plan_id' IS DISTINCT FROM p.current_plan_id::text
 THEN RAISE EXCEPTION 'Proposal keeps its actual affected assignees owner and plan' USING ERRCODE='23514'; END IF;
END $$;
CREATE FUNCTION require_work_change() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN PERFORM assert_work_change(NEW.tenant_id,NEW.id); RETURN NULL; END $$;
CREATE CONSTRAINT TRIGGER work_change_atom AFTER INSERT ON work_task_changes DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_work_change();

CREATE FUNCTION work_change_approved(t uuid,target uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE v work_task_versions; root work_task_changes; retained work_task_versions; p projects;
 declaration jsonb; ref jsonb; old work_task_versions; current_row work_task_versions; identity text;
BEGIN
 SELECT * INTO STRICT v FROM work_task_versions WHERE tenant_id=t AND id=target;
 SELECT * INTO STRICT p FROM projects WHERE tenant_id=t AND id=v.project_id;
 declaration=v.command #> '{envelope,payload}';
 IF declaration->'change_request' IS NULL OR declaration->'change_request'='null'::jsonb THEN RETURN false; END IF;
 SELECT * INTO root FROM work_task_changes WHERE tenant_id=t AND id::text=declaration #>> '{change_request,id}';
 IF root.id IS NULL OR root.operation<>'work.task.change.propose' OR root.project_id<>p.id
  OR declaration #>> '{change_request,revision}' IS DISTINCT FROM '1'
  OR v.actor_id<>p.owner_id OR v.actor_id<>v.requester_id OR v.actor_id<>scope_actor() OR v.actor_id<>scope_requester()
  OR NOT category_access(t,p.category_id,true) OR v.confirmation_id IS NULL
  OR root.body->>'owner_id' IS DISTINCT FROM p.owner_id::text OR root.body->>'plan_id' IS DISTINCT FROM p.current_plan_id::text
  OR EXISTS(SELECT 1 FROM work_task_changes d WHERE d.tenant_id=t AND d.request_id=root.id AND d.body->>'decision' IN ('returned','withdrawn'))
 THEN RETURN false; END IF;
 IF declaration->'superseded_by' IS NOT NULL AND declaration->'superseded_by'<>'null'::jsonb THEN
  SELECT * INTO retained FROM work_task_versions x WHERE x.tenant_id=t AND x.project_id=p.id
   AND x.task_id::text=declaration #>> '{superseded_by,id}' AND x.revision::text=declaration #>> '{superseded_by,revision}' AND x.xmin=(SELECT saved.xmin FROM work_task_versions saved WHERE saved.tenant_id=t AND saved.id=v.id);
  IF retained.id IS NULL OR retained.command #> '{envelope,payload,change_request}' IS DISTINCT FROM declaration->'change_request'
   OR retained.command #>> '{envelope,payload,action}' IS DISTINCT FROM 'merge' OR declaration->>'action'<>'cancel'
   OR coalesce(root.body #> '{change,merge_from}','[]') @> jsonb_build_array(declaration->'task') IS DISTINCT FROM true
  THEN RETURN false; END IF;
  declaration=retained.command #> '{envelope,payload}';
 ELSE retained=v;
 END IF;
 IF retained.operation IS DISTINCT FROM root.body->>'operation'
  OR (declaration-ARRAY['confirmation_token','change_request']) IS DISTINCT FROM root.body->'change'
  OR retained.command #> '{envelope,source_read_set}' IS DISTINCT FROM root.body->'reads'
 THEN RETURN false; END IF;
 FOR identity IN SELECT jsonb_array_elements_text(root.body->'required_actors') LOOP
  IF NOT EXISTS(SELECT 1 FROM work_task_changes d WHERE d.tenant_id=t AND d.request_id=root.id AND d.actor_id::text=identity AND d.body->>'decision'='accepted')
   OR NOT EXISTS(SELECT 1 FROM principals person JOIN grants g ON g.tenant_id=person.tenant_id AND g.principal_id=person.id
     WHERE person.tenant_id=t AND person.id::text=identity AND person.active AND person.kind='human' AND g.category_id=p.category_id AND g.can_write AND (g.expires_at IS NULL OR g.expires_at>clock_timestamp()))
  THEN RETURN false; END IF;
 END LOOP;
 FOR ref IN SELECT value FROM jsonb_array_elements(root.body->'tasks') LOOP
  SELECT * INTO old FROM work_task_versions x WHERE x.tenant_id=t AND x.project_id=p.id AND x.id::text=ref->>'version_id' AND x.body_sha256=ref->>'body_sha256';
  SELECT x.* INTO current_row FROM work_task_currents c JOIN work_task_versions x ON x.tenant_id=c.tenant_id AND x.id=c.version_id
    WHERE c.tenant_id=t AND c.project_id=p.id AND c.task_id=old.task_id;
  IF old.id IS NULL OR current_row.id IS NULL OR (current_row.id<>old.id AND (
    current_row.previous_id IS DISTINCT FROM old.id OR (SELECT x.xmin FROM work_task_versions x WHERE x.tenant_id=t AND x.id=current_row.id) IS DISTINCT FROM (SELECT x.xmin FROM work_task_versions x WHERE x.tenant_id=t AND x.id=v.id)
    OR current_row.command #> '{envelope,payload,change_request}' IS DISTINCT FROM jsonb_build_object('id',root.id,'revision',1)))
  THEN RETURN false; END IF;
 END LOOP;
 RETURN true;
END $$;
REVOKE ALL ON FUNCTION assert_work_change(uuid,uuid),require_work_change(),work_change_approved(uuid,uuid) FROM PUBLIC;
"""

CHANGES = (
    ("assert_work_task(uuid,uuid)", "v.action='assign' AND prior.state IN ('proposed','assigned')", "v.action='assign' AND (prior.state IN ('proposed','assigned') OR (prior.state IN ('accepted','in_progress') AND work_change_approved(t,target)))"),
    ("assert_work_task(uuid,uuid)", "allowed=allowed||ARRAY['assignee_id','recipient_id'];", "allowed=allowed||ARRAY['assignee_id','recipient_id'];\n   IF prior.state IN ('accepted','in_progress') AND v.body->'actual_start' IS DISTINCT FROM prior.body->'actual_start' THEN\n    IF coalesce(v.body->'actual_start','null')<>'null'::jsonb THEN RAISE EXCEPTION 'Reassignment clears the previous execution start' USING ERRCODE='23514'; END IF;\n    allowed=allowed||ARRAY['actual_start']; END IF;"),
    ("assert_work_revision(uuid,uuid)", "prior.body->>'assignee_id'<>v.actor_id::text)", "prior.body->>'assignee_id'<>v.actor_id::text AND NOT work_change_approved(t,target))"),
    ("assert_named_work_merge(uuid,uuid)", "prior.state NOT IN ('proposed','assigned')", "(prior.state NOT IN ('proposed','assigned') AND NOT work_change_approved(t,target))"),
    ("assert_named_work_merge(uuid,uuid)", "source.state NOT IN ('proposed','assigned')", "(source.state NOT IN ('proposed','assigned') AND NOT work_change_approved(t,target))"),
)


def upgrade():
    ordinary_owner()
    op.execute(SQL)
    for signature, before, after in CHANGES:
        _function(signature, before, after)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT EXISTS(SELECT 1 FROM work_task_changes)").scalar():
        raise RuntimeError("Preserve named task-change history before removing its consent protocol")
    ordinary_owner()
    for signature, before, after in reversed(CHANGES):
        _function(signature, after, before)
    op.execute("DROP TABLE work_task_changes; DROP FUNCTION require_work_change(); DROP FUNCTION assert_work_change(uuid,uuid); DROP FUNCTION work_change_approved(uuid,uuid)")
    op.execute("SET LOCAL ROLE NONE")
