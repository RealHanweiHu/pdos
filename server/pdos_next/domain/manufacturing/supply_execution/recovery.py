"""Deterministic recovery options for supply shortages and trial anomalies (D241, P80).

From facts the system already holds — a fixed kit projection (secured / potential gaps
and which supply each candidate would use), the build's supplier commitments (claims,
never stock) and an abnormal tool trial — this module lists the recovery options a
person or 小Pai can prepare, each with the existing command that would carry it, its
write tier, the verification steps and the completion criterion. It is pure: no reads,
no writes, no model. The options are a menu, never a decision:

- 催交 (expedite): follow up the supplier's open commitment (`supply.commitment.record`,
  T0 claim record) — done only when a new supply snapshot shows the arrival and the kit
  recomputes without the gap; a promise alone never closes it;
- 替代料 (alternate): a named engineering approval for this Build only
  (`supply.alternate.approve`, T2, 小Pai prepares the material only) backed by a test
  run with a current named review — never a BOM change;
- 借料 (borrow): another pool's unreserved stock the kit already saw as a candidate is
  coordinated as a task (`work.task.create`, T0 owner draft → `work.task.assign`, T1) —
  done when the borrowed quantity is in a new snapshot as this Build's own secured stock;
- 计划重排 (replan): move the Build or its tasks (`work.plan.apply` / `work.task.revise`,
  T1) when nothing closes the gap before the planned start — done when readiness is
  recomputed with the new dates and the shortage is no longer a hard block in time;
- 模具/测试异常: repair and re-trial (`npi.tooltrial.create`, T1, next round) or replan;
  done when the new round's test disposition is accepted, never by editing the old one.

Ordering is fixed (critical lines first, then the larger secured gap) and every option
names the rule it came from, so the same facts always give the same menu.
"""

from decimal import Decimal, InvalidOperation

VERSION = "supply-recovery-options.v1"
NOTICE = (
    "恢复选项按固定规则从齐套投影、供方承诺与试模结果列出，只是可准备的办理方案，"
    "不预约库存、不批准替代、不改计划；承诺不等于到货，完成以新的供给快照与重算结果为准。"
)
EXPEDITE, ALTERNATE, BORROW, REPLAN, RETRIAL = (
    "expedite", "alternate", "borrow", "replan", "retrial",
)
LABELS = {
    EXPEDITE: "催交",
    ALTERNATE: "替代料",
    BORROW: "借料",
    REPLAN: "计划重排",
    RETRIAL: "模具修整与再试模",
}
OPERATIONS = {
    EXPEDITE: ("supply.commitment.record", "T0"),
    ALTERNATE: ("supply.alternate.approve", "T2-prepare-only"),
    BORROW: ("work.task.assign", "T1"),
    REPLAN: ("work.plan.apply", "T1"),
    RETRIAL: ("npi.tooltrial.create", "T1"),
}
REJECTED_TRIALS = frozenset({"rejected", "conditional", "failed", "rework"})


def _decimal(value):
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _text(value):
    return None if value is None else format(value.normalize(), "f")


def _option(kind, *, rule, verification, done_when, inputs=None, extra=None):
    operation, tier = OPERATIONS[kind]
    value = {
        "kind": kind,
        "label": LABELS[kind],
        "operation": operation,
        "tier": tier,
        "rule": rule,
        "verification": list(verification),
        "done_when": done_when,
        "inputs": inputs or {},
    }
    if extra:
        value.update(extra)
    return value


def _commitments_by_material(commitments):
    found = {}
    for item in commitments or ():
        material = item.get("material_id")
        if material is None:
            continue
        found.setdefault(str(material), []).append(item)
    return found


def _line_options(line, commitments):
    demand = line.get("demand") or {}
    material = demand.get("material_id")
    secured_gap = _decimal(line.get("secured_gap"))
    potential_gap = _decimal(line.get("potential_gap"))
    unit = demand.get("unit")
    if secured_gap is None:
        gap_known = False
    else:
        gap_known = True
        if secured_gap <= 0:
            return None
    uses = line.get("uses") or ()
    alternates = [use for use in uses if use.get("qualification_id")]
    borrowed = [
        use
        for use in uses
        if use.get("kind") == "unreserved_candidate" and not use.get("qualification_id")
    ]
    own = [item for item in commitments.get(str(material), ()) if item.get("state") == "open"]
    options = []
    recompute = "按新的供给快照重算齐套（supply.kit.compute），该行已确保缺口为 0"
    def promised(value):
        return (str(value.get("body", {}).get("promised_at")), str(value.get("commitment_id")))

    for item in sorted(own, key=promised):
        body = item.get("body") or {}
        follow = item.get("follow_up") or {}
        options.append(
            _option(
                EXPEDITE,
                rule="open_supplier_commitment",
                verification=(
                    "向供方核实承诺日期与数量，按原文登记改期改量或关闭跟进（只是声称）",
                    "到货后登记供给快照的到货与库存行（supply.snapshot.record，一次确认）",
                    recompute,
                ),
                done_when=(
                    "新供给快照中该物料到货并计入本轮已确保数量，"
                    "重算齐套后该行缺口为 0；仅有承诺不算完成。"
                ),
                inputs={
                    "commitment_id": item.get("commitment_id"),
                    "revision": item.get("revision"),
                    "supplier_ref": body.get("supplier_ref"),
                    "promised_at": body.get("promised_at"),
                    "check_due": bool(follow.get("check_due")),
                },
            )
        )
    if not own and gap_known:
        options.append(
            _option(
                EXPEDITE,
                rule="no_supplier_commitment",
                verification=(
                    "向供方取得书面交期与数量，按原文登记供方承诺（supply.commitment.record）",
                    "到货后登记供给快照（supply.snapshot.record，一次确认）",
                    recompute,
                ),
                done_when=(
                    "新供给快照中该物料到货并计入本轮已确保数量，"
                    "重算齐套后该行缺口为 0。"
                ),
                inputs={"material_id": material},
            )
        )
    if alternates or line.get("alternate_declared"):
        options.append(
            _option(
                ALTERNATE,
                rule="qualified_alternate_candidate" if alternates else "declared_alternate",
                verification=(
                    "准备替代料批准材料：本 Build、BOM 行、当前 BOM/配置摘要、用量比例与有效期",
                    "引用带当前具名复核的测试运行作为证据；没有则先安排验证",
                    "工程角色具名批准后重算齐套，替代料只计入本 Build",
                ),
                done_when=(
                    "工程具名批准生效（未过期、未撤销、BOM 未变化），"
                    "重算齐套后该行缺口为 0；BOM 不改。"
                ),
                inputs={
                    "material_id": material,
                    "qualification_ids": sorted(
                        {str(use["qualification_id"]) for use in alternates}
                    ),
                },
                extra={"named_decision": True},
            )
        )
    if borrowed:
        quantity = sum(
            (_decimal(use.get("quantity_in_demand_unit")) or Decimal(0) for use in borrowed),
            Decimal(0),
        )
        options.append(
            _option(
                BORROW,
                rule="unreserved_pool_candidate",
                verification=(
                    "建借料协调任务并分派给物料负责人，写明借出池、数量与归还条件",
                    "借料到位后登记供给快照，借入数量作为本 Build 已确保库存",
                    recompute,
                ),
                done_when=(
                    "新供给快照把借入数量计为本 Build 已确保库存，"
                    "重算齐套后该行缺口为 0；候选池余额本身不算借到。"
                ),
                inputs={
                    "material_id": material,
                    "pools": sorted(
                        {str((use.get("pool") or {}).get("pool_id")) for use in borrowed}
                    ),
                    "candidate_quantity": _text(quantity),
                    "unit": unit,
                },
            )
        )
    closes = potential_gap is not None and potential_gap <= 0 and (alternates or borrowed)
    if not closes:
        options.append(
            _option(
                REPLAN,
                rule="gap_not_closed_by_known_supply",
                verification=(
                    "按最晚可得日期起草计划修订（Build 计划开工或相关任务），"
                    "列出受影响的门禁与承诺",
                    "负责人一次确认后重算准备度（build.readiness.compute）",
                ),
                done_when=(
                    "计划已按新日期确认，"
                    "重算准备度中该短缺不再构成按期开工的硬阻塞。"
                ),
                inputs={"material_id": material},
            )
        )
    return {
        "item_id": demand.get("item_id"),
        "material_id": material,
        "unit": unit,
        "critical": bool(demand.get("critical")),
        "secured_gap": _text(secured_gap),
        "potential_gap": _text(potential_gap),
        "gap_known": gap_known,
        "options": options,
    }


def shortage_options(kit_result, commitments=()):
    """Recovery menu for each short line of one kit projection result (JSON view)."""
    by_material = _commitments_by_material(commitments)
    lines = []
    for line in (kit_result or {}).get("lines") or ():
        value = _line_options(line, by_material)
        if value is not None:
            lines.append(value)

    def order(value):
        gap = _decimal(value["secured_gap"])
        return (not value["critical"], gap is None, -(gap or Decimal(0)), str(value["item_id"]))

    lines.sort(key=order)
    return {"version": VERSION, "notice": NOTICE, "lines": lines, "short_lines": len(lines)}


def trial_options(trial):
    """Recovery menu for one tool trial whose disposition is not an acceptance."""
    trial = trial or {}
    disposition = str(trial.get("disposition") or trial.get("test_disposition") or "")
    problems = [item for item in (trial or {}).get("problems") or () if item]
    if disposition not in REJECTED_TRIALS and not problems:
        return None
    round_no = (trial or {}).get("trial_round")
    return {
        "version": VERSION,
        "notice": NOTICE,
        "trial_id": (trial or {}).get("id"),
        "trial_round": round_no,
        "disposition": disposition or None,
        "options": [
            _option(
                RETRIAL,
                rule="trial_not_accepted",
                verification=(
                    "按本轮问题与纠正措施安排模具修整，修整内容写进下一轮试模登记",
                    "登记下一轮试模（轮次、目的、材料批次、参数、穴位），参数只按真实记录",
                    "按已有验证准备送测，测试处置由具名角色给出",
                ),
                done_when="下一轮试模的测试处置为接受；不修改本轮已登记的记录与处置。",
                inputs={"previous_round": round_no, "problems": problems[:10]},
            ),
            _option(
                REPLAN,
                rule="trial_round_added",
                verification=(
                    "按修模与再试模周期起草计划修订，列出受影响的样件、验证与门禁",
                    "负责人一次确认后重算准备度",
                ),
                done_when="计划已按再试模日期确认，后续样件与验证任务日期与之一致。",
                inputs={"previous_round": round_no},
            ),
        ],
    }
