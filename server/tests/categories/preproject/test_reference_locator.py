"""D843: a copied ``line:N`` locator is a reference line; other locators are refused."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from pdos_next.domain.categories.preproject.schemas import Reference


def ref(**fields):
    return {"type": "artifact", "id": str(uuid4()), "version": 1, **fields}


def test_a_line_locator_becomes_the_line_and_is_not_kept():
    parsed = Reference.model_validate(ref(locator="line:12", quote="额定电压 12V"))
    assert parsed.line == 12 and "locator" not in parsed.model_dump()
    assert Reference.model_validate(ref(locator="line:3", line=3)).line == 3


@pytest.mark.parametrize("fields", [
    {"locator": "page:4:line:18"}, {"locator": "line:0"}, {"locator": "line:3", "line": 4},
    {"locator": 12},
])
def test_any_other_locator_says_how_a_reference_is_located(fields):
    with pytest.raises(ValidationError) as error:
        Reference.model_validate(ref(**fields))
    assert "line" in str(error.value) and "quote" in str(error.value)


def test_repeated_spec_compare_subjects_and_parameters_are_kept_once_in_order():
    """D844: duplicates compare nothing new and no longer fail the call."""
    from pdos_next.domain.categories.preproject.spec_compare import SpecCompareInput

    a, b, p = uuid4(), uuid4(), uuid4()
    parsed = SpecCompareInput.model_validate({
        "subjects": [{"type": "proposal", "id": str(a)}, {"type": "product", "id": str(b)},
                     {"type": "proposal", "id": str(a)}],
        "parameter_ids": [str(p), str(p)],
    })
    assert [(item.type, item.id) for item in parsed.subjects] == [("proposal", a), ("product", b)]
    assert parsed.parameter_ids == [p]
