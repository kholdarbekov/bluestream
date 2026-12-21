"""The address payload every address endpoint answers: `UserAddress.to_dict()` plus the address's commercial kind
(spec 2026-12-15 §5.4; ruling R6: never inside `to_dict()`, which order and subscription payloads embed)."""

from typing import TYPE_CHECKING, Optional, Sequence

from shared.customer_kind import PERSONAL

if TYPE_CHECKING:
    from business_app.models.user import UserAddress
    from business_app.services.purchase_context_service import PurchaseContext


def address_kind_fields(context: Optional["PurchaseContext"]) -> dict:
    """The two published keys from a PurchaseContext. None (a row no resolver has seen) is a personal address."""
    if context is None:
        return {"commercial_kind": PERSONAL, "business_name": None}
    return {"commercial_kind": context.kind, "business_name": context.business_name}


def address_payloads(user_id: int, addresses: Sequence["UserAddress"]) -> list[dict]:
    """`user_id`'s `addresses` as the endpoints answer them, in order: one `resolve_many` for the lot."""
    addresses = list(addresses)
    if not addresses:
        return []
    from business_app.services.purchase_context_service import PurchaseContextService  # services import this module

    contexts = PurchaseContextService.resolve_many(int(user_id), [address.id for address in addresses])
    return [{**address.to_dict(), **address_kind_fields(contexts[address.id])} for address in addresses]
