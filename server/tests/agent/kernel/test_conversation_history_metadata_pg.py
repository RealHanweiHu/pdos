"""Conversation history metadata over every recorded kind runs on real PostgreSQL.

Found by the 12-17 Qwen business simulation: a column key that is a ``quoted_name``
(``builds.status``) became an untyped parameter inside ``jsonb_build_object``, and every run
whose history held a build failed in prepare_context ("could not determine data type of
parameter"). PostgreSQL types every parameter while parsing, so unknown ids are enough.
"""

from uuid import uuid4

from sqlalchemy.orm import Session

from pdos_next.agent.session.conversation_acl import COMPUTED, TABLES
from pdos_next.agent.session.conversation_permissions import metadata


def test_history_metadata_for_every_kind_parses_and_types_every_parameter(setup):
    dependencies = [{"kind": kind, "id": str(uuid4())}
                    for kind in sorted(TABLES) if kind not in COMPUTED]
    assert any(item["kind"] == "build" for item in dependencies)
    with Session(setup.admin) as session:
        assert metadata(session, dependencies) == {}
