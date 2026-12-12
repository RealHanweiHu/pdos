"""P277 D961b. Retain trial ends, deviation decisions and void test versions."""

# ruff: noqa: E501
from alembic import op

from migrations.versions.s0_0773_scoped_verification_runs import NEW_STATE_OPERATIONS
from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1012"
down_revision = "s0_1011"
branch_labels = depends_on = None

BUILD = """
CREATE TABLE build_lifecycle_decisions (
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL, category_id uuid NOT NULL, product_id uuid NOT NULL,
 project_id uuid NOT NULL, build_id uuid NOT NULL, actual_configuration_id uuid UNIQUE,
 status varchar(16) NOT NULL, actor_id uuid NOT NULL, reason text NOT NULL,
 revision integer NOT NULL CHECK(revision=1 AND length(btrim(reason))>0), created_at timestamptz NOT NULL,
 CONSTRAINT fk_build_lifecycle_decisions_category
   FOREIGN KEY(tenant_id,category_id) REFERENCES categories(tenant_id,id),
 CONSTRAINT fk_build_lifecycle_decisions_category_product
   FOREIGN KEY(tenant_id,category_id,product_id) REFERENCES products(tenant_id,category_id,id),
 FOREIGN KEY(tenant_id,product_id,project_id,build_id) REFERENCES builds(tenant_id,product_id,project_id,id),
 FOREIGN KEY(tenant_id,product_id,project_id,build_id,actual_configuration_id)
   REFERENCES actual_configurations(tenant_id,product_id,project_id,build_id,id),
 FOREIGN KEY(tenant_id,actor_id) REFERENCES principals(tenant_id,id),
 CHECK((actual_configuration_id IS NULL AND status IN ('completed','cancelled'))
    OR (actual_configuration_id IS NOT NULL AND status='accepted'))
);
CREATE INDEX ix_build_lifecycle_decisions_tenant_id ON build_lifecycle_decisions(tenant_id);
CREATE INDEX ix_build_lifecycle_decisions_category_id ON build_lifecycle_decisions(category_id);
CREATE UNIQUE INDEX uq_build_lifecycle_end ON build_lifecycle_decisions(build_id) WHERE actual_configuration_id IS NULL;
ALTER TABLE build_lifecycle_decisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE build_lifecycle_decisions FORCE ROW LEVEL SECURITY;
REVOKE ALL ON build_lifecycle_decisions FROM PUBLIC,pdos_agent;
GRANT SELECT,INSERT ON build_lifecycle_decisions TO pdos_next_app;
CREATE POLICY aggregate_owner ON build_lifecycle_decisions FOR SELECT TO pdos_next_owner USING (true);
CREATE POLICY readable ON build_lifecycle_decisions FOR SELECT TO pdos_next_app USING (
 category_access(tenant_id,category_id,false)
 AND EXISTS(SELECT FROM builds b WHERE b.id=build_id AND b.category_id=build_lifecycle_decisions.category_id)
 AND (actual_configuration_id IS NULL OR EXISTS(SELECT FROM actual_configurations a WHERE a.id=actual_configuration_id)));
CREATE POLICY named_decision ON build_lifecycle_decisions FOR INSERT TO pdos_next_app WITH CHECK (
 category_access(tenant_id,category_id,true) AND actor_id=scope_actor() AND actor_id=scope_requester()
 AND EXISTS(SELECT FROM principals h WHERE h.id=actor_id AND h.active AND h.kind='human')
 AND EXISTS(SELECT FROM builds b WHERE b.id=build_id AND b.category_id=build_lifecycle_decisions.category_id
   AND (actual_configuration_id IS NOT NULL OR b.owner_id=actor_id))
 AND (actual_configuration_id IS NULL OR EXISTS(SELECT FROM actual_configurations a WHERE a.id=actual_configuration_id))
 AND (status<>'completed' OR EXISTS(SELECT FROM build_starts x WHERE x.build_id=build_lifecycle_decisions.build_id)));
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE ON build_lifecycle_decisions FOR EACH ROW EXECUTE FUNCTION protect_next_snapshot();
CREATE FUNCTION require_build_lifecycle_receipt() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,public AS $$
BEGIN
 IF NOT EXISTS(SELECT FROM action_receipts r WHERE r.tenant_id=NEW.tenant_id AND r.category_id=NEW.category_id
    AND r.product_id=NEW.product_id AND r.subject_id=NEW.id AND r.subject_type='build_lifecycle_decision'
    AND r.actor_id=NEW.actor_id AND r.requester_id=NEW.actor_id AND r.operation=
      CASE WHEN NEW.actual_configuration_id IS NULL THEN 'build.end' ELSE 'build.deviation.accept' END)
 THEN RAISE EXCEPTION 'Trial decision requires its named receipt'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION require_build_lifecycle_receipt() FROM PUBLIC,pdos_agent;
CREATE CONSTRAINT TRIGGER named_receipt AFTER INSERT ON build_lifecycle_decisions
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_build_lifecycle_receipt();
"""

# Result item ids are request-local. Reading through ordinary RLS preserves the scope
# and source checks of both the run and its current pointer.
RESULTS = """
CREATE VIEW verification_current_pair_results WITH (security_invoker=true) AS
 SELECT DISTINCT ON (v.tenant_id,v.request_id,p.value->'coverage'->>'sample_id',p.value->'coverage'->>'item_id')
   v.tenant_id,v.category_id,v.product_id,v.build_id,v.request_id,v.run_id,v.id AS run_version_id,
   (p.value->'coverage'->>'sample_id')::uuid AS sample_id,p.value->'coverage'->>'item_id' AS item_id,
   (p.value->>'measurement_id')::uuid AS measurement_id,p.value->>'result' AS result
 FROM verification_current_runs c JOIN verification_run_versions v ON v.id=c.run_version_id
 CROSS JOIN LATERAL jsonb_array_elements(v.run_snapshot->'computed_results') p(value)
 WHERE v.status <> 'voided' AND p.value->>'measurement_id' IS NOT NULL
 ORDER BY v.tenant_id,v.request_id,p.value->'coverage'->>'sample_id',p.value->'coverage'->>'item_id',
   (v.run_snapshot#>>'{actual_start,received_at}')::timestamptz DESC,v.run_id DESC;
GRANT SELECT ON verification_current_pair_results TO pdos_next_app;
"""
CAPACITY = "physical_capacity_summary(uuid,uuid,uuid,text,uuid[],uuid,text)"
MATERIAL = "WHERE tenant_id=t AND asset_id=ANY(ids)"
RESOURCE = "WHERE tenant_id=t AND resource_id=ANY(ids)"
SAMPLE = "WHERE tenant_id=t AND category_id=c AND product_id=p AND sample_id=ANY(ids)"
VOID_RUN = "EXISTS (SELECT FROM verification_run_versions v WHERE v.run_id={run} AND v.operation='test.run.void')"
END = "EXISTS (SELECT FROM build_lifecycle_decisions d WHERE d.build_id={build} AND d.actual_configuration_id IS NULL)"
LAUNCH_BRANCH = "ELSIF NEW.operation IN ('test.results.import','test.run.review','test.disposition.decide') THEN"
VOID_BRANCH = (
    """ELSIF NEW.operation='test.run.void' THEN
          IF NOT EXISTS (SELECT FROM verification_run_versions prior
            JOIN verification_current_runs c ON c.run_version_id=NEW.id AND c.run_id=NEW.run_id
            JOIN action_receipts r ON r.tenant_id=NEW.tenant_id AND r.subject_id=NEW.id
              AND r.operation=NEW.operation AND r.actor_id=NEW.writer_id AND r.requester_id=NEW.writer_id
            WHERE prior.id=NEW.previous_run_version_id AND prior.run_id=NEW.run_id
              AND prior.status IN ('planned','running') AND NEW.status='voided'
              AND length(btrim(NEW.reason))>0 AND NEW.run_snapshot =
                prior.run_snapshot || jsonb_build_object('revision',NEW.revision,'status','voided','result','invalid')
          ) THEN RAISE EXCEPTION 'Run invalidation requires its exact predecessor, current pointer and named receipt'; END IF;
        """
    + LAUNCH_BRANCH
)
CHANGES = (
    (
        "protect_test_resource_fact()",
        "parent.status NOT IN ('accepted','scheduled','executing')",
        "parent.status NOT IN ('accepted','scheduled','executing','reported')",
    ),
    (
        CAPACITY,
        MATERIAL,
        MATERIAL + " AND NOT " + END.format(build="operational_material_holds.build_id"),
    ),
    (
        CAPACITY,
        RESOURCE,
        RESOURCE
        + " AND NOT (owner_kind='build' AND "
        + END.format(build="operational_resource_occupancies.build_id")
        + ") AND NOT (owner_kind='test_run' AND "
        + VOID_RUN.format(run="operational_resource_occupancies.test_run_id")
        + ")",
    ),
    (
        CAPACITY,
        SAMPLE,
        SAMPLE
        + " AND (destructive OR NOT "
        + VOID_RUN.format(run="sample_run_usages.run_id")
        + ")",
    ),
    ("require_test_launch_atom()", LAUNCH_BRANCH, VOID_BRANCH),
    (
        "assert_test_run_atom(uuid,uuid)",
        "q.status='executing'",
        "q.status IN ('executing','reported')",
    ),
)
RUN = "verification_run_versions"
OLD_STATES = "visibility IN ('private','category','audience') AND status IN ('planned','running','results_pending','reviewed','disposed')"
OLD_OPS = "operation IN ('test.run.plan','test.run.start','test.results.import','test.run.review','test.disposition.decide')"
OLD_CHAIN = (
    "(revision=1 AND status='planned' AND previous_run_version_id IS NULL AND previous_revision IS NULL) OR "
    "(revision=2 AND status='running' AND previous_run_version_id IS NOT NULL AND previous_revision=1) OR "
    "(revision>=3 AND previous_run_version_id IS NOT NULL AND previous_revision=revision-1 AND "
    "operation IN ('test.results.import','test.run.review','test.disposition.decide'))"
)
CONSTRAINTS = (
    (RUN, "verification_run_versions_check1", OLD_STATES, OLD_STATES[:-1] + ",'voided')"),
    (RUN, "verification_run_versions_operation_check", OLD_OPS, OLD_OPS[:-1] + ",'test.run.void')"),
    (
        RUN,
        "verification_run_versions_check2",
        OLD_CHAIN,
        OLD_CHAIN
        + " OR (revision>=2 AND status='voided' AND operation='test.run.void' AND previous_run_version_id IS NOT NULL AND previous_revision=revision-1)",
    ),
    (
        "verification_formal_requests",
        "verification_formal_requests_check13",
        NEW_STATE_OPERATIONS,
        NEW_STATE_OPERATIONS.replace(
            "'verification.handoff.accept'",
            "'verification.handoff.offer','verification.handoff.accept'",
        ).replace(
            "(status<>'reported' OR operation IN (",
            "(status<>'reported' OR operation IN ('test.run.start',",
        ),
    ),
)


def constraints(forward):
    for table, name, old, new in CONSTRAINTS:
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, new if forward else old)


def upgrade():
    ordinary_owner()
    op.execute(BUILD)
    constraints(True)
    for signature, old, new in CHANGES:
        _function(signature, old, new)
    op.execute(RESULTS)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute(
        "LOCK TABLE build_lifecycle_decisions,verification_run_versions IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM build_lifecycle_decisions)
        OR EXISTS(SELECT FROM verification_run_versions WHERE status='voided')
        OR EXISTS(SELECT FROM test_resource_facts f JOIN verification_formal_requests r
          ON r.id=f.accepted_request_id WHERE r.status='reported')
        OR EXISTS(SELECT FROM verification_formal_requests WHERE request_snapshot ? 'reduced_scope'
             OR (operation='test.run.start' AND status='reported')
             OR (operation='verification.handoff.offer' AND EXISTS(
               SELECT FROM verification_formal_requests parent WHERE parent.id=verification_formal_requests.previous_request_id AND parent.status<>'draft')))
        THEN RAISE EXCEPTION 'P277 retained lifecycle decisions require s0_1012'; END IF; END $$""")
    op.execute("DROP VIEW verification_current_pair_results")
    for signature, old, new in reversed(CHANGES):
        _function(signature, new, old)
    constraints(False)
    op.drop_table("build_lifecycle_decisions")
    op.execute("DROP FUNCTION require_build_lifecycle_receipt()")
    op.execute("SET LOCAL ROLE NONE")
