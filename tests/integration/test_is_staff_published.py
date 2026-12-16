"""`is_staff` is published on every user payload, decided only by StaffService.is_staff (Phase 1, spec §5.4 row 4).

The admin Users page draws its Staff tag from this field (admin_ui Users.staffTag.test.js). `user_type` stays the
stored value. There is no /auth/verify route: User.to_dict covers /auth/link-phone-account/verify, telegram-register
and the staff roles PUT; serialize_user_admin covers the admin list, detail, create, update, status and unlock answers;
AuthService.get_user_profile_data covers /auth/profile.
"""
from datetime import UTC, datetime

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.user import User
from business_app.services.staff_service import StaffService
from business_app.utils.password_security import hash_password
from shared.enums import EntitySubtype, UserRole, UserStatus, UserType
from tests.unit.test_staff_member_parity import sql_null_staff_roles

USERS = "/api/v1/admin/users"
PROFILE = "/api/v1/auth/profile"
ROLES = "/api/v1/admin/staff/users/{}/roles"

# The four shapes, in `people` order. True/True follow O1 (admin/manager by role count) and D13 (dev 66/67);
# the last False follows O2 (a stored `staff` with no role is not staff).
EXPECTED_IS_STAFF = [True, True, False, False]
EXPECTED_USER_TYPE = ["individual", "individual", "entity", "staff"]


def _person(db, n, *, role, user_type, staff_roles, **extra):
    u = User(
        email=f"is-staff-{n}@example.com",
        phone=f"+99893520000{n}",
        password_hash=hash_password("TestPassword123!"),  # users.password_hash is NOT NULL, with no default
        first_name=f"Person{n}",
        last_name="Stafftag",
        role=role,
        user_type=user_type,
        staff_roles=staff_roles,
        status=UserStatus.ACTIVE,
        is_verified=True,
        created_at=datetime.now(UTC),
        **extra,
    )
    db.session.add(u)
    db.session.commit()
    return u


@pytest.fixture
def people(db):
    """dev 66/67 (never promoted through a door); a role-only admin (bulk assign_role); an entity customer whose
    staff_roles is SQL NULL; a legacy stored `staff` with no role (a demoted member)."""
    dev_66_shape = _person(db, 1, role=UserRole.CUSTOMER, user_type=UserType.INDIVIDUAL, staff_roles=["delivery_driver"])
    role_only_admin = _person(db, 2, role=UserRole.ADMIN, user_type=UserType.INDIVIDUAL, staff_roles=[])
    entity = _person(
        db, 3, role=UserRole.CUSTOMER, user_type=UserType.ENTITY, staff_roles=None,
        entity_subtype=EntitySubtype.WORKPLACE, company_name="ACME",
    )
    legacy_staff = _person(db, 4, role=UserRole.CUSTOMER, user_type=UserType.STAFF, staff_roles=[])
    sql_null_staff_roles(db, entity)  # the real SQL NULL, not the JSON text 'null' (15 of 30 dev users)
    return [dev_66_shape, role_only_admin, entity, legacy_staff]


def _list_rows(app, headers):
    resp = app.test_client().get(USERS, query_string={"per_page": 100}, headers=headers)
    assert resp.status_code == 200, resp.get_json()
    return {row["id"]: row for row in resp.get_json()["data"]["items"]}


@pytest.mark.integration
def test_admin_user_list_and_detail_publish_is_staff_from_roles(app, db, people, admin_claim_headers):
    rows = _list_rows(app, admin_claim_headers)
    listed = [rows[p.id]["is_staff"] for p in people]
    details = []
    for p in people:
        resp = app.test_client().get(f"{USERS}/{p.id}", headers=admin_claim_headers)
        assert resp.status_code == 200, resp.get_json()
        details.append(resp.get_json()["data"]["user"])

    assert all(type(v) is bool for v in listed + [d["is_staff"] for d in details])   # never null, never 0/1
    assert listed == EXPECTED_IS_STAFF
    assert [d["is_staff"] for d in details] == EXPECTED_IS_STAFF
    assert listed == [StaffService.is_staff(p) for p in people]                     # the one predicate decides
    assert [rows[p.id]["user_type"] for p in people] == EXPECTED_USER_TYPE           # stored type, unchanged
    assert [d["user_type"] for d in details] == EXPECTED_USER_TYPE


@pytest.mark.integration
def test_profile_publishes_is_staff(app, db, people, sample_user):
    for person, expected in ((people[0], True), (sample_user, False)):
        with app.app_context():
            token = create_access_token(identity=str(person.id))
        resp = app.test_client().get(PROFILE, headers={"Authorization": f"Bearer {token}"})

        assert resp.status_code == 200, resp.get_json()
        assert resp.get_json()["data"]["is_staff"] is expected
        assert StaffService.is_staff(person) is expected


@pytest.mark.integration
def test_the_staff_roles_put_response_carries_is_staff(app, db, sample_user, admin_claim_headers):
    """The Staff Management roles form (`test_role_change_ends_sessions._staff_management_roles`); the answer is
    User.to_dict, the same dict link-phone-account/verify and telegram-register return. `user_type` is not asserted
    here: Task 7 owns what promotion does to it."""
    assert StaffService.is_staff(sample_user) is False

    resp = app.test_client().put(ROLES.format(sample_user.id), json={"staff_roles": ["operator"]}, headers=admin_claim_headers)

    assert resp.status_code == 200, resp.get_json()
    published = resp.get_json()["data"]["user"]
    assert published["staff_roles"] == ["operator"]
    assert published["is_staff"] is True
    detail = app.test_client().get(f"{USERS}/{sample_user.id}", headers=admin_claim_headers).get_json()["data"]["user"]
    assert detail["is_staff"] is True
