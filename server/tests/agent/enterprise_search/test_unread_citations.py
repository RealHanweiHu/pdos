"""D741, P186: listing a search hit that was never read does not discard the answer."""

from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

from pdos_next.agent.enterprise_search import assistant_answer

ANSWER = "不用新建品类：锂电池自行车泵并入已有的「城市骑行便携充气泵」品类。"
FALLBACK = "部分引用已变化、不可用或尚未核对，请重新查询后继续。"


def attach_with(monkeypatch, requested, *, issued, current, missing=None, searched=True,
                business_ids=None):
    from pdos_next.agent.enterprise_search import assistant_ledger, assistant_sources, navigation

    search = SimpleNamespace(tool="assistant.search", result={
        "items": [{"citation_id": cid} for cid in issued], "returned": len(issued),
        "as_of": "2026-11-24T04:52:24+00:00", "coverage": {"status": "current"},
    })
    session = SimpleNamespace(
        scalar=lambda _query: uuid4(),
        scalars=lambda _query: SimpleNamespace(all=lambda: []),
    )
    run = SimpleNamespace(id=uuid4(), versions={})

    @contextmanager
    def transaction(_scope):
        yield session, run

    @contextmanager
    def snapshot(*_args):
        yield None

    monkeypatch.setattr(assistant_ledger, "completed",
                        lambda *_a, **_k: [(search, {})] if searched else [])
    monkeypatch.setattr(assistant_ledger, "issued", lambda *_a, **_k: {
        cid: {"source_type": "artifact", "source_id": cid} for cid in issued})
    monkeypatch.setattr(assistant_answer, "extraction_rows", lambda *_a: [])
    monkeypatch.setattr(assistant_sources, "human_snapshot", snapshot)
    monkeypatch.setattr(navigation, "links", lambda *_a: {})
    actual = {cid: {"source_type": "artifact", "source_id": cid, "is_current": True,
                    "read_basis_status": "current", "updated": False, "body": "原文",
                    "title": "RFQ 客户原件"} for cid in current}
    adapter = SimpleNamespace(store=SimpleNamespace(transaction=transaction, engine=None),
                              _current=lambda *_a, **_k: (actual, missing or {}))
    scope = SimpleNamespace(tenant_id=uuid4(), run_id=uuid4(), category_id=None,
                            project_id=None, proposal_id=None, product_id=None)
    output = {"status": "completed", "summary": ANSWER,
              "result": {"assistant": {"citation_ids": requested}}}
    if business_ids is not None:
        output["result"]["citation_ids"] = business_ids
    return assistant_answer.attach(adapter, scope, output, [])


def test_search_hits_listed_without_reading_are_dropped_and_the_answer_kept(monkeypatch):
    # Preview run 6735be8a: two hits from assistant.search, never read, both still current.
    hits = [str(uuid4()), str(uuid4())]
    out = attach_with(monkeypatch, hits, issued=hits, current=hits)
    assistant = out["result"]["assistant"]
    assert out["summary"] == ANSWER and out["status"] == "completed"
    assert assistant["citation_ids"] == [] and assistant["sources"] == []
    assert assistant["lookup"] == "uncited" and assistant["notice"] == "找到 2 条相关记录"
    assert "unfinished" not in out


def test_an_id_never_issued_to_this_run_still_discards_the_answer(monkeypatch):
    hit = str(uuid4())
    out = attach_with(monkeypatch, [hit, str(uuid4())], issued=[hit], current=[hit])
    assert out["summary"] == FALLBACK and out["status"] == "partial"
    assert out["result"]["assistant"]["citation_ids"] == []


def test_an_issued_id_that_is_no_longer_current_still_discards_the_answer(monkeypatch):
    kept, gone = str(uuid4()), str(uuid4())
    out = attach_with(monkeypatch, [kept, gone], issued=[kept, gone], current=[kept],
                      missing={gone: "source_changed"})
    assert out["summary"] == FALLBACK and out["status"] == "partial"


def test_selectors_are_checked_even_without_a_search_or_with_an_empty_nested_list(monkeypatch):
    for searched in (False, True):
        out = attach_with(monkeypatch, [], issued=[], current=[], searched=searched,
                          business_ids=[str(uuid4())])
        assert out["summary"] == FALLBACK and out["status"] == "partial"
        assert out["result"]["assistant"]["sources"] == []


def test_text_first_native_reply_attaches_only_verified_extracted_citations(monkeypatch):
    from pdos_next.agent.enterprise_search import assistant_ledger, assistant_sources, navigation

    extracted_id, unread_id = str(uuid4()), str(uuid4())
    search = SimpleNamespace(tool="assistant.search", result={
        "items": [{"citation_id": extracted_id}, {"citation_id": unread_id}], "returned": 2,
        "as_of": "2026-11-26T04:50:00+00:00", "coverage": {"status": "current"},
    })
    extract = SimpleNamespace(tool="assistant.extract", result={
        "partial": False,
        "rows": [{"citation_id": extracted_id, "quote": "测试压力为 150 PSI", "locator": "line:3"}],
    })
    session = SimpleNamespace(
        scalar=lambda _query: uuid4(),
        scalars=lambda _query: SimpleNamespace(all=lambda: []),
    )

    def run_for(version):
        run = SimpleNamespace(
            id=uuid4(), versions={"prompt_identities": {"main": {"version": version}}}
        )

        @contextmanager
        def transaction(_scope):
            yield session, run

        @contextmanager
        def snapshot(*_args):
            yield None

        monkeypatch.setattr(assistant_ledger, "completed",
                            lambda *_a, **_k: [(search, {}), (extract, {})])
        monkeypatch.setattr(assistant_ledger, "issued", lambda *_a, **_k: {
            cid: {
                "source_type": "artifact", "source_id": cid, "source_revision": 1,
                "content_hash": "a" * 64, "category_id": None, "product_id": None,
                "project_id": None, "proposal_id": None, "nature": "untrusted",
            }
            for cid in (extracted_id, unread_id)
        })
        monkeypatch.setattr(assistant_answer, "extraction_rows", lambda *_a: [])
        monkeypatch.setattr(assistant_sources, "human_snapshot", snapshot)
        monkeypatch.setattr(navigation, "links", lambda *_a: {})
        actual = {
            cid: {"source_type": "artifact", "source_id": cid, "is_current": True,
                  "read_basis_status": "current", "fixed_body_available": True,
                  "updated": False, "body": "测试压力为 150 PSI，保压 30 秒。", "title": "气密规范"}
            for cid in (extracted_id, unread_id)
        }
        adapter = SimpleNamespace(store=SimpleNamespace(transaction=transaction, engine=None),
                                  _current=lambda *_a, **_k: (actual, {}))
        scope = SimpleNamespace(tenant_id=uuid4(), run_id=run.id, category_id=None,
                                project_id=None, proposal_id=None, product_id=None)
        output = {"status": "completed", "summary": ANSWER}
        return assistant_answer.attach(adapter, scope, output, [])

    p0_out = run_for("2.0.0-p0-draft")
    assert p0_out["status"] == "completed"
    assert p0_out["result"]["assistant"]["lookup"] == "cited"
    assert p0_out["result"]["assistant"]["citation_ids"] == [extracted_id]
    assert [row["title"] for row in p0_out["result"]["assistant"]["sources"]] == ["气密规范"]

    legacy_out = run_for("1.5.1-grounded-reply-draft")
    assert legacy_out["result"]["assistant"]["citation_ids"] == []
    assert legacy_out["result"]["assistant"]["lookup"] == "uncited"


def _attach_with_extract(monkeypatch, extract_result, *, version="2.0.1-p0-draft", requested=None):
    from pdos_next.agent.enterprise_search import assistant_ledger, assistant_sources, navigation

    checked_id, unread_id = str(uuid4()), str(uuid4())
    search = SimpleNamespace(tool="assistant.search", result={
        "items": [{"citation_id": checked_id}, {"citation_id": unread_id}], "returned": 2,
        "as_of": "2026-11-26T16:50:00+00:00", "coverage": {"status": "current"},
    })
    extract = SimpleNamespace(tool="assistant.extract", result=extract_result(checked_id))
    session = SimpleNamespace(
        scalar=lambda _query: uuid4(),
        scalars=lambda _query: SimpleNamespace(all=lambda: []),
    )
    run = SimpleNamespace(
        id=uuid4(), versions={"prompt_identities": {"main": {"version": version}}}
    )

    @contextmanager
    def transaction(_scope):
        yield session, run

    @contextmanager
    def snapshot(*_args):
        yield None

    monkeypatch.setattr(assistant_ledger, "completed",
                        lambda *_a, **_k: [(search, {}), (extract, {})])
    monkeypatch.setattr(assistant_ledger, "issued", lambda *_a, **_k: {
        cid: {
            "source_type": "artifact", "source_id": cid, "source_revision": 1,
            "content_hash": "b" * 64, "category_id": None, "product_id": None,
            "project_id": None, "proposal_id": None, "nature": "untrusted",
            "locator": {"char_start": 0, "char_end": 42, "line_start": 1, "line_end": 2},
        }
        for cid in (checked_id, unread_id)
    })
    monkeypatch.setattr(assistant_answer, "extraction_rows", lambda *_a: [])
    monkeypatch.setattr(assistant_sources, "human_snapshot", snapshot)
    monkeypatch.setattr(navigation, "links", lambda *_a: {})
    actual = {
        cid: {"source_type": "artifact", "source_id": cid, "is_current": True,
              "read_basis_status": "current", "fixed_body_available": True,
              "updated": False, "body": "充气泵出厂气密性测试规范 QS-AT-2026-014",
              "title": "气密规范"}
        for cid in (checked_id, unread_id)
    }
    adapter = SimpleNamespace(store=SimpleNamespace(transaction=transaction, engine=None),
                              _current=lambda *_a, **_k: (actual, {}))
    scope = SimpleNamespace(tenant_id=uuid4(), run_id=run.id, category_id=None,
                            project_id=None, proposal_id=None, product_id=None)
    output = {"status": "completed", "summary": "规范中未记载批准人与生效日期。"}
    if requested is not None:
        output["result"] = {"assistant": {"citation_ids": requested(checked_id, unread_id)}}
    return checked_id, unread_id, assistant_answer.attach(adapter, scope, output, [])


def test_verified_empty_extract_read_preserves_citation_without_citing_unread_hits(monkeypatch):
    def clean_empty(cid):
        return {
            "partial": False,
            "rows": [],
            "rejected": [],
            "failures": [],
            "coverage": [{
                "citation_id": cid, "kind": "untrusted",
                "read_chars": 320, "range_chars": 320, "complete": True,
            }],
        }

    checked_id, _unread_id, out = _attach_with_extract(monkeypatch, clean_empty)
    assistant = out["result"]["assistant"]
    assert out["status"] == "completed"
    assert assistant["lookup"] == "cited"
    assert assistant["citation_ids"] == [checked_id]
    assert len(assistant["sources"]) == 1
    assert assistant["sources"][0]["title"] == "气密规范"
    assert assistant["sources"][0]["quote"] == ""
    assert assistant["sources"][0]["locator"]["line_start"] == 1

    # Explicit citation_ids on legacy prompt still admits checked_id and drops unread_id.
    checked2, _unread2, legacy_out = _attach_with_extract(
        monkeypatch,
        clean_empty,
        version="1.5.1-grounded-reply-draft",
        requested=lambda c, u: [c, u],
    )
    assert legacy_out["result"]["assistant"]["citation_ids"] == [checked2]
    assert legacy_out["result"]["assistant"]["lookup"] == "cited"


def test_rejected_or_incomplete_empty_extract_never_attaches_citation(monkeypatch):
    cases = [
        lambda cid: {
            "partial": True, "rows": [],
            "rejected": [{"index": 0, "code": "unverified_evidence_row"}], "failures": [],
            "coverage": [{"citation_id": cid, "kind": "untrusted",
                          "read_chars": 320, "range_chars": 320, "complete": True}],
        },
        lambda cid: {
            "partial": True, "rows": [], "rejected": [], "failures": [],
            "coverage": [{"citation_id": cid, "kind": "untrusted",
                          "read_chars": 0, "range_chars": 320, "complete": True}],
        },
        lambda cid: {
            "partial": True, "rows": [], "rejected": [], "failures": [],
            "coverage": [{"citation_id": cid, "kind": "untrusted",
                          "read_chars": 160, "range_chars": 320, "complete": False}],
        },
    ]
    for case in cases:
        _, _, out = _attach_with_extract(monkeypatch, case)
        assert out["result"]["assistant"]["citation_ids"] == []
        assert out["result"]["assistant"]["sources"] == []
        assert out["result"]["assistant"]["lookup"] == "uncited"
