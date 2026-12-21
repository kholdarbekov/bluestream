"""Phase 5's link rule (spec §6.11, D13), published in Phase 2 for the shadow: a customer-role account that is not
staff. The Phase 2 rule keeps its answer for the same six accounts."""

import pytest

from business_app.models.user import User
from business_app.services.customer_link_service import CustomerLinkService
from shared.enums import EntitySubtype, UserRole, UserType

PEOPLE = [  # name, stored type, role, staff roles, subtype, by role, Phase 2 rule
    ("individual customer", UserType.INDIVIDUAL, UserRole.CUSTOMER, [], None, True, True),
    ("workplace", UserType.ENTITY, UserRole.CUSTOMER, [], EntitySubtype.WORKPLACE, True, False),
    ("grocery store", UserType.ENTITY, UserRole.CUSTOMER, [], EntitySubtype.GROCERY_STORE, True, False),
    ("driver ordering at home", UserType.INDIVIDUAL, UserRole.CUSTOMER, ["delivery_driver"], None, False, False),
    ("legacy staff row", UserType.STAFF, UserRole.DELIVERY_DRIVER, ["delivery_driver"], None, False, False),
    ("admin", UserType.INDIVIDUAL, UserRole.ADMIN, [], None, False, False),
]


@pytest.mark.parametrize(
    "name, user_type, role, staff_roles, subtype, by_role, phase2", PEOPLE, ids=[p[0] for p in PEOPLE]
)
def test_the_role_rule_and_the_unchanged_phase2_rule(app, name, user_type, role, staff_roles, subtype, by_role, phase2):
    user = User(first_name="Ali", user_type=user_type, role=role, staff_roles=staff_roles, entity_subtype=subtype)
    assert CustomerLinkService.is_eligible_customer_by_role(user) is by_role
    assert CustomerLinkService.is_eligible_individual_customer(user) is phase2
