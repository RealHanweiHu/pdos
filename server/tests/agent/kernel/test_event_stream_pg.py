import asyncio
import json
from contextlib import suppress
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg

from pdos_next.agent.session import api as run_api
from pdos_next.agent.session import stream_notifications
from pdos_next.agent.session.run_store import KernelStore
from tests.agent.kernel.test_api import client


def test_start_binds_daily_profile_after_resolving_business_context(setup):
    api, _ = client(setup)
    path = f"/v1/categories/{setup.category}/agent-runs"
    store = KernelStore(setup.engine)
    short = "麻烦把下面这句话译为英语：样品已经发出，周五会到。"
    for goal, context, daily in (
        (short, {}, True),
        (short, {"product_id": str(setup.product)}, False),
        ("用一句话解释 PP-2026-031 的原因。", {}, False),
    ):
        result = api.post(path, json={"goal": goal, "idempotency_key": str(uuid4()), **context})
        assert result.status_code == 202, result.text
        scope = store.scope(tenant_id=setup.tenant, requester_id=setup.human,
                            writer_id=setup.agent, category_id=setup.category,
                            run_id=UUID(result.json()["run_id"]))
        assert scope.daily_reply is daily


def test_listener_recovers_and_wakes_only_the_committed_run(engines, monkeypatch):
    engine = engines[1]
    hub = stream_notifications.RunNotifications(engine)
    connect = psycopg.AsyncConnection.connect
    attempts = 0

    async def reconnect(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise psycopg.OperationalError("synthetic disconnect")
        return await connect(*args, **kwargs)

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", reconnect)
    rolled_back, committed = (SimpleNamespace(run_id=uuid4()) for _ in range(2))

    async def exercise():
        with hub.subscribe(rolled_back.run_id) as first, hub.subscribe(committed.run_id) as second:
            await asyncio.gather(first.wait(), second.wait())
            assert attempts == 2
            first.clear()
            second.clear()
            with engine.connect() as connection:
                stream_notifications.notify_insert(None, connection, rolled_back)
                connection.rollback()
                stream_notifications.notify_insert(None, connection, committed)
                connection.commit()
            await second.wait()
            assert not first.is_set()
            listener = hub.listener
        with suppress(asyncio.CancelledError):
            await listener
        assert not hub.waiters

    asyncio.run(asyncio.wait_for(exercise(), 6))


def test_committed_chunks_wake_streams_replay_from_cursor_and_stop_on_cancel(setup, monkeypatch):
    # Disable timer-based catch-up: every frame after the initial replay must
    # arrive from a commit notification, even with two browsers on the same run.
    async def notification_only(changed, timeout):
        await changed.wait()

    monkeypatch.setattr(run_api, "wait_for_change", notification_only)
    api, _ = client(setup)
    path = f"/v1/categories/{setup.category}/agent-runs"
    created = api.post(path, json={"goal": "你好", "idempotency_key": str(uuid4())})
    assert created.status_code == 202
    run_id = UUID(created.json()["run_id"])
    path += f"/{run_id}"
    store = KernelStore(setup.engine)
    scope = store.scope(tenant_id=setup.tenant, requester_id=setup.human,
                        writer_id=setup.agent, category_id=setup.category, run_id=run_id)
    assert scope.daily_reply

    async def exercise():
        stream_path = path + "/stream"

        def subscribe(after, frames):
            async def receive():
                await asyncio.Future()

            async def send(message):
                if message["type"] == "http.response.start":
                    assert message["status"] == 200
                if message["type"] == "http.response.body":
                    body = message.get("body", b"").decode()
                    if body and not body.startswith(":"):
                        await frames.put(body)

            return asyncio.create_task(api.app({
                "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                "http_version": "1.1", "method": "GET", "scheme": "http", "path": stream_path,
                "raw_path": stream_path.encode(), "query_string": f"after={after}".encode(),
                "root_path": "", "headers": [], "client": ("127.0.0.1", 1), "server": ("test", 80),
            }, receive, send))

        async def expect_text(frames, text):
            frame = await frames.get()
            assert json.loads(frame.split("data: ", 1)[1]) == {
                "type": "daily_text_delta", "text": text,
            }
            return int(frame.splitlines()[0].removeprefix("id: "))

        first, second = asyncio.Queue(), asyncio.Queue()
        readers = [subscribe(1, first), subscribe(1, second)]
        try:
            for frames in (first, second):
                assert (await frames.get()).startswith("event: ready")
            store.emit(scope, {"type": "daily_text_delta", "text": "你"})
            cursor = await expect_text(first, "你")
            assert await expect_text(second, "你") == cursor
            readers[1].cancel()
            with suppress(asyncio.CancelledError):
                await readers[1]
            store.emit(scope, {"type": "daily_text_delta", "text": "好"})
            readers[1] = subscribe(cursor, second)
            assert (await second.get()).startswith("event: ready")
            assert await expect_text(first, "好") == await expect_text(second, "好") == cursor + 1

            cancelled = await asyncio.to_thread(api.post, path + "/cancel")
            assert cancelled.json()["status"] == "cancelled"
            for frames in (first, second):
                assert (await frames.get()).startswith("event: unavailable")
            await asyncio.gather(*readers)
        finally:
            for reader in readers:
                reader.cancel()
            await asyncio.gather(*readers, return_exceptions=True)

    try:
        asyncio.run(asyncio.wait_for(exercise(), 10))
        events = api.get(path + "/events").json()["items"]
        assert all(item["event"]["type"] != "daily_text_delta" for item in events)
        replay = api.get(path + "/stream")
        assert "event: unavailable" in replay.text and "event: ready" not in replay.text
    finally:
        api.close()
