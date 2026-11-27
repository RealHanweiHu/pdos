"""Activity-side tools over server-selected, sealed data. No model-supplied code or paths."""

import json
import os
import re
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints

Part = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=96)]
Quantity = Annotated[StrictInt, Field(gt=0, le=10**12)]
Reading = Annotated[StrictInt, Field(ge=-(10**15), le=10**15)]
Readings = Annotated[list[Reading], Field(min_length=1, max_length=10000)]
Rows = Annotated[list[tuple[Part, Quantity]], Field(max_length=2000)]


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


def _expected(job):
    if isinstance(job, ReadingStatistics):
        return dict(
            count=len(job.values),
            minimum=min(job.values),
            maximum=max(job.values),
            sum=sum(job.values),
        )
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
    schema = {"bom.compare": BomComparison, "readings.stats": ReadingStatistics}[
        snapshot["operation"]
    ]
    job = schema.model_validate(snapshot)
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
