"""业务数字登记表的 Build 场景 (D981), on real PostgreSQL.

One Build's lots, samples, test runs with their coverage, and each pilot's first-pass and
final-good rates: the build-execution, verification-results and pilots pages, and 小Pai's
`build.read` with that Build, report the same figures (`figures.agree("build", ...)`).
"""

# ruff: noqa: F811 -- imported fixtures register the existing command dependency tree.
import pytest
from agent.kernel.test_project_object_reads_pg import reader
from manufacturing.native_pilot_transactions import fixtures as helper
from manufacturing.native_pilot_transactions.fixtures import native_case as native_case
from quality.execution.fixtures import (  # noqa: F401
    accepted_work,
    known_configuration,
    launch_work,
    operational_work,
    quality_work,
    ready_work,
    results_work,
)

from pdos_next.core.safety import verify_test_target
from pdos_next.domain import figures


def _pages(work, build_id):
    caller = work.upstream.quality
    root = f"/v1/categories/{work.setup.category}/products/{work.setup.product}"

    def get(path, **params):
        response = caller.client.get(root + path, params=params, headers=caller.headers)
        assert response.status_code == 200, response.text
        return response.json()

    pilots = get("/pilots", project_id=work.upstream.config["project"])
    return {
        "page.build_tests": get("/verification-results", build_id=str(build_id)),
        "page.build_execution": get("/build-execution")["build_counts"].get(
            str(build_id), {"lots": 0, "samples": 0}
        ),
        "page.pilots": {
            "figures": [row for row in pilots["figures"] if row["build_id"] == str(build_id)]
        },
        "xiaopai.build": reader(work.upstream, "build.read", {"build_id": str(build_id)}).invoke(),
    }


@pytest.mark.parametrize("launch_work", [{"window_minutes": 45, "fact_minutes": 60}], indirect=True)
def test_build_pages_and_xiaopai_report_the_same_build_figures(native_case):
    work = native_case
    verify_test_target(work.setup.admin)

    def save(operation, payload, model):
        command, _ = helper.prepare(work, operation, payload.model_dump(mode="json"))
        response = helper.post(work.setup, command)
        assert response.status_code == 200, response.text
        helper.assert_atom(work, command, response.json(), model)

    save(helper.CREATE_OPERATION, work.create, helper.NativePilotRun)
    observed, _ = helper.result_payload(work, work.create, exception=True)
    save(helper.RESULT_OPERATION, observed, helper.NativePilotObservation)

    # The quality fixture's Build: lots, samples and one failed test run with its coverage.
    tested = work.upstream.build_id
    read = figures.agree("build", _pages(work, tested))
    assert read["build.test_runs"]["xiaopai.build"] >= 1
    assert read["build.lots"]["page.build_execution"] >= 1
    assert read["build.samples"]["xiaopai.build"] >= 1
    coverage = read["build.test_coverage"]["page.build_tests"][str(work.upstream.failure_run.id)]
    assert coverage["pairs"] == coverage["measured"] + coverage["unmeasured"] > 0

    # The pilot's Build: its observation's 首遍良率 1/2 and the partial 最终合格率.
    [pilot] = helper.list_pilots(work)["figures"]
    read = figures.agree("build", _pages(work, pilot["build_id"]))
    [rates] = read["build.pilot_rates"]["xiaopai.build"]
    assert rates["first_pass_yield"]["value"] == "0.5"
    assert rates["final_good_yield"]["state"] == "partial"
