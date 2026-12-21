"""Admin order address change: the predicates every surface shares, and the write.

`block_code` answers "may this order's address change". The options list, the
`can_change_address` flag and the write guard all ask it, so the button an admin
sees and the write it sends cannot disagree. `_disabled_reason` does the same for
each address: the dropdown greys exactly what `change` refuses.

A customer moves an order only with their subscription's address change (spec 2026-10-27
§7, §17 Q6): `customer_move_refusal` is that move's one answer, which the subscription's
preview publishes and `change(for_customer=True)` re-asks under its locks.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

from business_app import db
from business_app.models.delivery import Delivery
from business_app.models.order import Order, OrderEditHistory
from business_app.models.sales import Outlet
from business_app.models.user import User, UserAddress
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.order_schedule_service import OrderScheduleService
from business_app.services.sales import pay_rules
from business_app.services.sales.outlet_service import OutletService
from business_app.utils.address_helpers import door_fields, get_address_line
from business_app.utils.decorators import has_admin_permission
from business_app.utils.exceptions import NotFoundError, ValidationError, WaterBusinessException
from business_app.utils.staff_order_info import build_staff_order_info
from business_app.utils.geo_validation import address_in_delivery_zone
from business_app.utils.timezone_utils import get_utc_now
from shared.enums import PaymentMethod

if TYPE_CHECKING:  # pragma: no cover - typing only
    from business_app.models.corporate import CorporateContract

# The admin permissions that may change an order's address (any one is enough).
ADDRESS_CHANGE_PERMISSIONS: Tuple[str, ...] = ("manage_orders", "edit_orders")

# The log line a failed post-commit step writes (`best_effort_step`).
POST_COMMIT_FAILED_EVENT = "order_address_change_post_commit_failed"


@dataclass(frozen=True)
class AddressChangeOutcome:
    """One committed address change, as its post-commit side effects need it.

    Captured under the locks: who held the stop is decided before the write, and
    everything that tells anyone runs after the commit.
    """

    order_id: int
    order_number: str
    delivery_id: Optional[int]
    # The driver whose route holds the stop (D2), and their chat when they have one.
    driver_id: Optional[int]
    driver_telegram_id: Optional[int]
    # The outlets that gain or lose the order (D13). Empty unless the branch changes.
    moved_outlet_ids: Tuple[int, ...]
    # The "Address changed" payload, built after the write; None unless the driver can be told.
    driver_payload: Optional[Dict[str, Any]]
    # The audit event's `additional_data`: the history diff, the order number and the history id.
    audit: Dict[str, Any]


@dataclass(frozen=True)
class AddressMoveQuote:
    """What moving an order to an address does to its contract, price and method (spec 2026-12-07 §5): THE one answer
    the Change address options publish (`effect`) and `change` applies, so what the admin saw is what is written.

    `refusal` is a `disabled_reason`: ADDRESS_OTHER_CONTRACT (a Bank Transfer order cannot move onto another
    contract) or PAID_PRICE_CHANGE (the price would change on an order whose payment already holds money). `to_cash`:
    a Bank Transfer order leaving its contract becomes a cash order. `new_contract` is the row `new_contract_id` names,
    for `stamp_contract`; it is never published (`effect()` and the history carry ids)."""

    current_contract_id: Optional[int]
    new_contract_id: Optional[int]
    new_payment_method: Optional[str]
    new_total: Decimal
    changes: bool
    to_cash: bool = False
    refusal: Optional[str] = None
    new_contract: Optional["CorporateContract"] = field(default=None, compare=False, repr=False)

    @property
    def contract_changes(self) -> bool:
        return self.new_contract_id != self.current_contract_id

    def effect(self) -> Dict[str, Any]:
        return {
            "changes": self.changes,
            "new_payment_method": self.new_payment_method,
            "new_total": float(self.new_total),
        }


class AddressChangeResult(NamedTuple):
    """What `change` hands the route: the order as committed, and what the write decided."""

    order: Order
    driver_notified: bool
    self_decided: bool


class OrderAddressChangeService:
    @classmethod
    def block_code(cls, order: Order) -> Optional[str]:
        """Why this order's address cannot change, or None when it can.

        The status window is the reschedule's own (`schedule_window_block`), so an
        order that may be moved to another day may also be moved to another address.
        A pending same-day agent hold comes last: only the approval queue acts on it.
        """
        from business_app.services.sales.agent_order_approval_service import AgentOrderApprovalService

        window = OrderScheduleService.schedule_window_block(order)
        if window == "order":
            return "ORDER_ADDRESS_LOCKED"
        if window == "delivery":
            return "DELIVERY_ADDRESS_LOCKED"
        if AgentOrderApprovalService.holds(order):
            return "ORDER_AWAITING_STAFF_APPROVAL"
        return None

    @classmethod
    def assert_open(cls, order: Order) -> None:
        """The write guard: raise the refusal `block_code` names, or return."""
        code = cls.block_code(order)
        if code is None:
            return
        if code == "ORDER_AWAITING_STAFF_APPROVAL":
            from business_app.services.sales.agent_order_approval_service import AgentOrderApprovalService

            AgentOrderApprovalService.assert_not_awaiting(order)
            return
        # Literal codes, one per site, so the error-code coverage scan sees each raise.
        if code == "ORDER_ADDRESS_LOCKED":
            raise ValidationError("This order's address can no longer change", error_code="ORDER_ADDRESS_LOCKED")
        raise ValidationError("This order's address can no longer change", error_code="DELIVERY_ADDRESS_LOCKED")

    # ------------------------------------------------------------------ options
    @staticmethod
    def moved_outlets(current: Sequence[Outlet], target: Sequence[Outlet]) -> Set[Outlet]:
        """The outlets that gain or lose this order. Outlets on both sides are untouched.

        R13's pay subjects and D13's replenishment recompute both read this one set, so the
        guard checks exactly the outlets whose due dates are republished.
        """
        return set(current) ^ set(target)

    @classmethod
    def pay_subjects(cls, current: Sequence[Outlet], target: Sequence[Outlet]) -> Set[int]:
        """Whose pay the move changes: the owner and the onboarder of every moved outlet (R13)."""
        moved = list(cls.moved_outlets(current, target))
        owners = OutletService.due_owner_ids(moved).values()
        return {*owners, *(outlet.onboarded_by_user_id for outlet in moved)} - {None}

    @staticmethod
    def _payment_holds_money(order: Order) -> bool:
        payment = order.payment
        return bool(order.is_paid) or (
            payment is not None and Decimal(str(payment.amount_collected or 0)) > Decimal("0.00")
        )

    @classmethod
    def quote_move(cls, order: Order, address: UserAddress) -> AddressMoveQuote:
        """What moving `order` to `address` does (spec 2026-12-07 §5). The contract is the new address's
        (`contract_for_delivery`), compared with the one the order recorded (`contract_for_order`):

        * the same contract (or none on both sides): nothing changes but the address;
        * a Bank Transfer order onto no contract: it becomes cash, priced for cash at the new address;
        * a Bank Transfer order onto another contract: refused (ADDRESS_OTHER_CONTRACT);
        * any other order: re-priced for its own method under the new address's contract (`quote_order_for_rail`),
          refused (PAID_PRICE_CHANGE) when the price would change on an order whose payment already holds money.
        Writes nothing."""
        from business_app.services.corporate_contract_service import CorporateContractService
        from business_app.services.rail_pricing import quote_order_for_rail

        contracts = CorporateContractService()
        current = contracts.contract_for_order(order)
        new = contracts.contract_for_delivery(order.user_id, address.id)
        current_id = current.id if current is not None else None
        new_id = new.id if new is not None else None
        method = order.payment_method.value if order.payment_method is not None else None
        total = Decimal(str(order.total_amount or 0))
        # Staying at its own address never changes the order's contract, even when that contract no longer covers it
        # (an admin unbound the address after the order was placed): the order keeps the contract it was placed under.
        if address.id == order.delivery_address_id:
            return AddressMoveQuote(current_id, current_id, method, total, changes=False, new_contract=current)
        unchanged = AddressMoveQuote(current_id, new_id, method, total, changes=False, new_contract=new)
        if new_id == current_id:
            return unchanged
        if order.payment_method == PaymentMethod.BUSINESS_ACCOUNT:
            if new is not None:
                return AddressMoveQuote(
                    current_id, new_id, method, total, changes=False, refusal="ADDRESS_OTHER_CONTRACT", new_contract=new
                )
            quote = quote_order_for_rail(order, PaymentMethod.CASH, contract=None)
            return AddressMoveQuote(current_id, None, PaymentMethod.CASH.value, quote.total, changes=True, to_cash=True)
        quote = quote_order_for_rail(order, order.payment_method, contract=new)
        if not quote.changed:
            return unchanged
        refusal = "PAID_PRICE_CHANGE" if cls._payment_holds_money(order) else None
        return AddressMoveQuote(
            current_id, new_id, method, quote.total, changes=True, refusal=refusal, new_contract=new
        )

    @classmethod
    def _disabled_reason(
        cls,
        order: Order,
        address: UserAddress,
        *,
        actor: User,
        current: List[Outlet],
        target: List[Outlet],
        quote: Optional[AddressMoveQuote] = None,
    ) -> Optional[str]:
        """Why this address cannot take the order, or None. The first match wins. `quote` is `quote_move`'s answer
        for this address when the caller already has it."""
        if address.id == order.delivery_address_id:
            return "CURRENT"
        if address.latitude is None or address.longitude is None:
            return "NO_PIN"
        if not address_in_delivery_zone(address):  # THE order-address rule; NO_PIN keeps its own reason above
            return "OUTSIDE_ZONE"
        quote = quote if quote is not None else cls.quote_move(order, address)
        if quote.refusal is not None:
            return quote.refusal
        pays_cash = order.payment_method == PaymentMethod.CASH or quote.to_cash
        if pays_cash and CashCollectionService().place_cod_capped(order.user_id, address.id):
            return "COD_PLACE_CAPPED"
        if any(pay_rules.self_decision_refused(subject, actor) for subject in cls.pay_subjects(current, target)):
            return "SALES_PAY_SELF_DECISION"
        return None

    @classmethod
    def customer_move_refusal(cls, order: Order, address: UserAddress, *, actor: User) -> Optional[str]:
        """Why the customer's own subscription address change cannot take this order to `address`, or None when it
        moves too (spec 2026-10-27 §17 Q6). The first match wins: WITH_DRIVER (the driver has picked it up,
        `OrderService.order_is_with_driver`), then `block_code`, then `_disabled_reason` (CURRENT, NO_PIN,
        OUTSIDE_ZONE, COD_PLACE_CAPPED, SALES_PAY_SELF_DECISION). A driver who has only accepted the stop does not
        stop the move: they are told, as an admin's move tells them.

        The subscription's preview and save publish this code per order, and `change(for_customer=True)` asks this
        very function under its locks, so what the confirm said is what the write decides."""
        from business_app.services.order_service import OrderService

        if OrderService.order_is_with_driver(order):
            return "WITH_DRIVER"
        code = cls.block_code(order)
        if code is not None:
            return code
        current = OutletService.outlets_for_delivery(order.user_id, order.delivery_address_id)
        target = OutletService.outlets_for_delivery(order.user_id, address.id)
        return cls._disabled_reason(order, address, actor=actor, current=current, target=target)

    @staticmethod
    def _branch_view(outlets: List[Outlet], address_id: Optional[int]) -> Optional[Dict[str, Any]]:
        """The outlet an order at `address_id` counts under, with the agent who owns it."""
        outlet = next((o for o in outlets if o.address_id == address_id), outlets[0] if outlets else None)
        if outlet is None:
            return None
        agent_id = OutletService.due_owner_id(outlet)
        agent = User.query.get(agent_id) if agent_id is not None else None
        return {
            "outlet_id": outlet.id,
            "outlet_name": outlet.name,
            "agent_id": agent_id,
            "agent_name": agent.full_name if agent is not None else None,
        }

    @staticmethod
    def _driver_view(delivery: Optional[Delivery]) -> Optional[Dict[str, Any]]:
        """The driver whose route still carries the stop, or None (a failed stop names nobody)."""
        driver_id = OrderScheduleService.driver_holding_stop(delivery)
        if driver_id is None:
            return None
        driver = User.query.get(driver_id)
        return {"id": driver_id, "name": (driver.full_name if driver is not None else "") or ""}

    @classmethod
    def options(cls, order: Order, *, actor: User) -> List[Dict[str, Any]]:
        """Every saved address of the customer, each with whether it can take this order and why not."""
        from business_app.serializers.address_kind import address_payloads

        current = OutletService.outlets_for_delivery(order.user_id, order.delivery_address_id)
        current_owners = set(OutletService.due_owner_ids(current).values())
        addresses = (
            UserAddress.query.filter_by(user_id=order.user_id)
            .order_by(UserAddress.is_default.desc(), UserAddress.id.asc())
            .all()
        )
        payloads = address_payloads(order.user_id, addresses)
        options = []
        for address, payload in zip(addresses, payloads):
            target = OutletService.outlets_for_delivery(order.user_id, address.id)
            quote = cls.quote_move(order, address)
            reason = cls._disabled_reason(order, address, actor=actor, current=current, target=target, quote=quote)
            options.append(
                {
                    **payload,
                    "selectable": reason is None,
                    "disabled_reason": reason,
                    # The contract, price and method the move would give (spec 2026-12-07 §5): `change` applies this.
                    "contract_effect": quote.effect(),
                    "branch": cls._branch_view(target, address.id),
                    "agent_differs": current_owners != set(OutletService.due_owner_ids(target).values()),
                }
            )
        return options

    @classmethod
    def options_payload(cls, order_id: int, *, actor: User) -> Dict[str, Any]:
        """The `GET /address-options` answer. A locked or held order refuses with its own code."""
        order = Order.query.get(order_id)
        if order is None:
            raise NotFoundError("Order not found", error_code="ORDER_NOT_FOUND")
        cls.assert_open(order)
        current = OutletService.outlets_for_delivery(order.user_id, order.delivery_address_id)
        return {
            "options": cls.options(order, actor=actor),
            "current_address_id": order.delivery_address_id,
            "current_branch": cls._branch_view(current, order.delivery_address_id),
            "driver": cls._driver_view(order.delivery),
        }

    @classmethod
    def metadata(cls, order: Order, *, actor: Optional[User]) -> Dict[str, Any]:
        """The detail payload's address-change block: the button's state and the driver it warns about."""
        code = cls.block_code(order)
        return {
            "can_change_address": code is None and has_admin_permission(actor, ADDRESS_CHANGE_PERMISSIONS),
            "change_address_block_code": code,
            "change_address_driver": cls._driver_view(order.delivery) if code is None else None,
        }

    # ------------------------------------------------------------------ the write
    @classmethod
    def change(
        cls, order_id: int, *, address_id: int, note: Optional[str], actor: User, for_customer: bool = False
    ) -> AddressChangeResult:
        """Move the order to another saved address of its own customer (the admin PATCH).

        One transaction. It locks the delivery, then the order, in the reschedule's order, and
        re-asks `block_code` and the option predicate for this one address. It writes the address and
        the copied-notes cleanup (D12), applies `quote_move`'s contract answer (`_apply_contract_move`: a new
        contract re-prices the order, a Bank Transfer order leaving its contract becomes cash; spec 2026-12-07 §5,
        which replaces R5 for a move across contracts), then runs `destination_changed`: the driver holding the stop,
        the distance and pool ETA (D11), the history row (D6) and the stale route metrics (D9). The
        delivery status, the driver and the commission subjects never move (R9, R12),
        and nothing customer-visible is written (R4). After the commit, `run_post_commit` runs.

        `for_customer`: the customer's subscription address change moves the order (spec 2026-10-27 §17 Q6). Its
        checks are `customer_move_refusal`'s, in that order, after the ownership check: an order the driver has
        refuses with ORDER_WITH_DRIVER, any other reason with the admin write's own refusal for it, and each refusal
        carries the function's code as `details["reason_code"]`.

        Raises NotFoundError (ORDER_NOT_FOUND), ConflictError (ORDER_AWAITING_STAFF_APPROVAL),
        ForbiddenError (SALES_PAY_SELF_DECISION), or ValidationError with ORDER_ADDRESS_LOCKED,
        DELIVERY_ADDRESS_LOCKED, INVALID_DELIVERY_ADDRESS, ADDRESS_CURRENT, ADDRESS_NO_PIN,
        ADDRESS_OUTSIDE_ZONE, ADDRESS_OTHER_CONTRACT, ADDRESS_MOVE_REPRICES_PAID_ORDER, COD_DEBT_LIMIT_REACHED or
        (the customer's) ORDER_WITH_DRIVER. Nothing is written when it raises.
        """
        from business_app.services.order_service import OrderService
        from business_app.utils.transactions import atomic_transaction

        with atomic_transaction():
            delivery, order = OrderScheduleService.lock_delivery_then_order(order_id)
            if not for_customer:
                cls.assert_open(order)
            # A foreign address is refused here (INVALID_DELIVERY_ADDRESS); it is never an option.
            _, new = OrderService().get_user_and_address_for_order(order.user_id, address_id)
            old, old_id = order.delivery_address, order.delivery_address_id  # None on a legacy order (RF4)
            current = OutletService.outlets_for_delivery(order.user_id, old_id)
            target = OutletService.outlets_for_delivery(order.user_id, new.id)
            quote = cls.quote_move(order, new)
            if for_customer:
                reason = cls.customer_move_refusal(order, new, actor=actor)
                cls._refuse_customer_move(order, reason, actor=actor, current=current, target=target)
            else:
                cls._refuse_unpickable(
                    cls._disabled_reason(order, new, actor=actor, current=current, target=target, quote=quote)
                )
            # R13: a non-admin pay subject is refused here (SALES_PAY_SELF_DECISION, the option's
            # reason); an admin one is recorded. A list, so every subject is checked.
            self_decided = any(
                [pay_rules.check_self_decision(subject, actor) for subject in sorted(cls.pay_subjects(current, target))]
            )

            now = get_utc_now()
            order.delivery_address = new
            # D12: subscription billing copied the old address's instructions into the notes. The
            # driver card shows the live address's instructions, so the copy goes; a typed note stays.
            if (
                old is not None
                and old.delivery_instructions is not None
                and order.delivery_notes == old.delivery_instructions
            ):
                order.delivery_notes = None
            cls._apply_contract_move(order, quote, actor=actor, reason=(note or "").strip() or cls.MOVE_REASON)
            outcome = cls.destination_changed(
                order,
                delivery,
                before=cls.snapshot(old),
                after=new,
                old_line=get_address_line(old),
                actor=actor,
                reason=(note or "").strip(),
                now=now,
                extra_diff={
                    "branch_before": cls._branch_view(current, old_id),
                    "branch_after": cls._branch_view(target, new.id),
                    "self_decided": self_decided,
                    # Only a move across contracts records them: every other move's history stays as it was.
                    **(
                        {
                            "contract_before": quote.current_contract_id,
                            "contract_after": quote.new_contract_id,
                            "contract_effect": quote.effect(),
                        }
                        if quote.contract_changes
                        else {}
                    ),
                },
                moved_outlet_ids=tuple(sorted(outlet.id for outlet in cls.moved_outlets(current, target))),
            )

        cls.run_post_commit(outcome)
        return AddressChangeResult(
            db.session.get(Order, order_id), outcome.driver_telegram_id is not None, self_decided
        )

    # The note the re-price and the Bank Transfer → cash step record when the move carries none.
    MOVE_REASON = "order moved to another address"

    @staticmethod
    def _apply_contract_move(order: Order, quote: AddressMoveQuote, *, actor: User, reason: str) -> None:
        """Apply `quote_move`'s answer on the locked order, after its address is written (spec 2026-12-07 §5). A Bank
        Transfer order leaving its contract becomes cash (`move_to_cash_in_transaction`: its reservation reversed, its
        price for cash). Any other order that changes contract has its unit reservation (a legacy grocery bottle
        contract's) reversed, is re-priced for its method under the new contract, re-reserved where that contract
        reserves, and its unpaid payment follows the new total. Nothing moves when the contract does not."""
        from business_app.models.payment import Payment
        from business_app.services.corporate_contract_service import CorporateContractService
        from business_app.services.order_payment_method_edit_service import OrderPaymentMethodEditService
        from business_app.services.rail_pricing import reprice_order_for_rail

        if not quote.contract_changes:
            return
        CorporateContractService.stamp_contract(order, quote.new_contract)
        if quote.to_cash:
            OrderPaymentMethodEditService().move_to_cash_in_transaction(
                order=order, reason=reason, actor_user_id=actor.id
            )
            return
        contracts = CorporateContractService()
        contracts.reverse_order_prepayment(order.id, reason=reason, actor_user_id=actor.id)
        reprice_order_for_rail(order, order.payment_method, actor_user_id=actor.id, reason=reason)
        contracts.reserve_for_order(order.id, actor_user_id=actor.id)
        if quote.changes and order.payment is not None:
            payment = (
                Payment.query.filter_by(id=order.payment.id)
                .with_for_update(of=Payment, key_share=True)
                .populate_existing()
                .one()
            )
            CashCollectionService().reprice_unpaid_payment(
                payment, Decimal(str(order.total_amount or 0)), actor_user_id=actor.id
            )

    @classmethod
    def destination_changed(
        cls,
        order: Order,
        delivery: Optional[Delivery],
        *,
        before: Optional[Dict[str, Any]],
        after: UserAddress,
        old_line: str,
        actor: User,
        reason: str,
        now: datetime,
        extra_diff: Dict[str, Any],
        moved_outlet_ids: Tuple[int, ...] = (),
    ) -> AddressChangeOutcome:
        """The steps every change of an order's destination takes, on a locked order whose address is already
        written: the admin move to another address (`change`) and a saved address's pin move
        (`AddressPinService.apply_pin_change`, spec 2026-11-18 §6.3).

        It captures the driver holding the stop (D2), recomputes the distance and a pool row's ETA (D11), writes
        the history row (D6: `before`, a snapshot of `after`, `driver_notified`, then `extra_diff`), marks the
        driver's route metrics stale (D9) and builds the "Address changed" payload. `old_line` is the old written
        line, read before the write: on a pin move the old and the new address are the same row. A `pin_moved_m`
        in `extra_diff` goes into the payload too. The caller commits and then hands the outcome to
        `run_post_commit`.
        """
        from business_app.services.delivery_service import DeliveryService
        from business_app.services.route_optimization_service import RouteOptimizationService

        # The driver on the stop (D2). An address write never moves who holds it.
        driver_id = OrderScheduleService.driver_holding_stop(delivery)
        driver = db.session.get(User, driver_id) if driver_id is not None else None
        driver_telegram_id = int(driver.telegram_id) if driver is not None and driver.telegram_id else None
        driver_notified = driver_telegram_id is not None

        if delivery is not None:
            deliveries = DeliveryService()
            delivery.distance_km = deliveries.distance_km(after)
            # A pool row's ETA follows the new distance; a driver-held row keeps its own.
            deliveries.refresh_pool_eta(delivery, now=now)
        diff = {
            "kind": "address_change",
            "address_before": before,
            "address_after": cls.snapshot(after),
            "driver_notified": driver_notified,
            **extra_diff,
        }
        history = OrderEditHistory(
            order_id=order.id,
            edited_by_user_id=actor.id,
            edited_at=now,
            reason=reason,
            is_post_delivery=False,
            diff=diff,
        )
        db.session.add(history)
        db.session.flush()
        if driver_id is not None:
            routes = RouteOptimizationService()
            # Locked and re-read, as every writer of the row in a transaction
            # reads it: marking an old copy stale would write its old figures
            # back over a re-plan that committed since.
            route = routes.current_route(driver_id, lock=True)
            if route is not None:
                routes.mark_metrics_stale(route)
        driver_payload = (
            cls._driver_payload(
                delivery, old_line, after, driver_telegram_id, pin_moved_m=extra_diff.get("pin_moved_m")
            )
            if driver_notified
            else None
        )
        return AddressChangeOutcome(
            order_id=order.id,
            order_number=order.order_number,
            delivery_id=delivery.id if delivery is not None else None,
            driver_id=driver_id,
            driver_telegram_id=driver_telegram_id,
            moved_outlet_ids=moved_outlet_ids,
            driver_payload=driver_payload,
            audit={"order_number": order.order_number, "history_id": history.id, **diff},
        )

    @staticmethod
    def _driver_payload(
        delivery: Delivery, old_line: str, new: UserAddress, telegram_id: int, *, pin_moved_m: Optional[int] = None
    ) -> Dict[str, Any]:
        """The "Address changed" message body. Built after the address write, so the order info
        already names the new place; an empty old line is a legacy order that had none (RF4).
        `pin_moved_m` is there only for a pin move: the staff bot then says the pin moved."""
        payload = {
            "telegram_id": telegram_id,
            "delivery_id": delivery.id,
            "delivery_address_id": new.id,
            "order_info": build_staff_order_info(delivery),
            "old_address": old_line,
            "new_address": get_address_line(new),
            "lat": new.latitude,
            "lng": new.longitude,
            "door": door_fields(new),
        }
        if pin_moved_m is not None:
            payload["pin_moved_m"] = pin_moved_m
        return payload

    @staticmethod
    def _refuse_unpickable(reason: Optional[str]) -> None:
        """The write's refusal for an address the options grey out, one literal code per site.

        SALES_PAY_SELF_DECISION falls through: `pay_rules.check_self_decision` raises it next,
        from the same `self_decision_refused` the option asked. Any other reason fails closed, so
        a reason added to `_disabled_reason` without a code here can never be greyed yet saved.
        """
        if reason == "CURRENT":
            raise ValidationError("The order already goes to this address", error_code="ADDRESS_CURRENT")
        if reason == "NO_PIN":
            raise ValidationError("This address has no map pin", error_code="ADDRESS_NO_PIN")
        if reason == "OUTSIDE_ZONE":
            raise ValidationError("This address is outside the delivery area", error_code="ADDRESS_OUTSIDE_ZONE")
        if reason == "ADDRESS_OTHER_CONTRACT":
            raise ValidationError(
                "A Bank Transfer order cannot move to an address of another contract",
                error_code="ADDRESS_OTHER_CONTRACT",
            )
        if reason == "PAID_PRICE_CHANGE":
            raise ValidationError(
                "This order is already paid and its price would change at this address",
                error_code="ADDRESS_MOVE_REPRICES_PAID_ORDER",
            )
        if reason == "COD_PLACE_CAPPED":
            raise ValidationError(
                "Cash on delivery is unavailable at this address: its workplace has reached the cash debt limit",
                error_code="COD_DEBT_LIMIT_REACHED",
            )
        if reason not in (None, "SALES_PAY_SELF_DECISION"):
            raise RuntimeError(f"unmapped address-change reason {reason}")

    @classmethod
    def _refuse_customer_move(
        cls,
        order: Order,
        reason: Optional[str],
        *,
        actor: User,
        current: Sequence[Outlet],
        target: Sequence[Outlet],
    ) -> None:
        """The customer's refusal for `customer_move_refusal`'s `reason` (None: the move goes ahead): ORDER_WITH_DRIVER
        for an order the driver has, otherwise the admin write's own refusal for that reason (`assert_open`,
        `_refuse_unpickable`, the self-decision guard). The refusal carries `reason` as `details["reason_code"]`: the
        code the subscription's address change reports for an order it could not move. A reason none of them refuses
        fails closed."""
        if reason is None:
            return
        try:
            if reason == "WITH_DRIVER":
                raise ValidationError("The driver already has this order", error_code="ORDER_WITH_DRIVER")
            cls.assert_open(order)
            cls._refuse_unpickable(reason)
            for subject in sorted(cls.pay_subjects(current, target)):
                pay_rules.check_self_decision(subject, actor)
        except WaterBusinessException as refused:
            refused.details = {**refused.details, "reason_code": reason}
            raise
        raise RuntimeError(f"unrefused customer address-change reason {reason}")

    @staticmethod
    def snapshot(address: Optional[UserAddress]) -> Optional[Dict[str, Any]]:
        """The history's picture of an address (D6). Read off the model, so (0.0, 0.0) stays a pin.
        A pin move's audit event records the address with it too."""
        if address is None:
            return None
        return {
            "id": address.id,
            "title": address.title,
            "full_address": address.full_address,
            "latitude": address.latitude,
            "longitude": address.longitude,
        }

    @classmethod
    def run_post_commit(cls, outcome: AddressChangeOutcome) -> None:
        """The side effects of a committed address change. The only post-commit runner: the admin move
        and a saved address's pin move (`AddressPinService.apply_pin_change`) both hand it each outcome.

        Each step is isolated by `best_effort_step`, so one outage cannot swallow the steps after it.
        """
        from business_app.services.route_optimization_service import ADDRESS_CHANGE_TRIGGER
        from business_app.tasks.delivery_tasks import optimize_driver_route_task
        from business_app.tasks.staff_tasks import notify_order_address_changed
        from business_app.utils import bot_webhook
        from business_app.utils.transactions import best_effort_step

        if outcome.driver_id is not None:
            # Independent of each other: a broker outage on the notice must not stop the card
            # refresh or the re-sort. Only the notice makes a sound.
            if outcome.driver_payload is not None:
                best_effort_step(
                    POST_COMMIT_FAILED_EVENT,
                    outcome.order_id,
                    "driver_notice",
                    notify_order_address_changed.delay,
                    outcome.delivery_id,
                    outcome.driver_id,
                    outcome.driver_payload,
                )
            best_effort_step(
                POST_COMMIT_FAILED_EVENT,
                outcome.order_id,
                "route_refresh",
                lambda: bot_webhook.notify_route_updated(
                    outcome.driver_id, sound=False, trigger=ADDRESS_CHANGE_TRIGGER
                ),
            )
            best_effort_step(
                POST_COMMIT_FAILED_EVENT,
                outcome.order_id,
                "route_optimize",
                optimize_driver_route_task.delay,
                outcome.driver_id,
                ADDRESS_CHANGE_TRIGGER,
            )
        if outcome.moved_outlet_ids:
            best_effort_step(
                POST_COMMIT_FAILED_EVENT,
                outcome.order_id,
                "replenishment",
                cls._recompute_outlets,
                outcome.moved_outlet_ids,
            )
        best_effort_step(POST_COMMIT_FAILED_EVENT, outcome.order_id, "audit", cls._log_audit, outcome)

    @staticmethod
    def _recompute_outlets(outlet_ids: Tuple[int, ...]) -> None:
        """D13: the old and the new branch's incoming water moved at once, so their due dates are
        republished now rather than at the 01:00 job."""
        from business_app.services.sales.replenishment_service import ReplenishmentService

        for outlet_id in outlet_ids:
            ReplenishmentService.recompute_outlet(db.session.get(Outlet, outlet_id))
        db.session.commit()

    @staticmethod
    def _log_audit(outcome: AddressChangeOutcome) -> None:
        """After the commit, so only a change that happened is ever recorded (the logger commits)."""
        from business_app.utils.audit_logger import AuditEventType, AuditSeverity, audit_logger

        audit_logger.log_event(
            event_type=AuditEventType.ORDER_UPDATED,
            action="order_address_changed",
            severity=AuditSeverity.HIGH,
            resource_type="order",
            resource_id=str(outcome.order_id),
            additional_data=outcome.audit,
        )
