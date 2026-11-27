"""Offline tests for tools/check_integrations_config.py (D62 / D64)."""

import json
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import check_integrations_config as validator  # noqa: E402


class StubKms:
    def __init__(self, versions: dict[str, str | None]):
        self.versions = versions
        self.value_calls = 0

    def current_version(self, arn: str):
        return self.versions.get(arn)

    def value(self, _arn: str, _version: str):
        self.value_calls += 1
        raise AssertionError("Metadata check must never decrypt secret values")


def test_example_host_configuration_validates_cleanly():
    report = validator.check_config(ROOT / "config" / "tenant-runtime.example.json")
    assert report["ok"] is True
    assert report["research"]["configured"] is True
    assert report["research"]["search_chain"] == ["tavily", "searxng"]
    assert report["research"]["read_chain"] == ["firecrawl", "public-web-direct"]
    assert report["dingtalk"]["configured"] is True
    assert report["dingtalk"]["public_base_url"] == "https://pdos.example.com"


def test_secret_metadata_check_never_decrypts_and_reports_missing_arns(tmp_path):
    tavily_arn = "acs:kms:local:0:secret/pdos-tavily-api-key"
    firecrawl_arn = "acs:kms:local:0:secret/pdos-firecrawl-api-key"
    dingtalk_arn = "acs:kms:local:0:secret/pdos-dingtalk-app-secret"
    cfg = {
        "format_version": 1,
        "kms": {"region": "local", "endpoint": "local-keychain"},
        "secrets": [],
        "models": [],
        "research": {
            "artifact_root": str(tmp_path / "research"),
            "search_endpoint": "http://127.0.0.1:8888/search",
            "search_provider": "searxng",
            "tavily": {"provider": "tavily", "secret_arn": tavily_arn},
            "firecrawl": {"provider": "firecrawl", "secret_arn": firecrawl_arn},
        },
        "dingtalk": {
            "public_base_url": "https://pdos.example.com",
            "redirect_uri": "https://pdos.example.com/?area=settings&dingtalk_callback=1",
        },
    }
    path = tmp_path / "host.json"
    path.write_text(json.dumps(cfg))

    stub = StubKms({tavily_arn: "1", firecrawl_arn: None, dingtalk_arn: "1"})
    report = validator.check_config(
        path,
        check_secrets=True,
        dingtalk_secret_arns=(dingtalk_arn,),
        kms_factory=lambda _r, _e: stub,
    )
    assert stub.value_calls == 0
    assert report["ok"] is False
    assert report["kms"]["mode"] == "local-keychain"
    assert report["missing_secrets"] == [firecrawl_arn]
    assert report["research"]["secrets"]["tavily"]["status"] == "present"
    assert report["research"]["secrets"]["firecrawl"]["status"] == "missing"
    assert report["dingtalk"]["app_secrets"][0]["status"] == "present"

    stub_ok = StubKms({tavily_arn: "1", firecrawl_arn: "1", dingtalk_arn: "1"})
    report_ok = validator.check_config(
        path,
        check_secrets=True,
        dingtalk_secret_arns=(dingtalk_arn,),
        kms_factory=lambda _r, _e: stub_ok,
    )
    assert report_ok["ok"] is True
    assert report_ok["missing_secrets"] == []


def test_keychain_instructions_use_silent_read_without_plaintext_secrets():
    text = validator.print_keychain_instructions()
    assert "read -rs" in text
    assert "pdos-tavily-api-key" in text
    assert "pdos-firecrawl-api-key" in text
    assert "pdos-dingtalk-app-secret" in text
    assert "unset TAVILY_KEY" in text
    assert "unset FIRECRAWL_KEY" in text
    assert "unset DINGTALK_SECRET" in text
    assert str(uuid4()) not in text
