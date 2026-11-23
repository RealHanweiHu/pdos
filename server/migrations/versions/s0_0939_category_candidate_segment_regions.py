"""Match the candidate proof to an unspecified region in a model-drafted segment."""

from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0939"
down_revision = "s0_0938"
branch_labels = depends_on = None

BEFORE = " result=defaults||v;"
AFTER = BEFORE + """
 IF shape='segment' AND v->'regions'='""'::jsonb THEN
  result=jsonb_set(result,'{regions}','[]'::jsonb);
 END IF;"""


def replace_normalization(before, after):
    ordinary_owner()
    connection = op.get_bind()
    sql = connection.scalar(text(
        "SELECT pg_get_functiondef('public.kernel_category_candidate_normalize(jsonb,text)'"
        "::regprocedure)"
    ))
    if sql.count(before) != 1:
        raise RuntimeError("Unexpected category candidate normalization function")
    connection.exec_driver_sql(
        sql.replace(before, after), execution_options={"no_parameters": True},
    )
    op.execute("SET LOCAL ROLE NONE")


def upgrade():
    replace_normalization(BEFORE, AFTER)


def downgrade():
    op.execute("LOCK TABLE agent_run_events IN SHARE MODE")
    if op.get_bind().scalar(text("""
        SELECT EXISTS (SELECT FROM agent_run_events
          WHERE body->>'type'='category_candidate' AND jsonb_path_exists(body,
              '$.arguments.groups.knowledge[*] ? (@.kind == "segment"
                && @.content.regions.type() == "string" && @.content.regions == "")'))
    """)):
        raise RuntimeError("Preserve category candidates that used unspecified segment regions")
    replace_normalization(AFTER, BEFORE)
