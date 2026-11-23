"""Serve the prepared personal preview on loopback, independent of development builds."""

import argparse
import json
import os
from pathlib import Path

PREVIEW = Path(__file__).resolve().parents[1] / ".local" / "personal-preview"


def launch_settings(port: int = 3038) -> tuple[Path, list[str], dict[str, str]]:
    web = (PREVIEW / "work-release" / "web").resolve()
    build_id = web / ".next" / "BUILD_ID"
    if not build_id.is_file() or not build_id.read_text().strip():
        raise SystemExit(f"Build the personal preview release in {web} before starting it.")

    account = json.loads((PREVIEW / "account.json").read_text())
    env = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR", "LANG") if key in os.environ}
    env.update(
        NODE_ENV="production",
        NEXT_TELEMETRY_DISABLED="1",
        PDOS_NEXT_API_URL="http://127.0.0.1:8901",
        PDOS_NEXT_LOCAL_SESSION=account["token"],
    )
    command = [
        "node",
        "node_modules/next/dist/bin/next",
        "start",
        "--hostname",
        "127.0.0.1",
        "--port",
        str(port),
    ]
    return web, command, env


def development_settings(port: int) -> tuple[Path, list[str], dict[str, str]]:
    """Hot-reloading pages from the working tree, signed in as the same preview account.

    Uses its own port and the working tree's own build directory, so the built
    release on 3038 keeps serving while pages are being edited.
    """
    web = PREVIEW.parents[1] / "web"
    account = json.loads((PREVIEW / "account.json").read_text())
    env = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR", "LANG") if key in os.environ}
    env.update(
        NEXT_TELEMETRY_DISABLED="1",
        PDOS_NEXT_API_URL="http://127.0.0.1:8901",
        PDOS_NEXT_LOCAL_SESSION=account["token"],
    )
    command = [
        "node",
        "node_modules/next/dist/bin/next",
        "dev",
        "--hostname",
        "127.0.0.1",
        "--port",
        str(port),
    ]
    return web, command, env


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=3038)
    parser.add_argument("--dev", action="store_true", help="serve the working tree with hot reload")
    parser.add_argument(
        "--sign-in",
        action="store_true",
        help="serve without the preview account, so a second person signs in on /login",
    )
    options = parser.parse_args()
    directory, command, environment = (
        development_settings(options.port) if options.dev else launch_settings(options.port)
    )
    if options.sign_in:
        # A server holding the preview account always enters as that account (app-shell);
        # walking a flow as someone else needs a server that holds none.
        del environment["PDOS_NEXT_LOCAL_SESSION"]
        if options.dev:
            # A second `next dev` cannot share web/.next with the one on 3040.
            environment["PDOS_NEXT_DIST_DIR"] = ".next-sign-in"
    os.chdir(directory)
    os.execvpe(command[0], command, environment)
