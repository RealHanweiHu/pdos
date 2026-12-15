"""D962 uses the normal command, review, receipt and delivery path on PostgreSQL."""

import pytest
from d47_support import headers_for, person
from g0_fixture import create_g0_project
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pdos_next.core.database import tenant_session
from projects.test_project_first_plan import accepted, cmd, post


def lifecycle(setup, operation, **payload):
    return cmd(setup, operation, {"reason": "具名项目交接与收尾", **payload})


def path(setup):
    return f"/v1/categories/{setup.category}/products/{setup.product}"


def test_model_sustaining_home_without_g0(setup):
    first, _ = accepted(setup, lifecycle(setup, "project.sustaining.open"))
    second = setup.client.get(path(setup) + "/sustaining", headers=setup.headers)
    assert second.status_code == 200, second.text
    assert second.json()["project_id"] == first["subject_id"]
    assert second.json()["items"] == []
    # Walkthrough N6: the container is not a G0 project. Personal project lists
    # leave it out rather than report it unreadable, and opening it says where
    # it lives instead of sending the owner to "whoever proposed it".
    listed = setup.client.get("/v1/personal/projects", headers=setup.headers)
    assert listed.status_code == 200, listed.text
    assert first["subject_id"] not in listed.text
    assert listed.json()["unavailable_count"] == 0
    opened = setup.client.get(
        f"/v1/personal/projects/{first['subject_id']}", headers=setup.headers
    )
    assert opened.status_code == 404, opened.text
    assert "型号持续工程与售后" in opened.json()["message"]
    assert "提出这次立项的人" not in opened.text


@pytest.mark.parametrize(
    ("visibility", "joining"), [("category", False), ("private", False), ("private", True)]
)
def test_named_project_owner_transfer(setup, visibility, joining):
    project = create_g0_project(setup, visibility=visibility)
    successor, headers = setup.peer, headers_for(setup, setup.peer)
    if joining:
        candidate = person(setup, "Named successor")
        successor, headers = candidate.id, candidate.headers
    result, _ = accepted(
        setup,
        lifecycle(
            setup,
            "project.owner.transfer",
            project_id=project.project_id,
            expected_project_revision=1,
            new_owner_id=str(successor),
        ),
    )
    assert result["result"]["owner_id"] == str(successor)
    review = setup.client.get(
        path(setup) + f"/projects/{project.project_id}/close-review",
        headers=headers,
    )
    assert review.status_code == 200, review.text
    with tenant_session(
        setup.engine, setup.tenant, actor_id=successor, category_id=setup.category
    ) as db:
        assert (
            db.scalar(text("SELECT id FROM action_receipts WHERE id=:r"), {"r": result["id"]})
            is not None
        )
    if joining:
        with tenant_session(
            setup.engine, setup.tenant, actor_id=setup.peer, category_id=setup.category
        ) as db:
            assert (
                db.scalar(text("SELECT id FROM action_receipts WHERE id=:r"), {"r": result["id"]})
                is None
            )
    with Session(setup.admin) as s:
        assert (
            s.scalar(text("SELECT owner_id FROM projects WHERE id=:p"), {"p": project.project_id})
            == successor
        )
        people = s.scalars(
            text(
                "SELECT recipient_id FROM notifications WHERE "
                "subject_id=:p AND reason='project.owner.transferred'"
            ),
            {"p": project.project_id},
        ).all()
        assert set(people) == {setup.human, successor}
        audience = s.scalars(
            text(
                "SELECT principal_id FROM object_audiences WHERE object_type='projects' "
                "AND subject_id=:p AND owner_id=:owner"
            ),
            {"p": project.project_id, "owner": successor},
        ).all()
        assert set(audience) == {setup.human, setup.peer, successor}


def test_unsigned_transfer_rolls_back_team_and_owner(setup):
    project = create_g0_project(setup, visibility="private")
    with Session(setup.admin) as db:
        assert not db.scalar(
            text(
                "SELECT has_function_privilege('pdos_agent', "
                "'transfer_project_team_owner(uuid,uuid,integer,uuid)', 'EXECUTE')"
            )
        )
    with pytest.raises(DBAPIError, match="current named receipt"):
        with tenant_session(
            setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
        ) as db:
            db.execute(
                text("SELECT transfer_project_team_owner(:t,:p,1,:next)"),
                {
                    "t": setup.tenant,
                    "p": project.project_id,
                    "next": setup.peer,
                },
            )
    with Session(setup.admin) as db:
        assert (
            db.scalar(text("SELECT owner_id FROM projects WHERE id=:p"), {"p": project.project_id})
            == setup.human
        )
        assert set(
            db.scalars(
                text(
                    "SELECT principal_id FROM object_audiences WHERE object_type='projects' "
                    "AND subject_id=:p AND owner_id=:owner"
                ),
                {"p": project.project_id, "owner": setup.human},
            )
        ) == {setup.human, setup.peer}


def test_close_requires_current_dispositions_and_emits_once(setup):
    project = create_g0_project(setup, visibility="category")
    base = path(setup) + f"/projects/{project.project_id}"
    review = setup.client.get(base + "/close-review", headers=setup.headers)
    assert review.status_code == 200, review.text
    items = review.json()["items"]

    def close(rows):
        return lifecycle(
            setup,
            "project.close",
            project_id=project.project_id,
            expected_project_revision=1,
            dispositions=rows,
        )

    if items:
        assert post(setup, close([]), True).status_code == 409
    dispositions = [
        {
            "kind": x["kind"],
            "id": x["id"],
            "revision": x["revision"],
            "action": "sustaining",
            "reason": "移交持续工程处理",
        }
        for x in items
    ]
    result, command = accepted(setup, close(dispositions))
    assert result["result"]["status"] == "closed"
    assert post(setup, command).json()["id"] == result["id"]
    with Session(setup.admin) as s:
        assert (
            s.scalar(
                text(
                    "SELECT count(*) FROM outbox_events WHERE receipt_id=:r "
                    "AND type='project.closed'"
                ),
                {"r": result["id"]},
            )
            == 1
        )
    home = setup.client.get(path(setup) + "/sustaining", headers=setup.headers).json()
    assert {x["id"] for x in home["items"]} == {x["id"] for x in items}


@pytest.mark.parametrize("table", ["knowledge_rule_versions", "knowledge_rule_currents"])
def test_rule_accepts_model_scope(setup, table):
    with Session(setup.admin) as s:
        constraints = s.scalars(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid=to_regclass(:t) AND contype='c'"
            ),
            {"t": table},
        ).all()
        assert constraints
        assert all("project_id IS NOT NULL" not in x for x in constraints)


@pytest.mark.parametrize(
    ("table", "constraint", "accepted_states"),
    [
        ("projects", "projects_check", ["active", "closed"]),
        ("builds", "builds_check1", ["planned", "started", "completed", "cancelled"]),
    ],
)
def test_real_status_check_accepts_lifecycle_states(setup, table, constraint, accepted_states):
    with Session(setup.admin) as db:
        check = db.scalar(
            text(
                "SELECT pg_get_expr(conbin,conrelid) FROM pg_constraint "
                "WHERE conrelid=to_regclass(:table) AND conname=:constraint AND contype='c'"
            ),
            {"table": table, "constraint": constraint},
        )
        assert check
        allowed = db.scalars(
            text(
                f"SELECT status FROM (SELECT 'category' AS visibility, "
                f"unnest(CAST(:states AS text[])) AS status) AS candidate WHERE {check}"
            ),
            {"states": [*accepted_states, "unknown"]},
        ).all()
        assert allowed == accepted_states
