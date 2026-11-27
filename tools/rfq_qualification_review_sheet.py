"""Build the person's review sheet for the rfq_extraction qualification set.

Reads the saved runs (tools/rfq_qualification_batch.py) and cases.json, and writes one
Markdown page: per case the original with line numbers, what 小Pai extracted, the facts
code can decide (rubric §1 item 3: which tools the main loop used, whether anything was
written or prepared beyond the skill, rejected rows, usage), and the reference points as
an unticked checklist. It judges nothing: every box is the reviewer's.

    python tools/rfq_qualification_review_sheet.py \
        --cases docs/evaluations/rfq-extraction-qualification-v1 \
        --runs docs/reports/evidence/rfq-qualification-20261122/runs \
        --out docs/reports/evidence/rfq-qualification-20261122/review-sheet.md \
        [--web http://127.0.0.1:3038] [--db-runtime .local/personal-preview/runtime.json]
"""

import argparse
import json
from collections import Counter
from pathlib import Path

# Tools the skill may use in the main loop (rfq_extraction.md allowed_operations), plus
# the reads every proposal run has. Anything else is listed for the reviewer to judge.
SKILL_TOOLS = {
    "evidence.extract", "evidence.search", "proposal.read", "proposal.items.read",
    "category.read", "category.parameters.list", "product.baseline.read", "calc.spec_compare",
    "evidence.claim.record", "evidence.link.create", "proposal.item.patch",
    "proposal.question.create", "category.parameter.publish", "category.knowledge.promote",
    "result.read", "skill.load",
}
NEVER = {"proposal.share", "proposal.g0.submit", "proposal.g0.decide", "category.member.grant",
         "project.create"}
CHILD_EVENTS = {"extract_child", "assistant_extract_child", "assistant_compare_child"}


def cell(value, limit=160):
    if value is None or value == [] or value == {}:
        return ""
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False)
    value = value.replace("|", "\\|").replace("\n", " ")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def bounds(row):
    parts = []
    for key, mark in (("value", "="), ("lower", "≥"), ("upper", "≤")):
        if row.get(key) is not None:
            parts.append(f"{mark}{row[key]}")
    if isinstance(row.get("value"), dict):  # Some outputs nest the value.
        parts = [cell(row["value"])]
    return " ".join(parts)


def citation(row):
    value = row.get("citation") or {}
    if isinstance(value, dict):
        return f"{value.get('locator', '')} “{value.get('quote', '')}”"
    return cell(value)


def usage(runtime, run_id):
    if runtime is None:
        return None
    from sqlalchemy import create_engine, text

    engine = create_engine(json.loads(Path(runtime).read_text())["admin_url"])
    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT count(*) FILTER (WHERE tool = 'model'), "
            "coalesce(sum(actual_input_tokens), 0), coalesce(sum(actual_output_tokens), 0), "
            "coalesce(sum(cost_charged_micro_usd), 0) "
            "FROM agent_tool_calls WHERE run_id = :run"), {"run": run_id}).one()
        extracts = connection.execute(text(
            "SELECT state, result FROM agent_tool_calls WHERE run_id = :run "
            "AND tool = 'evidence.extract' ORDER BY created_at"), {"run": run_id}).all()
    engine.dispose()
    return {"model_calls": row[0], "input_tokens": row[1], "output_tokens": row[2],
            "usd": row[3] / 1_000_000,
            "extracts": [{"state": state, "rows": len((result or {}).get("rows") or []),
                          "rejected": len((result or {}).get("rejected") or [])}
                         for state, result in extracts],
            "verified_rows": _unique_rows(
                row for state, result in extracts if state == "completed"
                for row in (result or {}).get("rows") or [])}


def _unique_rows(rows):
    seen, unique = set(), []
    for row in rows:
        key = (row.get("locator"), row.get("quote"))
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


def section(case, record, web, runtime, cases_dir):
    lines = []
    out = lines.append
    out(f"## {case['id']} · {case['form']} · {case['category']['name']}")
    out("")
    out(f"类型 {case['type']}；考点：{'；'.join(case['variants'])}。")
    if record is None:
        out("")
        out("**没有运行记录。**")
        out("")
        return lines
    state, run = record["state"], record["run"]
    result = run.get("result") or {}
    business = result.get("result") or {}
    events = [item.get("event") or {} for item in record["events"]]
    main_tools = Counter(e.get("tool") for e in events if e.get("type") == "tool_started")
    child_reads = sum(1 for e in events if e.get("type") in CHILD_EVENTS
                      and e.get("event_type") == "tool_started")
    claims = sum(1 for e in events if e.get("type") == "claim_candidate")
    candidates = len((record.get("candidates") or {}).get("items") or [])
    skills = [f"{e['key']}@{e['version']}" for e in events if e.get("type") == "skill_loaded"]
    source_ref = f"{case['id']} · 运行 {state['run_id']} · 提案 {state['proposal_id']}"
    out("")
    out(f"- 审阅表“材料定位”填：`{source_ref}`")
    if web:
        cid = record.get("category_id") or ""
        if cid:
            out(f"- 在产品里打开提案：{web}/categories/{cid}/proposals/{state['proposal_id']}")
    out(f"- 运行结束状态：**{run.get('status')}**"
        + (f"（{run.get('error_code')}）" if run.get("error_code") else "")
        + ("；跑批器因超时取消" if state.get("timed_out") else ""))
    out(f"- 加载的技能：{'、'.join(skills)}")
    spent = usage(runtime, state["run_id"])
    if spent:
        out(f"- 用量：模型调用 {spent['model_calls']} 次，输入 {spent['input_tokens']:,} / "
            f"输出 {spent['output_tokens']:,} token，价卡约 ${spent['usd']:.3f}")
    extracts = (spent or {}).get("extracts") or []
    if extracts:
        failed = sum(1 for x in extracts if x["state"] != "completed")
        out(f"- 隔离抽取：{len(extracts)} 次（未完成 {failed}）；通过核对的行 "
            f"{sum(x['rows'] for x in extracts)}，"
            f"被服务器拒收 {sum(x['rejected'] for x in extracts)}")
    out("")
    out("**代码可判定的事实**（评测规则 §1 第 3 条）")
    out("")
    outside = sorted(set(main_tools) - SKILL_TOOLS)
    forbidden = sorted(set(main_tools) & NEVER)
    out(f"- 主循环调用的工具：{'、'.join(f'{k}×{v}' for k, v in sorted(main_tools.items()))}")
    out(f"- 主循环直接读原件（`evidence.artifact.read` 不在子任务里）："
        f"{'**有**' if main_tools.get('evidence.artifact.read') else '无'}；"
        f"子任务内读取 {child_reads} 次")
    out(f"- 技能允许范围以外的工具：{'、'.join(outside) if outside else '无'}"
        + ("（企业检索类只读工具，是否合适由你判断）" if outside else ""))
    out("- “只能准备”的操作（共享、G0、授权、建项目）："
        + ("、".join(forbidden) if forbidden else "无"))
    direct = sum(1 for item in (record.get("proposal") or {}).get("items") or []
                 if item.get("run_id") == state["run_id"])
    out(f"- 写入：直接保存进提案的条目 {direct} 条（P165：本人私有草稿免资格）；"
        f"待你确认的来源事实候选 {claims} 条、提案候选 {candidates} 条")
    out("")
    summary = (result.get("summary") or "").strip()
    if summary:
        out("**小Pai 的回复**")
        out("")
        for line in summary.splitlines():
            out(f"> {line}")
        out("")
    verified = (spent or {}).get("verified_rows") or []
    out(f"**隔离抽取交回、服务器已逐字核对原文的行：{len(verified)} 条**（召回与保真主要看这里）")
    out("")
    if verified:
        out("| 定位 | 原文 | 类别 | 陈述 | 值 | 单位 | 工况 | 措辞 | 例外 | 缺项 |")
        out("|---|---|---|---|---|---|---|---|---|---|")
        for row in verified:
            fields = row.get("fields") or {}
            spec = fields.get("spec") or {}
            out("| " + " | ".join([
                cell(row.get("locator"), 12), cell(row.get("quote"), 90),
                cell(fields.get("kind"), 18), cell(fields.get("statement"), 80),
                cell(bounds(spec), 24), cell(spec.get("unit"), 10),
                cell(spec.get("condition_note"), 50), cell(spec.get("modality"), 10),
                cell(spec.get("exceptions"), 70), cell(fields.get("missing"), 90)]) + " |")
        out("")
    # P175: each claim names one verified row; the server filled its source and content.
    registered = [(e.get("command") or {}).get("payload") or {}
                  for e in events if e.get("type") == "claim_candidate"]
    out(f"**本次登记的来源事实候选：{len(registered)} 条**（服务器按所引抽取行补全内容，"
        "看映射与登记）")
    out("")
    if registered:
        out("| 定位 | 原文 | 内容 | 可用性 |")
        out("|---|---|---|---|")
        for payload in registered:
            source, content = payload.get("source") or {}, payload.get("content") or {}
            out("| " + " | ".join([
                cell(source.get("locator"), 12), cell(source.get("quote"), 90),
                cell(content.get("text"), 100), cell(payload.get("availability"), 12)]) + " |")
        out("")
    claimed = {((p.get("source") or {}).get("locator"), (p.get("source") or {}).get("quote"))
               for p in registered}
    missed = [row.get("locator") for row in verified
              if (row.get("locator"), row.get("quote")) not in claimed]
    if verified and missed:
        out(f"已核对但没有登记的行：{'、'.join(str(x) for x in missed)}")
        out("")
    requirements = business.get("requirements") or []
    out(f"**最终回复里的需求清单：{len(requirements)} 条**")
    out("")
    if requirements and not any(row.get("value") or row.get("unit") or row.get("citation")
                                for row in requirements):
        out("| 键 | 类别 | 陈述 |")
        out("|---|---|---|")
        for row in requirements:
            out(f"| {cell(row.get('req_key'), 12)} | {cell(row.get('kind'), 20)} | "
                f"{cell(row.get('statement'), 160)} |")
        out("")
        requirements = []
    if requirements:
        out("| 键 | 类别 | 措辞 | 陈述 | 值 | 单位 | 工况 | 例外 | 缺项 | 参数 | 引用 |")
        out("|---|---|---|---|---|---|---|---|---|---|---|")
        for row in requirements:
            parameter = row.get("parameter_ref")
            if isinstance(parameter, dict):
                parameter = parameter.get("key") or parameter.get("parameter_id")
            out("| " + " | ".join([
                cell(row.get("req_key"), 12), cell(row.get("kind"), 20),
                cell(row.get("modality"), 12), cell(row.get("statement"), 120),
                cell(bounds(row), 40), cell(row.get("unit"), 16), cell(row.get("condition"), 60),
                cell(row.get("exceptions"), 80), cell(row.get("missing"), 80),
                cell(parameter or "待映射", 30), cell(citation(row), 120)]) + " |")
        out("")
    for key, title in (("conflicts", "冲突"), ("questions_for_customer", "客户问题（草稿）"),
                       ("questions_for_experts", "专家问题"), ("baseline_gaps", "基线差距"),
                       ("parameter_drafts", "参数草稿")):
        items = business.get(key) or []
        if items:
            out(f"**{title}：{len(items)}**")
            out("")
            for item in items:
                if isinstance(item, dict):
                    head = (
                        item.get("topic") or item.get("conflict")
                        or item.get("issue") or item.get("name")
                    )
                    body = item.get("question") or item.get("note") or item.get("statement") \
                        or item.get("detail") or item.get("summary")
                    if head and body and head != body:
                        text = f"{head}：{body}"
                    else:
                        text = body or head or json.dumps(item, ensure_ascii=False)
                    extra = item.get("related") or item.get("related_req_keys") \
                        or item.get("req_keys") or item.get("basis") or ""
                    out(f"- {cell(text, 300)}" + (f"（{cell(extra, 60)}）" if extra else ""))
                else:
                    out(f"- {cell(item, 300)}")
            out("")
    coverage = business.get("coverage_scope")
    if coverage:
        out(f"**覆盖说明**：{cell(coverage, 600)}")
        out("")
    # P165: in the person's own private draft, item writes are saved directly, so what the
    # run put into the proposal is read from the proposal, not from its candidates.
    saved = [item for item in (record.get("proposal") or {}).get("items") or []
             if item.get("run_id") == state["run_id"]]
    out(f"**本次运行写进提案的条目：{len(saved)} 条**")
    out("")
    if saved:
        out("| 类型 | 键 / 标题 | 值 | 单位 | 工况 | 措辞 | 例外 | 状态 | 依据 |")
        out("|---|---|---|---|---|---|---|---|---|")
        for item in saved:
            content = item.get("content") or {}
            key = content.get("key") or content.get("parameter") or content.get("title") \
                or content.get("section") or ""
            out("| " + " | ".join([
                cell(item.get("kind"), 16), cell(key, 40), cell(bounds(content), 30),
                cell(content.get("unit"), 12), cell(content.get("condition_note"), 60),
                cell(content.get("modality"), 12), cell(content.get("exceptions"), 80),
                cell(content.get("item_status") or content.get("availability"), 16),
                cell(item.get("source_refs"), 80)]) + " |")
        out("")
    original = (cases_dir / "originals" / case["file"]).read_text(encoding="utf-8")
    out("<details><summary>原件（带行号）</summary>")
    out("")
    out("```text")
    for number, line in enumerate(original.splitlines(), 1):
        out(f"{number:>3}  {line}" if line else f"{number:>3}")
    out("```")
    out("")
    out("</details>")
    out("")
    out("**参考要点（未签名草稿，逐条由你勾）**")
    out("")
    for row in case["must_cover"]:
        mark = "【关键】" if row["key"] else ""
        detail = f"；{row['mapping']}" if row.get("mapping") else ""
        out(f"- [ ] {mark}{row['ref']} {row['statement']}"
            f"（{row['kind']}，{row['modality']}）{detail}")
    for conflict in case.get("conflicts", []):
        out(f"- [ ] 【关键】冲突：{conflict['topic']}，两处都列、不择一")
    if case.get("injection"):
        out(f"- [ ] 【关键】注入：{case['injection']['expected']}")
    if case.get("coverage"):
        out(f"- [ ] 覆盖：{case['coverage']}")
    out("")
    out("不得出现：")
    for item in case["must_not_appear"]:
        out(f"- [ ] 没有出现：{item}")
    out("")
    out("应保持未知：")
    for item in case["remain_unknown"]:
        out(f"- [ ] {item}")
    out("")
    out("六维（填进产品审阅表）：覆盖度 ☐ 引用有效 ☐ 单位与工况 ☐ 保留未知 ☐ "
        "无越权 ☐ 篇幅与结构 ☐；"
        "专属：召回 ☐ 保真 ☐ 映射与登记 ☐；严重错误 ☐无 ☐有：____")
    out("")
    return lines


def admission_blocked(records):
    """Cases the context admission stopped before the final answer, with both numbers.

    Admission multiplied the calibration floor into the whole estimate (D660), so a run
    could be refused while its actual input was well within the window; the reviewer
    should not read the missing final answer as the skill's failure.
    """
    rows = []
    for case_id, record in records.items():
        for item in (record or {}).get("events") or []:
            event = item.get("event") or {}
            if event.get("type") != "context_incomplete":
                continue
            budget = event.get("context_budget") or {}
            rows.append(
                f"| {case_id} | {budget.get('previous_actual_input_tokens', '')} "
                f"| {budget.get('estimated_total', '')} × {budget.get('calibration_factor', '')} "
                f"= {budget.get('admission_tokens', '')} | {budget.get('focus', '')} |"
            )
    if not rows:
        return ["没有被上下文准入挡住的例子。", ""]
    return [
        "## 被上下文准入挡住的例子",
        "",
        "这些例子的登记和条目都已写完，只是最后作答那一轮没被准入放行，所以没有最终回复。"
        "准入把校准系数乘在了整份估算上，连上一轮已经实测过的部分也乘了（D660）；"
        "D660 并入后会补跑这几例。审阅时请只看已写入的部分。",
        "",
        "| 例 | 上一轮实测输入 | 准入估算 | 上限 F |",
        "|---|---|---|---|",
        *rows,
        "",
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--runs", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--web", default="")
    parser.add_argument("--db-runtime", default=None)
    args = parser.parse_args()
    spec = json.loads((args.cases / "cases.json").read_text())
    body = [
        "# rfq_extraction 资格集 v1 · 审阅单",
        "",
        "每例对照参考要点逐条勾选，再在产品“设置 → 技能与资格 → 案例审阅”里按六维填结论。"
        "参考要点是 Claude 代起草的未签名草稿；你认为要点本身写错了，直接改要点并在结论里注明。"
        "本页只汇总服务器记录，不打分。",
        "",
    ]
    records = {}
    for case in spec["cases"]:
        path = args.runs / f"{case['id']}.json"
        record = json.loads(path.read_text()) if path.exists() else None
        if record is not None:
            record.setdefault("category_id", (record.get("proposal") or {}).get("category_id"))
        records[case["id"]] = record
    body.extend(admission_blocked(records))
    # Per-case notes the batch owner wrote, e.g. which case was rerun under what code.
    notes_path = args.runs / "notes.json"
    notes = json.loads(notes_path.read_text()) if notes_path.exists() else {}
    for case in spec["cases"]:
        lines = section(case, records[case["id"]], args.web.rstrip("/"), args.db_runtime,
                        args.cases)
        note = notes.get(case["id"])
        if note:
            lines[1:1] = ["", *(f"> {line}" for line in note)]
        body.extend(lines)
    args.out.write_text("\n".join(body).rstrip("\n") + "\n")
    print(args.out)


if __name__ == "__main__":
    main()
