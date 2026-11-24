"""D687 完成判据“人工步数与手工填写有对照”：按各案例最近一轮真实运行实际备出的候选，
对照同样的事手工在页面上登记要几步。手工步数来自 11-24 读页面代码的计数（见 README 末节），
不是计时；小Pai 一侧的用时取运行记录的 seconds。用法：python3 manual-steps.py"""
import glob
import json
import os
from collections import Counter

# (面板打开步数, 每条步数, 每条要打字的字段数)；面板打开同一类连续登记只算一次。
MANUAL = {
    ("work.external_wait.record", "create"): ("等待", 2, 10, 5),
    ("work.external_wait.record", "commitment"): ("等待", 2, 8, 3),
    ("supply.commitment.record", "revise"): ("供方", 5, 4, 2),
    ("supply.commitment.record", "create"): ("供方", 5, 5, 3),
    ("work.task.start", None): ("任务", 0, 2, 0),
    ("build.sample.readiness.record", None): ("样件", 6, 11, 3),
    ("scope_note.observation.record", None): ("备忘", 2, 5, 1),
}
# 小Pai 一侧：入口步数（贴文字 4：问小Pai、整理一段进展、粘贴、登记并交给小Pai；交文件 5），
# 每条候选：外部等待与供方承诺 1 次“核对后登记”，其余“核对这条”+“确认登记”2 次。
DIRECT = {"work.external_wait.record", "supply.commitment.record"}


def key(candidate):
    op = candidate["operation"]
    record = (candidate.get("payload") or {}).get("record") or {}
    if op == "work.external_wait.record":
        return op, "create" if record.get("action") == "create" else "commitment"
    if op == "supply.commitment.record":
        return op, "create" if record.get("action") == "create" else "revise"
    return op, None


latest = {}
for path in sorted(glob.glob("runs/*.json")):
    name = os.path.basename(path)[:-5]
    if "attempt" in name:
        continue
    case, *rest = name.split(".")
    latest.setdefault(case, {})[rest[0] if rest else "latest"] = path

rows, totals = [], Counter()
for case, versions in sorted(latest.items()):
    run = json.load(open(versions.get("round3") or versions["latest"]))
    keys = [key(c) for c in run["candidates"]]
    panels = {MANUAL[k][0] for k in keys}
    manual = sum(MANUAL[k][2] for k in keys) + sum(
        max(MANUAL[k][1] for k in keys if MANUAL[k][0] == panel) for panel in panels)
    typed = sum(MANUAL[k][3] for k in keys)
    entry = 5 if case.startswith("PF") else 4
    pai = entry + sum(1 if k[0] in DIRECT else 2 for k in keys)
    routed = [k for k in keys if k[0] != "scope_note.observation.record"]
    manual_routed = sum(MANUAL[k][2] for k in routed) + sum(
        max(MANUAL[k][1] for k in routed if MANUAL[k][0] == panel)
        for panel in {MANUAL[k][0] for k in routed})
    rows.append((case, len(keys), len(routed), manual, manual_routed, typed, pai, run["seconds"],
                 run["skill"]["version"]))
    totals.update(cases=1, cards=len(keys), routed=len(routed), manual=manual,
                  manual_routed=manual_routed, typed=typed, pai=pai, seconds=run["seconds"])

HEAD = ["案例", "候选", "其中非观察", "手工步数（全部）", "手工步数（不含观察）",
        "手工要打字的字段", "小Pai 步数", "小Pai 用时（秒）", "技能"]
print("| " + " | ".join(HEAD) + " |")
print("|---|---|---|---|---|---|---|---|---|")
for r in rows:
    print(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]} | {r[6]} | {r[7]:.0f} | {r[8]} |")
t = totals
total = [f"合计 {t['cases']} 例", t["cards"], t["routed"], t["manual"], t["manual_routed"],
         t["typed"], t["pai"], f"{t['seconds']:.0f}", ""]
print("| " + " | ".join(map(str, total)) + " |")
