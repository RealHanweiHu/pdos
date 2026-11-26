"""Finish the standard intake action when every extracted row has a persisted candidate."""

from collections import Counter

# The two bounded actions issued by intakeStart. Free-form goals can ask for additional work.
GOALS = {
    "把我刚贴入的这段内容整理进本项目：逐条抽出事实，能对上对象的准备候选，对不上的记为观察。",
    "把我从讨论里选出的这几条消息整理进本项目：逐条抽出事实，能对上对象的准备候选，"
    "对不上的记为观察。别人说的事只记为观察，等他们本人确认。",
}
LABELS = {
    "work.task.start": "任务开工", "work.task.submit": "任务提交",
    "work.external_wait.record": "外部等待", "supply.commitment.record": "供方承诺",
    "build.sample.readiness.record": "样件就绪", "scope_note.observation.record": "未核实观察",
}


def summary(results, project_id):
    from pdos_next.agent.kernel.disclosure import incomplete_views

    if incomplete_views(results):
        return None
    extractions, candidates = [], []
    for item in results:
        value = item["value"]
        if (not isinstance(value, dict) or "error" in value
                or value.get("has_more") or value.get("has_more_builds")):
            return None
        if item["tool"] == "supply.commitment.read" and any(
            build.get("has_more") for build in value.get("builds", [])
        ):
            return None
        if item["tool"] == "evidence.extract":
            extractions.append(value)
        elif item["tier"] != "READ":
            if (item["tool"] not in LABELS or value.get("state") != "candidate"
                    or value.get("requires_human") is not True or not value.get("event_id")
                    or not value.get("intake_rows")):
                return None
            candidates.append((item["tool"], value))
    if len(extractions) != 1 or not candidates:
        return None
    (extraction,) = extractions
    if (extraction.get("project_id") != str(project_id)
            or extraction.get("row_schema") != {"kind": "progress_fact", "version": "1"}
            or extraction.get("skill", {}).get("key") != "progress_intake"
            or extraction.get("failures") != [] or extraction.get("rejected") != []):
        return None

    call_id = extraction.get("execution_ref", {}).get("call_id")
    rows, coverage = extraction.get("rows"), extraction.get("coverage")
    if not call_id or not rows or not coverage:
        return None
    covered = {(c["artifact_id"], c["revision"]) for c in coverage}
    if not all((r["artifact_id"], r["revision"]) in covered for r in rows):
        return None
    seen, native, events = set(), set(), set()
    for tool, candidate in candidates:
        command = candidate.get("command") or {}
        pins = {(s["artifact_id"], s["expected_revision"])
                for s in command.get("source_read_set", [])}
        if (command.get("operation") != tool or pins != covered
                or candidate["event_id"] in events):
            return None
        events.add(candidate["event_id"])
        indices = set()
        for ref in candidate["intake_rows"]:
            index = ref["row_index"]
            if (ref["call_id"] != call_id or type(index) is not int
                    or not 0 <= index < len(rows) or index in seen or index in indices):
                return None
            indices.add(index)
            if ref["native_text"]:
                native.add((rows[index]["artifact_id"], rows[index]["revision"]))
        seen.update(indices)
    if len(seen) != len(rows):
        return None
    for source in coverage:
        if (source.get("parsed_text", {}).get("fully_read") is not True
                or source.get("parse_code") == "PARTIAL_TEXT"):
            return None
        if ((source["artifact_id"], source["revision"]) not in native
                and source.get("original_locations", {}).get("fully_read") is not True):
            return None

    counts = Counter(LABELS[tool] for tool, _ in candidates)
    detail = "、".join(f"{label} {count} 项" for label, count in counts.items())
    assertions = {"claimed": "声称", "actual": "实际发生", "planned": "计划", "unknown": "待核实"}
    if any((r.get("fields") or {}).get("assertion") not in assertions for r in rows):
        return None
    kinds = Counter(assertions[r["fields"]["assertion"]] for r in rows)
    nature = "、".join(f"{label} {count} 条" for label, count in kinds.items())
    return {
        "status": "completed",
        "summary": f"已从原文抽出 {len(rows)} 条进展（{nature}），"
                   f"备好 {len(events)} 项候选（{detail}）。"
                   "请在候选区核对原文、对象和时间后确认。",
        "result": {}, "questions": [], "unfinished": [],
    }
