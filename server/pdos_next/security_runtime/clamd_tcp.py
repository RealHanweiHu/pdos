"""Fail-closed ClamAV TCP (clamd zVERSION/zINSTREAM) scanner transport (P248)."""

import asyncio
import hashlib
import re
import struct

from pdos_next.evidence_security.types import (
    ScanConfiguration,
    ScannerIdentity,
    ScannerReply,
    ScanPolicy,
    ScanRequest,
    ScanStatus,
    SecurityFailure,
)

_VERSION = re.compile(r"ClamAV ([0-9]+\.[0-9]+\.[0-9]+)/([0-9]+)/([^\r\n]{1,80})\s*\Z")
_CHUNK_BYTES = 65_536
_MAX_REPLY_BYTES = 4_096


async def _read_nul_reply(reader: asyncio.StreamReader) -> bytes:
    buf = bytearray()
    while len(buf) < _MAX_REPLY_BYTES:
        chunk = await reader.read(_MAX_REPLY_BYTES - len(buf))
        if not chunk:
            break
        nul = chunk.find(b"\x00")
        if nul >= 0:
            buf.extend(chunk[:nul])
            return bytes(buf)
        buf.extend(chunk)
    return bytes(buf)


class ClamdTcpTransport:
    """Internal network ClamAV daemon transport; never mounts Docker socket, fails closed."""

    def __init__(self, host: str = "clamav", port: int = 3310):
        self.host = host
        self.port = int(port)
        self._identity: ScannerIdentity | None = None

    async def _query_identity(self, timeout_seconds: float) -> ScannerIdentity:
        writer = None
        try:
            async with asyncio.timeout(min(timeout_seconds, 10.0)):
                reader, writer = await asyncio.open_connection(self.host, self.port)
                writer.write(b"zVERSION\x00")
                await writer.drain()
                raw = await _read_nul_reply(reader)
        except (OSError, TimeoutError) as exc:
            raise SecurityFailure("SCANNER_IDENTITY_UNAVAILABLE") from exc
        finally:
            if writer is not None:
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    pass
        try:
            text = raw.decode("ascii", "strict").strip()
        except UnicodeError as exc:
            raise SecurityFailure("SCANNER_IDENTITY_UNAVAILABLE") from exc
        match = _VERSION.fullmatch(text)
        if match is None:
            raise SecurityFailure("SCANNER_IDENTITY_UNAVAILABLE")
        return ScannerIdentity(
            scanner="clamd-tcp",
            engine_version=match[1],
            rules_version=match[2] + "/" + match[3],
        )

    async def observe_configuration(self, policy: ScanPolicy) -> ScanConfiguration:
        if not isinstance(policy, ScanPolicy):
            raise ValueError("A server-owned typed scan policy is required")
        identity = await self._query_identity(policy.limits.timeout_seconds)
        self._identity = identity
        return ScanConfiguration(identity, policy)

    async def inspect(self, request: ScanRequest, content: bytes) -> ScannerReply:
        if not isinstance(request, ScanRequest):
            raise ValueError("A server-bound scan request is required")
        ref = request.binding.object_ref
        writer = None
        try:
            async with asyncio.timeout(request.policy.limits.timeout_seconds):
                identity = await self._query_identity(request.policy.limits.timeout_seconds)
                self._identity = identity
                if request.scanner != identity:
                    return ScannerReply(
                        request.request_id,
                        ref,
                        identity,
                        ScanStatus.UNKNOWN,
                        "SCANNER_IDENTITY_MISMATCH",
                    )
                if (
                    not isinstance(content, bytes)
                    or not content
                    or len(content) != ref.size_bytes
                    or len(content) > request.policy.limits.max_input_bytes
                    or hashlib.sha256(content).hexdigest() != ref.content_sha256
                    or request.binding.source_active is not True
                ):
                    return ScannerReply(
                        request.request_id,
                        ref,
                        identity,
                        ScanStatus.UNKNOWN,
                        "SCAN_INPUT_MISMATCH",
                    )
                reader, writer = await asyncio.open_connection(self.host, self.port)
                writer.write(b"zINSTREAM\x00")
                view = memoryview(content)
                for offset in range(0, len(content), _CHUNK_BYTES):
                    chunk = view[offset : offset + _CHUNK_BYTES]
                    writer.write(struct.pack("!I", len(chunk)))
                    writer.write(chunk)
                writer.write(b"\x00\x00\x00\x00")
                await writer.drain()
                raw = await _read_nul_reply(reader)
        except TimeoutError:
            if self._identity is None:
                raise SecurityFailure("SCANNER_IDENTITY_UNAVAILABLE") from None
            return ScannerReply(
                request.request_id, ref, self._identity, ScanStatus.TIMEOUT, "SCANNER_TIMEOUT"
            )
        except (OSError, SecurityFailure) as exc:
            if self._identity is None:
                raise SecurityFailure("SCANNER_IDENTITY_UNAVAILABLE") from exc
            return ScannerReply(
                request.request_id,
                ref,
                self._identity,
                ScanStatus.UNAVAILABLE,
                "SCANNER_UNAVAILABLE",
            )
        finally:
            if writer is not None:
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    pass
        try:
            reply = raw.decode("utf-8", "replace").strip()
        except Exception:
            reply = ""
        if reply == "stream: OK":
            status, code = ScanStatus.CLEAN, None
        elif reply.startswith("stream: ") and reply.endswith(" FOUND"):
            status, code = ScanStatus.INFECTED, "MALWARE_DETECTED"
        else:
            status, code = ScanStatus.UNKNOWN, "SCANNER_ERROR"
        return ScannerReply(request.request_id, ref, identity, status, code)
