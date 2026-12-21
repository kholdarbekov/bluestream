"""The address/order kind vocabulary (spec 2026-12-15 §5.1 rule 5): the contract's tracking mode decides it."""

import pytest

from shared.customer_kind import COMMERCIAL_KINDS, GROCERY_STORE, PERSONAL, WORKPLACE, kind_for_tracking_mode
from shared.enums import CorporateContractTrackingMode, EntitySubtype


@pytest.mark.parametrize(
    "mode,kind",
    [
        (None, PERSONAL),
        (CorporateContractTrackingMode.UNITS, WORKPLACE),
        (CorporateContractTrackingMode.AMOUNT, GROCERY_STORE),
        ("units", WORKPLACE),
        ("amount", GROCERY_STORE),
    ],
)
def test_the_tracking_mode_names_the_kind(mode, kind):
    assert kind_for_tracking_mode(mode) == kind


def test_every_tracking_mode_has_a_business_kind():
    assert {kind_for_tracking_mode(mode) for mode in CorporateContractTrackingMode} == {WORKPLACE, GROCERY_STORE}
    assert COMMERCIAL_KINDS == ("personal", "workplace", "grocery_store")


def test_the_business_kinds_keep_the_words_the_clients_already_print():
    """Until Phase 7 drops `entity_subtype`, the clients label `workplace` / `grocery_store` from it."""
    assert (WORKPLACE, GROCERY_STORE) == (EntitySubtype.WORKPLACE.value, EntitySubtype.GROCERY_STORE.value)


def test_an_unknown_mode_is_refused():
    with pytest.raises(ValueError):
        kind_for_tracking_mode("bottles")
