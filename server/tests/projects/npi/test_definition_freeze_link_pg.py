"""G0 → v2 specification review and named freeze → current and historical Builds."""

# ruff: noqa: F811 -- pytest supplies fixtures imported for this module.

from uuid import UUID

import pytest
from builds.test_builds import build_command, configuration, listed  # noqa: F401
from g0_fixture import create_g0_project
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pdos_next.core.database import tenant_session
from pdos_next.core.models import Receipt
from pdos_next.domain.categories.products import freeze
from pdos_next.domain.categories.products.models import DefinitionRevision
from pdos_next.domain.my_work.notifications.models import Notification
from pdos_next.domain.projects.models import ProjectProductLink
from pdos_next.errors import DomainError
from tests.categories.products.test_definition_inherit_pg import inherit
from tests.categories.products.test_definition_item_commands_pg import patch, upsert
from tests.projects.npi.test_definition_freeze_pg import review_framework  # noqa: F401
from tests.projects.test_project_first_plan import accepted, cmd, post, project  # noqa: F401
from tests.team_fixture import _change


@pytest.fixture
def definition(setup, review_framework):
    setup.g0 = create_g0_project(setup, visibility="category")
    source = post(
        setup,
        cmd(
            setup,
            "evidence.artifact.register",
            {
                "title": "Synthetic project input",
                "content": "Synthetic requirement is unverified",
                "source_label": "Synthetic fixture",
                "visibility": "category",
            },
        ),
    )
    assert source.status_code == 200, source.text
    return source.json()["subject_id"], setup.g0.definition_id


@pytest.mark.parametrize("writer_reviews", [True, False], ids=["sole-writer", "independent"])
def test_revision_two_freeze_and_build(setup, configuration, writer_reviews, monkeypatch):
    old = configuration
    pid = old["project"]
    route = f"/v1/categories/{setup.category}/commands"
    spec = f"/v1/categories/{setup.category}/products/{setup.product}/projects/{pid}/specification"
    engineer = setup.peer
    reviewer_headers = {"Authorization": f"Bearer {setup.tokens[engineer]}"}
    writer = engineer if writer_reviews else setup.human
    reason = "I checked the measured pressure against the fixed test conditions."
    _change(
        setup,
        pid,
        {
            "action": "set_roles",
            "principal_id": str(engineer),
            "roles": [{"key": "test_engineering"}],
        },
    )
    prior_build, _ = accepted(setup, build_command(setup, old))
    stale_request = build_command(setup, old, name="New build with stale v1")
    stale_preview = post(setup, stale_request, True)
    assert stale_preview.status_code == 200, stale_preview.text
    draft = post(setup, inherit(setup, old["definition"]))
    assert draft.status_code == 200, draft.text
    new_id = draft.json()["subject_id"]
    assert draft.json()["subject_revision"] == 2
    item = upsert(
        availability="known",
        item_status="confirmed",
        value="15",
        unit="PSI",
        condition_note="room temperature",
    )
    item["source_refs"] = [
        {
            "type": "human",
            "id": str(writer),
            "version": 1,
            "statement": "Measured at room temperature.",
        }
    ]
    edited = setup.client.post(
        route,
        json=patch(setup, new_id, item),
        headers={"Authorization": f"Bearer {setup.tokens[writer]}"},
    )
    assert edited.status_code == 200, edited.text
    declaration = {
        "project_id": pid,
        "definition_id": new_id,
        "expected_definition_revision": 2,
        "expected_review_revision": 0,
        "reason": reason,
    }
    review = cmd(
        setup,
        freeze.REVIEW,
        {**declaration, "role_key": "test_engineering", "decision": "accepted"},
    )
    if writer_reviews:
        blank = {**review, "payload": {**review["payload"], "reason": "   "}}
        assert (
            setup.client.post(route + "/preview", json=blank, headers=reviewer_headers).status_code
            == 422
        )
    prepared = setup.client.post(route + "/preview", json=review, headers=reviewer_headers)
    assert prepared.status_code == 200, prepared.text
    saved = setup.client.post(route, json=prepared.json()["command"], headers=reviewer_headers)
    assert saved.status_code == 200, saved.text
    owner_view = setup.client.get(spec, headers=setup.headers).json()
    assert owner_view["can_publish"]
    checked = owner_view["checks"][0]["review"]
    assert checked["actor_id"] == str(engineer) and checked["declaration"]["reason"] == reason
    if writer_reviews:
        assert checked["self_reviewed"] is True
        with Session(setup.admin) as s:
            notice = s.scalars(
                select(Notification).where(
                    Notification.project_id == UUID(pid),
                    Notification.reason == "definition.self_reviewed",
                )
            ).one()
            assert notice.recipient_id == setup.human
        # Recheck the exception if the team gains a second reviewer before the owner signs.
        _change(
            setup,
            pid,
            {
                "action": "set_roles",
                "principal_id": str(setup.human),
                "roles": [{"key": "test_engineering"}],
            },
        )
        assert not setup.client.get(spec, headers=setup.headers).json()["can_publish"]
        _change(setup, pid, {"action": "set_roles", "principal_id": str(setup.human), "roles": []})
    # Even the ordinary schema owner cannot move this link without the named publication.
    with (
        pytest.raises(IntegrityError, match="same-transaction named publication"),
        tenant_session(
            setup.admin, setup.tenant, actor_id=setup.human, category_id=setup.category
        ) as s,
    ):
        s.execute(text("SET LOCAL ROLE pdos_next_owner"))
        s.execute(
            text(
                "UPDATE project_product_links SET definition_id=:target,definition_revision=2 "
                "WHERE project_id=:project"
            ),
            {"target": new_id, "project": pid},
        )

    publish = cmd(
        setup,
        freeze.PUBLISH,
        {**declaration, "expected_review_revision": 1, "reason": "Freeze the reviewed v2."},
    )
    preview = post(setup, publish, True)
    assert preview.status_code == 200, preview.text
    signed = preview.json()["command"]
    if writer_reviews:
        finalize = freeze.finalize_receipt

        def interrupt(*args):
            finalize(*args)
            raise DomainError("INTEGRATION_REQUIRED", "Synthetic publication interruption", 503)

        with monkeypatch.context() as patches:
            patches.setattr(freeze, "finalize_receipt", interrupt)
            assert post(setup, signed).status_code == 503
        with Session(setup.admin) as s:
            link = s.scalars(
                select(ProjectProductLink).where(ProjectProductLink.project_id == UUID(pid))
            ).one()
            assert (str(link.definition_id), link.definition_revision) == (old["definition"], 1)
            assert s.get(DefinitionRevision, UUID(new_id)).status == "draft"
            assert not s.scalars(
                select(Receipt).where(Receipt.command_id == UUID(signed["command_id"]))
            ).first()
    result = post(setup, signed)
    assert result.status_code == 200, result.text
    frozen = result.json()
    assert post(setup, signed).json()["id"] == frozen["id"]
    with Session(setup.admin) as s:
        link = s.scalars(
            select(ProjectProductLink).where(ProjectProductLink.project_id == UUID(pid))
        ).one()
        assert (str(link.definition_id), link.definition_revision) == (new_id, 2)
    assert frozen["result"]["project_definition_link"] == {
        "previous": {"id": old["definition"], "revision": 1},
        "current": {"id": new_id, "revision": 2},
    }
    assert checked["self_reviewed"] is writer_reviews
    for denied in (post(setup, stale_request, True), post(setup, stale_preview.json()["command"])):
        assert denied.status_code == 409, denied.text
        assert denied.json()["detail"]["reason"] == "CONFIGURATION_MISMATCH"
    engineering, _ = accepted(
        setup,
        cmd(
            setup,
            "engineering.configuration.create",
            {
                **old["engineering_payload"],
                "definition_id": new_id,
                "expected_definition_revision": 2,
                "name": "Configuration for the frozen revision",
            },
            old["source"],
        ),
    )
    process, _ = accepted(
        setup,
        cmd(
            setup,
            "npi.process.revise",
            {
                **old["process_payload"],
                "engineering_configuration_id": engineering["subject_id"],
                "name": "Process for the frozen revision",
            },
            old["source"],
        ),
    )
    build, _ = accepted(
        setup, build_command(setup, {**old, "engineering": engineering, "process": process})
    )
    definitions = {
        row["id"]: row["engineering_configuration"]["definition_id"]
        for row in listed(setup)["items"]
    }
    assert definitions == {
        prior_build["subject_id"]: old["definition"],
        build["subject_id"]: new_id,
    }
