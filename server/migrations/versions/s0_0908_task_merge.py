"""Atomic named task merge with retained sources and same-UOW supersession."""

# ruff: noqa: E501 -- SQL proof predicates remain complete.

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import GUARD, _function

revision = "s0_0908"
down_revision = "s0_0907"
branch_labels = depends_on = None

OLD_ALLOWED = "ARRAY['title','goal','outcomes','cancellation']"
NEW_ALLOWED = "ARRAY['title','goal','outcomes','cancellation','merged_from']"


def revision_guard():
    old = "'recorded_at',v.body #> '{cancellation,recorded_at}')"
    new = (
        old
        + " || CASE WHEN declaration->'superseded_by' IS NOT NULL AND declaration->'superseded_by'<>'null'::jsonb THEN jsonb_build_object('superseded_by',declaration->'superseded_by') ELSE '{}'::jsonb END"
    )
    value = GUARD.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
    assert value.count(old) == 1
    value = value.replace(
        "v.body->'cancellation' IS DISTINCT FROM jsonb_build_object(",
        "v.body->'cancellation' IS DISTINCT FROM (jsonb_build_object(",
    )
    value = value.replace(old, new + ")")
    anchor = " ELSIF declaration->>'action'='edit' THEN"
    assert value.count(anchor) == 1
    value = value.replace(
        anchor,
        " ELSIF declaration->>'action'='merge' THEN\n  PERFORM public.assert_named_work_merge(t,target);\n"
        + anchor,
    )
    anchor = " IF p.framework_id IS NOT NULL AND EXISTS("
    assert value.count(anchor) == 1
    value = value.replace(anchor, " PERFORM public.assert_work_supersession(t,target);\n" + anchor)
    return value


FUNCTIONS = r"""
CREATE FUNCTION assert_work_supersession(t uuid,target uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE v work_task_versions; prior work_task_versions; retained work_task_versions; ref jsonb; vx xid; rx xid;
BEGIN
 SELECT * INTO STRICT v FROM work_task_versions WHERE tenant_id=t AND id=target;
 ref=v.command #> '{envelope,payload,superseded_by}';
 IF ref IS NULL OR ref='null'::jsonb THEN RETURN; END IF;
 SELECT * INTO STRICT prior FROM work_task_versions WHERE tenant_id=t AND id=v.previous_id;
 SELECT x.* INTO retained FROM work_task_versions x
  WHERE x.tenant_id=t AND x.project_id=v.project_id AND x.task_id::text=ref->>'id'
    AND x.revision::text=ref->>'revision';
 SELECT xmin INTO vx FROM work_task_versions WHERE tenant_id=t AND id=v.id;
 SELECT xmin INTO rx FROM work_task_versions WHERE tenant_id=t AND id=retained.id;
 IF retained.id IS NULL OR retained.task_id=v.task_id OR v.state<>'cancelled'
  OR retained.operation<>'work.task.revise' OR retained.command #>> '{envelope,payload,action}'<>'merge'
  OR retained.actor_id<>v.actor_id OR retained.project_id<>v.project_id OR vx IS DISTINCT FROM rx
  OR retained.command #> '{envelope,payload,merge_from}' @> jsonb_build_array(jsonb_build_object('id',v.task_id,'revision',prior.revision)) IS DISTINCT FROM true
 THEN RAISE EXCEPTION 'Supersession requires its exact new named merge in the same transaction' USING ERRCODE='23514'; END IF;
END $$;

CREATE FUNCTION assert_named_work_merge(t uuid,target uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE v work_task_versions; prior work_task_versions; source work_task_versions; cancelled work_task_versions;
 declaration jsonb; ref jsonb; field text; required_key text; vx xid; cx xid;
BEGIN
 SELECT * INTO STRICT v FROM work_task_versions WHERE tenant_id=t AND id=target;
 SELECT * INTO STRICT prior FROM work_task_versions WHERE tenant_id=t AND id=v.previous_id;
 SELECT xmin INTO vx FROM work_task_versions WHERE tenant_id=t AND id=v.id;
 declaration=v.command #> '{envelope,payload}';
 IF prior.state NOT IN ('proposed','assigned') OR v.state<>prior.state OR v.actor_id<>v.owner_id
  OR jsonb_typeof(declaration->'merge_from') IS DISTINCT FROM 'array'
  OR jsonb_array_length(declaration->'merge_from') NOT BETWEEN 1 AND 20
  OR v.body->'merged_from' IS DISTINCT FROM coalesce(prior.body->'merged_from','[]'::jsonb)||(declaration->'merge_from')
  OR (v.body-ARRAY['revision','title','goal','outcomes','merged_from']) IS DISTINCT FROM
     (prior.body-ARRAY['revision','title','goal','outcomes','merged_from'])
  OR v.sources @> prior.sources IS DISTINCT FROM true
 THEN RAISE EXCEPTION 'Merge requires unaccepted work and retained prior facts' USING ERRCODE='23514'; END IF;
 FOREACH field IN ARRAY ARRAY['title','goal','outcomes'] LOOP
  IF v.body->field IS DISTINCT FROM coalesce(nullif(declaration->field,'null'::jsonb),prior.body->field)
  THEN RAISE EXCEPTION 'Merged scope must equal its named declaration' USING ERRCODE='23514'; END IF;
 END LOOP;
 FOR required_key IN SELECT value->>'key' FROM jsonb_array_elements(prior.body->'outcomes') WHERE value->'required'='true'::jsonb LOOP
  IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(v.body->'outcomes') x WHERE x->>'key'=required_key AND x->'required'='true'::jsonb)
  THEN RAISE EXCEPTION 'Merge must preserve target required outcomes' USING ERRCODE='23514'; END IF;
 END LOOP;
 FOR ref IN SELECT value FROM jsonb_array_elements(declaration->'merge_from') LOOP
  SELECT * INTO source FROM work_task_versions x WHERE x.tenant_id=t AND x.project_id=v.project_id
   AND x.task_id::text=ref->>'id' AND x.revision::text=ref->>'revision';
  SELECT x.* INTO cancelled FROM work_task_currents c JOIN work_task_versions x
   ON x.tenant_id=c.tenant_id AND x.id=c.version_id WHERE c.tenant_id=t AND c.project_id=v.project_id AND c.task_id=source.task_id;
  SELECT xmin INTO cx FROM work_task_versions WHERE tenant_id=t AND id=cancelled.id;
  IF source.id IS NULL OR source.task_id=v.task_id OR source.state NOT IN ('proposed','assigned')
   OR cancelled.previous_id IS DISTINCT FROM source.id OR cancelled.state<>'cancelled'
   OR cancelled.command #> '{envelope,payload,superseded_by}' IS DISTINCT FROM jsonb_build_object('id',v.task_id,'revision',v.revision)
   OR cx IS DISTINCT FROM vx OR v.sources @> source.sources IS DISTINCT FROM true
  THEN RAISE EXCEPTION 'Every merge source requires its exact atomic cancellation and sources' USING ERRCODE='23514'; END IF;
  FOR required_key IN SELECT value->>'key' FROM jsonb_array_elements(source.body->'outcomes') WHERE value->'required'='true'::jsonb LOOP
   IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(v.body->'outcomes') x WHERE x->>'key'=required_key AND x->'required'='true'::jsonb)
   THEN RAISE EXCEPTION 'Merge must preserve source required outcomes' USING ERRCODE='23514'; END IF;
  END LOOP;
 END LOOP;
 IF (SELECT count(DISTINCT value->>'id') FROM jsonb_array_elements(declaration->'merge_from'))<>jsonb_array_length(declaration->'merge_from')
 THEN RAISE EXCEPTION 'Merge source task identities must be distinct' USING ERRCODE='23514'; END IF;
END $$;

CREATE FUNCTION require_work_merge_sources() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE prior work_task_versions; source work_task_versions; ref jsonb; entry jsonb; expected jsonb; additions jsonb='[]'::jsonb;
BEGIN
 IF NEW.revision=1 THEN
  IF coalesce(NEW.source_basis->'merge_sources','[]'::jsonb)<>'[]'::jsonb
   OR coalesce(NEW.body->'merged_from','[]'::jsonb)<>'[]'::jsonb
  THEN RAISE EXCEPTION 'Merge history starts with a named revision' USING ERRCODE='23514'; END IF;
  RETURN NULL;
 END IF;
 SELECT * INTO STRICT prior FROM work_task_versions WHERE tenant_id=NEW.tenant_id AND id=NEW.previous_id;
 expected=coalesce(prior.source_basis->'merge_sources','[]'::jsonb);
 IF NEW.operation='work.task.revise' AND NEW.command #>> '{envelope,payload,action}'='merge' THEN
  FOR ref IN SELECT value FROM jsonb_array_elements(NEW.command #> '{envelope,payload,merge_from}') LOOP
   SELECT * INTO STRICT source FROM work_task_versions x WHERE x.tenant_id=NEW.tenant_id
    AND x.project_id=NEW.project_id AND x.task_id::text=ref->>'id' AND x.revision::text=ref->>'revision';
   additions=additions||coalesce(source.source_basis->'merge_sources','[]'::jsonb)||jsonb_build_array(jsonb_build_object(
    'task',ref,'version_id',source.id,'receipt_id',source.receipt_id,'source_basis',source.source_basis-'merge_sources'));
  END LOOP;
  SELECT coalesce(jsonb_agg(value ORDER BY value->>'version_id'),'[]'::jsonb) INTO expected
   FROM (SELECT DISTINCT value FROM jsonb_array_elements(expected||additions)) unique_proofs;
 END IF;
 IF coalesce(NEW.source_basis->'merge_sources','[]'::jsonb) IS DISTINCT FROM expected
 THEN RAISE EXCEPTION 'Work must retain its complete exact merged source history' USING ERRCODE='23514'; END IF;
 FOR entry IN SELECT value FROM jsonb_array_elements(expected) LOOP
  SELECT * INTO STRICT source FROM work_task_versions x WHERE x.tenant_id=NEW.tenant_id
   AND x.project_id=NEW.project_id AND x.id::text=entry->>'version_id';
  IF entry IS DISTINCT FROM jsonb_build_object('task',jsonb_build_object('id',source.task_id,'revision',source.revision),
    'version_id',source.id,'receipt_id',source.receipt_id,'source_basis',source.source_basis-'merge_sources')
   OR (NEW.source_basis->'artifacts') @> (source.source_basis->'artifacts') IS DISTINCT FROM true
  THEN RAISE EXCEPTION 'Merged provenance must match original immutable task facts' USING ERRCODE='23514'; END IF;
 END LOOP;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION assert_work_supersession(uuid,uuid),assert_named_work_merge(uuid,uuid),require_work_merge_sources() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER work_merge_sources AFTER INSERT ON work_task_versions
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_work_merge_sources();
"""


def upgrade():
    ordinary_owner()
    op.execute(FUNCTIONS)
    op.execute(revision_guard())
    _function("assert_work_task(uuid,uuid)", OLD_ALLOWED, NEW_ALLOWED)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql("""
        SELECT EXISTS(SELECT 1 FROM work_task_versions WHERE body ? 'merged_from')
          OR EXISTS(SELECT 1 FROM confirmations WHERE operation='work.task.revise'
            AND snapshot #>> '{declaration,action}'='merge')
    """)
        .scalar()
    ):
        raise RuntimeError("Restore a pre-merge backup before removing merged work history support")
    ordinary_owner()
    _function("assert_work_task(uuid,uuid)", NEW_ALLOWED, OLD_ALLOWED)
    op.execute(GUARD.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute("""
        DROP TRIGGER work_merge_sources ON work_task_versions;
        DROP FUNCTION require_work_merge_sources();
        DROP FUNCTION assert_named_work_merge(uuid,uuid);
        DROP FUNCTION assert_work_supersession(uuid,uuid);
    """)
    op.execute("SET LOCAL ROLE NONE")
