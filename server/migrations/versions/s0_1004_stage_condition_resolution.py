"""Guard named stage condition resolution and prevent waiving red-line conditions (P277 D954)."""

# ruff: noqa: E501 -- complete SQL trigger predicate.
from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_1004"
down_revision = "s0_1003"
branch_labels = depends_on = None


def upgrade():
    ordinary_owner()
    op.execute("""
        CREATE FUNCTION require_named_condition_resolution() RETURNS trigger LANGUAGE plpgsql
        SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
        DECLARE
            res jsonb;
            cond_key text;
            act text;
            item_id text;
            entry jsonb;
            resolution jsonb;
            origin_key text;
            redline_flag boolean := false;
        BEGIN
            res := NEW.review -> 'condition_resolution';
            IF NEW.confirmation_id IS NULL
                OR jsonb_typeof(res) IS DISTINCT FROM 'object'
                OR res ->> 'action' NOT IN ('close', 'waive')
                OR length(btrim(coalesce(res ->> 'reason', ''))) < 3
            THEN
                RAISE EXCEPTION 'Stage condition resolution requires a named confirmation, action and reason'
                    USING ERRCODE='23514';
            END IF;

            cond_key := res ->> 'condition_key';
            act := res ->> 'action';
            IF cond_key LIKE 'condition:%' AND jsonb_typeof(NEW.body -> 'conditions') = 'array' THEN
                item_id := substr(cond_key, 11);
                SELECT elem INTO entry
                FROM jsonb_array_elements(NEW.body -> 'conditions') AS elem
                WHERE elem ->> 'id' = item_id
                LIMIT 1;
            ELSIF cond_key LIKE 'follow_up:%' AND jsonb_typeof(NEW.body -> 'follow_ups') = 'array' THEN
                item_id := substr(cond_key, 11);
                SELECT elem INTO entry
                FROM jsonb_array_elements(NEW.body -> 'follow_ups') AS elem
                WHERE elem #>> '{task,id}' = item_id
                LIMIT 1;
            END IF;

            IF entry IS NULL THEN
                RAISE EXCEPTION 'Resolved stage condition must exist in governance state'
                    USING ERRCODE='23514';
            END IF;

            resolution := entry -> 'resolution';
            IF jsonb_typeof(resolution) IS DISTINCT FROM 'object'
                OR resolution ->> 'action' IS DISTINCT FROM act
                OR resolution ->> 'reason' IS DISTINCT FROM (res ->> 'reason')
                OR resolution ->> 'actor_id' IS DISTINCT FROM NEW.actor_id::text
                OR resolution ->> 'receipt_id' IS DISTINCT FROM NEW.receipt_id::text
            THEN
                RAISE EXCEPTION 'Stage condition resolution must bind the named actor, reason and receipt'
                    USING ERRCODE='23514';
            END IF;

            IF cond_key LIKE 'condition:%' THEN
                origin_key := coalesce(entry ->> 'check_key', res ->> 'check_key');
                redline_flag :=
                    (entry -> 'redline' = 'true'::jsonb)
                    OR (origin_key IN ('eol_test_capability', 'first_production_release'))
                    OR EXISTS (
                        SELECT 1
                        FROM projects p
                        JOIN npi_framework_revisions f
                            ON f.tenant_id = p.tenant_id AND f.id = p.framework_id
                        CROSS JOIN LATERAL jsonb_array_elements(f.document -> 'outcomes') outcome
                        WHERE p.tenant_id = NEW.tenant_id
                            AND p.id = NEW.project_id
                            AND outcome.value ->> 'key' = origin_key
                            AND outcome.value -> 'redline' = 'true'::jsonb
                    )
                    OR (
                        jsonb_typeof(NEW.body -> 'stages') = 'array'
                        AND EXISTS (
                            SELECT 1
                            FROM jsonb_array_elements(NEW.body -> 'stages') stage
                            CROSS JOIN LATERAL jsonb_array_elements(
                                CASE
                                    WHEN jsonb_typeof(stage.value -> 'outcomes') = 'array'
                                    THEN stage.value -> 'outcomes'
                                    ELSE '[]'::jsonb
                                END
                            ) outcome
                            WHERE outcome.value ->> 'key' = origin_key
                                AND outcome.value -> 'redline' = 'true'::jsonb
                        )
                    );
                IF redline_flag AND (
                    act = 'waive'
                    OR (act = 'close' AND res -> 'satisfied' IS DISTINCT FROM 'true'::jsonb)
                ) THEN
                    RAISE EXCEPTION 'A red-line stage condition cannot be waived or closed while unsatisfied'
                        USING ERRCODE='23514';
                END IF;
            END IF;

            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION require_named_condition_resolution() FROM PUBLIC;
        CREATE CONSTRAINT TRIGGER named_condition_resolution AFTER INSERT ON project_governance_events
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            WHEN (NEW.operation='work.stage.condition.resolve')
            EXECUTE FUNCTION require_named_condition_resolution();
    """)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT EXISTS(SELECT 1 FROM project_governance_events "
            "WHERE operation='work.stage.condition.resolve') OR EXISTS("
            "SELECT 1 FROM confirmations WHERE operation='work.stage.condition.resolve')"
        )
        .scalar()
    ):
        raise RuntimeError(
            "Restore the pre-condition-resolution snapshot before downgrading s0_1004"
        )
    ordinary_owner()
    op.execute("DROP TRIGGER named_condition_resolution ON project_governance_events")
    op.execute("DROP FUNCTION require_named_condition_resolution()")
    op.execute("SET LOCAL ROLE NONE")
