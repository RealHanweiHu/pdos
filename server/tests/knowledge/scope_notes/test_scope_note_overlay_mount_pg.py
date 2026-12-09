"""D912: mount_context injects a verified category scope note into 小Pai's overlay context.

Before the fix the read raised AttributeError (``ScopeNote.current_revision`` does not exist),
so ``prepare_context`` failed once D893 stopped swallowing non-database errors.
"""

from pdos_next.agent.domain_bindings.category_overlays import (
    CategoryOverlay,
    CategoryOverlayCatalog,
    compute_overlay_digest,
)
from pdos_next.core.database import tenant_session
from tests.knowledge.scope_notes.support import save


def test_mount_context_injects_the_verified_category_note(setup, tmp_path):
    one = [{"source_type": "business_object", "source_kind": "product",
            "source_id": str(setup.product), "quote": "目标价含税"}]
    verified = save(setup, "目标价按含税口径", epistemic="verified", evidence=one)
    save(setup, "外箱唛头只印英文")  # stated, not verified: stays out
    overlay = CategoryOverlay(category_id=str(setup.category), skill_key="quote_review",
                              version="1", checklist=("核对报价口径",))
    catalog = CategoryOverlayCatalog(tmp_path, overlays=(overlay,))

    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, requester_id=setup.human,
        category_id=setup.category, read_snapshot=True,
    ) as session:
        context, digests = catalog.mount_context(
            setup.category, ("quote_review",), session=session, tenant_id=setup.tenant,
        )

    assert context is not None and context["instruction"] is False
    [entry] = context["overlays"]
    assert entry["verified_scope_notes"] == [{
        "note_id": verified["subject_id"], "statement": "目标价按含税口径",
        "revision": 1, "verified": True,
    }]
    # The injected note changes this pair's digest, and only through the dynamic context.
    assert digests["quote_review"] == entry["overlay_digest"]
    assert entry["overlay_digest"] != compute_overlay_digest(overlay)
