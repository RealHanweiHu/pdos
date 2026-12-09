"""D902: a request that finds no free database connection is told "busy" quickly."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import TimeoutError as PoolTimeout

from pdos_next.core.database import engine_for
from pdos_next.core.public_api import install

URL = "postgresql+psycopg://offline@127.0.0.1:1/pdos_pool_settings"


def test_pool_wait_is_bounded_and_configurable(monkeypatch):
    monkeypatch.delenv("PDOS_DB_POOL_TIMEOUT", raising=False)
    engine = engine_for(URL)
    try:
        assert engine.pool.timeout() == 5
    finally:
        engine.dispose()
    monkeypatch.setenv("PDOS_DB_POOL_TIMEOUT", "0.2")
    engine = engine_for(URL)
    try:
        assert engine.pool.timeout() == 1  # never below one second
    finally:
        engine.dispose()


def test_pool_timeout_answers_busy_not_internal_error():
    app = FastAPI()
    install(app)

    @app.get("/synthetic-busy")
    def busy():
        raise PoolTimeout("QueuePool limit of size 12 overflow 18 reached")

    client = TestClient(app, raise_server_exceptions=False)
    try:
        response = client.get("/synthetic-busy")
        assert response.status_code == 503
        assert response.headers["retry-after"] == "2"
        assert response.json() == {
            "code": "SOURCE_UNAVAILABLE",
            "message": "系统繁忙，请稍后重试。",
            "detail": {"reason": "DATABASE_BUSY"},
        }
        assert "QueuePool" not in response.text
    finally:
        client.close()
