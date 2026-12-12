"""Knowledge pages verify each visible version and its own source under the ordinary reader."""

# ruff: noqa: F811 -- register the actual fixture dependencies.
from uuid import UUID

from builds.test_builds import configuration, definition, project  # noqa: F401 -- pytest fixtures
from sqlalchemy import event, update
from sqlalchemy.orm import Session

from pdos_next.core.models import Artifact, RunRevertedRecord
from tests.knowledge.pg.test_publication import (
    CANDIDATE_OP,
    RULE_OP,
    authorize,
    candidate_payload,
    command,
    endpoint,
    knowledge_work,  # noqa: F401
    prepare,
    register,
    rule_payload,
    send,
)


def publish_pair(work, number):
    source = register(work, f"Source {number}", f"Fixed content {number}", category_only=True)
    value = prepare(
        work,
        command(work, CANDIDATE_OP, candidate_payload(work, sources=[source]), category_only=True),
    )
    result = send(work, value)
    assert result.status_code == 200, result.text
    candidate = result.json()["result"]["candidate_id"]
    value = prepare(
        work,
        command(
            work, RULE_OP, rule_payload(work, {"id": candidate, "revision": 1}, sources=[source])
        ),
    )
    preview = send(work, value, preview=True)
    assert preview.status_code == 200, preview.text
    published = send(work, preview.json()["command"])
    assert published.status_code == 200, published.text
    return candidate, published.json()["result"]["rule_id"], source["id"]


def test_model_knowledge_checks_distinct_receipts_and_sources_in_one_page_batch(
    knowledge_work, record_property
):
    work = knowledge_work
    authorize(work)
    pairs = [publish_pair(work, 1)]
    statements = []

    def observe(_conn, _cursor, sql, *_args):
        statements.append(sql)

    def measure():
        statements.clear()
        response = work.setup.client.get(endpoint(work), headers=work.setup.headers)
        assert response.status_code == 200, response.text
        page = response.json()
        assert {r["id"] for r in page["candidates"]} == {c for c, _, _ in pairs}
        assert {r["id"] for r in page["rules"]} == {r for _, r, _ in pairs}
        assert all(r["usability"]["state"] == "current" and r["can_revise"] for r in page["rules"])
        return len(statements)

    event.listen(work.setup.engine, "before_cursor_execute", observe)
    try:
        first = measure()
        pairs.extend(publish_pair(work, n) for n in (2, 3))
        expanded = measure()
        record_property("sql_one_pair", first)
        record_property("sql_three_pairs", expanded)
        assert expanded == first
    finally:
        event.remove(work.setup.engine, "before_cursor_execute", observe)

    # Match the publication suite's isolated source-withdrawal fixture. A bad source
    # in a batch must not hide neighboring rules or grant use of withdrawn evidence.
    _, affected, original = pairs[1]
    with Session(work.setup.admin) as session, session.begin():
        session.execute(
            update(Artifact)
            .where(
                Artifact.tenant_id == work.setup.tenant,
                Artifact.id == UUID(original),
            )
            .values(status="withdrawn")
        )
    response = work.setup.client.get(endpoint(work), headers=work.setup.headers)
    assert response.status_code == 200, response.text
    assert {r["id"]: r["usability"]["state"] for r in response.json()["rules"]} == {
        r: "needs_recheck" if r == affected else "current" for _, r, _ in pairs
    }


def test_knowledge_workspace_hides_only_the_receipt_with_a_retained_p271_tombstone(knowledge_work):
    """Seed retained registry state for this read. Current skills do not issue this old AI write."""
    from tests.agent.kernel.test_public_run_revert import preview
    from tests.agent.kernel.test_transactions import run

    work = knowledge_work
    setup = work.setup
    receipts = []
    for title in ("Retracted candidate", "Retained candidate"):
        candidate = prepare(
            work,
            command(work, CANDIDATE_OP, candidate_payload(work, title=title), category_only=True),
        )
        response = send(work, candidate)
        assert response.status_code == 200, response.text
        receipts.append(response.json())

    def listed():
        response = setup.client.get(endpoint(work), headers=setup.headers)
        assert response.status_code == 200, response.text
        return {r["id"] for r in response.json()["candidates"]}

    first, second = receipts
    assert listed() == {first["subject_id"], second["subject_id"]}
    _, scope = run(setup)
    consent = preview(setup, scope)
    assert consent.status_code == 200, consent.text
    receipt = send(work, consent.json()["command"])
    assert receipt.status_code == 200, receipt.text
    with Session(setup.admin) as session, session.begin():
        session.add(
            RunRevertedRecord(
                tenant_id=setup.tenant,
                category_id=setup.category,
                product_id=None,
                run_id=scope.run_id,
                revert_receipt_id=UUID(receipt.json()["id"]),
                original_receipt_id=UUID(first["id"]),
                operation=CANDIDATE_OP,
                subject_type=first["subject_type"],
                subject_id=UUID(first["subject_id"]),
                subject_revision=first["subject_revision"],
                reverted_by=setup.human,
            )
        )
    assert listed() == {second["subject_id"]}
