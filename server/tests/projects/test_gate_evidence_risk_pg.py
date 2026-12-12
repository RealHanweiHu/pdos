"""P277 D959/D960. Actual commands, immutable governance rows and notification delivery."""

# ruff: noqa: F811 -- fixtures are imported for pytest
from datetime import date, timedelta
from uuid import uuid4

from builds.test_build_execution import actual_command, output_command
from builds.test_builds import build_command, configuration  # noqa: F401

from projects.activity_pg.test_activity import assert_activity_receipts
from projects.test_project_first_plan import accepted, cmd, definition, post, project  # noqa: F401
from projects.test_project_governance import get
from projects.test_stage_condition_gate_p0_pg import _gov_cmd
from projects.test_stage_conditions import _submitted


def _command(setup, project, gov, op, **fields):
    return _gov_cmd(
        setup,
        project,
        op,
        gov["revision"],
        gov["gate"]["required_source_read_set"],
        project_rev=gov["project_revision"],
        **fields,
    )


def test_candidates_and_explicit_stage_binding(setup, configuration, monkeypatch):
    from pdos_next.domain.projects.governance import service

    project = configuration["project"]
    build, _ = accepted(setup, build_command(setup, configuration, name="Old dvt experiment"))
    planned = {**configuration, "build": build}
    actual, _ = accepted(setup, actual_command(setup, planned))
    accepted(setup, output_command(setup, planned, actual))
    # Another series for the same product, never referenced by this project's build.
    unrelated, _ = accepted(
        setup,
        cmd(
            setup,
            "engineering.bom.revise",
            {
                **configuration["bom_payload"],
                "name": "Unrelated BOM",
                "lines": [
                    {"key": "other", "part": {"name": "Other item"}, "quantity": "1", "unit": "ea"}
                ],
            },
            configuration["source"],
        ),
    )
    # Supply two exit definitions to the fixture's legacy path. All evidence, scope,
    # decisions and receipts still go through the real application and PostgreSQL.
    paths = service.templates()
    path = next(p for p in paths if p["id"] == "small-change@1")
    path["stages"][0]["outcomes"] = [
        {"key": "bom_v1", "name": "BOM v1"},
        {"key": "dvt_samples", "name": "DVT 样机"},
    ]
    monkeypatch.setattr(service, "templates", lambda: paths)
    gov = get(setup, project)
    accepted(setup, _command(setup, project, gov, "work.stage.adopt", template=path["id"]))
    gov = get(setup, project)
    checks = {c["key"]: c for c in gov["gate"]["checks"]}
    assert [checks[key]["state"] for key in ("bom_v1", "dvt_samples")] == ["UNKNOWN", "UNKNOWN"]
    assert checks["bom_v1"]["suggestion"]["bom_id"] != unrelated["subject_id"]
    assert checks["dvt_samples"]["suggestion"]["build_id"] == build["subject_id"]
    bind = _command(
        setup,
        project,
        gov,
        "work.outcome.bind",
        stage_id=gov["current_stage"]["id"],
        outcome_key="dvt_samples",
        evidence={"id": build["subject_id"], "revision": 1},
    )
    invalid = {
        **bind,
        "payload": {**bind["payload"], "evidence": {"id": str(uuid4()), "revision": 1}},
    }
    assert post(setup, invalid).status_code == 409
    saved = post(setup, bind)
    assert saved.status_code == 200, saved.text
    checks = {c["key"]: c for c in get(setup, project)["gate"]["checks"]}
    assert checks["dvt_samples"]["state"] == "READY"
    assert checks["dvt_samples"]["ref"]["receipt_id"] == saved.json()["id"]
    assert checks["dvt_samples"]["ref"]["actor_id"] == str(setup.human)
    assert checks["bom_v1"]["state"] == "UNKNOWN"
    accepted(
        setup,
        cmd(
            setup,
            "engineering.configuration.create",
            {
                **configuration["engineering_payload"],
                "previous_id": configuration["engineering"]["subject_id"],
                "expected_previous_revision": 1,
                "reason": "Revised engineering configuration after a named gate binding",
            },
            configuration["source"],
        ),
    )
    assert_activity_receipts(setup, project, [saved.json()])
    after_revision = {c["key"]: c for c in get(setup, project)["gate"]["checks"]}
    assert after_revision["dvt_samples"]["state"] == "UNKNOWN"
    assert after_revision["dvt_samples"]["ref"] is None


def test_decider_receives_own_condition(setup, definition, project):
    review = _submitted(setup, definition, project)
    gov = get(setup, project)
    condition = {
        "check_key": "baseline",
        "owner_id": str(setup.human),
        "due_date": (date.today() - timedelta(days=1)).isoformat(),
    }
    accepted(
        setup,
        _command(
            setup,
            project,
            gov,
            "work.stage.decide",
            review={"id": review, "revision": 2},
            outcome="approved",
            conditions=[condition],
        ),
    )
    notices = setup.client.get("/v1/personal/notifications", headers=setup.headers)
    assert notices.status_code == 200, notices.text
    assert any(n["reason"] == "stage.condition.assigned" for n in notices.json()["items"])
    assert get(setup, project)["health"]["state"] == "risk"
    attention = setup.client.get("/v1/personal/attention?queue=decide", headers=setup.headers)
    assert attention.status_code == 200, attention.text
    assert any(n["kind"] == "stage_condition_due" for n in attention.json()["items"])


def _shared_project(setup):
    from g0_fixture import create_g0_project

    from projects.team_pg.test_project_team import change, members, read

    project = create_g0_project(setup, visibility="category")
    if str(setup.peer) not in members(read(setup, project)):
        added, _ = change(setup, project, [{"action": "add", "principal_id": str(setup.peer)}])
        assert added.status_code == 200, added.text
    return project


def test_selected_redlines_share_one_receipt_and_keep_independent_signatures(setup, monkeypatch):
    from copy import deepcopy

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from pdos_next.domain.projects.governance import conditions, service
    from pdos_next.domain.projects.governance.models import GovernanceEvent
    from projects.test_stage_condition_gate_p0_pg import cosign_required_risks

    project = _shared_project(setup)
    paths = service.templates()
    stage = next(path for path in paths if path["id"] == "small-change@1")["stages"][0]
    stage["outcomes"] = [
        {"key": "critical_a", "name": "风险甲", "redline": True},
        {"key": "critical_b", "name": "风险乙", "redline": True},
        {"key": "optional_c", "name": "可豁免成果", "when_any": ["has_battery"], "redline": False},
    ]
    monkeypatch.setattr(service, "templates", lambda: paths)
    pid = str(project.project_id)
    gov = get(setup, pid)
    accepted(setup, _command(setup, pid, gov, "work.stage.adopt", template="small-change@1"))
    gov = get(setup, pid)
    accepted(
        setup,
        _command(setup, pid, gov, "work.stage.review.submit", stage_id=gov["current_stage"]["id"]),
    )
    gov = get(setup, pid)
    signed = cosign_required_risks(setup, setup.product, pid, gov)
    signatures = {
        c["check_key"]: c["cosignature"]["receipt_id"]
        for c in signed["decision"]["conditions"]
        if c["cosignature"]
    }
    assert set(signatures) == {"critical_a", "critical_b"} and len(set(signatures.values())) == 1
    with Session(setup.admin) as s:
        rows = s.scalars(select(GovernanceEvent).filter_by(project_id=project.project_id)).all()
        material = deepcopy(gov["gate"])
        next(c for c in material["checks"] if c["key"] == "critical_a")["detail"] += "已变化"
        assert set(conditions.signatures(rows, gov["review"], material, {setup.peer})) == {
            "critical_b"
        }
    carried = [
        {
            **{k: c[k] for k in ("check_key", "owner_id", "due_date")},
            **({"risk_reason": "逐项具名接受风险"} if c["risk_required"] else {}),
        }
        for c in signed["decision"]["conditions"]
    ]
    accepted(
        setup,
        _command(
            setup,
            pid,
            signed,
            "work.stage.decide",
            outcome="approved",
            review={k: signed["review"][k] for k in ("id", "revision")},
            conditions=carried,
        ),
    )
    gov = get(setup, pid)
    optional = next(
        c
        for c in gov["gate"]["checks"]
        if c["key"].startswith("condition:") and c["ref"]["check_key"] == "optional_c"
    )
    waived = post(
        setup,
        _command(
            setup,
            pid,
            gov,
            "work.stage.condition.resolve",
            condition_key=optional["key"],
            action="waive",
        ),
    )
    assert waived.status_code == 200, waived.text
    (signed_receipt_id,) = set(signatures.values())
    items = assert_activity_receipts(setup, pid, [
        {"id": signed_receipt_id, "operation": "work.stage.risk.cosign"}, waived.json(),
    ])
    assert [item["actor"]["id"] for item in items] == [str(setup.peer), str(setup.human)]
    assert items[1]["summary"] == "豁免了阶段遗留条件"


def test_blocked_check_needs_peer_only_for_release_test_or_redline(setup):
    import json

    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from pdos_next.core.database import tenant_session
    from pdos_next.domain.projects.governance import conditions
    from pdos_next.domain.projects.models import Project

    project = _shared_project(setup)
    with tenant_session(
        setup.admin, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as s:
        p = s.get(Project, project.project_id)
        assert setup.peer in conditions.cosigners(s, setup.ctx, p)
        # Run the installed gate trigger with just its event inputs, under the real project scope.
        s.execute(
            text(
                "CREATE TEMP TABLE gate_check_probe (tenant_id uuid, project_id uuid, "
                "actor_id uuid, receipt_id uuid, body jsonb, review jsonb) ON COMMIT DROP"
            )
        )
        s.execute(
            text(
                "CREATE TRIGGER gate_risk BEFORE INSERT ON gate_check_probe FOR EACH ROW "
                "EXECUTE FUNCTION require_stage_gate_risk()"
            )
        )
        insert = text(
            "INSERT INTO gate_check_probe VALUES (:tenant,:project,:actor,:receipt, "
            "CAST(:body AS jsonb),CAST(:review AS jsonb))"
        )
        for key, needs_peer in (
            ("configuration_recheck", False),
            ("engineering", True),
            ("test_run", True),
            ("review_metrics", True),
            ("eol_test_capability", True),
        ):
            check = {"key": key, "state": "BLOCKED", "label": key}
            receipt = uuid4()
            risk = {"actor_id": str(setup.human), "reason": "已具名核对风险"}
            item = {"check_key": key, "risk_acceptance": risk}
            body = {
                "stages": [],
                "conditions": [{**item, "risk_acceptance": {**risk, "receipt_id": str(receipt)}}],
            }
            assert conditions.risk_required(s, p, body, check)
            assert conditions.peer_required(s, p, body, check) is needs_peer
            params = dict(
                tenant=setup.tenant,
                project=p.id,
                actor=setup.human,
                receipt=receipt,
                body=json.dumps(body),
                review=json.dumps({"gate": {"checks": [check]}, "conditions": [item]}),
            )
            if needs_peer:
                with pytest.raises(IntegrityError, match="Named risk acceptance"), s.begin_nested():
                    s.execute(insert, params)
            else:
                s.execute(insert, params)
