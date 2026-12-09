"""D912: a verified category scope note reaches 小Pai's category overlay context.

The overlay read used to name columns the scope-note model does not have; a broad except hid
the error, so no note was ever injected. It now uses the domain's own read of the category's
notes and keeps the active, verified ones.
"""

from pdos_next.agent.domain_bindings.category_overlays import (
    _fetch_verified_category_scope_notes,
)
from pdos_next.core.database import tenant_session
from tests.knowledge.scope_notes.support import save


def test_only_active_verified_category_notes_reach_the_overlay(setup):
    one = [{"source_type": "business_object", "source_kind": "product",
            "source_id": str(setup.product), "quote": "目标价含税"}]
    verified = save(setup, "目标价按含税口径", epistemic="verified", evidence=one)
    save(setup, "外箱唛头只印英文")  # stated, not verified: stays out
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, requester_id=setup.human,
        category_id=setup.category, read_snapshot=True,
    ) as session:
        notes = _fetch_verified_category_scope_notes(session, setup.tenant, setup.category)
    assert [(note["note_id"], note["statement"]) for note in notes] == [
        (verified["subject_id"], "目标价按含税口径")
    ]
    assert notes[0]["verified"] is True and notes[0]["revision"] == 1
