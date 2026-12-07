"""Personal current work DTO and query contracts without database execution."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Engine

from pdos_next.core.service import Context
from pdos_next.domain.my_work import project_work as projection
from pdos_next.domain.projects.work.models import WorkTaskVersion
from pdos_next.errors import DomainError

AT = datetime(2026, 10, 18, 9, tzinfo=UTC)


def head(ctx, queue="receive", ordinal=1, **changes):
    binding = {key: uuid4() for key in projection.BINDING}
    binding.update(tenant_id=ctx.tenant_id, visibility="category")
    stable, version = UUID(int=100 - ordinal), uuid4()
    state = {
        "receive": "assigned",
        "verify": "submitted",
        "tasks": "accepted",
    }[queue]
    assignee = uuid4() if queue == "verify" else ctx.requester_id
    recipient = ctx.requester_id if queue == "verify" else uuid4()
    row = {f"task_{key}": value for key, value in binding.items()}
    row.update(
        task_id=version,
        task_task_id=stable,
        task_revision=5,
        task_state=state,
        task_created_at=AT - timedelta(days=1),
        pointer_id=uuid4(),
        snapshot_task_id=str(stable),
        snapshot_revision="5",
        snapshot_state=state,
        task_title=f"实际任务 {ordinal}",
        assignee_id=str(assignee),
        assignee_name="可读执行人",
        recipient_id=str(recipient),
        recipient_name="可读接收人",
    )
    for key, value in {
        **binding,
        "task_id": stable,
        "version_id": version,
        "revision": 5,
        "state": state,
    }.items():
        row[f"pointer_{key}"] = value
    for prefix in ("category", "product", "project"):
        row.update(
            {
                f"{prefix}_id": binding[f"{prefix}_id"],
                f"{prefix}_name": f"实际{prefix}",
                f"{prefix}_tenant_id": ctx.tenant_id,
            }
        )
        if prefix in {"product", "project"}:
            row[f"{prefix}_category_id"] = binding["category_id"]
        if prefix == "project":
            for key in ("product_id", "owner_id", "visibility"):
                row[f"project_{key}"] = binding[key]
    row.update(changes)
    return row


@pytest.fixture(autouse=True)
def no_connection(monkeypatch):
    def deny(*_args, **_kwargs):
        raise AssertionError("Personal work pure checks must never connect")

    monkeypatch.setattr(Engine, "connect", deny)
    monkeypatch.setattr(Engine, "raw_connection", deny)


@pytest.fixture
def world():
    tenant, person = uuid4(), uuid4()
    state = NS(
        ctx=Context(tenant, person, person), at=AT, total=1, rows=[], anchor=None, queries=[]
    )
    state.rows = [head(state.ctx)]

    class Session:
        info = {"scope": (tenant, person, person, None), "read_snapshot": True}

        def check(self, query):
            assert query.is_select and query._for_update_arg is None
            state.queries.append(query)

        def scalar(self, query):
            self.check(query)
            if "transaction_timestamp" in str(query):
                return state.at
            assert "count(" in str(query)
            return state.total

        def execute(self, query):
            if "principals.name" in str(query):
                # D795/D796: people's names are read once per page in a separate query; answer
                # it from the names the synthetic rows carry, and keep it out of the page queries.
                assert query.is_select and query._for_update_arg is None
                names = {}
                for row in state.rows:
                    for key, value in row.items():
                        if key.endswith("_id") and row.get(key[:-3] + "_name") and value:
                            names[UUID(str(value))] = row[key[:-3] + "_name"]
                return NS(all=lambda: list(names.items()))
            self.check(query)
            return NS(
                mappings=lambda: NS(
                    first=lambda: deepcopy(state.anchor),
                    all=lambda: [dict(row, total_records=state.total) for row in state.rows],
                )
            )

    state.session = Session()
    return state


def read(world, queue="receive", **options):
    return projection.read(world.session, world.ctx, queue, **options)


def query_sql(query):
    return str(query.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def assert_invalid(world, queue="receive"):
    with pytest.raises(DomainError) as error:
        read(world, queue)
    assert error.value.reason == "INTEGRITY_MISMATCH"


def test_exact_dto_uses_stable_task_and_current_fact_refs(world):
    result, row = read(world), world.rows[0]
    assert result == {
        "version": "personal-project-work/v1",
        "principal_id": str(world.ctx.requester_id),
        "as_of": AT.isoformat(),
        "queue": "receive",
        "total_records": 1,
        "next_cursor": None,
        "items": [
            {
                "id": str(row["task_task_id"]),
                **{
                    prefix: {"id": str(row[f"{prefix}_id"]), "name": row[f"{prefix}_name"]}
                    for prefix in ("category", "product", "project")
                },
                "task": {
                    "id": str(row["task_task_id"]),
                    "version_id": str(row["task_id"]),
                    "revision": 5,
                    "state": "assigned",
                    "title": row["task_title"],
                    "due_at": None,
                },
                "assignee": {"id": row["assignee_id"], "name": row["assignee_name"]},
                "recipient": {"id": row["recipient_id"], "name": row["recipient_name"]},
                "recorded_at": row["task_created_at"].isoformat(),
            }
        ],
    }


@pytest.mark.parametrize("queue", ["receive", "verify", "tasks"])
def test_each_queue_has_its_actual_current_state_and_person_predicate(world, queue):
    world.rows = [head(world.ctx, queue)]
    result = read(world, queue)
    assert result["queue"] == queue and len(result["items"]) == 1
    records = projection._records(world.ctx, queue)
    sql = query_sql(records)
    assert str(world.ctx.requester_id) in sql
    assert "work_task_versions.state IN" in sql
    for state in projection.TASK_STATES[queue]:
        assert f"'{state}'" in sql


def test_tasks_excludes_assigned_and_verify_tracks_actual_recipient(world):
    world.rows = [head(world.ctx, "tasks", task_state="assigned", snapshot_state="assigned")]
    assert_invalid(world, "tasks")
    world.rows = [head(world.ctx, "verify", recipient_id=str(uuid4()))]
    assert_invalid(world, "verify")


def test_name_visibility_never_removes_actual_action_or_receiver(world):
    world.rows[0].update(assignee_name=None, recipient_name=None)
    item = read(world)["items"][0]
    assert item["assignee"] == {"id": str(world.ctx.requester_id), "name": None}
    assert item["recipient"] == {"id": world.rows[0]["recipient_id"], "name": None}


def test_cross_category_records_are_kept_in_same_personal_snapshot(world):
    world.rows = [head(world.ctx, ordinal=index) for index in (1, 2)]
    world.total = 2
    result = read(world)
    assert len({item["category"]["id"] for item in result["items"]}) == 2
    assert result["total_records"] == 2
    records = projection._records(world.ctx, "receive")
    assert all(value is not None for value in records.compile().params.values())


def test_page_lookahead_is_not_silently_truncated_and_count_is_whole_queue(world):
    world.rows = [head(world.ctx, ordinal=index) for index in (1, 2)]
    world.total = 6
    result = read(world, page_size=1)
    assert len(result["items"]) == 1 and result["total_records"] == 6
    assert result["next_cursor"] == str(world.rows[0]["task_task_id"])
    page = world.queries[-1]
    assert page._limit_clause.value == 2
    sql = query_sql(page)
    assert "count(*) OVER () AS total_records" in sql
    assert len(world.queries) == 2  # transaction timestamp and counted page
    assert "ORDER BY work_task_versions.created_at DESC, work_task_versions.task_id DESC" in sql


@pytest.mark.parametrize("queue", ["receive", "tasks"])
def test_cursor_rechecks_same_queue_current_visibility_and_exact_identity(world, queue):
    world.rows = [head(world.ctx, queue)]
    world.anchor = head(world.ctx, queue, ordinal=0)
    identity = world.anchor["task_task_id"]
    read(world, queue, cursor=str(identity))
    anchor = world.queries[1]
    assert identity in anchor.compile().params.values()
    assert anchor._limit_clause is None
    sql = query_sql(world.queries[-1])
    assert " < " in sql
    world.anchor = None
    with pytest.raises(DomainError) as error:
        read(world, queue, cursor=str(identity))
    assert error.value.status == 403


@pytest.mark.parametrize(
    "changes",
    [
        {"pointer_revision": 4},
        {"project_product_id": uuid4()},
        {"snapshot_revision": "4"},
        {"snapshot_task_id": str(uuid4())},
        {"snapshot_state": "proposed"},
        {"task_title": ""},
    ],
)
def test_broken_current_or_scope_metadata_fails_whole_page(world, changes):
    world.rows[0].update(changes)
    assert_invalid(world)


def test_promise_queues_are_gone(world):
    """D853: "commitments" and "received" are refused like any other unknown queue."""
    for queue in ("commitments", "received"):
        with pytest.raises(DomainError) as error:
            projection.read(world.session, world.ctx, queue)
        assert error.value.status == 422


def test_empty_queue_has_real_zero_without_losing_contract(world):
    world.rows, world.total = [], 0
    result = read(world)
    assert result["items"] == [] and result["total_records"] == 0 and result["next_cursor"] is None


@pytest.mark.parametrize("change", [{"category_id": uuid4()}, {"actor_id": uuid4()}])
def test_only_ordinary_personal_caller_can_read(world, change):
    with pytest.raises(DomainError):
        projection.read(world.session, replace(world.ctx, **change), "receive")
    assert not world.queries


def test_read_only_snapshot_is_required_and_inputs_are_closed(world):
    for queue, options in [
        ("nope", {}),
        ([], {}),
        ("receive", {"page_size": True}),
        ("receive", {"page_size": 0}),
        ("receive", {"page_size": 101}),
        ("receive", {"cursor": "not-uuid"}),
    ]:
        with pytest.raises(DomainError) as error:
            projection.read(world.session, world.ctx, queue, **options)
        assert error.value.status == 422
    world.session.info = {**world.session.info, "read_snapshot": False}
    with pytest.raises(DomainError):
        read(world)
    assert not world.queries


def test_projection_is_column_only_joins_current_exact_scope_and_never_loads_history_or_proof():
    person, tenant = uuid4(), uuid4()
    ctx = Context(tenant, person, person)
    for queue in projection.QUEUES:
        query = projection._records(ctx, queue)
        sql = query_sql(query)
        for forbidden in (
            "source_basis",
            "command",
            "sources",
            "outcomes",
            "submission",
            "content",
            "request_keys",
            "confirmations",
            "audit_entries",
            "outbox_events",
            "FOR UPDATE",
            "SET ROLE",
            "set_config",
        ):
            assert forbidden not in sql
        # Names are read in one batch after the page limit, never joined per row.
        assert "principals" not in sql
        for key in (*projection.BINDING, "task_id", "revision", "state"):
            assert f"work_task_versions.{key} = work_task_currents.{key}" in sql
        assert "work_task_versions.id = work_task_currents.version_id" in sql
        for value in query.selected_columns:
            original = getattr(value, "element", value)
            assert not original.compare(WorkTaskVersion.body)
        assert all(item["expr"] is not item["entity"] for item in query.column_descriptions)
