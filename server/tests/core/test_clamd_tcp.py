"""Unit tests for ClamdTcpTransport fail-closed scanning (P248)."""

import asyncio
import hashlib
import struct
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from pdos_next.evidence_security.types import (
    ScanBinding,
    ScanLimits,
    ScanPolicy,
    ScanRequest,
    ScanStatus,
    SecurityFailure,
)
from pdos_next.originals.object_storage.types import ObjectRef
from pdos_next.security_runtime.clamd_tcp import ClamdTcpTransport


async def _start_mock_clamd(version_reply: bytes, scan_fn):
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            cmd = bytearray()
            while True:
                b = await reader.read(1)
                if not b or b == b"\x00":
                    break
                cmd.extend(b)
            if bytes(cmd) == b"zVERSION":
                writer.write(version_reply)
                await writer.drain()
            elif bytes(cmd) == b"zINSTREAM":
                data = bytearray()
                while True:
                    hdr = await reader.readexactly(4)
                    (size,) = struct.unpack("!I", hdr)
                    if size == 0:
                        break
                    data.extend(await reader.readexactly(size))
                writer.write(scan_fn(bytes(data)))
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port


def _request(config, content: bytes, *, active: bool = True, sha_override: str | None = None):
    obj_id = uuid4()
    digest = sha_override or hashlib.sha256(content).hexdigest()
    ref = ObjectRef(
        id=obj_id,
        version=1,
        content_sha256=digest,
        size_bytes=len(content),
        media_type="text/plain",
        server_storage_key=f"originals/{obj_id.hex}/v1/{digest}",
    )
    binding = ScanBinding(
        object_ref=ref,
        tenant_id=uuid4(),
        product_id=uuid4(),
        requester_id=uuid4(),
        original_revision=1,
        access_revision="rev-1",
        audience_revision="aud-1",
        source_active=active,
        category_id=uuid4(),
    )
    return ScanRequest(
        request_id=uuid4(),
        binding=binding,
        scanner=config.scanner,
        policy=config.policy,
        requested_at=datetime.now(UTC),
    )


def test_clamd_tcp_clean_infected_mismatch_and_fail_closed():
    async def run():
        version = b"ClamAV 1.4.2/27500/Thu Dec  3 00:00:00 2026\x00"
        eicar = b"EICAR-TEST-PAYLOAD"
        server, port = await _start_mock_clamd(
            version,
            lambda payload: (
                b"stream: Win.Test.EICAR_HDB-1 FOUND\x00"
                if eicar in payload
                else b"stream: OK\x00"
            ),
        )
        try:
            transport = ClamdTcpTransport("127.0.0.1", port)
            policy = ScanPolicy(
                version="pdos-clamd-tcp-file-policy-v1",
                limits=ScanLimits(timeout_seconds=10),
            )
            config = await transport.observe_configuration(policy)
            assert config.scanner.scanner == "clamd-tcp"
            assert config.scanner.engine_version == "1.4.2"
            assert config.scanner.rules_version.startswith("27500/")

            clean_bytes = b"hello pdos bom spec"
            reply_clean = await transport.inspect(_request(config, clean_bytes), clean_bytes)
            assert reply_clean.status == ScanStatus.CLEAN
            assert reply_clean.error_code is None

            reply_bad = await transport.inspect(_request(config, eicar), eicar)
            assert reply_bad.status == ScanStatus.INFECTED
            assert reply_bad.error_code == "MALWARE_DETECTED"

            # Tampered hash fails closed without hitting clamd.
            bad_hash = _request(config, clean_bytes, sha_override="0" * 64)
            reply_mismatch = await transport.inspect(bad_hash, clean_bytes)
            assert reply_mismatch.status == ScanStatus.UNKNOWN
            assert reply_mismatch.error_code == "SCAN_INPUT_MISMATCH"
        finally:
            server.close()
            await server.wait_closed()

        # Once daemon stops, inspect fails closed as UNAVAILABLE.
        down_reply = await transport.inspect(_request(config, clean_bytes), clean_bytes)
        assert down_reply.status == ScanStatus.UNAVAILABLE
        assert down_reply.error_code == "SCANNER_UNAVAILABLE"

        # Fresh transport against unreachable port cannot observe identity.
        fresh = ClamdTcpTransport("127.0.0.1", port)
        with pytest.raises(SecurityFailure):
            await fresh.observe_configuration(policy)

    asyncio.run(run())


def test_clamd_tcp_malformed_reply_never_becomes_clean():
    async def run():
        version = b"ClamAV 1.4.2/27500/Thu Dec  3 00:00:00 2026\x00"
        server, port = await _start_mock_clamd(
            version, lambda _: b"stream: INSTREAM size limit\x00"
        )
        try:
            transport = ClamdTcpTransport("127.0.0.1", port)
            policy = ScanPolicy(
                version="pdos-clamd-tcp-file-policy-v1",
                limits=ScanLimits(timeout_seconds=10),
            )
            config = await transport.observe_configuration(policy)
            payload = b"some bytes"
            reply = await transport.inspect(_request(config, payload), payload)
            assert reply.status == ScanStatus.UNKNOWN
            assert reply.error_code == "SCANNER_ERROR"
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(run())
