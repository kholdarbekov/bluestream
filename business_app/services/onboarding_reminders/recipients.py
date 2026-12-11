"""Which account a backend reminder goes to: the one recipient rule of the backend kinds.

`addressee_for` is the rule; `eligibility.evaluate` is the only place its answer decides anything (no recipient →
`excluded`; a blocked one → `blocked`; a recipient other than the cart's holder → `cart_elsewhere`). The sender
calls the same `addressee_for` only to address a send `evaluate` allowed.
"""

from typing import Optional

from business_app.models.user import User
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.reorder_reminders.facts import MemberFacts, member_facts


def recipient_for(user: User) -> Optional[MemberFacts]:
    """`CustomerLinkService.notification_recipient` over every account of `user`'s person."""
    cluster_ids = CustomerLinkService().get_cluster_user_ids(user.id)
    members = User.query.filter(User.id.in_(cluster_ids)).order_by(User.id).all()
    return CustomerLinkService.notification_recipient([member_facts(member) for member in members])


def addressee_for(user: User, kind: str) -> Optional[MemberFacts]:
    """R-REG-closed goes to the row's own Telegram account (§4); address and cart to the person's one recipient."""
    return member_facts(user) if kind == "registration_closed" else recipient_for(user)
