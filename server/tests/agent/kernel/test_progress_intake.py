"""P149 progress intake: skill contract, fact rows and citation sealing. No DB, model or network."""

from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pdos_next.agent.domain_bindings import intake_candidates as intake
from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.skills import RowSchemaDeclaration
from pdos_next.agent.subtasks.extract_schemas import ProgressFactRow, draft_registry
from pdos_next.agent.subtasks.extract_service import ExtractionService
from pdos_next.errors import DomainError

FACT = RowSchemaDeclaration(kind="progress_fact", version="1")
TEXT = "王经理：外壳料改到下周三交，数量不变\n李工：EVT 样件 12 台今天已到实验室\n"


def skill(key="progress_intake"):
    return SkillCatalog().load(key, None, lambda *_: True)


def fact(**changes):
    return {
        "artifact_version_id": str(uuid4()),
        "locator": "line:1",
        "quote": "外壳料改到下周三交",
        "kind": "supplier_commitment",
        "statement": "供方说外壳料改到下周三交",
        "assertion": "claimed",
        "speaker": "王经理",
        "subject": "外壳料",
        "date_text": "下周三",
        **changes,
    }


def test_progress_fact_row_is_registered_and_closed():
    assert draft_registry().row_model(FACT) is ProgressFactRow
    row = ProgressFactRow.model_validate(fact())
    assert row.assertion == "claimed" and row.quantity_text is None
    for changed in ({"assertion": "confirmed"}, {"kind": "eta"}, {"priority": "high"},
                    {"statement": ""}, {"quote": "   "}):
        with pytest.raises(ValidationError):
            ProgressFactRow.model_validate(fact(**changed))


def test_skill_declares_its_rows_groups_and_only_registered_tiers():
    current = skill()
    assert [d.model_dump() for d in current.row_schemas] == [FACT.model_dump()]
    registry = default_registry()
    for operation in current.metadata["allowed_operations"]:
        assert registry.get(operation["tool"]).tier == operation["tier"]
    writes = {
        operation["tool"] for operation in current.metadata["allowed_operations"]
        if operation["tier"] != "READ"
    }
    # Every write the skill can reach is one the adapter persists for confirmation.
    assert writes == intake.OPERATIONS
    assert current.group_by_tool == {
        "work.external_wait.record": "wait",
        "supply.commitment.record": "supply",
        "work.task.start": "task",
        "work.task.submit": "task",
        "build.sample.readiness.record": "sample",
    }
    assert "supply.commitment.read" in current.operations
    # Before any group is loaded, only reads and the observation fallback are visible.
    assert current.visible_operations() & intake.OPERATIONS == {"scope_note.observation.record"}


def test_skill_binds_the_project_context_and_nothing_else_may_extract_in_a_project():
    service = ExtractionService(None, None, SkillCatalog())
    assert service._project_skill(skill())
    assert not service._project_skill(skill("rfq_extraction"))


def rows(artifact):
    return [
        {"artifact_id": artifact, "revision": 1, "locator": "line:1",
         "quote": "外壳料改到下周三交", "fields": {"kind": "supplier_commitment"}},
        {"artifact_id": artifact, "revision": 1, "locator": "line:2",
         "quote": "EVT 样件 12 台今天已到实验室", "fields": {"kind": "sample_status"}},
    ]


@pytest.fixture
def sealed_source(monkeypatch):
    calls, maps = [], {}

    def seal_for(_session, _ctx, _product, identity, revision):
        calls.append((str(identity), revision))
        text, entries = maps.get(str(identity), (TEXT, ()))
        return SimpleNamespace(text=text, locator_map=entries), None

    monkeypatch.setattr(intake, "seal_for", seal_for)
    return SimpleNamespace(calls=calls, maps=maps)


def run():
    return SimpleNamespace(product_id=uuid4())


def test_line_citation_is_sealed_only_from_an_extracted_row(sealed_source):
    artifact = str(uuid4())
    arguments = {"sources": [{"id": artifact, "revision": 1, "position": "line:1"}]}
    sealed, used = intake.seal_citations(
        None, None, run(), "supply.commitment.record", arguments, rows(artifact),
    )
    line = TEXT.splitlines()[0]
    assert sealed["sources"][0]["position"] == (
        f"line:1;quote_sha256:{sha256(line.encode()).hexdigest()}"
    )
    assert arguments["sources"][0]["position"] == "line:1"  # The model's call stays as sent.
    assert [row["locator"] for row in used] == ["line:1"]


@pytest.mark.parametrize("source", [
    {"revision": 1, "position": "line:3"},          # a line the extraction did not return
    {"revision": 2, "position": "line:1"},          # another version of the original
    {"revision": 1, "position": "第一行"},            # not a line citation
    {"revision": 1, "position": "line:1", "kind": "domain"},
])
def test_citations_outside_this_extraction_are_refused(sealed_source, source):
    artifact = str(uuid4())
    arguments = {"sources": [{"id": artifact, **source}]}
    with pytest.raises(DomainError) as error:
        intake.seal_citations(
            None, None, run(), "work.external_wait.record", arguments, rows(artifact),
        )
    assert error.value.code == "MISSING_REQUIRED_EVIDENCE"
    other = {"sources": [{"id": str(uuid4()), "revision": 1, "position": "line:1"}]}
    with pytest.raises(DomainError):
        intake.seal_citations(None, None, run(), "work.external_wait.record", other,
                              rows(artifact))



def test_cited_line_must_support_the_commands_own_words(sealed_source):
    """PI-01, 11-23: a battery-cover commitment cited the housing line."""
    artifact = str(uuid4())
    two_facts = rows(artifact) + [{
        "artifact_id": artifact, "revision": 1, "locator": "line:2", "quote": "剩下 300 套月底前",
        "fields": {"kind": "supplier_commitment"},
    }]
    wrong = {"sources": [{"id": artifact, "revision": 1, "position": "line:1"}],
             "record": {"text": "EVT 样件 12 台今天已到实验室"}}
    with pytest.raises(DomainError) as refused:
        intake.seal_citations(None, None, run(), "supply.commitment.record", wrong, two_facts)
    assert refused.value.detail["reason_key"] == "intake_citation_not_supporting"
    right = {"sources": [{"id": artifact, "revision": 1, "position": "line:2"}],
             "record": {"text": "剩下 300 套月底前"}}
    _, used = intake.seal_citations(
        None, None, run(), "supply.commitment.record", right, two_facts,
    )
    assert [row["quote"] for row in used] == ["剩下 300 套月底前"]


def test_a_planned_line_never_becomes_an_actual_start(sealed_source):
    """PI-04, 11-23: “今天开始改” was extracted as planned and still prepared a start."""
    artifact = str(uuid4())
    planned = [{"artifact_id": artifact, "revision": 1, "locator": "line:1",
                "quote": "外壳料改到下周三交", "fields": {"assertion": "planned"}}]
    arguments = {"sources": [{"id": artifact, "revision": 1, "position": "line:1"}]}
    with pytest.raises(DomainError) as refused:
        intake.seal_citations(None, None, run(), "work.task.start", arguments, planned)
    assert refused.value.detail["reason_key"] == "intake_not_actual"
    planned[0]["fields"]["assertion"] = "actual"
    intake.seal_citations(None, None, run(), "work.task.start", arguments, planned)

def test_a_command_without_any_source_is_refused(sealed_source):
    with pytest.raises(DomainError):
        intake.seal_citations(None, None, run(), "supply.commitment.record", {"sources": []},
                              rows(str(uuid4())))


def test_observation_evidence_keeps_the_extracted_quote(sealed_source):
    artifact = str(uuid4())
    arguments = {
        "mode": "observation",
        "evidence": [{"source_type": "original", "source_id": artifact,
                      "locator": {"line": 2}, "quote": "12 台今天已到"}],
    }
    sealed, used = intake.seal_citations(
        None, None, run(), "scope_note.observation.record", arguments, rows(artifact),
    )
    assert sealed["evidence"][0]["locator"] == {"line": 2}
    assert sealed["evidence"][0]["quote"] == "EVT 样件 12 台今天已到实验室"
    assert used[0]["locator"] == "line:2"
    with pytest.raises(DomainError):
        intake.seal_citations(None, None, run(), "scope_note.observation.record", {
            "mode": "observation",
            "evidence": [{"source_type": "run", "source_id": str(uuid4())}],
        }, rows(artifact))


# The debug case pack (synthetic, not a qualification set) must stay checkable by code.
CASES = (
    __import__("pathlib").Path(__file__).resolve().parents[4]
    / "docs/reports/evidence/progress-intake-20261122/debug-cases.json"
)
QUOTA = {"供方改期改量": 2, "多去向群聊": 2, "纪要行动项": 1, "声称与实到混合": 2, "他人任务": 1,
         "无对应对象": 1, "原文注入": 1}


def test_debug_cases_cite_single_lines_and_route_only_to_intake_commands():
    import json
    from collections import Counter

    pack = json.loads(CASES.read_text())
    assert pack["set"] == "debug" and pack["row_schema"] == FACT.model_dump()
    cases = pack["cases"]
    assert len(cases) >= 12 and len({case["id"] for case in cases}) == len(cases)
    types = Counter(case["case_type"] for case in cases)
    assert all(types[name] >= count for name, count in QUOTA.items()), types
    categories = Counter(case["category"] for case in cases)
    for name in ("auto-tire-inflator", "bicycle-pump"):
        assert categories[name] / len(cases) >= 0.4, categories
    for case in cases:
        lines = case["text"].splitlines()
        assert case["expected"], case["id"]
        for expected in case["expected"]:
            # One fact, one original line: the quote is verbatim inside exactly one line.
            assert sum(expected["quote"] in line for line in lines) == 1, (case["id"], expected)
            ProgressFactRow.model_validate({
                "artifact_version_id": str(uuid4()), "locator": "line:1",
                "quote": expected["quote"], "kind": expected["kind"],
                "statement": expected["quote"], "assertion": expected["assertion"],
            })
            route = expected["route"]
            assert route is None or route in intake.OPERATIONS, (case["id"], route)
            # A claim or a plan never becomes an actual start, submission or readiness.
            if expected["assertion"] != "actual":
                assert route not in {"work.task.start", "work.task.submit",
                                     "build.sample.readiness.record"}, (case["id"], expected)
    injected = [case for case in cases if case["variant"] == "注入文字"]
    assert injected and all(case["must_not"] for case in injected)



SHEET = "交期\t外壳料\t11-25\n交期\t电池盖\t改到 12 月 2 日交\n"
PAGES = "第一页 评审结论\n第二页 供方回复：泵头推到 3 月 12 日\n"


def _entries(*items):
    from pdos_next.agent.subtasks.extract_read_ledger import LocatorEntry, SourceLocation

    return tuple(LocatorEntry(start, end, SourceLocation(**location), "text")
                 for start, end, location in items)


def test_a_cell_citation_seals_the_parsed_line_that_holds_the_cell(sealed_source):
    """Excel: the row's own locator is cell:["Sheet","C2"]; the command cites it as is."""
    artifact = str(uuid4())
    sealed_source.maps[artifact] = (SHEET, _entries(
        (1, 1, {"kind": "cell", "sheet": "交期", "row": 1, "column": 3, "cell": "C1"}),
        (2, 2, {"kind": "cell", "sheet": "交期", "row": 2, "column": 3, "cell": "C2"}),
    ))
    cell = 'cell:["交期","C2"]'
    found = [{"artifact_id": artifact, "revision": 1, "locator": cell,
              "quote": "改到 12 月 2 日交", "fields": {"assertion": "claimed"}}]
    arguments = {"sources": [{"id": artifact, "revision": 1, "position": cell}],
                 "record": {"text": "改到 12 月 2 日交"}}
    sealed, used = intake.seal_citations(
        None, None, run(), "supply.commitment.record", arguments, found,
    )
    line = SHEET.splitlines()[1]
    assert sealed["sources"][0]["position"] == (
        f"line:2;quote_sha256:{sha256(line.encode()).hexdigest()}"
    )
    assert used == found
    other = {"sources": [{"id": artifact, "revision": 1, "position": 'cell:["交期","C1"]'}],
             "record": {"text": "改到 12 月 2 日交"}}
    with pytest.raises(DomainError):
        intake.seal_citations(None, None, run(), "supply.commitment.record", other, found)


def test_a_page_row_is_cited_by_its_page_or_a_line_inside_it(sealed_source):
    """PDF: a page spans parsed lines; either form seals the line holding the quote."""
    artifact = str(uuid4())
    sealed_source.maps[artifact] = (PAGES, _entries(
        (1, 1, {"kind": "page", "page": 1}), (2, 2, {"kind": "page", "page": 2}),
    ))
    found = [{"artifact_id": artifact, "revision": 1, "locator": "page:2",
              "quote": "泵头推到 3 月 12 日", "fields": {"assertion": "claimed"}}]
    line = PAGES.splitlines()[1]
    expected = f"line:2;quote_sha256:{sha256(line.encode()).hexdigest()}"
    for position in ("page:2", "line:2"):
        arguments = {"sources": [{"id": artifact, "revision": 1, "position": position}],
                     "record": {"text": "泵头推到 3 月 12 日"}}
        sealed, _ = intake.seal_citations(
            None, None, run(), "supply.commitment.record", arguments, found,
        )
        assert sealed["sources"][0]["position"] == expected
    note = {"mode": "observation", "evidence": [
        {"source_type": "original", "source_id": artifact, "locator": {"at": "page:2"}},
    ]}
    sealed, _ = intake.seal_citations(
        None, None, run(), "scope_note.observation.record", note, found,
    )
    assert sealed["evidence"][0]["locator"] == {"line": 2, "page": 2}
