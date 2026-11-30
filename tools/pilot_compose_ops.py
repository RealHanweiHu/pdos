#!/usr/bin/env python3
"""Pilot Light-Cloud Single-Host Compose operations & D211 backup/restore drill tool (D210/D211).

Supports:
  init-env       Generate 0600 pilot.env from infra/pilot.env.example with random passwords.
  preflight      Validate pilot.env, tenant-runtime.json, monitoring.json, and optional Nginx
                 without printing secrets or dialing external services unless --check-secrets.
  backup         Consistent single-host Compose backup (roles, repeatable-read pg_dump of DBs
                 with per-table digests, objects/research tarballs, manifest.json, optional
                 ossutil upload when --oss-uri is explicitly supplied).
  restore-drill  Verify a backup in a brand-new isolated PG16+pgvector container (never
                 touching live containers/volumes), checking table digests, Alembic head,
                 object SHA-256, and AT-47 outbound audit, then measuring RTO and cleaning up.
  provision-tenant
                 Open a real pilot tenant (first admin, first category, 72h single-use invite link
                 written to a 0600 file, never printed) inside the Compose stack.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

# Support host Ubuntu 22.04 Python 3.10 alongside server Python 3.12.
UTC = timezone.utc  # noqa: UP017

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
SERVER = ROOT / "server"
for _p in (str(TOOLS), str(SERVER)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

PILOT_COMPOSE_DEFAULT = ROOT / "infra" / "compose.pilot.yaml"
PILOT_ENV_TEMPLATE = ROOT / "infra" / "pilot.env.example"
MANIFEST_VERSION = "pdos-pilot-backup/v1"
POSTGRES_IMAGE = "pgvector/pgvector:0.8.6-pg16-bookworm"
PLACEHOLDER_TENANT = "00000000-0000-4000-8000-000000000001"
SECRET_ENV_KEYS = (
    "POSTGRES_SUPERUSER_PASSWORD",
    "PDOS_APP_PASSWORD",
    "PDOS_AUTH_PASSWORD",
    "PDOS_DISPATCH_PASSWORD",
    "PDOS_MIGRATE_PASSWORD",
    "TEMPORAL_POSTGRES_PASSWORD",
    "PDOS_SEARXNG_SECRET",
    "PDOS_METRICS_TOKEN",
)
OUTBOUND_CHECKS = (
    ("outbox_events", "delivered_at IS NULL", "domain events not yet delivered; redelivered once"),
    (
        "dingtalk_deliveries",
        "state IN ('planned','sending','unknown')",
        "DingTalk sends not confirmed",
    ),
    (
        "dingtalk_summary_deliveries",
        "state IN ('planned','sending','unknown')",
        "DingTalk summaries not confirmed",
    ),
    (
        "external_handoff_currents",
        "(projection->>'delivery_unknown')::boolean",
        "handoff send result unknown",
    ),
    (
        "agent_tool_calls",
        "state IN ('started','unknown')",
        "tool calls started or with unknown outcome",
    ),
    ("model_invocations", "status IN ('started','unknown')", "model calls not finished"),
    (
        "agent_runs",
        "state NOT IN ('completed','partial','cancelled','failed')",
        "小Pai runs not finished",
    ),
)

_VAR_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


# ---------------------------------------------------------------- pure helpers


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    path.chmod(0o700)
    return path


def private_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    path.chmod(0o600)


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a dotenv file with ${VAR} interpolation without leaking values."""
    raw: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        raw[key] = val

    resolved: dict[str, str] = {}
    for key, val in raw.items():
        resolved[key] = _VAR_PATTERN.sub(
            lambda m: resolved.get(m.group(1), raw.get(m.group(1), m.group(0))),
            val,
        )
    return resolved


def filter_roles(sql_text: str, bootstrap_role: str) -> str:
    kept = []
    for line in sql_text.splitlines():
        stripped = line.strip()
        if stripped.startswith(f"CREATE ROLE {bootstrap_role};") or stripped.startswith(
            f"ALTER ROLE {bootstrap_role} WITH"
        ):
            continue
        if stripped.startswith(("\\restrict", "\\unrestrict")):
            continue
        kept.append(line)
    return "\n".join(kept) + "\n"


def login_roles(sql_text: str) -> list[str]:
    names = []
    for line in sql_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("ALTER ROLE ") or " WITH " not in stripped:
            continue
        name, options = stripped[len("ALTER ROLE ") :].split(" WITH ", 1)
        flags = options.rstrip(";").split()
        if "LOGIN" in flags and "SUPERUSER" not in flags:
            names.append(name.strip('"'))
    return sorted(names)


def compare_tables(expected: dict, actual: dict) -> list[dict]:
    problems = []
    for table in sorted(set(expected) | set(actual)):
        left, right = expected.get(table), actual.get(table)
        if left is None or right is None:
            problems.append(
                {"table": table, "problem": "missing", "expected": left, "actual": right}
            )
        elif left != right:
            problems.append(
                {"table": table, "problem": "changed", "expected": left, "actual": right}
            )
    return problems


def render_generated_env(template_text: str) -> str:
    """Replace replace-with-* placeholders with strong random hex tokens."""
    replacements = {key: secrets.token_hex(24) for key in SECRET_ENV_KEYS}
    out_lines = []
    for line in template_text.splitlines():
        if not line.lstrip().startswith("#") and "=" in line:
            key, val = line.split("=", 1)
            stripped_key = key.strip()
            if stripped_key in replacements and "replace-with-" in val:
                out_lines.append(f"{stripped_key}={replacements[stripped_key]}")
                continue
        out_lines.append(line)
    return "\n".join(out_lines) + "\n"


def validate_nginx_config(text: str, *, check_tls_files: bool = False) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    if "pdos.example.com" in text:
        errors.append("nginx config still contains placeholder domain 'pdos.example.com'")
    if "proxy_set_header X-Real-IP $remote_addr;" not in text:
        errors.append("nginx config missing 'proxy_set_header X-Real-IP $remote_addr;' (D214)")
    if "proxy_set_header X-Forwarded-For $remote_addr;" not in text:
        errors.append(
            "nginx config missing 'proxy_set_header X-Forwarded-For $remote_addr;' (D214)"
        )
    if not re.search(r"location\s*=\s*/ops/metrics\s*\{[^}]*return\s+404;", text, re.S):
        errors.append("nginx config must explicitly block '/ops/metrics' with 'return 404;'")
    if "proxy_buffering off;" not in text:
        warnings.append("nginx config does not disable proxy_buffering for SSE streams")

    cert_paths = re.findall(r"^\s*ssl_certificate(?:_key)?\s+([^;\s]+);", text, re.M)
    if len(cert_paths) < 2:
        errors.append("nginx config must specify both ssl_certificate and ssl_certificate_key")
    elif check_tls_files:
        for cert_path in cert_paths:
            if not Path(cert_path).is_file():
                errors.append(f"TLS file not found: {cert_path}")

    return {"ok": not errors, "errors": errors, "warnings": warnings}


def run_preflight(
    env_file: Path,
    *,
    nginx_conf: Path | None = None,
    check_secrets: bool = False,
    check_tls_files: bool = False,
    allow_placeholder_tenant: bool = False,
) -> dict:
    errors: list[str] = []
    warnings: list[str] = []

    if not env_file.is_file():
        return {"ok": False, "errors": [f"env file not found: {env_file}"], "warnings": []}

    env = parse_env_file(env_file)
    for key in SECRET_ENV_KEYS:
        val = env.get(key, "")
        if not val or "replace-with-" in val:
            errors.append(f"{key} is missing or still uses a placeholder value")

    for url_key in (
        "DATABASE_URL",
        "AUTH_DATABASE_URL",
        "DISPATCH_DATABASE_URL",
        "MIGRATION_DATABASE_URL",
    ):
        val = env.get(url_key, "")
        if not val or "replace-with-" in val or "${" in val:
            errors.append(f"{url_key} is missing, unresolved, or contains a placeholder")

    if len(env.get("PDOS_METRICS_TOKEN", "")) < 32:
        errors.append("PDOS_METRICS_TOKEN must be at least 32 characters")
    if len(env.get("PDOS_SEARXNG_SECRET", "")) < 32:
        errors.append("PDOS_SEARXNG_SECRET must be at least 32 characters")

    raw_tenants = [t.strip() for t in env.get("PDOS_WORKFLOW_TENANTS", "").split(",") if t.strip()]
    if not raw_tenants:
        errors.append("PDOS_WORKFLOW_TENANTS must list at least one tenant UUID")
    else:
        for tenant in raw_tenants:
            try:
                UUID(tenant)
            except ValueError:
                errors.append(f"Invalid UUID in PDOS_WORKFLOW_TENANTS: {tenant}")
            if tenant == PLACEHOLDER_TENANT and not allow_placeholder_tenant:
                warnings.append(
                    "PDOS_WORKFLOW_TENANTS still uses placeholder UUID; "
                    "replace after provision-tenant"
                )

    runtime_report: dict = {"checked": False}
    runtime_path = Path(env.get("PDOS_TENANT_RUNTIME_HOST_PATH", "/etc/pdos/tenant-runtime.json"))
    if runtime_path.is_file():
        import check_integrations_config

        vault_dir = env.get("PDOS_HOST_VAULT_HOST_DIR", "/etc/pdos/vault")
        vault_key_dir = env.get("PDOS_HOST_VAULT_KEY_HOST_DIR", "/etc/pdos/vault-key")
        prev_vd = os.environ.get("PDOS_HOST_VAULT_DIR")
        prev_vk = os.environ.get("PDOS_HOST_VAULT_KEY_FILE")
        os.environ["PDOS_HOST_VAULT_DIR"] = vault_dir
        os.environ["PDOS_HOST_VAULT_KEY_FILE"] = str(Path(vault_key_dir) / "master.key")
        try:
            runtime_report = check_integrations_config.check_config(
                runtime_path, check_secrets=check_secrets
            )
        finally:
            if prev_vd is None:
                os.environ.pop("PDOS_HOST_VAULT_DIR", None)
            else:
                os.environ["PDOS_HOST_VAULT_DIR"] = prev_vd
            if prev_vk is None:
                os.environ.pop("PDOS_HOST_VAULT_KEY_FILE", None)
            else:
                os.environ["PDOS_HOST_VAULT_KEY_FILE"] = prev_vk
        runtime_report["checked"] = True
        if not runtime_report.get("ok"):
            reason = runtime_report.get("error") or runtime_report.get("missing_secrets")
            errors.append(f"tenant-runtime config check failed: {reason}")
    else:
        errors.append(f"PDOS_TENANT_RUNTIME_HOST_PATH not found: {runtime_path}")

    runtime_kms_mode = runtime_report.get("kms", {}).get("mode")
    if runtime_kms_mode == "host-vault":
        kms_auth_mode = "host-vault"
        key_dir_path = Path(env.get("PDOS_HOST_VAULT_KEY_HOST_DIR", "/etc/pdos/vault-key"))
        key_path = key_dir_path / "master.key"
        if not key_path.is_file():
            errors.append(f"host-vault master key not found: {key_path} (run vault-init)")
    elif runtime_kms_mode == "local-keychain":
        kms_auth_mode = "local-keychain"
    else:
        ecs_role = bool(env.get("ALIBABA_CLOUD_ECS_METADATA", "").strip())
        ak_sk = bool(
            env.get("ALIBABA_CLOUD_ACCESS_KEY_ID", "").strip()
            and env.get("ALIBABA_CLOUD_ACCESS_KEY_SECRET", "").strip()
        )
        if ecs_role:
            kms_auth_mode = "ecs-ram-role"
        elif ak_sk:
            kms_auth_mode = "ram-ak-sk"
        else:
            kms_auth_mode = "none"
            warnings.append(
                "Neither ALIBABA_CLOUD_ECS_METADATA nor ALIBABA_CLOUD_ACCESS_KEY_ID/SECRET is set"
            )

    monitoring_report: dict = {"checked": False}
    mon_path = Path(env.get("PDOS_MONITORING_HOST_PATH", "/etc/pdos/monitoring.json"))
    if mon_path.is_file():
        try:
            mon_data = json.loads(mon_path.read_text(encoding="utf-8"))
            targets = mon_data.get("targets", {})
            monitoring_report = {
                "checked": True,
                "schema_version": mon_data.get("schema_version"),
                "environment_label": mon_data.get("environment_label"),
                "targets": targets,
            }
            if mon_data.get("schema_version") != "pdos-monitoring-v1":
                errors.append("monitoring config schema_version must be 'pdos-monitoring-v1'")
            for key in (
                "api_health_url",
                "web_health_url",
                "api_metrics_url",
                "worker_metrics_url",
            ):
                url = str(targets.get(key, ""))
                if "127.0.0.1" in url or "localhost" in url:
                    warnings.append(
                        f"monitoring.targets.{key} points to localhost ({url}); "
                        "inside Compose probe use api:8898 / web:3000 / worker:9464"
                    )
        except Exception as exc:
            errors.append(f"Failed to parse monitoring config {mon_path}: {exc}")
    else:
        warnings.append(
            f"PDOS_MONITORING_HOST_PATH not found (optional until monitoring enabled): {mon_path}"
        )

    nginx_report = None
    if nginx_conf is not None:
        if not nginx_conf.is_file():
            errors.append(f"nginx config not found: {nginx_conf}")
        else:
            nginx_report = validate_nginx_config(
                nginx_conf.read_text(encoding="utf-8"), check_tls_files=check_tls_files
            )
            errors.extend(nginx_report["errors"])
            warnings.extend(nginx_report["warnings"])

    return {
        "ok": not errors,
        "env_file": str(env_file),
        "kms_auth_mode": kms_auth_mode,
        "tenant_count": len(raw_tenants),
        "runtime": runtime_report,
        "monitoring": monitoring_report,
        "nginx": nginx_report,
        "errors": errors,
        "warnings": warnings,
    }


# ---------------------------------------------------------------- docker helpers


def _run(
    cmd: list[str], *, capture: bool = True, input_bytes: bytes | None = None
) -> subprocess.CompletedProcess:
    result = subprocess.run(
        cmd,
        input=input_bytes,
        capture_output=capture,
        check=False,
    )
    if result.returncode != 0:
        stderr = (result.stderr or b"").decode("utf-8", errors="replace").strip()
        tail = "\n".join(stderr.splitlines()[-6:]) if stderr else "no stderr"
        raise RuntimeError(f"Command failed ({cmd[0]}): {tail}")
    return result


def _compose_file_args(compose_files: Path | list[Path]) -> list[str]:
    paths = [compose_files] if isinstance(compose_files, Path) else list(compose_files)
    args: list[str] = []
    for path in paths:
        args.extend(["-f", str(path)])
    return args


def _compose_container_id(
    compose_file: Path | list[Path], env_file: Path, project: str, service: str
) -> str:
    res = _run(
        [
            "docker",
            "compose",
            *_compose_file_args(compose_file),
            "--env-file",
            str(env_file),
            "-p",
            project,
            "ps",
            "-q",
            service,
        ]
    )
    cid = res.stdout.decode("utf-8").strip().splitlines()
    if not cid or not cid[0]:
        raise RuntimeError(f"Compose service {service!r} is not running in project {project!r}")
    return cid[0].strip()


def _exec_to_file(container: str, command: list[str], destination: Path) -> None:
    with destination.open("xb") as handle:
        result = subprocess.run(
            ["docker", "exec", container, *command],
            stdout=handle,
            stderr=subprocess.PIPE,
            check=False,
        )
    destination.chmod(0o600)
    if result.returncode != 0:
        tail = result.stderr.decode("utf-8", errors="replace").strip().splitlines()[-4:]
        raise RuntimeError(f"{command[0]} failed inside container {container}: {tail}")


def _exec_from_file(container: str, command: list[str], source: Path) -> None:
    with source.open("rb") as handle:
        result = subprocess.run(
            ["docker", "exec", "-i", container, *command],
            stdin=handle,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=False,
        )
    if result.returncode != 0:
        tail = result.stderr.decode("utf-8", errors="replace").strip().splitlines()[-4:]
        raise RuntimeError(f"{command[0]} failed inside container {container}: {tail}")


def _psql_json(container: str, superuser: str, database: str, sql_query: str) -> object:
    res = _run(
        [
            "docker",
            "exec",
            "-i",
            container,
            "psql",
            "-U",
            superuser,
            "-d",
            database,
            "-Atq",
            "-v",
            "ON_ERROR_STOP=1",
        ],
        input_bytes=(sql_query + "\n").encode("utf-8"),
    )
    text = res.stdout.decode("utf-8").strip()
    return json.loads(text) if text else {}


_INVENTORY_SQL_DIGESTS = """
SET TIME ZONE 'UTC';
DO $$
DECLARE
  rec record;
  cnt bigint;
  dig text;
  res jsonb := '{}'::jsonb;
BEGIN
  FOR rec IN
    SELECT tablename FROM pg_tables
    WHERE schemaname = 'public' AND tablename <> 'environment_guard'
    ORDER BY tablename
  LOOP
    EXECUTE format(
      'SELECT count(*), md5(COALESCE(string_agg(t::text, E''\\n'' ORDER BY t::text), '''')) '
      'FROM public.%I t',
      rec.tablename
    ) INTO cnt, dig;
    res := res || jsonb_build_object(rec.tablename, jsonb_build_object('rows', cnt, 'digest', dig));
  END LOOP;
  PERFORM set_config('pdos.inventory_json', res::text, false);
END $$;
SELECT current_setting('pdos.inventory_json');
"""

_INVENTORY_SQL_COUNTS_ONLY = """
DO $$
DECLARE
  rec record;
  cnt bigint;
  res jsonb := '{}'::jsonb;
BEGIN
  FOR rec IN
    SELECT tablename FROM pg_tables
    WHERE schemaname = 'public' AND tablename <> 'environment_guard'
    ORDER BY tablename
  LOOP
    EXECUTE format('SELECT count(*) FROM public.%I', rec.tablename) INTO cnt;
    res := res || jsonb_build_object(rec.tablename, jsonb_build_object('rows', cnt));
  END LOOP;
  PERFORM set_config('pdos.inventory_json', res::text, false);
END $$;
SELECT current_setting('pdos.inventory_json');
"""


def _snapshot_backup_database(
    container: str,
    superuser: str,
    database: str,
    dump_path: Path,
    *,
    digests: bool,
) -> dict:
    """Export one PG snapshot and run pg_dump + table inventory on that exact snapshot."""
    proc = subprocess.Popen(
        [
            "docker",
            "exec",
            "-i",
            container,
            "psql",
            "-U",
            superuser,
            "-d",
            database,
            "-Atq",
            "-v",
            "ON_ERROR_STOP=1",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    try:
        proc.stdin.write(
            "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY;\n"
            "SELECT pg_export_snapshot();\n"
        )
        proc.stdin.flush()
        snapshot_id = proc.stdout.readline().strip()
        if not snapshot_id:
            stderr = proc.stderr.read()
            raise RuntimeError(f"Failed to export snapshot for {database}: {stderr}")

        _exec_to_file(
            container,
            [
                "pg_dump",
                "-U",
                superuser,
                "-d",
                database,
                "--format=custom",
                "--snapshot",
                snapshot_id,
                "--exclude-table=public.environment_guard",
            ],
            dump_path,
        )

        inv_sql = _INVENTORY_SQL_DIGESTS if digests else _INVENTORY_SQL_COUNTS_ONLY
        meta_sql = (
            "DO $$ DECLARE v text := NULL; BEGIN "
            "IF to_regclass('public.alembic_version') IS NOT NULL THEN "
            "EXECUTE 'SELECT version_num FROM public.alembic_version LIMIT 1' INTO v; "
            "END IF; "
            "PERFORM set_config('pdos.meta_json', "
            "json_build_object('server_version', current_setting('server_version'), "
            "'alembic_version', v)::text, true); END $$;\n"
            "SELECT current_setting('pdos.meta_json');\n"
        )
        proc.stdin.write(inv_sql + "\n" + meta_sql + "COMMIT;\n\\q\n")
        proc.stdin.flush()
        proc.stdin.close()

        remaining = [line.strip() for line in proc.stdout.read().splitlines() if line.strip()]
        rc = proc.wait(timeout=120)
        if rc != 0:
            raise RuntimeError(f"Snapshot inventory failed for {database}: {proc.stderr.read()}")
        if len(remaining) < 2:
            raise RuntimeError(f"Unexpected inventory output for {database}")
        inventory = json.loads(remaining[-2])
        meta = json.loads(remaining[-1])
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    return {
        "database": database,
        "superuser": superuser,
        "server_version": meta.get("server_version"),
        "alembic_version": meta.get("alembic_version"),
        "tables": inventory,
    }


def _archive_volume(volume_name: str, archive_path: Path, image: str = POSTGRES_IMAGE) -> dict:
    """Tar a Docker volume read-only into archive_path and compute per-file SHA-256s."""
    inspect = subprocess.run(
        ["docker", "volume", "inspect", volume_name],
        capture_output=True,
        check=False,
    )
    if inspect.returncode != 0:
        return {"present": False, "volume": volume_name, "archive": None, "files": {}}

    with archive_path.open("xb") as handle:
        result = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{volume_name}:/source:ro",
                image,
                "tar",
                "-cf",
                "-",
                "-C",
                "/source",
                ".",
            ],
            stdout=handle,
            stderr=subprocess.PIPE,
            check=False,
        )
    archive_path.chmod(0o600)
    if result.returncode != 0:
        tail = result.stderr.decode("utf-8", errors="replace").strip().splitlines()[-4:]
        raise RuntimeError(f"Failed to archive Docker volume {volume_name}: {tail}")

    files: dict[str, str] = {}
    with tarfile.open(archive_path, "r") as tar:
        for member in sorted(tar.getmembers(), key=lambda m: m.name):
            if member.issym() or member.islnk():
                raise RuntimeError(
                    f"Volume {volume_name} contains symlink {member.name!r}; refusing"
                )
            if member.isfile():
                rel = member.name.lstrip("./")
                if not rel:
                    continue
                extracted = tar.extractfile(member)
                assert extracted is not None
                digest = hashlib.sha256()
                while chunk := extracted.read(1 << 20):
                    digest.update(chunk)
                files[rel] = digest.hexdigest()

    return {"present": True, "volume": volume_name, "archive": archive_path.name, "files": files}


# ---------------------------------------------------------------- backup / restore-drill


def pilot_backup(
    *,
    compose_file: Path | list[Path],
    env_file: Path,
    project: str,
    out_dir: Path,
    digests: bool = True,
    oss_uri: str | None = None,
) -> Path:
    env = parse_env_file(env_file)
    superuser = env.get("POSTGRES_SUPERUSER", "postgres")
    business_db = env.get("POSTGRES_BUSINESS_DB", "pdos_next")
    temporal_db = env.get("TEMPORAL_DB", "temporal")
    temporal_vis_db = env.get("TEMPORAL_VISIBILITY_DB", "temporal_visibility")

    pg_container = _compose_container_id(compose_file, env_file, project, "postgres")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = private_dir(out_dir / f"{stamp}-{project}")

    roles_path = backup_dir / "roles.sql"
    _exec_to_file(
        pg_container,
        ["pg_dumpall", "-U", superuser, "--roles-only", "--no-role-passwords"],
        roles_path,
    )

    databases = {}
    for logical, dbname in (
        ("business", business_db),
        ("temporal", temporal_db),
        ("temporal_visibility", temporal_vis_db),
    ):
        databases[logical] = _snapshot_backup_database(
            pg_container,
            superuser,
            dbname,
            backup_dir / f"{logical}.dump",
            digests=digests,
        )

    volumes = {}
    for logical, vol_suffix in (("objects", "pdos_objects"), ("research", "pdos_research")):
        volumes[logical] = _archive_volume(f"{project}_{vol_suffix}", backup_dir / f"{logical}.tar")

    manifest: dict = {
        "version": MANIFEST_VERSION,
        "created_at": datetime.now(UTC).isoformat(),
        "project": project,
        "superuser": superuser,
        "roles_file": roles_path.name,
        "databases": databases,
        "volumes": volumes,
        "kms": {
            "included": False,
            "reason": (
                "Secrets remain in Alibaba Cloud KMS with deletion protection enabled; "
                "only non-secret secret_arn references in /etc/pdos/tenant-runtime.json "
                "are backed up separately."
            ),
        },
        "files": {},
    }
    for path in sorted(backup_dir.iterdir()):
        if path.is_file():
            manifest["files"][path.name] = sha256_file(path)

    private_json(backup_dir / "manifest.json", manifest)

    if oss_uri:
        _run(
            [
                "ossutil",
                "cp",
                "-r",
                "-u",
                str(backup_dir),
                oss_uri.rstrip("/") + "/" + backup_dir.name,
            ]
        )

    summary = {
        "backup_dir": str(backup_dir),
        "alembic_version": databases["business"].get("alembic_version"),
        "databases": {
            name: {
                "tables": len(info["tables"]),
                "rows": sum(t["rows"] for t in info["tables"].values()),
            }
            for name, info in databases.items()
        },
        "volumes": {
            name: {"present": info["present"], "files": len(info["files"])}
            for name, info in volumes.items()
        },
        "oss_uploaded": bool(oss_uri),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return backup_dir


def _audit_outbound_in_container(container: str, superuser: str, database: str) -> dict:
    result: dict = {}
    for table, predicate, meaning in OUTBOUND_CHECKS:
        sql_query = f"""
        SELECT json_build_object(
          'exists', to_regclass('public.{table}') IS NOT NULL
        )::text;
        """
        meta = _psql_json(container, superuser, database, sql_query)
        if not meta.get("exists"):
            result[table] = {"meaning": meaning, "skipped": "table absent"}
            continue
        query = f"""
        SELECT json_build_object(
          'count', (SELECT count(*) FROM public.{table} WHERE {predicate}),
          'ids', COALESCE(
            (SELECT json_agg(id::text ORDER BY id) FROM (
               SELECT id FROM public.{table} WHERE {predicate} ORDER BY id LIMIT 200
             ) sub),
            '[]'::json
          )
        )::text;
        """
        row = _psql_json(container, superuser, database, query)
        result[table] = {"meaning": meaning, "count": row["count"], "ids": row["ids"]}
    return result


def pilot_restore_drill(
    *,
    backup_dir: Path,
    out_dir: Path | None = None,
    keep: bool = False,
    image: str = POSTGRES_IMAGE,
) -> dict:
    started = time.monotonic()
    backup_dir = backup_dir.resolve()
    manifest = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("version") != MANIFEST_VERSION:
        raise RuntimeError(f"Unsupported backup manifest version: {manifest.get('version')!r}")

    for filename, expected_sha in manifest["files"].items():
        path = backup_dir / filename
        if not path.is_file() or path.is_symlink():
            raise RuntimeError(f"Backup file missing: {filename}")
        if sha256_file(path) != expected_sha:
            raise RuntimeError(f"Backup file checksum mismatch: {filename}")

    drill_id = uuid4().hex[:10]
    container_name = f"pdos-pilot-restore-drill-{drill_id}"
    superuser = manifest.get("superuser", "postgres")
    pg_password = secrets.token_hex(24)

    drill_root = (
        private_dir(out_dir / f"drill-{drill_id}")
        if out_dir is not None
        else Path(tempfile.mkdtemp(prefix=f"pdos-pilot-drill-{drill_id}-"))
    )
    drill_root.chmod(0o700)

    try:
        _run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                container_name,
                "--label",
                f"pdos.pilot.drill={drill_id}",
                "-e",
                f"POSTGRES_USER={superuser}",
                "-e",
                f"POSTGRES_PASSWORD={pg_password}",
                "-e",
                "POSTGRES_DB=postgres",
                image,
                "postgres",
                "-c",
                "max_locks_per_transaction=256",
            ]
        )

        # Wait until PG is ready inside the isolated container (no host port needed).
        ready = False
        for _ in range(60):
            probe = subprocess.run(
                ["docker", "exec", container_name, "pg_isready", "-U", superuser, "-d", "postgres"],
                capture_output=True,
                check=False,
            )
            if probe.returncode == 0:
                ready = True
                break
            time.sleep(0.5)
        if not ready:
            raise RuntimeError("Isolated restore drill PostgreSQL container did not become ready")

        # 1. Restore roles with fresh rotated passwords
        raw_roles = (backup_dir / manifest["roles_file"]).read_text(encoding="utf-8")
        filtered_roles = filter_roles(raw_roles, superuser)
        _run(
            [
                "docker",
                "exec",
                "-i",
                container_name,
                "psql",
                "-U",
                superuser,
                "-d",
                "postgres",
                "-v",
                "ON_ERROR_STOP=1",
            ],
            input_bytes=filtered_roles.encode("utf-8"),
        )
        for role in login_roles(filtered_roles):
            rotated = secrets.token_hex(20)
            _run(
                [
                    "docker",
                    "exec",
                    "-i",
                    container_name,
                    "psql",
                    "-U",
                    superuser,
                    "-d",
                    "postgres",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-v",
                    f"role={role}",
                    "-v",
                    f"pwd={rotated}",
                ],
                input_bytes=(
                    b"SELECT format('ALTER ROLE %I PASSWORD %L', :'role', :'pwd') \\gexec\n"
                ),
            )

        # 2. Recreate and restore all databases
        verification: dict = {"databases": {}, "volumes": {}, "summary": {}}
        for logical, expected in manifest["databases"].items():
            dbname = expected["database"]
            _run(
                [
                    "docker",
                    "exec",
                    "-i",
                    container_name,
                    "psql",
                    "-U",
                    superuser,
                    "-d",
                    "postgres",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-v",
                    f"db={dbname}",
                ],
                input_bytes=b"SELECT format('CREATE DATABASE %I', :'db') \\gexec\n",
            )
            if logical == "business":
                _run(
                    [
                        "docker",
                        "exec",
                        "-i",
                        container_name,
                        "psql",
                        "-U",
                        superuser,
                        "-d",
                        dbname,
                        "-v",
                        "ON_ERROR_STOP=1",
                    ],
                    input_bytes=b"CREATE EXTENSION IF NOT EXISTS vector;\n",
                )
            _exec_from_file(
                container_name,
                ["pg_restore", "-U", superuser, "-d", dbname, "--exit-on-error"],
                backup_dir / f"{logical}.dump",
            )

            digests = all("digest" in row for row in expected["tables"].values())
            inv_sql = _INVENTORY_SQL_DIGESTS if digests else _INVENTORY_SQL_COUNTS_ONLY
            actual_tables = _psql_json(container_name, superuser, dbname, inv_sql)
            actual_alembic = _psql_json(
                container_name,
                superuser,
                dbname,
                "DO $$ DECLARE v text := NULL; BEGIN "
                "IF to_regclass('public.alembic_version') IS NOT NULL THEN "
                "EXECUTE 'SELECT version_num FROM public.alembic_version LIMIT 1' INTO v; "
                "END IF; "
                "PERFORM set_config('pdos.alembic_json', "
                "COALESCE(to_json(v)::text, 'null'), false); END $$;\n"
                "SELECT current_setting('pdos.alembic_json');",
            )
            problems = compare_tables(expected["tables"], actual_tables)
            if actual_alembic != expected.get("alembic_version"):
                problems.append(
                    {
                        "table": "alembic_version",
                        "problem": "head",
                        "expected": expected.get("alembic_version"),
                        "actual": actual_alembic,
                    }
                )
            verification["databases"][logical] = {
                "tables": len(actual_tables),
                "rows": sum(r["rows"] for r in actual_tables.values()),
                "alembic_version": actual_alembic,
                "problems": problems,
            }
            verification["summary"][logical] = (
                "match" if not problems else f"{len(problems)} differences"
            )

        # 3. Extract and checksum every archived volume
        for logical, vol_info in manifest.get("volumes", {}).items():
            if not vol_info.get("present") or not vol_info.get("archive"):
                verification["volumes"][logical] = {
                    "present": False,
                    "checked": 0,
                    "mismatches": [],
                }
                verification["summary"][f"volume_{logical}"] = "absent"
                continue
            extract_dir = private_dir(drill_root / f"vol-{logical}")
            with tarfile.open(backup_dir / vol_info["archive"], "r") as tar:
                if sys.version_info >= (3, 12):  # noqa: UP036
                    tar.extractall(extract_dir, filter="data")
                else:
                    tar.extractall(extract_dir)
            mismatches = [
                rel
                for rel, expected_hash in vol_info["files"].items()
                if not (extract_dir / rel).is_file()
                or sha256_file(extract_dir / rel) != expected_hash
            ]
            verification["volumes"][logical] = {
                "present": True,
                "checked": len(vol_info["files"]),
                "mismatches": mismatches,
            }
            verification["summary"][f"volume_{logical}"] = (
                "match" if not mismatches else f"{len(mismatches)} mismatches"
            )

        # 4. AT-47 outbound audit before any worker would start
        outbound_audit = _audit_outbound_in_container(
            container_name, superuser, manifest["databases"]["business"]["database"]
        )

        elapsed = round(time.monotonic() - started, 2)
        all_ok = all(not info["problems"] for info in verification["databases"].values()) and all(
            not info["mismatches"] for info in verification["volumes"].values()
        )
        report = {
            "ok": all_ok,
            "drill_id": drill_id,
            "backup_dir": str(backup_dir),
            "rto_seconds": elapsed,
            "verification": verification,
            "outbound_audit": outbound_audit,
            "container_kept": keep,
            "container_name": container_name if keep else None,
        }
        if out_dir is not None:
            private_json(drill_root / "drill-report.json", report)
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return report
    finally:
        if not keep:
            subprocess.run(
                ["docker", "rm", "-f", "-v", container_name], capture_output=True, check=False
            )
            if out_dir is None:
                shutil.rmtree(drill_root, ignore_errors=True)
            else:
                for sub in drill_root.glob("vol-*"):
                    shutil.rmtree(sub, ignore_errors=True)


# ---------------------------------------------------------------- pilot tenant provisioning


_PROVISION_INLINE = r"""
import json, os, secrets, sys
from datetime import timedelta
from uuid import uuid4
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, select, text, update
from sqlalchemy.orm import Session
from pdos_next.core.accounts.passwords import login_name
from pdos_next.core.models import (
    AccountEvent, AccountInvitation, Category, Grant, HumanCredential, Principal, now
)
from pdos_next.core.service import digest
from pdos_next.agent.session.models import TenantAdministrator

args = json.loads(sys.stdin.read())
login = login_name(args["admin_login"])
engine = create_engine(os.environ["MIGRATION_DATABASE_URL"])
heads = set(ScriptDirectory.from_config(Config("/app/server/alembic.ini")).get_heads())
with engine.connect() as conn:
    current = conn.scalar(text("SELECT version_num FROM alembic_version"))
if current not in heads:
    raise SystemExit(f"Database revision {current!r} is not at head {sorted(heads)}")

tenant, person, category = uuid4(), uuid4(), uuid4()
instant = now()
expires = instant + timedelta(hours=72)
token = secrets.token_urlsafe(32)
with Session(engine) as s, s.begin():
    if s.scalar(select(HumanCredential.id).where(HumanCredential.login_name == login)):
        raise SystemExit(f"Login name {login!r} already exists")
    s.add(Principal(id=person, tenant_id=tenant, name=args["admin_name"], kind="human"))
    s.add(Principal(tenant_id=tenant, name="小Pai", kind="agent"))
    s.flush()
    s.add_all([
        TenantAdministrator(tenant_id=tenant, principal_id=person),
        HumanCredential(tenant_id=tenant, principal_id=person, login_name=login, created_by=person),
        Category(
            id=category, tenant_id=tenant, name=args["category"],
            purpose=args["purpose"], owner_id=person,
        ),
        AccountEvent(tenant_id=tenant, subject_id=person, actor_id=person, kind="account.create",
                     detail={"login_name": login, "by": "pilot_compose_ops.py"}),
    ])
    s.flush()
    s.add(Grant(tenant_id=tenant, category_id=category, principal_id=person,
                can_write=True, product_manager=True, expires_at=None))
    s.add(AccountInvitation(
        tenant_id=tenant, principal_id=person, purpose="invite",
        token_hash=digest(token), created_at=instant, expires_at=expires, created_by=person,
    ))
    s.add(AccountEvent(
        tenant_id=tenant, subject_id=person, actor_id=person, kind="invitation.issue",
        detail={"purpose": "invite", "by": "pilot_compose_ops.py"},
    ))

print(json.dumps({
    "tenant_id": str(tenant),
    "admin_principal_id": str(person),
    "admin_login": login,
    "category_id": str(category),
    "expires_at": expires.isoformat(),
    "invite_url": f"{args['base_url'].rstrip('/')}/invite#{token}",
}))
"""


def pilot_provision_tenant(
    *,
    compose_file: Path | list[Path],
    env_file: Path,
    project: str,
    admin_login: str,
    admin_name: str,
    category: str,
    purpose: str,
    base_url: str,
    link_out: Path,
    confirm_pilot_db: bool,
) -> dict:
    if not confirm_pilot_db:
        raise RuntimeError(
            "Refusing to write pilot tenant without explicit --confirm-pilot-db flag"
        )
    payload = json.dumps(
        {
            "admin_login": admin_login,
            "admin_name": admin_name,
            "category": category,
            "purpose": purpose,
            "base_url": base_url,
        }
    ).encode("utf-8")
    res = _run(
        [
            "docker",
            "compose",
            *_compose_file_args(compose_file),
            "--env-file",
            str(env_file),
            "-p",
            project,
            "--profile",
            "ops",
            "run",
            "--rm",
            "-T",
            "--no-deps",
            "migrate",
            "python",
            "-c",
            _PROVISION_INLINE,
        ],
        input_bytes=payload,
    )
    data = json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])
    invite_url = data.pop("invite_url")
    link_out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    private_json(
        link_out,
        {
            "tenant_id": data["tenant_id"],
            "admin_login": data["admin_login"],
            "expires_at": data["expires_at"],
            "invite_url": invite_url,
        },
    )
    data["link_file"] = str(link_out)
    print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
    return data


# ---------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="action", required=True)

    p_init = sub.add_parser(
        "init-env", help="Generate a 0600 pilot.env with strong random passwords."
    )
    p_init.add_argument("--template", type=Path, default=PILOT_ENV_TEMPLATE)
    p_init.add_argument("--output", type=Path, required=True)
    p_init.add_argument("--force", action="store_true")

    p_pre = sub.add_parser("preflight", help="Validate pilot.env, runtime, monitoring, and Nginx.")
    p_pre.add_argument("--env-file", type=Path, required=True)
    p_pre.add_argument("--nginx-conf", type=Path, default=None)
    p_pre.add_argument("--check-secrets", action="store_true")
    p_pre.add_argument("--check-tls-files", action="store_true")
    p_pre.add_argument("--allow-placeholder-tenant", action="store_true")

    p_bak = sub.add_parser("backup", help="Consistent single-host Compose backup (D211).")
    p_bak.add_argument("--compose-file", type=Path, action="append", default=[])
    p_bak.add_argument("--env-file", type=Path, required=True)
    p_bak.add_argument("--project", default="pdos-pilot")
    p_bak.add_argument("--out-dir", type=Path, required=True)
    p_bak.add_argument("--counts-only", action="store_true")
    p_bak.add_argument(
        "--oss-uri", default=None, help="Optional oss://<bucket>/<prefix> via ossutil"
    )

    p_drill = sub.add_parser("restore-drill", help="Isolated AT-47 restore & outbound-audit drill.")
    p_drill.add_argument("--backup-dir", type=Path, required=True)
    p_drill.add_argument("--out-dir", type=Path, default=None)
    p_drill.add_argument("--keep", action="store_true")
    p_drill.add_argument("--image", default=POSTGRES_IMAGE)

    p_prov = sub.add_parser(
        "provision-tenant", help="Create first pilot tenant admin & 72h invite."
    )
    p_prov.add_argument("--compose-file", type=Path, action="append", default=[])
    p_prov.add_argument("--env-file", type=Path, required=True)
    p_prov.add_argument("--project", default="pdos-pilot")
    p_prov.add_argument("--admin-login", required=True)
    p_prov.add_argument("--admin-name", required=True)
    p_prov.add_argument("--category", required=True)
    p_prov.add_argument("--purpose", default="试点品类范围")
    p_prov.add_argument("--base-url", required=True)
    p_prov.add_argument("--link-out", type=Path, required=True)
    p_prov.add_argument("--confirm-pilot-db", action="store_true")

    p_vi = sub.add_parser("vault-init", help="Initialize P221 host-vault dirs and AES-256 key.")
    p_vi.add_argument("--env-file", type=Path, default=None)
    p_vi.add_argument("--vault-dir", type=Path, default=None)
    p_vi.add_argument("--key-dir", type=Path, default=None)
    p_vi.add_argument("--overwrite-key", action="store_true")

    p_vs = sub.add_parser("vault-set", help="Encrypt and store one secret into P221 host-vault.")
    p_vs.add_argument("--env-file", type=Path, default=None)
    p_vs.add_argument("--vault-dir", type=Path, default=None)
    p_vs.add_argument("--key-dir", type=Path, default=None)
    p_vs.add_argument("--name", required=True, help="Secret name (ARN suffix)")
    p_vs.add_argument("--version", default="1", help="Secret version label (default: 1)")
    p_vs.add_argument("--stdin", action="store_true", help="Read secret value from stdin")

    args = parser.parse_args(argv)

    if args.action == "init-env":
        if args.output.exists() and not args.force:
            raise SystemExit(
                f"Refusing to overwrite existing {args.output}; pass --force to replace."
            )
        args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        rendered = render_generated_env(args.template.read_text(encoding="utf-8"))
        args.output.write_text(rendered, encoding="utf-8")
        args.output.chmod(0o600)
        print(json.dumps({"ok": True, "output": str(args.output), "mode": "0600"}))
        return 0

    if args.action == "preflight":
        report = run_preflight(
            args.env_file,
            nginx_conf=args.nginx_conf,
            check_secrets=args.check_secrets,
            check_tls_files=args.check_tls_files,
            allow_placeholder_tenant=args.allow_placeholder_tenant,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    if args.action == "backup":
        pilot_backup(
            compose_file=args.compose_file or [PILOT_COMPOSE_DEFAULT],
            env_file=args.env_file,
            project=args.project,
            out_dir=args.out_dir,
            digests=not args.counts_only,
            oss_uri=args.oss_uri,
        )
        return 0

    if args.action == "restore-drill":
        report = pilot_restore_drill(
            backup_dir=args.backup_dir,
            out_dir=args.out_dir,
            keep=args.keep,
            image=args.image,
        )
        return 0 if report["ok"] else 1

    if args.action == "provision-tenant":
        pilot_provision_tenant(
            compose_file=args.compose_file or [PILOT_COMPOSE_DEFAULT],
            env_file=args.env_file,
            project=args.project,
            admin_login=args.admin_login,
            admin_name=args.admin_name,
            category=args.category,
            purpose=args.purpose,
            base_url=args.base_url,
            link_out=args.link_out,
            confirm_pilot_db=args.confirm_pilot_db,
        )
        return 0

    if args.action == "vault-init":
        from pdos_next.agent.model_configuration.host_vault import init_master_key

        env = parse_env_file(args.env_file) if args.env_file else {}
        vault_dir = args.vault_dir or Path(env.get("PDOS_HOST_VAULT_HOST_DIR", "/etc/pdos/vault"))
        key_dir = args.key_dir or Path(
            env.get("PDOS_HOST_VAULT_KEY_HOST_DIR", "/etc/pdos/vault-key")
        )
        vault_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        vault_dir.chmod(0o700)
        key_file = init_master_key(key_dir / "master.key", overwrite=args.overwrite_key)
        print(
            json.dumps(
                {
                    "ok": True,
                    "vault_dir": str(vault_dir),
                    "key_file": str(key_file),
                    "mode": "0600",
                },
                indent=2,
            )
        )
        return 0

    if args.action == "vault-set":
        from pdos_next.agent.model_configuration.host_vault import HostVaultKms
        from pydantic import SecretStr

        env = parse_env_file(args.env_file) if args.env_file else {}
        vault_dir = args.vault_dir or Path(env.get("PDOS_HOST_VAULT_HOST_DIR", "/etc/pdos/vault"))
        key_dir = args.key_dir or Path(
            env.get("PDOS_HOST_VAULT_KEY_HOST_DIR", "/etc/pdos/vault-key")
        )
        if args.stdin:
            secret_value = sys.stdin.read().strip()
        else:
            secret_value = getpass.getpass(f"Secret value for {args.name}: ").strip()
        if not secret_value:
            raise SystemExit("Empty secret value; refusing to write.")
        kms = HostVaultKms(vault_dir=vault_dir, key_file=key_dir / "master.key")
        arn = kms.upsert(args.name, args.version, SecretStr(secret_value))
        print(json.dumps({"ok": True, "secret_arn": arn, "version": args.version}, indent=2))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
