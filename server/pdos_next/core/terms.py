"""Shared user-facing terminology loader backed by contracts/terms.json (P274)."""

import json
from functools import lru_cache
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
TERMS_PATH = _REPO_ROOT / "contracts" / "terms.json"


@lru_cache(maxsize=1)
def load_terms() -> dict:
    return json.loads(TERMS_PATH.read_text(encoding="utf-8"))


def term_table(name: str) -> dict[str, str]:
    return dict(load_terms()["tables"][name])


def label_of(table_name: str, value: object, fallback: str = "其他") -> str:
    if not isinstance(value, str):
        return fallback
    return load_terms()["tables"].get(table_name, {}).get(value, fallback)


def audience_text(value: object, fallback: str = "按授权范围") -> str:
    return label_of("audience", value, fallback)


def run_status_text(value: object, fallback: str = "状态待核对") -> str:
    return label_of("run_status", value, fallback)


def source_status_text(value: object, fallback: str = "已失效") -> str:
    return label_of("source_status", value, fallback)


def forbidden_terms() -> dict[str, str]:
    return dict(load_terms()["forbidden_terms"])


def search_terms() -> tuple[str, ...]:
    return tuple(load_terms()["search_terms"])
