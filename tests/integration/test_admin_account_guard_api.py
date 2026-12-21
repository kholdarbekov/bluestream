"""Only an admin changes an account's role, and only an admin edits or blocks an admin's account (owner, 2026-12-16).

Before, a manager's login passed `POST /admin/bulk-actions` (it needs any ONE of manage_users / manage_orders /
manage_products), and `assign_role` never looked at who asked: a manager could make anybody an admin, himself
included, or turn an admin into a customer. The status route and the staff forms had the same gap: a manager could ban
an admin, or change the login email of an admin who also holds a staff role.

Every door is driven with the body the admin panel sends (adminService.js, staffService.js, salesAgentService), by a
manager and then by an admin.
"""

import json

import pytest

from business_app.models.delivery import DeliveryPerson
from business_app.models.sales import SalesAgentProfile
from business_app.models.user import User
from business_app.utils.bot_webhook import _get_webhook_signature
from business_app.utils.password_security import hash_password
from shared.enums import UserRole, UserStatus
from tests.integration.staff_departure_builders import error_code

pytestmark = pytest.mark.integration

ADMIN = "/api/v1/admin"
PROTECTED = "ADMIN_ACCOUNT_PROTECTED"


def value(stored):
    return stored.value if hasattr(stored, "value") else stored


def account(user):
    """What a refused edit must leave as it was."""
    return (
        value(user.role),
        value(user.status),
        sorted(user.staff_roles or []),
        user.email,
        user.phone,
        user.first_name,
        user.last_name,
    )


def stored_account(db, user_id):
    db.session.expire_all()
    return account(db.session.get(User, user_id))


def assign_role(client, headers, user_id, role):
    return client.post(
        f"{ADMIN}/bulk-actions",
        json={"action": "assign_role", "target_type": "user", "target_ids": [user_id], "parameters": {"role": role}},
        headers=headers,
    )


def staff_bot_sign_in(app, client, telegram_id, invite_token):
    """Opening an invite link: the staff bot's signed sign-in with the token from it."""
    body = json.dumps({"telegram_id": telegram_id, "invite_token": invite_token}).encode()
    signature = _get_webhook_signature(body, app.config["WEBHOOK_SECRET"])
    return client.post(
        "/api/v1/staff/auth/login",
        data=body,
        headers={"Content-Type": "application/json", "X-Bot-Webhook-Signature": signature},
    )


@pytest.fixture
def owner_who_also_works(db):
    """An admin who also drives, takes phone orders and sells, as the owner's own account does."""
    user = User(
        email="owner-works@example.com",
        phone="+998901239070",
        password_hash=hash_password("OwnerPassword123!"),
        first_name="Olim",
        last_name="Egasi",
        role=UserRole.ADMIN,
        status=UserStatus.ACTIVE,
        staff_roles=["delivery_driver", "operator", "sales_agent"],
        is_verified=True,
    )
    db.session.add(user)
    db.session.flush()
    driver = DeliveryPerson(user_id=user.id, full_name="Olim Egasi", phone=user.phone, is_active=True)
    agent = SalesAgentProfile(user_id=user.id, is_active=True, districts=[])
    db.session.add_all([driver, agent])
    db.session.commit()
    return user


@pytest.fixture
def plain_admin(db):
    """An admin with no staff role: the Create forms can still reach him by phone."""
    user = User(
        email="plain-admin@example.com",
        phone="+998901239071",
        password_hash=hash_password("AdminTwo123!"),
        first_name="Anvar",
        last_name="Admin",
        role=UserRole.ADMIN,
        status=UserStatus.ACTIVE,
        is_verified=True,
    )
    db.session.add(user)
    db.session.commit()
    return user


class TestRolesAreAnAdminsDecision:
    @pytest.mark.parametrize("role", ["admin", "manager", "operator", "customer"])
    def test_a_manager_cannot_give_anybody_a_role(self, client, db, manager_claim_headers, sample_user, role):
        before = account(sample_user)

        response = assign_role(client, manager_claim_headers, sample_user.id, role)

        assert response.status_code == 403, response.get_json()
        assert stored_account(db, sample_user.id) == before

    def test_a_manager_cannot_make_himself_an_admin(self, client, db, manager_claim_headers, manager_user):
        response = assign_role(client, manager_claim_headers, manager_user.id, "admin")

        assert response.status_code == 403, response.get_json()
        assert stored_account(db, manager_user.id)[0] == "manager"

    def test_a_manager_cannot_demote_an_admin(self, client, db, manager_claim_headers, plain_admin):
        response = assign_role(client, manager_claim_headers, plain_admin.id, "customer")

        assert response.status_code == 403, response.get_json()
        assert stored_account(db, plain_admin.id)[0] == "admin"

    def test_an_admin_still_assigns_roles(self, client, db, admin_claim_headers, sample_user):
        response = assign_role(client, admin_claim_headers, sample_user.id, "manager")

        assert response.status_code == 200, response.get_json()
        assert response.get_json()["data"]["results"]["success_count"] == 1
        assert stored_account(db, sample_user.id)[0] == "manager"

    def test_a_manager_keeps_the_bulk_actions_that_change_no_role(
        self, client, db, manager_claim_headers, sample_user
    ):
        response = client.post(
            f"{ADMIN}/bulk-actions",
            json={"action": "deactivate", "target_type": "user", "target_ids": [sample_user.id], "parameters": {}},
            headers=manager_claim_headers,
        )

        assert response.status_code == 200, response.get_json()
        assert stored_account(db, sample_user.id)[1] == "inactive"


class TestAManagerCannotTouchAnAdminsAccount:
    @pytest.mark.parametrize("status", ["banned", "inactive"])
    def test_the_status_route(self, client, db, manager_claim_headers, plain_admin, status):
        response = client.put(
            f"{ADMIN}/users/{plain_admin.id}/status",
            json={"status": status, "reason": "test"},
            headers=manager_claim_headers,
        )

        assert response.status_code == 403, response.get_json()
        assert error_code(response) == PROTECTED
        assert stored_account(db, plain_admin.id)[1] == "active"

    @pytest.mark.parametrize("action, status_before", [("deactivate", "active"), ("activate", "banned")])
    def test_bulk_status_refuses_the_admin_row_and_does_the_rest(
        self, client, db, manager_claim_headers, plain_admin, sample_user, action, status_before
    ):
        plain_admin.status = sample_user.status = UserStatus(status_before)
        db.session.commit()

        response = client.post(
            f"{ADMIN}/bulk-actions",
            json={
                "action": action,
                "target_type": "user",
                "target_ids": [plain_admin.id, sample_user.id],
                "parameters": {},
            },
            headers=manager_claim_headers,
        )

        assert response.status_code == 200, response.get_json()
        results = response.get_json()["data"]["results"]
        assert (results["success_count"], results["failed_count"]) == (1, 1), results
        assert [(e["user_id"], e["error_code"]) for e in results["errors"]] == [(plain_admin.id, PROTECTED)]
        assert stored_account(db, plain_admin.id)[1] == status_before
        assert stored_account(db, sample_user.id)[1] != status_before

    def edits(self, user):
        """The staff pages' edits of a person they already list: (method, url, body)."""
        person = DeliveryPerson.query.filter_by(user_id=user.id).one()
        return {
            "operator email": ("put", f"/staff/operators/{user.id}", {"email": "taken@example.com"}),
            "operator status": ("put", f"/staff/operators/{user.id}", {"status": "banned"}),
            "agent email": ("put", f"/staff/sales-agents/{user.id}", {"email": "taken@example.com"}),
            "agent switch": ("put", f"/staff/sales-agents/{user.id}/active", {"is_active": False}),
            "driver email": ("put", f"/staff/delivery-persons/{person.id}", {"email": "taken@example.com"}),
            "driver switch": ("put", f"/staff/delivery-persons/{person.id}", {"is_active": False}),
            "roles": (
                "put",
                f"/staff/users/{user.id}/roles",
                {"staff_roles": ["delivery_driver", "operator", "sales_agent"]},
            ),
        }

    EDITS = (
        "operator email",
        "operator status",
        "agent email",
        "agent switch",
        "driver email",
        "driver switch",
        "roles",
    )

    @pytest.mark.parametrize("edit", EDITS)
    def test_the_staff_pages(self, client, db, manager_claim_headers, owner_who_also_works, edit):
        user_id, before = owner_who_also_works.id, account(owner_who_also_works)
        method, url, body = self.edits(owner_who_also_works)[edit]

        response = getattr(client, method)(f"{ADMIN}{url}", json=body, headers=manager_claim_headers)

        assert response.status_code == 403, response.get_json()
        assert error_code(response) == PROTECTED
        assert stored_account(db, user_id) == before
        assert DeliveryPerson.query.filter_by(user_id=user_id).one().is_active is True
        assert SalesAgentProfile.query.filter_by(user_id=user_id).one().is_active is True

    @pytest.mark.parametrize("edit", EDITS)
    def test_an_admin_still_makes_the_same_edit(self, client, db, admin_claim_headers, owner_who_also_works, edit):
        method, url, body = self.edits(owner_who_also_works)[edit]

        response = getattr(client, method)(f"{ADMIN}{url}", json=body, headers=admin_claim_headers)

        assert response.status_code == 200, response.get_json()

    @pytest.mark.parametrize("by", ["phone", "user_id"])
    @pytest.mark.parametrize("form", ["operators", "sales-agents", "delivery-persons"])
    def test_the_create_forms_cannot_attach_to_an_admin(
        self, client, db, manager_claim_headers, plain_admin, form, by
    ):
        """Create looks the person up by phone and writes the form's name and email onto whoever it finds."""
        before = account(plain_admin)
        who = {"phone": plain_admin.phone} if by == "phone" else {"user_id": plain_admin.id}

        response = client.post(
            f"{ADMIN}/staff/{form}",
            json={**who, "full_name": "New Hire", "email": "taken@example.com"},
            headers=manager_claim_headers,
        )

        assert response.status_code == 403, response.get_json()
        assert error_code(response) == PROTECTED
        assert stored_account(db, plain_admin.id) == before
        assert DeliveryPerson.query.filter_by(user_id=plain_admin.id).count() == 0
        assert SalesAgentProfile.query.filter_by(user_id=plain_admin.id).count() == 0

    def test_a_manager_cannot_get_a_staff_bot_invite_for_an_admin(
        self, client, manager_claim_headers, owner_who_also_works
    ):
        """Whoever opens the link has the account's Telegram link moved to theirs and is signed in as its owner."""
        response = client.post(
            f"{ADMIN}/staff/invite-link",
            json={"user_id": owner_who_also_works.id, "role": "operator"},
            headers=manager_claim_headers,
        )

        assert response.status_code == 403, response.get_json()
        assert error_code(response) == PROTECTED
        assert "invite_token" not in response.get_data(as_text=True)

    def test_an_admin_still_gets_that_invite(self, client, admin_claim_headers, owner_who_also_works):
        response = client.post(
            f"{ADMIN}/staff/invite-link",
            json={"user_id": owner_who_also_works.id, "role": "operator"},
            headers=admin_claim_headers,
        )

        assert response.status_code == 200, response.get_json()
        assert response.get_json()["data"]["invite_token"]

    @pytest.mark.parametrize("issuer, opens", [("manager", False), ("admin", True)])
    def test_an_invite_made_before_a_promotion_opens_only_if_an_admin_made_it(
        self, app, client, db, manager_claim_headers, admin_claim_headers, sample_user, issuer, opens
    ):
        """The link outlives the promotion, so the rule is asked again when somebody opens it."""
        sample_user.staff_roles = ["operator"]
        sample_user.telegram_id = "700100200"
        db.session.commit()
        user_id = sample_user.id
        invite = client.post(
            f"{ADMIN}/staff/invite-link",
            json={"user_id": user_id},
            headers={"manager": manager_claim_headers, "admin": admin_claim_headers}[issuer],
        )
        assert invite.status_code == 200, invite.get_json()
        promoted = assign_role(client, admin_claim_headers, user_id, "admin")
        assert promoted.status_code == 200, promoted.get_json()

        response = staff_bot_sign_in(app, client, "700100299", invite.get_json()["data"]["invite_token"])

        db.session.expire_all()
        linked_to = db.session.get(User, user_id).telegram_id
        if opens:
            assert response.status_code == 200, response.get_json()
            assert linked_to == "700100299"
        else:
            assert response.status_code == 403, response.get_json()
            assert error_code(response) == "STAFF_INVALID_INVITE_TOKEN"
            assert "access_token" not in response.get_data(as_text=True)
            assert linked_to is None, "the promotion disconnected it, and this link must not connect another"

    def test_a_manager_still_manages_everybody_else(self, client, db, manager_claim_headers, sample_user):
        created = client.post(
            f"{ADMIN}/staff/operators",
            json={"phone": "+998901239072", "full_name": "Yangi Operator"},
            headers=manager_claim_headers,
        )
        assert created.status_code == 201, created.get_json()
        operator_id = created.get_json()["data"]["operator"]["id"]

        invite = client.post(
            f"{ADMIN}/staff/invite-link", json={"user_id": operator_id}, headers=manager_claim_headers
        )
        assert invite.status_code == 200, invite.get_json()

        blocked = client.put(
            f"{ADMIN}/users/{operator_id}/status", json={"status": "inactive"}, headers=manager_claim_headers
        )
        assert blocked.status_code == 200, blocked.get_json()
        assert stored_account(db, operator_id)[1] == "inactive"
