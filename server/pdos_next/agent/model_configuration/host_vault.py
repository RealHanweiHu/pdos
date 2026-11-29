"""Linux single-host encrypted credential vault behind the TenantRuntime KMS seam (P221).

Pilot deployments without an Alibaba Cloud KMS 3.0 instance can select
``kms.region = "host-vault"`` and ``kms.endpoint = "host-vault"``. Secrets are
encrypted at rest with AES-256-GCM (AAD bound to secret ARN and version) using a
separate host master key file. Metadata lookups (``current_version``) never read
the master key and never decrypt secret material, matching the ``AliyunKms``
contract. Secret values never enter ``tenant-runtime.json``, env vars, database
tables, logs, or Temporal workflow history.
"""

from __future__ import annotations

import base64
import fcntl
import json
import os
import re
import secrets
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from hmac import compare_digest
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

from pdos_next.errors import DomainError

HOST_VAULT_REGION = "host-vault"
HOST_VAULT_ENDPOINT = "host-vault"
_ARN_PREFIX = f"acs:kms:{HOST_VAULT_REGION}:0:secret/"
_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._/-]{1,160}$")
_DEFAULT_VAULT_DIR = "/etc/pdos/vault"
_DEFAULT_KEY_FILE = "/etc/pdos/vault-key/master.key"
_VAULT_FILENAME = "secrets.enc.json"
_LOCK_FILENAME = ".secrets.lock"


def _aad(arn: str, version: str) -> bytes:
    return f"pdos-host-vault/v1:{arn}:{version}".encode()


def _validate_name(name: str) -> str:
    if not isinstance(name, str) or not _NAME_PATTERN.fullmatch(name) or ".." in name:
        raise DomainError("SOURCE_UNAVAILABLE", "凭据名称格式不符。")
    return name


def init_master_key(key_file: Path, *, overwrite: bool = False) -> Path:
    """Create a 256-bit base64url master key file (mode 0600) in a 0700 directory."""
    key_file = Path(key_file)
    if key_file.exists() and not overwrite:
        return key_file
    key_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    key_file.parent.chmod(0o700)
    raw = secrets.token_bytes(32)
    encoded = base64.urlsafe_b64encode(raw).decode("ascii") + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".master-", dir=str(key_file.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, key_file)
        key_file.chmod(0o600)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return key_file


class HostVaultKms:
    """AES-256-GCM host-local vault implementing the same port as AliyunKms."""

    def __init__(
        self,
        region: str = HOST_VAULT_REGION,
        endpoint: str = HOST_VAULT_ENDPOINT,
        *,
        vault_dir: str | Path | None = None,
        key_file: str | Path | None = None,
    ):
        if (region, endpoint) != (HOST_VAULT_REGION, HOST_VAULT_ENDPOINT):
            raise ValueError("HostVaultKms requires the exact host-vault markers")
        self.region = region
        self.endpoint = endpoint
        self.vault_dir = Path(
            vault_dir
            if vault_dir is not None
            else os.environ.get("PDOS_HOST_VAULT_DIR", _DEFAULT_VAULT_DIR)
        )
        self.key_file = Path(
            key_file
            if key_file is not None
            else os.environ.get("PDOS_HOST_VAULT_KEY_FILE", _DEFAULT_KEY_FILE)
        )

    @property
    def vault_file(self) -> Path:
        return self.vault_dir / _VAULT_FILENAME

    def _service(self, arn: str) -> str:
        if not isinstance(arn, str) or not arn.startswith(_ARN_PREFIX):
            raise DomainError("SOURCE_UNAVAILABLE", "托管凭据引用格式不符。")
        return _validate_name(arn[len(_ARN_PREFIX) :])

    def _read_store(self) -> dict:
        if not self.vault_file.exists():
            return {"format_version": 1, "entries": {}}
        if self.vault_file.is_symlink():
            raise DomainError("SOURCE_UNAVAILABLE", "托管凭据库路径不受信任。")
        try:
            data = json.loads(self.vault_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("format_version") != 1:
                raise ValueError("invalid format")
            entries = data.get("entries")
            if not isinstance(entries, dict):
                raise ValueError("invalid entries")
            return data
        except Exception:
            raise DomainError("SOURCE_UNAVAILABLE", "托管凭据库暂不可读取。") from None

    def _write_store_atomic(self, data: dict) -> None:
        self.vault_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".vault-", dir=str(self.vault_dir))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.vault_file)
            self.vault_file.chmod(0o600)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    @contextmanager
    def _locked(self):
        self.vault_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock_path = self.vault_dir / _LOCK_FILENAME
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _load_master_key(self) -> bytes:
        try:
            if not self.key_file.is_file() or self.key_file.is_symlink():
                raise ValueError("missing or symlinked key file")
            raw = base64.urlsafe_b64decode(self.key_file.read_text(encoding="utf-8").strip())
            if len(raw) != 32:
                raise ValueError("master key must be 32 bytes")
            return raw
        except Exception:
            raise DomainError("SOURCE_UNAVAILABLE", "托管凭据主密钥暂不可读取。") from None

    def _encrypt_entry(self, arn: str, version: str, plaintext: str) -> dict:
        key = self._load_master_key()
        nonce = secrets.token_bytes(12)
        ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), _aad(arn, version))
        return {
            "version": version,
            "nonce_b64": base64.b64encode(nonce).decode("ascii"),
            "ciphertext_b64": base64.b64encode(ciphertext).decode("ascii"),
            "updated_at": datetime.now(UTC).isoformat(),
        }

    def _decrypt_entry(self, arn: str, version: str, entry: dict) -> SecretStr:
        key = self._load_master_key()
        try:
            if entry.get("version") != version:
                raise ValueError("version mismatch")
            nonce = base64.b64decode(entry["nonce_b64"], validate=True)
            ciphertext = base64.b64decode(entry["ciphertext_b64"], validate=True)
            plaintext = AESGCM(key).decrypt(nonce, ciphertext, _aad(arn, version)).decode("utf-8")
            if not plaintext:
                raise ValueError("empty secret")
            return SecretStr(plaintext)
        except Exception:
            raise DomainError("SOURCE_UNAVAILABLE", "租户凭据暂不可读取。") from None

    def current_version(self, arn: str) -> str | None:
        """Read only unencrypted version metadata; never touches the master key."""
        service = self._service(arn)
        store = self._read_store()
        entry = store["entries"].get(service)
        if not isinstance(entry, dict):
            return None
        version = entry.get("version")
        return version if isinstance(version, str) and version else None

    def value(self, arn: str, version: str) -> SecretStr:
        service = self._service(arn)
        store = self._read_store()
        entry = store["entries"].get(service)
        if not isinstance(entry, dict) or entry.get("version") != version:
            raise DomainError("SOURCE_UNAVAILABLE", "租户凭据暂不可读取。")
        return self._decrypt_entry(arn, version, entry)

    def create(self, name: str, version: str, credential: SecretStr) -> str:
        """Create a secret idempotently; reconcile same name+version+value, reject conflicts."""
        service = _validate_name(name)
        if not isinstance(version, str) or not version.strip():
            raise DomainError("SOURCE_UNAVAILABLE", "凭据保存结果尚未确认，请核对原请求。", 503)
        plaintext = credential.get_secret_value()
        if not plaintext:
            raise DomainError("SOURCE_UNAVAILABLE", "凭据保存结果尚未确认，请核对原请求。", 503)
        arn = _ARN_PREFIX + service
        try:
            with self._locked():
                store = self._read_store()
                existing = store["entries"].get(service)
                if existing is not None:
                    if existing.get("version") != version:
                        raise ValueError("KMS version changed")
                    decrypted = self._decrypt_entry(arn, version, existing)
                    if not compare_digest(decrypted.get_secret_value(), plaintext):
                        raise ValueError("Secret request changed")
                    return arn
                store["entries"][service] = self._encrypt_entry(arn, version, plaintext)
                self._write_store_atomic(store)
            if self.current_version(arn) != version:
                raise ValueError("KMS version changed")
            if not compare_digest(self.value(arn, version).get_secret_value(), plaintext):
                raise ValueError("Secret request changed")
            return arn
        except Exception:
            raise DomainError(
                "SOURCE_UNAVAILABLE", "凭据保存结果尚未确认，请核对原请求。", 503
            ) from None

    def upsert(self, name: str, version: str, credential: SecretStr) -> str:
        """Operator-only create/rotate for CLI enrollment (`pilot_compose_ops.py vault-set`)."""
        service = _validate_name(name)
        plaintext = credential.get_secret_value()
        if not version.strip() or not plaintext:
            raise DomainError("SOURCE_UNAVAILABLE", "凭据值与版本号不能为空。")
        arn = _ARN_PREFIX + service
        with self._locked():
            store = self._read_store()
            store["entries"][service] = self._encrypt_entry(arn, version, plaintext)
            self._write_store_atomic(store)
        return arn
