"""Every kind of history dependency must compile to a query PostgreSQL can type."""

import re
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from pdos_next.agent.session import conversation_permissions
from pdos_next.agent.session.conversation_acl import COMPUTED, TABLES


class Recorder:
    def execute(self, statement):
        self.sql = str(statement.compile(dialect=postgresql.psycopg.dialect()))
        return self

    def mappings(self):
        return self

    def all(self):
        return []


@pytest.mark.parametrize("kind", sorted(set(TABLES) - set(COMPUTED)))
def test_every_literal_in_the_metadata_query_is_typed(kind):
    session = Recorder()
    conversation_permissions.metadata(session, [{"kind": kind, "id": str(uuid4())}])
    values = session.sql.split(" \nFROM ", 1)[0]
    assert values.startswith("SELECT /* conversation_history_metadata */")
    # One untyped parameter inside jsonb_build_object fails the whole run at its start.
    assert re.findall(r"%\((\w+)\)s(?!::)", values) == []
