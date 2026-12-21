"""THE vocabulary of a commercial kind. The binding decides it; it is never stored (spec 2026-12-15 §5.1 rules 5-6)."""

from shared.enums import CorporateContractTrackingMode

PERSONAL = "personal"
WORKPLACE = "workplace"
GROCERY_STORE = "grocery_store"
COMMERCIAL_KINDS = (PERSONAL, WORKPLACE, GROCERY_STORE)

_KIND_BY_TRACKING_MODE = {
    CorporateContractTrackingMode.UNITS.value: WORKPLACE,
    CorporateContractTrackingMode.AMOUNT.value: GROCERY_STORE,
}


def kind_for_tracking_mode(tracking_mode) -> str:
    """The kind of a purchase under a contract in `tracking_mode` (the enum or its `.value`); None, no contract, is
    PERSONAL. Anything else raises ValueError."""
    if tracking_mode is None:
        return PERSONAL
    kind = _KIND_BY_TRACKING_MODE.get(getattr(tracking_mode, "value", tracking_mode))
    if kind is None:
        raise ValueError(f"unknown tracking mode {tracking_mode!r}")
    return kind
