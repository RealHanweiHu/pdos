"""D902: a statement marked pdos_cached_generic_plan is planned once per connection.

The setting is changed for that statement only: before and after it the transaction keeps
the server default, and the rows are the same as without the mark.
"""

from sqlalchemy import column, select, text, values
from sqlalchemy.orm import Session
from sqlalchemy.types import Integer


def _rows(session, marked):
    data = values(column("n", Integer), name="numbers").data([(3,), (1,), (2,)])
    query = select(data.c.n).where(data.c.n >= 2).order_by(data.c.n)
    if marked:
        query = query.execution_options(pdos_cached_generic_plan=True)
    return list(session.scalars(query))


def test_marked_statement_uses_a_generic_plan_and_restores_the_mode(engines):
    admin, _app, _auth = engines
    with Session(admin) as session, session.begin():
        before = session.scalar(text("SHOW plan_cache_mode"))
        plain = _rows(session, marked=False)
        for _ in range(3):  # the plan is prepared once and then reused
            assert _rows(session, marked=True) == plain == [2, 3]
        assert session.scalar(text("SHOW plan_cache_mode")) == before
        prepared = session.scalar(
            text(
                "SELECT count(*) FROM pg_prepared_statements "
                "WHERE statement LIKE '%numbers%' AND generic_plans > 0"
            )
        )
        assert prepared == 1
