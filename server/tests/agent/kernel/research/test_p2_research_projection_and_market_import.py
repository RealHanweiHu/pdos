"""Offline tests for P212: research_ref projection & deterministic CSV/XLSX market table import."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import jsonschema
import pytest

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.session.conversation_acl import EVIDENCE, collect_call
from pdos_next.agent.subtasks import research_knowledge as rk
from pdos_next.domain.categories.preproject.category_schemas import KnowledgeAdd
from pdos_next.domain.categories.preproject.market_import import (
    _csv_table,
    _xlsx_table,
    parse_market_table,
)
from pdos_next.errors import DomainError


class _FakeSession:
    def __init__(self, *, calls=(), snapshots=(), model_call=None):
        self._calls = list(calls)
        self._snapshots = list(snapshots)
        self._model_call = model_call

    def get(self, model_cls, ident):
        if self._model_call is not None and self._model_call.id == ident:
            return self._model_call
        return None

    def scalars(self, query):
        sql = str(query)
        if "public_web_snapshots" in sql:
            return list(self._snapshots)
        return list(self._calls)


def _run(*, private_context=False, category_id=None):
    return SimpleNamespace(
        id=uuid4(),
        tenant_id=uuid4(),
        requester_id=uuid4(),
        writer_id=uuid4(),
        session_id=uuid4(),
        category_id=category_id if category_id is not None else uuid4(),
        product_id=None,
        proposal_id=None,
        project_id=None,
        cancel_epoch=1,
        private_context=private_context,
        data_categories=(),
        customer_identities=(),
        versions={},
        trigger="user",
    )


def _patch_historical_read(monkeypatch, isolation="main"):
    monkeypatch.setattr(
        rk,
        "_historical_read",
        lambda session, scope, call_id, version, deny=None: (
            None,
            None,
            SimpleNamespace(isolation=isolation),
            None,
        ),
    )


# --- 1. Tool schema & candidate_argument_keys ---


def test_knowledge_add_dual_schema_and_forced_candidate_key():
    registry = default_registry()
    spec = registry.get("category.knowledge.add")
    assert spec.candidate_argument_keys == frozenset({"research_ref"})

    short_payload = {
        "research_ref": {"job_id": str(uuid4()), "row_ids": [str(uuid4())]},
        "kind": "competitor",
        "brand": "Xiaomi",
        "model": "MJCQB06QW",
        "nature": "claimed",
    }
    jsonschema.validate(short_payload, spec.input_schema)

    full_payload = {
        "kind": "voice",
        "content": {
            "label": "续航不足",
            "representative_refs": [],
            "source_platform": "amazon_us",
        },
        "regions": ["US"],
        "source_refs": [],
    }
    jsonschema.validate(full_payload, spec.input_schema)

    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {
                "research_ref": {"job_id": str(uuid4())},
                "kind": "competitor",
                "content": {"brand": "X", "model": "Y"},
            },
            spec.input_schema,
        )


# --- 2. project_research_knowledge ---


def test_project_research_knowledge_competitor_voice_and_regulation(monkeypatch):
    _patch_historical_read(monkeypatch)
    run = _run()
    job_id = uuid4()
    snap_id = uuid4()
    param_id = uuid4()
    row1_id, row2_id = uuid4(), uuid4()

    fanout_call = SimpleNamespace(
        id=uuid4(),
        created_at=datetime.now(UTC),
        result={
            "job_id": str(job_id),
            "ledger": [
                {
                    "row_id": str(row1_id),
                    "status": "ok",
                    "brand": "Xiaomi",
                    "model": "MJCQB06QW",
                    "parameter_id": str(param_id),
                    "parameter_version": 2,
                    "value": "150",
                    "unit": "psi",
                    "condition": "205/55 R16",
                    "quote": "Max inflation pressure 150 psi (10.3 bar).",
                    "snapshot_id": str(snap_id),
                },
                {
                    "row_id": str(row2_id),
                    "status": "ok",
                    "brand": "Xiaomi",
                    "model": "MJCQB06QW",
                    "free_key": "battery",
                    "value": "2000 mAh",
                    "quote": "Built-in 2000 mAh lithium battery pack.",
                    "snapshot_id": str(snap_id),
                },
            ],
        },
    )
    snap = SimpleNamespace(
        id=snap_id,
        tenant_id=run.tenant_id,
        category_id=run.category_id,
        visibility="category",
        provider="firecrawl",
    )
    session = _FakeSession(calls=[fanout_call], snapshots=[snap])

    # Competitor with mapped metric + free_key observation + price auto-ref
    projected_comp = rk.project_research_knowledge(
        session,
        run,
        {
            "research_ref": {"job_id": str(job_id)},
            "kind": "competitor",
            "nature": "claimed",
            "regions": ["CN"],
            "prices": [{"amount": "199", "currency": "CNY", "price_type": "retail"}],
        },
    )
    validated_comp = KnowledgeAdd.model_validate(projected_comp)
    assert validated_comp.kind == "competitor"
    assert validated_comp.content["brand"] == "Xiaomi"
    assert validated_comp.content["model"] == "MJCQB06QW"
    assert len(validated_comp.content["metrics"]) == 1
    assert validated_comp.content["metrics"][0]["parameter_id"] == str(param_id)
    assert validated_comp.content["metrics"][0]["source_ref"]["id"] == str(snap_id)
    assert "battery: 2000 mAh" in validated_comp.content["observation"]
    assert validated_comp.content["prices"][0]["source_ref"]["id"] == str(snap_id)
    assert len(validated_comp.source_refs) == 2

    # Voice
    projected_voice = rk.project_research_knowledge(
        session,
        run,
        {
            "research_ref": {"job_id": str(job_id), "row_ids": [str(row2_id)]},
            "kind": "voice",
            "label": "电池续航",
            "source_platform": "reddit",
            "regions": ["US"],
        },
    )
    validated_voice = KnowledgeAdd.model_validate(projected_voice)
    assert validated_voice.content["label"] == "电池续航"
    assert validated_voice.content["source_platform"] == "reddit"
    assert len(validated_voice.content["representative_refs"]) == 1

    # Regulation
    projected_reg = rk.project_research_knowledge(
        session,
        run,
        {
            "research_ref": {"job_id": str(job_id), "row_ids": [str(row1_id)]},
            "kind": "regulation",
            "instrument": "EU 2023/1542",
            "region": "EU",
            "applicability": "便携电池充气泵",
            "requirement_kind": "statutory",
        },
    )
    validated_reg = KnowledgeAdd.model_validate(projected_reg)
    assert validated_reg.content["instrument"] == "EU 2023/1542"
    assert validated_reg.regions == ["EU"]
    assert len(validated_reg.content["material"]["ledger_rows"]) == 1


def test_project_research_knowledge_rejects_unregistered_private_and_mismatch(monkeypatch):
    _patch_historical_read(monkeypatch)
    run = _run()
    job_id = uuid4()
    snap_id = uuid4()
    row_id = uuid4()
    fanout_call = SimpleNamespace(
        id=uuid4(),
        created_at=datetime.now(UTC),
        result={
            "job_id": str(job_id),
            "ledger": [
                {
                    "row_id": str(row_id),
                    "status": "ok",
                    "brand": "Xiaomi",
                    "model": "MJCQB06QW",
                    "quote": "Max 150 psi",
                    "snapshot_id": str(snap_id),
                }
            ],
        },
    )

    # 1. Private context refused 403
    private_run = _run(private_context=True)
    with pytest.raises(DomainError) as err:
        rk.project_research_knowledge(
            _FakeSession(),
            private_run,
            {"research_ref": {"job_id": str(job_id)}, "kind": "competitor"},
        )
    assert err.value.code == "FORBIDDEN_SCOPE"
    assert err.value.status == 403

    # 2. Unregistered snapshot refused with unregistered_snapshot_ids
    with pytest.raises(DomainError) as err:
        rk.project_research_knowledge(
            _FakeSession(calls=[fanout_call], snapshots=[]),
            run,
            {"research_ref": {"job_id": str(job_id)}, "kind": "competitor"},
        )
    assert err.value.code == "VALIDATION_FAILED"
    assert err.value.detail["unregistered_snapshot_ids"] == [str(snap_id)]

    # 3. Missing row_id refused
    snap = SimpleNamespace(
        id=snap_id,
        tenant_id=run.tenant_id,
        category_id=run.category_id,
        visibility="category",
        provider="tavily",
    )
    with pytest.raises(DomainError) as err:
        rk.project_research_knowledge(
            _FakeSession(calls=[fanout_call], snapshots=[snap]),
            run,
            {
                "research_ref": {"job_id": str(job_id), "row_ids": [str(uuid4())]},
                "kind": "competitor",
            },
        )
    assert err.value.code == "VALIDATION_FAILED"
    assert "missing_row_ids" in err.value.detail

    # 4. Brand mismatch refused
    with pytest.raises(DomainError) as err:
        rk.project_research_knowledge(
            _FakeSession(calls=[fanout_call], snapshots=[snap]),
            run,
            {
                "research_ref": {"job_id": str(job_id), "row_ids": [str(row_id)]},
                "kind": "competitor",
                "brand": "Bosch",
            },
        )
    assert err.value.code == "VALIDATION_FAILED"


# --- 3. Deterministic CSV / XLSX market table import ---


def test_parse_market_table_competitor_csv_and_xlsx():
    artifact_id = uuid4()
    param_id = uuid4()
    csv_lines = [
        "Brand,Model,Price,Currency,Region,Channel,Observed On,Max Pressure,Rating,Notes",
        "Xiaomi,MJCQB06QW,$49.99,,US,Amazon,2026-11-20,150,4.6,Best seller",
        "Bosch,EasyPump,EUR 64.50,,EU,Retail,bad-date,150,4.5,Compact",
        "NoModelBrand,,¥199,CNY,CN,JD,2026-11-20,140,4.4,Skipped missing model",
        "Anker,PumpX,TBD,USD,US,Amazon,2026-11-21,120,4.2,Invalid price stays empty",
    ]
    table = _csv_table(csv_lines)
    table.artifact_id = artifact_id
    table.artifact_revision = 3

    preview = parse_market_table(
        table,
        mode="competitor",
        parameter_columns=[
            {
                "column_name": "Max Pressure",
                "parameter_id": param_id,
                "parameter_version": 1,
                "unit": "psi",
                "condition_note": "no-load",
                "nature": "claimed",
            }
        ],
        raw_lines=csv_lines,
        source_visibility="category",
    )

    assert preview["format"] == "csv"
    assert preview["sheets"] == []
    assert preview["source_visibility"] == "category"
    assert preview["summary"] == {
        "total_rows": 4,
        "imported_rows": 3,
        "skipped_rows": 1,
        "truncated": False,
    }
    issue_codes = {item["code"] for item in preview["issues"]}
    assert {"missing_identity", "invalid_date", "invalid_price"} <= issue_codes

    # Every emitted draft validates strictly against KnowledgeAdd and satisfies verbatim line check
    validated = [KnowledgeAdd.model_validate(draft) for draft in preview["drafts"]]
    for item in validated:
        for ref in item.source_refs:
            assert ref.quote in csv_lines[ref.line - 1]
        for price in item.content["prices"]:
            ref = price["source_ref"]
            assert ref["quote"] in csv_lines[ref["line"] - 1]
        for metric in item.content["metrics"]:
            ref = metric["source_ref"]
            assert ref["quote"] in csv_lines[ref["line"] - 1]
    assert validated[0].content["brand"] == "Xiaomi"
    assert validated[0].content["prices"][0]["amount"] == "49.99"
    assert validated[0].content["prices"][0]["currency"] == "USD"
    assert validated[0].content["metrics"][0]["value"] == "150"
    assert validated[0].content["metrics"][0]["unit"] == "psi"
    assert validated[0].source_refs[0].type == "artifact"
    assert validated[0].source_refs[0].line == 2
    # Bosch bad-date kept as None (never fabricated)
    assert validated[1].content["prices"][0]["observed_on"] is None
    assert validated[1].content["prices"][0]["currency"] == "EUR"
    # Anker invalid price kept empty (never fabricated)
    assert validated[2].content["prices"] == []

    # XLSX locator map path
    xlsx_lines = [
        "品牌",
        "型号",
        "价格",
        "小米",
        "充气宝2",
        "¥199",
    ]
    locator_map = [
        {
            "location": {"kind": "cell", "sheet": "Competitors", "row": row, "column": col},
            "derived_line_start": line_no,
            "derived_line_end": line_no,
        }
        for line_no, (row, col) in enumerate(
            [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2), (2, 3)],
            start=1,
        )
    ]
    xtable = _xlsx_table(xlsx_lines, locator_map)
    xtable.artifact_id = artifact_id
    xtable.artifact_revision = 1
    xpreview = parse_market_table(
        xtable, mode="competitor", default_region="CN", raw_lines=xlsx_lines
    )
    assert xpreview["format"] == "xlsx"
    assert xpreview["sheets"] == ["Competitors"]
    assert xpreview["sheet"] == "Competitors"
    assert len(xpreview["drafts"]) == 1
    xdraft = KnowledgeAdd.model_validate(xpreview["drafts"][0])
    assert xdraft.source_refs[0].quote in xlsx_lines[xdraft.source_refs[0].line - 1]
    assert xdraft.content["prices"][0]["source_ref"]["quote"] in xlsx_lines[
        xdraft.content["prices"][0]["source_ref"]["line"] - 1
    ]
    assert xdraft.content["brand"] == "小米"
    assert xdraft.content["prices"][0]["currency"] == "CNY"
    assert xdraft.content["prices"][0]["amount"] == "199"


def test_parse_market_table_voice_grouping_and_stats():
    artifact_id = uuid4()
    csv_lines = [
        "标签,评论内容,评分,平台,日期,型号",
        "噪音偏大,充气时声音有点吵，楼道里都能听见,2,京东,2026-11-01,MJCQB06QW",
        "噪音偏大,噪音确实比较明显，晚上不敢用,3,京东,2026-11-02,MJCQB06QW",
        "噪音偏大,,1,京东,2026-11-03,MJCQB06QW",
        "续航满意,一次可以补四条胎，很实用,5,天猫,2026-11-04,EasyPump",
    ]
    table = _csv_table(csv_lines)
    table.artifact_id = artifact_id
    table.artifact_revision = 2

    preview = parse_market_table(table, mode="voice", default_region="CN")
    assert preview["summary"]["total_rows"] == 4
    assert preview["summary"]["imported_rows"] == 3
    assert preview["summary"]["skipped_rows"] == 1
    assert preview["summary"]["group_count"] == 2
    assert any(item["code"] == "missing_quote" for item in preview["issues"])

    groups_by_label = {g["label"]: g for g in preview["summary"]["groups"]}
    assert groups_by_label["噪音偏大"]["sample_size"] == 2
    assert groups_by_label["噪音偏大"]["avg_rating"] == "2.50"
    assert groups_by_label["续航满意"]["sample_size"] == 1
    assert groups_by_label["续航满意"]["avg_rating"] == "5.00"

    # Every voice draft validates strictly against KnowledgeAdd (no stray stats key)
    validated = [KnowledgeAdd.model_validate(draft) for draft in preview["drafts"]]
    assert len(validated) == 2
    assert all(item.kind == "voice" for item in validated)


# --- 4. Conversation ACL & Skill Gating ---


def test_market_table_preview_acl_and_registry_properties():
    assert "category.market_table.preview" in EVIDENCE
    registry = default_registry()
    spec = registry.get("category.market_table.preview")
    assert spec.skill_gated is True
    assert spec.taint == "external"
    assert spec.scope_requires == ("category_id",)

    artifact_id = str(uuid4())
    run = SimpleNamespace(id=uuid4(), read_sources=[])
    deps, citations, unverified = collect_call(
        "category.market_table.preview",
        {},
        {"artifact_id": artifact_id, "artifact_revision": 4},
        run,
    )
    assert unverified is False
    assert citations == []
    assert {"kind": "artifact", "id": artifact_id, "version": 4} in deps
