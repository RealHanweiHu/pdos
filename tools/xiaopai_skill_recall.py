"""Score folders written by the blind skill recall run.

    python3 tools/xiaopai_skill_recall.py <arm folder> [<arm folder> ...] [--json out.json]
        [--cases holdout.json]

Counts come only from what the runs recorded: the first skill loaded, whether 小Pai asked
first, and the provider's own token usage. Nothing here calls a model.
"""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "docs/evaluations/xiaopai-skill-recall-v0/cases.json"


def outcome(probe, row):
    """hit, wrong (another skill first), missed (none), or for a none-probe clean/extra."""
    first = row["skills"][0] if row["skills"] else None
    if not probe["accept"]:
        return "extra" if first else "clean"
    if first is None:
        # Asking before loading is its own answer: not a hit, but not a silent miss either.
        return "asked" if row["asked"] else "missed"
    return "hit" if first in probe["accept"] else "wrong"


def cache(rows):
    """Provider token counts on the turn before and the turn after the first load."""
    totals = {"before": Counter(), "after": Counter()}
    for row in rows:
        steps = row["steps"]
        at = next((i for i, step in enumerate(steps)
                   if any(call["name"] == "skill.load" for call in step["calls"])), None)
        if at is None or at + 1 >= len(steps):
            continue
        for name, step in (("before", steps[at]), ("after", steps[at + 1])):
            usage = step["usage"] or {}
            totals[name]["turns"] += 1
            totals[name]["input"] += usage.get("input_tokens", 0)
            totals[name]["cached"] += usage.get("cache_read_tokens", 0)
    return {name: {**value, "share": round(value["cached"] / value["input"], 3)
                   if value["input"] else None} for name, value in totals.items()}


def score(folder, cases=CASES):
    probes = {item["id"]: item for item in json.loads(cases.read_text())["probes"]}
    rows = [json.loads(path.read_text()) for path in sorted(Path(folder).glob("*-r*.json"))]
    unusable = [row for row in rows if row["state"] == "failed" and not row["skills"]]
    graded = [(probes[row["probe"]], row, outcome(probes[row["probe"]], row))
              for row in rows if row not in unusable]
    by_kind, by_skill, details = defaultdict(Counter), defaultdict(Counter), []
    for probe, row, result in graded:
        by_kind[probe["kind"]][result] += 1
        if probe["accept"]:
            by_skill[probe["accept"][0]][result] += 1
        if result not in {"hit", "clean"}:
            details.append({"probe": probe["id"], "outcome": result, "loaded": row["skills"],
                            "goal": probe["goal"], "first_calls": [
                                call["name"] for step in row["steps"] for call in step["calls"]
                            ][:4]})
    wanted = by_kind["positive"] + by_kind["confusable"]
    total = sum(wanted.values())
    return {
        "folder": Path(folder).name, "runs": len(rows),
        "unusable": [(row["probe"], row["error_code"]) for row in unusable],
        "recall": round(wanted["hit"] / total, 3) if total else None,
        "wrong_share": round(wanted["wrong"] / total, 3) if total else None,
        "by_kind": {kind: dict(value) for kind, value in by_kind.items()},
        "by_skill": {key: dict(value) for key, value in sorted(by_skill.items())},
        "first_call": dict(Counter(
            row["steps"][0]["calls"][0]["name"] if row["steps"] and row["steps"][0]["calls"]
            else "(reply)" for _, row, _ in graded).most_common()),
        "tool_failures": dict(Counter(item["tool"] for row in rows for item in row["failed"])),
        "cache": cache(rows), "cost_usd": round(sum(r["cost_micro_usd"] for r in rows) / 1e6, 4),
        "not_hit": details,
    }


if __name__ == "__main__":
    arguments = sys.argv[1:]
    target = None
    if "--json" in arguments:
        at = arguments.index("--json")
        target = arguments[at + 1]
        del arguments[at:at + 2]
    cases = CASES
    if "--cases" in arguments:
        at = arguments.index("--cases")
        cases = CASES.with_name(arguments[at + 1])
        del arguments[at:at + 2]
    results = [score(folder, cases) for folder in arguments]
    text = json.dumps(results, ensure_ascii=False, indent=1)
    if target:
        Path(target).write_text(text + "\n")
    print(text)
