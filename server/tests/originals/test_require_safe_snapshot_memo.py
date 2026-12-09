"""D902: in a read-only snapshot an original's safety check runs once per scope."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.errors import DomainError
from pdos_next.originals import security


class _Session:
    def __init__(self, read_snapshot):
        self.info = {"read_snapshot": read_snapshot} if read_snapshot else {}
        self._transaction = object()

    def get_transaction(self):
        return self._transaction


def _ctx(category_id=None):
    return SimpleNamespace(
        tenant_id=uuid4(), actor_id=uuid4(), requester_id=uuid4(), category_id=category_id
    )


def _counting(monkeypatch, outcome):
    calls = []

    def check(_s, ctx, original, *, lock):
        calls.append((ctx, original.id, lock))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(security, "_require_safe", check)
    return calls


def test_snapshot_checks_each_original_once_per_scope(monkeypatch):
    calls = _counting(monkeypatch, (3, "request"))
    s, ctx = _Session(True), _ctx()
    first, second = SimpleNamespace(id=uuid4(), product_id=uuid4()), None
    second = SimpleNamespace(id=uuid4(), product_id=first.product_id)
    for _ in range(4):
        assert security.require_safe(s, ctx, first, lock=False) == (3, "request")
    security.require_safe(s, ctx, second, lock=False)
    other_scope = SimpleNamespace(**{**vars(ctx), "category_id": uuid4()})
    security.require_safe(s, other_scope, first, lock=False)
    assert len(calls) == 3


def test_a_refusal_is_kept_and_raised_again(monkeypatch):
    calls = _counting(
        monkeypatch, DomainError("ORIGINAL_SECURITY_BLOCKED", "原件尚无当前有效的安全扫描。", 409)
    )
    s, ctx, original = _Session(True), _ctx(), SimpleNamespace(id=uuid4(), product_id=uuid4())
    for _ in range(3):
        with pytest.raises(DomainError) as refused:
            security.require_safe(s, ctx, original, lock=False)
        assert refused.value.reason == "ORIGINAL_SECURITY_BLOCKED"
    assert len(calls) == 1


@pytest.mark.parametrize("read_snapshot, lock", [(False, False), (True, True), (False, True)])
def test_writers_and_ordinary_transactions_always_check(monkeypatch, read_snapshot, lock):
    calls = _counting(monkeypatch, (1, None))
    s, ctx, original = _Session(read_snapshot), _ctx(), SimpleNamespace(id=uuid4(), product_id=None)
    for _ in range(3):
        security.require_safe(s, ctx, original, lock=lock)
    assert [call[2] for call in calls] == [lock] * 3
