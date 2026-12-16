"""Staff = a staff role on users.role or in staff_roles, never the stored type (spec §5.1 rule 2, D13; Phase 1 Task 1).

`StaffService.is_staff` is the Python rule. `staff_member_clause` / `non_staff_clause` are its SQL twin. Every stored
shape is built in the database, and the two halves must agree on each row. Expectations come from the production
functions. The named tests pin the owner decisions: a role-only admin or manager is staff (O1), and a stored `staff`
type with no role is not (O2). `tests/integration/test_staff_member_parity_pg.py` reruns the shape parity on Postgres.
"""
import itertools
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import aliased

from business_app.models.user import User
from business_app.services.staff_service import StaffService
from business_app.utils.user_types import STAFF_ROLE_VALUES
from shared.enums import UserRole, UserStatus, UserType
from shared.staff_constants import STAFF_BOT_ROLES, STAFF_ROLES

_seq = itertools.count(1)

SQL_NULL = object()  # the column is SQL NULL (dev: 15 of 30 users). Forced with sa.null(): the JSON type writes None as 'null'
STAFF_ROLES_SHAPES = [
    SQL_NULL,
    sa.JSON.NULL,             # the JSON text 'null'
    [],
    *([role] for role in STAFF_ROLES),
    ["admin", "operator"],    # several roles in one list
    ["customer"],             # a list holding only a non-staff role
    "operator",               # a bare JSON string; both halves read it as the operator role
]
ROLES = [*UserRole, None]     # None: a NULL users.role (the column is nullable)


def _shape_id(shape):
    return "sql_null" if shape is SQL_NULL else "json_null" if shape is sa.JSON.NULL else repr(shape)


def stored_staff_roles_is_sql_null(db, user) -> bool:
    return bool(db.session.execute(sa.text("SELECT staff_roles IS NULL FROM users WHERE id = :i"), {"i": user.id}).scalar())


def sql_null_staff_roles(db, user) -> None:
    """Store SQL NULL in `users.staff_roles` on an existing row (dev: 15 of 30 users). The JSON type writes Python
    None as the text 'null', which hides the NULL case. The one copy every Phase 1 test uses."""
    db.session.execute(sa.update(User).where(User.id == user.id).values(staff_roles=sa.null()))
    db.session.commit()
    db.session.expire(user)
    assert stored_staff_roles_is_sql_null(db, user)


def make_user(db, *, user_type=UserType.INDIVIDUAL, role=UserRole.CUSTOMER, staff_roles=SQL_NULL):
    n = next(_seq)
    user = User(
        phone=f"+99890555{n:04d}", password_hash="not-a-real-hash", first_name="Parity", last_name=str(n),
        user_type=user_type, role=role if role is not None else UserRole.CUSTOMER,
        status=UserStatus.ACTIVE, is_verified=True, created_at=datetime.now(UTC),
    )
    if staff_roles is not SQL_NULL:
        user.staff_roles = staff_roles
    db.session.add(user)
    db.session.commit()
    forced = {}
    if staff_roles is SQL_NULL:
        forced["staff_roles"] = sa.null()
    if role is None:
        forced["role"] = sa.null()
    if forced:
        db.session.execute(sa.update(User).where(User.id == user.id).values(**forced))
        db.session.commit()
    db.session.refresh(user)
    assert stored_staff_roles_is_sql_null(db, user) is (staff_roles is SQL_NULL), _shape_id(staff_roles)  # harness self-check
    return user


def shape_rows(db, user_type):
    return [make_user(db, user_type=user_type, role=r, staff_roles=s) for r, s in itertools.product(ROLES, STAFF_ROLES_SHAPES)]


def assert_python_equals_sql(db, rows):
    db.session.expire_all()
    ids = {u.id for u in rows}
    python_staff = {u.id for u in rows if StaffService.is_staff(u)}
    sql_staff = {u.id for u in User.query.filter(StaffService.staff_member_clause(), User.id.in_(ids))}
    sql_not_staff = {u.id for u in User.query.filter(StaffService.non_staff_clause(), User.id.in_(ids))}
    member = aliased(User)
    aliased_staff = {
        row.id for row in db.session.query(member.id).filter(StaffService.staff_member_clause(member), member.id.in_(ids))
    }
    assert sql_staff == python_staff
    assert aliased_staff == python_staff                 # the model= argument (Task 4's EXISTS over an alias)
    assert sql_not_staff == ids - python_staff           # two-valued: every row lands on exactly one side
    assert python_staff and ids - python_staff           # both sides are inhabited


@pytest.mark.unit
@pytest.mark.parametrize("user_type", list(UserType), ids=lambda t: t.value)
def test_is_staff_matches_staff_member_clause_for_every_shape(db, user_type):
    assert_python_equals_sql(db, shape_rows(db, user_type))


@pytest.mark.unit
def test_non_staff_clause_keeps_a_customer_whose_staff_roles_is_sql_null(db):
    customer = make_user(db)                              # individual, role customer, staff_roles SQL NULL
    no_role = make_user(db, role=None)                    # role NULL as well
    for user in (customer, no_role):
        assert stored_staff_roles_is_sql_null(db, user)
        assert StaffService.is_staff(user) is False
        assert User.query.filter(StaffService.non_staff_clause(), User.id == user.id).count() == 1
        assert User.query.filter(StaffService.staff_member_clause(), User.id == user.id).count() == 0
        for role in STAFF_ROLES:                          # each per-role filter is two-valued on its own
            assert User.query.filter(sa.not_(StaffService.staff_role_member_filter(role)), User.id == user.id).count() == 1, role


@pytest.mark.unit
@pytest.mark.parametrize("staff_roles", [SQL_NULL, []], ids=["sql_null", "empty"])
@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.MANAGER], ids=lambda r: r.value)
def test_an_admin_or_manager_with_no_staff_roles_is_staff(db, role, staff_roles):
    user = make_user(db, user_type=UserType.INDIVIDUAL, role=role, staff_roles=staff_roles)   # the bulk assign_role shape
    assert StaffService.is_staff(user) is True
    assert StaffService._extract_staff_roles(user) == []        # the staff-bot list is not the staff rule (O1)
    assert User.query.filter(StaffService.staff_member_clause(), User.id == user.id).count() == 1
    assert User.query.filter(StaffService.non_staff_clause(), User.id == user.id).count() == 0


@pytest.mark.unit
@pytest.mark.parametrize("staff_roles", [SQL_NULL, []], ids=["sql_null", "empty"])
def test_a_stored_staff_type_without_any_role_is_not_staff(db, staff_roles):
    user = make_user(db, user_type=UserType.STAFF, role=UserRole.CUSTOMER, staff_roles=staff_roles)   # O2
    assert StaffService.is_staff(user) is False
    assert User.query.filter(StaffService.staff_member_clause(), User.id == user.id).count() == 0
    assert User.query.filter(StaffService.non_staff_clause(), User.id == user.id).count() == 1


@pytest.mark.unit
def test_every_bot_role_holder_is_staff(db):
    rows = shape_rows(db, UserType.INDIVIDUAL)
    db.session.expire_all()
    admin_and_manager = {UserRole.ADMIN.value, UserRole.MANAGER.value}
    for user in rows:
        bot_roles = StaffService._extract_staff_roles(user)
        if bot_roles:
            assert StaffService.is_staff(user), user.id
        elif StaffService.is_staff(user):                       # staff without a bot role: admin or manager only
            held = set(StaffService._normalize_staff_roles_input(user.staff_roles, allowed=STAFF_ROLES))
            held.add(StaffService._normalize_role_value(user.role))
            assert held & set(STAFF_ROLES) <= admin_and_manager, user.id
    assert set(STAFF_BOT_ROLES) < set(STAFF_ROLES)
    assert set(STAFF_ROLES) - set(STAFF_BOT_ROLES) == admin_and_manager


@pytest.mark.unit
def test_the_bot_role_normaliser_keeps_only_bot_roles_by_default():
    raw = ["admin", "operator", "operator", "manager", "sales_agent"]
    assert StaffService._normalize_staff_roles_input(raw) == ["operator", "sales_agent"]
    assert StaffService._normalize_staff_roles_input(raw, allowed=STAFF_ROLES) == ["admin", "operator", "manager", "sales_agent"]
    assert StaffService._normalize_staff_roles_input('["manager", "delivery_driver"]', allowed=STAFF_ROLES) == [
        "manager", "delivery_driver",
    ]


@pytest.mark.unit
def test_the_utils_staff_role_values_are_the_shared_tuple():
    assert isinstance(STAFF_ROLE_VALUES, frozenset)
    assert STAFF_ROLE_VALUES == frozenset(STAFF_ROLES)
    assert len(STAFF_ROLES) == len(set(STAFF_ROLES))
    assert {UserRole(r) for r in STAFF_ROLES} == set(UserRole) - {UserRole.CUSTOMER}   # O1: every role but customer


@pytest.mark.integration
def test_the_operator_and_sales_agent_rosters_are_unchanged(app, db, admin_claim_headers):
    """A regression pin: green before and after. The COALESCE must not add or drop a positive match."""
    by_column = {r: make_user(db, role=UserRole(r)) for r in STAFF_ROLES}                       # staff_roles SQL NULL
    by_json = {r: make_user(db, role=UserRole.CUSTOMER, staff_roles=[r]) for r in STAFF_ROLES}
    customer_null = make_user(db)
    role_null = make_user(db, role=None)
    ids = {u.id for u in [*by_column.values(), *by_json.values(), customer_null, role_null]}
    for r in STAFF_ROLES:
        matched = {u.id for u in User.query.filter(StaffService.staff_role_member_filter(r), User.id.in_(ids))}
        assert matched == {by_column[r].id, by_json[r].id}, r

    client = app.test_client()                            # a fresh client: the session one leaks auth cookies
    operators = client.get("/api/v1/admin/staff/operators", headers=admin_claim_headers)
    assert operators.status_code == 200
    assert {row["id"] for row in operators.get_json()["data"]["items"]} == {
        by_column["operator"].id, by_json["operator"].id,
    }
    agents = client.get("/api/v1/admin/staff/sales-agents", headers=admin_claim_headers)
    assert agents.status_code == 200
    assert {row["user_id"] for row in agents.get_json()["data"]["items"]} == {
        by_column["sales_agent"].id, by_json["sales_agent"].id,
    }
