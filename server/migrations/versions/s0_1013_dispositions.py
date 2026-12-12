"""P277 D961c. CAPA, task sources, and retained manufacturing dispositions."""

# ruff: noqa: E501 -- fragments replace exact installed function text in both directions.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0987_owner_task_relief import _policies, _replace_fn
from migrations.versions.s0_1003_quality_recheck_late_root import ADDED, VALUES
from migrations.versions.s0_1010_stage_gate_risk import REMIND

revision = "s0_1013"
down_revision = "s0_1012"
branch_labels = depends_on = None

TABLE = "release_dispositions"
OLD_OPS = VALUES["operation"] + (ADDED["operation"],)
OPERATIONS = ("quality.capa.action.reassign", "quality.issue.close_no_action")
TASK_LOOP = " FOR basis IN SELECT value FROM jsonb_array_elements(v.source_basis->'artifacts') LOOP"
TASK_ADMIN = """
  IF kind='work_task' AND (v.operation='work.task.assign' OR
      (v.operation='work.task.revise' AND envelope #>> '{payload,action}'='cancel')) THEN
   IF EXISTS(SELECT 1 FROM public.work_task_versions prior JOIN public.artifact_versions a
      ON a.tenant_id=t AND a.category_id=v.category_id AND a.id::text=basis->>'id'
     WHERE prior.tenant_id=t AND prior.id=v.previous_id AND prior.task_id=v.task_id
       AND prior.source_basis->'artifacts' @> jsonb_build_array(basis) AND a.status='withdrawn'
       AND v.command->'review'->'withdrawn_artifacts' ? (basis->>'id'))
   THEN CONTINUE; END IF;
  END IF;"""

REPLACE_BRANCH = """ ELSIF declaration->>'action'='replace_sources' THEN
  IF v.body-'revision' IS DISTINCT FROM prior.body-'revision' OR v.sources='[]'::jsonb
   OR v.source_basis-'artifacts' IS DISTINCT FROM prior.source_basis-'artifacts'
   OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(prior.source_basis->'artifacts') old
       JOIN artifact_versions a ON a.tenant_id=t AND a.id::text=old->>'id' AND a.status='withdrawn')
   OR EXISTS(SELECT 1 FROM jsonb_array_elements(prior.source_basis->'artifacts') old
       WHERE NOT EXISTS(SELECT 1 FROM artifact_versions a WHERE a.tenant_id=t AND a.id::text=old->>'id' AND a.status='withdrawn')
       AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(v.source_basis->'artifacts') kept WHERE kept->>'id'=old->>'id'))
  THEN RAISE EXCEPTION 'Replace withdrawn task inputs with validated live originals' USING ERRCODE='23514'; END IF;
"""

QUALITY_GUARD = """    IF NEW.operation IN ('quality.capa.action.reassign','quality.issue.close_no_action') THEN
      IF prior.id IS NULL OR prior.status IN ('closed','merged')
        OR NOT COALESCE(NEW.input_snapshot->>'issue_id'=prior.issue_id::text
          AND NEW.input_snapshot->>'expected_issue_revision'=prior.revision::text
          AND length(btrim(NEW.reason))>0 AND NEW.reason=NEW.input_snapshot->>'reason'
          AND ((NEW.issue_snapshot->'history') - (-1))=prior.issue_snapshot->'history'
          AND NEW.issue_snapshot #>> '{history,-1,note}'=NEW.reason
          AND NEW.issue_snapshot #>> '{history,-1,actor_kind}'='human'
          AND NEW.issue_snapshot #>> '{history,-1,operation}'=NEW.operation
          AND NEW.issue_snapshot #>> '{history,-1,actor_id}'=NEW.writer_id::text,false)
        OR NOT COALESCE(NEW.authority_snapshot->>'actor_id'=NEW.writer_id::text
          AND NEW.authority_snapshot->>'operation'=NEW.operation
          AND (NEW.authority_snapshot->'roles' ? 'quality'
            OR (NEW.operation='quality.capa.action.reassign' AND EXISTS(SELECT 1 FROM projects p
              WHERE p.tenant_id=NEW.tenant_id AND p.id=NEW.project_id AND p.owner_id=NEW.writer_id))),false)
        OR NOT EXISTS(SELECT 1 FROM action_receipts r JOIN confirmations c
          ON c.tenant_id=r.tenant_id AND c.id=r.confirmation_id AND c.operation=r.operation
          WHERE r.tenant_id=NEW.tenant_id AND r.subject_id=NEW.id AND r.operation=NEW.operation
          AND c.actor_id=NEW.writer_id AND c.consumed)
        OR NOT EXISTS(SELECT 1 FROM principals p WHERE p.tenant_id=NEW.tenant_id AND p.id=NEW.writer_id AND p.kind='human' AND p.active)
      THEN RAISE EXCEPTION 'CAPA disposition needs exact named predecessor and reason' USING ERRCODE='23514'; END IF;
      IF NEW.operation='quality.capa.action.reassign' THEN
        SELECT a INTO STRICT selected FROM jsonb_array_elements(prior.issue_snapshot #> '{capa,actions}') a
           WHERE a->>'id'=NEW.input_snapshot->>'action_id' AND a->>'completion' IS NULL;
        IF prior.status<>'actioning' OR selected->>'executor_id'=NEW.input_snapshot->>'executor_id'
          OR NOT EXISTS(SELECT 1 FROM principals p JOIN grants g ON g.tenant_id=p.tenant_id AND g.principal_id=p.id
            WHERE p.tenant_id=NEW.tenant_id AND p.id::text=NEW.input_snapshot->>'executor_id'
            AND p.active AND p.kind='human' AND g.category_id=NEW.category_id AND g.can_write
            AND (g.expires_at IS NULL OR g.expires_at>now())
            AND (NEW.visibility<>'private' OR NEW.owner_id=p.id))
          OR (NEW.issue_snapshot #- '{capa,actions}') - ARRAY['revision','history']
            IS DISTINCT FROM (prior.issue_snapshot #- '{capa,actions}') - ARRAY['revision','history']
          OR NEW.issue_snapshot #> '{capa,actions}' IS DISTINCT FROM (
            SELECT jsonb_agg(CASE WHEN a->>'id'=selected->>'id'
               THEN jsonb_set(a,'{executor_id}',NEW.input_snapshot->'executor_id') ELSE a END ORDER BY ord)
            FROM jsonb_array_elements(prior.issue_snapshot #> '{capa,actions}') WITH ORDINALITY elems(a,ord))
        THEN RAISE EXCEPTION 'Only an unfinished action can change executor' USING ERRCODE='23514'; END IF;
      ELSIF NEW.status<>'closed' OR NEW.issue_snapshot #>> '{closure,text}' IS DISTINCT FROM NEW.reason
        OR NEW.issue_snapshot #>> '{closure,actor_id}' IS DISTINCT FROM NEW.writer_id::text
        OR NEW.issue_snapshot - ARRAY['revision','history','closure','status'] IS DISTINCT FROM
          prior.issue_snapshot - ARRAY['revision','history','closure','status']
      THEN RAISE EXCEPTION 'No-action closure preserves the historical CAPA' USING ERRCODE='23514'; END IF;
    END IF;
"""

NOTIFY_SELF = REMIND.replace(
    "\n THEN RETURN NULL;",
    """\n AND NOT (
  p_reason='capa.action_reassigned' AND p_category='assigned' AND p_kind='project' AND p_project=p_subject
  AND EXISTS(SELECT 1 FROM action_receipts r JOIN quality_issue_versions v
     ON v.tenant_id=r.tenant_id AND v.id=r.subject_id AND v.operation=r.operation
     WHERE r.tenant_id=t AND r.id::text=p_latest->>'receipt_id' AND r.xmin=pg_current_xact_id()::xid
       AND r.operation='quality.capa.action.reassign' AND r.actor_id=scope_actor()
       AND v.project_id=p_project AND p_recipient::text IN (r.result->>'previous_executor_id',r.result->>'executor_id'))
 ) THEN RETURN NULL;""",
)

CHANGES = (
    ("assert_work_management_write(uuid,uuid,text)", TASK_LOOP, TASK_LOOP + TASK_ADMIN),
    (
        "assert_work_revision(uuid,uuid)",
        "declaration->>'action' IN ('edit','cancel','split')",
        "declaration->>'action' IN ('edit','cancel','split','replace_sources')",
    ),
    (
        "assert_work_revision(uuid,uuid)",
        " ELSIF declaration->>'action'='edit' THEN",
        REPLACE_BRANCH + " ELSIF declaration->>'action'='edit' THEN",
    ),
    (
        "assert_quality_change_receipt(uuid,uuid,uuid,integer,text,text,uuid,text)",
        "    WHEN 'quality.issue.recheck' THEN 'issue.recheck_recorded'",
        "    WHEN 'quality.issue.recheck' THEN 'issue.recheck_recorded'\n"
        "    WHEN 'quality.capa.action.reassign' THEN 'capa.action_reassigned'\n"
        "    WHEN 'quality.issue.close_no_action' THEN 'issue.closed_no_action'",
    ),
    (
        "require_quality_change_atom()",
        "    IF NEW.operation='quality.issue.merge' THEN",
        QUALITY_GUARD + "    IF NEW.operation='quality.issue.merge' THEN",
    ),
    (
        "notification_emit(uuid,uuid,text,text,boolean,uuid,text,uuid,uuid,jsonb,integer)",
        REMIND,
        NOTIFY_SELF,
    ),
)

CREATE_TABLE = """CREATE TABLE public.release_dispositions (
    id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL, product_id uuid NOT NULL,
    project_id uuid NOT NULL, target_kind varchar(32) NOT NULL, target_id uuid NOT NULL,
    target_revision integer NOT NULL, owner_id uuid NOT NULL, visibility varchar(16) NOT NULL,
    actor_id uuid NOT NULL, reason text NOT NULL, status varchar(16) NOT NULL, receipt_id uuid NOT NULL,
    created_at timestamptz NOT NULL,
    UNIQUE(tenant_id,product_id,target_kind,target_id), UNIQUE(tenant_id,receipt_id),
    FOREIGN KEY(tenant_id,category_id,product_id) REFERENCES products(tenant_id,category_id,id),
    FOREIGN KEY(tenant_id,product_id,project_id) REFERENCES projects(tenant_id,product_id,id),
    FOREIGN KEY(tenant_id,actor_id) REFERENCES principals(tenant_id,id),
    FOREIGN KEY(tenant_id,receipt_id) REFERENCES action_receipts(tenant_id,id) DEFERRABLE INITIALLY DEFERRED,
    CHECK(visibility IN ('private','category','audience')),
    CHECK(target_kind IN ('release_package','release_decision','manufacturing_baseline','manufacturing_publication')),
    CHECK(target_revision>0 AND status IN ('withdrawn','retired') AND length(btrim(reason))>0))"""

DISPOSITION_GUARD = """CREATE FUNCTION public.assert_release_disposition() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE target record; r action_receipts; target_table text; pointer_table text; matching bool;
BEGIN
 SELECT * INTO STRICT r FROM action_receipts WHERE tenant_id=NEW.tenant_id AND id=NEW.receipt_id;
 IF r.operation<>'release.lifecycle.record' OR r.subject_type<>'release_disposition' OR r.subject_id<>NEW.id
    OR r.subject_revision<>1 OR r.product_id<>NEW.product_id OR r.actor_id<>NEW.actor_id
    OR r.requester_id<>NEW.actor_id OR coalesce(r.agent_run_id,r.run_id) IS NOT NULL
    OR r.result->>'target_id' IS DISTINCT FROM NEW.target_id::text OR r.result->>'target_revision' IS DISTINCT FROM NEW.target_revision::text OR r.result->>'state' IS DISTINCT FROM NEW.status
    OR r.result->>'kind' IS DISTINCT FROM NEW.target_kind OR r.result->>'reason' IS DISTINCT FROM NEW.reason
    OR NOT EXISTS(SELECT 1 FROM confirmations c WHERE c.tenant_id=NEW.tenant_id AND c.id=r.confirmation_id
       AND c.consumed AND c.operation=r.operation AND c.actor_id=r.actor_id)
 THEN RAISE EXCEPTION 'Disposition requires its confirmed human receipt' USING ERRCODE='23514'; END IF;
 SELECT v.t, v.p INTO STRICT target_table,pointer_table FROM (VALUES
    ('release_package','release_packages','release_package_currents'),
    ('release_decision','release_decisions',NULL),
    ('manufacturing_baseline','manufacturing_preparation_versions','manufacturing_preparation_currents'),
    ('manufacturing_publication','manufacturing_baseline_publications','manufacturing_publication_currents')
 ) v(k,t,p) WHERE v.k=NEW.target_kind;
 EXECUTE format('SELECT owner_id,visibility,to_jsonb(t) AS body FROM public.%I t WHERE tenant_id=$1 AND product_id=$2 AND project_id=$3 AND id=$4 AND revision=$5',target_table)
 INTO STRICT target USING NEW.tenant_id,NEW.product_id,NEW.project_id,NEW.target_id,NEW.target_revision;
 IF target.owner_id<>NEW.owner_id OR target.visibility<>NEW.visibility
   OR (NEW.target_kind='manufacturing_baseline' AND target.body->>'kind'<>'manufacturing_baseline')
   OR (coalesce(target.body->>'actor_id',target.owner_id::text)<>NEW.actor_id::text
      AND NOT EXISTS(SELECT 1 FROM projects WHERE tenant_id=NEW.tenant_id AND id=NEW.project_id AND owner_id=NEW.actor_id))
 THEN RAISE EXCEPTION 'Disposition must match target audience and signer or project owner' USING ERRCODE='23514'; END IF;
 IF pointer_table IS NOT NULL THEN
   EXECUTE format('SELECT EXISTS(SELECT 1 FROM public.%I WHERE tenant_id=$1 AND version_id=$2 AND revision=$3)',pointer_table)
     INTO matching USING NEW.tenant_id,NEW.target_id,NEW.target_revision;
   IF NOT matching THEN RAISE EXCEPTION 'Disposition requires the current series revision' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NULL;
END $$"""


def _operations(values):
    name = "quality_issue_versions_operation_check"
    op.drop_constraint(name, "quality_issue_versions", type_="check")
    op.create_check_constraint(name, "quality_issue_versions", f"operation IN {values!r}")


def upgrade():
    ordinary_owner()
    for signature, before, after in CHANGES:
        _replace_fn(signature, before, after)
    _operations(OLD_OPS + OPERATIONS)
    op.execute(CREATE_TABLE)
    for column in ("category_id", "tenant_id"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])
    target_tables = {
        "manufacturing_baseline": "manufacturing_preparation_versions",
        "manufacturing_publication": "manufacturing_baseline_publications",
        "release_package": "release_packages",
        "release_decision": "release_decisions",
    }
    visible = " AND CASE target_kind " + " ".join(
        f"WHEN '{kind}' THEN EXISTS(SELECT 1 FROM public.{parent} t "
        f"WHERE t.tenant_id={TABLE}.tenant_id AND t.id={TABLE}.target_id)"
        for kind, parent in target_tables.items()
    ) + " ELSE false END"
    for statement in _policies(TABLE, (visible, visible + " AND actor_id=public.scope_actor()")):
        op.execute(statement)
    op.execute(DISPOSITION_GUARD)
    op.execute("REVOKE ALL ON FUNCTION public.assert_release_disposition() FROM PUBLIC,pdos_agent")
    op.execute(
        "CREATE CONSTRAINT TRIGGER release_disposition_atom AFTER INSERT ON public.release_dispositions "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.assert_release_disposition()"
    )
    op.execute("RESET ROLE")


def downgrade():
    ordinary_owner()
    op.execute(
        "DO $$ BEGIN IF EXISTS(SELECT 1 FROM public.release_dispositions) THEN "
        "RAISE EXCEPTION 'Release disposition history retained'; END IF; END $$"
    )
    op.drop_table(TABLE)
    op.execute("DROP FUNCTION public.assert_release_disposition()")
    _operations(OLD_OPS)
    for signature, before, after in reversed(CHANGES):
        _replace_fn(signature, after, before)
    op.execute("RESET ROLE")
