#!/usr/bin/env python3
"""Offline validator for D62 (Tavily/Firecrawl/SearXNG) & D64 (DingTalk) host config.

Checks HostConfiguration schema and optional KMS/Keychain secret metadata presence
(`current_version()` only — never decrypts values, never prints secrets, never dials
Tavily, Firecrawl, SearXNG, or DingTalk).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))


def check_config(
    config_path: Path,
    *,
    check_secrets: bool = False,
    dingtalk_secret_arns: tuple[str, ...] = (),
    kms_factory=None,
) -> dict:
    from pdos_next.agent.model_configuration.host import TenantRuntime
    from pdos_next.agent.model_configuration.host_vault import (
        HOST_VAULT_ENDPOINT,
        HOST_VAULT_REGION,
    )
    from pdos_next.agent.model_configuration.local_kms import (
        LOCAL_ENDPOINT,
        LOCAL_REGION,
        factory_for,
    )
    from pdos_next.errors import DomainError

    resolved = config_path.resolve()
    host = TenantRuntime(resolved, kms_factory=kms_factory or factory_for)
    try:
        cfg = host.configuration()
    except DomainError as exc:
        return {
            "ok": False,
            "config_path": str(resolved),
            "error": exc.message,
        }

    is_local_keychain = (cfg.kms.region, cfg.kms.endpoint) == (LOCAL_REGION, LOCAL_ENDPOINT)
    is_host_vault = (cfg.kms.region, cfg.kms.endpoint) == (HOST_VAULT_REGION, HOST_VAULT_ENDPOINT)
    kms_mode = (
        "local-keychain"
        if is_local_keychain
        else ("host-vault" if is_host_vault else "aliyun-kms")
    )
    kms = host.kms(cfg) if check_secrets else None

    def secret_status(arn: str) -> dict:
        if not check_secrets:
            return {"secret_arn": arn, "status": "unchecked"}
        try:
            version = kms.current_version(arn)
        except Exception:
            return {"secret_arn": arn, "status": "error"}
        return {
            "secret_arn": arn,
            "status": "present" if version else "missing",
            "has_version": bool(version),
        }

    research_report: dict = {"configured": cfg.research is not None}
    if cfg.research is not None:
        search_chain = []
        if cfg.research.tavily and cfg.research.tavily.enabled:
            search_chain.append(cfg.research.tavily.provider)
        if (
            cfg.research.firecrawl
            and cfg.research.firecrawl.enabled
            and cfg.research.firecrawl.use_for_search
        ):
            search_chain.append(cfg.research.firecrawl.provider)
        if cfg.research.search_endpoint and cfg.research.search_provider:
            search_chain.append(cfg.research.search_provider)
        read_chain = []
        if (
            cfg.research.firecrawl
            and cfg.research.firecrawl.enabled
            and cfg.research.firecrawl.use_for_read
        ):
            read_chain.append(cfg.research.firecrawl.provider)
        read_chain.append("public-web-direct")
        research_report.update(
            {
                "artifact_root": cfg.research.artifact_root,
                "artifact_root_exists": Path(cfg.research.artifact_root).is_dir(),
                "search_chain": search_chain,
                "read_chain": read_chain,
                "secrets": {
                    **(
                        {"tavily": secret_status(cfg.research.tavily.secret_arn)}
                        if cfg.research.tavily is not None
                        else {}
                    ),
                    **(
                        {"firecrawl": secret_status(cfg.research.firecrawl.secret_arn)}
                        if cfg.research.firecrawl is not None
                        else {}
                    ),
                },
            }
        )

    dingtalk_report: dict = {"configured": cfg.dingtalk is not None}
    if cfg.dingtalk is not None:
        dingtalk_report.update(
            {
                "public_base_url": cfg.dingtalk.public_base_url,
                "redirect_uri": cfg.dingtalk.redirect_uri,
                "timeout_seconds": cfg.dingtalk.timeout_seconds,
                "app_secrets": [secret_status(arn) for arn in dingtalk_secret_arns],
            }
        )

    missing_secrets = []
    for entry in research_report.get("secrets", {}).values():
        if entry["status"] in {"missing", "error"}:
            missing_secrets.append(entry["secret_arn"])
    for entry in dingtalk_report.get("app_secrets", []):
        if entry["status"] in {"missing", "error"}:
            missing_secrets.append(entry["secret_arn"])

    return {
        "ok": not missing_secrets,
        "config_path": str(resolved),
        "kms": {
            "region": cfg.kms.region,
            "endpoint": cfg.kms.endpoint,
            "mode": kms_mode,
        },
        "research": research_report,
        "dingtalk": dingtalk_report,
        "missing_secrets": missing_secrets,
    }


def print_keychain_instructions() -> str:
    entries = (
        ("1) Tavily API Key", "pdos-tavily-api-key", "TAVILY_KEY", "Tavily API Key"),
        ("2) Firecrawl API Key", "pdos-firecrawl-api-key", "FIRECRAWL_KEY", "Firecrawl API Key"),
        (
            "3) DingTalk Internal App Secret",
            "pdos-dingtalk-app-secret",
            "DINGTALK_SECRET",
            "DingTalk AppSecret",
        ),
    )
    lines = ["# macOS Keychain local secret entry (never stored in shell history):"]
    for title, service, var, prompt in entries:
        lines.extend(
            [
                f"# {title} (ARN: acs:kms:local:0:secret/{service})",
                f'read -rs "{var}?{prompt}: " && echo && \\',
                f"  security add-generic-password -U -a pdos-next-local "
                f'-s {service} -w "${var}" && \\',
                f"  security add-generic-password -U -a pdos-next-local "
                f'-s {service}.version -w "1" && \\',
                f"  unset {var}",
                "",
            ]
        )
    return "\n".join(lines).rstrip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate D62 (Tavily/Firecrawl/SearXNG) & D64 (DingTalk) host configuration."
    )
    parser.add_argument(
        "--config",
        default=os.environ.get("PDOS_TENANT_RUNTIME_CONFIG", ""),
        help="Absolute path to PDOS_TENANT_RUNTIME_CONFIG JSON file.",
    )
    parser.add_argument(
        "--check-secrets",
        action="store_true",
        help="Verify KMS/Keychain current_version() metadata without decrypting secret values.",
    )
    parser.add_argument(
        "--dingtalk-secret-arn",
        action="append",
        default=[],
        help="Optional DingTalk application secret_arn(s) to check metadata presence for.",
    )
    parser.add_argument(
        "--print-keychain-commands",
        action="store_true",
        help="Print safe macOS Keychain enrollment commands for local development.",
    )
    args = parser.parse_args(argv)
    if args.print_keychain_commands:
        print(print_keychain_instructions())
        if not args.config:
            return 0
    if not args.config:
        parser.error("Provide --config or set PDOS_TENANT_RUNTIME_CONFIG")
    report = check_config(
        Path(args.config),
        check_secrets=args.check_secrets,
        dingtalk_secret_arns=tuple(args.dingtalk_secret_arn),
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
