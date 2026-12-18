"""s0_0984 finds the promised_start check in either deparsed form, and nothing else.

Found by the 12-17 pdos-live cutover: the production check, built before the reset chain
settled its literal form, deparses its varchar casts per element. The rehearsal on a restore
of the production backup then reached s0_1030.
"""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

PATH = Path(__file__).parents[2] / "migrations/versions/s0_0984_retire_test_start_promise.py"


def load():
    spec = importlib.util.spec_from_file_location("s0_0984", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bind(rows):
    return SimpleNamespace(execute=lambda _sql: SimpleNamespace(all=lambda: rows))


@pytest.mark.parametrize("form", ["PINNED", "LEGACY"])
def test_either_deparsed_form_is_the_one_check(monkeypatch, form):
    module = load()
    monkeypatch.setattr(module.op, "get_bind", lambda: bind([("c11", getattr(module, form))]),
                        raising=False)
    assert module._named(lambda d: d in (module.PINNED, module.LEGACY)) == "c11"


def test_a_different_or_second_check_still_fails_loudly(monkeypatch):
    module = load()
    other = module.PINNED.replace("'object'", "'array'")
    for rows in ([("c11", other)], [("c11", module.PINNED), ("c12", module.LEGACY)]):
        monkeypatch.setattr(module.op, "get_bind", lambda rows=rows: bind(rows), raising=False)
        with pytest.raises(RuntimeError):
            module._named(lambda d: d in (module.PINNED, module.LEGACY))
