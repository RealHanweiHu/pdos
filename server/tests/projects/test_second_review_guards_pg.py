"""P278 second review. Inspect installed guards and exercise decisions through named commands."""

from copy import copy
from uuid import UUID

import pytest
from builds.start.test_transactions import shared_configuration
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pdos_next.core.agent_records import TenantAdministrator
from pdos_next.core.database import tenant_session
from pdos_next.domain.delivery.certificates.models import CertificateCurrent, CertificateVersion
from pdos_next.domain.projects.governance import service as governance
from pdos_next.domain.projects.team import daily_work
from projects.test_close_execution_d970_pg import close
from projects.test_gate_evidence_risk_pg import _command, _shared_project
from projects.test_lifecycle_d962_pg import lifecycle
from projects.test_project_first_plan import accepted
from projects.test_project_governance import get
from tests.d47_support import command, confirmed, headers_for, preview, team


def installed(engines, name):
    with engines[0].connect() as conn:
        return conn.scalar(
            text("SELECT prosrc FROM pg_proc WHERE oid=to_regprocedure(:f)"), {"f": name}
        )


def test_administrator_write_policies_bind_the_current_category(engines, setup):
    with engines[0].connect() as conn:
        policies = conn.execute(
            text("""
            SELECT policyname, qual, with_check FROM pg_policies WHERE schemaname='public'
            AND (policyname LIKE 'administrator_%' OR policyname IN
             ('member_admin_insert','member_admin_update','governance_administrator'))
            AND tablename IN ('grants','confirmations','action_receipts','audit_entries',
                              'outbox_events','project_governance_events')
        """)
        ).all()
    assert len(policies) == 8
    assert all(
        "pdos.category_id" in expr
        for _, using, check in policies
        for expr in (using, check)
        if expr
    )
    assert "pdos.category_id" in installed(engines, "advance_approval_clock(uuid,uuid,uuid,uuid)")
    # Evaluate the installed INSERT policy as a read-only query over the same grant scope.
    expr = next(check for name, _, check in policies if name == "member_admin_insert")
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.peer))
    for selected in (setup.category, None):
        with tenant_session(
            setup.engine,
            setup.tenant,
            actor_id=setup.peer,
            category_id=selected,
            read_snapshot=True,
        ) as s:
            matches = s.scalar(
                text(
                    f"SELECT ({expr}) IS TRUE FROM (SELECT CAST(:tenant AS uuid) AS tenant_id, "
                    "CAST(:category AS uuid) AS category_id) candidate"
                ),
                {"tenant": setup.tenant, "category": setup.category},
            )
            assert matches is (selected is not None)


@pytest.mark.parametrize(
    "name", ["require_build_lifecycle_receipt()", "require_test_launch_atom()"]
)
def test_lifecycle_receipts_require_human_confirmation(engines, name):
    source = installed(engines, name)
    if name == "require_test_launch_atom()":
        source = source.split("ELSIF NEW.operation='test.run.void' THEN")[1].split("ELSIF")[0]
    for predicate in (
        "r.agent_run_id IS NULL",
        "r.run_id IS NULL",
        "c.consumed",
        "c.id=r.confirmation_id",
        "c.operation=r.operation",
        "c.actor_id=r.actor_id",
    ):
        assert predicate in source


def test_deputy_receipt_matches_named_review_for_both_operations(engines):
    body = installed(engines, "assert_project_governance_receipt()")
    for field in ("reason", "on_behalf_of"):
        assert f"r.result->>'{field}'" in body
        assert f"NEW.review->>'{field}'" in body


def test_core_change_dispositions_require_timeless_confirmation(engines):
    body = installed(engines, "require_change_lifecycle()")
    assert (
        "WHEN NEW.operation IN ('change.order.void','change.order.rescope') THEN expires_at IS NULL"
        in body
    )


def test_certificate_trigger_acl(engines):
    with engines[0].connect() as conn:
        rows = conn.execute(
            text("""
            SELECT p.proname, has_function_privilege('pdos_agent',p.oid,'EXECUTE'),
             EXISTS (SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                     WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
            FROM pg_proc p WHERE p.pronamespace='public'::regnamespace AND p.proname IN
              ('protect_product_certificate_current','require_product_certificate_current',
               'require_product_certificate')
        """)
        ).all()
    assert len(rows) == 3 and all(not agent and not public for _, agent, public in rows)


def test_daily_roles_end_with_project(setup):
    config = shared_configuration(setup)
    project = UUID(config["project"])
    team(setup, project, {setup.peer: ["mechanical"]})
    from dataclasses import replace

    ctx = replace(setup.ctx, actor_id=setup.peer, requester_id=setup.peer)

    def roles():
        with tenant_session(
            setup.engine, setup.tenant, actor_id=setup.peer, category_id=setup.category
        ) as s:
            return daily_work.by_project(s, ctx, [project], setup.product)

    assert roles() == {project: {"mechanical"}}
    accepted(setup, close(setup, str(project)))
    assert roles() == {}


def test_certificate_series_continues_on_active_sustaining_project(setup):
    config = shared_configuration(setup)
    original = str(config["project"])

    def record(project, **extra):
        return command(
            setup,
            "certificate.record",
            {
                "project_id": project,
                "market": "EU",
                "scheme": "CE",
                "state": "applied",
                "issuing_body": "Synthetic lab",
                "reports": [],
                "configurations": [{"id": config["engineering"]["subject_id"], "revision": 1}],
                **extra,
            },
        )

    first, _ = confirmed(setup, record(original))
    current = {"id": first["subject_id"], "revision": 1}
    home, _ = accepted(setup, lifecycle(setup, "project.sustaining.open"))
    accepted(setup, close(setup, original))
    assert preview(setup, record(original)).status_code == 409
    assert preview(setup, record(original, certificate=current)).status_code == 409
    from tests.d47_support import get as product_view

    choices = product_view(setup, "certificates").json()["active_projects"]
    assert home["subject_id"] in {p["id"] for p in choices}
    assert original not in {p["id"] for p in choices}
    saved, _ = confirmed(setup, record(home["subject_id"], certificate=current))
    assert saved["subject_revision"] == 2
    with Session(setup.admin) as s:
        history = s.scalars(
            select(CertificateVersion.project_id)
            .filter_by(record_id=UUID(current["id"]))
            .order_by(CertificateVersion.revision)
        ).all()
        assert history == [UUID(original), UUID(home["subject_id"])]
        assert (
            s.scalar(select(CertificateCurrent.project_id).filter_by(record_id=UUID(current["id"])))
            == history[-1]
        )


def test_owner_can_cosign_after_deputy_signed_then_deputy_decides(setup, monkeypatch):
    project = _shared_project(setup)
    pid = str(project.project_id)
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.peer))
    deputy = copy(setup)
    deputy.headers = headers_for(setup, setup.peer)
    paths = governance.templates()
    first = next(p for p in paths if p["id"] == "small-change@1")["stages"][0]
    first["outcomes"] = [{"key": "critical", "name": "风险证据", "redline": True}]
    monkeypatch.setattr(governance, "templates", lambda: paths)
    gov = get(setup, pid)
    accepted(setup, _command(setup, pid, gov, "work.stage.adopt", template="small-change@1"))
    gov = get(setup, pid)
    accepted(
        setup,
        _command(setup, pid, gov, "work.stage.review.submit", stage_id=gov["current_stage"]["id"]),
    )
    for signer in (deputy, setup):
        gov = get(signer, pid)
        assert "critical" in [x["key"] for x in gov["risks_to_cosign"]]
        if signer is setup:
            decision = get(deputy, pid)["decision"]["conditions"]
            critical = next(c for c in decision if c["check_key"] == "critical")
            assert critical["cosign_required"] and not critical["cosignature"]
        accepted(
            signer,
            _command(
                signer,
                pid,
                gov,
                "work.stage.risk.cosign",
                check_keys=["critical"],
                review={k: gov["review"][k] for k in ("id", "revision")},
            ),
        )
    gov = get(deputy, pid)
    checks = gov["decision"]["conditions"]
    assert next(
        c["cosignature"]["actor_id"] for c in checks if c["check_key"] == "critical"
    ) == str(setup.human)
    carried = [
        {k: c[k] for k in ("check_key", "owner_id", "due_date")}
        | ({"risk_reason": "核对风险后带入下一阶段"} if c["risk_required"] else {})
        for c in checks
    ]
    saved, _ = accepted(
        deputy,
        _command(
            deputy,
            pid,
            gov,
            "work.stage.decide",
            outcome="approved",
            review={k: gov["review"][k] for k in ("id", "revision")},
            conditions=carried,
        ),
    )
    assert saved["result"]["on_behalf_of"] == str(setup.human)


def test_deviation_receipt_follows_shared_build(setup):
    from types import SimpleNamespace

    from builds.professional_authority.test_grants_pg import record
    from builds.start.test_transactions import record_deviation
    from builds.test_build_demand import compute
    from builds.test_builds import build_configuration

    from pdos_next.core.models import Receipt
    from projects.test_project_first_plan import create_definition

    fixed = create_definition(setup, visibility="category")
    project = setup.g0.project_id
    config = build_configuration(setup, fixed, project, visibility="category")
    build = compute(setup, config)
    other = shared_engineering_variant(setup, config)
    actual, _ = record_deviation(
        SimpleNamespace(setup=setup, build_id=build["build_id"], config=config), other
    )
    for kind in ("duty", "qualification"):
        confirmed(setup, record(setup, setup.peer, kind, purposes=["*"]))
    value = command(
        setup,
        "build.deviation.accept",
        {
            "build_id": build["build_id"],
            "actual_configuration_id": actual["subject_id"],
            "expected_actual_revision": 1,
            "reason": "核对共享轮次的实际工序调整",
        },
        reads=[{"artifact_id": config["source"], "expected_revision": 1}],
    )
    receipt, _ = confirmed(setup, value, headers_for(setup, setup.peer))
    with Session(setup.admin) as s:
        assert s.get(Receipt, UUID(receipt["id"])).visibility == "category"


def shared_engineering_variant(setup, config):
    from projects.test_project_first_plan import cmd

    operation = {**config["process_payload"]["operations"][0], "name": "Alternate assembly"}
    variant, _ = accepted(
        setup,
        cmd(
            setup,
            "npi.process.revise",
            {
                **config["process_payload"],
                "name": "Alternate named process",
                "operations": [operation],
            },
            config["source"],
        ),
    )
    return {**config, "process": variant}
