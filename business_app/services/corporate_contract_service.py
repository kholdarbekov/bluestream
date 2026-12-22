"""Corporate contract and prepayment accounting workflows."""

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from sqlalchemy import and_, exists, func, or_
from sqlalchemy.orm import joinedload

from business_app import db
from business_app.models.corporate import (
    CorporateContract,
    CorporateContractAddress,
    CorporateContractProductPrice,
    CorporateContractStatus,
    CorporatePrepaymentAccount,
    CorporatePrepaymentBalance,
    CorporatePrepaymentEventType,
    CorporatePrepaymentLedger,
    product_volume,
)
from business_app.models.order import Order, OrderItem
from business_app.models.payment import CashCollectionEvent
from business_app.models.product import Product
from business_app.models.sales import Outlet
from business_app.models.subscription import Subscription
from business_app.models.user import User, UserAddress
from business_app.services import customer_kind_shadow
from business_app.services.cash_collection_service import ORDER_CANCEL_CREDIT_FLOW
from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity
from shared.enums import PaymentMethod, SubscriptionStatus, UserType
from business_app.utils.exceptions import NotFoundError, ValidationError
from business_app.utils.translations import get_translation
from business_app.utils.user_types import has_legacy_staff_type
from shared.contract_legal import LEGAL_NAME_MAX_LENGTH, LegalEditProblem, check_legal_edit, resolve_contract_legal
from shared.customer_kind import kind_for_tracking_mode
from shared.enums import CorporateContractTrackingMode
from shared.payment_methods import canonical_rail


logger = logging.getLogger(__name__)

PRICING_SOURCE_FALLBACK = "fallback"

# The subscription statuses that count as a customer's "Bank Transfer subscriptions" (O10): the addresses window and
# the end preview both read them through `CorporateContractService.bank_transfer_subscriptions`.
BANK_TRANSFER_SUBSCRIPTION_STATUSES = (SubscriptionStatus.ACTIVE, SubscriptionStatus.PAUSED, SubscriptionStatus.TRIAL)

# Which price column a payment method reads, and the pricing_source it reports. A method that is
# not listed (click, card, payme) and "no method chosen yet" (None) pay the catalogue: owner rulings
# D2 and D5, spec docs/superpowers/specs/2026-10-09-corporate-contract-dual-pricing-design.md §4.1.
_CONTRACT_PRICE_BY_METHOD = {
    PaymentMethod.BUSINESS_ACCOUNT: ("business_account_unit_price", "contract_business_account"),
    PaymentMethod.CASH: ("cash_unit_price", "contract_cash"),
}


def contract_price_for_method(
    price_row: Optional[CorporateContractProductPrice],
    payment_method: Union[str, PaymentMethod, None],
    fallback_price: Decimal,
) -> Tuple[Decimal, str]:
    """THE rule: what one covered unit costs on one payment method.

    business_account pays the bank-transfer price, cash pays the cash price. An empty price, any
    other method and "not chosen yet" (None) pay ``fallback_price``, the caller's live catalogue
    price. Returns ``(unit_price, pricing_source)``. Import it; never re-type the table.

    ``canonical_rail`` hands anything it does not recognise back unchanged, a raw JSON list or dict
    included; only a real ``PaymentMethod`` is looked up, so no input can raise here.
    """
    rail = canonical_rail(payment_method)
    column_and_source = None
    if price_row is not None and isinstance(rail, PaymentMethod):
        column_and_source = _CONTRACT_PRICE_BY_METHOD.get(rail)
    if column_and_source is not None:
        value = getattr(price_row, column_and_source[0])
        if value is not None:
            return Decimal(str(value)), column_and_source[1]
    return Decimal(str(fallback_price)), PRICING_SOURCE_FALLBACK


# `entry_metadata["kind"]` of the ADJUSTMENT a prepayment return posts on a money contract, and of its undo.
PAYOUT_MIRROR_KIND = "prepayment_payout"
PAYOUT_MIRROR_REVERSAL_KIND = "prepayment_payout_reversal"


@dataclass(frozen=True)
class MirrorPlan:
    """What a prepayment return posts on grocery money (AMOUNT-mode) contracts, and what blocks it.

    ``postings`` maps contract id → the amount to post (+, outstanding up: the contract credit shrinks by
    the money handed back). ``blocking_reasons`` are ``"<code>: <text>"`` strings that join the return's own.
    """

    postings: Dict[int, Decimal]
    blocking_reasons: List[str]


@dataclass(frozen=True)
class ReserveFate:
    """What became of one RESERVE row: THE rule every consume / release / reverse / top-up / re-reserve reads.

    A reserve ends exactly one way: CONSUMEd on delivery (``consume:reserve:<id>``), RELEASEd by a cancel or a
    pre-delivery edit (``release:reserve:<id>``), or reversed by a payment-method move off business_account
    (``reverse:reserve:<id>``). A reserve closed without a consume holds no units: it is never consumed, released
    again or funded, and its order item gets a fresh reserve when it is reserved again.
    """

    consume: Optional[CorporatePrepaymentLedger]
    release: Optional[CorporatePrepaymentLedger]
    reversal: Optional[CorporatePrepaymentLedger]

    @property
    def is_dead(self) -> bool:
        return self.consume is None and (self.release is not None or self.reversal is not None)

    @property
    def is_open(self) -> bool:
        return self.consume is None and self.release is None and self.reversal is None


class CorporateContractService:
    """Service for corporate contract pricing and prepayment ledgers."""

    LEGAL_ENTITY_TYPE = UserType.ENTITY.value
    TRUE_VALUES = {"1", "true", "yes", "on"}
    FALSE_VALUES = {"0", "false", "no", "off"}

    # Legal data an admin edits on the Contracts page (R4): a key present means set, absent means keep.
    LEGAL_FIELDS = ("legal_name", "legal_form", "tax_id")
    # What a contract save's audit row carries (R9): values for these fields; the name-only ones are listed in
    # `changed_fields` without values (names, notes, bank details and tax IDs never reach the audit log).
    AUDIT_VALUE_FIELDS = (
        "status",
        "is_active",
        "is_loyalty_points_eligible",
        "allows_debt",
        "currency",
        "start_date",
        "end_date",
        "legal_form",
    )
    AUDIT_NAME_ONLY_FIELDS = ("name", "notes", "bank_details", "legal_name", "tax_id")
    # English defaults of the translated refusals (byte-identical to the seed's `en`).
    REFUSAL_COPY: Dict[str, str] = {
        "api.corporate.error.contract_contact_locked": (
            "A contract's customer can't be changed. End this contract and create a new one for the other customer."
        ),
        "api.corporate.error.contract_number_locked": "A contract's number can't be changed.",
        "api.corporate.error.legal_name_required": "Enter the legal name.",
        "api.corporate.error.legal_name_too_long": "The legal name is too long: at most {max} characters.",
        "api.corporate.error.legal_form_unknown": "Choose a legal form from the list.",
        "api.corporate.error.tax_id_nonconforming": (
            "This tax ID does not fit the legal form: 9 digits for an LLC, private enterprise or JSC; 9 or 14 for a "
            "sole trader; 9 to 14 otherwise."
        ),
        "api.admin.error.user_type_live_contracts": (
            'This customer still has live contracts: {contract_numbers}. End them first (untick "Contract is active" '
            "or terminate them), then change the type."
        ),
        "api.admin.error.user_type_contracts": (
            "This customer has contracts that are not terminated: {contract_numbers}. Terminate them first, then "
            "change the business type."
        ),
        "api.admin.error.user_subtype_contract_mode": (
            "Contracts {contract_numbers} don't fit this business type. Units contracts belong to a workplace, money "
            "contracts to a grocery store."
        ),
    }

    def _is_legal_entity_user(self, user: Optional[User]) -> bool:
        return bool(user and user.is_entity_user)

    @staticmethod
    def _translate(key: str, default: str, **kwargs) -> str:
        translated = get_translation(key, **kwargs)
        if translated == key:
            try:
                return default.format(**kwargs)
            except (KeyError, ValueError):
                return default
        return translated

    @classmethod
    def _normalize_bool(cls, value: Any, *, default: Optional[bool] = None) -> bool:
        if value is None:
            if default is None:
                raise ValidationError("Boolean value is required")
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in cls.TRUE_VALUES:
                return True
            if normalized in cls.FALSE_VALUES:
                return False
        if isinstance(value, (int, float)):
            return bool(value)
        raise ValidationError("Invalid boolean value")

    def validate_business_account_order(
        self,
        user: User,
        order_items: List[Dict[str, Any]],
        *,
        contract: Optional[CorporateContract],
    ) -> None:
        """Ensure business-account settlement is only used for eligible corporate orders.

        `contract` is the contract covering the delivery: `contract_for_delivery` for an order being placed,
        `contract_for_order` for a placed one. None (a personal address) refuses with
        BUSINESS_ACCOUNT_ADDRESS_NOT_COVERED; every line must be covered by THAT contract."""
        if not user or not user.is_entity_user:
            raise ValidationError(
                self._translate(
                    "api.orders.error.business_account_entity_only",
                    "Business Account payment is only available for entity customers.",
                )
            )

        # Grocery stores never use prepaid business-account settlement;
        # they pay cash/card on or after delivery and track money debt.
        if user.is_grocery_store:
            raise ValidationError(
                self._translate(
                    "api.orders.error.business_account_grocery_disallowed",
                    "Business Account payment is not available for grocery store accounts.",
                )
            )

        # Positive check. `is_entity_user and not is_grocery_store` also admits a
        # legacy entity whose entity_subtype is still NULL — a user that
        # create_order rejects anyway, at its entity_subtype-required guard.
        # Requiring workplace explicitly keeps this validator and the offer gate
        # resolvable from one predicate.
        if not user.is_workplace_entity:
            raise ValidationError(
                self._translate(
                    "api.orders.error.business_account_workplace_only",
                    "Business Account payment is only available for workplace accounts.",
                )
            )

        if contract is None:
            raise ValidationError(
                self._translate(
                    "api.orders.error.business_account_address_not_covered",
                    "Bank Transfer is available for deliveries to your company's contract address.",
                ),
                error_code="BUSINESS_ACCOUNT_ADDRESS_NOT_COVERED",
            )

        if not order_items:
            raise ValidationError(
                self._translate(
                    "api.orders.error.business_account_contract_required",
                    "Business Account payment requires active corporate contract coverage for the order items.",
                )
            )

        effective_at = self._normalize_effective_at()
        contracts = {contract.id: contract}
        validation_errors = self._collect_business_account_contract_errors(
            order_items=order_items,
            contracts=contracts,
            effective_at=effective_at,
        )
        if validation_errors:
            raise ValidationError(
                self._translate(
                    "api.orders.error.business_account_contract_required",
                    "Business Account payment requires every order item to be covered by an active corporate contract.",
                ),
                validation_errors=validation_errors,
            )

        shortage_errors = self._collect_business_account_balance_shortages(
            order_items=order_items,
            contracts=contracts,
        )
        if shortage_errors:
            raise ValidationError(
                self._translate(
                    "api.orders.error.business_account_insufficient_prepayment",
                    "Corporate prepayment balance is insufficient for one or more order items.",
                ),
                validation_errors=shortage_errors,
            )

    def order_qualifies_for_business_account(
        self,
        user: User,
        order_items: List[Dict[str, Any]],
        *,
        contract: Optional[CorporateContract],
    ) -> bool:
        """Non-raising mirror of ``validate_business_account_order``.

        Returns True only for a valid business-account order (workplace entity,
        every line contract-covered, sufficient prepaid units or a debt-allowing
        contract). Used by the default-payment-method resolver so the default and
        the hard validator can never diverge.
        """
        try:
            self.validate_business_account_order(user=user, order_items=order_items, contract=contract)
            return True
        except ValidationError:
            return False

    @staticmethod
    def format_units(value: Any) -> str:
        units = Decimal(str(value or 0))
        if units == units.to_integral():
            return str(int(units))
        return format(units.normalize(), "f")

    def _collect_business_account_contract_errors(
        self,
        *,
        order_items: List[Dict[str, Any]],
        contracts: Dict[int, CorporateContract],
        effective_at: datetime,
    ) -> List[str]:
        errors: List[str] = []

        for item in order_items:
            product_id = item.get("product_id")
            contract_id = item.get("contract_id")
            price_row_id = item.get("contract_product_price_id")

            if not contract_id or not price_row_id:
                errors.append(
                    self._translate(
                        "api.orders.error.business_account_all_items_must_be_contract_backed",
                        "Product {product_id} is not covered by an active corporate contract for Business Account payment.",  # noqa: E501
                        product_id=product_id,
                    )
                )
                continue

            contract = contracts.get(contract_id)
            if not contract:
                errors.append(
                    self._translate(
                        "api.orders.error.business_account_contract_line_invalid",
                        "Contract linkage for product {product_id} is invalid.",
                        product_id=product_id,
                    )
                )
                continue

            if not self._contract_is_applicable_at(contract, effective_at):
                errors.append(
                    self._translate(
                        "api.orders.error.business_account_contract_line_invalid",
                        "Contract {contract_number} for product {product_id} is not active for Business Account payment.",  # noqa: E501
                        contract_number=contract.contract_number,
                        product_id=product_id,
                    )
                )
                continue

            price_row = next(
                (row for row in (contract.product_prices or []) if row.id == price_row_id),
                None,
            )
            if not price_row or not price_row.is_active or price_row.product_id != product_id:
                errors.append(
                    self._translate(
                        "api.orders.error.business_account_contract_line_invalid",
                        "Contract price row for product {product_id} is invalid or inactive.",
                        product_id=product_id,
                    )
                )

        return errors

    def _collect_business_account_balance_shortages(
        self,
        *,
        order_items: List[Dict[str, Any]],
        contracts: Dict[int, CorporateContract],
    ) -> List[str]:
        requested_units_by_line: Dict[Tuple[int, int], Decimal] = defaultdict(lambda: Decimal("0.00"))
        shortages: List[str] = []

        for item in order_items:
            contract_id = item.get("contract_id")
            product_id = item.get("product_id")
            if not contract_id or not product_id:
                continue

            contract = contracts.get(contract_id)
            if not contract or contract.allows_debt:
                continue

            price_row = next(
                (row for row in (contract.product_prices or []) if row.id == item.get("contract_product_price_id")),
                None,
            )
            if not price_row or not price_row.is_prepayment_eligible:
                continue

            requested_units_by_line[(contract_id, product_id)] += Decimal(str(item.get("quantity") or 0))

        for (contract_id, product_id), requested_units in requested_units_by_line.items():
            contract = contracts[contract_id]
            balance_map = {
                balance.product_id: balance
                for balance in (contract.prepayment_account.product_balances if contract.prepayment_account else [])
            }
            balance = balance_map.get(product_id)
            available_units = Decimal(str(balance.available_units if balance else 0))
            if requested_units <= available_units:
                continue

            price_row = next(
                (row for row in (contract.product_prices or []) if row.product_id == product_id and row.is_active),
                None,
            )
            product_name = None
            if price_row and price_row.product:
                product_name = price_row.product.name
            elif balance and balance.product:
                product_name = balance.product.name

            shortages.append(
                self._translate(
                    "api.orders.error.business_account_insufficient_prepayment",
                    "Contract {contract_number} has insufficient prepaid units for {product_name}: requested {requested_units}, available {available_units}, shortage {shortage_units}.",  # noqa: E501
                    contract_number=contract.contract_number,
                    product_name=product_name or f"product {product_id}",
                    requested_units=self.format_units(requested_units),
                    available_units=self.format_units(available_units),
                    shortage_units=self.format_units(requested_units - available_units),
                )
            )

        return shortages

    @staticmethod
    def _normalize_effective_at(effective_at: Optional[datetime] = None) -> datetime:
        effective_at = effective_at or datetime.now(timezone.utc)
        if effective_at.tzinfo is None:
            effective_at = effective_at.replace(tzinfo=timezone.utc)
        return effective_at

    @staticmethod
    def _date_ranges_overlap(
        start_a: Optional[datetime],
        end_a: Optional[datetime],
        start_b: Optional[datetime],
        end_b: Optional[datetime],
    ) -> bool:
        start_a = start_a or datetime.min.replace(tzinfo=timezone.utc)
        start_b = start_b or datetime.min.replace(tzinfo=timezone.utc)
        end_a = end_a or datetime.max.replace(tzinfo=timezone.utc)
        end_b = end_b or datetime.max.replace(tzinfo=timezone.utc)
        if start_a.tzinfo is None:
            start_a = start_a.replace(tzinfo=timezone.utc)
        if start_b.tzinfo is None:
            start_b = start_b.replace(tzinfo=timezone.utc)
        if end_a.tzinfo is None:
            end_a = end_a.replace(tzinfo=timezone.utc)
        if end_b.tzinfo is None:
            end_b = end_b.replace(tzinfo=timezone.utc)
        return start_a <= end_b and start_b <= end_a

    def _contract_is_applicable_at(self, contract: CorporateContract, effective_at: datetime) -> bool:
        if not contract.is_active:
            return False
        if contract.status != CorporateContractStatus.ACTIVE:
            return False
        start_date = contract.start_date
        end_date = contract.end_date
        if start_date and start_date.tzinfo is None:
            start_date = start_date.replace(tzinfo=timezone.utc)
        if end_date and end_date.tzinfo is None:
            end_date = end_date.replace(tzinfo=timezone.utc)
        return (start_date is None or start_date <= effective_at) and (end_date is None or end_date >= effective_at)

    def _build_overlap_conflicts(
        self,
        *,
        user_id: int,
        start_date: Optional[datetime],
        end_date: Optional[datetime],
        prices: List[Dict[str, Any]],
        exclude_contract_id: Optional[int] = None,
        current_contract_label: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        active_prices = [
            price for price in (prices or []) if price.get("product_id") and bool(price.get("is_active", True))
        ]
        if not active_prices:
            return []

        other_contracts = CorporateContract.query.options(
            joinedload(CorporateContract.product_prices).joinedload(CorporateContractProductPrice.product)
        ).filter(
            CorporateContract.user_id == user_id,
            CorporateContract.is_active.is_(True),
            CorporateContract.status == CorporateContractStatus.ACTIVE,
        )
        if exclude_contract_id:
            other_contracts = other_contracts.filter(CorporateContract.id != exclude_contract_id)
        other_contracts = other_contracts.all()

        conflicts: List[Dict[str, Any]] = []
        seen = set()
        for price in active_prices:
            product_id = price["product_id"]
            for other_contract in other_contracts:
                if not self._date_ranges_overlap(
                    start_date, end_date, other_contract.start_date, other_contract.end_date
                ):
                    continue
                for other_row in other_contract.product_prices:
                    if not other_row.is_active or other_row.product_id != product_id:
                        continue
                    key = (product_id, other_contract.id, other_row.id)
                    if key in seen:
                        continue
                    seen.add(key)
                    conflicts.append(
                        {
                            "product_id": product_id,
                            "product_name": getattr(other_row.product, "name", None),
                            "current_contract": {
                                "id": exclude_contract_id,
                                "label": current_contract_label,
                                "start_date": start_date.isoformat() if start_date else None,
                                "end_date": end_date.isoformat() if end_date else None,
                            },
                            "conflicting_contract": {
                                "id": other_contract.id,
                                "contract_number": other_contract.contract_number,
                                "name": other_contract.name,
                                "start_date": (
                                    other_contract.start_date.isoformat() if other_contract.start_date else None
                                ),
                                "end_date": other_contract.end_date.isoformat() if other_contract.end_date else None,
                            },
                            "conflicting_price_row": {
                                "id": other_row.id,
                                "business_account_unit_price": (
                                    float(other_row.business_account_unit_price)
                                    if other_row.business_account_unit_price is not None
                                    else None
                                ),
                                "cash_unit_price": (
                                    float(other_row.cash_unit_price) if other_row.cash_unit_price is not None else None
                                ),
                                "is_prepayment_eligible": other_row.is_prepayment_eligible,
                            },
                        }
                    )
        return conflicts

    def preview_contract_price_overlaps(
        self,
        *,
        contract_id: Optional[int] = None,
        user_id: Optional[int] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        status: Optional[str] = None,
        is_active: Optional[bool] = None,
        prices: Optional[List[Dict[str, Any]]] = None,
        contract_number: Optional[str] = None,
        contract_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        contract = self.get_contract_by_id(contract_id) if contract_id else None
        resolved_user_id = user_id or (contract.user_id if contract else None)
        if not resolved_user_id:
            raise ValidationError("user_id is required to preview contract overlaps")

        resolved_start = start_date or (contract.start_date if contract else None)
        resolved_end = end_date if end_date is not None else (contract.end_date if contract else None)
        resolved_status = status or (
            contract.status.value if contract and contract.status else CorporateContractStatus.ACTIVE.value
        )
        resolved_is_active = bool(is_active if is_active is not None else (contract.is_active if contract else True))
        resolved_prices = (
            prices
            if prices is not None
            else [
                {
                    "product_id": row.product_id,
                    "is_active": row.is_active,
                }
                for row in (contract.product_prices if contract else [])
            ]
        )

        if isinstance(resolved_start, str):
            resolved_start = datetime.fromisoformat(resolved_start)
        if isinstance(resolved_end, str):
            resolved_end = datetime.fromisoformat(resolved_end)
        if resolved_start and resolved_start.tzinfo is None:
            resolved_start = resolved_start.replace(tzinfo=timezone.utc)
        if resolved_end and resolved_end.tzinfo is None:
            resolved_end = resolved_end.replace(tzinfo=timezone.utc)

        if not resolved_is_active or resolved_status != CorporateContractStatus.ACTIVE.value:
            return {
                "has_conflicts": False,
                "conflicts": [],
                "summary": {
                    "conflicts_count": 0,
                    "products_count": 0,
                    "conflicting_contracts_count": 0,
                },
            }

        conflicts = self._build_overlap_conflicts(
            user_id=resolved_user_id,
            start_date=resolved_start,
            end_date=resolved_end,
            prices=resolved_prices,
            exclude_contract_id=contract.id if contract else None,
            current_contract_label=contract_number
            or (contract.contract_number if contract else contract_name or "Draft Contract"),
        )
        return {
            "has_conflicts": bool(conflicts),
            "conflicts": conflicts,
            "summary": {
                "conflicts_count": len(conflicts),
                "products_count": len({item["product_id"] for item in conflicts}),
                "conflicting_contracts_count": len({item["conflicting_contract"]["id"] for item in conflicts}),
            },
        }

    def get_contract_by_id(self, contract_id: int) -> CorporateContract:
        contract = CorporateContract.query.options(
            joinedload(CorporateContract.user),
            joinedload(CorporateContract.product_prices).joinedload(CorporateContractProductPrice.product),
            joinedload(CorporateContract.prepayment_account)
            .joinedload(CorporatePrepaymentAccount.product_balances)
            .joinedload(CorporatePrepaymentBalance.product),
        ).get(contract_id)
        if not contract:
            raise NotFoundError("Corporate contract not found")
        return contract

    # --- Coverage: which contract applies to a delivery (spec 2026-12-07 §3) -------------------------------------
    # THE rule. A contract applies to a delivery only at an address bound to it, and at most one contract is in force
    # at an address at a time (`_refuse_address_overlap`). `contract_for_delivery` decides at placement and on a move;
    # the order records the answer (`orders.contract_id`) and everything later reads `contract_for_order`. Nothing
    # outside this service reads `corporate_contract_addresses`.

    def contract_for_delivery(
        self, user_id: int, address_id: Optional[int], effective_at: Optional[datetime] = None
    ) -> Optional[CorporateContract]:
        """The contract in force at `effective_at` bound to `address_id` for this legal-entity user, or None. No
        address → None: an order with no address is never under a contract."""
        if address_id is None:  # an address-less call is not shadowed (R8)
            return None
        requested_at = effective_at  # the caller's instant, before it is normalised: the shadow asks at the same one
        if not self._is_legal_entity_user(User.query.get(user_id)):
            customer_kind_shadow.record(
                "contract_for_delivery",
                site="contract_for_delivery",
                user_id=user_id,
                old=None,
                address_id=address_id,
                at=requested_at,
            )
            return None
        effective_at = self._normalize_effective_at(effective_at)
        contracts = (
            CorporateContract.query.join(
                CorporateContractAddress, CorporateContractAddress.contract_id == CorporateContract.id
            )
            .options(
                joinedload(CorporateContract.product_prices).joinedload(CorporateContractProductPrice.product),
                joinedload(CorporateContract.prepayment_account)
                .joinedload(CorporatePrepaymentAccount.product_balances)
                .joinedload(CorporatePrepaymentBalance.product),
            )
            .filter(
                CorporateContract.user_id == user_id,
                CorporateContractAddress.address_id == address_id,
                *self._active_contract_criteria(effective_at),
            )
            .order_by(CorporateContract.start_date.desc(), CorporateContract.id.desc())
            .all()
        )
        if len(contracts) > 1:
            # The binding write and the contract update refuse an overlap; a second answer means data written
            # around them. The newest contract wins, and the log says so.
            logger.error(
                "Address %s of user %s has %s contracts in force: %s; using %s",
                address_id,
                user_id,
                len(contracts),
                [c.contract_number for c in contracts],
                contracts[0].contract_number,
            )
        contract = contracts[0] if contracts else None
        contract_id = contract.id if contract is not None else None
        customer_kind_shadow.record(
            "contract_for_delivery",
            site="contract_for_delivery",
            user_id=user_id,
            old=contract_id,
            address_id=address_id,
            contract_id=contract_id,
            at=requested_at,
        )
        return contract

    def contracts_at_addresses(
        self, user_id: int, address_ids: Iterable[int], at: Optional[datetime] = None
    ) -> Dict[int, CorporateContract]:
        """The contract in force at `at` bound to each of `address_ids` that belongs to `user_id`: the new coverage
        rule (spec 2026-12-15 §5.3). The owner is the ADDRESS owner and there is no person gate. One query; the
        newest contract wins at an address with two (as `contract_for_delivery`), and that overlap is logged.
        PurchaseContext reads only scalar columns, so nothing is eager-loaded."""
        wanted = sorted({int(address_id) for address_id in address_ids or []})
        if not wanted:
            return {}
        rows = (
            db.session.query(CorporateContractAddress.address_id, CorporateContract)
            .join(CorporateContract, CorporateContract.id == CorporateContractAddress.contract_id)
            .join(UserAddress, UserAddress.id == CorporateContractAddress.address_id)
            .filter(
                UserAddress.user_id == user_id,
                CorporateContractAddress.address_id.in_(wanted),
                *self._active_contract_criteria(self._normalize_effective_at(at)),
            )
            .order_by(
                CorporateContractAddress.address_id, CorporateContract.start_date.desc(), CorporateContract.id.desc()
            )
            .all()
        )
        by_address: Dict[int, List[CorporateContract]] = defaultdict(list)
        for address_id, contract in rows:
            by_address[address_id].append(contract)
        for address_id, contracts in by_address.items():
            if len(contracts) > 1:
                logger.error(
                    "contracts_at_addresses address_id=%s user_id=%s live_contract_ids=%s using=%s",
                    address_id,
                    user_id,
                    [c.id for c in contracts],
                    contracts[0].id,
                )
        return {address_id: contracts[0] for address_id, contracts in by_address.items()}

    @staticmethod
    def stamp_contract(order: Order, contract: Optional[CorporateContract]) -> None:
        """THE one writer of `orders.contract_id` (spec §5.5 I3): the contract the order is placed (or moved) under.
        A plain assignment: no query, no flush. It never touches the lines (`OrderItem.from_priced_line` writes
        them at insert, `reprice_order_for_rail` rewrites them).
        Guarded by tests/unit/test_order_contract_writer_guard.py."""
        order.contract_id = contract.id if contract is not None else None

    @staticmethod
    def order_snapshot_contract(order: Optional[Order]) -> Optional[CorporateContract]:
        """The contract the order was placed (or last moved) under, WHATEVER its status today (spec §5.1 rules 6-7):
        the source of the order's kind and money scope. `contract_for_order` is this plus the live-contract gate,
        for actions that start new business."""
        contract_id = getattr(order, "contract_id", None)
        if contract_id is None:
            return None
        return db.session.get(CorporateContract, contract_id)

    @staticmethod
    def contract_for_order(order: Optional[Order]) -> Optional[CorporateContract]:
        """The contract the order was placed (or last moved) under, while that contract is still live (`is_active` and
        ACTIVE). Its period is not re-checked: the order was placed inside it. Never reads the address bindings, so
        binding or unbinding an address never changes a placed order."""
        contract = CorporateContractService.order_snapshot_contract(order)
        if contract is None or not contract.is_active or contract.status != CorporateContractStatus.ACTIVE:
            return None
        return contract

    @classmethod
    def amount_contract_for_order(cls, order: Optional[Order]) -> Optional[CorporateContract]:
        """The order's own contract when it is AMOUNT-mode (a grocery store's money debt), else None: the one answer
        to "is this order's money on a contract" for its reserve skip, its delivery charge and its collections."""
        contract = cls.contract_for_order(order)
        if contract is None or contract.tracking_mode != CorporateContractTrackingMode.AMOUNT:
            return None
        return contract

    def bound_contracts_for_user(
        self, user_id: int, effective_at: Optional[datetime] = None
    ) -> List[CorporateContract]:
        """The user's contracts in force with at least one bound address: the answer for a screen that has no
        address yet (the catalogue's "contract price at checkout" hint)."""
        return [
            contract
            for contract in self.list_active_contracts_for_user(user_id=user_id, effective_at=effective_at)
            if contract.addresses
        ]

    def contract_price_hint_product_ids(self, user_id: Optional[int]) -> set:
        """Products a contract price waits for at checkout on SOME address of the account: the hint a catalogue card
        or a cart with no address shows (`contract_price_at_checkout`). It never prices anything."""
        if not user_id:
            return set()
        return {
            row.product_id
            for contract in self.bound_contracts_for_user(user_id)
            for row in contract.product_prices
            if row.is_active and row.has_contract_price
        }

    @staticmethod
    def contract_address_ids(contract_id: int) -> List[int]:
        return [
            row.address_id
            for row in CorporateContractAddress.query.filter_by(contract_id=contract_id)
            .order_by(CorporateContractAddress.address_id)
            .all()
        ]

    @staticmethod
    def is_contract_address(address_id: int) -> bool:
        """Is this address bound to any contract (live or not)? The edit/delete/merge guards' question."""
        return bool(db.session.query(exists().where(CorporateContractAddress.address_id == address_id)).scalar())

    @classmethod
    def assert_address_not_on_contract(cls, address_id: int) -> None:
        """The delete guard and the customer edit guard (spec 2026-12-07 §9 Q2): an address a contract covers keeps
        its place until an admin unbinds it. Raises ValidationError ADDRESS_ON_CONTRACT."""
        if cls.is_contract_address(address_id):
            raise ValidationError(
                cls._translate(
                    "api.addresses.error.on_contract",
                    "This address is on your company's contract, so it can't be changed or removed here. "
                    "Write to us in Support and we'll update it.",
                ),
                error_code="ADDRESS_ON_CONTRACT",
            )

    @staticmethod
    def user_holds_contract_address(user_id: int) -> bool:
        """Does any address of this user sit on a contract? An account merge would carry it to another user."""
        return bool(
            db.session.query(
                exists().where(CorporateContractAddress.address_id == UserAddress.id, UserAddress.user_id == user_id)
            ).scalar()
        )

    @staticmethod
    def user_is_contract_contact(user_id: int) -> bool:
        """Is this user the contact of any contract, of any status? An account merge would delete the contact."""
        return bool(db.session.query(exists().where(CorporateContract.user_id == user_id)).scalar())

    @staticmethod
    def contact_is_staff(contact: Optional[User]) -> bool:
        """THE staff-owned contract rule (R12): the contact is staff by role, or still carries the retired stored
        type 'staff'. The unbound banner and the shadow classifier both ask this."""
        from business_app.services.staff_service import StaffService

        return contact is not None and (StaffService.is_staff(contact) or has_legacy_staff_type(contact))

    @staticmethod
    def is_live_state(is_active: Any, status: Any) -> bool:
        """THE liveness rule (R2): active and not terminated. A save ends a contract when it moves it from live to not
        live; the address-overlap guard, the end preview and the end audit all ask this."""
        status = CorporateContractStatus(getattr(status, "value", status))
        return bool(is_active) and status != CorporateContractStatus.TERMINATED

    @staticmethod
    def _is_live_contract(contract: CorporateContract) -> bool:
        """A contract that is, or may again be, in force: the ones that may not share an address in overlapping
        periods. A terminated or deactivated contract never comes back into force."""
        return CorporateContractService.is_live_state(contract.is_active, contract.status)

    def _refuse_address_overlap(self, contract: CorporateContract, address_id: int) -> None:
        if not self._is_live_contract(contract):
            return
        others = (
            CorporateContract.query.join(
                CorporateContractAddress, CorporateContractAddress.contract_id == CorporateContract.id
            )
            .filter(CorporateContractAddress.address_id == address_id, CorporateContract.id != contract.id)
            .all()
        )
        for other in others:
            if self._is_live_contract(other) and self._date_ranges_overlap(
                contract.start_date, contract.end_date, other.start_date, other.end_date
            ):
                raise ValidationError(
                    self._translate(
                        "api.corporate.error.contract_address_overlap",
                        "This address is already covered by contract {contract_number} for an overlapping period.",
                        contract_number=other.contract_number,
                    ),
                    error_code="CONTRACT_ADDRESS_OVERLAP",
                )

    def set_contract_addresses(
        self, contract_id: int, address_ids: Iterable[int], actor_user_id: Optional[int] = None
    ) -> List[int]:
        """Replace the contract's addresses with `address_ids` (the customer's own addresses only; no overlap with
        another live contract on the same address). Placed orders are untouched: they keep `orders.contract_id`.
        Flushes; the caller commits. Returns the bound ids."""
        contract = CorporateContract.query.filter_by(id=contract_id).with_for_update().first()
        if contract is None:
            raise NotFoundError("Corporate contract not found")
        wanted = sorted({int(address_id) for address_id in address_ids or []})
        addresses = UserAddress.query.filter(UserAddress.id.in_(wanted)).all() if wanted else []
        if len(addresses) != len(wanted) or any(address.user_id != contract.user_id for address in addresses):
            raise ValidationError(
                self._translate(
                    "api.corporate.error.contract_address_foreign",
                    "A contract can only cover its own customer's addresses.",
                ),
                error_code="CONTRACT_ADDRESS_FOREIGN",
            )
        for address_id in wanted:
            self._refuse_address_overlap(contract, address_id)

        before = self.contract_address_ids(contract.id)
        for row in list(contract.addresses):
            if row.address_id not in wanted:
                contract.addresses.remove(row)
        for address_id in wanted:
            if address_id not in before:
                contract.addresses.append(
                    CorporateContractAddress(address_id=address_id, created_by_user_id=actor_user_id)
                )
        db.session.flush()
        if before != wanted:
            audit_logger.log_event(
                event_type=AuditEventType.SETTINGS_CHANGED,
                action="corporate_contract_addresses_set",
                severity=AuditSeverity.MEDIUM,
                resource_type="corporate_contract",
                resource_id=str(contract.id),
                additional_data={"before": before, "after": wanted, "actor_user_id": actor_user_id},
            )
        return wanted

    def add_contract_address(self, contract_id: int, address_id: int, actor_user_id: Optional[int] = None) -> None:
        """Bind one more address (idempotent): `set_contract_addresses` with the current set plus `address_id`."""
        current = self.contract_address_ids(contract_id)
        if address_id not in current:
            self.set_contract_addresses(contract_id, current + [address_id], actor_user_id=actor_user_id)

    def contract_addresses_view(self, contract_id: int) -> Dict[str, Any]:
        """The admin's "choose addresses" window (spec 2026-12-07 §6): every address of the contract's customer, ticked
        when the contract covers it, with its open orders (they keep the contract they were placed under), and the
        customer's Bank Transfer subscriptions whose address the contract does not cover (their next billing will be
        refused until the admin binds it or the customer changes the method)."""
        from business_app.utils.state_validators import ACTIVE_ORDER_STATUSES

        contract = CorporateContract.query.get(contract_id)
        if contract is None:
            raise NotFoundError("Corporate contract not found")
        bound = set(self.contract_address_ids(contract.id))
        addresses = UserAddress.query.filter_by(user_id=contract.user_id).order_by(UserAddress.id).all()
        open_counts = dict(
            db.session.query(Order.delivery_address_id, func.count(Order.id))
            .filter(Order.user_id == contract.user_id, Order.status.in_(ACTIVE_ORDER_STATUSES))
            .group_by(Order.delivery_address_id)
            .all()
        )
        off_contract = self.bank_transfer_subscriptions(contract.user_id, off_address_ids=bound)
        return {
            "contract_id": contract.id,
            "addresses": [
                {
                    "id": address.id,
                    "title": address.title,
                    "full_address": address.full_address,
                    "latitude": address.latitude,
                    "longitude": address.longitude,
                    "bound": address.id in bound,
                    "open_orders_count": int(open_counts.get(address.id, 0)),
                }
                for address in addresses
            ],
            "bank_transfer_subscriptions_off_contract": [
                {
                    "id": subscription.id,
                    "address_id": subscription.delivery_address_id,
                    "next_delivery_date": (
                        subscription.next_delivery_date.isoformat() if subscription.next_delivery_date else None
                    ),
                }
                for subscription in off_contract
            ],
        }

    @staticmethod
    def bank_transfer_subscriptions(
        user_id: int,
        *,
        at_address_ids: Optional[Iterable[int]] = None,
        off_address_ids: Optional[Iterable[int]] = None,
    ) -> List[Subscription]:
        """THE reader of a customer's Bank Transfer subscriptions (O10): `BANK_TRANSFER_SUBSCRIPTION_STATUSES` on
        `business_account`, by id. `at_address_ids` keeps those at these addresses (an empty list keeps none);
        `off_address_ids` drops those at these addresses."""
        query = Subscription.query.filter(
            Subscription.user_id == user_id,
            Subscription.payment_method == PaymentMethod.BUSINESS_ACCOUNT,
            Subscription.status.in_(BANK_TRANSFER_SUBSCRIPTION_STATUSES),
        )
        if at_address_ids is not None:
            at_address_ids = list(at_address_ids)
            if not at_address_ids:
                return []
            query = query.filter(Subscription.delivery_address_id.in_(at_address_ids))
        if off_address_ids:
            query = query.filter(~Subscription.delivery_address_id.in_(list(off_address_ids)))
        return query.order_by(Subscription.id).all()

    def _end_exposure(self, contract: CorporateContract) -> Dict[str, Any]:
        """What is still open on `contract` (O1c, O5): the end preview shows it and the end audit counts it. Reads
        only: the account rows are read as stored, never through `get_balance` (it creates an account)."""
        from business_app.utils.state_validators import ACTIVE_ORDER_STATUSES

        open_orders = (
            Order.query.filter(Order.contract_id == contract.id, Order.status.in_(ACTIVE_ORDER_STATUSES))
            .order_by(Order.id)
            .all()
        )
        open_order_ids = [order.id for order in open_orders]
        # Only open orders' reserves: a legacy `reserve:order:<id>` row closed by `consume:order:<id>` is not
        # recognised by `reserve_fate` (Phase 3b inputs), and its order has left the open statuses.
        reserves = (
            CorporatePrepaymentLedger.query.filter(
                CorporatePrepaymentLedger.contract_id == contract.id,
                CorporatePrepaymentLedger.event_type == CorporatePrepaymentEventType.RESERVE,
                CorporatePrepaymentLedger.order_id.in_(open_order_ids),
            )
            .order_by(CorporatePrepaymentLedger.id)
            .all()
            if open_order_ids
            else []
        )
        bound_address_ids = self.contract_address_ids(contract.id)
        subscriptions = self.bank_transfer_subscriptions(contract.user_id, at_address_ids=bound_address_ids)
        account = contract.prepayment_account
        balances = sorted(account.product_balances, key=lambda row: row.product_id) if account is not None else []
        # The sign means something (models/corporate.py: outstanding > 0 = the customer owes us, < 0 = their credit;
        # available units < 0 = units taken on debt), so the preview publishes the meaning, never the signed figure.
        outstanding = (
            Decimal(str(account.outstanding_amount or 0))
            if account is not None and contract.is_amount_tracked
            else Decimal("0")
        )
        return {
            "open_orders": [
                {
                    "id": order.id,
                    "status": getattr(order.status, "value", order.status),
                    "payment_method": getattr(order.payment_method, "value", order.payment_method),
                    "delivery_address_id": order.delivery_address_id,
                }
                for order in open_orders
            ],
            "open_reserves": [
                {
                    "ledger_id": row.id,
                    "order_id": row.order_id,
                    "product_id": row.product_id,
                    "units": float(row.units),
                }
                for row in reserves
                if self.reserve_fate(row).is_open
            ],
            "bound_address_ids": bound_address_ids,
            "bank_transfer_subscriptions": [
                {
                    "id": subscription.id,
                    "status": getattr(subscription.status, "value", subscription.status),
                    "delivery_address_id": subscription.delivery_address_id,
                }
                for subscription in subscriptions
            ],
            "prepaid_units": [
                {"product_id": row.product_id, "units": float(row.available_units)}
                for row in balances
                if row.available_units > 0
            ],
            "debt_units": [
                {"product_id": row.product_id, "units": float(row.debt_units)} for row in balances if row.debt_units > 0
            ],
            "amount_owed": float(outstanding) if outstanding > 0 else None,
            "amount_credit": float(-outstanding) if outstanding < 0 else None,
        }

    def contract_end_preview(
        self, contract_id: int, *, status: Optional[str] = None, is_active: Optional[bool] = None
    ) -> Dict[str, Any]:
        """Would a save with this `status` / `is_active` end the contract (live before, not live after: R2), and what
        is still open on it (O1c)? A missing value means the stored one. Reads only."""
        contract = CorporateContract.query.get(contract_id)
        if contract is None:
            raise NotFoundError("Corporate contract not found")
        new_status = contract.status
        if status is not None:
            try:
                new_status = CorporateContractStatus(status)
            except ValueError as exc:
                raise ValidationError("Invalid contract status") from exc
        new_active = contract.is_active if is_active is None else is_active
        ends = self.is_live_state(contract.is_active, contract.status) and not self.is_live_state(
            new_active, new_status
        )
        return {"contract_id": contract.id, "ends": ends, **self._end_exposure(contract)}

    def unbound_contracts_view(self) -> List[Dict[str, Any]]:
        """The Contracts page's banner list: each contract in force that covers no address (`unbound_contracts`)."""
        contracts = self.unbound_contracts()
        user_ids = {contract.user_id for contract in contracts}
        address_counts = (
            dict(
                db.session.query(UserAddress.user_id, func.count(UserAddress.id))
                .filter(UserAddress.user_id.in_(user_ids))
                .group_by(UserAddress.user_id)
                .all()
            )
            if user_ids
            else {}
        )
        rows = []
        for contract in contracts:
            user = contract.user
            rows.append(
                {
                    "id": contract.id,
                    "contract_number": contract.contract_number,
                    "name": contract.name,
                    "user_id": contract.user_id,
                    "user_display": (user.company_name or user.full_name) if user is not None else None,
                    "address_count": int(address_counts.get(contract.user_id, 0)),
                }
            )
        return rows

    def unbound_contracts(self) -> List[CorporateContract]:
        """Contracts in force covering no address, staff contacts left out (O8): the worklist's staff-owned section
        handles those."""
        rows = (
            CorporateContract.query.options(joinedload(CorporateContract.user))
            .filter(
                *self._active_contract_criteria(self._normalize_effective_at(None)),
                ~exists().where(CorporateContractAddress.contract_id == CorporateContract.id),
            )
            .order_by(CorporateContract.id)
            .all()
        )
        return [c for c in rows if not self.contact_is_staff(c.user)]

    def list_active_contracts_for_user(
        self,
        user_id: int,
        effective_at: Optional[datetime] = None,
    ) -> List[CorporateContract]:
        user = User.query.get(user_id)
        if not self._is_legal_entity_user(user):
            return []

        effective_at = self._normalize_effective_at(effective_at)
        return (
            CorporateContract.query.options(
                joinedload(CorporateContract.user),
                joinedload(CorporateContract.product_prices).joinedload(CorporateContractProductPrice.product),
                joinedload(CorporateContract.prepayment_account)
                .joinedload(CorporatePrepaymentAccount.product_balances)
                .joinedload(CorporatePrepaymentBalance.product),
            )
            .filter(CorporateContract.user_id == user_id, *self._active_contract_criteria(effective_at))
            .order_by(CorporateContract.start_date.desc(), CorporateContract.created_at.desc())
            .all()
        )

    @staticmethod
    def _active_contract_criteria(effective_at: datetime) -> tuple:
        """THE SQL expression of "a contract is in force at ``effective_at``" (pass it normalised)."""
        return (
            CorporateContract.is_active.is_(True),
            CorporateContract.status == CorporateContractStatus.ACTIVE,
            CorporateContract.start_date <= effective_at,
            or_(
                CorporateContract.end_date.is_(None),
                CorporateContract.end_date >= effective_at,
            ),
        )

    def has_active_contract(self, user_id: int, *, effective_at: Optional[datetime] = None) -> bool:
        """True when the account is a legal entity with a contract in force at ``effective_at``."""
        if not self._is_legal_entity_user(User.query.get(user_id)):
            return False
        effective_at = self._normalize_effective_at(effective_at)
        return bool(
            db.session.query(
                exists().where(
                    CorporateContract.user_id == user_id,
                    *self._active_contract_criteria(effective_at),
                )
            ).scalar()
        )

    def refuse_type_change(
        self,
        user_id: int,
        *,
        from_type: str,
        to_type: str,
        from_subtype: Optional[str],
        to_subtype: Optional[str],
    ) -> None:
        """THE type-change rule (R3): refuse an admin's customer-type edit its contracts forbid, else return.

        The Individual switch counts live contracts (``is_live_state``); a subtype switch or clear, and a first
        subtype whose kind no contract's tracking mode fits (O9), count every contract that is not terminated."""
        open_contracts = (
            CorporateContract.query.filter(
                CorporateContract.user_id == user_id,
                CorporateContract.status != CorporateContractStatus.TERMINATED,
            )
            .order_by(CorporateContract.id)
            .all()
        )
        if not open_contracts:
            return
        entity = UserType.ENTITY.value
        if from_type == entity and to_type != entity:
            listed = [c for c in open_contracts if self.is_live_state(c.is_active, c.status)]
            if not listed:
                return
            reason, key = "type_individual", "api.admin.error.user_type_live_contracts"
        elif to_type == entity and from_subtype is not None and to_subtype != from_subtype:
            listed = open_contracts
            reason, key = "subtype_change", "api.admin.error.user_type_contracts"
        elif to_type == entity and from_subtype is None and to_subtype is not None:
            listed = [c for c in open_contracts if kind_for_tracking_mode(c.tracking_mode) != to_subtype]
            if not listed:
                return
            reason, key = "subtype_mode", "api.admin.error.user_subtype_contract_mode"
        else:
            return
        text = self._translate(
            key, self.REFUSAL_COPY[key], contract_numbers=", ".join(c.contract_number for c in listed)
        )
        raise ValidationError(
            text,
            details={"reason": reason, "contract_ids": [c.id for c in listed]},
            validation_errors=[text],
            error_code="USER_TYPE_CONTRACT_CONFLICT",
        )

    def user_ids_with_active_contract(
        self,
        user_ids: Optional[Iterable[int]] = None,
        *,
        effective_at: Optional[datetime] = None,
    ) -> set[int]:
        """The ids ``has_active_contract`` would accept: all of them, or those among ``user_ids``."""
        effective_at = self._normalize_effective_at(effective_at)
        query = db.session.query(CorporateContract.user_id).filter(*self._active_contract_criteria(effective_at))
        if user_ids is None:
            candidates = {row[0] for row in query.distinct()}
        else:
            wanted = sorted(set(user_ids))
            candidates = set()
            for start in range(0, len(wanted), 500):
                chunk = wanted[start : start + 500]
                candidates.update(row[0] for row in query.filter(CorporateContract.user_id.in_(chunk)).distinct())
        if not candidates:
            return set()
        accounts = []
        ordered = sorted(candidates)
        for start in range(0, len(ordered), 500):
            accounts.extend(User.query.filter(User.id.in_(ordered[start : start + 500])).all())
        return {user.id for user in accounts if self._is_legal_entity_user(user)}

    def resolve_contract_pricing_for_product(
        self,
        product_id: int,
        fallback_price: Decimal,
        *,
        contract: Optional[CorporateContract],
        payment_method: Union[str, PaymentMethod, None] = None,
    ) -> Dict[str, Any]:
        """One product's coverage and its price on ``payment_method`` (see `resolve_contract_pricing`)."""
        return self.resolve_contract_pricing(
            product_ids=[product_id],
            fallback_prices={product_id: fallback_price},
            contract=contract,
            payment_method=payment_method,
        )[int(product_id)]

    def resolve_contract_pricing(
        self,
        *,
        product_ids: List[int],
        fallback_prices: Dict[int, Decimal],
        contract: Optional[CorporateContract],
        payment_method: Union[str, PaymentMethod, None] = None,
    ) -> Dict[int, Dict[str, Any]]:
        """Coverage and price for several products under `contract`, the one contract covering the delivery.

        The caller says which contract applies (REQUIRED, no default): `contract_for_delivery` before or at placement
        and on a move, `contract_for_order` for a placed order, None for a personal address or a screen with no address
        (spec 2026-12-07 §3). COVERAGE (``contract`` / ``contract_price_row``) does not depend on the method: the
        contract's active row for a product covers it on every rail. The PRICE does, through
        ``contract_price_for_method``. ``contract_price_at_checkout`` tells a pre-method screen that a contract price is
        waiting (spec 2026-10-09 §4.4).
        """
        unique_product_ids: List[int] = []
        for product_id in product_ids or []:
            normalized_id = int(product_id)
            if normalized_id not in unique_product_ids:
                unique_product_ids.append(normalized_id)
        if not unique_product_ids:
            return {}

        fallback_lookup = {
            int(product_id): Decimal(str(price)) for product_id, price in (fallback_prices or {}).items()
        }
        coverage: Dict[int, Optional[CorporateContractProductPrice]] = {pid: None for pid in unique_product_ids}
        if contract is not None:
            for price_row in contract.product_prices:
                if price_row.is_active and price_row.product_id in coverage:
                    coverage[price_row.product_id] = price_row

        pricing_map: Dict[int, Dict[str, Any]] = {}
        for product_id in unique_product_ids:
            row = coverage[product_id]
            unit_price, pricing_source = contract_price_for_method(
                row, payment_method, fallback_lookup.get(product_id, Decimal("0.00"))
            )
            pricing_map[product_id] = {
                "unit_price": unit_price,
                "contract": row.contract if row is not None else None,
                "contract_price_row": row,
                "pricing_source": pricing_source,
                "contract_price_at_checkout": bool(row is not None and row.has_contract_price),
            }
        return pricing_map

    @staticmethod
    def _normalize_status(status: Optional[str]) -> Optional[CorporateContractStatus]:
        if not status:
            return None
        try:
            return CorporateContractStatus(status)
        except ValueError as exc:
            raise ValidationError("Invalid contract status") from exc

    def _apply_contract_list_filters(
        self,
        query,
        *,
        user_id: Optional[int] = None,
        status: Optional[str] = None,
        search: Optional[str] = None,
    ):
        """Apply the user/status/search filters shared by listing and summary.

        The search term matches the contract number/name and the related
        customer's name, phone, and email so admins can find a contract the
        same way they recognise it in the list.
        """
        if user_id:
            query = query.filter(CorporateContract.user_id == user_id)

        status_enum = self._normalize_status(status)
        if status_enum:
            query = query.filter(CorporateContract.status == status_enum)

        normalized_search = (search or "").strip()
        if normalized_search:
            term = f"%{normalized_search}%"
            query = query.join(User, CorporateContract.user_id == User.id).filter(
                or_(
                    CorporateContract.contract_number.ilike(term),
                    CorporateContract.name.ilike(term),
                    User.first_name.ilike(term),
                    User.last_name.ilike(term),
                    func.concat(User.first_name, " ", User.last_name).ilike(term),
                    User.phone.ilike(term),
                    User.email.ilike(term),
                    User.company_name.ilike(term),
                )
            )
        return query

    def list_contracts(
        self,
        user_id: Optional[int] = None,
        status: Optional[str] = None,
        page: int = 1,
        per_page: int = 20,
        search: Optional[str] = None,
    ) -> Dict[str, Any]:
        query = CorporateContract.query.options(
            joinedload(CorporateContract.user),
            joinedload(CorporateContract.prepayment_account).joinedload(CorporatePrepaymentAccount.product_balances),
        )
        query = self._apply_contract_list_filters(query, user_id=user_id, status=status, search=search)

        pagination = query.order_by(CorporateContract.created_at.desc()).paginate(
            page=page,
            per_page=per_page,
            error_out=False,
        )
        return {
            "items": pagination.items,
            "total": pagination.total,
            "page": page,
            "per_page": per_page,
        }

    def get_contracts_summary(
        self,
        user_id: Optional[int] = None,
        status: Optional[str] = None,
        search: Optional[str] = None,
    ) -> Dict[str, int]:
        """Aggregate counts for the contract list KPIs across the whole filter.

        Returned independently of pagination so the dashboard cards reflect every
        matching contract, not just the current page. ``with_debt`` spans both
        tracking modes: AMOUNT-mode contracts with a positive ``outstanding_amount``
        and UNITS-mode contracts with any product balance whose available units
        (prepaid - reserved - consumed) are negative.
        """
        base = self._apply_contract_list_filters(
            CorporateContract.query,
            user_id=user_id,
            status=status,
            search=search,
        )

        total = base.count()
        active = base.filter(
            CorporateContract.is_active.is_(True),
            CorporateContract.status == CorporateContractStatus.ACTIVE,
        ).count()

        money_debt = and_(
            CorporateContract.tracking_mode == CorporateContractTrackingMode.AMOUNT,
            CorporatePrepaymentAccount.outstanding_amount > 0,
        )
        units_debt = exists().where(
            and_(
                CorporatePrepaymentBalance.account_id == CorporatePrepaymentAccount.id,
                (
                    CorporatePrepaymentBalance.prepaid_units
                    - CorporatePrepaymentBalance.reserved_units
                    - CorporatePrepaymentBalance.consumed_units
                )
                < 0,
            )
        )
        with_debt = (
            base.join(
                CorporatePrepaymentAccount,
                CorporatePrepaymentAccount.contract_id == CorporateContract.id,
            )
            .filter(or_(money_debt, units_debt))
            .count()
        )

        return {
            "total": total,
            "active": active,
            "with_debt": with_debt,
        }

    def create_contract(self, payload: Dict[str, Any], actor_user_id: Optional[int] = None) -> CorporateContract:
        """Legal name, form and tax ID come from the owner and the outlets at the contract's own bound addresses (R11).
        Legal data that does not fit is written as NULL and logged for review, never raised."""
        user_id = payload.get("user_id")
        if not user_id:
            raise ValidationError("user_id is required")

        user = User.query.get(user_id)
        if not user:
            raise NotFoundError("User not found")
        if not self._is_legal_entity_user(user):
            raise ValidationError("User is not a legal entity client")

        # Resolve tracking_mode from the user's entity_subtype. Workplaces use
        # bottle-unit accounting; grocery stores use money-only accounting.
        # Subtype must be assigned before creating any contract.
        if user.normalized_entity_subtype is None:
            raise ValidationError("Entity subtype must be assigned before creating a contract")
        expected_tracking_mode = (
            CorporateContractTrackingMode.AMOUNT if user.is_grocery_store else CorporateContractTrackingMode.UNITS
        )
        tracking_mode_raw = payload.get("tracking_mode")
        if tracking_mode_raw is not None:
            try:
                requested_mode = CorporateContractTrackingMode(tracking_mode_raw)
            except ValueError as exc:
                raise ValidationError("Invalid tracking_mode") from exc
            if requested_mode != expected_tracking_mode:
                raise ValidationError(
                    f"tracking_mode must be '{expected_tracking_mode.value}' for this user's entity_subtype"
                )
        tracking_mode = expected_tracking_mode

        contract_number = payload.get("contract_number")
        if not contract_number:
            raise ValidationError("contract_number is required")

        existing = CorporateContract.query.filter_by(contract_number=contract_number).first()
        if existing:
            raise ValidationError("contract_number already exists")

        # Spec 2026-12-07 §3: a contract applies only at the addresses it covers, so a customer who has addresses
        # names them now; one with none yet gets them bound later from the Contracts page.
        address_ids = list(payload.get("address_ids") or [])
        if not address_ids and UserAddress.query.filter_by(user_id=user_id).first() is not None:
            raise ValidationError(
                self._translate(
                    "api.corporate.error.contract_addresses_required",
                    "Choose the addresses this contract covers.",
                ),
                error_code="CONTRACT_ADDRESSES_REQUIRED",
            )

        status_raw = payload.get("status", CorporateContractStatus.ACTIVE.value)
        try:
            status = CorporateContractStatus(status_raw)
        except ValueError as exc:
            raise ValidationError("Invalid contract status") from exc

        start_date = payload.get("start_date")
        if isinstance(start_date, str):
            start_date = datetime.fromisoformat(start_date)
        if start_date is None:
            start_date = datetime.now(timezone.utc)
        if start_date.tzinfo is None:
            start_date = start_date.replace(tzinfo=timezone.utc)

        end_date = payload.get("end_date")
        if isinstance(end_date, str):
            end_date = datetime.fromisoformat(end_date)
        if end_date and end_date.tzinfo is None:
            end_date = end_date.replace(tzinfo=timezone.utc)

        contract = CorporateContract(
            user_id=user_id,
            contract_number=contract_number,
            name=payload.get("name") or contract_number,
            status=status,
            start_date=start_date,
            end_date=end_date,
            currency=payload.get("currency", "UZS"),
            bank_details=payload.get("bank_details") or {},
            notes=payload.get("notes"),
            is_active=bool(payload.get("is_active", True)),
            is_loyalty_points_eligible=self._normalize_bool(
                payload.get("is_loyalty_points_eligible"),
                default=False,
            ),
            allows_debt=self._normalize_bool(
                payload.get("allows_debt"),
                default=False,
            ),
            tracking_mode=tracking_mode,
            created_by_user_id=actor_user_id,
            updated_by_user_id=actor_user_id,
        )
        db.session.add(contract)
        db.session.flush()

        account = CorporatePrepaymentAccount(
            contract_id=contract.id,
            is_active=True,
        )
        db.session.add(account)
        db.session.flush()
        self._validate_contract_price_overlaps(contract)
        if address_ids:
            self.set_contract_addresses(contract.id, address_ids, actor_user_id=actor_user_id)
        # Spec §7 Phase 2, R11: the outlets at this contract's own bound addresses, lowest binding id first, then
        # outlet id -- the same outlets, in the same order, that scripts/backfill_contract_legal.py reads. One rule
        # picks the values and proves them against both CHECKs before the flush. A source that does not fit is
        # written as NULL and listed, never raised: outlet approval's contract step catches no IntegrityError, so a
        # CHECK violation there would be a 500.
        legal = resolve_contract_legal(**self.contract_legal_sources(contract))
        contract.legal_name = legal.legal_name
        contract.legal_form = legal.legal_form
        contract.tax_id = legal.tax_id
        db.session.flush()
        if legal.review_reasons:
            logger.warning(
                "contract_legal_review contract_id=%s reasons=%s",
                contract.id,
                ",".join(legal.review_reasons),
                extra={"contract_id": contract.id, "review_reasons": list(legal.review_reasons)},
            )
        return contract

    def contract_legal_sources(self, contract: CorporateContract) -> Dict[str, Any]:
        """The `resolve_contract_legal` keyword arguments for `contract` (R8): its owner, and the outlets at its own
        bound addresses, lowest binding id first, then outlet id (R11 of Phase 2)."""
        user = db.session.get(User, contract.user_id)
        outlets = (
            db.session.query(Outlet.legal_form, Outlet.tax_id)
            .join(CorporateContractAddress, CorporateContractAddress.address_id == Outlet.address_id)
            .filter(CorporateContractAddress.contract_id == contract.id)
            .order_by(CorporateContractAddress.id, Outlet.id)
            .all()
        )
        source = outlets[0] if outlets else None
        bank_details = contract.bank_details if isinstance(contract.bank_details, dict) else {}
        inn = bank_details.get("inn")
        return {
            "contract_name": contract.name,
            "owner_company_name": user.company_name,
            "owner_tax_id": user.tax_id,
            "outlet_legal_form": source.legal_form if source is not None else None,
            "outlet_tax_id": source.tax_id if source is not None else None,
            "bank_details_inn": None if inn is None else str(inn),
            "outlet_count": len(outlets),
        }

    def _audit_snapshot(self, contract: CorporateContract) -> Dict[str, Any]:
        """The audited fields as a save compares them (R9): a datetime as UTC ISO (a naive value read back from SQLite
        is UTC, so a reload is never a change), an enum as its value, an empty string as None, and bank details
        without their empty entries (the page sends `notes: ""` and empty bank fields on every save)."""
        snapshot = {}
        for field in self.AUDIT_VALUE_FIELDS + self.AUDIT_NAME_ONLY_FIELDS:
            value = getattr(contract, field)
            if field == "bank_details":
                value = {k: v for k, v in (value if isinstance(value, dict) else {}).items() if v not in ("", None)}
            elif isinstance(value, datetime):
                aware = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
                value = aware.astimezone(timezone.utc).isoformat()
            elif isinstance(value, Enum):
                value = value.value
            elif isinstance(value, str):
                value = value or None
            snapshot[field] = value
        return snapshot

    def update_contract(
        self, contract_id: int, payload: Dict[str, Any], actor_user_id: Optional[int] = None
    ) -> CorporateContract:
        """Every refusal comes before any write. The row is locked first (R4), so two admins' legal edits are checked
        one after the other and the Postgres tax-ID CHECK never refuses a merged pair. The customer and the number
        never change (O4, O7). A save that changes anything writes one audit row (R9); a save that ends the contract
        (live before, not live after: R2) writes it as `corporate_contract_ended` with what is still open on it."""
        # A plain query: Postgres refuses FOR UPDATE on the outer joins of get_contract_by_id.
        CorporateContract.query.filter_by(id=contract_id).populate_existing().with_for_update().first()
        contract = self.get_contract_by_id(contract_id)
        before = self._audit_snapshot(contract)
        was_live = self._is_live_contract(contract)

        if "user_id" in payload:
            try:
                wanted_user_id = int(payload["user_id"])
            except (TypeError, ValueError):
                wanted_user_id = None
            if wanted_user_id != contract.user_id:
                key = "api.corporate.error.contract_contact_locked"
                raise ValidationError(
                    self._translate(key, self.REFUSAL_COPY[key]), error_code="CONTRACT_CONTACT_LOCKED"
                )
        if "contract_number" in payload:
            # Both sides stripped: create_contract stores the number as typed, and the page re-sends it on every save.
            if str(payload["contract_number"] or "").strip() != (contract.contract_number or "").strip():
                key = "api.corporate.error.contract_number_locked"
                raise ValidationError(self._translate(key, self.REFUSAL_COPY[key]), error_code="CONTRACT_NUMBER_LOCKED")

        legal = None
        if any(field in payload for field in self.LEGAL_FIELDS):
            merged = {
                field: payload[field] if field in payload else getattr(contract, field) for field in self.LEGAL_FIELDS
            }
            legal = check_legal_edit(**merged)
            if isinstance(legal, LegalEditProblem):
                key = f"api.corporate.error.{legal.reason}"
                raise ValidationError(
                    self._translate(key, self.REFUSAL_COPY[key], max=LEGAL_NAME_MAX_LENGTH),
                    details={"field": legal.field, "reason": legal.reason},
                    error_code="CONTRACT_LEGAL_INVALID",
                )

        if "name" in payload:
            contract.name = payload.get("name") or contract.name
        if "status" in payload:
            try:
                contract.status = CorporateContractStatus(payload["status"])
            except ValueError as exc:
                raise ValidationError("Invalid contract status") from exc
        if "is_active" in payload:
            # Read like the end preview reads it, so the preview and the save agree on a JSON "false".
            contract.is_active = self._normalize_bool(payload["is_active"])
        if "is_loyalty_points_eligible" in payload:
            contract.is_loyalty_points_eligible = self._normalize_bool(payload.get("is_loyalty_points_eligible"))
        if "allows_debt" in payload:
            contract.allows_debt = self._normalize_bool(payload.get("allows_debt"))
        if "notes" in payload:
            contract.notes = payload.get("notes")
        if "bank_details" in payload:
            contract.bank_details = payload.get("bank_details") or {}
        if "currency" in payload:
            contract.currency = payload["currency"]
        if "start_date" in payload:
            start_date = payload.get("start_date")
            if isinstance(start_date, str):
                start_date = datetime.fromisoformat(start_date)
            if start_date and start_date.tzinfo is None:
                start_date = start_date.replace(tzinfo=timezone.utc)
            contract.start_date = start_date
        if "end_date" in payload:
            end_date = payload.get("end_date")
            if isinstance(end_date, str):
                end_date = datetime.fromisoformat(end_date)
            if end_date and end_date.tzinfo is None:
                end_date = end_date.replace(tzinfo=timezone.utc)
            contract.end_date = end_date
        if legal is not None:
            contract.legal_name = legal.legal_name
            contract.legal_form = legal.legal_form
            contract.tax_id = legal.tax_id

        contract.updated_by_user_id = actor_user_id
        self._validate_contract_price_overlaps(contract)
        # New dates or a reactivation must not put two live contracts on one address at once.
        for address_id in self.contract_address_ids(contract.id):
            self._refuse_address_overlap(contract, address_id)
        db.session.flush()

        after = self._audit_snapshot(contract)
        changed = sorted(field for field in after if after[field] != before[field])
        if changed:
            # An end always changes `status` or `is_active`, so it is never an unchanged save.
            ended = was_live and not self._is_live_contract(contract)
            additional_data = {"changed_fields": changed, "actor_user_id": actor_user_id}
            if ended:
                exposure = self._end_exposure(contract)
                additional_data.update(
                    open_orders=len(exposure["open_orders"]),
                    open_reserves=len(exposure["open_reserves"]),
                    bound_addresses=len(exposure["bound_address_ids"]),
                    bank_transfer_subscriptions=len(exposure["bank_transfer_subscriptions"]),
                )
            audit_logger.log_event(
                event_type=AuditEventType.SETTINGS_CHANGED,
                action="corporate_contract_ended" if ended else "corporate_contract_updated",
                severity=AuditSeverity.MEDIUM,
                resource_type="corporate_contract",
                resource_id=str(contract.id),
                old_values={field: before[field] for field in changed if field in self.AUDIT_VALUE_FIELDS},
                new_values={field: after[field] for field in changed if field in self.AUDIT_VALUE_FIELDS},
                additional_data=additional_data,
            )
        return contract

    def get_loyalty_eligible_amount_for_order(self, order: Order) -> Decimal:
        """The amount an order's purchase AquaCoins are counted on (`loyalty_eligible_amount` over its stored lines)."""
        if not order:
            raise ValidationError("Order is required")

        order_items = list(getattr(order, "order_items", None) or [])
        return self.loyalty_eligible_amount(
            [(item.contract_id, item.total_price) for item in order_items], order.total_amount
        )

    def loyalty_eligible_amount(self, lines: List[Tuple[Optional[int], Any]], total_amount: Any) -> Decimal:
        """THE rule for the amount purchase AquaCoins are counted on, over ``(contract_id, total_price)`` lines: the
        order total when no line is under a contract, else the lines outside a contract or under a loyalty-eligible
        one. The award reads an order's stored lines; an order edit's preview reads the lines it projects."""
        if not lines:
            return Decimal("0.00")

        contract_ids = {contract_id for contract_id, _ in lines if contract_id}
        if not contract_ids:
            return Decimal(str(total_amount or 0))

        contract_flags = {
            contract_id: is_eligible
            for contract_id, is_eligible in db.session.query(
                CorporateContract.id,
                CorporateContract.is_loyalty_points_eligible,
            )
            .filter(CorporateContract.id.in_(contract_ids))
            .all()
        }

        eligible_amount = Decimal("0.00")
        for contract_id, total_price in lines:
            if not contract_id or contract_flags.get(contract_id, False):
                eligible_amount += Decimal(str(total_price or 0))

        return eligible_amount

    def upsert_contract_prices(
        self,
        contract_id: int,
        prices: List[Dict[str, Any]],
        actor_user_id: Optional[int] = None,
    ) -> List[CorporateContractProductPrice]:
        """Write each entry's two optional prices (spec 2026-10-09 §3.1, §6.1).

        A missing or null price means "catalogue price for that method" and is stored as NULL. An
        entry still carrying the retired single `unit_price` key is REFUSED: reading it as "both
        absent" would silently move the customer onto the catalogue.

        A cash-only product is sold on the cash rail alone (spec 2026-11-18 §6.8): its bank-transfer
        price is refused (CONTRACT_BANK_PRICE_CASH_ONLY), its cash price is kept, and its line is
        never prepayment eligible, whatever the entry says.

        Every entry's product is held first (`ProductService.hold_product_facts`, one statement, before any is read):
        a product save turning `cash_only` on, or moving the product into Accessories, judges this contract's rows
        (`_fact_change_blocker`), so whichever of the two comes second waits and reads what the first committed.
        """
        from business_app.services.product_service import ProductService

        contract = self.get_contract_by_id(contract_id)
        updated: List[CorporateContractProductPrice] = []
        ProductService.hold_product_facts(entry.get("product_id") for entry in prices or [])

        for entry in prices or []:
            product_id = entry.get("product_id")
            if not product_id:
                raise ValidationError("product_id is required for every price entry")
            if "unit_price" in entry:
                raise ValidationError(
                    "unit_price is no longer accepted: send business_account_unit_price and "
                    "cash_unit_price (either may be null for the catalogue price)"
                )
            product = Product.query.get(product_id)  # the held instance, from the identity map
            if not product:
                raise NotFoundError(f"Product {product_id} not found")
            business_account_unit_price = self._optional_contract_price(
                entry.get("business_account_unit_price"), "business_account_unit_price"
            )
            if product.cash_only and business_account_unit_price is not None:
                raise ValidationError(
                    f"{product.name} is sold for cash only, so it cannot have a bank-transfer price",
                    error_code="CONTRACT_BANK_PRICE_CASH_ONLY",
                    details={"product_id": product.id},
                )

            row = CorporateContractProductPrice.query.filter_by(
                contract_id=contract.id,
                product_id=product_id,
            ).first()
            if not row:
                row = CorporateContractProductPrice(
                    contract_id=contract.id,
                    product_id=product_id,
                )
                db.session.add(row)

            row.business_account_unit_price = business_account_unit_price
            row.cash_unit_price = self._optional_contract_price(entry.get("cash_unit_price"), "cash_unit_price")
            row.is_prepayment_eligible = bool(entry.get("is_prepayment_eligible", True)) and not product.cash_only
            row.is_active = bool(entry.get("is_active", True))
            row.notes = entry.get("notes")
            updated.append(row)

        self._validate_contract_price_overlaps(contract)
        db.session.flush()
        return updated

    @staticmethod
    def _optional_contract_price(value: Any, field_name: str) -> Optional[Decimal]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        try:
            price = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValidationError(f"{field_name} must be a number") from exc
        if price < 0:
            raise ValidationError(f"{field_name} cannot be negative")
        return price

    def _validate_contract_price_overlaps(self, contract: CorporateContract) -> None:
        preview = self.preview_contract_price_overlaps(
            contract_id=contract.id,
            user_id=contract.user_id,
            start_date=contract.start_date,
            end_date=contract.end_date,
            status=contract.status.value if contract.status else CorporateContractStatus.ACTIVE.value,
            is_active=contract.is_active,
            prices=[
                {
                    "product_id": row.product_id,
                    "is_active": row.is_active,
                }
                for row in contract.product_prices
            ],
            contract_number=contract.contract_number,
            contract_name=contract.name,
        )
        if preview["has_conflicts"]:
            first = preview["conflicts"][0]
            raise ValidationError(
                "Overlapping active contract coverage detected for "
                f"user {contract.user_id}, product {first['product_id']}, "
                f"contracts {contract.contract_number} and {first['conflicting_contract']['contract_number']}"
            )

    def _get_or_create_locked_account(self, contract_id: int) -> CorporatePrepaymentAccount:
        """The contract's prepayment account under its row lock, as the database holds it once locked.

        ``populate_existing``: a writer that loaded the account earlier in its transaction (the manual
        adjustment route reads the contract with its account first) would otherwise get its identity-map copy
        back after waiting on the lock, with the figures from before the writer it waited on, and post on top
        of them, erasing that writer's entry (a prepayment return's contract posting, or its undo).
        """
        account = (
            CorporatePrepaymentAccount.query.filter_by(contract_id=contract_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if account:
            return account

        account = CorporatePrepaymentAccount(
            contract_id=contract_id,
            is_active=True,
        )
        db.session.add(account)
        db.session.flush()
        return account

    def _get_or_create_locked_balance(self, account_id: int, product_id: int) -> CorporatePrepaymentBalance:
        balance = (
            CorporatePrepaymentBalance.query.filter_by(
                account_id=account_id,
                product_id=product_id,
            )
            .with_for_update()
            .first()
        )
        if balance:
            return balance

        balance = CorporatePrepaymentBalance(
            account_id=account_id,
            product_id=product_id,
            prepaid_units=Decimal("0.00"),
            reserved_units=Decimal("0.00"),
            consumed_units=Decimal("0.00"),
            is_active=True,
        )
        db.session.add(balance)
        db.session.flush()
        return balance

    def _get_contract_price_rows(
        self, contract_id: int, product_ids: List[int]
    ) -> Dict[int, CorporateContractProductPrice]:
        if not product_ids:
            return {}

        rows = (
            CorporateContractProductPrice.query.options(joinedload(CorporateContractProductPrice.product))
            .filter(
                CorporateContractProductPrice.contract_id == contract_id,
                CorporateContractProductPrice.product_id.in_(product_ids),
                CorporateContractProductPrice.is_active.is_(True),
            )
            .all()
        )
        return {row.product_id: row for row in rows}

    def _get_prepayment_lines_for_order(self, order_items: List[OrderItem]) -> List[Dict[str, Any]]:
        if not order_items:
            return []
        lines: List[Dict[str, Any]] = []

        for item in order_items:
            if not item.contract_id or not item.contract_product_price_id:
                continue

            price_row = (
                CorporateContractProductPrice.query.options(
                    joinedload(CorporateContractProductPrice.contract),
                    joinedload(CorporateContractProductPrice.product),
                )
                .filter_by(
                    id=item.contract_product_price_id,
                    contract_id=item.contract_id,
                )
                .first()
            )
            if not price_row or not price_row.is_active or not price_row.is_prepayment_eligible:
                continue

            units = Decimal(str(item.quantity or 0))
            if units <= 0:
                continue

            unit_price = Decimal(str(item.unit_price))
            lines.append(
                {
                    "order_item": item,
                    "price_row": price_row,
                    "contract_id": item.contract_id,
                    "product_id": item.product_id,
                    "units": units,
                    "unit_price": unit_price,
                    "amount": units * unit_price,
                }
            )

        return lines

    def _get_order_reserve_entries(self, order_id: int) -> List[CorporatePrepaymentLedger]:
        return (
            CorporatePrepaymentLedger.query.filter(
                CorporatePrepaymentLedger.order_id == order_id,
                CorporatePrepaymentLedger.event_type == CorporatePrepaymentEventType.RESERVE,
            )
            .order_by(CorporatePrepaymentLedger.id.asc())
            .all()
        )

    def _get_order_reserve_entries_for_contract(
        self, order_id: int, contract_id: int
    ) -> List[CorporatePrepaymentLedger]:
        return (
            CorporatePrepaymentLedger.query.filter(
                CorporatePrepaymentLedger.order_id == order_id,
                CorporatePrepaymentLedger.contract_id == contract_id,
                CorporatePrepaymentLedger.event_type == CorporatePrepaymentEventType.RESERVE,
            )
            .order_by(CorporatePrepaymentLedger.id.asc())
            .all()
        )

    @staticmethod
    def reserve_fate(reserve_entry: CorporatePrepaymentLedger) -> ReserveFate:
        rid = reserve_entry.id
        keys = {
            "consume": f"consume:reserve:{rid}",
            "release": f"release:reserve:{rid}",
            "reversal": f"reverse:reserve:{rid}",
        }
        rows = CorporatePrepaymentLedger.query.filter(
            CorporatePrepaymentLedger.idempotency_key.in_(list(keys.values()))
        ).all()
        by_key = {row.idempotency_key: row for row in rows}
        return ReserveFate(**{field: by_key.get(key) for field, key in keys.items()})

    @staticmethod
    def _get_order_item_reserve_entries(order_item_id: int) -> List[CorporatePrepaymentLedger]:
        return (
            CorporatePrepaymentLedger.query.filter(
                CorporatePrepaymentLedger.order_item_id == order_item_id,
                CorporatePrepaymentLedger.event_type == CorporatePrepaymentEventType.RESERVE,
            )
            .order_by(CorporatePrepaymentLedger.id.asc())
            .all()
        )

    def reserve_for_order(self, order_id: int, actor_user_id: Optional[int] = None) -> List[CorporatePrepaymentLedger]:
        order = Order.query.options(
            joinedload(Order.order_items).joinedload(OrderItem.product),
            joinedload(Order.user),
        ).get(order_id)
        if not order:
            raise NotFoundError("Order not found")
        # Prepayment settlement (reserve → consume → release) is gated on payment
        # method ONLY for workplace (non-grocery) entities: a workplace cash/card
        # order must not draw down prepaid units. Grocery-store users are exempt —
        # their AMOUNT contracts already early-return below, and legacy grocery
        # UNITS-mode contracts intentionally fund prepaid units from cash on
        # delivery (reserve → consume → topup_from_cash_collection).
        order_user = order.user
        order_method = order.payment_method
        order_method_value = order_method.value if hasattr(order_method, "value") else order_method
        if (
            not (order_user and order_user.is_grocery_store)
            and order_method_value != PaymentMethod.BUSINESS_ACCOUNT.value
        ):
            return []
        # A grocery-store order placed under an AMOUNT-mode contract skips
        # per-product unit reservation; money debt is posted at delivery via
        # charge_on_delivery. Legacy grocery-store users still on a UNITS-mode
        # (bottle) contract fall through to the normal reservation path.
        if order.user and order.user.is_grocery_store and self.amount_contract_for_order(order):
            return []
        lines = self._get_prepayment_lines_for_order(order.order_items)
        if not lines:
            return []

        ledger_entries: List[CorporatePrepaymentLedger] = []
        total_reserved_units = Decimal("0.00")
        contract_totals: Dict[int, Decimal] = {}

        for line in lines:
            order_item = line["order_item"]
            item_reserves = self._get_order_item_reserve_entries(order_item.id)
            # The item's live reserve (open or consumed) is the idempotent answer. A dead one (released by a
            # pre-delivery edit) holds nothing, so the item is reserved afresh under the next generation key.
            existing = next((entry for entry in item_reserves if not self.reserve_fate(entry).is_dead), None)
            base_key = f"reserve:order_item:{order_item.id}"
            # Count the keys taken, not the item's rows: an edit that removes a line nulls its rows' order_item_id.
            taken = CorporatePrepaymentLedger.query.filter(
                or_(
                    CorporatePrepaymentLedger.idempotency_key == base_key,
                    CorporatePrepaymentLedger.idempotency_key.like(f"{base_key}:%"),
                )
            ).count()
            idempotency_key = base_key if taken == 0 else f"{base_key}:{taken + 1}"
            if existing:
                ledger_entries.append(existing)
                total_reserved_units += Decimal(str(existing.units or 0))
                contract_totals[existing.contract_id] = contract_totals.get(
                    existing.contract_id, Decimal("0.00")
                ) + Decimal(str(existing.units or 0))
                continue

            account = self._get_or_create_locked_account(line["contract_id"])
            balance = self._get_or_create_locked_balance(account.id, line["product_id"])
            balance.reserved_units = Decimal(str(balance.reserved_units or 0)) + line["units"]
            contract = line["price_row"].contract

            ledger_entry = CorporatePrepaymentLedger(
                contract_id=line["contract_id"],
                account_id=account.id,
                balance_id=balance.id,
                product_id=line["product_id"],
                order_id=order.id,
                order_item_id=order_item.id,
                actor_user_id=actor_user_id,
                event_type=CorporatePrepaymentEventType.RESERVE,
                units=line["units"],
                unit_price_snapshot=line["unit_price"],
                amount=line["amount"],
                currency=contract.currency,
                notes="Reserved product units on order creation",
                idempotency_key=idempotency_key,
                entry_metadata={
                    "order_number": order.order_number,
                    "product_name": getattr(order_item.product, "name", None),
                },
            )
            db.session.add(ledger_entry)
            ledger_entries.append(ledger_entry)
            total_reserved_units += line["units"]
            contract_totals[line["contract_id"]] = (
                contract_totals.get(line["contract_id"], Decimal("0.00")) + line["units"]
            )

        db.session.flush()
        for contract_id, reserved_units in contract_totals.items():
            audit_logger.log_event(
                event_type=AuditEventType.ORDER_UPDATED,
                action="corporate_prepayment_reserved",
                severity=AuditSeverity.MEDIUM,
                resource_type="corporate_contract",
                resource_id=str(contract_id),
                additional_data={
                    "order_id": order.id,
                    "reserved_units": float(reserved_units),
                    "reserved_products": len([entry for entry in ledger_entries if entry.contract_id == contract_id]),
                },
            )
        return ledger_entries

    def consume_for_order(
        self,
        order_id: int,
        delivery_id: Optional[int] = None,
        actor_user_id: Optional[int] = None,
    ) -> List[CorporatePrepaymentLedger]:
        reserve_entries = self._get_order_reserve_entries(order_id)
        if not reserve_entries:
            return []

        ledger_entries: List[CorporatePrepaymentLedger] = []
        total_consumed_units = Decimal("0.00")

        for reserve_entry in reserve_entries:
            fate = self.reserve_fate(reserve_entry)
            if fate.consume is not None:
                ledger_entries.append(fate.consume)
                total_consumed_units += Decimal(str(fate.consume.units or 0))
                continue
            if fate.is_dead:
                # Released, or reversed by a move off business_account: the contract no longer pays for it.
                continue
            idempotency_key = f"consume:reserve:{reserve_entry.id}"

            balance = CorporatePrepaymentBalance.query.filter_by(id=reserve_entry.balance_id).with_for_update().first()
            if not balance:
                raise NotFoundError("Corporate prepayment balance not found")

            units = Decimal(str(reserve_entry.units or 0))
            balance.reserved_units = max(Decimal("0.00"), Decimal(str(balance.reserved_units or 0)) - units)
            balance.consumed_units = Decimal(str(balance.consumed_units or 0)) + units

            ledger_entry = CorporatePrepaymentLedger(
                contract_id=reserve_entry.contract_id,
                account_id=reserve_entry.account_id,
                balance_id=reserve_entry.balance_id,
                product_id=reserve_entry.product_id,
                order_id=order_id,
                order_item_id=reserve_entry.order_item_id,
                delivery_id=delivery_id,
                actor_user_id=actor_user_id,
                event_type=CorporatePrepaymentEventType.CONSUME,
                units=units,
                unit_price_snapshot=reserve_entry.unit_price_snapshot,
                amount=reserve_entry.amount,
                currency=reserve_entry.currency,
                notes="Consumed reserved product units on successful delivery",
                idempotency_key=idempotency_key,
                entry_metadata={"source_reserve_entry_id": reserve_entry.id},
            )
            db.session.add(ledger_entry)
            ledger_entries.append(ledger_entry)
            total_consumed_units += units

        db.session.flush()
        if not ledger_entries:
            return []

        audit_logger.log_event(
            event_type=AuditEventType.ORDER_DELIVERED,
            action="corporate_prepayment_consumed",
            severity=AuditSeverity.MEDIUM,
            resource_type="corporate_contract",
            resource_id=str(reserve_entries[0].contract_id),
            additional_data={
                "order_id": order_id,
                "delivery_id": delivery_id,
                "consumed_units": float(total_consumed_units),
                "consumed_products": len(ledger_entries),
            },
        )
        return ledger_entries

    def release_for_order(
        self,
        order_id: int,
        reason: Optional[str] = None,
        actor_user_id: Optional[int] = None,
    ) -> List[CorporatePrepaymentLedger]:
        reserve_entries = self._get_order_reserve_entries(order_id)
        if not reserve_entries:
            return []

        ledger_entries: List[CorporatePrepaymentLedger] = []

        for reserve_entry in reserve_entries:
            fate = self.reserve_fate(reserve_entry)
            if fate.consume is not None:
                continue
            if fate.release is not None:
                ledger_entries.append(fate.release)
                continue
            if fate.reversal is not None:
                # Already handed back by a move off business_account; releasing again would double-decrement.
                continue

            idempotency_key = f"release:reserve:{reserve_entry.id}"

            balance = CorporatePrepaymentBalance.query.filter_by(id=reserve_entry.balance_id).with_for_update().first()
            if not balance:
                raise NotFoundError("Corporate prepayment balance not found")

            units = Decimal(str(reserve_entry.units or 0))
            balance.reserved_units = max(Decimal("0.00"), Decimal(str(balance.reserved_units or 0)) - units)

            ledger_entry = CorporatePrepaymentLedger(
                contract_id=reserve_entry.contract_id,
                account_id=reserve_entry.account_id,
                balance_id=reserve_entry.balance_id,
                product_id=reserve_entry.product_id,
                order_id=order_id,
                order_item_id=reserve_entry.order_item_id,
                actor_user_id=actor_user_id,
                event_type=CorporatePrepaymentEventType.RELEASE,
                units=units,
                unit_price_snapshot=reserve_entry.unit_price_snapshot,
                amount=reserve_entry.amount,
                currency=reserve_entry.currency,
                notes=reason or "Released reserved product units on order cancellation",
                idempotency_key=idempotency_key,
                entry_metadata={"source_reserve_entry_id": reserve_entry.id},
            )
            db.session.add(ledger_entry)
            ledger_entries.append(ledger_entry)

        db.session.flush()
        return ledger_entries

    def reverse_order_prepayment(
        self,
        order_id: int,
        reason: Optional[str] = None,
        actor_user_id: Optional[int] = None,
    ) -> List[CorporatePrepaymentLedger]:
        """Return an order's prepayment settlement to availability.

        For each RESERVE row of the order: if it was CONSUMEd, post an
        ADJUSTMENT that decrements ``consumed_units`` (raising available_units);
        if it is still an open reserve, decrement ``reserved_units``. Idempotent:
        one reversal per reserve/consume row (guarded by a ``reverse:*`` key).
        No-op when the order has no reserve entries (e.g. cash orders, grocery).

        Used by the payment-method edit when moving OUT of business_account.
        """
        reserve_entries = self._get_order_reserve_entries(order_id)
        if not reserve_entries:
            return []

        ledger_entries: List[CorporatePrepaymentLedger] = []
        for reserve_entry in reserve_entries:
            fate = self.reserve_fate(reserve_entry)
            consume_row = fate.consume

            if consume_row is not None:
                idempotency_key = f"reverse:consume:{consume_row.id}"
                if CorporatePrepaymentLedger.query.filter_by(idempotency_key=idempotency_key).first():
                    continue
                balance = (
                    CorporatePrepaymentBalance.query.filter_by(id=consume_row.balance_id).with_for_update().first()
                )
                if not balance:
                    raise NotFoundError("Corporate prepayment balance not found")
                units = Decimal(str(consume_row.units or 0))
                balance.consumed_units = max(Decimal("0.00"), Decimal(str(balance.consumed_units or 0)) - units)
                ledger_entries.append(
                    self._add_reversal_ledger(
                        source=consume_row,
                        units=units,
                        order_id=order_id,
                        actor_user_id=actor_user_id,
                        idempotency_key=idempotency_key,
                        notes=reason or "Reversed consumed units on payment-method change",
                        metadata_key="reversal_of_consume_entry_id",
                    )
                )
                continue

            # No consume: reverse the still-open reserve (mirror release_for_order).
            if fate.is_dead:
                continue
            idempotency_key = f"reverse:reserve:{reserve_entry.id}"
            balance = CorporatePrepaymentBalance.query.filter_by(id=reserve_entry.balance_id).with_for_update().first()
            if not balance:
                raise NotFoundError("Corporate prepayment balance not found")
            units = Decimal(str(reserve_entry.units or 0))
            balance.reserved_units = max(Decimal("0.00"), Decimal(str(balance.reserved_units or 0)) - units)
            ledger_entries.append(
                self._add_reversal_ledger(
                    source=reserve_entry,
                    units=units,
                    order_id=order_id,
                    actor_user_id=actor_user_id,
                    idempotency_key=idempotency_key,
                    notes=reason or "Reversed reserved units on payment-method change",
                    metadata_key="reversal_of_reserve_entry_id",
                )
            )

        db.session.flush()
        return ledger_entries

    def _add_reversal_ledger(
        self,
        *,
        source: CorporatePrepaymentLedger,
        units: Decimal,
        order_id: int,
        actor_user_id: Optional[int],
        idempotency_key: str,
        notes: str,
        metadata_key: str,
    ) -> CorporatePrepaymentLedger:
        entry = CorporatePrepaymentLedger(
            contract_id=source.contract_id,
            account_id=source.account_id,
            balance_id=source.balance_id,
            product_id=source.product_id,
            order_id=order_id,
            order_item_id=source.order_item_id,
            actor_user_id=actor_user_id,
            event_type=CorporatePrepaymentEventType.ADJUSTMENT,
            units=units,
            unit_price_snapshot=source.unit_price_snapshot,
            amount=source.amount,
            currency=source.currency,
            notes=notes,
            idempotency_key=idempotency_key,
            entry_metadata={metadata_key: source.id, "kind": "payment_method_reversal"},
        )
        db.session.add(entry)
        return entry

    def get_active_amount_contract_for_user(
        self,
        user_id: int,
        effective_at: Optional[datetime] = None,
    ) -> Optional[CorporateContract]:
        """Return the user's single active AMOUNT-mode contract, if any.

        Grocery-store users are expected to have at most one active AMOUNT
        contract. Returns None if the user has no eligible contract.
        """
        contracts = self.list_active_contracts_for_user(user_id=user_id, effective_at=effective_at)
        amount_contracts = [c for c in contracts if c.tracking_mode == CorporateContractTrackingMode.AMOUNT]
        if not amount_contracts:
            return None
        if len(amount_contracts) > 1:
            raise ValidationError(
                f"User {user_id} has multiple active AMOUNT-mode contracts; resolve before continuing.",
                error_code="CONTRACT_AMOUNT_MODE_AMBIGUOUS",
            )
        return amount_contracts[0]

    def _require_amount_contract(self, contract: CorporateContract) -> None:
        if contract.tracking_mode != CorporateContractTrackingMode.AMOUNT:
            raise ValidationError(f"Contract {contract.id} is not configured for money-mode tracking.")

    def charge_on_delivery(
        self,
        order: Order,
        delivery_id: Optional[int] = None,
        actor_user_id: Optional[int] = None,
    ) -> Optional[CorporatePrepaymentLedger]:
        """Post a CHARGE ledger entry on delivery against the order's own AMOUNT-mode contract.

        None when the order was not placed under one (a delivery to an address no contract covers, spec 2026-12-07
        §3): its money is the customer's own. Idempotent: a second call for the same order returns the existing entry.
        """
        if not order:
            raise ValidationError("Order is required")

        user = order.user or User.query.get(order.user_id)
        if not user or not user.is_grocery_store:
            return None

        contract = self.amount_contract_for_order(order)
        if contract is None:
            return None

        idempotency_key = f"charge:order:{order.id}"
        existing = CorporatePrepaymentLedger.query.filter_by(idempotency_key=idempotency_key).first()
        if existing:
            return existing

        amount = Decimal(str(order.total_amount or 0))
        if amount <= 0:
            return None

        account = self._get_or_create_locked_account(contract.id)
        now = datetime.now(timezone.utc)
        account.outstanding_amount = Decimal(str(account.outstanding_amount or 0)) + amount
        account.lifetime_charged = Decimal(str(account.lifetime_charged or 0)) + amount
        account.last_charged_at = now

        ledger_entry = CorporatePrepaymentLedger(
            contract_id=contract.id,
            account_id=account.id,
            balance_id=None,
            product_id=None,
            order_id=order.id,
            order_item_id=None,
            delivery_id=delivery_id,
            actor_user_id=actor_user_id,
            event_type=CorporatePrepaymentEventType.CHARGE,
            units=None,
            unit_price_snapshot=None,
            amount=amount,
            currency=contract.currency,
            notes="Order delivered (grocery store charge)",
            idempotency_key=idempotency_key,
            entry_metadata={
                "order_number": order.order_number,
                "outstanding_after": float(account.outstanding_amount),
            },
        )
        db.session.add(ledger_entry)
        db.session.flush()

        audit_logger.log_event(
            event_type=AuditEventType.ORDER_DELIVERED,
            action="grocery_debt_charged",
            severity=AuditSeverity.MEDIUM,
            resource_type="corporate_contract",
            resource_id=str(contract.id),
            additional_data={
                "order_id": order.id,
                "delivery_id": delivery_id,
                "amount": float(amount),
                "outstanding_after": float(account.outstanding_amount),
            },
        )
        return ledger_entry

    REPRICE_TRUE_UP_KIND = "reprice_true_up"

    def true_up_order_charge(
        self,
        order: Order,
        *,
        actor_user_id: Optional[int] = None,
        reason: Optional[str] = None,
    ) -> Optional[CorporatePrepaymentLedger]:
        """Keep a delivered grocery order's AMOUNT-mode charge equal to its total (spec 2026-10-09 §5.3).

        `charge_on_delivery` posts the order total once, at delivery. A later re-price changes the
        total, so this posts the difference as an order-linked ADJUSTMENT and moves
        `outstanding_amount` / `lifetime_charged` with it. Idempotent by construction: it compares
        what the order has been charged with its total and posts nothing when they agree. No-op for
        an order that was never charged.
        """
        rows = CorporatePrepaymentLedger.query.filter(
            CorporatePrepaymentLedger.order_id == order.id,
            CorporatePrepaymentLedger.event_type.in_(
                [CorporatePrepaymentEventType.CHARGE, CorporatePrepaymentEventType.ADJUSTMENT]
            ),
        ).all()
        charge = next((row for row in rows if row.event_type == CorporatePrepaymentEventType.CHARGE), None)
        if charge is None:
            return None

        # "Charged" = the CHARGE plus only the true-ups posted here, on the same contract. Collection
        # and payment-method reversals are ADJUSTMENTs on the order too, but they move other money.
        entries = [
            row
            for row in rows
            if row.contract_id == charge.contract_id
            and (row.id == charge.id or (row.entry_metadata or {}).get("kind") == self.REPRICE_TRUE_UP_KIND)
        ]

        charged = sum((Decimal(str(entry.amount or 0)) for entry in entries), Decimal("0.00"))
        delta = Decimal(str(order.total_amount or 0)) - charged
        if delta == 0:
            return None

        account = self._get_or_create_locked_account(charge.contract_id)
        account.outstanding_amount = Decimal(str(account.outstanding_amount or 0)) + delta
        account.lifetime_charged = Decimal(str(account.lifetime_charged or 0)) + delta

        entry = CorporatePrepaymentLedger(
            contract_id=charge.contract_id,
            account_id=account.id,
            balance_id=None,
            product_id=None,
            order_id=order.id,
            actor_user_id=actor_user_id,
            event_type=CorporatePrepaymentEventType.ADJUSTMENT,
            units=None,
            unit_price_snapshot=None,
            amount=delta,
            currency=charge.currency,
            notes=reason or "Order re-priced after delivery (payment method change)",
            idempotency_key=f"reprice:order:{order.id}:{len(entries)}",
            entry_metadata={
                "kind": self.REPRICE_TRUE_UP_KIND,
                "order_number": order.order_number,
                "outstanding_after": float(account.outstanding_amount),
            },
        )
        db.session.add(entry)
        db.session.flush()
        return entry

    def record_money_collection(
        self,
        contract: CorporateContract,
        amount: Decimal,
        *,
        source: Optional[str] = None,
        order_id: Optional[int] = None,
        delivery_id: Optional[int] = None,
        cash_event_id: Optional[int] = None,
        payment_id: Optional[int] = None,
        actor_user_id: Optional[int] = None,
        notes: Optional[str] = None,
    ) -> Optional[CorporatePrepaymentLedger]:
        """Post a COLLECT ledger entry against an AMOUNT-mode contract.

        Idempotent. Drives outstanding_amount down (and into negative/credit
        territory if collected total exceeds lifetime charges).
        """
        self._require_amount_contract(contract)
        amount_decimal = Decimal(str(amount or 0))
        if amount_decimal <= 0:
            return None

        # Idempotency key prefers payment_id (electronic settlement) over
        # cash_event_id when present; otherwise tag by order. A residual
        # collection (no order_id) gets a unique cash_event-only key so the
        # residual posts exactly once per cash event.
        if payment_id is not None:
            idempotency_key = f"collect:payment:{payment_id}"
        elif cash_event_id is not None and order_id is not None:
            idempotency_key = f"collect:cash_event:{cash_event_id}:order:{order_id}"
        elif cash_event_id is not None:
            idempotency_key = f"collect:cash_event:{cash_event_id}:residual"
        elif order_id is not None:
            idempotency_key = f"collect:order:{order_id}:adhoc:{datetime.now(timezone.utc).timestamp()}"
        else:
            idempotency_key = f"collect:contract:{contract.id}:adhoc:{datetime.now(timezone.utc).timestamp()}"

        existing = CorporatePrepaymentLedger.query.filter_by(idempotency_key=idempotency_key).first()
        if existing:
            return existing

        account = self._get_or_create_locked_account(contract.id)
        now = datetime.now(timezone.utc)
        account.outstanding_amount = Decimal(str(account.outstanding_amount or 0)) - amount_decimal
        account.lifetime_collected = Decimal(str(account.lifetime_collected or 0)) + amount_decimal
        account.last_collected_at = now

        ledger_entry = CorporatePrepaymentLedger(
            contract_id=contract.id,
            account_id=account.id,
            balance_id=None,
            product_id=None,
            order_id=order_id,
            order_item_id=None,
            delivery_id=delivery_id,
            actor_user_id=actor_user_id,
            event_type=CorporatePrepaymentEventType.COLLECT,
            units=None,
            unit_price_snapshot=None,
            amount=amount_decimal,
            currency=contract.currency,
            notes=notes or "Cash/card collected against grocery store debt",
            idempotency_key=idempotency_key,
            entry_metadata={
                "source": source,
                "cash_event_id": cash_event_id,
                "payment_id": payment_id,
                "outstanding_after": float(account.outstanding_amount),
            },
        )
        db.session.add(ledger_entry)
        db.session.flush()

        audit_logger.log_event(
            event_type=AuditEventType.PAYMENT_PROCESSED,
            action="grocery_debt_collected",
            severity=AuditSeverity.MEDIUM,
            resource_type="corporate_contract",
            resource_id=str(contract.id),
            additional_data={
                "amount": float(amount_decimal),
                "source": source,
                "order_id": order_id,
                "delivery_id": delivery_id,
                "cash_event_id": cash_event_id,
                "payment_id": payment_id,
                "outstanding_after": float(account.outstanding_amount),
            },
        )
        return ledger_entry

    def _require_units_contract(self, contract: CorporateContract) -> None:
        if contract.tracking_mode != CorporateContractTrackingMode.UNITS:
            raise ValidationError(f"Contract {contract.id} is not configured for units-mode tracking.")

    def topup_from_cash_collection(
        self,
        contract: CorporateContract,
        *,
        order_id: int,
        cash_event_id: Optional[int] = None,
        payment_id: Optional[int] = None,
        collected_amount: Decimal,
        delivery_id: Optional[int] = None,
        actor_user_id: Optional[int] = None,
        source: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> List[CorporatePrepaymentLedger]:
        """Mirror cash/payment collected for an order onto a legacy UNITS-mode grocery contract.

        Funds ``prepaid_units`` to cover the order's reserved/consumed units, scaled by
        the fraction of the order's contract value that ``collected_amount`` represents.
        Works in both windows:
          * pre-delivery  -> tops up against still-open RESERVE entries (the fix)
          * post-delivery -> tops up against CONSUME entries (unchanged behavior)

        Idempotent per (settlement ref, line), where the settlement ref is the
        cash_event_id if given, else the payment_id. Cumulatively capped per
        (order, balance) so repeated partial payments never fund more than the
        reserved units. Returns existing entries on repost and an empty list when
        there is nothing to fund (including when neither cash_event_id nor
        payment_id is provided).
        """
        self._require_units_contract(contract)

        collected = Decimal(str(collected_amount or 0))
        if collected <= 0:
            return []

        if cash_event_id is not None:
            settlement_ref = f"cash_event:{cash_event_id}"
        elif payment_id is not None:
            settlement_ref = f"payment:{payment_id}"
        else:
            return []

        reserve_entries = self._get_order_reserve_entries_for_contract(order_id, contract.id)
        if not reserve_entries:
            return []

        # Per-balance funding ceiling AND the funding denominator both come from the
        # SAME surviving (non-released) set: a reserve that was released-and-not-
        # consumed (e.g. a line removed by a pre-delivery order edit, which runs
        # release_for_order then reserve_for_order, leaving old-released +
        # new-open reserves under one order+contract) is excluded from both. Two
        # order items of the same product share one prepayment balance (one
        # RESERVE row each), so the ceiling must be the SUM of their reserved
        # units, not a single line's — otherwise the second line sees the first
        # line's topup as "already funded" and under-funds. Likewise, if the
        # denominator counted released-not-consumed lines it would be larger than
        # the fundable set, making funded_fraction too small and under-funding the
        # surviving line after an edit-after-payment.
        balance_target_units: Dict[int, Decimal] = {}
        total_contract_amount = Decimal("0.00")
        fates = {entry.id: self.reserve_fate(entry) for entry in reserve_entries}
        for entry in reserve_entries:
            fate = fates[entry.id]
            if fate.is_dead:
                continue
            src = fate.consume or entry
            total_contract_amount += Decimal(str(src.amount or 0))
            if src.balance_id is None:
                continue
            balance_target_units[src.balance_id] = balance_target_units.get(src.balance_id, Decimal("0.00")) + Decimal(
                str(src.units or 0)
            )

        if total_contract_amount <= 0:
            return []

        funded_fraction = min(Decimal("1"), collected / total_contract_amount)

        account = self._get_or_create_locked_account(contract.id)
        now = datetime.now(timezone.utc)
        ledger_entries: List[CorporatePrepaymentLedger] = []
        total_topped_up_units = Decimal("0.00")
        new_entry_count = 0

        for reserve_entry in reserve_entries:
            fate = fates[reserve_entry.id]
            consume_entry = fate.consume
            if fate.is_dead:
                # Line cancelled or moved off the contract before delivery -> nothing to fund.
                continue

            # Fund against the settled CONSUME row when present, else the open reserve.
            source_entry = consume_entry or reserve_entry
            if consume_entry is not None:
                idempotency_key = f"topup:{settlement_ref}:consume:{consume_entry.id}"
                metadata_source_key = "source_consume_entry_id"
            else:
                idempotency_key = f"topup:{settlement_ref}:reserve:{reserve_entry.id}"
                metadata_source_key = "source_reserve_entry_id"

            existing = CorporatePrepaymentLedger.query.filter_by(idempotency_key=idempotency_key).first()
            if existing:
                ledger_entries.append(existing)
                continue

            line_units = Decimal(str(source_entry.units or 0))
            if line_units <= 0:
                continue

            balance = CorporatePrepaymentBalance.query.filter_by(id=source_entry.balance_id).with_for_update().first()
            if not balance:
                raise NotFoundError("Corporate prepayment balance not found")

            # Cumulative cap: never fund this (order, balance) beyond its reserved units,
            # even across multiple partial payments (each its own cash event).
            already_funded = Decimal(
                str(
                    db.session.query(func.coalesce(func.sum(CorporatePrepaymentLedger.units), 0))
                    .filter(
                        CorporatePrepaymentLedger.order_id == order_id,
                        CorporatePrepaymentLedger.balance_id == source_entry.balance_id,
                        CorporatePrepaymentLedger.event_type == CorporatePrepaymentEventType.TOPUP,
                    )
                    .scalar()
                    or 0
                )
            )
            balance_ceiling = balance_target_units.get(source_entry.balance_id, line_units)
            remaining = balance_ceiling - already_funded
            if remaining <= 0:
                continue

            topup_units = min(line_units * funded_fraction, remaining).quantize(Decimal("0.01"))
            if topup_units <= 0:
                continue

            balance.prepaid_units = Decimal(str(balance.prepaid_units or 0)) + topup_units
            balance.last_topup_at = now

            unit_price = (
                Decimal(str(source_entry.unit_price_snapshot)) if source_entry.unit_price_snapshot is not None else None
            )
            amount = (topup_units * unit_price) if unit_price is not None else None

            ledger_entry = CorporatePrepaymentLedger(
                contract_id=contract.id,
                account_id=account.id,
                balance_id=source_entry.balance_id,
                product_id=source_entry.product_id,
                order_id=order_id,
                order_item_id=source_entry.order_item_id,
                delivery_id=delivery_id,
                actor_user_id=actor_user_id,
                event_type=CorporatePrepaymentEventType.TOPUP,
                units=topup_units,
                unit_price_snapshot=unit_price,
                amount=amount,
                currency=source_entry.currency,
                notes=notes or "Auto topup from cash collection (legacy UNITS-mode grocery)",
                idempotency_key=idempotency_key,
                entry_metadata={
                    "auto_topup": True,
                    "source": source,
                    "cash_event_id": cash_event_id,
                    "payment_id": payment_id,
                    metadata_source_key: source_entry.id,
                    "funded_fraction": float(funded_fraction),
                },
            )
            db.session.add(ledger_entry)
            ledger_entries.append(ledger_entry)
            total_topped_up_units += topup_units
            new_entry_count += 1

        if new_entry_count:
            account.last_topup_at = now
        db.session.flush()

        if new_entry_count:
            audit_logger.log_event(
                event_type=AuditEventType.PAYMENT_PROCESSED,
                action="corporate_units_auto_topup_from_cash",
                severity=AuditSeverity.MEDIUM,
                resource_type="corporate_contract",
                resource_id=str(contract.id),
                additional_data={
                    "order_id": order_id,
                    "delivery_id": delivery_id,
                    "cash_event_id": cash_event_id,
                    "payment_id": payment_id,
                    "source": source,
                    "topup_entry_count": new_entry_count,
                    "total_units": float(total_topped_up_units),
                    "funded_fraction": float(funded_fraction),
                },
            )

        return ledger_entries

    def settle_order_collection(
        self,
        *,
        user: User,
        order_id: Optional[int],
        collected_amount: Decimal,
        source: Optional[str] = None,
        cash_event_id: Optional[int] = None,
        payment_id: Optional[int] = None,
        delivery_id: Optional[int] = None,
        actor_user_id: Optional[int] = None,
        notes: Optional[str] = None,
    ) -> None:
        """Mirror a recorded customer collection onto the user's corporate contract.

        Single entry point (SSOT) for reflecting cash/card collected against an order
        onto the grocery-store contract ledger. AMOUNT-mode contracts receive a COLLECT
        (money debt down); legacy UNITS-mode contracts receive amount-scaled TOPUP
        entries against the order's reserved/consumed units. No-op for non-grocery
        users, non-positive amounts, or UNITS settlement without an order context.
        """
        amount = Decimal(str(collected_amount or 0))
        if not user or not user.is_grocery_store or amount <= 0:
            return

        # Money paid against an order goes to the contract that order was placed under (none for a delivery to an
        # address no contract covers); money not tied to an order is the account's (spec 2026-12-07 §3).
        if order_id is not None:
            amount_contract = self.amount_contract_for_order(db.session.get(Order, order_id))
        else:
            amount_contract = self.get_active_amount_contract_for_user(user.id)
        if amount_contract:
            self.record_money_collection(
                contract=amount_contract,
                amount=amount,
                source=source,
                order_id=order_id,
                delivery_id=delivery_id,
                cash_event_id=cash_event_id,
                payment_id=payment_id,
                actor_user_id=actor_user_id,
                notes=notes,
            )
            return

        if order_id is None:
            return

        contract_ids = {
            row.contract_id
            for row in OrderItem.query.filter(
                OrderItem.order_id == order_id,
                OrderItem.contract_id.isnot(None),
            ).all()
        }
        if not contract_ids:
            return

        units_contracts = CorporateContract.query.filter(
            CorporateContract.id.in_(contract_ids),
            CorporateContract.tracking_mode == CorporateContractTrackingMode.UNITS,
        ).all()
        for units_contract in units_contracts:
            self.topup_from_cash_collection(
                contract=units_contract,
                order_id=order_id,
                cash_event_id=cash_event_id,
                payment_id=payment_id,
                collected_amount=amount,
                delivery_id=delivery_id,
                actor_user_id=actor_user_id,
                source=source,
                notes=notes,
            )

    def reverse_order_collection(
        self,
        *,
        cash_event_id: int,
        actor_user_id: Optional[int] = None,
        reason: Optional[str] = None,
    ) -> List[CorporatePrepaymentLedger]:
        """Reverse whatever ``settle_order_collection`` posted for a cash event.

        Symmetric inverse of ``settle_order_collection``, discovered via the
        deterministic cash-event idempotency keys the forward path stamps:
          * AMOUNT-mode COLLECT rows -> money debt restored (outstanding back up,
            lifetime_collected back down) via a linking ADJUSTMENT.
          * legacy UNITS-mode TOPUP rows -> ``prepaid_units`` clawed back via a
            *negative-units* TOPUP, so ``topup_from_cash_collection``'s cumulative
            cap (which sums TOPUP units per order+balance) nets to zero and a
            corrected re-collection can fund up to the ceiling again.

        Idempotent — one reversal per source row (guarded by a ``reverse:*`` key).
        No-op when the cash event posted nothing (non-grocery customers, zero
        amounts). Called by ``CashCollectionService.reverse_collection_event`` so an
        admin collected-cash correction unwinds the contract mirror before the
        replacement re-posts the corrected amount.
        """
        if cash_event_id is None:
            return []

        reversals: List[CorporatePrepaymentLedger] = []

        collect_rows = CorporatePrepaymentLedger.query.filter(
            CorporatePrepaymentLedger.event_type == CorporatePrepaymentEventType.COLLECT,
            CorporatePrepaymentLedger.idempotency_key.like(f"collect:cash_event:{cash_event_id}:%"),
        ).all()
        for row in collect_rows:
            entry = self._reverse_money_collection_entry(row, actor_user_id=actor_user_id, reason=reason)
            if entry is not None:
                reversals.append(entry)

        topup_rows = CorporatePrepaymentLedger.query.filter(
            CorporatePrepaymentLedger.event_type == CorporatePrepaymentEventType.TOPUP,
            CorporatePrepaymentLedger.idempotency_key.like(f"topup:cash_event:{cash_event_id}:%"),
        ).all()
        for row in topup_rows:
            entry = self._reverse_topup_entry(row, actor_user_id=actor_user_id, reason=reason)
            if entry is not None:
                reversals.append(entry)

        db.session.flush()
        return reversals

    def _reverse_money_collection_entry(
        self,
        source: CorporatePrepaymentLedger,
        *,
        actor_user_id: Optional[int],
        reason: Optional[str],
    ) -> Optional[CorporatePrepaymentLedger]:
        """Undo one AMOUNT-mode COLLECT row (inverse of ``record_money_collection``)."""
        idempotency_key = self._collect_reversal_key(source.id)
        if CorporatePrepaymentLedger.query.filter_by(idempotency_key=idempotency_key).first():
            return None

        amount = Decimal(str(source.amount or 0))
        account = self._get_or_create_locked_account(source.contract_id)
        account.outstanding_amount = Decimal(str(account.outstanding_amount or 0)) + amount
        account.lifetime_collected = max(Decimal("0.00"), Decimal(str(account.lifetime_collected or 0)) - amount)

        entry = CorporatePrepaymentLedger(
            contract_id=source.contract_id,
            account_id=source.account_id,
            balance_id=None,
            product_id=None,
            order_id=source.order_id,
            order_item_id=None,
            delivery_id=source.delivery_id,
            actor_user_id=actor_user_id,
            event_type=CorporatePrepaymentEventType.ADJUSTMENT,
            units=None,
            unit_price_snapshot=None,
            amount=amount,
            currency=source.currency,
            notes=reason or "Reversed cash collection on correction",
            idempotency_key=idempotency_key,
            entry_metadata={
                "kind": "collection_reversal",
                "reversal_of_collect_entry_id": source.id,
                "cash_event_id": (source.entry_metadata or {}).get("cash_event_id"),
                "outstanding_after": float(account.outstanding_amount),
            },
        )
        db.session.add(entry)
        return entry

    def _reverse_topup_entry(
        self,
        source: CorporatePrepaymentLedger,
        *,
        actor_user_id: Optional[int],
        reason: Optional[str],
    ) -> Optional[CorporatePrepaymentLedger]:
        """Undo one UNITS-mode TOPUP row (inverse of ``topup_from_cash_collection``)."""
        idempotency_key = f"reverse:topup:{source.id}"
        if CorporatePrepaymentLedger.query.filter_by(idempotency_key=idempotency_key).first():
            return None

        units = Decimal(str(source.units or 0))
        if source.balance_id is not None and units > 0:
            balance = CorporatePrepaymentBalance.query.filter_by(id=source.balance_id).with_for_update().first()
            if not balance:
                raise NotFoundError("Corporate prepayment balance not found")
            balance.prepaid_units = max(Decimal("0.00"), Decimal(str(balance.prepaid_units or 0)) - units)

        entry = CorporatePrepaymentLedger(
            contract_id=source.contract_id,
            account_id=source.account_id,
            balance_id=source.balance_id,
            product_id=source.product_id,
            order_id=source.order_id,
            order_item_id=source.order_item_id,
            delivery_id=source.delivery_id,
            actor_user_id=actor_user_id,
            # Negative-units TOPUP (not ADJUSTMENT) so the cumulative-cap sum in
            # topup_from_cash_collection nets to zero after the reversal.
            event_type=CorporatePrepaymentEventType.TOPUP,
            units=-units,
            unit_price_snapshot=source.unit_price_snapshot,
            amount=(-Decimal(str(source.amount)) if source.amount is not None else None),
            currency=source.currency,
            notes=reason or "Reversed auto-topup on cash correction",
            idempotency_key=idempotency_key,
            entry_metadata={
                "kind": "topup_reversal",
                "reversal_of_topup_entry_id": source.id,
                "cash_event_id": (source.entry_metadata or {}).get("cash_event_id"),
            },
        )
        db.session.add(entry)
        return entry

    @staticmethod
    def _collect_reversal_key(collect_entry_id: int) -> str:
        """The key of the row that takes one COLLECT row back off its contract; the row is live while none exists."""
        return f"reverse:collect:{collect_entry_id}"

    # ---- the grocery mirror of a prepayment return (spec 2026-11-10 §4.2) ----
    def payout_mirror_plan(self, drawn: Sequence[Tuple[CashCollectionEvent, Decimal]], *, lock: bool) -> MirrorPlan:
        """Where a return of the ``drawn`` credit, as (credit event, amount drawn), posts on grocery money contracts.

        A credit event's contract mirror is its live COLLECT rows: ``collect:cash_event:{id}:%`` and, for a
        cancelled card/Click order re-booked as credit (``post_collection`` suppresses that event's own mirror),
        the payment's ``collect:payment:{payment_id}``. A row is live while no ``reverse:collect:{row id}`` row
        exists. The amount drawn is posted on THAT row's contract, never on the store's "active" one: a leaving
        store's contract may be closed. Per event:

        * no live COLLECT row: nothing to post (credit that was never mirrored);
        * live rows on more than one contract: ``ambiguous_contract_mirror``;
        * a units top-up mirror (``topup:cash_event:{id}:%``, or the re-booked payment's ``topup:payment:{id}:%``):
          ``units_contract_mirror``, because prepaid bottles cannot mirror a money return.

        A contract without a prepayment account blocks with ``contract_account_missing``; none is ever created.
        With ``lock`` (the apply) the accounts are locked FOR UPDATE in contract-id order: lock 2 of a return,
        after its credit events and before the driver's session, the order ``post_collection`` takes them in.
        """
        postings: Dict[int, Decimal] = {}
        blocking: List[str] = []
        events = [event for event, _ in drawn]
        live_collect_rows = self._live_collect_rows_by_event(events)
        units_mirrored = self._units_mirrored_event_ids(events)
        for event, amount in drawn:
            if event.id in units_mirrored:
                blocking.append(
                    f"units_contract_mirror: credit event {event.id} funded prepaid bottles on a units contract, "
                    "which a money return cannot mirror; adjust the contract instead"
                )
                continue
            contract_ids = sorted({row.contract_id for row in live_collect_rows[event.id]})
            if len(contract_ids) > 1:
                blocking.append(
                    f"ambiguous_contract_mirror: credit event {event.id} is mirrored on contracts "
                    f"{', '.join(str(cid) for cid in contract_ids)}, so there is no single contract to post the "
                    "return on"
                )
            elif contract_ids:
                postings[contract_ids[0]] = postings.get(contract_ids[0], Decimal("0.00")) + Decimal(str(amount))

        accounts = self._payout_mirror_accounts(postings, lock=lock)
        blocking.extend(
            f"contract_account_missing: contract {contract_id} has no prepayment account to post the return on"
            for contract_id in sorted(postings)
            if contract_id not in accounts
        )
        return MirrorPlan(postings=postings, blocking_reasons=blocking)

    def post_payout_mirror(
        self, payout_id: int, postings: Dict[int, Decimal], *, actor_user_id: int
    ) -> List[CorporatePrepaymentLedger]:
        """Post a return's contract entries: +amount per contract, keyed ``payout:{payout_id}:contract:{cid}``.

        The return's apply calls it inside its own transaction, after the debits and under lock 2, so the two
        ledgers commit together or not at all. A key already posted posts nothing.
        """
        return [
            self._post_payout_mirror_entry(
                contract_id,
                postings[contract_id],
                idempotency_key=self._payout_mirror_key(payout_id, contract_id),
                metadata={"kind": PAYOUT_MIRROR_KIND, "payout_id": payout_id},
                reason=f"Prepayment returned to the customer (payout {payout_id})",
                actor_user_id=actor_user_id,
            )
            for contract_id in sorted(postings)
        ]

    def lock_payout_mirror_accounts(self, payout_id: int) -> List[CorporatePrepaymentLedger]:
        """Lock 2 of a return's undo: the accounts its contract entries sit on, FOR UPDATE in contract-id order.

        Returns the return's contract entries it read to know which accounts, for :meth:`reverse_payout_mirror`.
        """
        rows = self._payout_mirror_rows(payout_id)
        self._payout_mirror_accounts({row.contract_id for row in rows}, lock=True)
        return rows

    def reverse_payout_mirror(
        self, payout_id: int, rows: Sequence[CorporatePrepaymentLedger], *, actor_user_id: int
    ) -> List[CorporatePrepaymentLedger]:
        """Undo a return's contract entries (``rows``, from :meth:`lock_payout_mirror_accounts`): −amount of
        each, keyed ``reverse:payout:{payout_id}:contract:{cid}``.

        The forward rows stay (the ledger is append-only); a reversal already posted posts nothing.
        """
        return [
            self._post_payout_mirror_entry(
                row.contract_id,
                -Decimal(str(row.amount)),
                idempotency_key=f"reverse:{row.idempotency_key}",
                metadata={"kind": PAYOUT_MIRROR_REVERSAL_KIND, "payout_id": payout_id, "reversal_of_entry_id": row.id},
                reason=f"Prepayment return undone (payout {payout_id})",
                actor_user_id=actor_user_id,
            )
            for row in rows
        ]

    @staticmethod
    def _payout_mirror_key(payout_id: int, contract_id: Union[int, str]) -> str:
        return f"payout:{payout_id}:contract:{contract_id}"

    def _payout_mirror_rows(self, payout_id: int) -> List[CorporatePrepaymentLedger]:
        return (
            CorporatePrepaymentLedger.query.filter(
                CorporatePrepaymentLedger.event_type == CorporatePrepaymentEventType.ADJUSTMENT,
                CorporatePrepaymentLedger.idempotency_key.like(self._payout_mirror_key(payout_id, "%")),
            )
            .order_by(CorporatePrepaymentLedger.contract_id.asc())
            .all()
        )

    def _post_payout_mirror_entry(
        self,
        contract_id: int,
        amount: Decimal,
        *,
        idempotency_key: str,
        metadata: Dict[str, Any],
        reason: str,
        actor_user_id: int,
    ) -> CorporatePrepaymentLedger:
        """One return entry, on an account that already exists: ``post_money_adjustment`` would create a missing one."""
        contract = self.get_contract_by_id(contract_id)
        if CorporatePrepaymentAccount.query.filter_by(contract_id=contract_id).first() is None:
            raise NotFoundError(f"Contract {contract_id} has no prepayment account to post the return on")
        return self.post_money_adjustment(
            contract, amount, actor_user_id, reason, idempotency_key=idempotency_key, metadata=metadata
        )

    @staticmethod
    def _payout_mirror_accounts(contract_ids: Iterable[int], *, lock: bool) -> Dict[int, CorporatePrepaymentAccount]:
        """The existing prepayment accounts of ``contract_ids`` by contract id; with ``lock``, FOR UPDATE in
        contract-id order and refreshed (``populate_existing``), so the figures posted on are the locked ones."""
        if not contract_ids:
            return {}
        query = CorporatePrepaymentAccount.query.filter(
            CorporatePrepaymentAccount.contract_id.in_(sorted(contract_ids))
        ).order_by(CorporatePrepaymentAccount.contract_id.asc())
        if lock:
            query = query.with_for_update(of=CorporatePrepaymentAccount).populate_existing()
        return {account.contract_id: account for account in query.all()}

    @staticmethod
    def _rebooked_payment_id(event: CashCollectionEvent) -> Optional[int]:
        """The card/Click payment a cancelled order's credit was re-booked from; None for any other credit."""
        proof = event.proof_data or {}
        return proof.get("payment_id") if proof.get("flow") == ORDER_CANCEL_CREDIT_FLOW else None

    def _mirror_rows_by_event(
        self, events: Sequence[CashCollectionEvent], *, event_type: CorporatePrepaymentEventType, prefix: str
    ) -> Dict[int, List[CorporatePrepaymentLedger]]:
        """The ``event_type`` ledger rows that mirror each event, for ALL ``events`` in ONE query.

        An event's rows are keyed ``{prefix}:cash_event:{id}:%`` and, for a cancelled card/Click order
        re-booked as credit, by the payment: ``collect:payment:{payment_id}`` (exact) or
        ``topup:payment:{payment_id}:%``. The query ORs every event's key stems; the rows are then split per
        event by the same stems in Python (a stem ends in ``:``, so id 1 never claims id 12).
        """
        collect = event_type == CorporatePrepaymentEventType.COLLECT
        stems: Dict[int, List[Tuple[str, bool]]] = {}  # event id → (key stem, the key must equal it)
        for event in events:
            stems[event.id] = [(f"{prefix}:cash_event:{event.id}:", False)]
            payment_id = self._rebooked_payment_id(event)
            if payment_id is not None:
                stems[event.id].append(
                    (f"{prefix}:payment:{payment_id}", True) if collect else (f"{prefix}:payment:{payment_id}:", False)
                )

        def matches(key: str, stem: str, exact: bool) -> bool:
            return key == stem if exact else key.startswith(stem)

        by_event: Dict[int, List[CorporatePrepaymentLedger]] = {event_id: [] for event_id in stems}
        if not stems:
            return by_event
        key_column = CorporatePrepaymentLedger.idempotency_key
        rows = (
            CorporatePrepaymentLedger.query.filter(
                CorporatePrepaymentLedger.event_type == event_type,
                or_(
                    *(
                        key_column == stem if exact else key_column.like(f"{stem}%")
                        for event_stems in stems.values()
                        for stem, exact in event_stems
                    )
                ),
            )
            .order_by(CorporatePrepaymentLedger.id.asc())
            .all()
        )
        for row in rows:
            for event_id, event_stems in stems.items():
                if any(matches(row.idempotency_key, stem, exact) for stem, exact in event_stems):
                    by_event[event_id].append(row)
        return by_event

    def _live_collect_rows_by_event(
        self, events: Sequence[CashCollectionEvent]
    ) -> Dict[int, List[CorporatePrepaymentLedger]]:
        """Each event's live COLLECT rows (no ``reverse:collect:{row id}`` row yet): two queries however many
        events are drawn, the COLLECT rows and then the reversal keys of those rows."""
        by_event = self._mirror_rows_by_event(events, event_type=CorporatePrepaymentEventType.COLLECT, prefix="collect")
        all_rows = [row for rows in by_event.values() for row in rows]
        if not all_rows:
            return by_event
        reversal_keys = [self._collect_reversal_key(row.id) for row in all_rows]
        reversed_keys = {
            key
            for (key,) in db.session.query(CorporatePrepaymentLedger.idempotency_key)
            .filter(CorporatePrepaymentLedger.idempotency_key.in_(reversal_keys))
            .all()
        }
        return {
            event_id: [row for row in rows if self._collect_reversal_key(row.id) not in reversed_keys]
            for event_id, rows in by_event.items()
        }

    def _units_mirrored_event_ids(self, events: Sequence[CashCollectionEvent]) -> set:
        """The ids of the events that funded a units top-up (one TOPUP query over all of them)."""
        return {
            event_id
            for event_id, rows in self._mirror_rows_by_event(
                events, event_type=CorporatePrepaymentEventType.TOPUP, prefix="topup"
            ).items()
            if rows
        }

    def post_money_adjustment(
        self,
        contract: CorporateContract,
        amount: Decimal,
        actor_user_id: Optional[int] = None,
        reason: Optional[str] = None,
        *,
        idempotency_key: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> CorporatePrepaymentLedger:
        """Post an ADJUSTMENT entry on an AMOUNT-mode contract.

        Positive `amount` increases outstanding (customer owes more);
        negative `amount` decreases outstanding (write-off / credit).
        `lifetime_collected` is never touched.

        With `idempotency_key`, a key that already exists returns that row and
        posts nothing; without one, every call posts (the manual adjustment).
        `metadata` merges into `entry_metadata` beside `outstanding_after`.
        """
        self._require_amount_contract(contract)
        amount_decimal = Decimal(str(amount))
        if amount_decimal == 0:
            raise ValidationError("Adjustment amount must be non-zero")
        if not reason:
            raise ValidationError("Adjustment reason is required")
        if idempotency_key is not None:
            existing = CorporatePrepaymentLedger.query.filter_by(idempotency_key=idempotency_key).first()
            if existing is not None:
                return existing

        account = self._get_or_create_locked_account(contract.id)
        account.outstanding_amount = Decimal(str(account.outstanding_amount or 0)) + amount_decimal

        ledger_entry = CorporatePrepaymentLedger(
            contract_id=contract.id,
            account_id=account.id,
            balance_id=None,
            product_id=None,
            actor_user_id=actor_user_id,
            event_type=CorporatePrepaymentEventType.ADJUSTMENT,
            units=None,
            unit_price_snapshot=None,
            amount=amount_decimal,
            currency=contract.currency,
            notes=reason,
            idempotency_key=(
                idempotency_key or f"adjustment:contract:{contract.id}:{datetime.now(timezone.utc).timestamp()}"
            ),
            entry_metadata={**(metadata or {}), "outstanding_after": float(account.outstanding_amount)},
        )
        db.session.add(ledger_entry)
        db.session.flush()
        return ledger_entry

    def topup_contract(
        self,
        contract_id: int,
        product_id: int,
        units: Decimal,
        amount: Optional[Decimal] = None,
        transfer_ref: Optional[str] = None,
        actor_user_id: Optional[int] = None,
        notes: Optional[str] = None,
    ) -> CorporatePrepaymentLedger:
        if Decimal(str(units)) <= 0:
            raise ValidationError("Topup units must be positive")

        contract = self.get_contract_by_id(contract_id)
        account = self._get_or_create_locked_account(contract.id)
        price_row = CorporateContractProductPrice.query.filter(
            CorporateContractProductPrice.contract_id == contract.id,
            CorporateContractProductPrice.product_id == product_id,
            CorporateContractProductPrice.is_active.is_(True),
        ).first()
        if not price_row:
            raise ValidationError("Product is not configured on this contract")
        if not price_row.is_prepayment_eligible:
            raise ValidationError("Product is not eligible for corporate prepayment")

        balance = self._get_or_create_locked_balance(account.id, product_id)
        units_decimal = Decimal(str(units))
        amount_decimal = Decimal(str(amount)) if amount is not None else None
        if amount_decimal is not None and units_decimal != 0:
            unit_price_snapshot = amount_decimal / units_decimal
        else:
            # Top-ups are paid by bank transfer, so THE rule's bank-transfer price is their unit price.
            unit_price_snapshot = contract_price_for_method(
                price_row, PaymentMethod.BUSINESS_ACCOUNT, price_row.product.catalogue_unit_price
            )[0]

        balance.prepaid_units = Decimal(str(balance.prepaid_units or 0)) + units_decimal
        balance.last_topup_at = datetime.now(timezone.utc)
        account.last_topup_at = balance.last_topup_at

        ledger_entry = CorporatePrepaymentLedger(
            contract_id=contract.id,
            account_id=account.id,
            balance_id=balance.id,
            product_id=product_id,
            actor_user_id=actor_user_id,
            event_type=CorporatePrepaymentEventType.TOPUP,
            units=units_decimal,
            unit_price_snapshot=unit_price_snapshot,
            amount=amount_decimal,
            currency=contract.currency,
            transfer_reference=transfer_ref,
            notes=notes or "Corporate prepayment topup",
            idempotency_key=f"topup:contract:{contract.id}:product:{product_id}:{datetime.now(timezone.utc).timestamp()}",  # noqa: E501
            entry_metadata={
                "product_name": getattr(price_row.product, "name", None),
            },
        )
        db.session.add(ledger_entry)
        db.session.flush()

        audit_logger.log_event(
            event_type=AuditEventType.PAYMENT_PROCESSED,
            action="corporate_prepayment_topped_up",
            severity=AuditSeverity.MEDIUM,
            resource_type="corporate_contract",
            resource_id=str(contract.id),
            additional_data={
                "product_id": product_id,
                "units": float(units_decimal),
                "amount": float(amount) if amount is not None else None,
                "transfer_reference": transfer_ref,
            },
        )
        return ledger_entry

    @staticmethod
    def notify_topup(ledger_entry: CorporatePrepaymentLedger) -> None:
        """Tell the company its transfer was received. The caller publishes it after its commit; the top-up stands if
        the publish fails."""
        from business_app.tasks.notification_tasks import send_corporate_topup_notice_task

        try:
            send_corporate_topup_notice_task.delay(ledger_entry.id)
        except Exception:  # noqa: BLE001 - the top-up is committed; only the notice is lost
            logger.exception("Failed to publish the top-up notice for ledger entry %s", ledger_entry.id)

    def get_balance(self, contract_id: int) -> Dict[str, Any]:
        contract = self.get_contract_by_id(contract_id)
        account = contract.prepayment_account
        if not account:
            account = CorporatePrepaymentAccount(
                contract_id=contract.id,
                is_active=True,
            )
            db.session.add(account)
            db.session.flush()

        # AMOUNT-mode contracts (grocery stores): money-only summary, no
        # per-product unit balances are tracked.
        if contract.tracking_mode == CorporateContractTrackingMode.AMOUNT:
            return {
                "contract_id": contract.id,
                "currency": contract.currency,
                "account_id": account.id,
                "tracking_mode": CorporateContractTrackingMode.AMOUNT.value,
                "summary": {
                    "outstanding_amount": float(account.outstanding_amount or 0),
                    "lifetime_charged": float(account.lifetime_charged or 0),
                    "lifetime_collected": float(account.lifetime_collected or 0),
                    "last_charged_at": account.last_charged_at.isoformat() if account.last_charged_at else None,
                    "last_collected_at": account.last_collected_at.isoformat() if account.last_collected_at else None,
                },
                "products": [],
            }

        price_rows = {
            row.product_id: row for row in contract.product_prices if row.is_active and row.is_prepayment_eligible
        }
        balance_rows = {row.product_id: row for row in account.product_balances or []}
        product_ids = sorted(set(price_rows.keys()) | set(balance_rows.keys()))
        products: List[Dict[str, Any]] = []

        for product_id in product_ids:
            balance_row = balance_rows.get(product_id)
            price_row = price_rows.get(product_id)
            product = None
            if balance_row and balance_row.product:
                product = balance_row.product
            elif price_row and price_row.product:
                product = price_row.product

            if balance_row:
                product_balance = balance_row.to_dict()
            else:
                product_balance = {
                    "id": None,
                    "account_id": account.id,
                    "product_id": product_id,
                    "product_name": getattr(product, "name", None),
                    "product_sku": getattr(product, "sku", None),
                    "product_volume": product_volume(product),
                    "prepaid_units": 0.0,
                    "reserved_units": 0.0,
                    "consumed_units": 0.0,
                    "available_units": 0.0,
                    "debt_units": 0.0,
                    "is_active": True,
                    "last_topup_at": None,
                }

            product_balance.update(
                {
                    "business_account_unit_price": (
                        float(price_row.business_account_unit_price)
                        if price_row and price_row.business_account_unit_price is not None
                        else None
                    ),
                    "cash_unit_price": (
                        float(price_row.cash_unit_price)
                        if price_row and price_row.cash_unit_price is not None
                        else None
                    ),
                    "catalogue_unit_price": float(product.catalogue_unit_price) if product is not None else None,
                    "is_prepayment_eligible": bool(price_row.is_prepayment_eligible) if price_row else False,
                    "contract_price_row_id": price_row.id if price_row else None,
                }
            )
            products.append(product_balance)

        summary = {
            "tracked_products_count": len(products),
            "products_with_reservations_count": sum(1 for item in products if Decimal(str(item["reserved_units"])) > 0),
            "products_in_debt_count": sum(1 for item in products if Decimal(str(item["available_units"])) < 0),
            "last_topup_at": account.last_topup_at.isoformat() if account.last_topup_at else None,
        }

        return {
            "contract_id": contract.id,
            "currency": contract.currency,
            "account_id": account.id,
            "tracking_mode": CorporateContractTrackingMode.UNITS.value,
            "summary": summary,
            "products": products,
        }

    def get_active_contract_balances_for_user(
        self,
        user_id: int,
        effective_at: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        contracts = self.list_active_contracts_for_user(user_id=user_id, effective_at=effective_at)
        return [self._contract_balance_row(contract) for contract in contracts]

    def _contract_balance_row(self, contract: CorporateContract) -> Dict[str, Any]:
        return {
            "contract": {
                "id": contract.id,
                "contract_number": contract.contract_number,
                "name": contract.name,
                "currency": contract.currency,
                "start_date": contract.start_date.isoformat() if contract.start_date else None,
                "end_date": contract.end_date.isoformat() if contract.end_date else None,
            },
            "balance": self.get_balance(contract.id),
        }

    def user_can_use_business_account(self, user, *, delivery_address_id: Optional[int]) -> bool:
        """User-level half of the business-account predicate (`get_business_account_balances` is non-empty).

        Used where no cart exists yet (menu render before item selection). The
        item-level half — every line contract-covered, sufficient prepaid units
        or a debt-allowing contract — is enforced by
        ``validate_business_account_order`` at create time.
        """
        return bool(self.get_business_account_balances(user, delivery_address_id=delivery_address_id))

    def business_account_contract(self, user, *, delivery_address_id: Optional[int]) -> Optional[CorporateContract]:
        """The contract Bank Transfer would charge for this delivery, else None (Bank Transfer not offered): THE old
        offer decision. Only a workplace entity qualifies, at a bound address (no address → None, D18). It reads no
        balance (`get_balance` may insert an account), so the shadow and the parity script can ask it."""
        if user is None or delivery_address_id is None or not getattr(user, "is_workplace_entity", False):
            return None
        return self.contract_for_delivery(user.id, delivery_address_id)

    def get_business_account_balances(self, user, *, delivery_address_id: Optional[int]) -> List[Dict[str, Any]]:
        """The contract balances Bank Transfer would charge for this delivery, else [] (Bank Transfer not offered).

        Only workplace entities qualify. Grocery stores never use prepaid bottle
        settlement; individuals have no contracts. The contract is the one bound to ``delivery_address_id``
        (spec 2026-12-07 §3). No address → [] (spec 2026-12-15 D18): Bank Transfer is decided per delivery address,
        so a menu drawn before the address step never offers it. The offer decision is `business_account_contract`.
        """
        contract = self.business_account_contract(user, delivery_address_id=delivery_address_id)
        if user is not None and delivery_address_id is not None:
            customer_kind_shadow.record(
                "bank_transfer_offered",
                site="business_account_balances",
                user_id=user.id,
                old=contract is not None,
                address_id=delivery_address_id,
                contract_id=contract.id if contract is not None else None,
            )
        return [self._contract_balance_row(contract)] if contract is not None else []

    def get_ledger(
        self,
        contract_id: int,
        page: int = 1,
        per_page: int = 50,
        event_type: Optional[str] = None,
        product_id: Optional[int] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        self.get_contract_by_id(contract_id)

        query = CorporatePrepaymentLedger.query.options(joinedload(CorporatePrepaymentLedger.product)).filter_by(
            contract_id=contract_id
        )
        if event_type:
            try:
                query = query.filter(CorporatePrepaymentLedger.event_type == CorporatePrepaymentEventType(event_type))
            except ValueError as exc:
                raise ValidationError("Invalid ledger event_type") from exc
        if product_id:
            query = query.filter(CorporatePrepaymentLedger.product_id == product_id)

        if start_date:
            query = query.filter(CorporatePrepaymentLedger.created_at >= start_date)
        if end_date:
            query = query.filter(CorporatePrepaymentLedger.created_at <= end_date)

        pagination = query.order_by(CorporatePrepaymentLedger.created_at.desc()).paginate(
            page=page,
            per_page=min(per_page, 200),
            error_out=False,
        )

        order_product_names = self._resolve_order_product_names(pagination.items)
        items = []
        for entry in pagination.items:
            payload = entry.to_dict()
            # Money-mode rows (CHARGE/COLLECT) carry no product_id because the
            # charge is posted against the whole delivered order. Surface the
            # order's product names so the ledger stays meaningful instead of
            # showing a bare "#-".
            if not entry.product_id and entry.order_id:
                payload["order_product_names"] = order_product_names.get(entry.order_id, [])
            else:
                payload["order_product_names"] = []
            items.append(payload)

        return {
            "items": items,
            "total": pagination.total,
            "page": page,
            "per_page": min(per_page, 200),
        }

    @staticmethod
    def _resolve_order_product_names(ledger_entries: List[CorporatePrepaymentLedger]) -> Dict[int, List[str]]:
        """Map order_id -> ordered, de-duplicated product names for product-less rows.

        Only product-less, order-linked ledger rows (money-mode charges) need
        this; their amount covers an entire order rather than a single product.
        Resolved in one batched query to avoid an N+1 over the ledger page.
        """
        order_ids = {entry.order_id for entry in ledger_entries if entry.order_id and not entry.product_id}
        if not order_ids:
            return {}

        rows = (
            db.session.query(OrderItem.order_id, Product.name)
            .join(Product, Product.id == OrderItem.product_id)
            .filter(OrderItem.order_id.in_(order_ids))
            .order_by(OrderItem.order_id, OrderItem.id)
            .all()
        )

        names_by_order: Dict[int, List[str]] = {}
        for order_id, product_name in rows:
            if not product_name:
                continue
            names = names_by_order.setdefault(order_id, [])
            if product_name not in names:
                names.append(product_name)
        return names_by_order


_corporate_contract_service = None


def get_corporate_contract_service() -> CorporateContractService:
    global _corporate_contract_service
    if _corporate_contract_service is None:
        _corporate_contract_service = CorporateContractService()
    return _corporate_contract_service
