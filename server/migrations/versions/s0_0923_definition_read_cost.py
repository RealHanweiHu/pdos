"""Evaluate each fixed definition's source audience once per identity and version."""

from migrations.versions.s0_0906_work_revision import _function

revision = "s0_0923"
down_revision = "s0_0922"
branch_labels = depends_on = None

BEFORE = "FOR ref IN SELECT item FROM jsonb_array_elements(refs) item LOOP"
AFTER = """FOR ref IN
  SELECT DISTINCT jsonb_build_object('type',item->'type','id',item->'id','version',item->'version')
  FROM jsonb_array_elements(refs) item LOOP"""


def upgrade():
    # This predicate reads only type/id/version. All citation lines and quotes
    # remain in the original graph and its eligibility/immutability checks.
    _function("m3_definition_source_state(uuid,uuid,uuid,integer)", BEFORE, AFTER)


def downgrade():
    _function("m3_definition_source_state(uuid,uuid,uuid,integer)", AFTER, BEFORE)
