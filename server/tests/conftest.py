import os
import secrets
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pdos_next.api import create_app
from pdos_next.core.database import engine_for
from pdos_next.core.models import Category, Grant, LoginSession, Principal, Product, now
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import Context, digest

# iCloud sync conflicts leave numbered copies such as "test_x 2.py" or "kernel 2/".
# They are never real tests (D28).
collect_ignore_glob = ["* [0-9].py", "* [0-9][0-9].py", "* [0-9]", "* [0-9][0-9]"]


def _use_postgres_temporal():
    """D51/D212: opt-in, run every local Temporal test on the self-hosted PostgreSQL server.

    With PDOS_TEST_TEMPORAL_PG=1, ``WorkflowEnvironment.start_local`` connects to this
    worktree's marked ``tools/workflow_environment.py`` instance (temporalio/auto-setup on
    its own PG16 persistence and visibility databases) instead of the SQLite dev server.
    The identity of the container, port and database marker is verified first. Each
    test still uses its own task queue, so tests sharing the server stay independent.
    """
    import sys
    from pathlib import Path

    from temporalio.client import Client
    from temporalio.testing import WorkflowEnvironment

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    from workflow_environment import read_verified

    value = read_verified()
    if not value.get("server_container") or value.get("storage_mode"):
        raise RuntimeError("PDOS_TEST_TEMPORAL_PG requires the PostgreSQL-backed Temporal")
    address = f"127.0.0.1:{value['server_port']}"
    os.environ.setdefault("PDOS_TEMPORAL_ADDRESS", address)
    os.environ.setdefault("PDOS_TEMPORAL_NAMESPACE", "pdos-next")

    async def start_local(**kwargs):
        client = await Client.connect(
            address,
            namespace="pdos-next",
            data_converter=kwargs.get(
                "data_converter", Client.connect.__kwdefaults__["data_converter"]
            ),
            interceptors=kwargs.get("interceptors", []),
            plugins=kwargs.get("plugins", []),
        )
        return WorkflowEnvironment.from_client(client)

    WorkflowEnvironment.start_local = staticmethod(start_local)


if os.environ.get("PDOS_TEST_TEMPORAL_PG") == "1":
    _use_postgres_temporal()


LLM_TRIPWIRE_CALLS = []


def _install_llm_tripwire():
    """D51 停 LLM: opt-in, any model provider call or real outbound HTTP fails the test.

    Provider entry points (the plain and agent provider clients) and the real httpx
    network transports raise instead of running; ``httpx.MockTransport`` and the ASGI
    test transport are untouched. Every attempt is recorded and reported at the end.
    """
    import httpx

    from pdos_next.providers.agent_client import AgentProviderClient
    from pdos_next.providers.client import ProviderClient

    def guard(name):
        def blocked(*_args, **_kwargs):
            LLM_TRIPWIRE_CALLS.append(name)
            raise AssertionError(f"D51 停 LLM tripwire: {name} must not run")

        return blocked

    ProviderClient.complete = guard("ProviderClient.complete")
    AgentProviderClient.turn = guard("AgentProviderClient.turn")
    httpx.HTTPTransport.handle_request = guard("httpx.HTTPTransport")

    async def blocked_async(*_args, **_kwargs):
        LLM_TRIPWIRE_CALLS.append("httpx.AsyncHTTPTransport")
        raise AssertionError("D51 停 LLM tripwire: real async HTTP must not run")

    httpx.AsyncHTTPTransport.handle_async_request = blocked_async


if os.environ.get("PDOS_TEST_LLM_TRIPWIRE") == "1":
    _install_llm_tripwire()


def pytest_terminal_summary(terminalreporter):
    if os.environ.get("PDOS_TEST_LLM_TRIPWIRE") == "1":
        terminalreporter.write_line(
            f"D51 停 LLM tripwire: {len(LLM_TRIPWIRE_CALLS)} blocked provider/network calls"
            + (f" {sorted(set(LLM_TRIPWIRE_CALLS))}" if LLM_TRIPWIRE_CALLS else "")
        )


class IsolatedFixture(SimpleNamespace):
    def __repr__(self):
        return "<isolated synthetic test scope>"


@pytest.fixture(scope="session")
def engines():
    admin = engine_for(os.environ["TEST_DATABASE_URL"])
    verify_test_target(admin)
    app = engine_for(os.environ["DATABASE_URL"])
    verify_test_target(app)
    auth = engine_for(os.environ["AUTH_DATABASE_URL"])
    dispatch = engine_for(os.environ["DISPATCH_DATABASE_URL"])
    verify_test_target(dispatch)
    app._pdos_dispatch_engine = dispatch
    yield admin, app, auth
    for engine in (admin, app, auth, dispatch):
        engine.dispose()


@pytest.fixture
def setup(engines, request, tmp_path):
    from pdos_next.agent.session.models import TenantPilotAdmission

    parameters = getattr(request, "param", None)
    if parameters is not None:
        assert parameters == {"test_authorization_hours": 4}
    test_window = timedelta(hours=4) if parameters is not None else None
    test_deadline = now() + test_window if test_window else None
    membership_window = test_window or timedelta(hours=1)
    admin, app, auth = engines
    tenant, human, peer, agent, other_tenant, other_human = (uuid4() for _ in range(6))
    category, product = uuid4(), uuid4()
    tokens = {p: secrets.token_urlsafe(32) for p in [human, peer, other_human]}
    with Session(admin) as s, s.begin():
        s.add_all(
            [
                Principal(id=human, tenant_id=tenant, name="Synthetic owner", kind="human"),
                Principal(id=peer, tenant_id=tenant, name="Synthetic peer", kind="human"),
                Principal(id=agent, tenant_id=tenant, name="Synthetic agent", kind="agent"),
                Principal(
                    id=other_human, tenant_id=other_tenant, name="Other tenant", kind="human"
                ),
            ]
        )
        s.flush()
        s.add(TenantPilotAdmission(
            tenant_id=tenant, active=True, approval_reference="isolated synthetic test only",
        ))
        s.add(
            Category(
                id=category,
                tenant_id=tenant,
                name="汽车充气泵",
                purpose="隔离合成品类",
                owner_id=human,
            )
        )
        s.flush()
        s.add(
            Product(
                id=product,
                tenant_id=tenant,
                category_id=category,
                name="Synthetic product",
                purpose="Isolated command verification",
                owner_id=human,
            )
        )
        s.flush()
        s.add_all(
            [
                Grant(
                    tenant_id=tenant,
                    category_id=category,
                    principal_id=p,
                    can_write=True,
                    expires_at=now() + membership_window,
                )
                for p in [human, peer, agent]
            ]
        )
        s.add_all(
            [
                LoginSession(
                    tenant_id=other_tenant if p == other_human else tenant,
                    principal_id=p,
                    token_hash=digest(token),
                    expires_at=now() + membership_window,
                )
                for p, token in tokens.items()
            ]
        )
    client = TestClient(create_app(app, auth))
    yield IsolatedFixture(
        tmp_path=tmp_path,
        test_authorization_window=test_window,
        test_authorization_until=test_deadline,
        admin=admin,
        engine=app,
        auth=auth,
        dispatch=app._pdos_dispatch_engine,
        tenant=tenant,
        human=human,
        peer=peer,
        agent=agent,
        category=category,
        product=product,
        other_human=other_human,
        other_tenant=other_tenant,
        tokens=tokens,
        client=client,
        headers={"Authorization": f"Bearer {tokens[human]}"},
        ctx=Context(tenant, human, human, category_id=category),
    )
    client.close()
