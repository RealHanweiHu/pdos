"""Allow one reasoned requester approval on a fixed change order (P277)."""

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner
from migrations.versions.s0_0906_work_revision import _function

revision = "s0_1007"
down_revision = "s0_1006"
branch_labels = depends_on = None

SIGNATURE = "public.require_change_order_atom()"
OLD = "(previous.request_snapshot->>'requester_id')::uuid = NEW.actor_id"
NEW = """(CASE WHEN (previous.request_snapshot->>'requester_id')::uuid = NEW.actor_id THEN
        (atom->'approval_snapshot'->'self_approved') IS DISTINCT FROM 'true'::jsonb
        OR jsonb_typeof(atom->'approval_snapshot'->'reason') IS DISTINCT FROM 'string'
        OR NOT (atom->'approval_snapshot'->>'reason' ~ '[^[:space:]]')
        OR EXISTS (SELECT FROM jsonb_array_elements(
          previous.request_snapshot->'orders'->-1->'approvals') prior
          WHERE (prior->>'actor_id')::uuid = NEW.actor_id)
      ELSE (atom->'approval_snapshot'->'self_approved') = 'true'::jsonb END)"""


CAPTURE = "public.protect_change_implementation_capture()"
OLD_SIGNER = "(a->>'actor_id')::uuid<>(parent.request_snapshot->>'requester_id')::uuid"
NEW_SIGNER = """((a->>'actor_id')::uuid<>(parent.request_snapshot->>'requester_id')::uuid OR (
          (a->'self_approved')='true'::jsonb AND jsonb_typeof(a->'reason')='string'
          AND a->>'reason' ~ '[^[:space:]]'
          AND (SELECT count(*) FROM jsonb_array_elements(o->'approvals') signer
            WHERE signer->>'actor_id'=parent.request_snapshot->>'requester_id')=1))"""


def upgrade():
    ordinary_owner()
    _function(SIGNATURE, OLD, NEW)
    _function(CAPTURE, OLD_SIGNER, NEW_SIGNER)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    _function(CAPTURE, NEW_SIGNER, OLD_SIGNER)
    _function(SIGNATURE, NEW, OLD)
    op.execute("SET LOCAL ROLE NONE")
