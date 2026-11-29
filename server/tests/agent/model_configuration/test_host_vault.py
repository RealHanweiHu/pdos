"""HostVaultKms contract tests (P221): AES-256-GCM, AAD binding, zero-decrypt metadata."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import SecretStr

from pdos_next.agent.model_configuration.host import KmsLocation
from pdos_next.agent.model_configuration.host_vault import (
    HOST_VAULT_ENDPOINT,
    HOST_VAULT_REGION,
    HostVaultKms,
    init_master_key,
)
from pdos_next.agent.model_configuration.local_kms import factory_for
from pdos_next.errors import DomainError


def _make_vault(tmp_path: Path) -> tuple[HostVaultKms, Path, Path]:
    vault_dir = tmp_path / "vault"
    key_file = tmp_path / "vault-key" / "master.key"
    init_master_key(key_file)
    kms = HostVaultKms(
        HOST_VAULT_REGION, HOST_VAULT_ENDPOINT, vault_dir=vault_dir, key_file=key_file
    )
    return kms, vault_dir, key_file


def test_host_vault_location_and_factory():
    loc = KmsLocation(region=HOST_VAULT_REGION, endpoint=HOST_VAULT_ENDPOINT)
    assert loc.region == "host-vault"
    assert isinstance(factory_for(HOST_VAULT_REGION, HOST_VAULT_ENDPOINT), HostVaultKms)


def test_current_version_never_reads_master_key_or_decrypts(tmp_path: Path):
    kms, _, key_file = _make_vault(tmp_path)
    arn = kms.create("pdos-minimax-key", "v1", SecretStr("sk-secret-value"))
    assert arn == "acs:kms:host-vault:0:secret/pdos-minimax-key"

    # Remove the master key completely: metadata lookup must STILL succeed without decrypting!
    key_file.unlink()
    assert kms.current_version(arn) == "v1"

    # Decryption must fail cleanly when master key is absent.
    with pytest.raises(DomainError):
        kms.value(arn, "v1")


def test_create_idempotent_reconcile_and_conflict_rejection(tmp_path: Path):
    kms, vault_dir, _ = _make_vault(tmp_path)
    arn = kms.create("pdos-tavily-key", "v1", SecretStr("tvly-real-secret"))

    # Plaintext must NEVER appear in the encrypted vault file.
    raw_file = (vault_dir / "secrets.enc.json").read_text(encoding="utf-8")
    assert "tvly-real-secret" not in raw_file

    # Same name + same version + same value reconciles idempotently.
    assert kms.create("pdos-tavily-key", "v1", SecretStr("tvly-real-secret")) == arn
    assert kms.value(arn, "v1").get_secret_value() == "tvly-real-secret"

    # Same name + different value or version is rejected.
    with pytest.raises(DomainError):
        kms.create("pdos-tavily-key", "v1", SecretStr("tvly-other-secret"))
    with pytest.raises(DomainError):
        kms.create("pdos-tavily-key", "v2", SecretStr("tvly-real-secret"))

    # Wrong version lookup fails.
    with pytest.raises(DomainError):
        kms.value(arn, "v2")


def test_aad_blocks_ciphertext_swapping_between_secrets(tmp_path: Path):
    kms, vault_dir, _ = _make_vault(tmp_path)
    arn_a = kms.create("secret-a", "v1", SecretStr("value-a"))
    arn_b = kms.create("secret-b", "v1", SecretStr("value-b"))

    data = json.loads((vault_dir / "secrets.enc.json").read_text(encoding="utf-8"))
    # Swap ciphertext of secret-a into secret-b (same version v1)
    data["entries"]["secret-b"]["nonce_b64"] = data["entries"]["secret-a"]["nonce_b64"]
    data["entries"]["secret-b"]["ciphertext_b64"] = data["entries"]["secret-a"]["ciphertext_b64"]
    (vault_dir / "secrets.enc.json").write_text(json.dumps(data), encoding="utf-8")

    assert kms.value(arn_a, "v1").get_secret_value() == "value-a"
    with pytest.raises(DomainError):
        kms.value(arn_b, "v1")


def test_upsert_rotates_version_and_value(tmp_path: Path):
    kms, _, _ = _make_vault(tmp_path)
    arn = kms.upsert("pdos-dingtalk-secret", "1", SecretStr("old-secret"))
    assert kms.current_version(arn) == "1"
    assert kms.value(arn, "1").get_secret_value() == "old-secret"

    kms.upsert("pdos-dingtalk-secret", "2", SecretStr("new-secret"))
    assert kms.current_version(arn) == "2"
    assert kms.value(arn, "2").get_secret_value() == "new-secret"
    with pytest.raises(DomainError):
        kms.value(arn, "1")
