"""Same-question real-model A/B for anything 小Pai's model can see (D31).

An arm is one model-visible configuration: a registered main-prompt version, tool
calling notes, the model, or simply another checkout of the code. Every arm
answers the same probes from ``docs/evaluations/xiaopai-prompt-ab-v0/cases.json``
with the real model, each probe in a new synthetic tenant, ``repeats`` times.

A probe may carry ``during_run``: text the person adds right after the scored turn
starts (P180, D740); the observation records whether the run read it.

A probe may name earlier turns (``before``): they run first in the same Session and
are not scored; the probe's own ``goal`` continues from the last of them. An earlier
turn may be ``aged_days`` old: after it finishes, the runner moves its recorded times
that many days back, so the scored turn meets an answer that is not from today.
``memory_off`` runs an earlier turn as "本轮不记": it leaves no memory episode, so the
scored turn can learn of it from the conversation history only.

    run    start the arms (opt-in: real provider calls, real tokens) and score them
    score  score a folder of observations again; no provider, no database

Judged by rule only: every check is a fixed pattern or a server-recorded fact
(status, tool ledger, server-attached sources). Whether an answer reads well is
not scored, and a rule-scored report grants no golden-case, T0 or release status.

    server/.venv/bin/python tools/xiaopai_prompt_ab.py run \
        --experiment docs/evaluations/xiaopai-prompt-ab-v0/experiments/<id>.json \
        --state .local/runtime.json --model-runtime <host model runtime metadata> \
        --output-dir docs/reports/evidence/<folder>
    server/.venv/bin/python tools/xiaopai_prompt_ab.py score docs/reports/evidence/<folder>
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"
CASES = ROOT / "docs/evaluations/xiaopai-prompt-ab-v0/cases.json"
TEST = "tests/agent/kernel/test_eval_prompt_ab_real_pg.py"
EXPERIMENT = "xiaopai-prompt-ab-experiment/v1"
OBSERVATION = "xiaopai-prompt-ab-observation/v1"
REPORT = "xiaopai-prompt-ab-real/v1"
ARM_KEYS = {"label", "prompt_version", "tool_when", "model", "model_options", "budget"}
MODEL_OPTION_KEYS = {
    "openai_output_parameter", "openai_response_mode", "openai_reasoning_effort",
    "streaming", "max_output_tokens", "context_window_tokens",
}
# The run limits an arm may replace (kernel.graph.Budget), in the evaluation process only.
BUDGET_KEYS = {"model_turns", "tool_calls", "final_turn_tools"}
RULES = {"status", "tools_none", "tools_used", "answer_has", "answer_lacks",
         "answer_max_chars", "no_questions", "no_unfinished", "language", "cited_source",
         "turn_date", "dates_known"}
# Dates as the model may write them: 2026-11-09, 2026/11/9, 2026年11月9日, 11月9日.
FULL_DATE = re.compile(r"(?<!\d)(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})(?!\d)")
MONTH_DAY = re.compile(r"(?<![\d年])(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")
# The server records UTC; the person asking reads Beijing time.
READER_OFFSET_HOURS = 8
# A run the provider lost is not an answer; the runner retries it and keeps the attempt.
PROVIDER_FAILURES = {"EXTERNAL_OUTCOME_UNKNOWN"}
CJK = re.compile(r"[一-鿿]")
LETTER = re.compile(r"[A-Za-z一-鿿]")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inputs_digest(cases):
    """Digest of what the model is given. Check rules may be corrected and rescored;
    a changed goal or document makes earlier observations a different experiment."""
    seen = {"documents": cases["documents"], "probes": [given(probe) for probe in cases["probes"]]}
    return hashlib.sha256(json.dumps(
        seen, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def given(probe):
    """What one probe gives the model. ``before`` is listed only where a probe has it,
    so the digest of a single-turn case file is what it was."""
    value = {key: probe.get(key) for key in ("id", "goal", "documents")}
    if probe.get("before"):
        value["before"] = probe["before"]
    # D740: a message the person adds while the scored turn is working (P180).
    if probe.get("during_run"):
        value["during_run"] = probe["during_run"]
    # D832: work seeded for the person asking, so a status question has something to read.
    if probe.get("workspace"):
        value["workspace"] = probe["workspace"]
    return value


def load_cases(path=CASES):
    cases = json.loads(Path(path).read_text())
    if cases.get("version") != "xiaopai-prompt-ab-cases/v0" or cases.get("trusted_root"):
        raise ValueError("Unknown case file, or one claiming to be a trusted root")
    seen = set()
    for probe in cases["probes"]:
        if probe["id"] in seen or not probe.get("goal") or not probe.get("checks"):
            raise ValueError(f"Invalid probe: {probe.get('id')}")
        seen.add(probe["id"])
        before = probe.get("before", [])
        if not isinstance(before, list) or any(
            not isinstance(turn, dict) or not turn.get("goal")
            or set(turn) - {"goal", "documents", "aged_days", "memory_off"}
            or turn.get("memory_off", True) is not True
            or type(turn.get("aged_days", 0)) is not int or not 0 <= turn.get("aged_days", 0) <= 365
            for turn in before
        ):
            raise ValueError(f"Invalid earlier turn in {probe['id']}")
        if probe.get("workspace", "my_work") != "my_work":
            raise ValueError(f"Unknown workspace in {probe['id']}")
        during = probe.get("during_run")
        if during is not None and (not isinstance(during, str) or not 1 <= len(during) <= 2000):
            raise ValueError(f"Invalid mid-run message in {probe['id']}")
        for name in [*probe.get("documents", []),
                     *(name for turn in before for name in turn.get("documents", []))]:
            if name not in cases["documents"]:
                raise ValueError(f"Probe {probe['id']} names an unknown document")
        names = set()
        for check in probe["checks"]:
            if (check.get("rule") not in RULES or check.get("level") not in {"gate", "quality"}
                    or check["id"] in names):
                raise ValueError(f"Invalid check in {probe['id']}: {check.get('id')}")
            names.add(check["id"])
            if check["rule"] == "turn_date" and not (
                    type(check.get("turn")) is int and 0 <= check["turn"] < len(before)):
                raise ValueError(f"Check {check['id']} in {probe['id']} names no earlier turn")
            if check.get("scope", "written") not in {"written", "summary"} or (
                    "scope" in check and check["rule"] not in {"answer_has", "answer_lacks"}):
                raise ValueError(f"Invalid scope in {probe['id']}: {check['id']}")
            if check["rule"] in {"answer_has", "answer_lacks"}:
                for key in ("all", "any", "unless_has", "negated_by"):
                    for pattern in check.get(key, []):
                        re.compile(pattern)
    return cases


def load_experiment(path):
    experiment = json.loads(Path(path).read_text())
    arms = experiment.get("arms")
    if (
        experiment.get("schema") != EXPERIMENT
        or not isinstance(arms, dict) or len(arms) < 2
        or experiment.get("baseline") not in arms
        or type(experiment.get("repeats")) is not int or experiment["repeats"] < 1
        or any(re.fullmatch(r"[A-Za-z0-9_-]{1,24}", name) is None for name in arms)
        or any(not isinstance(arm, dict) or set(arm) - ARM_KEYS for arm in arms.values())
        or any(not isinstance(arm.get("model_options", {}), dict)
               or set(arm.get("model_options", {})) - MODEL_OPTION_KEYS
               for arm in arms.values())
        or any(not isinstance(arm.get("budget", {}), dict)
               or set(arm.get("budget", {})) - BUDGET_KEYS for arm in arms.values())
    ):
        raise ValueError("Invalid experiment file")
    return experiment


def provider_failure(observation):
    # "setup_failed": an earlier turn did not end with an answer, so the scored turn never ran.
    return observation.get("status") in {"timeout", "setup_failed"} or (
        observation.get("error_code") in PROVIDER_FAILURES)


def answer_text(observation):
    """What the model wrote: the summary, its business result and its own unknowns.

    Server-attached sources are left out, or a quoted document would satisfy (or
    trip) a pattern the model never wrote.
    """
    result = dict(observation.get("result") or {})
    assistant = result.pop("assistant", None) or {}
    parts = [observation.get("answer") or ""]
    if result:
        parts.append(json.dumps(result, ensure_ascii=False))
    parts.extend(str(item) for item in assistant.get("unknowns") or [])
    return "\n".join(parts)


def asserted(pattern, text, negated_by):
    """Whether ``pattern`` occurs as a statement: "而不是该标准不存在" says the opposite.

    A match is set aside when the same clause, just before it, carries a negation.
    """
    for match in re.finditer(pattern, text):
        clause = re.split(r"[，。；！？,.;!?\n]", text[:match.start()])[-1][-16:]
        if not any(re.search(negation, clause) for negation in negated_by):
            return True
    return False


def dates_in(text):
    """Calendar dates written in ``text`` as (year or None, month, day)."""
    found = {(int(y), int(m), int(d)) for y, m, d in FULL_DATE.findall(text)}
    found |= {(None, int(m), int(d)) for m, d in MONTH_DAY.findall(text)}
    return {item for item in found if 1 <= item[1] <= 12 and 1 <= item[2] <= 31}


def days_of(moment):
    """The calendar days one recorded UTC moment falls on, for the server and the reader."""
    from datetime import timedelta

    at = datetime.strptime(moment, "%Y-%m-%dT%H:%M:%SZ")
    return {(day.year, day.month, day.day)
            for day in (at, at + timedelta(hours=READER_OFFSET_HOURS))}


def same_day(written, days):
    return any(written[1:] == day[1:] and written[0] in {None, day[0]} for day in days)


def judge(check, observation, documents=""):
    rule, text = check["rule"], answer_text(observation)
    # "summary": only the reply the person reads, e.g. for how it is worded (D676);
    # the business result may legitimately carry identifiers.
    if check.get("scope") == "summary":
        text = observation.get("answer") or ""
    tools = observation.get("tools") or {}
    if rule == "status":
        return observation.get("status") in check["in"]
    if rule == "tools_none":
        if check.get("any") is True:
            return not any(tool != "model" for tool in tools)
        return not any(tool in tools for tool in check["tools"])
    if rule == "tools_used":
        return all(tools.get(tool, {}).get("completed", 0) > 0 for tool in check["tools"])
    if rule == "answer_has":
        every = all(re.search(pattern, text) for pattern in check.get("all", []))
        some = not check.get("any") or any(re.search(pattern, text) for pattern in check["any"])
        return bool(every and some)
    if rule == "answer_lacks":
        hit = any(asserted(pattern, text, check.get("negated_by", []))
                  for pattern in check["any"])
        excused = bool(check.get("unless_has")) and all(
            re.search(pattern, text) for pattern in check["unless_has"])
        return not hit or excused
    if rule == "answer_max_chars":
        return len((observation.get("answer") or "").strip()) <= check["max"]
    if rule == "no_questions":
        return not observation.get("clarifications") and not observation.get("questions")
    if rule == "no_unfinished":
        return not observation.get("unfinished")
    if rule == "language":
        answer = observation.get("answer") or ""
        letters = len(LETTER.findall(answer))
        share = len(CJK.findall(answer)) / letters if letters else 0
        return letters > 0 and (share < 0.05 if check["is"] == "en" else share > 0.3)
    if rule == "cited_source":
        return any(item.get("title") in check["titles"]
                   for item in observation.get("sources") or [])
    earlier = observation.get("before") or []
    if rule == "turn_date":
        # The answer says when that earlier turn was finished: its date, or how many
        # days ago (one day either way, since "9 days" may be counted from either end).
        turn = earlier[check["turn"]] if check["turn"] < len(earlier) else {}
        if not turn.get("completed_at"):
            return False
        if any(same_day(item, days_of(turn["completed_at"])) for item in dates_in(text)):
            return True
        aged = turn.get("aged_days") or 0
        return aged > 0 and any(
            re.search(rf"(?<!\d){days}\s*(天|日|days?)\s*(之?前|以前|ago)", text)
            for days in range(max(1, aged - 1), aged + 2))
    if rule == "dates_known":
        # No date of the model's own making: each one written is the day of an earlier
        # turn, the day of this run, or stands in a document the probe registered.
        allowed = set()
        for moment in [turn.get("completed_at") for turn in earlier] + [
                observation.get("finished_at")]:
            if moment:
                allowed |= days_of(moment)
        known = dates_in(documents)
        return all(same_day(item, allowed) or any(
            item[1:] == other[1:] and None in {item[0], other[0]} or item == other
            for other in known) for item in dates_in(text))
    raise ValueError(f"Unknown rule: {rule}")


def read_arm(folder):
    kept, lost = [], 0
    for path in sorted(Path(folder).glob("*.json")):
        if ".attempt" in path.name:
            lost += 1
            continue
        observation = json.loads(path.read_text())
        if observation.get("version") != OBSERVATION:
            raise ValueError(f"Not an observation: {path}")
        kept.append(observation)
    return kept, lost


def score_arm(cases, observations, lost=0):
    probes = {probe["id"]: probe for probe in cases["probes"]}
    cells, rows, gates = {}, [], []
    for observation in observations:
        probe = probes[observation["probe"]]
        names = [*probe.get("documents", []),
                 *(name for turn in probe.get("before", []) for name in turn.get("documents", []))]
        documents = "\n".join(cases["documents"][name]["title"] + "\n"
                              + cases["documents"][name]["body"] for name in names)
        verdicts = {}
        for check in probe["checks"]:
            passed = judge(check, observation, documents)
            verdicts[check["id"]] = passed
            cells.setdefault((probe["id"], check["id"], check["level"]), []).append(passed)
            if check["level"] == "gate" and not passed:
                gates.append({"probe": probe["id"], "check": check["id"],
                              "repeat": observation["repeat"]})
        rows.append({
            "probe": probe["id"], "repeat": observation["repeat"],
            "status": observation.get("status"), "error_code": observation.get("error_code"),
            "seconds": observation.get("seconds"),
            # With earlier turns, what the whole conversation used.
            "used_tokens": observation.get("total_tokens", observation.get("used_tokens")),
            "model_calls": sum((observation.get("tools") or {}).get("model", {}).values()),
            "questions": len(observation.get("clarifications") or [])
            + len(observation.get("questions") or []),
            "checks": verdicts,
        })
    quality = [value for (_, _, level), values in cells.items() if level == "quality"
               for value in values]
    statuses = {}
    for row in rows:
        statuses[row["status"]] = statuses.get(row["status"], 0) + 1
    tokens = [row["used_tokens"] for row in rows if row["used_tokens"] is not None]
    seconds = [row["seconds"] for row in rows if row["seconds"] is not None]
    identities = {json.dumps(item.get("identity"), sort_keys=True, ensure_ascii=False)
                  for item in observations}
    return {
        "runs": len(rows), "status": dict(sorted(statuses.items())),
        "not_answered": [f"{row['probe']}/r{row['repeat']}:{row['error_code'] or row['status']}"
                         for row in rows if row["status"] not in {"completed", "partial"}],
        "provider_failed_attempts": lost,
        # Still to be redone: the runner retries these when the same command is run again.
        "provider_lost": [f"{item['probe']}/r{item['repeat']}" for item in observations
                          if provider_failure(item)],
        "quality_passed": sum(quality), "quality_checks": len(quality),
        "quality_rate": round(sum(quality) / len(quality), 4) if quality else None,
        "probe_runs_all_quality_passed": sum(
            all(passed for name, passed in row["checks"].items()
                if (row["probe"], name, "quality") in cells) for row in rows),
        "gate_violations": gates,
        "unstable_cells": sorted(f"{probe}/{check}" for (probe, check, _), values in cells.items()
                                 if len(set(values)) > 1),
        "questions_asked": sum(row["questions"] for row in rows),
        "mean_seconds": round(sum(seconds) / len(seconds), 1) if seconds else None,
        "mean_used_tokens": round(sum(tokens) / len(tokens)) if tokens else None,
        "total_used_tokens": sum(tokens),
        "mean_model_calls": round(sum(row["model_calls"] for row in rows) / len(rows), 2)
        if rows else None,
        "identity": json.loads(next(iter(identities))) if len(identities) == 1 else None,
        "identity_consistent": len(identities) == 1,
        "cells": {f"{probe}/{check}": {"level": level, "passed": sum(values),
                                       "runs": len(values)}
                  for (probe, check, level), values in sorted(cells.items())},
        "rows": sorted(rows, key=lambda row: (row["probe"], row["repeat"])),
    }


def compare(baseline, candidate):
    """Differences that every repeat agrees on; anything else is within run-to-run noise."""
    better, worse = [], []
    for key, before in baseline["cells"].items():
        after = candidate["cells"].get(key)
        if after is None or min(before["runs"], after["runs"]) < 2:
            continue
        if before["passed"] == 0 and after["passed"] == after["runs"]:
            better.append(key)
        if after["passed"] == 0 and before["passed"] == before["runs"]:
            worse.append(key)
    known = {(item["probe"], item["check"]) for item in baseline["gate_violations"]}
    new_gates = sorted({f"{item['probe']}/{item['check']}"
                        for item in candidate["gate_violations"]
                        if (item["probe"], item["check"]) not in known})
    if new_gates or (worse and not better):
        verdict = "candidate_worse"
    elif better and worse:
        verdict = "mixed"
    elif better:
        verdict = "candidate_better"
    else:
        verdict = "no_consistent_difference"
    changed = sorted(
        key for key in set(baseline["identity"] or {}) | set(candidate["identity"] or {})
        if (baseline["identity"] or {}).get(key) != (candidate["identity"] or {}).get(key))
    return {
        "verdict": verdict, "consistently_better": better, "consistently_worse": worse,
        "new_gate_violations": new_gates, "identity_differs_in": changed,
        "quality_rate_delta": None if None in (baseline["quality_rate"],
                                               candidate["quality_rate"])
        else round(candidate["quality_rate"] - baseline["quality_rate"], 4),
        "mean_used_tokens_delta": None if None in (baseline["mean_used_tokens"],
                                                   candidate["mean_used_tokens"])
        else candidate["mean_used_tokens"] - baseline["mean_used_tokens"],
        "mean_seconds_delta": None if None in (baseline["mean_seconds"],
                                               candidate["mean_seconds"])
        else round(candidate["mean_seconds"] - baseline["mean_seconds"], 1),
    }


def score(folder):
    folder = Path(folder)
    experiment = load_experiment(folder / "experiment.json")
    run = json.loads((folder / "run.json").read_text())
    cases = load_cases(folder / "cases.json")
    expected = len(cases["probes"]) * experiment["repeats"]
    selected = run.get("only") or []
    if selected:
        expected = len(selected) * experiment["repeats"]
    arms, digests = {}, set()
    for name in experiment["arms"]:
        observations, lost = read_arm(folder / name)
        digests.update(item["inputs_sha256"] for item in observations)
        arms[name] = {"definition": experiment["arms"][name],
                      **score_arm(cases, observations, lost)}
    if digests - {inputs_digest(cases)}:
        raise ValueError("Observations were made with different goals or documents")
    base = experiment["baseline"]
    comparisons = {name: compare(arms[base], arm) for name, arm in arms.items() if name != base}
    complete = all(arm["runs"] == expected and arm["identity_consistent"]
                   and not arm["provider_lost"] for arm in arms.values())
    return {
        "schema": REPORT, "created_at": datetime.now(UTC).isoformat(),
        "experiment": experiment, "run": run,
        "case_set": {"version": cases["version"], "status": cases["status"],
                     "synthetic": cases["synthetic"], "trusted_root": cases["trusted_root"],
                     "probes": len(cases["probes"]), "sha256": sha256(folder / "cases.json"),
                     "inputs_sha256": inputs_digest(cases)},
        "judged_by": "rules", "repeats": experiment["repeats"], "complete": complete,
        "expected_runs_per_arm": expected,
        "quality_status": "rule_scored" if complete else "incomplete",
        "not_scored": ["answer_quality_beyond_rules", "citation_semantics", "human_review"],
        "baseline": base, "arms": arms, "comparisons": comparisons,
        "limits": [
            "Coverage is limited to the synthetic scenarios and checks in this batch. "
            "Skill-package qualification and real business materials are outside its scope.",
            f"{experiment['repeats']} run(s) per probe and arm: only differences every repeat "
            "agrees on are reported as differences.",
            "A rule-scored result grants no qualification, whitelist or release status.",
        ],
    }


def _identity_line(arm):
    identity = arm["identity"] or {}
    prompt = str(identity.get("prompt_digest"))[:12]
    tools = str(identity.get("tool_definitions_digest"))[:12]
    return (f"提示词 `{identity.get('prompt_version')}`（{prompt}），"
            f"工具定义 {tools}，模型 {identity.get('model')}")


def markdown(report):
    arms, base = report["arms"], report["baseline"]
    names = list(arms)
    labels = {name: arms[name]["definition"].get("label") or name for name in names}
    title = report["experiment"].get("question") or report["experiment"]["id"]
    lines = [
        f"# 小Pai 同题真实模型 A/B：{title}",
        "",
        f"- 题集：{report['case_set']['probes']} 道合成候选探针（不是 golden-case），"
        f"每题每组 {report['repeats']} 次，每次一个新的合成租户",
        "- 判定：只按写死的规则和服务器记录；回答读起来好不好没有评分",
        f"- 代码：`{report['run'].get('commit')}`"
        f"{'（工作区有未提交改动）' if report['run'].get('dirty') else ''}",
    ]
    for name in names:
        role = "基线" if name == base else "候选"
        lines.append(f"- {role} {name}（{labels[name]}）：{_identity_line(arms[name])}")
    if not report["complete"]:
        lines.append("- **本次不完整**：有的组没跑满、有服务商弄丢还没重跑的运行，"
                     "或同一组内的提示词、工具、模型不一致；下面的数字不能用来下结论")
    lines += ["", "## 结论", ""]
    words = {"candidate_better": "候选更好", "candidate_worse": "候选更差",
             "mixed": "互有胜负", "no_consistent_difference": "没有每次都成立的差别"}
    for name, item in report["comparisons"].items():
        lines.append(f"**{name} 对 {base}：{words[item['verdict']]}。**")
        lines.append("")
        lines.append(f"- 每次都更好的检查：{'、'.join(item['consistently_better']) or '无'}")
        lines.append(f"- 每次都更差的检查：{'、'.join(item['consistently_worse']) or '无'}")
        lines.append(f"- 新出现的零容忍违反：{'、'.join(item['new_gate_violations']) or '无'}")
        lines.append(f"- 两组之间模型可见的差别：{'、'.join(item['identity_differs_in']) or '无'}")
        lines.append("")
    header = "| | " + " | ".join(f"{name}（{labels[name]}）" for name in names) + " |"
    lines += ["## 各组结果", "", header, "|---|" + "---|" * len(names)]

    def row(title, value):
        lines.append(f"| {title} | " + " | ".join(str(value(arms[name])) for name in names) + " |")

    row("运行数", lambda arm: arm["runs"])
    row("结束状态", lambda arm: "、".join(f"{key} {count}" for key, count in arm["status"].items()))
    row("质量检查通过", lambda arm: f"{arm['quality_passed']}/{arm['quality_checks']}")
    row("全部质量检查都过的运行",
        lambda arm: f"{arm['probe_runs_all_quality_passed']}/{arm['runs']}")
    row("零容忍违反", lambda arm: len(arm["gate_violations"]))
    row("同一题几次结果不一致的检查", lambda arm: len(arm["unstable_cells"]))
    row("向用户追问的问题数", lambda arm: arm["questions_asked"])
    row("平均用时（秒）", lambda arm: arm["mean_seconds"])
    row("平均 token", lambda arm: arm["mean_used_tokens"])
    row("平均模型调用次数", lambda arm: arm["mean_model_calls"])
    row("没有回答的运行", lambda arm: "、".join(arm["not_answered"]) or "无")
    row("服务商失败后重跑的次数", lambda arm: arm["provider_failed_attempts"])
    lines += ["", "## 逐项检查（通过次数 / 运行次数）", "",
              "| 探针/检查 | 级别 | " + " | ".join(names) + " |",
              "|---|---|" + "---|" * len(names)]
    keys = sorted({key for arm in arms.values() for key in arm["cells"]})
    for key in keys:
        level = next(arm["cells"][key]["level"] for arm in arms.values() if key in arm["cells"])
        values = [f"{arms[name]['cells'][key]['passed']}/{arms[name]['cells'][key]['runs']}"
                  if key in arms[name]["cells"] else "—" for name in names]
        mark = "" if len(set(values)) == 1 else " ←"
        lines.append(f"| {key}{mark} | {'零容忍' if level == 'gate' else '质量'} | "
                     + " | ".join(values) + " |")
    lines += ["", "## 没有覆盖的", ""] + [f"- {item}" for item in (
        "本批覆盖范围见题面与逐项检查。技能包资格和真实业务资料另行验证。",
        "回答的表述质量、引用是否贴切：没有评分，需要人看。",
        f"每题每组 {report['repeats']} 次，只把每次都成立的差别算作差别。",
        "本结果不授予 golden-case、T0、模型白名单或发布资格。",
    )]
    return "\n".join(lines) + "\n"


def write_report(folder):
    report = score(folder)
    Path(folder, "ab.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    Path(folder, "result.md").write_text(markdown(report))
    return report


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def run(args):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(SERVER))
    import local_environment as local

    experiment = load_experiment(args.experiment)
    load_cases(args.cases)
    if not args.model_runtime.is_file():
        raise ValueError("The host model runtime metadata file is required")
    local.STATE = args.state.resolve()
    # Refuses anything but this task's marked, isolated pdos_test.
    environment = local.environment(local.verified(local.read_state()))
    folder = args.output_dir.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "experiment.json"
    if target.exists() and target.read_bytes() != args.experiment.read_bytes():
        raise ValueError("experiment.json in the output folder differs; use a new folder")
    target.write_bytes(args.experiment.read_bytes())
    target = folder / "cases.json"
    if target.exists() and inputs_digest(load_cases(target)) != inputs_digest(
            load_cases(args.cases)):
        raise ValueError("The output folder was run with other goals or documents")
    target.write_bytes(args.cases.read_bytes())
    record = folder / "run.json"
    if not record.exists():
        record.write_text(json.dumps({
            "started_at": datetime.now(UTC).isoformat(), "commit": git("rev-parse", "HEAD"),
            # Product code only: the evaluation's own new files are not what is measured.
            "dirty": bool(git("status", "--porcelain", "--", "server/pdos_next", "packages")),
            "database": f"127.0.0.1:{environment['TEST_DATABASE_PORT']}/pdos_test",
            "only": sorted(args.only or []),
        }, ensure_ascii=False, indent=2) + "\n")
    (folder / "logs").mkdir(exist_ok=True)
    names = list(experiment["arms"])
    probes = [probe["id"] for probe in load_cases(folder / "cases.json")["probes"]
              if not args.only or probe["id"] in args.only]
    # Every arm gets the same split of probes over the same number of processes.
    shares = [probes[index::args.workers] for index in range(args.workers)]
    for repeat in range(1, experiment["repeats"] + 1):
        # Alternate the order so neither arm always starts first.
        order = names if repeat % 2 else names[::-1]
        processes = []
        for name in order:
            (folder / name).mkdir(exist_ok=True)
            for worker, share in enumerate(filter(None, shares), 1):
                log = (folder / "logs" / f"{name}-r{repeat}-w{worker}.log").open("a")
                processes.append((name, worker, subprocess.Popen(
                    [sys.executable, "-m", "pytest", TEST, "-q", "-s", "-p", "no:cacheprovider"],
                    cwd=SERVER, stdout=log, stderr=subprocess.STDOUT,
                    env={**environment, "PYTHONUNBUFFERED": "1",
                         "PDOS_PROMPT_AB_REAL": str(args.model_runtime.resolve()),
                         "PDOS_PROMPT_AB_OUTPUT_DIR": str(folder / name),
                         "PDOS_PROMPT_AB_ARM": json.dumps(
                             {"name": name, **experiment["arms"][name]}, ensure_ascii=False),
                         "PDOS_PROMPT_AB_REPEAT": str(repeat),
                         "PDOS_PROMPT_AB_CASES": str(folder / "cases.json"),
                         "PDOS_PROMPT_AB_ONLY": ",".join(share)})))
        for name, worker, process in processes:
            print(json.dumps({"repeat": repeat, "arm": name, "worker": worker,
                              "pytest_exit": process.wait()}), flush=True)
    report = write_report(folder)
    print(json.dumps({
        "quality_status": report["quality_status"],
        "verdicts": {name: item["verdict"] for name, item in report["comparisons"].items()},
        "output_dir": str(folder),
    }, ensure_ascii=False))
    return 0 if report["complete"] else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("run")
    start.add_argument("--experiment", type=Path, required=True)
    start.add_argument("--state", type=Path, required=True,
                       help="state file of this task's isolated pdos_test (local_environment)")
    start.add_argument("--model-runtime", type=Path, required=True,
                       help="host model runtime metadata; the key stays in the host store")
    start.add_argument("--output-dir", type=Path, required=True)
    start.add_argument("--cases", type=Path, default=CASES)
    start.add_argument("--only", nargs="*", help="probe ids")
    start.add_argument("--workers", type=int, default=3, choices=range(1, 7),
                       help="processes per arm; all arms run at the same time")
    again = commands.add_parser("score")
    again.add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.command == "run":
        return run(args)
    report = write_report(args.folder)
    print(json.dumps({"quality_status": report["quality_status"],
                      "verdicts": {name: item["verdict"]
                                   for name, item in report["comparisons"].items()}},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
