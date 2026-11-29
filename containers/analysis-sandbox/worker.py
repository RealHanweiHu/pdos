"""One bounded, declarative job per process. Only stdin and stdout carry data."""

import json
import sys
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal, localcontext


def _scaled_int(value: Decimal) -> int:
    return int((value * Decimal(10_000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def totals(rows):
    values = Counter()
    for part, quantity in rows:
        values[part] += quantity
    return values


def analyze(job):
    op = job["operation"]
    if op == "bom.compare":
        left, right = totals(job["left"]), totals(job["right"])
        return {
            "differences": [
                [key, left[key], right[key]]
                for key in sorted(left.keys() | right.keys())
                if left[key] != right[key]
            ]
        }
    if op == "readings.stats":
        values = job["values"]
        return {
            "count": len(values),
            "minimum": min(values),
            "maximum": max(values),
            "sum": sum(values),
        }
    if op == "cpk.compute":
        values = job["values"]
        lsl, usl = job["lsl"], job["usl"]
        n = len(values)
        with localcontext() as ctx:
            ctx.prec = 50
            mean = Decimal(sum(values)) / Decimal(n)
            variance = sum((Decimal(v) - mean) ** 2 for v in values) / Decimal(n - 1)
            std = variance.sqrt()
            if std == 0:
                cp_x10000 = None
                cpk_x10000 = None
            else:
                cp = (Decimal(usl) - Decimal(lsl)) / (Decimal(6) * std)
                cpu = (Decimal(usl) - mean) / (Decimal(3) * std)
                cpl = (mean - Decimal(lsl)) / (Decimal(3) * std)
                cp_x10000 = _scaled_int(cp)
                cpk_x10000 = _scaled_int(min(cpu, cpl))
            out_of_spec = sum(1 for v in values if v < lsl or v > usl)
            return {
                "count": n,
                "mean_x10000": _scaled_int(mean),
                "std_sample_x10000": _scaled_int(std),
                "cp_x10000": cp_x10000,
                "cpk_x10000": cpk_x10000,
                "out_of_spec_count": out_of_spec,
                "within_spec": out_of_spec == 0,
            }
    if op == "tolerance.stackup":
        dims = job["dimensions"]
        nominal_gap = sum(sign * nominal for _, nominal, _, sign in dims)
        worst_case_tol = sum(tol for _, _, tol, _ in dims)
        wc_min = nominal_gap - worst_case_tol
        wc_max = nominal_gap + worst_case_tol
        with localcontext() as ctx:
            ctx.prec = 50
            rss = Decimal(sum(tol * tol for _, _, tol, _ in dims)).sqrt()
            rss_x10000 = _scaled_int(rss)
        target_min = job.get("target_min")
        target_max = job.get("target_max")
        if target_min is None and target_max is None:
            in_target = None
        else:
            in_target = (target_min is None or wc_min >= target_min) and (
                target_max is None or wc_max <= target_max
            )
        return {
            "dimension_count": len(dims),
            "nominal_gap": nominal_gap,
            "worst_case_tol": worst_case_tol,
            "worst_case_min": wc_min,
            "worst_case_max": wc_max,
            "rss_tol_x10000": rss_x10000,
            "worst_case_in_target": in_target,
        }
    if op == "what_if.simulate":
        items = job["items"]
        base_costs = {item_id: cost for item_id, cost, _ in items}
        base_leads = {item_id: lead for item_id, _, lead in items}
        baseline_cost = sum(base_costs.values())
        baseline_lead = max(base_leads.values())
        results = []
        for scenario_name, adjustments in sorted(job["scenarios"], key=lambda s: s[0]):
            costs = dict(base_costs)
            leads = dict(base_leads)
            for item_id, cost_delta, lead_delta in adjustments:
                costs[item_id] = max(0, costs[item_id] + cost_delta)
                leads[item_id] = max(0, leads[item_id] + lead_delta)
            total_cost = sum(costs.values())
            max_lead = max(leads.values())
            results.append(
                {
                    "name": scenario_name,
                    "total_cost": total_cost,
                    "cost_delta": total_cost - baseline_cost,
                    "max_lead_days": max_lead,
                    "lead_days_delta": max_lead - baseline_lead,
                }
            )
        return {
            "baseline_total_cost": baseline_cost,
            "baseline_max_lead_days": baseline_lead,
            "scenarios": results,
        }
    raise ValueError("unknown operation")


if __name__ == "__main__":
    body = sys.stdin.buffer.read(512 * 1024 + 1)
    if len(body) > 512 * 1024:
        sys.exit(2)
    json.dump(analyze(json.loads(body)), sys.stdout, allow_nan=False)
