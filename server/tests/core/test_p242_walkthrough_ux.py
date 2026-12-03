"""Unit tests for P242 walkthrough UX & over-defensiveness fixes (no live DB required)."""

from types import SimpleNamespace
from uuid import uuid4

from pdos_next.domain.categories.preproject import service as preproject_service
from pdos_next.domain.projects.npi import catalog as npi_catalog


class _ScalarSession:
    def __init__(self, scalar_result):
        self._scalar_result = scalar_result

    def scalar(self, *_args, **_kwargs):
        return self._scalar_result


def test_self_review_allowed_for_active_human_pm():
    s = _ScalarSession(scalar_result=uuid4())
    assert preproject_service.self_review_allowed(s, uuid4(), uuid4(), uuid4()) is True


def test_self_review_blocked_when_owner_lacks_pm_capability():
    s = _ScalarSession(scalar_result=None)
    assert preproject_service.self_review_allowed(s, uuid4(), uuid4(), uuid4()) is False


def test_npi_framework_publish_reason_is_optional_and_defaults():
    fid = uuid4()
    omitted = npi_catalog.PublishPayload(
        project_type="new_product",
        expected_framework_revision=1,
        framework_id=fid,
        action="publish",
    )
    assert omitted.reason == "发布品类 NPI 框架"

    blank = npi_catalog.PublishPayload(
        project_type="new_product",
        expected_framework_revision=1,
        framework_id=fid,
        action="publish",
        reason="   ",
    )
    assert blank.reason == "发布品类 NPI 框架"

    explicit = npi_catalog.PublishPayload(
        project_type="new_product",
        expected_framework_revision=1,
        framework_id=fid,
        action="publish",
        reason="充气泵试点首版",
    )
    assert explicit.reason == "充气泵试点首版"


def test_npi_framework_draft_reason_defaults_when_blank():
    # Validate the validator directly without needing a full Framework graph.
    assert npi_catalog.DraftPayload._default_reason(None) == "保存品类 NPI 框架草稿"
    assert npi_catalog.DraftPayload._default_reason("  ") == "保存品类 NPI 框架草稿"
    assert npi_catalog.DraftPayload._default_reason("自定义说明") == "自定义说明"
    assert SimpleNamespace(ok=True).ok


def test_work_calendar_reason_is_optional_and_defaults():
    from pdos_next.domain.work_calendar.api import CalendarCreate

    created = CalendarCreate(
        kind="factory",
        working_weekdays=[1, 2, 3, 4, 5],
        request_key=uuid4(),
    )
    assert created.reason == "更新工作日历"

    blank = CalendarCreate(
        kind="factory",
        working_weekdays=[1, 2, 3, 4, 5],
        reason="   ",
        request_key=uuid4(),
    )
    assert blank.reason == "更新工作日历"

