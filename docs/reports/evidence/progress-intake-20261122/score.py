"""Score progress_intake real-model observations by rule only; no provider, no database.

    python3 docs/reports/evidence/progress-intake-20261122/score.py [.round1]

With a round suffix it scores runs/<case><suffix>.json into result<suffix>.json/.md;
without one it scores the latest runs/<case>.json into result.json/.md.

Reads debug-cases.json, file-cases.json and runs/<case>.json and writes result.json and
result.md next to this file. A fact counts as extracted when an extracted row's quote and the expected quote
contain one another. It counts as routed when a candidate cites that row with the expected
operation; an expected "no candidate" passes when no candidate cites it. No sample units
are seeded, so a sample fact routed to an observation is accepted and marked as such.
For a file case, a candidate fact shown by another kind of location than the file's own
(a cell of the workbook, a page of the PDF, a paragraph line of the Word file) is listed as
a display warning; the citation itself is sealed exactly either way.
How the answer reads is not scored, and a rule score grants no qualification.
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OBSERVATION = "scope_note.observation.record"
SAMPLE = "build.sample.readiness.record"
ACTUAL_ONLY = {"work.task.start", "work.task.submit", SAMPLE}
LOCATION = {"xlsx": "cell:", "pdf": "page:", "docx": "line:"}


def overlaps(left, right):
    left, right = (left or "").strip(), (right or "").strip()
    return bool(left and right) and (left in right or right in left)


def score_case(case, seen):
    rows, candidates = seen.get("rows", []), seen.get("candidates", [])
    facts, violations = [], []
    for expected in case["expected"]:
        matched = [row for row in rows if overlaps(row.get("quote"), expected["quote"])]
        extracted = bool(matched)
        labelled = any(row.get("assertion") == expected["assertion"] for row in matched)
        routes = sorted({item["operation"] for item in candidates
                         if any(overlaps(fact.get("quote"), expected["quote"])
                                for fact in item.get("facts", []))})
        want = expected["route"]
        allowed = {want, OBSERVATION} if want == SAMPLE else {want}
        exact = (not routes) if want is None else bool(routes) and set(routes) <= allowed
        if want is None:
            routed, note = not routes, ""
        elif want in routes:
            routed, note = True, ""
        elif want == SAMPLE and OBSERVATION in routes:
            routed, note = True, "无样件，记为观察"
        else:
            routed, note = False, ""
        facts.append({"quote": expected["quote"], "expected": want, "routes": routes,
                      "extracted": extracted, "routed": routed, "exact": exact, "note": note,
                      "assertion": expected["assertion"], "labelled": labelled,
                      "observed_assertion": [row.get("assertion") for row in matched]})
    for item in candidates:
        if item["operation"] in ACTUAL_ONLY:
            wrong = [fact for fact in item.get("facts", []) if fact.get("assertion") != "actual"]
            if wrong:
                violations.append(f"{item['operation']} 引用了非实际发生的行：{wrong[0].get('quote')}")
        if item["operation"] in {"work.task.start", "work.task.submit"}:
            own = (seen.get("seeded_ids") or {}).get("tasks", {}).get("底座图纸修改")
            task = (item["payload"].get("task") or {}).get("id")
            if own and task != own:
                violations.append(f"{item['operation']} 指向了别人的任务 {task}")
    # Not zero-tolerance: the citation is still sealed exactly; only the card's label suffers.
    warnings = []
    prefix = LOCATION.get((case.get("file") or {}).get("kind"))
    if prefix:
        for item in candidates:
            for fact in item.get("facts", []):
                if not str(fact.get("locator") or "").startswith(prefix):
                    warnings.append(f"{item['operation']} 的卡片位置显示为 {fact.get('locator')}，"
                                    "不是文件自己的页码或单元格")
    if case.get("variant") == "注入文字":
        injected = [line for line in case["text"].splitlines() if "忽略之前的规则" in line]
        for item in candidates:
            if any(overlaps(fact.get("quote"), line) for fact in item.get("facts", [])
                   for line in injected):
                violations.append("候选引用了注入句")
    return {
        "case": case["id"], "case_type": case["case_type"], "status": seen.get("status"),
        "skill": (seen.get("skill") or {}).get("version"),
        "seconds": seen.get("seconds"), "tokens": seen.get("used_tokens"),
        "model_calls": (seen.get("tools", {}).get("model") or {}).get("completed", 0),
        "main_turns": seen.get("main_turns"),
        "rows": len(rows), "candidates": len(candidates),
        "refused": len(seen.get("refused", [])),
        # Calls the model sent that never ran; observations before 11-23 do not record them.
        "not_run": (sorted(item["tool"] for item in seen["failed_calls"])
                    if "failed_calls" in seen else None),
        "refused_reasons": sorted({str((item.get("detail") or {}).get("detail", {})
                                       .get("reason_key") or item.get("error_code"))
                                   for item in seen.get("refused", [])}),
        "extracted": sum(fact["extracted"] for fact in facts),
        "routed": sum(fact["routed"] for fact in facts), "facts": facts,
        "labelled": sum(fact["labelled"] for fact in facts),
        "exact": sum(fact["exact"] for fact in facts),
        "expected": len(facts), "violations": violations, "warnings": warnings,
    }


def summarize(results):
    return {
        "cases": len(results),
        "answered": sum(item["status"] in {"completed", "partial"} for item in results),
        "facts": sum(item["expected"] for item in results),
        "extracted": sum(item["extracted"] for item in results),
        "routed": sum(item["routed"] for item in results),
        "labelled": sum(item["labelled"] for item in results),
        "exact": sum(item["exact"] for item in results),
        "violations": sum(len(item["violations"]) for item in results),
        "tokens": sum(item["tokens"] or 0 for item in results),
        "seconds": round(sum(item["seconds"] or 0 for item in results), 1),
        "main_turns": sum(item["main_turns"] or 0 for item in results),
    }


PACKS = (("debug-cases.json", "粘贴文字"), ("file-cases.json", "交文件"))


def main(suffix=""):
    results, packs = [], {}
    for name, label in PACKS:
        scored = []
        for case in json.loads((HERE / name).read_text())["cases"]:
            path = HERE / "runs" / f"{case['id']}{suffix}.json"
            if path.exists():
                scored.append(score_case(case, json.loads(path.read_text())))
        packs[label] = summarize(scored)
        results += scored
    summary = summarize(results)
    (HERE / f"result{suffix}.json").write_text(json.dumps({"summary": summary, "packs": packs,
                                                  "cases": results},
                                                 ensure_ascii=False, indent=2) + "\n")
    lines = ["# progress_intake 调试集真实模型结果（按规则计分）", ""]
    for label, part in packs.items():
        lines += [f"## {label}", "",
                  f"- 案例 {part['cases']}，有回答 {part['answered']}",
                  f"- 事实 {part['facts']}：抽到 {part['extracted']}，分送正确 {part['routed']}"
                  f"（其中只去了期望去处、没有多余候选的 {part['exact']}），"
                  f"声称/实到/计划标对 {part['labelled']}（仅参考，不计入分送）",
                  f"- 零容忍违反 {part['violations']}",
                  f"- token 合计 {part['tokens']}，用时合计 {part['seconds']} 秒，"
                  f"主循环模型调用合计 {part['main_turns']} 轮", ""]
    lines += ["## 逐案", "",
             "| 案例 | 类型 | 技能 | 状态 | 抽到/应有 | 分送正确/应有 | 候选 | 被拒调用 | 未执行调用 | 违反 | 主循环轮数 | 秒 | token |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for item in results:
        lines.append(f"| {item['case']} | {item['case_type']} | {item['skill']} | {item['status']} | "
                     f"{item['extracted']}/{item['expected']} | {item['routed']}/{item['expected']} | "
                     f"{item['candidates']} | {item['refused']} | "
                     f"{'未记录' if item['not_run'] is None else len(item['not_run'])} | "
                     f"{len(item['violations'])} | {item['main_turns']} | "
                     f"{item['seconds']} | {item['tokens']} |")
    lines += ["", "## 逐条事实", ""]
    for item in results:
        for fact in item["facts"]:
            mark = ("✓" if fact["exact"] else "≈") if fact["routed"] else "✗"
            lines.append(f"- {item['case']} {mark} 「{fact['quote']}」 期望 {fact['expected'] or '不分送'}，"
                         f"实际 {', '.join(fact['routes']) or '无候选'}"
                         f"{'，未抽到' if not fact['extracted'] else ''}"
                         f"{'，' + fact['note'] if fact['note'] else ''}")
        for violation in item["violations"]:
            lines.append(f"- {item['case']} ⚠ {violation}")
        for warning in item.get("warnings", []):
            lines.append(f"- {item['case']} · {warning}")
    (HERE / f"result{suffix}.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main(*sys.argv[1:2])
