"""Activity-side tools over server-selected, sealed data. No model-supplied code or paths."""

import json
import os
import re
import subprocess
import tempfile
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, localcontext
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, model_validator

Part = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=96)]
Quantity = Annotated[StrictInt, Field(gt=0, le=10**12)]
NonNegInt = Annotated[StrictInt, Field(ge=0, le=10**12)]
Reading = Annotated[StrictInt, Field(ge=-(10**15), le=10**15)]
Readings = Annotated[list[Reading], Field(min_length=1, max_length=10000)]
CpkReadings = Annotated[list[Reading], Field(min_length=2, max_length=10000)]
Rows = Annotated[list[tuple[Part, Quantity]], Field(max_length=2000)]
ToleranceDimension = tuple[Part, Reading, NonNegInt, Literal[-1, 1]]
ToleranceDimensions = Annotated[list[ToleranceDimension], Field(min_length=1, max_length=500)]
WhatIfItem = tuple[Part, NonNegInt, NonNegInt]
WhatIfItems = Annotated[list[WhatIfItem], Field(min_length=1, max_length=500)]
WhatIfAdjustment = tuple[Part, Reading, Reading]
WhatIfScenario = tuple[Part, Annotated[list[WhatIfAdjustment], Field(max_length=500)]]
WhatIfScenarios = Annotated[list[WhatIfScenario], Field(min_length=1, max_length=50)]


def _scaled_int(value: Decimal) -> int:
    return int((value * Decimal(10_000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


class BomComparison(BaseModel):
    """Quantities on both sides use the same base unit for each part."""

    model_config = ConfigDict(extra="forbid")
    operation: Literal["bom.compare"]
    left: Rows
    right: Rows


class ReadingStatistics(BaseModel):
    """Integer instrument ticks in one unit and scale. Mean is exactly sum/count."""

    model_config = ConfigDict(extra="forbid")
    operation: Literal["readings.stats"]
    values: Readings


class CpkComputation(BaseModel):
    """Deterministic Cp/Cpk computation over integer instrument ticks in one unit and scale."""

    model_config = ConfigDict(extra="forbid")
    operation: Literal["cpk.compute"]
    values: CpkReadings
    lsl: Reading
    usl: Reading

    @model_validator(mode="after")
    def valid_limits(self):
        if self.usl <= self.lsl:
            raise ValueError("usl must be strictly greater than lsl")
        return self


class ToleranceStackup(BaseModel):
    """Deterministic 1D worst-case and RSS tolerance stackup in one integer unit/scale."""

    model_config = ConfigDict(extra="forbid")
    operation: Literal["tolerance.stackup"]
    dimensions: ToleranceDimensions
    target_min: Reading | None = None
    target_max: Reading | None = None

    @model_validator(mode="after")
    def valid_targets(self):
        if (
            self.target_min is not None
            and self.target_max is not None
            and self.target_max < self.target_min
        ):
            raise ValueError("target_max must be >= target_min")
        return self


class WhatIfSimulation(BaseModel):
    """Deterministic cost and lead-time What-If simulation over integer minor units and days."""

    model_config = ConfigDict(extra="forbid")
    operation: Literal["what_if.simulate"]
    items: WhatIfItems
    scenarios: WhatIfScenarios

    @model_validator(mode="after")
    def valid_references(self):
        item_ids = [item_id for item_id, _, _ in self.items]
        if len(set(item_ids)) != len(item_ids):
            raise ValueError("Duplicate item_id in what_if.simulate items")
        known = set(item_ids)
        scenario_names = [name for name, _ in self.scenarios]
        if len(set(scenario_names)) != len(scenario_names):
            raise ValueError("Duplicate scenario name in what_if.simulate")
        for _name, adjustments in self.scenarios:
            for item_id, _, _ in adjustments:
                if item_id not in known:
                    raise ValueError(f"Unknown item_id in scenario: {item_id}")
        return self


OPERATIONS = {
    "bom.compare": BomComparison,
    "readings.stats": ReadingStatistics,
    "cpk.compute": CpkComputation,
    "tolerance.stackup": ToleranceStackup,
    "what_if.simulate": WhatIfSimulation,
}


def _expected(job):
    if isinstance(job, ReadingStatistics):
        return dict(
            count=len(job.values),
            minimum=min(job.values),
            maximum=max(job.values),
            sum=sum(job.values),
        )
    if isinstance(job, CpkComputation):
        n = len(job.values)
        with localcontext() as ctx:
            ctx.prec = 50
            mean = Decimal(sum(job.values)) / Decimal(n)
            variance = sum((Decimal(v) - mean) ** 2 for v in job.values) / Decimal(n - 1)
            std = variance.sqrt()
            if std == 0:
                cp_x10000 = None
                cpk_x10000 = None
            else:
                cp = (Decimal(job.usl) - Decimal(job.lsl)) / (Decimal(6) * std)
                cpu = (Decimal(job.usl) - mean) / (Decimal(3) * std)
                cpl = (mean - Decimal(job.lsl)) / (Decimal(3) * std)
                cp_x10000 = _scaled_int(cp)
                cpk_x10000 = _scaled_int(min(cpu, cpl))
            out_of_spec = sum(1 for v in job.values if v < job.lsl or v > job.usl)
            return {
                "count": n,
                "mean_x10000": _scaled_int(mean),
                "std_sample_x10000": _scaled_int(std),
                "cp_x10000": cp_x10000,
                "cpk_x10000": cpk_x10000,
                "out_of_spec_count": out_of_spec,
                "within_spec": out_of_spec == 0,
            }
    if isinstance(job, ToleranceStackup):
        nominal_gap = sum(sign * nominal for _, nominal, _, sign in job.dimensions)
        worst_case_tol = sum(tol for _, _, tol, _ in job.dimensions)
        wc_min = nominal_gap - worst_case_tol
        wc_max = nominal_gap + worst_case_tol
        with localcontext() as ctx:
            ctx.prec = 50
            rss = Decimal(sum(tol * tol for _, _, tol, _ in job.dimensions)).sqrt()
            rss_x10000 = _scaled_int(rss)
        if job.target_min is None and job.target_max is None:
            in_target = None
        else:
            in_target = (job.target_min is None or wc_min >= job.target_min) and (
                job.target_max is None or wc_max <= job.target_max
            )
        return {
            "dimension_count": len(job.dimensions),
            "nominal_gap": nominal_gap,
            "worst_case_tol": worst_case_tol,
            "worst_case_min": wc_min,
            "worst_case_max": wc_max,
            "rss_tol_x10000": rss_x10000,
            "worst_case_in_target": in_target,
        }
    if isinstance(job, WhatIfSimulation):
        base_costs = {item_id: cost for item_id, cost, _ in job.items}
        base_leads = {item_id: lead for item_id, _, lead in job.items}
        baseline_cost = sum(base_costs.values())
        baseline_lead = max(base_leads.values())
        results = []
        for scenario_name, adjustments in sorted(job.scenarios, key=lambda s: s[0]):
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
    amounts = defaultdict(lambda: [0, 0])
    for side, rows in enumerate((job.left, job.right)):
        for part, qty in rows:
            amounts[part][side] += qty
    return {
        "differences": [[part, *qty] for part, qty in sorted(amounts.items()) if qty[0] != qty[1]]
    }


def analyze_sealed(snapshot, *, image_id):
    """Run only the operator matching the host snapshot and verify every returned value."""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise ValueError("Configure the locally verified immutable analysis image ID")
    operation = snapshot.get("operation") if isinstance(snapshot, dict) else None
    if operation not in OPERATIONS:
        raise ValueError(f"Unsupported analysis operation: {operation}")
    job = OPERATIONS[operation].model_validate(snapshot)
    body = job.model_dump_json().encode()
    if len(body) > 512 * 1024:
        raise ValueError("Analysis input exceeds the byte limit")
    name = f"pdos-analysis-{uuid4().hex}"
    command = [
        "run",
        "--rm",
        "--pull=never",
        "--name",
        name,
        "--interactive",
        "--network=none",
        "--read-only",
        "--user=65532:65532",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=16",
        "--memory=64m",
        "--memory-swap=64m",
        "--cpus=1",
        "--log-driver=none",
        image_id,
    ]
    # An explicit local socket and empty CLI config also suppress remote Docker contexts
    # and automatic injection of a host's configured proxy environment into the container.
    default = Path("/var/run/docker.sock")
    desktop = Path.home() / ".docker/run/docker.sock"
    socket = Path(
        os.getenv(
            "PDOS_ANALYSIS_DOCKER_SOCKET",
            str(desktop if not default.exists() and desktop.exists() else default),
        )
    )
    if not socket.is_absolute():
        raise ValueError("The Docker socket must be a local absolute path")
    with tempfile.TemporaryDirectory(prefix="pdos-analysis-cli-") as config:
        cli = ["docker", "--config", config, "--host", f"unix://{socket}"]
        env = {"PATH": os.environ.get("PATH", os.defpath)}
        try:
            result = subprocess.run(
                [*cli, *command], input=body, capture_output=True, timeout=15, check=True, env=env
            )
        except subprocess.TimeoutExpired:
            subprocess.run([*cli, "rm", "-f", name], capture_output=True, timeout=10, env=env)
            raise
    value = json.loads(result.stdout)
    if json.dumps(value, sort_keys=True) != json.dumps(_expected(job), sort_keys=True):
        raise ValueError("Analysis result does not match the sealed rows")
    return value
