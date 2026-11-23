"""Keep outcome waivers named and preserve every applicable redline."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0889_npi_framework import PREVIOUS_DEADLINE

revision = "s0_0901"
down_revision = "s0_0900"
branch_labels = depends_on = None

PREVIOUS = PREVIOUS_DEADLINE.removesuffix("))") + ",'work.framework.publish'))"
NEXT = PREVIOUS.removesuffix("))") + ",'work.outcome.waive'))"


def upgrade():
    ordinary_owner()
    op.execute("ALTER TABLE confirmations DROP CONSTRAINT ck_confirmations_decision_deadline")
    op.execute(NEXT)
    op.execute("""
        CREATE FUNCTION require_named_outcome_waiver() RETURNS trigger LANGUAGE plpgsql
        SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
        DECLARE waiver jsonb;
        BEGIN
            waiver=NEW.body->'waivers'->(NEW.review #>> '{waiver,outcome,key}');
            IF waiver IS DISTINCT FROM (NEW.review->'waiver')||jsonb_build_object(
                'actor_id',NEW.actor_id,'at',waiver->'at','receipt_id',NEW.receipt_id)
                OR NOT EXISTS (
                    SELECT 1 FROM projects p JOIN npi_framework_revisions f
                        ON f.tenant_id=p.tenant_id AND f.id=p.framework_id
                    CROSS JOIN LATERAL jsonb_array_elements(f.document->'outcomes') outcome
                    JOIN definition_revisions d ON d.tenant_id=p.tenant_id
                        AND d.product_id=p.product_id
                    WHERE p.tenant_id=NEW.tenant_id AND p.id=NEW.project_id
                        AND p.owner_id=NEW.actor_id AND f.state='published'
                        AND waiver->'framework'=jsonb_build_object('id',f.id,'revision',f.revision)
                        AND d.id::text=waiver #>> '{definition,id}'
                        AND d.revision::text=waiver #>> '{definition,revision}'
                        AND outcome.value->>'key'=waiver #>> '{outcome,key}'
                        AND outcome.value->'redline'='false'::jsonb
                        AND jsonb_array_length(outcome.value->'when_any')>0
                        AND (outcome.value-'stage')=((waiver->'outcome')-'stage')
                )
            THEN RAISE EXCEPTION 'A named waiver cannot remove a redline or fixed outcome'
                USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION require_named_outcome_waiver() FROM PUBLIC;
        CREATE CONSTRAINT TRIGGER named_outcome_waiver AFTER INSERT ON project_governance_events
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            WHEN (NEW.operation='work.outcome.waive')
            EXECUTE FUNCTION require_named_outcome_waiver();
    """)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT EXISTS(SELECT 1 FROM project_governance_events "
            "WHERE operation='work.outcome.waive') OR EXISTS("
            "SELECT 1 FROM confirmations WHERE operation='work.outcome.waive')"
        )
        .scalar()
    ):
        raise RuntimeError("Restore the pre-waiver snapshot before downgrade")
    ordinary_owner()
    op.execute("DROP TRIGGER named_outcome_waiver ON project_governance_events")
    op.execute("DROP FUNCTION require_named_outcome_waiver()")
    op.execute("ALTER TABLE confirmations DROP CONSTRAINT ck_confirmations_decision_deadline")
    op.execute(PREVIOUS)
    op.execute("SET LOCAL ROLE NONE")
