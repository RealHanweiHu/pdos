"""P290 item 3: a withdrawn weekly report is never read as the latest one.

Every module that reads ``ProjectStatusUpdate`` either filters ``withdrawn_at`` or is listed
below with the reason it may see a withdrawn report. A new reader fails here until it decides.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "pdos_next"
RAW = re.compile(r"\b(from|join)\s+(public\.)?project_status_updates\b", re.IGNORECASE)
MAY_SEE_WITHDRAWN = {
    "domain/projects/work/models.py": "the model itself",
    "domain/projects/work/storage_schema.py": "the archived table definitions",
    "domain/my_work/summary_schemas.py": "only names the model in a comment",
    "domain/projects/work/service.py": "writes a new report and its own receipt only",
    "domain/projects/activity_catalog.py": "the history lists both the report and its withdrawal",
    "domain/projects/npi/withdrawal.py": "asks whether any report cited the withdrawn plan",
    "agent/enterprise_search/role_native_events.py": "picks ids to reindex; projection filters",
}


def test_every_reader_filters_withdrawn_reports_or_says_why_not():
    unfiltered = set()
    for path in ROOT.rglob("*.py"):
        source = path.read_text()
        if "ProjectStatusUpdate" in source and "withdrawn_at" not in source:
            unfiltered.add(str(path.relative_to(ROOT)))
    assert unfiltered == set(MAY_SEE_WITHDRAWN) - {"domain/projects/work/models.py"}


def test_no_raw_sql_reads_reports_outside_the_migrations():
    raw = [
        str(path.relative_to(ROOT))
        for path in ROOT.rglob("*.py")
        # The archived table definitions only install guards; they read no report for anyone.
        if path.name != "storage_schema.py" and RAW.search(path.read_text())
    ]
    assert raw == []
