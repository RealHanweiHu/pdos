"""P277 D955/D956: human quality recheck, merged aliases and late root cause."""

# ruff: noqa: E501 -- installed SQL fragments must match in both directions.
from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_1003"
down_revision = "s0_1002"
branch_labels = None
depends_on = None

# Edit the installed definitions in place to preserve their other checks and ACLs.
FUNCTION_CHANGES = {
    "assert_quality_change_receipt(uuid,uuid,uuid,integer,text,text,uuid,text)": [
        (
            "    WHEN 'quality.issue.merge' THEN 'issues.merged'",
            "    WHEN 'quality.issue.merge' THEN 'issues.merged'\n"
            "    WHEN 'quality.issue.recheck' THEN 'issue.recheck_recorded'",
        )
    ],
    "require_quality_change_atom()": [
        (
            "    IF NEW.operation='quality.issue.merge' THEN",
            """    IF NEW.status='merged' AND (NEW.operation<>'quality.issue.merge'
        OR NEW.issue_snapshot->>'merged_into' IS NULL) THEN
      RAISE EXCEPTION 'Merged status requires a source issue and its merge target'; END IF;
    IF NEW.operation='quality.issue.recheck' AND (
        prior.issue_snapshot->>'merged_into' IS NOT NULL
        OR prior.status NOT IN ('open','triaged','actioning')
        OR (NEW.issue_snapshot - ARRAY['revision','history','risk','needs_recheck','recheck_reasons'])
          IS DISTINCT FROM (prior.issue_snapshot - ARRAY['revision','history','risk','needs_recheck','recheck_reasons'])
        OR NOT COALESCE(NEW.authority_snapshot->'roles' ? 'quality'
          AND NEW.authority_snapshot->>'subject_id'=NEW.writer_id::text
          AND NEW.authority_snapshot->>'operation'=NEW.operation
          AND NEW.authority_snapshot->'qualified'='true'::jsonb
          AND NEW.authority_snapshot->'authorized'='true'::jsonb
          AND NEW.input_snapshot->>'issue_id'=NEW.issue_id::text
          AND (NEW.input_snapshot->>'expected_issue_revision')::integer=prior.revision
          AND NEW.issue_snapshot->'history'->-1->>'note'=NEW.input_snapshot->>'reason'
          AND NEW.issue_snapshot->'history'->-1->>'actor_id'=NEW.writer_id::text
          AND NEW.issue_snapshot->'history'->-1->>'actor_kind'='human'
          AND NEW.issue_snapshot->'history'->-1->>'operation'=NEW.operation
          AND ((NEW.issue_snapshot->'history') - (-1))=prior.issue_snapshot->'history',false)) THEN
      RAISE EXCEPTION 'Issue recheck requires a named quality review of the same issue'; END IF;
    IF NEW.operation='quality.issue.merge' THEN""",
        ),
        (
            "IF merge_source.id IS NULL",
            "IF merge_source.id IS NULL OR merge_source.status<>'merged'",
        ),
    ],
    "require_quality_followup_atom()": [
        (
            "OR prior.status<>'actioning'",
            "OR (prior.status<>'actioning' AND NOT (prior.status='awaiting_verification'\n"
            "      AND NEW.operation='quality.issue.root_cause.decide'))",
        ),
        ("OR NEW.status<>'actioning'", "OR NEW.status IS DISTINCT FROM prior.status"),
    ],
    "assert_capa_fact_origin(uuid,uuid,uuid,uuid,uuid,uuid,integer,text,text,jsonb,jsonb,text,uuid)": [
        (
            "original.operation<>'quality.capa.actions.complete'",
            """original.operation NOT IN ('quality.capa.actions.complete','quality.issue.root_cause.decide')
    OR (original.operation='quality.issue.root_cause.decide' AND NOT EXISTS (
      SELECT 1 FROM quality_issue_versions completed WHERE completed.tenant_id=tid
        AND completed.product_id=pid AND completed.project_id=project AND completed.issue_id=issue
        AND completed.id=original.previous_issue_version_id AND completed.revision=origin_rev-1
        AND completed.operation='quality.capa.actions.complete' AND completed.status='awaiting_verification'
        AND completed.issue_snapshot->'root_cause'='null'::jsonb
        AND completed.issue_snapshot->'capa'=original.issue_snapshot->'capa'))""",
        ),
    ],
}

VALUES = {
    "operation": (
        "quality.issue.create",
        "quality.issue.merge",
        "quality.issue.triage",
        "quality.issue.containment.record",
        "quality.capa.draft",
        "quality.issue.root_cause.decide",
        "quality.capa.actions.complete",
        "quality.capa.effectiveness.decide",
    ),
    "status": ("open", "triaged", "actioning", "awaiting_verification", "closed"),
}
ADDED = {"operation": "quality.issue.recheck", "status": "merged"}


def _install(forward):
    ordinary_owner()
    conn = op.get_bind()
    for signature, changes in FUNCTION_CHANGES.items():
        sql = conn.scalar(
            text("SELECT pg_get_functiondef(to_regprocedure(:name))"), {"name": signature}
        )
        for old, new in changes:
            before, after = (old, new) if forward else (new, old)
            if sql.count(before) != 1:
                raise RuntimeError(f"Unexpected {signature} definition")
            sql = sql.replace(before, after)
        conn.exec_driver_sql(sql, execution_options={"no_parameters": True})
    for column, old_values in VALUES.items():
        name = f"quality_issue_versions_{column}_check"
        values = old_values + (ADDED[column],) if forward else old_values
        op.drop_constraint(name, "quality_issue_versions", type_="check")
        op.create_check_constraint(name, "quality_issue_versions", f"{column} IN {values!r}")
    op.execute("RESET ROLE")


def upgrade():
    _install(True)


def downgrade():
    _install(False)
