"""The shared SQL statement must still reauthorize each principal and transaction."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.enterprise_search.assistant_sources import current
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Grant, now
from tests.agent.enterprise_search.test_retrieval_pg import index, query, register, session_for


def test_cached_statement_never_reuses_source_rows_or_requester_authority(setup):
    private = register(setup, "缓存复核本人私有", "ambermarker commonmarker", visibility="private")
    shared = register(setup, "缓存复核共享", "birchmarker commonmarker")
    for identity in (private, shared):
        index(setup, identity)
    # Interleave different binds on the same keyword statement. The actor,
    # keyword, page size and date must all be evaluated on this request.
    def keyword(terms, **options):
        return query(setup, terms, source_types=["artifact"], personal=True, **options)

    assert [row["source_id"] for row in keyword("ambermarker")["items"]] == [str(private)]
    assert keyword("ambermarker", actor=setup.peer)["items"] == []
    assert [row["source_id"] for row in keyword("birchmarker")["items"]] == [str(shared)]
    assert keyword("commonmarker", limit=1)["truncated"]
    assert keyword("commonmarker", limit=2)["returned"] == 2
    assert keyword("commonmarker", after="2000-01-01T00:00:00Z")["returned"] == 2
    assert keyword("commonmarker", after="2100-01-01T00:00:00Z")["returned"] == 0
    selected = {
        str(identity): query(setup, str(identity), source_types=["artifact"])["items"][0]
        for identity in (private, shared)
    }

    def check(actor, visible):
        with session_for(setup, actor=actor, personal=True) as session:
            actual, missing = current(session, selected, with_body=True)
        assert set(actual) == {str(value) for value in visible}
        assert set(missing) == set(selected) - set(actual)
        assert all(row["body"] for row in actual.values())

    check(setup.human, (private, shared))
    check(setup.peer, (shared,))
    check(setup.human, (private, shared))
    with Session(setup.admin) as session, session.begin():
        membership = session.scalar(select(Grant).where(
            Grant.tenant_id == setup.tenant, Grant.principal_id == setup.peer,
            Grant.category_id == setup.category,
        ))
        membership.expires_at = now() - timedelta(seconds=1)
    check(setup.peer, ())
    check(setup.human, (private, shared))
    with tenant_session(
        setup.engine, setup.other_tenant, actor_id=setup.other_human,
        requester_id=setup.other_human, category_id=None, read_snapshot=True,
    ) as session:
        actual, missing = current(session, selected, with_body=True)
    assert not actual and set(missing) == set(selected)


def test_issued_mixed_page_rechecks_bound_identity_and_fixed_hash(setup):
    from sqlalchemy import text

    from pdos_next.agent.enterprise_search.query import SearchInput, search
    from tests.agent.enterprise_search.test_knowledge_retrieval_authority_pg import (
        indexed_knowledge,
        reference,
    )

    private = register(setup, "私有资料", "漏气处理。", visibility="private")
    index(setup, private)
    shared = register(setup, "共享依据", "漏气处理。")
    indexed_knowledge(setup, reference(shared))
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category,
        read_snapshot=True,
    ) as session:
        def page():
            hits = search(session, setup.ctx, SearchInput(
                query="漏气", source_types=["artifact", "knowledge"],
            ))["items"]
            assert {hit["source_type"] for hit in hits} == {"artifact", "knowledge"}
            return {hit["source_id"]: hit for hit in hits}

        selected = page()
        selected[str(private)] = {**selected[str(private)], "content_hash": "0" * 64}
        actual, missing = current(session, selected)
        assert str(private) not in actual and missing[str(private)] == "source_changed"

        selected = page()
        session.execute(text(
            "SELECT set_config('pdos.actor_id',:peer,true),"
            "set_config('pdos.requester_id',:peer,true)"
        ), {"peer": str(setup.peer)})
        actual, missing = current(session, selected)
        assert str(private) not in actual and missing[str(private)] == "source_unavailable"


def test_staged_read_detects_grant_expiry_inside_a_repeatable_read(setup):
    import pytest
    from sqlalchemy import func, text

    from pdos_next.agent.enterprise_search.family_reads import coherent_read
    from pdos_next.errors import DomainError

    with Session(setup.admin) as admin, admin.begin():
        grant = admin.scalars(select(Grant).where(
            Grant.tenant_id == setup.tenant, Grant.category_id == setup.category,
            Grant.principal_id == setup.human,
        )).one()
        grant.expires_at = admin.scalar(select(func.clock_timestamp())) + timedelta(seconds=2)
        deadline = grant.expires_at

    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category,
        read_snapshot=True,
    ) as session:
        with pytest.raises(DomainError) as error, coherent_read(session) as stamp:
            assert stamp.expires_at == deadline
            session.execute(text("SELECT pg_sleep_until(:deadline)"), {"deadline": deadline})
        assert error.value.code == "SOURCE_STALE"
