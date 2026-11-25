from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.domain.categories.preproject import baseline
from pdos_next.domain.projects.governance.npi_outcomes import evaluate
from pdos_next.domain.projects.npi import waivers
from pdos_next.errors import DomainError


@pytest.mark.parametrize("error_code", [None, "SOURCE_STALE", "SOURCE_UNAVAILABLE"])
def test_frozen_outcome_rechecks_the_complete_definition_tree(monkeypatch, error_code):
    project = SimpleNamespace(
        id=uuid4(), current_plan_id=None, framework_id=uuid4(), product_id=uuid4(),
    )
    definition = {
        "id": str(uuid4()), "revision": 1, "status": "published",
        "source_status": "current", "publication_receipt_id": str(uuid4()),
    }
    session = SimpleNamespace(
        execute=lambda _query: [], scalars=lambda _query: [], get=lambda *_args: object(),
    )
    stage = {"outcomes": [{"key": "specification_freeze", "name": "冻结规格"}]}
    checked = []

    def sources(_session, _ctx, actual):
        checked.append(actual)
        if error_code:
            raise DomainError(error_code, "固定父定义的原件需要重核。")

    monkeypatch.setattr(baseline, "validate_sources", sources)
    monkeypatch.setattr(waivers, "current", lambda *_args: {})
    result = evaluate(session, SimpleNamespace(tenant_id=uuid4()), project, stage, definition)
    assert checked == [definition]
    assert result[0]["state"] == ("UNKNOWN" if error_code else "READY")
    if error_code:
        assert result[0]["ref"] is None
        assert result[0]["detail"] == "固定父定义的原件需要重核。"
    else:
        assert result[0]["ref"]["receipt_id"] == definition["publication_receipt_id"]


@pytest.mark.parametrize("decision", ["accepted", "rejected"])
def test_merged_outcome_alias_uses_the_actual_review_key(monkeypatch, decision):
    from pdos_next.domain.projects.governance import npi_outcomes

    task_id, source_task_id, plan_task_id, source_plan_id = [uuid4() for _ in range(4)]
    row = SimpleNamespace(
        task_id=task_id, revision=4, receipt_id=uuid4(),
        body={"plan_task": {"id": str(plan_task_id), "revision": 1},
              "merged_outcome_links": [{"task": {"id": str(source_task_id), "revision": 2},
                                        "source_key": "source_result", "target_key": "alias"}],
              "review": {"checks": [{"key": "alias", "decision": decision}]}},
        source_basis={"merge_sources": [
            {"task": {"id": str(source_task_id), "revision": 2},
             "source_basis": {"npi_plan_task": {"task": {"id": str(source_plan_id)}}}},
        ]},
    )
    session = SimpleNamespace(
        execute=lambda _query: [(plan_task_id, {"outcome_keys": []}),
                                (source_plan_id, {"outcome_keys": ["source_result"]})],
        scalars=lambda _query: [row], get=lambda *_args: object(),
    )
    project = SimpleNamespace(id=uuid4(), product_id=uuid4(), current_plan_id=uuid4(),
                              framework_id=uuid4())
    monkeypatch.setattr(npi_outcomes, "sources_current", lambda *_args: None)
    monkeypatch.setattr(waivers, "current", lambda *_args: {})
    result = evaluate(session, SimpleNamespace(tenant_id=uuid4()), project,
                      {"outcomes": [{"key": "source_result", "name": "来源成果"}]},
                      {"status": "draft"})
    assert result[0]["state"] == ("READY" if decision == "accepted" else "UNKNOWN")
    assert bool(result[0]["ref"]) is (decision == "accepted")


def test_p171_domain_test_run_auto_satisfies_matching_npi_test_reports(monkeypatch):
    from pdos_next.domain.projects.governance import npi_outcomes
    from pdos_next.domain.verification.results import service as results_service

    proj_perf = SimpleNamespace(
        id=uuid4(), run_id=uuid4(), request_id=uuid4(), revision=1, result="pass"
    )
    proj_unreviewed = SimpleNamespace(
        id=uuid4(), run_id=uuid4(), request_id=uuid4(), revision=1, result="pass"
    )
    proj_fw = SimpleNamespace(
        id=uuid4(), run_id=uuid4(), request_id=uuid4(), revision=2, result="pass"
    )
    requests_by_id = {
        proj_perf.request_id: SimpleNamespace(
            purpose="EVT 整机性能与温升摸底验证",
            request_snapshot={"title": "泵流量压力测试", "items": [{"feature": "最大充气压力"}]},
        ),
        proj_unreviewed.request_id: SimpleNamespace(
            purpose="DVT 高低温冷热冲击可靠性寿命试验",
            request_snapshot={"title": "环境可靠性", "items": []},
        ),
        proj_fw.request_id: SimpleNamespace(
            purpose="OTA 升级与 BLE 蓝牙固件回归",
            request_snapshot={"title": "嵌入式软件联调", "items": []},
        ),
    }

    def fake_stage_projection(_s, _ctx, _project, identity, revision):
        return {
            "id": str(identity),
            "revision": revision,
            "result": "pass",
            "final": identity != proj_unreviewed.id,
            "computed_results": [],
        }

    monkeypatch.setattr(results_service, "stage_projection", fake_stage_projection)

    req_iter = iter([requests_by_id[proj_perf.request_id], requests_by_id[proj_fw.request_id]])
    fake_session = SimpleNamespace(
        scalars=lambda _q: [proj_perf, proj_unreviewed, proj_fw],
        scalar=lambda _q: next(req_iter),
    )
    project = SimpleNamespace(id=uuid4(), product_id=uuid4(), visibility="category")
    matched = npi_outcomes._domain_facts(
        fake_session,
        SimpleNamespace(tenant_id=uuid4()),
        project,
        {"performance_report", "reliability_report", "software_test_report"},
    )
    assert matched["performance_report"]["source"] == "domain_test_run"
    assert matched["performance_report"]["projection_id"] == str(proj_perf.id)
    assert matched["software_test_report"]["projection_id"] == str(proj_fw.id)
    # Unreviewed (final=False) reliability run must NOT auto-satisfy gate outcome
    assert "reliability_report" not in matched
