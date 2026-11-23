"""Preserve differently named deliverables when old tasks share a local outcome key."""

# ruff: noqa: E501 -- SQL guards preserve complete mapping and outcome predicates.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0934"
down_revision = "s0_0933"
branch_labels = depends_on = None

SQL = r"""
CREATE FUNCTION assert_merged_outcome_links(t uuid,target uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE v work_task_versions; prior work_task_versions; source work_task_versions;
 declaration jsonb; link jsonb; original jsonb; wanted text; expected jsonb;
BEGIN
 SELECT * INTO STRICT v FROM work_task_versions WHERE tenant_id=t AND id=target;
 IF v.previous_id IS NULL THEN
  IF coalesce(v.body->'merged_outcome_links','[]')<>'[]'::jsonb THEN RAISE EXCEPTION 'New work has no merged outcome identity' USING ERRCODE='23514'; END IF;
  RETURN;
 END IF;
 SELECT * INTO STRICT prior FROM work_task_versions WHERE tenant_id=t AND id=v.previous_id;
 declaration=v.command #> '{envelope,payload}';
 expected=coalesce(prior.body->'merged_outcome_links','[]');
 IF v.action='revise' AND declaration->>'action'='merge' THEN
  expected=expected||coalesce(declaration->'outcome_links','[]');
  FOR link IN SELECT value FROM jsonb_array_elements(coalesce(declaration->'outcome_links','[]')) LOOP
   IF coalesce(declaration->'merge_from','[]') @> jsonb_build_array(link->'task') IS DISTINCT FROM true
    OR (SELECT count(*) FROM jsonb_array_elements(declaration->'outcome_links') same
        WHERE same->'task'=link->'task' AND same->'source_key'=link->'source_key')<>1
   THEN RAISE EXCEPTION 'Outcome links bind distinct exact merge source keys' USING ERRCODE='23514'; END IF;
   SELECT * INTO source FROM work_task_versions x WHERE x.tenant_id=t AND x.project_id=v.project_id
    AND x.task_id::text=link #>> '{task,id}' AND x.revision::text=link #>> '{task,revision}';
   IF source.id IS NULL OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(source.body->'outcomes') item WHERE item->'key'=link->'source_key')
   THEN RAISE EXCEPTION 'Outcome mapping needs an actual source outcome' USING ERRCODE='23514'; END IF;
  END LOOP;
  FOR source IN SELECT x.* FROM work_task_versions x WHERE x.tenant_id=t AND x.project_id=v.project_id
    AND (x.id=prior.id OR declaration->'merge_from' @> jsonb_build_array(jsonb_build_object('id',x.task_id,'revision',x.revision))) LOOP
   FOR original IN SELECT value FROM jsonb_array_elements(source.body->'outcomes') WHERE value->'required'='true'::jsonb LOOP
    wanted=original->>'key';
    IF source.id<>prior.id THEN
     SELECT value->>'target_key' INTO wanted FROM jsonb_array_elements(coalesce(declaration->'outcome_links','[]'))
       WHERE value->'task'=jsonb_build_object('id',source.task_id,'revision',source.revision) AND value->'source_key'=original->'key';
     wanted=coalesce(wanted,original->>'key');
    END IF;
    IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(v.body->'outcomes') item
      WHERE item->>'key'=wanted AND item->'text'=original->'text' AND item->'required'='true'::jsonb)
    THEN RAISE EXCEPTION 'Merged outcomes preserve every original required deliverable meaning' USING ERRCODE='23514'; END IF;
   END LOOP;
  END LOOP;
 END IF;
 IF coalesce(v.body->'merged_outcome_links','[]') IS DISTINCT FROM expected
 THEN RAISE EXCEPTION 'Outcome identities retain their immutable merge links' USING ERRCODE='23514'; END IF;
END $$;
CREATE FUNCTION require_merged_outcome_links() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN PERFORM assert_merged_outcome_links(NEW.tenant_id,NEW.id); RETURN NULL; END $$;
CREATE CONSTRAINT TRIGGER merged_outcome_identity AFTER INSERT ON work_task_versions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_merged_outcome_links();
REVOKE ALL ON FUNCTION assert_merged_outcome_links(uuid,uuid),require_merged_outcome_links() FROM PUBLIC;
"""

CHANGES = (
    ("assert_work_task(uuid,uuid)", "'cancellation','merged_from']", "'cancellation','merged_from','merged_outcome_links']"),
    ("assert_named_work_merge(uuid,uuid)", "['revision','title','goal','outcomes','merged_from']", "['revision','title','goal','outcomes','merged_from','merged_outcome_links']"),
    ("assert_named_work_merge(uuid,uuid)", "x->>'key'=required_key AND x->'required'='true'::jsonb)\n   THEN RAISE EXCEPTION 'Merge must preserve source required outcomes'", "x->>'key'=coalesce((SELECT link->>'target_key' FROM jsonb_array_elements(coalesce(declaration->'outcome_links','[]')) link WHERE link->'task'=ref AND link->>'source_key'=required_key),required_key) AND x->'required'='true'::jsonb)\n   THEN RAISE EXCEPTION 'Merge must preserve source required outcomes'"),
    ("assert_work_revision(uuid,uuid)", "x->>'key'=outcome.value AND x->'required'='true'::jsonb", "(x->>'key'=outcome.value OR EXISTS(SELECT 1 FROM jsonb_array_elements(coalesce(w.body->'merged_outcome_links','[]')) link WHERE link->>'target_key'=x->>'key' AND link->>'source_key'=outcome.value)) AND x->'required'='true'::jsonb"),
)


def upgrade():
    ordinary_owner()
    op.execute(SQL)
    for signature, before, after in CHANGES:
        _function(signature, before, after, count=2 if "['revision'" in before else 1)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT EXISTS(SELECT 1 FROM work_task_versions WHERE body ? 'merged_outcome_links')").scalar():
        raise RuntimeError("Preserve merged outcome identities before removing their proof")
    ordinary_owner()
    for signature, before, after in reversed(CHANGES):
        _function(signature, after, before, count=2 if "['revision'" in before else 1)
    op.execute("DROP TRIGGER merged_outcome_identity ON work_task_versions; DROP FUNCTION require_merged_outcome_links(); DROP FUNCTION assert_merged_outcome_links(uuid,uuid)")
    op.execute("SET LOCAL ROLE NONE")
