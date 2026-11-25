"""P190 on PostgreSQL: a spec op naming a verified row is filled on both write paths."""
# ruff: noqa: F811 -- pytest injects the shared fixtures

from uuid import UUID, uuid4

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
from tests.agent.kernel.test_m3_original_binding_pg import QUOTE
from tests.categories.preproject.test_g0 import request, save
from tests.categories.preproject.test_g0 import work as work
from tests.categories.preproject.test_material_commands_pg import parameter
from tests.originals.test_original_security import security_work as security_work

SPEC = {"key": "noise", "parameter": "噪声", "value_type": "number", "upper": "75",
        "unit": "dB(A)", "modality": "must", "availability": "known"}


def spec_row(artifact_id, text):
    return {"artifact_version_id": artifact_id, "locator": "line:1", "quote": text,
            "kind": "spec", "statement": "噪声不超过 75 dB(A)", "missing": ["判据未给出"],
            "spec": dict(SPEC)}


def published(work, **changes):
    receipt, _ = save(work, request(work, "category.parameter.publish", parameter(
        **{"key": "noise-level", "name": "充气噪音", "unit": "dB(A)", **changes},
    )))
    return receipt["result"]["parameter_id"]


def prepared_run(work, security_work, rows_factory=spec_row):
    owner, scope, host, client, calls, source, version_id, _, args = dispatch_fixture(
        work, security_work, rows_factory=rows_factory, active_prompt=True
    )
    route = configured_route()
    owner.commands.route = lambda *_: route
    owner.route = owner.commands.route
    result = dispatch_extract(host, scope, source, args)
    assert result["rows"], result
    with owner.store.transaction(scope) as (session, _):
        event = session.scalar(select(AgentEvent).where(
            AgentEvent.run_id == scope.run_id, AgentEvent.body["key"].astext == "rfq_extraction",
        ))
        event_id = event.id
        binding = dict(session.get(AgentToolCall, source.model_call_id).execution_binding)
    return owner, scope, version_id, result["execution_ref"]["call_id"], event_id, binding


def patch_call(owner, scope, binding, arguments, event_id):
    skill = owner.catalog._skills["rfq_extraction"]
    binding = ModelBinding.model_validate(binding).model_copy(update={"loaded_skills": (
        SkillBinding(key=skill.key, version=skill.version, digest=skill.digest,
                     load_event_id=event_id),
    )}).model_dump(mode="json")
    identity, _ = owner.store.claim(
        scope, "patch-model:" + str(uuid4()), "model", {"fixture": True},
        execution_binding=binding,
    )
    owner.store.settle(scope, identity, result={
        "calls": [{"name": "proposal.item.patch", "arguments": arguments}],
    })
    skill_binding = SkillBinding(
        key=skill.key, version=skill.version, digest=skill.digest, load_event_id=event_id
    )
    return identity, WriteSource(skill=skill_binding, model_call_id=identity, response_index=0)


def arguments(scope, call_id, **content):
    return {"proposal_id": str(scope.proposal_id), "ops": [{
        "op": "upsert", "kind": "spec",
        "extraction_ref": {"call_id": str(call_id), "row_index": 0},
        "content": content,
    }]}


def test_a_spec_op_naming_its_row_is_saved_with_the_rows_content(work, security_work):
    parameter_id = published(work)
    owner, scope, version_id, call_id, event_id, binding = prepared_run(work, security_work)
    args = arguments(scope, call_id, parameter_id=parameter_id, parameter_version=1,
                     reason="缺测点与判据")
    model_id, source = patch_call(owner, scope, binding, args, event_id)
    saved = owner.commands.execute(
        scope, "proposal.item.patch", args, execution_key(scope.run_id, model_id, 0),
        source=source,
    )
    assert saved["operation"] == "proposal.item.patch" and saved["id"], saved
    with owner.store.transaction(scope) as (session, _):
        version = session.scalar(select(ProposalItemVersion).where(
            ProposalItemVersion.run_id == scope.run_id, ProposalItemVersion.kind == "spec",
        ))
        content, refs = version.content, version.source_refs
    assert (content["key"], content["parameter"], content["parameter_id"]) == (
        "noise-level", "充气噪音", parameter_id,
    )
    assert content["upper"] == "75" and content["unit"] == "dB(A)"
    assert content["modality"] == "must" and content["nature"] == "extracted"
    assert content["reason"] == "缺测点与判据" and content["item_status"] == "ai_draft"
    assert [(r["type"], r["id"], r["version"], r.get("line"), r["quote"]) for r in refs] == [
        ("original", str(version_id), 1, 1, QUOTE)
    ], refs


def test_the_candidate_the_person_confirms_carries_the_filled_content(work, security_work):
    parameter_id = published(work)
    owner, scope, version_id, call_id, event_id, binding = prepared_run(work, security_work)
    args = arguments(scope, call_id, parameter_id=parameter_id, parameter_version=1)
    model_id, _ = patch_call(owner, scope, binding, args, event_id)
    prepared = owner.prepare_candidate(
        scope, owner.registry.get("proposal.item.patch"), args,
        execution_key(scope.run_id, model_id, 0),
    )
    assert prepared["state"] == "candidate"
    [op] = prepared["command"]["payload"]["ops"]
    assert "extraction_ref" not in op
    assert op["content"]["key"] == "noise-level" and op["content"]["upper"] == "75"
    assert op["source_refs"][0]["id"] == str(version_id) and op["source_refs"][0]["line"] == 1


def test_a_unit_the_parameter_does_not_use_is_refused_before_writing(work, security_work):
    parameter_id = published(work, **{"unit": "dB"})
    owner, scope, version_id, call_id, event_id, binding = prepared_run(work, security_work)
    args = arguments(scope, call_id, parameter_id=parameter_id, parameter_version=1)
    model_id, source = patch_call(owner, scope, binding, args, event_id)
    with pytest.raises(DomainError) as raised:
        owner.commands.execute(
            scope, "proposal.item.patch", args, execution_key(scope.run_id, model_id, 0),
            source=source,
        )
    assert raised.value.detail["reason"] == "extraction_unit_mismatch"
    with owner.store.transaction(scope) as (session, _):
        assert session.scalar(select(ProposalItemVersion).where(
            ProposalItemVersion.run_id == scope.run_id)) is None


def test_a_compliance_row_cannot_become_a_spec_item(work, security_work):
    owner, scope, version_id, call_id, event_id, binding = prepared_run(
        work, security_work, rows_factory=quote_row
    )
    args = arguments(scope, call_id)
    model_id, source = patch_call(owner, scope, binding, args, event_id)
    with pytest.raises(DomainError) as raised:
        owner.commands.execute(
            scope, "proposal.item.patch", args, execution_key(scope.run_id, model_id, 0),
            source=source,
        )
    assert raised.value.detail["reason"] == "extraction_row_not_spec"


def test_an_unknown_parameter_says_which_field_to_use(work, security_work):
    owner, scope, version_id, call_id, event_id, binding = prepared_run(work, security_work)
    args = arguments(scope, call_id, parameter_id=str(UUID(int=7)), parameter_version=1)
    model_id, source = patch_call(owner, scope, binding, args, event_id)
    with pytest.raises(DomainError) as raised:
        owner.commands.execute(
            scope, "proposal.item.patch", args, execution_key(scope.run_id, model_id, 0),
            source=source,
        )
    assert raised.value.detail["reason"] == "parameter_unreadable"


# P133: the extraction this module consumes runs as an isolated child graph.
pytestmark = pytest.mark.usefixtures("isolated_profiles")
