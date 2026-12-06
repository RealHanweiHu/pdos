"""Row-policy helper functions reuse one plan per connection (12-06 performance, D829).

These PL/pgSQL helpers run once per row inside row policies: `category_access` alone
about 7,000 times for one 我的工作 read. PL/pgSQL kept planning their queries for each
call's arguments; `direct_source_set_visible` spent ~3 ms planning a query that runs in
0.05 ms. With a generic plan its policy over 155 runs fell from 46 ms to 8 ms, and the
我的工作 read by 13–16%, returning identical rows.

Only the plan cache setting changes; no function body or policy does. A later
CREATE OR REPLACE of one of these functions drops the setting, so
tests/core/test_rls_helper_plans_pg.py checks it stays.
"""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0975"
down_revision = "s0_0974"
branch_labels = depends_on = None

FUNCTIONS = (
    "category_access(uuid,uuid,boolean)",
    "definition_sources_visible(uuid,uuid,uuid,uuid)",
    "direct_source_set_visible(uuid,uuid,uuid,jsonb)",
    "field_receipt_visible(uuid,uuid,uuid,text,uuid,integer,uuid,uuid)",
    "knowledge_receipt_visible(uuid,uuid,uuid,text,uuid,integer,uuid,uuid)",
    "m3_baseline_reference_graph(uuid,uuid,uuid,integer)",
    "m3_definition_source_state(uuid,uuid,uuid,integer)",
    "m3_g0_result_reader(uuid,uuid,text,uuid)",
    "m3_reference_graph(uuid,uuid,jsonb)",
    "m3_result_access(uuid,uuid,text,uuid)",
    "project_activity_receipt_visible(uuid,uuid,uuid,text,uuid,integer,uuid,text,uuid)",
    "project_definition_visible(uuid,uuid,uuid,uuid)",
    "source_object_audience(uuid,uuid,text,uuid,uuid,text)",
    "upstream_row_visible(uuid,uuid,uuid,text,uuid)",
    "work_receipt_project_visible(uuid,uuid,uuid,text,uuid,integer,uuid,uuid)",
)


def upgrade():
    ordinary_owner()
    for signature in FUNCTIONS:
        op.execute(f"ALTER FUNCTION public.{signature} SET plan_cache_mode = force_generic_plan")
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    for signature in FUNCTIONS:
        op.execute(f"ALTER FUNCTION public.{signature} RESET plan_cache_mode")
    op.execute("SET LOCAL ROLE NONE")
