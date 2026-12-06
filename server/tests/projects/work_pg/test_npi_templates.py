from copy import deepcopy
from uuid import uuid4

from sqlalchemy.orm import Session

from pdos_next.domain.projects.work.constants import CREATE
from pdos_next.domain.projects.work.models import WorkTaskVersion
from pdos_next.domain.projects.work.schemas import TaskSnapshot
from pdos_next.domain.projects.work.templates import catalog
from tests.projects.work_pg.test_workflow import (
    execute,
    headers,
    original_security_work,  # noqa: F401
    payload,
    root,
    send,
    work,  # noqa: F401
    workspace,
)


def test_template_creation_is_retired_and_historical_shape_stays_readable(work):  # noqa: F811
    from projects.test_project_first_plan import cmd

    response = work.setup.client.get(
        root(work) + f"/project-work/templates?project_id={work.project_id}", headers=headers(work)
    )
    assert response.status_code == 200, response.text
    assert response.json()["reference_only"] is True
    assert response.json()["retired_for_creation"] is True
    template = next(row for row in response.json()["items"] if row["checks"])
    refused = send(
        work,
        cmd(
            work.setup,
            CREATE,
            payload(
                work,
                title=template["title"],
                goal=template["goal"],
                outcomes=template["checks"],
                npi_template=template["reference"],
            ),
        ),
    )
    assert refused.status_code == 409, refused.text
    assert "已退役" in refused.json()["message"]
    _, created = execute(
        work,
        CREATE,
        payload(
            work,
            title="Independent project task",
            goal="Deliver the actual project result",
            outcomes=[{"key": "report", "text": "Actual result", "required": True}],
        ),
    )
    with Session(work.setup.admin) as session:
        row = session.get(WorkTaskVersion, created["subject_id"])
        historical_body = {**row.body, "npi_template": template["reference"]}
        historical = TaskSnapshot.model_validate(historical_body)
        assert historical.npi_template.model_dump(mode="json") == template["reference"]
    assert workspace(work)["tasks"][0]["npi_template"] is None


def test_template_cannot_forge_phase_or_replace_project_evidence(work):  # noqa: F811
    from projects.test_project_first_plan import cmd

    template = deepcopy(catalog()["items"][0])
    template["reference"]["phase_name"] = "forged"
    data = payload(
        work,  # noqa: F401
        title=template["title"],
        goal=template["goal"],
        outcomes=[{"key": "report", "text": "真实成果", "required": True}],
        npi_template=template["reference"],
    )
    request = cmd(work.setup, CREATE, data)
    result = work.setup.client.post(
        root(work) + "/project-work/inputs", headers=headers(work), json=request
    )
    assert result.status_code == 409, result.text
    data["npi_template"] = catalog()["items"][0]["reference"]
    data["sources"] = []
    # Direct task creation from an old template is retired; P245 made sources optional, so
    # the refusal is the retirement itself, never the template standing in for evidence.
    retired = send(work, cmd(work.setup, CREATE, data))
    assert retired.status_code == 409 and retired.json()["code"] == "SOURCE_UNAVAILABLE"
    assert (
        work.setup.client.get(
            root(work) + f"/project-work/templates?project_id={uuid4()}", headers=headers(work)
        ).status_code
        == 403
    )
