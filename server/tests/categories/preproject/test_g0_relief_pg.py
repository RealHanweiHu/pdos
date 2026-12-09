"""P251 / D819: G0 dispositions prefilled by the server, the reviewer picks a conflicting
target price on the spot, and the proposal owner adds or reassigns questions directly."""

# ruff: noqa: F811 -- pytest injects the imported real G0 fixture.

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.core.models import Grant, Product
from pdos_next.domain.categories.preproject.models import ProposalDecision, ProposalItemVersion
from tests.categories.preproject.test_g0 import (
    create,
    decide_request,
    payload,
    post,
    read,
    request,
    save,
    submit,
)
from tests.categories.preproject.test_g0 import work as work


def _price(amount):
    return {"amount": amount, "currency": "CNY", "basis": "retail", "includes_tax": True}


def test_read_prefills_each_disposition_and_preview_stays_date_free(work):
    proposal_id, _ = create(work)
    submit(work, proposal_id)
    row = read(work, proposal_id, work.peer).json()
    needed = {item["subject_type"]: item for item in row["maturity"]["required_dispositions"]}
    two_weeks = (date.today() + timedelta(days=14)).isoformat()
    # The question's own date (2026-10-20) is past, so two weeks out; its owner carries over.
    assert needed["question"]["suggested"] == {
        "kind": "task", "owner_id": str(work.human), "due_date": two_weeks}
    # A spec item has no owner of its own: the page fills the project owner.
    assert needed["spec_item"]["suggested"] == {
        "kind": "task", "owner_id": None, "due_date": two_weeks}
    assert row["maturity"]["target_price_choices"] == []
    # One batch: the prefilled values are accepted in a single named decision.
    req = decide_request(work, proposal_id)
    req["payload"]["dispositions"] = [
        {"subject_type": item["subject_type"], "subject_id": item["subject_id"],
         "note": item["title"], **item["suggested"],
         "owner_id": item["suggested"]["owner_id"] or str(work.expert)}
        for item in row["maturity"]["required_dispositions"]
    ]
    checked = post(work, req, actor=work.peer, preview=True)
    assert checked.status_code == 200, checked.text
    # The T2 confirmation is held to this snapshot; a date in it would expire at midnight.
    review = checked.json()["review"]
    assert all("suggested" not in item for item in review["required_dispositions"])
    approved = post(work, checked.json()["command"], actor=work.peer)
    assert approved.status_code == 200, approved.text
    with Session(work.admin) as s:
        decision = s.scalar(
            select(ProposalDecision).where(ProposalDecision.proposal_id == UUID(proposal_id)))
        assert {d["due_date"] for d in decision.dispositions} == {two_weeks}
        assert {d["kind"] for d in decision.dispositions} == {"task"}


def test_reviewer_picks_one_of_conflicting_target_prices(work):
    body = payload(work)
    body["groups"]["items"] += [
        {"kind": "commercial_target", "content": {"target_price": _price("199")}},
        {"kind": "commercial_target", "content": {"target_price": _price("229")}},
    ]
    proposal_id, _ = create(work, body)
    submit(work, proposal_id)
    row = read(work, proposal_id, work.peer).json()
    choices = row["maturity"]["target_price_choices"]
    assert [c["target_price"]["amount"] for c in choices] == ["199", "229"]
    req = decide_request(work, proposal_id)
    refused = post(work, req, actor=work.peer, preview=True)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["reason"] == "target_price_conflicted"
    chosen = choices[1]["item_id"]
    req["payload"]["selected_target_price_item_id"] = chosen
    result, _ = save(work, req, actor=work.peer)
    with Session(work.admin) as s:
        decision = s.scalar(
            select(ProposalDecision).where(ProposalDecision.proposal_id == UUID(proposal_id)))
        assert decision.creation["target_price_item_id"] == chosen
        product = s.get(Product, UUID(result["result"]["product_id"]))
        assert product.target_price == Decimal("229")


def test_choice_is_refused_when_target_prices_agree(work):
    proposal_id, _ = create(work)
    submit(work, proposal_id)
    row = read(work, proposal_id, work.peer).json()
    req = decide_request(work, proposal_id)
    req["payload"]["selected_target_price_item_id"] = row["items"][0]["item_id"]
    refused = post(work, req, actor=work.peer, preview=True)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["reason"] == "target_price_not_conflicted"


def _patch(work, proposal_id, ops, revision):
    return request(work, "proposal.item.patch", {"proposal_id": proposal_id, "ops": ops},
                   revision=revision)


def test_owner_adds_and_reassigns_questions_directly(work):
    proposal_id, _ = create(work)
    row = read(work, proposal_id).json()
    new = {"question": "合成新增：跌落高度", "owner_id": str(work.human),
           "due_date": "2026-12-20", "related_item_ids": [], "status": "open", "answer": None}
    added = post(work, _patch(work, proposal_id, [
        {"kind": "question", "content": new, "source_refs": []}], row["revision"]))
    assert added.status_code == 200, added.text
    answered = post(work, _patch(work, proposal_id, [
        {"kind": "question", "content": {**new, "status": "answered", "answer": "已知"},
         "source_refs": []}], row["revision"]))
    assert answered.status_code in {409, 422}, answered.text
    assert answered.json()["detail"]["reason"] == "new_question_open"
    row = read(work, proposal_id).json()
    question = next(i for i in row["items"]
                    if i["kind"] == "question" and i["content"]["question"] == "噪声条件待确定")
    moved = post(work, _patch(work, proposal_id, [{
        "kind": "question", "item_id": question["item_id"], "base_version": question["version"],
        "content": {**question["content"], "due_date": "2026-12-30"},
        "source_refs": question["source_refs"]}], row["revision"]))
    assert moved.status_code == 200, moved.text
    after = read(work, proposal_id).json()
    same = next(i for i in after["items"] if i["item_id"] == question["item_id"])
    assert same["content"]["due_date"] == "2026-12-30"
    assert same["version"] == question["version"] + 1
    assert sum(i["kind"] == "question" for i in after["items"]) == 2
    with Session(work.admin) as s:
        versions = list(s.scalars(
            select(ProposalItemVersion)
            .where(ProposalItemVersion.item_id == UUID(question["item_id"]))
            .order_by(ProposalItemVersion.version)))
        assert [v.content["due_date"] for v in versions] == ["2026-10-20", "2026-12-30"]


def test_another_writer_still_confirms_question_changes(work):
    proposal_id, _ = create(work)
    submit(work, proposal_id)
    save(work, decide_request(work, proposal_id, "returned"), actor=work.peer)
    with Session(work.admin) as s, s.begin():
        s.scalar(select(Grant).where(
            Grant.principal_id == work.peer, Grant.category_id == work.category)).can_write = True
    row = read(work, proposal_id, work.peer).json()
    question = next(i for i in row["items"] if i["kind"] == "question")
    added = post(work, _patch(work, proposal_id, [
        {"kind": "question", "content": {**question["content"], "question": "合成另一问"},
         "source_refs": []}], row["revision"]), actor=work.peer)
    assert added.status_code == 409, added.text
    assert added.json()["detail"]["reason"] == "question_confirmation_required"
    moved = post(work, _patch(work, proposal_id, [{
        "kind": "question", "item_id": question["item_id"], "base_version": question["version"],
        "content": {**question["content"], "due_date": "2026-12-30"},
        "source_refs": question["source_refs"]}], row["revision"]), actor=work.peer)
    assert moved.status_code == 409, moved.text
    assert moved.json()["detail"]["reason"] == "question_assignment_requires_confirmation"
