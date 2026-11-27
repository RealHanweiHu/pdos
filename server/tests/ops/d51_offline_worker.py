"""The unmodified production Worker with a 停 LLM tripwire (D51).

Every model provider entry point and every real httpx network transport records the
attempt in ``PDOS_D51_TRIPWIRE_FILE`` and raises, so a single model call or outbound
request anywhere in the Worker (graph nodes, domain Activities, their error paths)
becomes visible. Nothing else is replaced: tenant model configuration, Bootstrap,
Temporal, the delivery loop and maintenance discovery run as in production.
"""

import asyncio
import os
from pathlib import Path


def install():
    import httpx

    from pdos_next.providers.agent_client import AgentProviderClient
    from pdos_next.providers.client import ProviderClient

    record = Path(os.environ["PDOS_D51_TRIPWIRE_FILE"])

    def guard(name):
        def blocked(*_args, **_kwargs):
            with record.open("a") as handle:
                handle.write(name + "\n")
            raise RuntimeError(f"D51 停 LLM tripwire: {name}")

        return blocked

    async def blocked_async(*args, **kwargs):
        guard("httpx.AsyncHTTPTransport")(*args, **kwargs)

    ProviderClient.complete = guard("ProviderClient.complete")
    AgentProviderClient.turn = guard("AgentProviderClient.turn")
    httpx.HTTPTransport.handle_request = guard("httpx.HTTPTransport")
    httpx.AsyncHTTPTransport.handle_async_request = blocked_async


if __name__ == "__main__":
    install()
    from pdos_next.workflows.shutdown import exit_after
    from pdos_next.workflows.worker import main

    exit_after(asyncio.run(main()))
