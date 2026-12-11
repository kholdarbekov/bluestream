"""The one next step a customer has left before their first order (spec 2026-12-10 §1; contract C-3).

`next_step` reads ONE row (the user's own phone, cart and addresses). Whether a sibling account of the same
person has ordered, has an address or is outside the reminder audience is the person predicates' job (below):
each is one SQL clause over `member` (`User` or an alias of it) that the hourly candidate queries embed, and the
per-person check runs that same clause over the one row.
"""

from dataclasses import dataclass
from typing import Optional, Tuple

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.orm import aliased

from business_app import db
from business_app.models.cart import Cart, CartItem
from business_app.models.order import Order
from business_app.models.sales import Outlet
from business_app.models.tryout import ProductTryout
from business_app.models.user import User, UserAddress
from business_app.services.auth_service import SELF_REGISTERED_SOURCES
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.order_service import OrderService
from business_app.services.tryout_service import TryoutService
from business_app.utils.exceptions import NotFoundError
from shared.enums import OrderStatus

STEP_PHONE, STEP_ADDRESS, STEP_CHECKOUT = "phone", "address", "checkout"

_REMAINING_FROM_PHONE = ("phone", "address", "order")
_REMAINING_FROM_ADDRESS = ("address", "order")
_REMAINING_CHECKOUT_NO_ADDRESS = ("address", "payment", "confirm")
_REMAINING_CHECKOUT_WITH_ADDRESS = ("payment", "confirm")


def same_person_sql(other, member) -> ColumnElement:
    """`other` is an account of the same person as `member` (both `User` or aliases of it): the same row, or the
    same linked-identity cluster. The index-friendly twin of `customer_key_sql(other) == customer_key_sql(member)`
    (`reorder_reminders/facts.py`); tests/integration/test_onboarding_audience.py pins the two together."""
    return or_(
        other.id == member.id,
        and_(member.canonical_customer_id.isnot(None), other.canonical_customer_id == member.canonical_customer_id),
    )


@dataclass(frozen=True)
class NextStep:
    step: str  # STEP_*
    remaining: Tuple[str, ...]  # the steps left, in order

    def to_dict(self) -> dict:
        return {"step": self.step, "remaining": list(self.remaining)}


class OnboardingService:
    @staticmethod
    def next_step(user: User) -> Optional[NextStep]:
        """The step this account is on, or None when nothing is left (or an admin must act first)."""
        if OrderService.self_service_phone_missing(user):  # the phone POST /orders asks for: a verified one
            return NextStep(STEP_PHONE, _REMAINING_FROM_PHONE)
        if OrderService.entity_subtype_unassigned(user):
            return None  # the customer can do nothing until an admin assigns the subtype
        has_address = OnboardingService._has_own_address(user.id)
        if OnboardingService._has_cart_lines(user.id):
            remaining = _REMAINING_CHECKOUT_WITH_ADDRESS if has_address else _REMAINING_CHECKOUT_NO_ADDRESS
            return NextStep(STEP_CHECKOUT, remaining)
        if not has_address:
            return NextStep(STEP_ADDRESS, _REMAINING_FROM_ADDRESS)
        return None

    @staticmethod
    def next_step_payload(user_id: int) -> dict:
        """The route's `data`: `{"step": str|None, "remaining": [str]}`."""
        user = db.session.get(User, user_id)
        if user is None:
            raise NotFoundError("User not found")
        step = OnboardingService.next_step(user)
        return step.to_dict() if step else {"step": None, "remaining": []}

    @staticmethod
    def _has_cart_lines(user_id: int) -> bool:
        return db.session.query(
            db.session.query(CartItem.id)
            .join(Cart, Cart.id == CartItem.cart_id)
            .filter(Cart.user_id == user_id)
            .exists()
        ).scalar()

    @staticmethod
    def _has_own_address(user_id: int) -> bool:
        return db.session.query(
            db.session.query(UserAddress.id).filter(UserAddress.user_id == user_id).exists()
        ).scalar()

    @staticmethod
    def has_ordered_clause(member) -> ColumnElement:
        """Any non-cancelled order on any linked account of `member` (D15, D18, D24)."""
        other = aliased(User)
        # `Order.user_id` explicitly: orders has two FKs to users, so never `join(User)`.
        ordered = select(Order.id).where(Order.user_id == other.id, Order.status != OrderStatus.CANCELLED).exists()
        return select(other.id).where(same_person_sql(other, member), ordered).exists()

    @staticmethod
    def has_address_clause(member) -> ColumnElement:
        """Any saved address on any linked account of `member` (D24)."""
        other = aliased(User)
        saved = select(UserAddress.id).where(UserAddress.user_id == other.id).exists()
        return select(other.id).where(same_person_sql(other, member), saved).exists()

    @staticmethod
    def outside_audience_clause(member) -> ColumnElement:
        """The SQL half of D16 + C1: some linked account of `member` was not self-registered (or records no
        source), is the converted customer of a try-out, has a try-out in progress on its phone, or holds an
        outlet. The staff rule stays in Python (`outside_reminder_audience`, spec §1.1)."""
        other = aliased(User)
        return (
            select(other.id)
            .where(
                same_person_sql(other, member),
                or_(
                    other.registration_source.is_(None),
                    other.registration_source.notin_(SELF_REGISTERED_SOURCES),
                    select(ProductTryout.id).where(ProductTryout.converted_user_id == other.id).exists(),
                    TryoutService.tryout_in_progress_exists(other.phone),
                    select(Outlet.id).where(Outlet.user_id == other.id).exists(),
                ),
            )
            .exists()
        )

    @staticmethod
    def has_ordered(user_id: int) -> bool:
        return OnboardingService._holds(user_id, OnboardingService.has_ordered_clause)

    @staticmethod
    def has_address(user_id: int) -> bool:
        return OnboardingService._holds(user_id, OnboardingService.has_address_clause)

    @staticmethod
    def outside_reminder_audience(user_id: int) -> bool:
        """`outside_audience_clause`, or any account of the person is staff (`is_staff_user`, Python only)."""
        if OnboardingService._holds(user_id, OnboardingService.outside_audience_clause):
            return True
        cluster_ids = CustomerLinkService().get_cluster_user_ids(user_id)
        return any(user.is_staff_user for user in User.query.filter(User.id.in_(cluster_ids)).all())

    @staticmethod
    def _holds(user_id: int, clause_for) -> bool:
        """The clause, run over the one row `user_id` (no Python restatement of the rule)."""
        return db.session.query(User.id).filter(User.id == user_id, clause_for(User)).first() is not None
