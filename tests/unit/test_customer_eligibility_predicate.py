"""One eligibility rule for link / place-group / suggestion paths (shared-place Task 1)."""
import inspect
from datetime import UTC, datetime
from itertools import count

import pytest
import sqlalchemy as sa
from flask_jwt_extended import create_access_token

from business_app import db as _db
from business_app.models.user import User, UserAddress
from business_app.services import customer_link_service
from business_app.services.customer_link_service import CustomerLinkService
from business_app.tasks import customer_link_tasks
from business_app.utils.password_security import hash_password
from shared.enums import EntitySubtype, UserRole, UserStatus, UserType
from tests.unit.test_staff_member_parity import SQL_NULL, sql_null_staff_roles

_seq = count(1)

CASES = [
    (UserType.INDIVIDUAL, UserRole.CUSTOMER, None, (), True),
    (UserType.ENTITY, UserRole.CUSTOMER, None, (), False),
    (UserType.ENTITY, UserRole.CUSTOMER, EntitySubtype.GROCERY_STORE, (), False),
    (UserType.STAFF, UserRole.DELIVERY_DRIVER, None, (), False),
    (UserType.INDIVIDUAL, UserRole.ADMIN, None, (), False),
    # O2: a legacy staff-typed row with no role is not staff, and stays unlinkable by its type until Phase 5.
    (UserType.STAFF, UserRole.CUSTOMER, None, (), False),
    # D13: dev users 66/67 (typed individual, role customer, a driver role on the row) are staff.
    (UserType.INDIVIDUAL, UserRole.CUSTOMER, None, ("delivery_driver",), False),
    (UserType.INDIVIDUAL, UserRole.CUSTOMER, None, ("operator", "sales_agent"), False),
    # Review Focus 1: 15 of 30 dev users have SQL-NULL staff_roles. They stay customers in both twins.
    (UserType.INDIVIDUAL, UserRole.CUSTOMER, None, SQL_NULL, True),
    # `users.role` is nullable (dev 0 rows). Not a customer, so refused; the negated clause must still name it.
    (UserType.INDIVIDUAL, None, None, (), False),
]
CASE_IDS = [
    "individual", "entity", "grocery", "staff_type_driver", "individual_admin", "staff_type_no_role",
    "individual_driver_role", "individual_operator_and_agent", "individual_sql_null_staff_roles",
    "individual_null_role",
]


def _user(user_type=UserType.INDIVIDUAL, role=UserRole.CUSTOMER, subtype=None, staff_roles=()):
    n = next(_seq)
    u = User(
        email=f"elig{n}@example.com", phone=f"+9987970{n:05d}",
        password_hash=hash_password("TestPassword123!"), first_name="E", last_name="L",
        user_type=user_type, role=role if role is not None else UserRole.CUSTOMER, entity_subtype=subtype,
        status=UserStatus.ACTIVE, is_verified=True, created_at=datetime.now(UTC),
        staff_roles=[] if staff_roles is SQL_NULL else list(staff_roles),
    )
    _db.session.add(u)
    _db.session.commit()
    if staff_roles is SQL_NULL:
        sql_null_staff_roles(_db, u)  # SQL NULL, not the JSON text 'null'; the helper checks it
    if role is None:  # the column default would write 'customer'; force the SQL NULL the way Task 1's make_user does
        _db.session.execute(sa.update(User).where(User.id == u.id).values(role=sa.null()))
        _db.session.commit()
        _db.session.refresh(u)
        assert u.role is None
    return u


def _address(user):
    a = UserAddress(user_id=user.id, full_address="A", city="Tashkent",
                    latitude=41.31, longitude=69.28)
    _db.session.add(a)
    _db.session.commit()
    return a


def _admin_headers():
    admin = _user(UserType.STAFF, UserRole.ADMIN)
    token = create_access_token(identity=str(admin.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.unit
@pytest.mark.parametrize("user_type,role,subtype,staff_roles,expected", CASES, ids=CASE_IDS)
def test_is_eligible_individual_customer(db, user_type, role, subtype, staff_roles, expected):
    u = _user(user_type, role, subtype, staff_roles)
    assert CustomerLinkService.is_eligible_individual_customer(u) is expected


@pytest.mark.unit
def test_clause_selects_exactly_the_eligible_users(db):
    users = [_user(t, r, s, sr) for t, r, s, sr, _ in CASES]
    ids = {u.id for u in users}
    expected = {u.id for u, (*_, ok) in zip(users, CASES) if ok}
    clause = CustomerLinkService.eligible_individual_customer_clause()
    got = {u.id for u in User.query.filter(clause, User.id.in_(ids))}
    assert got == expected and len(expected) == 2


@pytest.mark.unit
def test_the_negated_clause_names_exactly_the_refused_users(db):
    """The integrity task reports `~eligible_individual_customer_clause()` (O7). Every row must land on exactly one
    side: a SQL-NULL `staff_roles` stays eligible, and a NULL `role` is reported, never dropped as SQL NULL."""
    users = [_user(t, r, s, sr) for t, r, s, sr, _ in CASES]
    ids = {u.id for u in users}
    refused = {u.id for u in users if not CustomerLinkService.is_eligible_individual_customer(u)}
    clause = CustomerLinkService.eligible_individual_customer_clause()
    got = {u.id for u in User.query.filter(~clause, User.id.in_(ids))}
    assert got == refused and len(refused) == len(CASES) - 2


@pytest.mark.integration
def test_link_keeps_its_grocery_code(client, db):
    u1 = _user()
    grocery = _user(UserType.ENTITY, UserRole.CUSTOMER, EntitySubtype.GROCERY_STORE)
    resp = client.post(f"/api/v1/admin/users/{u1.id}/link",
                       json={"secondaryUserId": grocery.id, "reason": "r"},
                       headers=_admin_headers())
    assert resp.status_code == 400
    assert resp.get_json()["data"]["error_code"] == "CUSTOMER_LINK_GROCERY_ACCOUNT"


@pytest.mark.integration
def test_link_keeps_its_not_individual_code(client, db):
    u1 = _user()
    entity = _user(UserType.ENTITY, UserRole.CUSTOMER, EntitySubtype.WORKPLACE)
    resp = client.post(f"/api/v1/admin/users/{u1.id}/link",
                       json={"secondaryUserId": entity.id, "reason": "r"},
                       headers=_admin_headers())
    assert resp.status_code == 400
    assert resp.get_json()["data"]["error_code"] == "CUSTOMER_LINK_NOT_INDIVIDUAL"


@pytest.mark.integration
@pytest.mark.parametrize("kind,code", [
    ("grocery", "PLACE_GROUP_GROCERY_MEMBER"),
    ("entity", "PLACE_GROUP_ENTITY_MEMBER"),
])
def test_place_group_keeps_its_codes(client, db, kind, code):
    normal = _address(_user())
    bad_owner = _user(UserType.ENTITY, UserRole.CUSTOMER,
                      EntitySubtype.GROCERY_STORE if kind == "grocery" else EntitySubtype.WORKPLACE)
    bad = _address(bad_owner)
    resp = client.post("/api/v1/admin/place-groups",
                       json={"addressIds": [normal.id, bad.id], "reason": "r"},
                       headers=_admin_headers())
    assert resp.status_code == 400, resp.get_json()
    assert resp.get_json()["data"]["error_code"] == code


@pytest.mark.unit
def test_no_inline_copy_survives():
    src = inspect.getsource(customer_link_service)
    assert src.count("User.user_type == UserType.INDIVIDUAL") == 1
    assert "u_type != UserType.INDIVIDUAL.value" not in src
    assert "o_type != UserType.INDIVIDUAL.value" not in src
    # The staff half is the imported SSOT, once per twin; no role spelling lives here.
    assert src.count("StaffService.is_staff(user)") == 1
    assert src.count("StaffService.non_staff_clause()") == 1
    assert "staff_roles" not in src
    # The nightly integrity task reads the fences' own clause, negated, not a third copy (O7).
    task_src = inspect.getsource(customer_link_tasks)
    assert "User.user_type != UserType.INDIVIDUAL" not in task_src
    assert task_src.count("~CustomerLinkService.eligible_individual_customer_clause()") == 1
    assert "staff_roles" not in task_src
