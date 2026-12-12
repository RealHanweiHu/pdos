"""W22 D948: owners accept P241's minted token but still reject any other payload change."""

from uuid import uuid4

from pydantic import BaseModel

from pdos_next.core.contracts import Command
from pdos_next.core.service import payload_matches_command


class _Payload(BaseModel):
    name: str
    confirmation_token: str | None = None
    approval_token: str | None = None


def _command(payload):
    return Command(
        command_id=uuid4(),
        idempotency_key="w22-d948-helper",
        operation="work.task.assign",
        category_id=uuid4(),
        expected_revision=1,
        payload=payload,
    )


def test_a_token_minted_in_the_same_transaction_is_ignored():
    command = _command({"name": "a"})
    assert payload_matches_command(command, _Payload(name="a", confirmation_token="t" * 32))
    assert payload_matches_command(command, _Payload(name="a", approval_token="t" * 32))


def test_a_received_token_must_still_match_and_other_fields_must_be_equal():
    sent = _command({"name": "a", "confirmation_token": "s" * 32})
    assert payload_matches_command(sent, _Payload(name="a", confirmation_token="s" * 32))
    assert not payload_matches_command(sent, _Payload(name="a", confirmation_token="x" * 32))
    assert not payload_matches_command(_command({"name": "a"}), _Payload(name="b"))


def test_an_owner_parser_is_used_for_both_sides():
    seen = []

    def parse(value):
        seen.append(value)
        return _Payload.model_validate(value if isinstance(value, dict) else value.model_dump())

    assert payload_matches_command(_command({"name": "a"}), _Payload(name="a"), parse)
    assert len(seen) == 2
