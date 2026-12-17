"""D997: external-wait pointer deletes must be listed by their own undo, never NPI-kept.

``require_external_wait_withdraw()`` (``s0_1001``) accepted any same-transaction
``ai.run.revert`` receipt. Under an NPI partial withdrawal, the run atom returns before
any manifest check and declares foreign results retained, so a stray delete of a wait the
run created could ride along. The guard now requires, like the supplier-commitment, field
feedback and release package guards (``s0_1025``-``s0_1027``), that the receipt lists this
very pointer in ``external_wait_changes`` and is not an NPI partial withdrawal.
"""

# Exact SQL fragments are matched against the installed function on upgrade and downgrade.
# ruff: noqa: E501

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1028"
down_revision = "s0_1027"
branch_labels = depends_on = None

SIGNATURE = "public.require_external_wait_withdraw()"
BEFORE = """   AND xmin::text::bigint=txid_current()%4294967296
  ORDER BY created_at DESC LIMIT 1;
 IF r.id IS NULL OR r.confirmation_id IS NULL THEN
  RAISE EXCEPTION 'External wait Current delete requires a same-transaction ai.run.revert receipt' USING ERRCODE='23514';"""
AFTER = """   AND xmin::text::bigint=txid_current()%4294967296
   -- D997: the undo must name this very pointer, and an NPI partial withdrawal (which
   -- keeps foreign results and returns before any manifest check) can never delete one.
   AND jsonb_typeof(result->'external_wait_changes')='array'
   AND result->'external_wait_changes' @> jsonb_build_array(jsonb_build_object(
    'wait_id',OLD.wait_id::text,'removed_revision',OLD.revision,'status','withdrawn'))
   AND NOT EXISTS(SELECT 1 FROM public.project_planning_withdrawals f
    WHERE f.tenant_id=action_receipts.tenant_id AND f.receipt_id=action_receipts.id)
  ORDER BY created_at DESC LIMIT 1;
 IF r.id IS NULL OR r.confirmation_id IS NULL THEN
  RAISE EXCEPTION 'External wait Current delete requires a same-transaction ai.run.revert receipt that lists it' USING ERRCODE='23514';"""


def upgrade():
    ordinary_owner()
    _function(SIGNATURE, BEFORE, AFTER)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    _function(SIGNATURE, AFTER, BEFORE)
    op.execute("SET LOCAL ROLE NONE")
