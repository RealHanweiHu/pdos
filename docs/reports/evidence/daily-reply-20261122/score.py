"""Replay the same grounded checks on saved baseline and candidate rows, without a model."""

import json
import re
from pathlib import Path

OLD = "共同条件：室温。\n\n压力 10 bar\n"
NEW = "共同条件：室温。\n\n压力 12 bar\n"


def checks(record):
    rows = record["rows"]
    completed = record["workflow"]["status"] == "completed"
    if record["profile"] == "assistant_extract":
        valid = [row for row in rows if row.get("quote") and row["quote"] in NEW]
        return {
            "completed": completed,
            "literal_quote_and_read_receipt": any(
                row.get("citation_id") and row.get("read_call_id") and "压力 12 bar" in row["quote"]
                for row in valid
            ),
            "value_and_unit": any(re.search(r"12\s*bar", row["statement"], re.I)
                                  and not re.search(r"10\s*bar", row["statement"], re.I)
                                  for row in valid),
        }
    row = rows[0] if len(rows) == 1 else {}
    old, new = row.get("old", {}), row.get("new", {})
    return {
        "completed": completed,
        "directed_difference": row.get("kind") == "modified"
        and old.get("quote", "").strip() == "压力 10 bar"
        and new.get("quote", "").strip() == "压力 12 bar",
        "distinct_sources_and_read_receipt": bool(
            old.get("citation_id") and new.get("citation_id")
            and old["citation_id"] != new["citation_id"] and row.get("read_call_id")
        ),
    }


if __name__ == "__main__":
    root = Path(__file__).parent
    experiments = ("children-before", "children-typed-first", "children",
                   "mixed-before-migration", "mixed")
    for experiment in experiments:
        for path in sorted((root / experiment).glob("*.json")):
            record = json.loads(path.read_text())
            print(experiment, path.stem, json.dumps(checks(record), ensure_ascii=False))
