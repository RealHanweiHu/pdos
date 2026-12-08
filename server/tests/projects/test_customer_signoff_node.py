"""D811 B4: a project born from a customer request gets one 客户确认样（签样） task.

Decided by the project's origin, created once (its identity derives from the project), never
for a project of another origin. The command path itself is the ordinary task creation."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.core import service as core_service
from pdos_next.domain.projects import service


class _Session:
    def __init__(self, project, existing):
        self.project, self.existing = project, existing

    def get(self, model, key):
        return self.project

    def scalar(self, query):
        return uuid4() if self.existing else None


@pytest.fixture
def sent(monkeypatch):
    commands = []
    monkeypatch.setattr(core_service, "execute", lambda s, ctx, command: commands.append(command))
    return commands


def _run(trigger, existing=False):
    project = SimpleNamespace(id=uuid4(), trigger_type=trigger)
    ctx = SimpleNamespace(tenant_id=uuid4(), category_id=uuid4(), agent_run_id=None)
    product = SimpleNamespace(id=uuid4(), revision=3)
    plan = SimpleNamespace(project_id=project.id)
    service._customer_sample_signoff(_Session(project, existing), ctx, product, plan, None)
    return project


def test_customer_request_project_gets_the_signoff_task_once(sent):
    project = _run("customer_request")
    [command] = sent
    assert command.operation == "work.task.create"
    assert command.payload["title"] == "客户确认样（签样）"
    assert command.payload["project_id"] == str(project.id)
    assert command.payload["outcomes"][0]["text"] == "客户签样记录"
    _run("customer_request", existing=True)
    assert len(sent) == 1


@pytest.mark.parametrize("trigger", ["proposal", "parent_product", None])
def test_other_projects_get_no_signoff_task(sent, trigger):
    _run(trigger)
    assert sent == []
