"""Track market certificates and route protected change orders to named approval."""

# ruff: noqa: E501 -- frozen PostgreSQL predicates

from alembic import op

from migrations.schema_s0_1016 import DOWNGRADE_SQL, SCHEMA_SQL
from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1016"
down_revision = "s0_1015"
branch_labels = depends_on = None

ROLE_SCOPE = """
CREATE OR REPLACE FUNCTION public.change_scope_disciplines(pid uuid, refs jsonb) RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 WITH product AS (
   SELECT p.tenant_id FROM public.products p WHERE p.id=pid AND public.category_access(p.tenant_id,p.category_id)
 ), affected AS (
   SELECT DISTINCT r->>'kind' kind,(r->>'id')::uuid id,(r->>'revision')::int revision
   FROM product,jsonb_array_elements(refs) r
 ), configurations AS (
   SELECT e.id,e.revision FROM affected a JOIN public.engineering_configurations e
     ON a.kind='engineering_configuration' AND e.id=a.id AND e.revision=a.revision
     AND e.product_id=pid
   UNION SELECT p.engineering_configuration_id,p.engineering_revision
     FROM affected a JOIN public.process_revisions p ON p.id=a.id AND p.revision=a.revision
     WHERE p.product_id=pid AND a.kind IN ('manufacturing_configuration','operation','sop')
 ), signed_builds AS (
   SELECT b.id,b.revision,b.engineering_configuration_id,b.manufacturing_configuration_id,
          v.body->'signed_sheet' sheet
   FROM public.customer_acceptance_currents c JOIN public.customer_acceptance_versions v
     ON v.id=c.version_id JOIN public.builds b ON b.id=v.build_id
   WHERE c.product_id=pid AND EXISTS(SELECT FROM jsonb_array_elements(v.body->'scopes') scope
     WHERE scope->>'state' IN ('accepted','conditionally_accepted'))
 ), roles AS (
   SELECT 'regulatory' role WHERE EXISTS(
     SELECT FROM public.product_certificate_currents c
     JOIN public.product_certificate_versions v ON v.id=c.version_id
     JOIN configurations e ON v.body->'configurations' @>
        jsonb_build_array(jsonb_build_object('id',e.id,'revision',e.revision))
     WHERE c.product_id=pid AND c.state<>'applied')
   UNION ALL SELECT 'customer' WHERE EXISTS(
     SELECT FROM signed_builds b JOIN affected a ON
       (a.kind='build' AND a.id=b.id AND a.revision=b.revision)
       OR (a.kind='evidence' AND a.id=(b.sheet->>'id')::uuid AND a.revision=(b.sheet->>'revision')::int)
       OR (a.kind='engineering_configuration' AND a.id=b.engineering_configuration_id
           AND EXISTS(SELECT FROM configurations e WHERE e.id=a.id))
       OR (a.kind IN ('manufacturing_configuration','operation','sop') AND a.id=b.manufacturing_configuration_id
           AND EXISTS(SELECT FROM public.process_revisions p WHERE p.id=a.id AND p.revision=a.revision))
       OR (a.kind IN ('sample','customer_sample') AND EXISTS(SELECT FROM public.sample_units u
           WHERE u.id=a.id AND u.revision=a.revision AND u.build_id=b.id))
       OR EXISTS(SELECT FROM public.actual_configurations ac WHERE ac.build_id=b.id
          AND ((a.kind='engineering_configuration' AND a.id=ac.actual_engineering_configuration_id
                AND a.revision=ac.actual_engineering_revision)
           OR (a.kind='manufacturing_configuration' AND a.id=ac.actual_manufacturing_configuration_id
                AND a.revision=ac.actual_manufacturing_revision))))
 )
 SELECT ARRAY(SELECT role FROM roles ORDER BY role)
$$;
REVOKE ALL ON FUNCTION public.change_scope_disciplines(uuid,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.change_scope_disciplines(uuid,jsonb) TO pdos_next_app;

CREATE OR REPLACE FUNCTION public.change_order_scope_roles(pid uuid, request jsonb) RETURNS text[]
LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT public.change_scope_disciplines(pid,coalesce(request->'roots','[]') ||
   coalesce(request->'references','[]') ||
   coalesce((SELECT jsonb_agg(k#>'{node,ref}')
            FROM jsonb_array_elements(request#>'{assessments,-1,known}') k),'[]') ||
   coalesce((SELECT jsonb_agg(d->'object')
            FROM jsonb_array_elements(request#>'{orders,-1,plan,dispositions}') d),'[]'))
$$;
REVOKE ALL ON FUNCTION public.change_order_scope_roles(uuid,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.change_order_scope_roles(uuid,jsonb) TO pdos_next_app;
"""

ORDER = "public.require_change_order_atom()"
MARKER = "  order_body := parent.request_snapshot->'orders'->-1;"
CHECK = MARKER + """
  IF NEW.operation IN ('change.order.prepare','change.effectivity.record') AND EXISTS (
     SELECT FROM unnest(public.change_order_scope_roles(NEW.product_id,parent.request_snapshot)) d
     WHERE NOT coalesce((order_body->'required_disciplines') ? d,false))
  THEN RAISE EXCEPTION 'protected change requires named review' USING ERRCODE='23514'; END IF;
  IF NEW.operation='change.order.approve' AND atom->>'discipline' IN ('customer','regulatory')
     AND (coalesce(atom#>>'{approval_snapshot,review_decision}','') NOT IN ('reconfirmed','no_recertification_needed')
       OR NOT coalesce(atom#>>'{approval_snapshot,text}' ~ '[^[:space:]]',false)
       OR atom#>>'{approval_snapshot,review_decision}' IS DISTINCT FROM atom#>>'{input_snapshot,semantic,review_decision}'
       OR atom#>>'{approval_snapshot,text}' IS DISTINCT FROM atom#>>'{input_snapshot,semantic,text}')
  THEN RAISE EXCEPTION 'named review needs its decision and reason' USING ERRCODE='23514'; END IF;
  IF NEW.operation='change.effectivity.record' AND EXISTS (
    SELECT FROM jsonb_array_elements_text(order_body->'required_disciplines') d
    WHERE d IN ('customer','regulatory') AND NOT EXISTS(
      SELECT FROM public.change_approval_records a
      WHERE a.tenant_id=NEW.tenant_id AND a.product_id=NEW.product_id AND a.project_id=NEW.project_id
      AND a.change_id=NEW.change_id AND a.order_id=(order_body->>'id')::uuid AND a.discipline=d
      AND a.approval_snapshot->>'content_digest'=order_body->>'content_digest'
      AND a.approval_snapshot->>'review_decision' IN ('reconfirmed','no_recertification_needed')
      AND a.approval_snapshot->>'text' ~ '[^[:space:]]'
      AND (a.approval_snapshot->>'expires_at' IS NULL OR
           (a.approval_snapshot->>'expires_at')::timestamptz>NEW.created_at)))
  THEN RAISE EXCEPTION 'protected change lacks named reconfirmation' USING ERRCODE='23514'; END IF;"""

RENEW = "public.change_lifecycle_transition(jsonb,text,jsonb,timestamptz,timestamptz)"
RENEW_MARK = "IF ord IS NULL OR NOT (coalesce(policy_until<=reviewed_at,false)"
RENEW_NEW = RENEW_MARK + """
     OR EXISTS(SELECT FROM unnest(public.change_order_scope_roles((prior#>>'{scope,product_id}')::uuid,prior)) d
               WHERE NOT (ord->'required_disciplines' ? d))"""


def roles(expand):
    choices = "'engineering','quality','manufacturing','knowledge'"
    if expand:
        choices += ",'regulatory','customer'"
    for table, name, tail in (
        ("professional_grants", "professional_grants_check2", ""),
        ("professional_authority_facts", "professional_authority_facts_check", " AND nature IN ('real','synthetic')"),
    ):
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, "kind IN ('duty','qualification') AND role IN (" + choices + ")" + tail)


def upgrade():
    ordinary_owner()
    for statement in (*SCHEMA_SQL, ROLE_SCOPE):
        op.get_bind().exec_driver_sql(statement, execution_options={"no_parameters": True})
    roles(True)
    _function(ORDER, MARKER, CHECK)
    _function(RENEW, RENEW_MARK, RENEW_NEW)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    _function(RENEW, RENEW_NEW, RENEW_MARK)
    _function(ORDER, CHECK, MARKER)
    roles(False)
    op.execute("DROP FUNCTION public.change_order_scope_roles(uuid,jsonb)")
    op.execute("DROP FUNCTION public.change_scope_disciplines(uuid,jsonb)")
    for statement in DOWNGRADE_SQL:
        op.get_bind().exec_driver_sql(statement, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")
