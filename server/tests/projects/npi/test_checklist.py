import pytest

from pdos_next.domain.projects.npi.checklist import read
from pdos_next.errors import DomainError


def test_reference_read_keeps_every_original_check_item_and_binding():
    items = []
    cursor, fingerprint = 0, None
    while cursor is not None:
        page = read({"cursor": cursor, "page_size": 30, "manifest_sha256": fingerprint})
        assert page["reference_only"] is True and page["hard_gate"] is False
        assert page["total_check_items"] == page["matched_count"] == 687
        fingerprint = fingerprint or page["manifest_sha256"]
        assert page["manifest_sha256"] == fingerprint
        items.extend(page["items"])
        cursor = page["next_cursor"]
    assert len(items) == len({item["id"] for item in items}) == 687
    assert all(
        isinstance(item["bindings"], list) and item["source"] and item["deliverable"]
        for item in items
    )
    assert sum(not item["bindings"] for item in items) == page["unbound_check_items"] == 99
    assert {"npd", "derivative", "jdm", "obt", "idr", "eco"} == {
        binding["projectType"] for item in items for binding in item["bindings"]
    }


def test_reference_filter_and_version_are_exact():
    page = read({"project_type": "new_product", "phase_id": "dvt", "query": "认证"})
    assert page["items"] and page["matched_count"] < 687
    assert all(
        any(
            binding["projectType"] == "npd" and binding["phaseId"] == "dvt"
            for binding in item["bindings"]
        )
        for item in page["items"]
    )
    with pytest.raises(DomainError, match="版本已变化"):
        read({"manifest_sha256": "0" * 64})
    with pytest.raises(DomainError, match="分页位置"):
        read({"cursor": 688})
