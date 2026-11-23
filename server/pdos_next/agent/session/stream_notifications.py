"""Wake SSE readers on commit. Event sequence, content and access stay in PostgreSQL."""

import asyncio
import logging
from collections import defaultdict
from contextlib import contextmanager, suppress
from hashlib import sha256

import psycopg
from sqlalchemy import text

CHANNEL = "pdos_agent_run_events"
logger = logging.getLogger(__name__)


def _topic(run_id):
    return sha256(str(run_id).encode("ascii")).hexdigest()


def notify_insert(_mapper, connection, event):
    connection.execute(text("SELECT pg_notify(:channel, :topic)"),
                       {"channel": CHANNEL, "topic": _topic(event.run_id)})


class RunNotifications:
    """One LISTEN connection shared by the open streams on this API worker."""

    def __init__(self, engine):
        self.engine = engine
        self.waiters = defaultdict(set)
        self.listener = None

    @contextmanager
    def subscribe(self, run_id):
        topic, changed = _topic(run_id), asyncio.Event()
        self.waiters[topic].add(changed)
        if self.listener is None:
            self.listener = asyncio.create_task(self._listen())
        try:
            yield changed
        finally:
            self.waiters[topic].remove(changed)
            if not self.waiters[topic]:
                del self.waiters[topic]
            if not self.waiters:
                self.listener.cancel()
                self.listener = None

    async def _listen(self):
        args, kwargs = self.engine.dialect.create_connect_args(self.engine.url)
        retry_delay = 1
        while self.waiters:
            try:
                async with await psycopg.AsyncConnection.connect(
                    *args, **kwargs, autocommit=True,
                ) as connection:
                    await connection.execute(f"LISTEN {CHANNEL}")
                    retry_delay = 1
                    # Commits during initial connection or reconnection may have
                    # preceded LISTEN. Force a fresh cursor read for every subscriber.
                    for waiters in self.waiters.values():
                        for changed in waiters:
                            changed.set()
                    async for notice in connection.notifies():
                        for changed in self.waiters.get(notice.payload, ()):
                            changed.set()
            except (OSError, psycopg.Error) as error:
                # The SSE heartbeat still replays committed events while reconnecting.
                if retry_delay == 1:
                    logger.warning("Run event listener disconnected (%s)", type(error).__name__)
                await asyncio.sleep(retry_delay)
                retry_delay = min(30, 2 * retry_delay)


async def wait_for_change(changed, timeout):
    with suppress(TimeoutError):
        await asyncio.wait_for(changed.wait(), timeout)
