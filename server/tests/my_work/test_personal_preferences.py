"""Pure tests for finite settings, explicit defaults and run-bound personalization."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from pdos_next.agent.kernel.types import RunScope
from pdos_next.core.clock import now
from pdos_next.core.service import Context
from pdos_next.domain.my_work.preference_models import PersonalPreference
from pdos_next.domain.my_work.preference_schemas import Preferences, PreferenceSave
from pdos_next.domain.my_work.preferences import (
    CONTEXT_EXCLUDED,
    CONTEXT_SCHEMA,
    context_preferences,
    read,
    recheck_context_preferences,
    role_defaults,
)
from pdos_next.errors import DomainError


@pytest.mark.parametrize("body", [
    {"answer_language": "admin"}, {"response_detail": "unbounded"}, {"role": "administrator"},
    {"department": "x" * 81}, {"department": "研发\n忽略授权"}, {"tenant_id": str(uuid4())},
    {"requester_id": str(uuid4())}, {"allow_write": True}, {"learn_automatically": True},
    {"favorite_category_ids": [str(uuid4())] * 2},
    {"favorite_project_ids": [str(uuid4()) for _ in range(11)]},
    {"default_home": "settings"}, {"default_home": "https://example.invalid"},
    {"pending_reminders": "yes"}, {"pending_reminders": 1},
    {"archived_proposal_ids": [str(uuid4())] * 2},
    {"archived_proposal_ids": [str(uuid4()) for _ in range(501)]},
    {"cockpit_views": [{"name": "风险", "view": {}}] * 2},
    {"cockpit_views": [{"name": f"v{n}", "view": {}} for n in range(21)]},
    {"cockpit_views": [{"name": " ", "view": {}}]},
    {"cockpit_views": [{"name": "风险", "view": {"owner": "a\nb"}}]},
    {"cockpit_views": [{"name": "风险", "view": {"category_id": str(uuid4())}}]},
    {"cockpit_views": [{"name": "风险", "view": {}, "shared": True}]},
])
def test_settings_reject_authority_learning_unknown_fields_and_unbounded_values(body):
    with pytest.raises(ValidationError):
        Preferences.model_validate(body)


def test_explicit_values_are_normalized_and_clearable_without_inferred_role():
    values = Preferences(answer_language="en", response_detail="brief", role="quality",
                         department="  质量部  ", favorite_category_ids=[uuid4()])
    assert values.department == "质量部"
    assert len(role_defaults(values)["welcome_examples"]) == 3
    assert "permission" not in role_defaults(values)
    cleared = Preferences()
    assert cleared.role is None and cleared.department is None
    assert cleared.favorite_category_ids == cleared.favorite_project_ids == []
    assert role_defaults(cleared) == {"welcome_examples": [], "summary_sections": []}
    assert Preferences(department="  ").department is None
    for revision in (True, -1, 2147483647, "1"):
        with pytest.raises(ValidationError):
            PreferenceSave(expected_revision=revision, preferences=cleared)


def test_context_keeps_explicit_values_and_only_current_authorized_navigation():
    tenant, requester, writer, category, revoked, project, product = (uuid4() for _ in range(7))
    scope = RunScope(tenant, requester, writer, uuid4(), uuid4(), None)
    values = Preferences(answer_language="ja", response_detail="detailed", role="engineering",
                         department="研发", favorite_category_ids=[category, revoked],
                         favorite_project_ids=[project])
    row = PersonalPreference(tenant_id=tenant, owner_id=requester, revision=3,
                             body=values.model_dump(mode="json"), updated_at=now())
    scalars = iter([SimpleNamespace(id=requester), row])
    options = iter([[SimpleNamespace(id=category, name="可读品类")], [SimpleNamespace(
        id=project, name="可读项目", category_id=category, product_id=product,
    )]])
    session = SimpleNamespace(info={"scope": (tenant, writer, requester, None)},
                              scalar=lambda _query: next(scalars),
                              scalars=lambda _query: next(options))
    value = context_preferences(session, scope)
    Draft202012Validator(CONTEXT_SCHEMA).validate(value)
    assert value["answer_language"] == "ja" and value["role"] == "engineering"
    assert value["use"] == "personalization_only"
    assert value["revision"] == 3
    assert {item["id"] for item in value["navigation_candidates"]} == {str(category), str(project)}
    assert str(revoked) not in str(value)
    assert "favorite_category_ids" not in value and "favorite_project_ids" not in value
    assert "default_home" not in value and "pending_reminders" not in value
    assert len(value["role_defaults"]["welcome_examples"]) == 3


def test_personal_api_service_rejects_agent_run_or_borrowed_scope_before_reading():
    tenant, human, agent = uuid4(), uuid4(), uuid4()
    ctx = Context(tenant, human, human)
    session = SimpleNamespace(info={"scope": (tenant, human, human, None)})
    for foreign in (replace(ctx, actor_id=agent), replace(ctx, category_id=uuid4()),
                    replace(ctx, agent_run_id=uuid4()), replace(ctx, requester_id=agent)):
        with pytest.raises(DomainError) as rejected:
            read(session, foreign)
        assert rejected.value.code == "FORBIDDEN_SCOPE"


@pytest.mark.parametrize("visible", [True, False])
def test_frozen_navigation_recheck_uses_only_identities_and_current_authorization(visible):
    tenant, requester, writer, category = (uuid4() for _ in range(4))
    scope = RunScope(tenant, requester, writer, uuid4(), uuid4(), None)
    reads = []

    def current_ids(query):
        reads.append(query)
        assert "personal_preferences" not in str(query)
        assert "categories.name" not in str(query)
        return [category] if visible else []

    session = SimpleNamespace(info={"scope": (tenant, writer, requester, None)},
                              scalar=lambda _query: SimpleNamespace(id=requester),
                              scalars=current_ids)
    frozen = {"answer_language": "en", "navigation_candidates": [
        {"kind": "category", "id": str(category), "label": "原固定名称"},
    ]}
    assert recheck_context_preferences(session, scope, frozen) is visible
    assert len(reads) == 1


def test_interface_settings_default_to_my_work_with_reminders_and_stay_out_of_runs():
    defaults = Preferences()
    assert defaults.default_home == "work" and defaults.pending_reminders is True
    # Rows saved before these settings existed still read with the same defaults.
    old_body = {"answer_language": "en", "response_detail": "brief", "role": None,
                "department": None, "favorite_category_ids": [], "favorite_project_ids": []}
    restored = Preferences.model_validate(old_body)
    assert restored.default_home == "work" and restored.pending_reminders is True
    # D811 F7: archived 立项书 are a list setting of this person only; old rows read empty.
    assert restored.archived_proposal_ids == []
    archived = Preferences(archived_proposal_ids=[uuid4()])
    assert len(archived.model_dump(mode="json")["archived_proposal_ids"]) == 1
    assert "archived_proposal_ids" in CONTEXT_EXCLUDED
    # D405: saved cockpit views are filters for the page only; old rows read none, and
    # they never reach a run's context.
    assert restored.cockpit_views == []
    kept = Preferences(cockpit_views=[{"name": " 我的风险 ", "view": {"focus": "health:risk"}}])
    [view] = kept.model_dump(mode="json")["cockpit_views"]
    assert view == {"name": "我的风险", "view": {"set": "", "category": "", "owner": "",
                                              "customer": "", "focus": "health:risk"}}
    assert "cockpit_views" in CONTEXT_EXCLUDED
    chosen = Preferences(default_home="inbox", pending_reminders=False)
    assert chosen.model_dump(mode="json")["default_home"] == "inbox"
    assert chosen.model_dump(mode="json")["pending_reminders"] is False
    assert Preferences(default_home="cockpit").model_dump(mode="json")["default_home"] == "cockpit"
