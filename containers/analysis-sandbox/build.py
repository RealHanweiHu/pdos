"""Offline build using the local evidence-parser Python base lock. Print the immutable image ID."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    lock = json.loads((HERE.parent / "evidence-parser/base-image.json").read_text())
    base = lock["image_id"]
    subprocess.run(["docker", "image", "inspect", base], stdout=subprocess.DEVNULL, check=True)
    with tempfile.TemporaryDirectory(prefix="pdos-analysis-build-") as tmp:
        context = Path(tmp)
        for filename in ("Dockerfile", "worker.py"):
            (context / filename).write_bytes((HERE / filename).read_bytes())
        subprocess.run(
            [
                "docker",
                "build",
                "--network=none",
                "--iidfile",
                str(context / "image-id"),
                "--build-arg",
                f"PYTHON_BASE={base}",
                str(context),
            ],
            check=True,
            env={**os.environ, "DOCKER_BUILDKIT": "0"},
        )
        print((context / "image-id").read_text().strip())


if __name__ == "__main__":
    main()
