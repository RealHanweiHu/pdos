"""Real CR registration, two ECN signatures, named publication and project readers."""

# ruff: noqa: F811 -- real project/quality/change fixtures
from uuid import UUID, uuid4

import pytest
from quality.execution.fixtures import (  # noqa: F401
    accepted_work,
    launch_work,
    operational_work,
    quality_work,
    ready_work,
    results_work,
)
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pdos_next.domain.categories.products.models import DefinitionRevision
from pdos_next.domain.projects.models import ProjectProductLink
from pdos_next.schemas.change_control.contracts import Ref
from tests.categories.products.test_definition_inherit_pg import inherit
from tests.projects.npi.test_definition_freeze_pg import review_framework  # noqa: F401
from tests.projects.npi.test_frozen_definition_changes_pg import assign_reviewer, review
from tests.projects.test_project_first_plan import accepted, cmd, post

from . import approved_configuration_helpers as helper
from .test_approved_configuration_implementation_chain import (
    record_one,
    run_approved_configuration_implementations,
)
from .test_transactions import current


@pytest.fixture
def known_configuration(setup, review_framework):
    config = helper.initial_configuration(setup)
    with Session(setup.admin) as s:
        base = s.scalars(
            select(ProjectProductLink).where(
                ProjectProductLink.project_id == UUID(config["project"])
            )
        ).one()
        config["frozen"] = str(base.definition_id)
    assign_reviewer(setup, config["project"])
    accepted(setup, review(setup, config["project"], config["frozen"], 1))
    return config


def test_registered_cr_then_scope_specific_approved_ecn(quality_work):
    work = quality_work
    setup, project, frozen = work.setup, work.config["project"], work.config["frozen"]
    base = f"/v1/categories/{setup.category}/products/{setup.product}/projects/{project}"
    pending = {}

    def prepare(work, change_id, basis, until):
        draft = inherit(setup, frozen)
        draft["payload"]["change_request_id"] = change_id
        saved = post(setup, draft)
        assert saved.status_code == 200, saved.text
        bound = saved.json()["subject_id"]
        # Editing can create more than one draft while the CR is being evaluated.
        saved = post(setup, inherit(setup, bound, 2))
        assert saved.status_code == 200, saved.text
        candidate = saved.json()["subject_id"]
        with Session(setup.admin) as s:
            assert s.get(DefinitionRevision, UUID(candidate)).change_request_id == UUID(change_id)
        pending["publish"] = review(setup, project, candidate, 3)
        refused = post(setup, pending["publish"], True)
        assert refused.status_code == 422 and "变更单" in refused.text, refused.text
        gate = setup.client.get(base + "/governance", headers=setup.headers)
        assert gate.status_code == 200, gate.text
        assert gate.json()["specification"]["id"] == frozen
        plan = setup.client.get(base + "/npi", headers=setup.headers)
        assert plan.status_code == 200, plan.text
        assert [
            entry["ref"]["id"]
            for entry in plan.json()["sources"]
            if entry["ref"]["kind"] == "definition"
        ] == [frozen]
        scope, policy, selections = helper.policy_and_items(work, change_id, basis, until)
        original, _ = selections[0]
        ref = Ref(kind="spec", id=UUID(frozen), revision=1)
        selection = original.item.selection.model_copy(
            update={"objects": (ref,), "units": (f"object:{ref.identity}",)}
        )
        intent = original.item.intent.model_copy(
            update={"kind": "new_definition_revision", "basis": (ref,)}
        )
        item = original.item.model_copy(update={"selection": selection, "intent": intent})
        material = original.model_copy(update={"item": item})
        selections[0] = (
            material,
            helper.original(work.quality, material, "Revise the fixed specification"),
        )
        return scope, policy, selections

    def publish(work, change_id, order, items, basis, config_source):
        with helper.session(work, setup) as s:
            grant = text("SELECT definition_change_order(:t,:p,:project,:cr,:base,:revision)")
            scope = dict(
                t=setup.tenant,
                p=setup.product,
                project=project,
                cr=change_id,
                base=frozen,
                revision=1,
            )
            assert str(s.scalar(grant, scope)) == order["id"]
            for mismatch in ({"project": uuid4()}, {"base": uuid4()}, {"revision": 2}):
                assert s.scalar(grant, scope | mismatch) is None
        result, _ = accepted(setup, pending["publish"])
        target = result["subject_id"]
        assert result["result"]["change_control"] == {
            "change_request_id": change_id,
            "order_id": order["id"],
            "definition": {"id": frozen, "revision": 1},
        }
        assert result["result"]["project_definition_link"] == {
            "previous": {"id": frozen, "revision": 1},
            "current": {"id": target, "revision": 3},
        }
        with Session(setup.admin) as s:
            link = s.scalars(
                select(ProjectProductLink).where(ProjectProductLink.project_id == UUID(project))
            ).one()
            assert link.definition_id == UUID(target) and link.definition_revision == 3
            assert s.get(DefinitionRevision, UUID(target)).status == "published"
        index = setup.client.get(
            f"/v1/categories/{setup.category}/products/{setup.product}/definitions",
            headers=setup.headers,
        )
        assert index.status_code == 200, index.text
        published = next(row for row in index.json()["items"] if row["id"] == target)
        assert published["change_publication"]["order_id"] == order["id"]
        # Publication is final even before its implementation is recorded.
        version, _ = current(work, change_id)
        for operation in ("change.order.void", "change.order.reassess", "change.order.rescope"):
            material = dict(
                change_id=change_id,
                expected_change_revision=version["revision"],
                visibility=version["visibility"],
                reason="Reconsider the change",
            )
            if operation == "change.order.rescope":
                item = order["plan"]["items"][0]
                material.update(item_id=item["id"], exclude_units=[item["selection"]["units"][0]])
            refusal = post(setup, cmd(setup, operation, material), True)
            assert refusal.status_code == 409, refusal.text
            assert refusal.json()["detail"]["reason"] == "DEFINITION_ALREADY_PUBLISHED"
        record_one(work, change_id, items[0], basis.actions[0], result, config_source)

    run_approved_configuration_implementations(work, prepare_items=prepare, on_approval=publish)


def test_configured_line_still_requires_registered_change(setup, known_configuration):
    """P280 / D987: once an engineering configuration used the line, D957 applies."""
    command = inherit(setup, known_configuration["frozen"], 1)
    response = post(setup, command)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "MISSING_REQUIRED_EVIDENCE"
    command["payload"]["change_request_id"] = str(uuid4())
    assert post(setup, command).status_code == 403


def configure(setup, definition_id, revision):
    """One shared BOM and engineering configuration on the given frozen definition."""
    source = helper.original(
        setup,
        {"requirement": "Synthetic requirement is unverified", "assembly_bom_line": "motor"},
        "Synthetic motor assembly input",
    )
    common = {
        "visibility": "category",
        "reason": "Explicit shared synthetic configuration",
        "sources": [source.reference],
    }
    bom, _ = accepted(setup, cmd(setup, "engineering.bom.revise", {
        **common, "name": "Synthetic motor BOM",
        "lines": [{"key": "motor", "part": {"name": "Synthetic motor",
                                             "internal_number": f"SYN-{uuid4().hex[:8]}"},
                   "quantity": "2", "unit": "ea", "loss_rate": "0.1", "critical": True}],
    }, str(source.source.id)))
    accepted(setup, cmd(setup, "engineering.configuration.create", {
        **common, "name": "Synthetic engineering configuration",
        "definition_id": str(definition_id), "expected_definition_revision": revision,
        "bom_id": bom["subject_id"], "expected_bom_revision": 1,
    }, str(source.source.id)))


def test_configuration_after_drafting_still_requires_change(setup, review_framework):
    """P280 (agy finding 4.1): a configuration that appears between drafting and
    freezing puts the line under change control; the uncontrolled draft cannot freeze."""
    from g0_fixture import create_g0_project

    project = create_g0_project(setup, visibility="category")
    assign_reviewer(setup, project.project_id)
    free = post(setup, inherit(setup, project.definition_id))
    assert free.status_code == 200, free.text
    frozen = free.json()["subject_id"]
    accepted(setup, review(setup, project.project_id, frozen, 2))
    draft = post(setup, inherit(setup, frozen, 2))
    assert draft.status_code == 200, draft.text
    revised = draft.json()["subject_id"]
    configure(setup, frozen, 2)
    refused = post(setup, review(setup, project.project_id, revised, 3))
    assert refused.status_code == 422, refused.text
    with Session(setup.admin) as s:
        assert s.get(DefinitionRevision, UUID(revised)).status == "draft"
    # A new intent (not a replay of the earlier draft) is now refused without a change.
    command = inherit(setup, revised, 3)
    again = post(setup, command)
    assert again.status_code == 422, again.text
    assert again.json()["code"] == "MISSING_REQUIRED_EVIDENCE"


def test_change_control_check_fails_closed_outside_the_caller_scope(setup):
    """P280 (agy finding 1): the definer check reveals nothing across tenants."""
    from pdos_next.core.database import tenant_session

    sql = text("SELECT definition_change_controlled(:t,:p,NULL)")
    with tenant_session(setup.engine, setup.tenant, actor_id=setup.human,
                        category_id=setup.category) as s:
        assert s.scalar(sql, {"t": uuid4(), "p": setup.product}) is True
        assert s.scalar(sql, {"t": setup.tenant, "p": uuid4()}) is True
        assert s.scalar(sql, {"t": setup.tenant, "p": setup.product}) is False
