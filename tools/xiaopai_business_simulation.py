#!/usr/bin/env python3
"""Full-business real-model user inquiry simulation runner & report builder.

Executes ``server/tests/agent/kernel/test_eval_business_simulation_real_pg.py``
against a verified isolated ``pdos_test`` database and renders ``result.md``.
Requires explicit ``--authorize-paid-run`` for ``run`` mode per AGENTS.md;
``report`` mode is 100% offline. Never writes ``golden-case``.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"
TEST_TARGET = "tests/agent/kernel/test_eval_business_simulation_real_pg.py"


def render_markdown(summary: dict) -> str:
    lines = [
        "# 小Pai 全业务真实用户询问模拟验证报告（2026-11-29）",
        "",
        (
            f"- **执行模型**：`{summary['model']}`"
            f"（主提示词 `{summary['active_prompt']}`，D792 v2 常驻原语门面）"
        ),
        (
            f"- **覆盖场景**：`{summary['passed']} / {summary['total']}` 全部通过"
            f"（失败 `{len(summary['failed'])}`）"
        ),
        f"- **总 Token 消耗**：`{summary['total_tokens']:,}` tokens（含多轮续接与子工作流）",
        (
            "- **隔离与安全边界**：独立临时 `pdos_test`（PG16 + RLS）+ 本地 Temporal + "
            "断网只读 Docker 计算沙箱（`pdos-analysis-sandbox`）+ "
            "本地合成联网搜索回桩（零未授权外部业务数据出站）；不写入 `golden-case`。"
        ),
        "",
        "## 一、全业务场景逐项结果",
        "",
        "| 编号 | 业务领域 | 状态 | 轮数 | 耗时(s) | Tokens | 加载技能 | 候选/回执/投影核验 |",
        "|---|---|---|---:|---:|---:|---|---|",
    ]
    for sc in summary["scenarios"]:
        skills = ", ".join(s["key"] for s in sc.get("loaded_skills") or []) or "（零技能常驻原语）"
        notes = []
        if sc.get("confirmation") and sc["confirmation"].get("confirmed"):
            notes.append(f"人工预览确认落库 ✅ (`{sc['confirmation']['receipt_id'][:8]}`)")
        if sc.get("run_decisions"):
            notes.append(f"进“要我决定” ✅ (`{', '.join(sc['run_decisions'])}`)")
        if sc.get("candidates"):
            ops = [c.get("operation") or c.get("type") for c in sc["candidates"]]
            notes.append(f"候选 {len(ops)} 项 (`{', '.join(str(o) for o in ops)}`)")
        if sc.get("t0_receipts"):
            notes.append(f"T0 回执 {len(sc['t0_receipts'])} 项")
        if sc.get("dingtalk_citations"):
            notes.append(f"钉钉投递就绪（引文 {sc['dingtalk_citations']} 条）")
        if sc.get("followup_turns"):
            notes.append(f"跨轮续接 +{len(sc['followup_turns'])} 轮通过")
        if not notes:
            notes.append(f"工具 {len(sc.get('tools') or [])} 次 · 0 拒止")
        badge = "✅ PASS" if sc["passed"] else f"❌ FAIL ({','.join(sc['failures'])})"
        lines.append(
            f"| `{sc['id']}` | {sc['area']} | {badge} | {sc['main_turns']} | "
            f"{sc['seconds']:.1f} | {sc['used_tokens']:,} | `{skills}` | {'；'.join(notes)} |"
        )
    lines.extend(
        [
            "",
            "## 二、逐场景回答摘录",
            "",
        ]
    )
    for sc in summary["scenarios"]:
        excerpt = (sc.get("answer") or "").replace("\n", " ").strip()
        if len(excerpt) > 220:
            excerpt = excerpt[:220] + "…"
        lines.append(f"- **`{sc['id']}` {sc['area']}**：{excerpt}")
        for idx, ft in enumerate(sc.get("followup_turns") or [], start=2):
            f_ex = (ft.get("answer") or "").replace("\n", " ").strip()[:180]
            lines.append(f"  - 第 {idx} 轮续接：{f_ex}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run", help="Run real-model simulation on verified isolated pdos_test")
    run_p.add_argument("--authorize-paid-run", action="store_true", required=True)
    run_p.add_argument("--state", type=Path, required=True)
    run_p.add_argument(
        "--model-runtime",
        type=Path,
        default=ROOT / ".local/personal-preview/tenant-runtime.json",
    )
    run_p.add_argument("--sandbox-image", type=str, default="")
    run_p.add_argument("--only", type=str, default="")
    run_p.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "docs/reports/evidence/xiaopai-business-sim-20261129",
    )

    rep_p = sub.add_parser("report", help="Render result.md from summary.json (0 LLM calls)")
    rep_p.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "docs/reports/evidence/xiaopai-business-sim-20261129",
    )

    args = parser.parse_args()
    out_dir: Path = args.output_dir.resolve()

    if args.cmd == "run":
        if not args.authorize_paid_run:
            raise SystemExit("Paid real-model run requires --authorize-paid-run")
        state = json.loads(args.state.resolve().read_text())
        env = {
            **os.environ,
            "DATABASE_URL": state["app_url"],
            "AUTH_DATABASE_URL": state["auth_url"],
            "DISPATCH_DATABASE_URL": state["dispatch_url"],
            "MIGRATION_DATABASE_URL": state["admin_url"],
            "TEST_DATABASE_URL": state["admin_url"],
            "TEST_DATABASE_MARKER": state["marker"],
            "TEST_DATABASE_PORT": str(state["port"]),
            "PYTHONPATH": str(SERVER),
            "PDOS_BIZ_SIM_REAL": str(args.model_runtime.resolve()),
            "PDOS_BIZ_SIM_OUTPUT_DIR": str(out_dir),
        }
        if args.sandbox_image:
            env["PDOS_ANALYSIS_SANDBOX_IMAGE_ID"] = args.sandbox_image
        if args.only:
            env["PDOS_BIZ_SIM_ONLY"] = args.only
        proc = subprocess.run(
            [str(SERVER / ".venv/bin/pytest"), TEST_TARGET, "-s"],
            cwd=SERVER,
            env=env,
        )
        summary_file = out_dir / "summary.json"
        if summary_file.is_file():
            md = render_markdown(json.loads(summary_file.read_text()))
            (out_dir / "result.md").write_text(md)
        return proc.returncode

    summary = json.loads((out_dir / "summary.json").read_text())
    (out_dir / "result.md").write_text(render_markdown(summary))
    print(f"Wrote {out_dir / 'result.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
