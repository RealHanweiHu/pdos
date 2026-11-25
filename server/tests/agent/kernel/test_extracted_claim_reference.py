"""P175: a reference-only claim is filled by a 小Pai run, never accepted as is. No DB."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

import pdos_next.core.models  # noqa: F401  # Load ORM models in the app's import order.
from pdos_next.agent.domain_bindings import claim_candidate
from pdos_next.domain.categories.preproject.evidence_schemas import ClaimRecord
from pdos_next.errors import DomainError


def test_an_unfilled_row_reference_never_reaches_the_domain_write():
    payload = ClaimRecord.model_validate(
        {"extraction_ref": {"call_id": str(uuid4()), "row_index": 0}}
    )
    command = SimpleNamespace(expected_revision=3)
    with pytest.raises(DomainError) as error:
        claim_candidate.prepared(object(), object(), command, SimpleNamespace(revision=3), payload)
    assert error.value.code == "VALIDATION_FAILED"
    assert error.value.detail["reason"] == "extraction_ref_unresolved"
