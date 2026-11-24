"""P149: one supply read gives progress intake every project Build with material names and
current commitments, under the person's ordinary RLS. Real PostgreSQL, no model."""

from types import SimpleNamespace
from uuid import UUID

from pdos_next.agent.domain_bindings.project_work_reads import (
    ProjectWorkReads,
    SupplyCommitmentReadInput,
)
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Product
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import Context
from pdos_next.domain.projects.models import Project
from tests.agent.kernel.intake_eval_seed import seed


def test_supply_read_lists_project_builds_with_material_names(setup):
    verify_test_target(setup.admin)
    context = seed(setup)
    ctx = Context(setup.tenant, setup.human, setup.human, category_id=setup.category)
    port = ProjectWorkReads(SimpleNamespace(), None)
    with tenant_session(setup.engine, setup.tenant, actor_id=setup.human,
                        requester_id=setup.human, category_id=setup.category) as session:
        project = session.get(Project, UUID(context["project_id"]))
        product = session.get(Product, setup.product)
        every = port._read_supply(session, ctx, project, product,
                                  SupplyCommitmentReadInput(), False)
        one = port._read_supply(session, ctx, project, product,
                                SupplyCommitmentReadInput(build_id=context["build_id"]), False)
    assert every == one and every["has_more_builds"] is False
    [block] = every["builds"]
    assert block["build"]["id"] == context["build_id"]
    names = {line["name"]: line["material_id"] for line in block["lines"]}
    assert names == {name: str(material) for name, material in context["materials"].items()}
    current = {item["material_name"]: item for item in block["commitments"]}
    assert set(current) == {"外壳料", "电池盖", "泵头"}
    assert current["外壳料"]["text"] == "外壳料 11 月 25 日交 500 套"
    assert current["外壳料"]["revision"] == 1 and "check_at" not in current["外壳料"]
