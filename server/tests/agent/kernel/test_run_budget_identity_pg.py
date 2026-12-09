"""D383: a budgeted run stays updatable by writers that cannot read budgets."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from tests.agent.kernel.test_cost_budget import wallet
from tests.agent.kernel.test_transactions import run


def _update_as(setup, role, run_id, assignment):
    with Session(setup.admin) as s, s.begin():
        s.execute(text(f"SET LOCAL ROLE {role}"))
        s.execute(
            text("SELECT set_config('pdos.tenant_id', :tenant, true)"),
            {"tenant": str(setup.tenant)},
        )
        return s.execute(
            text(f"UPDATE agent_runs SET {assignment} WHERE tenant_id=:tenant AND id=:id"),
            {"tenant": setup.tenant, "id": run_id},
        ).rowcount


def test_budgeted_run_update_does_not_need_budget_read_but_binding_stays_fixed(setup):
    identity = wallet(setup)
    _store, scope = run(setup, validation_budget_id=identity)
    # The DingTalk maintenance owner has no SELECT on agent_validation_budgets; its
    # lost-run cancel used to fail in this trigger (permission denied).
    assert (
        _update_as(
            setup, "pdos_next_dingtalk_maintenance", scope.run_id, "error_code='CANCELLED_RUN'"
        )
        == 1
    )
    with pytest.raises(DBAPIError, match="Budget binding immutable"):
        _update_as(setup, "pdos_next_owner", scope.run_id, f"validation_budget_id='{uuid4()}'")
