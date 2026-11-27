"""One bounded, declarative job per process. Only stdin and stdout carry data."""

import json
import sys
from collections import Counter


def totals(rows):
    values = Counter()
    for part, quantity in rows:
        values[part] += quantity
    return values


def analyze(job):
    if job["operation"] == "bom.compare":
        left, right = totals(job["left"]), totals(job["right"])
        return {
            "differences": [
                [key, left[key], right[key]]
                for key in sorted(left.keys() | right.keys())
                if left[key] != right[key]
            ]
        }
    if job["operation"] == "readings.stats":
        values = job["values"]
        return {
            "count": len(values),
            "minimum": min(values),
            "maximum": max(values),
            "sum": sum(values),
        }
    raise ValueError("unknown operation")


if __name__ == "__main__":
    body = sys.stdin.buffer.read(512 * 1024 + 1)
    if len(body) > 512 * 1024:
        sys.exit(2)
    json.dump(analyze(json.loads(body)), sys.stdout, allow_nan=False)
