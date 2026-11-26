"""Synthetic graph batching and literal projection checks for the intake fast path."""

import json
from threading import Barrier
from time import perf_counter
from uuid import uuid4

import pytest

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.context_budget import estimate_tokens
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.kernel.types import ModelTurn, ToolCall
from pdos_next.agent.subtasks.extracted_progress import SUPPLY, _decisions, _payload
from pdos_next.agent.subtasks.extracted_progress_summary import GOALS
from pdos_next.errors import DomainError
from tests.agent.kernel import pure_graph
from tests.agent.kernel.test_graph import Host, final, scope


@pytest.mark.parametrize(("complete", "known_supplier"), [
    (True, False), (True, True), (False, False),
])
def test_intake_extract_and_project_reads_share_one_batch_before_candidate(
    complete, known_supplier, isolated_profiles,
):
    from pdos_next.agent.subtasks.extract_profile import ExtractTask
    from pdos_next.agent.subtasks.extract_schemas import ProgressFactRow, RowSchemaDeclaration
    from pdos_next.agent.subtasks.extract_service import _child_instructions
    from tests.agent.kernel.test_extract_dispatch import run_graph, seal
    from tests.agent.kernel.test_progress_intake import skill

    barrier = Barrier(2 if known_supplier else 4)
    quote = "外壳料交期改到12月2日，数量不变"
    original = seal(quote + "\n供应商进度表")
    artifact = original.artifact_id
    package = skill()
    declaration = RowSchemaDeclaration(kind="progress_fact", version="1")
    task = ExtractTask(declaration, ProgressFactRow, package.key, package.version, package.digest,
                       _child_instructions(package, declaration), None)
    class MeasuredHost(Host):
        def __init__(self, turns):
            super().__init__(turns)
            self.input_sizes = []
            self.output_sizes = []

        def model(self, bound, **request):
            turn = super().model(bound, **request)
            parts = {key: request[key] for key in ("tools", "messages", "output_schema")}
            self.input_sizes.append(estimate_tokens(request["system"]) + estimate_tokens(
                json.dumps(parts, separators=(",", ":"), ensure_ascii=False)
            ))
            response = turn.structured or [c.model_dump(mode="json") for c in turn.calls]
            self.output_sizes.append(estimate_tokens(json.dumps(
                response, separators=(",", ":"), ensure_ascii=False,
            )))
            return turn

    child = MeasuredHost([
        ModelTurn(calls=(ToolCall(id="page", name="evidence.artifact.read", arguments={
            "artifact_version_id": artifact, "page_size": 200 if complete else 1,
        }),)),
        ModelTurn(structured={
            "status": "completed", "summary": "一条供方承诺", "questions": [], "unfinished": [],
            "result": {"rows": [{"artifact_version_id": artifact, "locator": "line:1",
                                 "quote": quote, "statement": quote, "assertion": "claimed",
                                 "kind": "supplier_commitment", "date_text": "12月2日"}]},
        }),
    ])
    ref = {"call_id": str(uuid4()), "row_index": 0}
    target, build, material = (str(uuid4()) for _ in range(3))
    compact = {"extraction_ref": ref, "action": "revise", "target_id": target,
               "promised_at": "2026-12-02T09:00:00+08:00", "original_timezone": "Asia/Shanghai"}

    class ProjectHost(MeasuredHost):
        def qualified(self, *_):
            return True  # Even a qualified tenant must confirm this form.

        def read(self, bound, spec, arguments, intent_key):
            if arguments.get("state") != "in_progress":
                barrier.wait(timeout=5)
            if spec.name == "evidence.extract":
                (rows, rejected), ledger = run_graph(child, original, bound_task=task)
                assert not rejected and len(rows) == 1
                return {
                    "row_schema": arguments["row_schema"], "project_id": str(bound.project_id),
                    "skill": {"key": "progress_intake"},
                    "execution_ref": {"call_id": ref["call_id"]},
                    "failures": [], "rejected": rejected, "rows": rows,
                    "coverage": [ledger.coverage(artifact)],
                }
            scope_ids = {"project_id": str(bound.project_id), "product_id": str(bound.product_id)}
            if spec.name == "supply.commitment.read":
                return {**scope_ids, "has_more_builds": False, "builds": [{
                    "build": {"id": build, "revision": 2, "name": "EVT"},
                    "lines": [{"material_id": material, "name": "外壳料", "unit": "套"}],
                    "commitments": [{"commitment_id": target, "revision": 1, "state": "open",
                                     "material_id": material, "material_name": "外壳料",
                                     "quantity": "20", "unit": "套", "promised_at": None}],
                    "has_more": False,
                }]}
            return {**scope_ids, "items": [], "has_more": False, "next_cursor": None}

        def prepare(self, bound, spec, args, intent):
            super().prepare(bound, spec, args, intent)
            return {"state": "candidate", "requires_human": True, "event_id": str(uuid4()),
                    "intake_rows": [{**ref, "native_text": True}],
                    "command": {"operation": spec.name, "source_read_set": [
                        {"artifact_id": artifact, "expected_revision": 1},
                    ]}}

    reads = {
        "evidence.extract": {"row_schema": {"kind": "progress_fact", "version": "1"}},
        "work.task.read": {"state": "accepted", "page_size": 10},
        "work.external_wait.read": {"state": "open", "page_size": 10},
        "supply.commitment.read": {},
    }
    if known_supplier:
        reads = {name: args for name, args in reads.items()
                 if name in {"evidence.extract", "supply.commitment.read"}}
    else:
        reads["ongoing"] = {"state": "in_progress", "page_size": 10}
    groups = ("supply",) if known_supplier else ("supply", "task", "wait")
    host = ProjectHost([
        ModelTurn(calls=(
            *(ToolCall(id=name, name="work.task.read" if name == "ongoing" else name,
                       arguments=args) for name, args in reads.items()),
            *(ToolCall(id=group, name="skill.load", arguments={"name": "progress_intake/" + group})
              for group in groups),
        )),
        ModelTurn(calls=(ToolCall(id="candidate", name=SUPPLY, arguments=compact),)),
        final(),
    ])
    started = perf_counter()
    state = pure_graph.execute(
        AgentKernel(host, default_registry()), scope(project_id=uuid4(), product_id=uuid4()),
        preload=("progress_intake",), goal=sorted(GOALS)[0],
    )
    assert [name for name, _ in host.prepared] == [SUPPLY]
    assert not host.writes and state["output"]["status"] == "completed"
    assert len(host.prefixes) == state["turns"] == (2 if complete else 3)
    if complete:
        assert "备好 1 项候选" in state["output"]["summary"]
    for label, model in (("main", host), ("extract", child)):
        print(label, "complete", complete, "supplier_only", known_supplier,
              "input", model.input_sizes, "output", model.output_sizes)
    print("scripted_seconds", complete, known_supplier, round(perf_counter() - started, 3))


@pytest.mark.parametrize(("literal", "expected"), [
    ("12 套", ("12", "套")), ("2.50 kg", ("2.50", "kg")),
    ("先 12 套、余 5 套", (None, None)), (None, (None, None)),
])
def test_supply_create_projects_only_a_single_literal_quantity(literal, expected):
    args = {"action": "create", "target_id": str(uuid4()), "original_timezone": "Asia/Shanghai"}
    row = {"artifact_id": str(uuid4()), "revision": 1, "locator": "line:1", "quote": "source",
           "fields": {"speaker": "Supplier", "quantity_text": literal, "statement": "claim"}}
    value = _payload(SUPPLY, uuid4(), args, _decisions(SUPPLY, args), row,
                     {"id": str(uuid4()), "revision": 2})["record"]
    assert (value["quantity"], value["unit"]) == expected
    assert value["supplier_ref"] == "Supplier" and value["expected_build_revision"] == 2
    if expected[0] is not None:
        decisions = _decisions(SUPPLY, {**args, "quantity": "999"})
        with pytest.raises(DomainError, match="单一数量"):
            _payload(SUPPLY, uuid4(), args, decisions, row, {"id": str(uuid4()), "revision": 2})


def test_wait_details_preserve_unchanged_schedule_fields():
    from pdos_next.agent.subtasks.extracted_progress import WAIT

    row = {"artifact_id": str(uuid4()), "revision": 1, "locator": "line:1",
           "quote": "等签收", "fields": {"statement": "签收后关闭"}}
    args = {"action": "details", "target_id": str(uuid4()), "closure_condition": "签收"}
    old = {"revision": 3, "title": "等待回件", "blocking": True, "next_check_at": None,
           "original_timezone": "Asia/Shanghai", "calendar": {"calendar_key": "shift"}}
    record = _payload(WAIT, uuid4(), args, _decisions(WAIT, args), row, old)["record"]
    assert record == {**{k: v for k, v in old.items() if k != "revision"},
                      "action": "details", "closure_condition": "签收"}


def test_round_four_single_row_argument_sizes():
    """Compare equivalent model inputs. The archived domain payloads also contain server fields."""
    from collections import Counter
    from pathlib import Path

    from pdos_next.agent.subtasks.extracted_progress import KINDS, START, WAIT

    directory = (Path(__file__).resolve().parents[4] / "docs/reports/evidence"
                 / "progress-intake-20261122/runs")
    counts = Counter()
    for path in sorted(directory.glob("*.round4.json")):
        run = json.loads(path.read_text())
        for item in run["candidates"]:
            operation = item["operation"]
            if operation not in KINDS or len(item["facts"]) != 1:
                continue
            payload, fact = item["payload"], item["facts"][0]
            index, row = next((i, r) for i, r in enumerate(run["rows"])
                              if r["quote"] == fact["quote"] and r["kind"] == fact["kind"])
            # Historical traces omit the extract call ID. Its 36-byte wire size is fixed.
            compact = {"extraction_ref": {"call_id": run["run_id"], "row_index": index}}
            legacy = {"sources": [{"id": fact["artifact_id"], "position": row["locator"],
                                   "revision": fact["revision"]}]}
            if operation in (START, WAIT):
                legacy.update(project_id=payload["project_id"], reason=payload["reason"])
            if operation == START:
                for key in ("actual_at", "original_timezone"):
                    legacy[key] = compact[key] = payload[key]
                legacy["task"] = payload["task"]
                compact["target_id"] = payload["task"]["id"]
            else:
                record = payload["record"]
                action = record["action"]
                old = {k: v for k, v in record.items() if v is not None}
                legacy["record"] = old
                compact["action"] = action
                if operation == SUPPLY:
                    old["promised_at"] = record["promised_at"]
                    compact["target_id"] = (record["material_id"] if action == "create"
                                            else payload["commitment"]["id"])
                    if action == "revise":
                        legacy["commitment"] = payload["commitment"]
                    if action == "create" and record["supplier_ref"] != row.get("speaker"):
                        compact["supplier_ref"] = record["supplier_ref"]
                    if record.get("quantity") is not None:
                        # Conservative: retain model-specified quantities in the estimate.
                        compact.update(quantity=record["quantity"], unit=record["unit"])
                elif action == "create":
                    old["next_check_at"] = record["next_check_at"]
                    for key in ("target", "blocking", "closure_condition"):
                        compact[key] = record[key]
                else:
                    legacy["wait"] = payload["wait"]
                    compact["target_id"] = payload["wait"]["id"]
                for key in ("original_timezone", "promised_at", "next_check_at"):
                    if record.get(key) is not None:
                        compact[key] = record[key]
            _decisions(operation, compact)
            counts["candidates"] += 1
            for label, args in (("legacy", legacy), ("compact", compact)):
                encoded = json.dumps(args, separators=(",", ":"), ensure_ascii=False)
                counts[label + "_bytes"] += len(encoded.encode())
                counts[label + "_tokens"] += estimate_tokens(encoded)
    assert counts["candidates"] == 16 and counts["compact_tokens"] < counts["legacy_tokens"]
    print(dict(counts))


@pytest.mark.parametrize("operation", [SUPPLY, "work.external_wait.record", "work.task.start",
                                       "work.task.submit"])
def test_native_tool_discloses_short_and_legacy_shapes(operation):
    from jsonschema import Draft202012Validator

    from pdos_next.core.contracts import PAYLOADS

    original = PAYLOADS[operation].model_json_schema()
    native = default_registry().get(operation).input_schema
    check = Draft202012Validator(native)
    Draft202012Validator.check_schema(native)
    ref = {"call_id": str(uuid4()), "row_index": 0}
    args = {"target_id": str(uuid4()), "extraction_ref": ref, "original_timezone": "Asia/Shanghai"}
    if operation in (SUPPLY, "work.external_wait.record"):
        args["action"] = "revise" if operation == SUPPLY else "commitment"
    else:
        args["actual_at"] = "2026-11-24T12:30:00+08:00"
        if operation == "work.task.submit":
            args["outcomes"] = {"drawing": "present"}
    check.validate(args)
    assert not check.is_valid({**args, "sources": []})
    assert not check.is_valid({**args, "extraction_ref": {**ref, "row_index": -1}})
    assert not Draft202012Validator(original).is_valid(args)
    assert not check.is_valid({}), "Legacy required fields still apply"


def test_server_finish_matches_the_two_standard_intake_actions():
    import re
    from pathlib import Path

    web = Path(__file__).resolve().parents[4] / "web/src/lib/progress-intake.ts"
    goals = re.findall(r'const (?:DISCUSSION|INTAKE)_GOAL = "([^"]+)";', web.read_text())
    assert len(goals) == 2 and set(goals) == GOALS


def test_summary_requires_all_bound_artifacts_and_unique_rows():
    from copy import deepcopy

    from pdos_next.agent.subtasks.extracted_progress_summary import summary

    project, artifact, call = (str(uuid4()) for _ in range(3))
    extraction = {
        "project_id": project, "row_schema": {"kind": "progress_fact", "version": "1"},
        "skill": {"key": "progress_intake"}, "failures": [], "rejected": [],
        "execution_ref": {"call_id": call},
        "rows": [{"artifact_id": artifact, "revision": 1, "fields": {"assertion": "planned"}}],
        "coverage": [{"artifact_id": artifact, "revision": 1,
                      "parsed_text": {"fully_read": True},
                      "original_locations": {"fully_read": True}}],
    }
    operation = "scope_note.observation.record"
    candidate = {
        "event_id": str(uuid4()), "state": "candidate", "requires_human": True,
        "command": {"operation": operation, "source_read_set": [
            {"artifact_id": artifact, "expected_revision": 1}]},
        "intake_rows": [{"call_id": call, "row_index": 0, "native_text": False}],
    }

    def finish(result, *cards):
        return summary([
            {"tool": "evidence.extract", "tier": "READ", "value": result},
            *({"tool": operation, "tier": "T0", "value": card} for card in cards),
        ], project)

    assert "未核实观察" in finish(extraction, candidate)["summary"]
    assert finish(extraction, candidate, {**candidate, "event_id": str(uuid4())}) is None
    assert finish(extraction, {**candidate, "intake_rows": candidate["intake_rows"] * 2}) is None
    assert finish({**extraction, "rows": extraction["rows"] * 2}, candidate) is None
    assert finish({**extraction, "failures": [{"code": "source_not_parsed"}]}, candidate) is None
    assert finish({**extraction, "rejected": [{"index": 1}]}, candidate) is None
    subset = deepcopy(candidate)
    subset["command"]["source_read_set"].append(
        {"artifact_id": str(uuid4()), "expected_revision": 1}
    )
    assert finish(extraction, subset) is None
    incomplete = deepcopy(extraction)
    incomplete["coverage"][0]["original_locations"]["fully_read"] = False
    assert finish(incomplete, candidate) is None
