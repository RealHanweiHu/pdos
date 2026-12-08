"""D720: a draft write that can neither be written directly nor offered as a card is refused
with a reason, instead of returning a candidate with nothing to confirm."""

import pytest

from pdos_next.agent.domain_bindings import generic_candidates, private_drafts
from pdos_next.agent.domain_bindings.command_bindings import _refuse_unconfirmable_draft
from pdos_next.errors import DomainError


def test_link_without_direct_write_or_card_is_refused_with_its_reason():
    assert "evidence.link.create" in private_drafts.RULES
    assert "evidence.link.create" not in generic_candidates.OPERATIONS
    with pytest.raises(DomainError) as failure:
        _refuse_unconfirmable_draft("evidence.link.create")
    assert failure.value.code == "QUALIFICATION_REQUIRED"
    assert failure.value.detail["reason_key"] == "draft_fallback_unavailable"


def test_operations_with_a_card_or_outside_the_draft_list_are_left_alone():
    _refuse_unconfirmable_draft("work.task.start")  # has a one-click candidate
    _refuse_unconfirmable_draft("build.create")  # not a qualification-free draft
