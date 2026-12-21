"""PurchaseContext: THE answer for a delivery being placed or a placed order (spec 2026-12-15 §5.1, §5.3).

The kind comes from the contract bound to the ADDRESS (owner = address owner, no person gate). The person contributes
only the phone (may order) and the cluster's admin COD flag. Every rule is read from its one existing function.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, Optional, Tuple

from business_app import db
from business_app.models.corporate import CorporateContract
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.services.corporate_contract_service import CorporateContractService
from shared.customer_kind import GROCERY_STORE, WORKPLACE, kind_for_tracking_mode

COD_CAPPED = "capped"
COD_EXEMPT = "exempt"
COD_EXEMPT_ADMIN_FLAG = "admin_flag"
COD_EXEMPT_SHOP_CONTRACT = "shop_contract"
REFUSAL_PHONE_REQUIRED = "phone_required"


@dataclass(frozen=True)
class PurchaseContext:
    kind: str  # one of COMMERCIAL_KINDS
    business_name: Optional[str]  # contract.legal_name
    contract: Optional[CorporateContract]
    may_order: bool
    refusal_code: Optional[str]  # REFUSAL_PHONE_REQUIRED or None
    bank_transfer_offered: bool
    cod_policy: str  # COD_CAPPED | COD_EXEMPT ("the cap applies", not "the cap is reached")
    cod_exempt_reason: Optional[str]  # COD_EXEMPT_ADMIN_FLAG | COD_EXEMPT_SHOP_CONTRACT | None
    tier_discount_allowed: bool
    loyalty_earns: bool


class PurchaseContextService:
    """THE answer for a delivery being placed (`for_delivery`, `resolve_many`) or a placed order (`for_order`).
    Plain reads only: it never writes, flushes or locks. Phase 2: read by the shadow and the parity script only."""

    @staticmethod
    def for_delivery(user_id: int, address_id: Optional[int], at: Optional[datetime] = None) -> PurchaseContext:
        from business_app.services.order_service import OrderService

        user, address = OrderService().get_user_and_address_for_order(user_id, address_id)  # R10
        contract = None
        if address is not None:  # no address: a personal context (R9)
            contract = CorporateContractService().contracts_at_addresses(user.id, [address.id], at).get(address.id)
        return PurchaseContextService._context(user, contract, live_contract=contract)

    @staticmethod
    def for_order(order: Order) -> PurchaseContext:
        snapshot = CorporateContractService.order_snapshot_contract(order)
        live = CorporateContractService.contract_for_order(order)  # spec §5.1 rule 7: new business needs it live
        return PurchaseContextService._context(order.user, snapshot, live_contract=live)

    @staticmethod
    def resolve_many(
        user_id: int, address_ids: Iterable[int], at: Optional[datetime] = None
    ) -> Dict[int, PurchaseContext]:
        from business_app.services.order_service import OrderService

        wanted = list(dict.fromkeys(int(a) for a in address_ids))
        if not wanted:
            return {}
        orders = OrderService()
        user, _ = orders.get_user_and_address_for_order(user_id, None)
        owned = {
            row[0]
            for row in db.session.query(UserAddress.id).filter(
                UserAddress.user_id == user.id, UserAddress.id.in_(wanted)
            )
        }
        foreign = [a for a in wanted if a not in owned]
        if foreign:
            orders.get_user_and_address_for_order(user.id, foreign[0])  # raises INVALID_DELIVERY_ADDRESS (R10)
        contracts = CorporateContractService().contracts_at_addresses(user.id, wanted, at)
        person = PurchaseContextService._person(user)  # once, whatever the number of addresses
        return {
            a: PurchaseContextService._context(user, contracts.get(a), live_contract=contracts.get(a), person=person)
            for a in wanted
        }

    @staticmethod
    def _person(user) -> Tuple[bool, bool]:
        """What the person contributes: (phone missing, cluster admin-flagged COD exempt)."""
        from business_app.services.cash_collection_service import CashCollectionService
        from business_app.services.order_service import OrderService

        return OrderService.missing_phone(user), CashCollectionService().cluster_has_cod_exempt_member(user.id)

    @staticmethod
    def _context(
        user,
        contract: Optional[CorporateContract],
        *,
        live_contract: Optional[CorporateContract],
        person: Optional[Tuple[bool, bool]] = None,
    ) -> PurchaseContext:
        """The one builder: `contract` gives kind, name, COD and rewards; `live_contract` gives Bank Transfer."""
        from business_app.services.loyalty_service import LoyaltyService

        phone_missing, admin_cod_exempt = person if person is not None else PurchaseContextService._person(user)
        kind = kind_for_tracking_mode(contract.tracking_mode if contract is not None else None)
        rewards = LoyaltyService.order_rewards_eligible(contract)
        if admin_cod_exempt:
            cod_policy, cod_exempt_reason = COD_EXEMPT, COD_EXEMPT_ADMIN_FLAG
        elif kind == GROCERY_STORE:
            cod_policy, cod_exempt_reason = COD_EXEMPT, COD_EXEMPT_SHOP_CONTRACT
        else:
            cod_policy, cod_exempt_reason = COD_CAPPED, None
        return PurchaseContext(
            kind=kind,
            business_name=contract.legal_name if contract is not None else None,
            contract=contract,
            may_order=not phone_missing,
            refusal_code=REFUSAL_PHONE_REQUIRED if phone_missing else None,
            bank_transfer_offered=(
                live_contract is not None and kind_for_tracking_mode(live_contract.tracking_mode) == WORKPLACE
            ),
            cod_policy=cod_policy,
            cod_exempt_reason=cod_exempt_reason,
            tier_discount_allowed=rewards,
            loyalty_earns=rewards,
        )
