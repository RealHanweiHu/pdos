"""P198 on PostgreSQL: a mapped spec item is completed from its version on both paths."""
# ruff: noqa: F811 -- pytest injects the shared fixtures

from uuid import uuid4

import pytest
from sqlalchemy import select

from pdos_next.agent.kernel.bindings import SkillBinding, WriteSource, execution_key
from pdos_next.agent.session.model_binding import ModelBinding
from pdos_next.agent.session.models import AgentEvent, AgentToolCall
from pdos_next.domain.categories.preproject.models import ProposalItemVersion
from pdos_next.errors import DomainError
from tests.agent.kernel.test_extract_dispatch_pg import extract as dispatch_extract
from tests.agent.kernel.test_extract_dispatch_pg import fixture as dispatch_fixture
from tests.agent.kernel.test_extract_dispatch_pg import quote_row
from tests.agent.kernel.test_gateway import configured_route
from tests.categories.preproject.test_g0 import request, save
from tests.categories.preproject.test_g0 import work as work
from tests.categories.preproject.test_material_commands_pg import parameter
from tests.originals.test_original_security import security_work as security_work


def published(work, **changes):
    receipt, _ = save(work, request(work, "category.parameter.publish", parameter(
        **{"key": "noise-level", "name": "充气噪音", "unit": "dB(A)", **changes},
    )))
    return receipt["result"]["parameter_id"]


def prepared_run(work, security_work):
    owner, scope, host, client, calls, source, version_id, _, args = dispatch_fixture(
        work, security_work, rows_factory=quote_row, active_prompt=True
    )
    route = configured_route()
    owner.commands.route = lambda *_: route
    owner.route = owner.commands.route
    dispatch_extract(host, scope, source, args)
    with owner.store.transaction(scope) as (session, _):
        event = session.scalar(select(AgentEvent).where(
            AgentEvent.run_id == scope.run_id, AgentEvent.body["key"].astext == "rfq_extraction",
        ))
        event_id = event.id
        binding = dict(session.get(AgentToolCall, source.model_call_id).execution_binding)
    return owner, scope, event_id, binding


def patch_call(owner, scope, binding, arguments, event_id):
    skill = owner.catalog._skills["rfq_extraction"]
    skill_binding = SkillBinding(
        key=skill.key, version=skill.version, digest=skill.digest, load_event_id=event_id
    )
    binding = ModelBinding.model_validate(binding).model_copy(
        update={"loaded_skills": (skill_binding,)}
    ).model_dump(mode="json")
    identity, _ = owner.store.claim(
        scope, "patch-model:" + str(uuid4()), "model", {"fixture": True},
        execution_binding=binding,
    )
    owner.store.settle(scope, identity, result={
        "calls": [{"name": "proposal.item.patch", "arguments": arguments}],
    })
    return identity, WriteSource(skill=skill_binding, model_call_id=identity, response_index=0)


def arguments(scope, parameter_id, **content):
    return {"proposal_id": str(scope.proposal_id), "ops": [{
        "op": "upsert", "kind": "spec",
        "content": {"parameter_id": parameter_id, "parameter_version": 1, "upper": 75,
                    "availability": "known", "item_status": "ai_draft", **content},
    }]}


def execute(owner, scope, binding, event_id, args):
    model_id, source = patch_call(owner, scope, binding, args, event_id)
    return owner.commands.execute(
        scope, "proposal.item.patch", args, execution_key(scope.run_id, model_id, 0),
        source=source,
    )


def test_a_spec_item_naming_only_its_parameter_is_saved_complete(work, security_work):
    parameter_id = published(work)
    owner, scope, event_id, binding = prepared_run(work, security_work)
    saved = execute(owner, scope, binding, event_id,
                    arguments(scope, parameter_id, reason="AI 建议目标"))
    assert saved["operation"] == "proposal.item.patch", saved
    with owner.store.transaction(scope) as (session, _):
        version = session.scalar(select(ProposalItemVersion).where(
            ProposalItemVersion.run_id == scope.run_id, ProposalItemVersion.kind == "spec",
        ))
        content = version.content
    assert (content["key"], content["parameter"], content["value_type"], content["unit"]) == (
        "noise-level", "充气噪音", "number", "dB(A)",
    )
    assert content["parameter_id"] == parameter_id and content["upper"] == "75"


def test_the_candidate_carries_the_completed_item(work, security_work):
    parameter_id = published(work)
    owner, scope, event_id, binding = prepared_run(work, security_work)
    args = arguments(scope, parameter_id)
    model_id, _ = patch_call(owner, scope, binding, args, event_id)
    prepared = owner.prepare_candidate(
        scope, owner.registry.get("proposal.item.patch"), args,
        execution_key(scope.run_id, model_id, 0),
    )
    [op] = prepared["command"]["payload"]["ops"]
    assert (op["content"]["key"], op["content"]["unit"]) == ("noise-level", "dB(A)")


def test_a_unit_that_disagrees_is_refused_before_writing(work, security_work):
    parameter_id = published(work)
    owner, scope, event_id, binding = prepared_run(work, security_work)
    with pytest.raises(DomainError) as raised:
        execute(owner, scope, binding, event_id, arguments(scope, parameter_id, unit="dB"))
    assert raised.value.detail["reason"] == "spec_parameter_mismatch"
    with owner.store.transaction(scope) as (session, _):
        assert session.scalar(select(ProposalItemVersion).where(
            ProposalItemVersion.run_id == scope.run_id)) is None


def test_a_parameter_outside_the_category_says_which_field_to_use(work, security_work):
    owner, scope, event_id, binding = prepared_run(work, security_work)
    with pytest.raises(DomainError) as raised:
        execute(owner, scope, binding, event_id, arguments(scope, str(uuid4())))
    assert raised.value.detail["reason"] == "parameter_unreadable"


pytestmark = pytest.mark.usefixtures("isolated_profiles")
