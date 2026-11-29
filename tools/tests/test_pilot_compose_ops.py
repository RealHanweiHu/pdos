"""Offline unit tests for D210/D211 pilot Compose templates and tools/pilot_compose_ops.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import pilot_compose_ops as ops  # noqa: E402


def test_compose_pilot_yaml_uses_pgvector_init_and_kms_env():
    compose = yaml.safe_load((ROOT / "infra/compose.pilot.yaml").read_text(encoding="utf-8"))
    services = compose["services"]

    pg = services["postgres"]
    assert pg["image"] == "pgvector/pgvector:0.8.6-pg16-bookworm"
    assert "max_locks_per_transaction=256" in pg["command"]
    assert any("init-pilot-db.sh" in vol for vol in pg["volumes"])

    migrate = services["migrate"]
    assert migrate["profiles"] == ["ops"]
    assert "MIGRATION_DATABASE_URL" in migrate["environment"]
    assert migrate["command"] == ["alembic", "upgrade", "head"]

    for svc_name in ("api", "worker"):
        env = services[svc_name]["environment"]
        assert env["PDOS_HOST_VAULT_DIR"] == "/etc/pdos/vault"
        assert env["PDOS_HOST_VAULT_KEY_FILE"] == "/etc/pdos/vault-key/master.key"
        assert "ALIBABA_CLOUD_ECS_METADATA" in env
        assert "ALIBABA_CLOUD_ACCESS_KEY_ID" in env
        assert "ALIBABA_CLOUD_ACCESS_KEY_SECRET" in env
        assert "MIGRATION_DATABASE_URL" not in env

    assert services["worker"]["stop_grace_period"] == "90s"
    assert services["temporal"]["environment"]["DEFAULT_NAMESPACE_RETENTION"] == "30d"


def test_monitoring_pilot_example_targets_internal_compose_services():
    mon = json.loads(
        (ROOT / "config/ops/monitoring.pilot.example.json").read_text(encoding="utf-8")
    )
    assert mon["schema_version"] == "pdos-monitoring-v1"
    assert mon["targets"]["api_health_url"] == "http://api:8898/health"
    assert mon["targets"]["web_health_url"] == "http://web:3000/login"
    assert mon["targets"]["api_metrics_url"] == "http://api:8898/ops/metrics"
    assert mon["targets"]["worker_metrics_url"] == "http://worker:9464/ops/metrics"


def test_init_env_and_preflight_pass_with_valid_files(tmp_path: Path):
    env_path = tmp_path / "pilot.env"
    rendered = ops.render_generated_env(
        (ROOT / "infra/pilot.env.example").read_text(encoding="utf-8")
    )
    runtime_path = tmp_path / "tenant-runtime.json"
    runtime_path.write_text(
        (ROOT / "config/tenant-runtime.example.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    mon_path = tmp_path / "monitoring.json"
    mon_path.write_text(
        (ROOT / "config/ops/monitoring.pilot.example.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    nginx_path = tmp_path / "pdos-pilot.conf"
    nginx_path.write_text(
        (ROOT / "infra/nginx/pdos-pilot.conf")
        .read_text(encoding="utf-8")
        .replace("pdos.example.com", "pdos.beepump.net"),
        encoding="utf-8",
    )

    rendered = (
        rendered.replace(
            "PDOS_TENANT_RUNTIME_HOST_PATH=/etc/pdos/tenant-runtime.json",
            f"PDOS_TENANT_RUNTIME_HOST_PATH={runtime_path}",
        )
        .replace(
            "PDOS_MONITORING_HOST_PATH=/etc/pdos/monitoring.json",
            f"PDOS_MONITORING_HOST_PATH={mon_path}",
        )
        .replace(
            "ALIBABA_CLOUD_ECS_METADATA=",
            "ALIBABA_CLOUD_ECS_METADATA=pdos-pilot-ecs-role",
        )
    )
    env_path.write_text(rendered, encoding="utf-8")

    parsed = ops.parse_env_file(env_path)
    assert "replace-with-" not in parsed["DATABASE_URL"]
    assert "${" not in parsed["MIGRATION_DATABASE_URL"]
    assert parsed["PDOS_APP_PASSWORD"] in parsed["DATABASE_URL"]

    report = ops.run_preflight(
        env_path, nginx_conf=nginx_path, check_secrets=False, allow_placeholder_tenant=True
    )
    assert report["ok"] is True, report
    assert report["kms_auth_mode"] == "ecs-ram-role"
    assert report["errors"] == []


def test_nginx_validator_catches_placeholder_and_missing_real_ip():
    template = (ROOT / "infra/nginx/pdos-pilot.conf").read_text(encoding="utf-8")
    res = ops.validate_nginx_config(template)
    assert res["ok"] is False
    assert any("pdos.example.com" in err for err in res["errors"])

    broken = template.replace("pdos.example.com", "pdos.beepump.net").replace(
        "proxy_set_header X-Real-IP $remote_addr;", ""
    )
    res2 = ops.validate_nginx_config(broken)
    assert res2["ok"] is False
    assert any("X-Real-IP" in err for err in res2["errors"])


def test_filter_roles_and_login_roles():
    sample = (
        "\\restrict abc\n"
        "CREATE ROLE postgres;\n"
        "ALTER ROLE postgres WITH SUPERUSER LOGIN;\n"
        "CREATE ROLE pdos_next_owner;\n"
        "ALTER ROLE pdos_next_owner WITH NOSUPERUSER NOLOGIN;\n"
        "CREATE ROLE pdos_next_app;\n"
        "ALTER ROLE pdos_next_app WITH NOSUPERUSER LOGIN;\n"
        "CREATE ROLE temporal_app;\n"
        "ALTER ROLE temporal_app WITH NOSUPERUSER LOGIN;\n"
        "\\unrestrict abc\n"
    )
    filtered = ops.filter_roles(sample, "postgres")
    assert "CREATE ROLE postgres;" not in filtered
    assert "\\restrict" not in filtered
    assert ops.login_roles(filtered) == ["pdos_next_app", "temporal_app"]


def test_host_vault_preflight_end_to_end(tmp_path: Path):
    from pdos_next.agent.model_configuration.host_vault import HostVaultKms, init_master_key
    from pydantic import SecretStr

    vault_dir = tmp_path / "vault"
    key_dir = tmp_path / "vault-key"
    init_master_key(key_dir / "master.key")
    kms = HostVaultKms(vault_dir=vault_dir, key_file=key_dir / "master.key")
    kms.upsert("pdos-tavily-api-key", "1", SecretStr("tvly-test-key"))
    kms.upsert("pdos-firecrawl-api-key", "1", SecretStr("fc-test-key"))

    runtime = json.loads((ROOT / "config/tenant-runtime.example.json").read_text(encoding="utf-8"))
    runtime["kms"] = {"region": "host-vault", "endpoint": "host-vault"}
    runtime["secrets"][0]["secret_arn"] = "acs:kms:host-vault:0:secret/pdos-model-key"
    runtime["research"]["tavily"]["secret_arn"] = "acs:kms:host-vault:0:secret/pdos-tavily-api-key"
    runtime["research"]["firecrawl"]["secret_arn"] = (
        "acs:kms:host-vault:0:secret/pdos-firecrawl-api-key"
    )
    runtime_path = tmp_path / "tenant-runtime.json"
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")

    mon_path = tmp_path / "monitoring.json"
    mon_path.write_text(
        (ROOT / "config/ops/monitoring.pilot.example.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    rendered = ops.render_generated_env(
        (ROOT / "infra/pilot.env.example").read_text(encoding="utf-8")
    )
    rendered = (
        rendered.replace(
            "PDOS_TENANT_RUNTIME_HOST_PATH=/etc/pdos/tenant-runtime.json",
            f"PDOS_TENANT_RUNTIME_HOST_PATH={runtime_path}",
        )
        .replace(
            "PDOS_MONITORING_HOST_PATH=/etc/pdos/monitoring.json",
            f"PDOS_MONITORING_HOST_PATH={mon_path}",
        )
        .replace(
            "PDOS_HOST_VAULT_HOST_DIR=/etc/pdos/vault",
            f"PDOS_HOST_VAULT_HOST_DIR={vault_dir}",
        )
        .replace(
            "PDOS_HOST_VAULT_KEY_HOST_DIR=/etc/pdos/vault-key",
            f"PDOS_HOST_VAULT_KEY_HOST_DIR={key_dir}",
        )
    )
    env_path = tmp_path / "pilot.env"
    env_path.write_text(rendered, encoding="utf-8")

    report = ops.run_preflight(
        env_path, check_secrets=True, allow_placeholder_tenant=True
    )
    assert report["ok"] is True, report
    assert report["kms_auth_mode"] == "host-vault"
    assert report["runtime"]["kms"]["mode"] == "host-vault"
    assert report["warnings"] == []
