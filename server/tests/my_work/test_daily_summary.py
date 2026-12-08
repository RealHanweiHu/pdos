"""P265 (D824): the morning card follows the tenant calendar and is out from 08:00."""

from datetime import UTC, date, datetime

from pdos_next.domain.my_work.daily_summary import window
from pdos_next.domain.work_calendar.rules import Calendar, Definition, Entry

# 2026-12-07 is a Monday; Asia/Shanghai is UTC+8.
MONDAY_0700 = datetime(2026, 12, 6, 23, 0, tzinfo=UTC)
MONDAY_0900 = datetime(2026, 12, 7, 1, 0, tzinfo=UTC)
SATURDAY_1000 = datetime(2026, 12, 12, 2, 0, tzinfo=UTC)


def test_monday_before_eight_waits_and_after_eight_covers_since_friday():
    early = window(None, MONDAY_0700)
    assert (early["day"], early["ready"]) == ("2026-12-07", False)
    assert early["next_at"] == datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
    late = window(None, MONDAY_0900)
    assert late["ready"] is True and late["next_at"] is None
    # Since the start of the previous working day (Friday), so weekend work is kept.
    assert late["since"] == datetime(2026, 12, 3, 16, 0, tzinfo=UTC)
    assert late["end_of_today"] == datetime(2026, 12, 7, 16, 0, tzinfo=UTC)


def test_day_off_shows_nothing_until_next_working_morning():
    span = window(None, SATURDAY_1000)
    assert span["ready"] is False
    assert span["next_at"] == datetime(2026, 12, 14, 0, 0, tzinfo=UTC)


def test_factory_calendar_holiday_and_time_zone_decide():
    calendar = Calendar(
        calendar_id="factory",
        kind="factory",
        name="Synthetic factory",
        revision=1,
        definition=Definition(
            timezone="Europe/Berlin",
            entries=(
                Entry(kind="holiday", start=date(2026, 12, 7), end=date(2026, 12, 7), label="X"),
            ),
        ),
    )
    holiday = window(calendar, datetime(2026, 12, 7, 9, 0, tzinfo=UTC))
    assert holiday["ready"] is False and holiday["timezone"] == "Europe/Berlin"
    assert holiday["next_at"] == datetime(2026, 12, 8, 7, 0, tzinfo=UTC)
    tuesday = window(calendar, datetime(2026, 12, 8, 8, 0, tzinfo=UTC))
    # The previous working day skips the Monday holiday back to Friday.
    assert tuesday["ready"] is True
    assert tuesday["since"] == datetime(2026, 12, 3, 23, 0, tzinfo=UTC)
