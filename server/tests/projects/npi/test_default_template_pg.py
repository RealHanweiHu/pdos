"""P254: a default process template per category, recommended from the category itself.

The rule picks a preset from the category's own name and purpose and says why; the template
settings lead with it; administrators of a category with no template are reminded, and the
reminder leaves once a version is published. Non-administrators are not reminded.
"""

import pytest
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import TenantAdministrator
from pdos_next.domain.projects.npi.recommend import FALLBACK, recommend
from pdos_next.domain.projects.npi.starter import PRESET_CATALOG, starter
from tests.projects.npi.test_pump_project_pg import framework_command
from tests.projects.test_project_first_plan import accepted


@pytest.mark.parametrize(("name", "purpose", "key"), [
    ("便携充气泵", "车载轮胎打气", "portable_inflator"),
    ("家用压力锅", "涉压厨房电器", "regulated_safety"),
    ("蓝牙耳机", "穿戴声学", "iot_connected"),
    ("手机支架", "无源五金配件", "structural_accessory"),
    ("扫地机器人", "家庭清洁电器", "smart_appliance"),
    ("桌面空气净化器", "更换滤网提醒", "smart_appliance"),
    ("新业务线", "车载轮胎打气", "portable_inflator"),
])
def test_rule_picks_the_preset_and_says_why(name, purpose, key):
    chosen = recommend(name, purpose)
    assert chosen["key"] == key and chosen["matched"]
    assert chosen["matched"][0] in chosen["reason"]
    assert chosen["name"] in {item["name"] for item in PRESET_CATALOG}


def test_no_clue_falls_back_to_the_general_process_and_says_so():
    chosen = recommend("新业务线", "")
    assert chosen["key"] == FALLBACK and chosen["matched"] == []
    assert "没有明确线索" in chosen["reason"]


def _reminders(setup, token):
    response = setup.client.get(
        "/v1/personal/attention", params={"queue": "decide", "page_size": 50},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    return [item for item in response.json()["items"]
            if item["kind"] == "process_template_missing"
            and item["category"]["id"] == str(setup.category)]


def test_administrator_is_reminded_until_the_recommended_template_is_published(setup, engines):
    admin, _, _ = engines
    assert _reminders(setup, setup.tokens[setup.human]) == []  # not an administrator yet
    with Session(admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human, active=True))
    [item] = _reminders(setup, setup.tokens[setup.human])
    assert item["target"] == "category" and item["details"]["model_calls"] is False
    assert item["project"] is None and "研发流程模板" in item["title"]

    path = f"/v1/categories/{setup.category}/npi-frameworks/new_product/settings"
    settings = setup.client.get(path, headers=setup.headers).json()
    recommended = settings["recommended"]
    assert recommended["key"] in {item["key"] for item in settings["presets"]}
    assert recommended["reason"]

    draft, _ = accepted(setup, framework_command(setup, "work.framework.draft", {
        "project_type": "new_product", "expected_framework_revision": 0,
        "framework": starter("new_product", recommended["key"]),
        "reason": "建品类时启用推荐的研发流程模板",
    }))
    assert _reminders(setup, setup.tokens[setup.human]), "a draft alone is not a template"
    accepted(setup, framework_command(setup, "work.framework.publish", {
        "project_type": "new_product", "expected_framework_revision": 1,
        "framework_id": draft["subject_id"], "action": "publish",
        "reason": "建品类时启用推荐的研发流程模板",
    }))
    assert _reminders(setup, setup.tokens[setup.human]) == []
