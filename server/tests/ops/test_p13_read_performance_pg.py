"""P12/P13 heavy-change performance re-measurement (D51), ported from the S0 B6 tool.

Opt-in (PDOS_P13_PERFORMANCE=1, PDOS_P13_DIRECTORY=<absolute evidence dir>). Same
method as the archived ``tools/checkpoints/b6_performance.py`` (tag
``archive/pre-restructure-2026-11-01``, reviewed in
docs/reports/evidence/pdos-next-s0-20261008/final-candidate/0722-b6-performance-review.md),
with module paths moved to the current tree and the removed ``s0_performance`` helper
replaced by an equivalent local timer. One tenant; 30 samples per path:

- manufacturing_resource_read: authenticated HTTP resources/inspect, full owner read;
- change_capture / change_impact_inputs / change_impact / change_impact_replay: HTTP;
- coverage_publication: trusted host ``publish -> tenant_session -> importer`` with commit.

Setup and per-sample preparation are excluded from the timed spans, as in B6. p95 is
nearest-rank. Synthetic data only, zero model calls. The result is an observation for
the D51 ledger, not a formal performance pass: P13 keeps the acceptance deferred.
"""

# ruff: noqa: F401,F811 - explicit imports register the existing fixture tree
import json
import math
import os
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID, uuid4

import pytest
from change.coverage_transactions.test_publication import publish, registered_original
from change.execution.test_transactions import (  # noqa: F401
    accepted_work,
    change_work,
    command,
    create_payload,
    known_configuration,
    launch_work,
    operational_work,
    quality_work,
    ready_work,
    results_work,
)
from current_read_profiler import CurrentReadProfiler
from projects.test_project_first_plan import cmd, post

from pdos_next.core.database import tenant_session
from pdos_next.domain.change.control.rules import digest
from pdos_next.domain.change.coverage import owner, schemas, trust
from pdos_next.domain.change.order_service import current_fixed
from pdos_next.domain.change.order_service import snapshot as change_snapshot
from pdos_next.schemas.change_control.contracts import GraphSnapshot

pytestmark = pytest.mark.skipif(
    os.environ.get("PDOS_P13_PERFORMANCE") != "1", reason="P13 performance is explicit opt-in"
)
SAMPLES = int(os.environ.get("PDOS_P13_SAMPLES", "30"))
THRESHOLDS = {  # v1.1 §08.11 / P3: interactive commands p95 in seconds
    "manufacturing_resource_read": 1.0,
    "change_capture": 3.0,
    "change_impact_inputs": 1.0,
    "change_impact": 3.0,
    "change_impact_replay": 1.0,
    "coverage_publication": 3.0,
}
ROWS = defaultdict(list)


def nearest_rank(values, q):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def summary():
    result = {}
    for label, rows in ROWS.items():
        seconds = [row["elapsed_seconds"] for row in rows if row["success"]]
        sql = [row["app_sql_count"] for row in rows if row["success"]]
        if not seconds:
            continue
        result[label] = {
            "samples": len(seconds),
            "failures": sum(not row["success"] for row in rows),
            "p50_seconds": round(nearest_rank(seconds, 0.5), 3),
            "p95_seconds": round(nearest_rank(seconds, 0.95), 3),
            "max_seconds": round(max(seconds), 3),
            "p95_sql": nearest_rank(sql, 0.95),
            "threshold_seconds": THRESHOLDS[label],
            "within_threshold": nearest_rank(seconds, 0.95) <= THRESHOLDS[label],
        }
    return result


def save(outcome):
    directory = Path(os.environ["PDOS_P13_DIRECTORY"]).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "p13-heavy-change-samples.json").write_text(
        json.dumps(
            {
                "method": "ported S0 B6 (archive/pre-restructure-2026-11-01)",
                "samples_per_path": SAMPLES,
                "synthetic_only": True,
                "llm_calls": 0,
                "setup_excluded": True,
                "outcome": outcome,
                "cpu_count": os.cpu_count(),
                "summary": summary(),
                "samples": dict(ROWS),
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    )


def measure(engine, label, callback, validate):
    # TestClient serves each request on its own thread; count those statements too.
    profile = CurrentReadProfiler(engine, (), case_label=label, include_worker_threads=True)
    load_before = os.getloadavg()[0]
    elapsed, value = None, None
    try:
        with profile:
            started = perf_counter()
            try:
                value = callback()
            finally:
                elapsed = perf_counter() - started
        if hasattr(value, "status_code"):
            assert value.status_code == 200, value.text
            value = value.json()
        validate(value)
    except Exception as error:
        ROWS[label].append({"elapsed_seconds": elapsed, "success": False,
                            "error_type": type(error).__name__})
        save("failed")
        raise
    ROWS[label].append({
        "elapsed_seconds": elapsed,
        "app_sql_count": profile.report()["query_count"],
        "load_1m_before": load_before,
        "load_1m_after": os.getloadavg()[0],
        "success": True,
    })
    return value


def require(condition):
    if not condition:
        raise AssertionError("Measured request did not produce the expected business result")


def test_p13_heavy_change_paths_including_coverage_publication(change_work):
    work = change_work
    ROWS.clear()
    engine = work.setup.engine
    resource_path = (
        f"/v1/categories/{work.setup.category}/products/{work.setup.product}"
        f"/builds/{work.build_id}/resources/inspect"
    )
    for _ in range(SAMPLES):
        measure(
            engine,
            "manufacturing_resource_read",
            lambda: work.setup.client.post(
                resource_path,
                headers=work.setup.headers,
                json={
                    "project_id": work.config["project"],
                    "expected_build_revision": 1,
                    "process": {
                        "id": work.config["process"]["subject_id"],
                        "revision": work.config["process"]["subject_revision"],
                    },
                    "execution": work.scope.model_dump(mode="json"),
                    "operation_key": "assembly",
                },
            ),
            lambda value: require(value["current"] is True and value["state"] == "known"),
        )
    identities = set()
    for sample in range(SAMPLES):
        identities.add(fresh_sample(work, sample, identities)["id"])
    assert len(identities) == SAMPLES
    save("measured")


def fresh_sample(work, sample, identities):
    engine = work.setup.engine
    create = create_payload(work)
    create["title"] += f" impact performance {sample}"
    command_value, inputs = command(work, "change.request.create", create)
    response = post(work.quality, command_value)
    assert response.status_code == 200, response.text
    change_id = inputs["change_id"]
    root = f"/v1/categories/{work.setup.category}/products/{work.setup.product}/change-execution"
    body = {
        "capture_key": str(uuid4()),
        "change_id": str(change_id),
        "expected_change_revision": 1,
        "reason": "Synthetic fixed performance capture",
    }
    captured = measure(
        engine, "change_capture",
        lambda: work.quality.client.post(root + "/captures", headers=work.quality.headers,
                                         json=body),
        lambda value: require("impact_payload" in value and "capture" in value),
    )
    impact = cmd(work.quality, "change.impact.compute", captured["impact_payload"])
    impact_inputs = measure(
        engine, "change_impact_inputs",
        lambda: work.quality.client.post(root + "/inputs", headers=work.quality.headers,
                                         json=impact),
        lambda value: require(value["allowed"] is True and bool(value["required_source_read_set"])),
    )
    impact["source_read_set"] = impact_inputs["required_source_read_set"]
    impact_saved = measure(
        engine, "change_impact", lambda: post(work.quality, impact),
        lambda value: require(value["subject_revision"] == 2),
    )
    measure(
        engine, "change_impact_replay", lambda: post(work.quality, impact),
        lambda value: require(value["id"] == impact_saved["id"]),
    )

    payload = create_payload(work)
    payload["title"] += f" coverage performance {sample}"
    value, inputs = command(work, "change.request.create", payload)
    receipt = post(work.quality, value)
    assert receipt.status_code == 200, receipt.text
    publication_change_id = inputs["change_id"]
    response = work.quality.client.post(
        root + "/captures", headers=work.quality.headers,
        json={**body, "capture_key": str(uuid4()), "change_id": publication_change_id},
    )
    assert response.status_code == 200, response.text
    graph = GraphSnapshot.model_validate(response.json()["capture"]["graph"])
    with tenant_session(
        engine, work.setup.tenant, actor_id=work.quality.ctx.actor_id,
        requester_id=work.quality.ctx.requester_id, category_id=work.setup.category,
    ) as session:
        _, row = current_fixed(
            session, work.quality.ctx, work.setup.product, UUID(publication_change_id)
        )
        request = change_snapshot(row)
        scope, purpose = owner.fixed_seed(
            session, work.quality.ctx, work.setup.product, (*request.roots, *request.references)
        )
        basis = owner.inspect_basis(
            session, work.quality.ctx, work.setup.product, change_id=request.id, purpose=purpose
        )
        material = schemas.CoverageMaterial(
            schema_version="pdos-controlled-change-coverage-v1",
            scope=scope, purpose=purpose, change_id=request.id,
            origin_version_id=row.id, origin_revision=row.revision, owner_id=row.owner_id,
            visibility=row.visibility, publisher_id=work.quality.human, roots=request.roots,
            nodes=tuple(node.ref for node in graph.nodes),
            units=tuple(
                {"unit": f"object:{node.ref.identity}", "object_identity": node.ref.identity}
                for node in graph.nodes
            ),
            facets=tuple(
                {
                    "facet": facet,
                    "nodes": tuple(node.ref for node in graph.nodes),
                    "statement": "Synthetic fixed fixture enumeration; no production attestation",
                }
                for facet in schemas.FACETS
            ),
            closure_sha256=basis["closure_sha256"],
            valid_from=graph.captured_at,
            valid_until=graph.captured_at + timedelta(hours=1),
            nature="synthetic",
        )
    original = registered_original(
        work, material.model_dump(mode="json"),
        title=f"Synthetic complete coverage performance {sample}",
    )
    issuer = trust.configure(
        engine, work.professional_issuer, scope=scope,
        approvals=(schemas.OriginalApproval(source=original, material_sha256=digest(material)),),
    )
    publication = schemas.CoverageImport(
        project_id=scope.project_id, change_id=material.change_id, purpose=purpose,
        source=original, reason="Synthetic trusted fixed performance publication",
    )
    try:
        command_id, key = uuid4(), str(uuid4())
        return measure(
            engine, "coverage_publication",
            lambda: publish(work, issuer, publication, command_id, key),
            lambda value: require(
                value["operation"] == schemas.OPERATION
                and value["subject_revision"] == 1
                and value["subject_type"] == schemas.FAMILY
                and value["id"] not in identities
            ),
        )
    finally:
        trust.disable(engine, scope=scope)
