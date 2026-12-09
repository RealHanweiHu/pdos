"""D383: check a run's budget identity when it is bound, not on every later update.

`kernel_cost_identity` (s0_0707) is an invoker trigger on `agent_runs` that read
`agent_validation_budgets` on every INSERT and UPDATE. The budget binding is immutable,
so on an UPDATE that keeps tenant, requester and budget the lookup proves nothing new,
and it made the trigger fail for any writer without SELECT on the budgets table.
`dingtalk_cancel_lost_run` (owner `pdos_next_dingtalk_maintenance`) is such a writer:
cancelling a lost DingTalk run that carried a validation budget raised
`permission denied for table agent_validation_budgets`.

The rule is unchanged: the binding still cannot change, and a run is still checked
against an existing budget of its own requester whenever the binding is set or its
tenant or requester change. No grant is widened.
"""

# ruff: noqa: E501 -- preserve reviewed SQL literals

from alembic import op

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0985"
down_revision = "s0_0984"
branch_labels = depends_on = None

_PREVIOUS = """CREATE OR REPLACE FUNCTION kernel_cost_identity() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        IF TG_OP='UPDATE' AND (NEW.validation_budget_id IS DISTINCT FROM OLD.validation_budget_id)
          THEN RAISE EXCEPTION 'Budget binding immutable'; END IF;
        IF NEW.validation_budget_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM agent_validation_budgets b
          WHERE b.tenant_id=NEW.tenant_id AND b.id=NEW.validation_budget_id
          AND b.requester_id=NEW.requester_id)
          THEN RAISE EXCEPTION 'Budget identity invalid'; END IF;
        RETURN NEW;
      END $$"""

_CURRENT = """CREATE OR REPLACE FUNCTION kernel_cost_identity() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        IF TG_OP='UPDATE' AND (NEW.validation_budget_id IS DISTINCT FROM OLD.validation_budget_id)
          THEN RAISE EXCEPTION 'Budget binding immutable'; END IF;
        IF TG_OP='UPDATE' AND NEW.tenant_id=OLD.tenant_id
          AND NEW.requester_id IS NOT DISTINCT FROM OLD.requester_id
          THEN RETURN NEW; END IF;
        IF NEW.validation_budget_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM agent_validation_budgets b
          WHERE b.tenant_id=NEW.tenant_id AND b.id=NEW.validation_budget_id
          AND b.requester_id=NEW.requester_id)
          THEN RAISE EXCEPTION 'Budget identity invalid'; END IF;
        RETURN NEW;
      END $$"""


def upgrade():
    ordinary_owner()
    op.execute(_CURRENT)
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute(_PREVIOUS)
    op.execute("SET LOCAL ROLE NONE")
