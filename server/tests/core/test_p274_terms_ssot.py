"""P274 verification: contracts/terms.json SSOT parity with core/terms.py and search terms."""

from pathlib import Path

from pdos_next.core import terms


def test_p274_terms_ssot_loads_and_resolves_canonical_labels():
    data = terms.load_terms()
    assert data["schema_version"] == 1
    assert terms.source_status_text("current") == "有效"
    assert terms.source_status_text("needs_recheck") == "资料已更新"
    assert terms.source_status_text("stale") == "资料已更新"
    assert terms.source_status_text("withdrawn") == "已失效"
    assert terms.source_status_text("unknown_code") == "已失效"
    assert terms.audience_text("private") == "仅本人"
    assert terms.audience_text("project") == "项目团队"
    assert terms.run_status_text("waiting_input") == "等你回复"
    assert terms.run_status_text(None) == "状态待核对"


def test_p274_enterprise_search_terms_stay_synced_with_ssot_and_category_neutral():
    repo_root = Path(__file__).resolve().parents[3]
    terms_txt = repo_root / "server" / "pdos_next" / "agent" / "enterprise_search" / "terms.txt"
    disk_terms = [
        line.split()[0]
        for line in terms_txt.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert disk_terms == list(terms.search_terms())
    assert "充气泵" not in disk_terms


def test_p274_canonical_tables_contain_no_retired_forbidden_terms():
    data = terms.load_terms()
    forbidden = set(terms.forbidden_terms())
    assert "承诺与开测" in forbidden
    assert "立项提案" in forbidden
    for table_name, mapping in data["tables"].items():
        for code, label in mapping.items():
            assert label not in forbidden, (
                f"contracts/terms.json tables.{table_name}.{code} uses forbidden term {label!r}"
            )
