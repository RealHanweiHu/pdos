"""W19: request id, Server-Timing with SQL time and count, slow-request log. SQLite only."""

import json
import logging
import re

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from pdos_next.ops.metrics import register_metrics
from pdos_next.ops.request_context import current_request_id


def _app():
    app = FastAPI()
    register_metrics(app, None)
    engine = create_engine("sqlite://")
    seen = {}

    @app.get("/items/{item_id}")
    def item(item_id: str):
        with engine.connect() as connection:
            for _ in range(3):
                connection.execute(text("SELECT 1"))
        seen["request_id"] = current_request_id()
        return {"ok": True}

    return app, seen


def test_request_id_is_kept_or_made_and_echoed():
    app, seen = _app()
    client = TestClient(app)
    kept = client.get("/items/a", headers={"X-Request-ID": "page-action-0001"})
    assert kept.headers["x-request-id"] == "page-action-0001" == seen["request_id"]
    made = client.get("/items/a", headers={"X-Request-ID": "bad id"})
    assert re.fullmatch(r"[0-9a-f]{32}", made.headers["x-request-id"])
    assert made.headers["x-request-id"] == seen["request_id"]


def test_server_timing_counts_this_requests_sql_only():
    app, _ = _app()
    response = TestClient(app).get("/items/a")
    timing = response.headers["server-timing"]
    assert re.fullmatch(r'app;dur=\d+\.\d, db;dur=\d+\.\d;desc="3 queries"', timing), timing


def test_slow_request_logs_route_template_not_path_values(monkeypatch, caplog):
    monkeypatch.setenv("PDOS_SLOW_REQUEST_MS", "0")
    app, _ = _app()
    with caplog.at_level(logging.WARNING, logger="pdos_next.requests"):
        TestClient(app).get("/items/private-value", headers={"X-Request-ID": "page-action-0002"})
    record, = [r for r in caplog.records if r.name == "pdos_next.requests"]
    payload = json.loads(record.getMessage().removeprefix("slow_request "))
    assert payload["route"] == "/items/{item_id}" and payload["request_id"] == "page-action-0002"
    assert payload["db_queries"] == 3 and payload["status"] == 200
    assert payload["slowest_sql"] == "SELECT 1" and payload["slowest_sql_ms"] >= 0
    assert "private-value" not in record.getMessage()
