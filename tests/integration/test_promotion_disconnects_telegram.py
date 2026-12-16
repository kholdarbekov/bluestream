"""Making a staff-bot member an admin disconnects their Telegram (owner, 2026-12-16).

A staff-bot invite signs in whoever opens it. A manager could open an operator's invite on their own phone, wait for
the operator to be promoted, and then sign in to the staff bot as an admin. After a promotion the account links again
with an invite, which only an admin can make for an admin's account.

An account with no staff-bot role never had an invite, and none can be made for it, so it keeps its Telegram.
"""

import json
from unittest.mock import patch

import pytest

from business_app.models.user import User
from business_app.utils.bot_webhook import _get_webhook_signature
from shared.enums import UserRole

pytestmark = pytest.mark.integration

ADMIN = "/api/v1/admin"
OPENED_BY = "700200300"


@pytest.fixture
def operator(db, sample_user):
    sample_user.role = UserRole.OPERATOR
    sample_user.staff_roles = ["operator"]
    sample_user.telegram_id = "700200100"
    sample_user.telegram_username = "operator_uz"
    db.session.commit()
    return sample_user.id


def staff_bot_sign_in(app, telegram_id, invite_token=None):
    """The staff bot's signed sign-in: a plain /start, or the one from an invite link."""
    body = json.dumps({"telegram_id": telegram_id, "invite_token": invite_token}).encode()
    signature = _get_webhook_signature(body, app.config["WEBHOOK_SECRET"])
    return app.test_client().post(
        "/api/v1/staff/auth/login",
        data=body,
        headers={"Content-Type": "application/json", "X-Bot-Webhook-Signature": signature},
    )


def invite(client, headers, user_id):
    response = client.post(f"{ADMIN}/staff/invite-link", json={"user_id": user_id}, headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["invite_token"]


def assign(client, headers, user_id, role):
    response = client.post(
        f"{ADMIN}/bulk-actions",
        json={"action": "assign_role", "target_type": "user", "target_ids": [user_id], "parameters": {"role": role}},
        headers=headers,
    )
    assert response.status_code == 200, response.get_json()


def telegram_of(db, user_id):
    db.session.expire_all()
    user = db.session.get(User, user_id)
    return user.telegram_id, user.telegram_username


def unlink(db, user_id):
    db.session.get(User, user_id).telegram_id = None
    db.session.commit()


def test_whoever_opened_the_invite_before_the_promotion_is_not_signed_in_as_the_admin(
    app, client, db, manager_claim_headers, admin_claim_headers, operator
):
    unlink(db, operator)
    opened = staff_bot_sign_in(app, OPENED_BY, invite(client, manager_claim_headers, operator))
    assert opened.status_code == 200, opened.get_json()

    assign(client, admin_claim_headers, operator, "admin")

    assert telegram_of(db, operator) == (None, None)
    refused = staff_bot_sign_in(app, OPENED_BY)
    assert refused.status_code == 403, refused.get_json()
    assert "access_token" not in refused.get_data(as_text=True)


def test_the_new_admin_links_again_with_an_admins_invite(app, client, db, admin_claim_headers, operator):
    assign(client, admin_claim_headers, operator, "admin")

    again = staff_bot_sign_in(app, "700200100", invite(client, admin_claim_headers, operator))

    assert again.status_code == 200, again.get_json()
    assert telegram_of(db, operator)[0] == "700200100"


def test_a_customer_who_never_had_a_staff_role_keeps_their_telegram(client, db, admin_claim_headers, sample_user):
    sample_user.telegram_id = "700200100"
    sample_user.telegram_username = "mijoz"
    db.session.commit()

    assign(client, admin_claim_headers, sample_user.id, "admin")

    assert telegram_of(db, sample_user.id) == ("700200100", "mijoz")


@pytest.mark.parametrize("role", ["manager", "customer"])
def test_any_other_role_change_keeps_the_telegram(client, db, admin_claim_headers, operator, role):
    assign(client, admin_claim_headers, operator, role)

    assert telegram_of(db, operator) == ("700200100", "operator_uz")


def test_giving_an_admin_the_admin_role_again_changes_nothing(client, db, admin_claim_headers, operator):
    db.session.get(User, operator).role = UserRole.ADMIN
    db.session.commit()

    assign(client, admin_claim_headers, operator, "admin")

    assert telegram_of(db, operator) == ("700200100", "operator_uz")


def test_the_command_line_does_the_same_and_ends_the_logins(app, client, db, operator):
    from scripts import admin_cli

    signed_in = staff_bot_sign_in(app, "700200100").get_json()["data"]
    email = db.session.get(User, operator).email

    assert admin_cli.change_user_role(app, email, "admin") is True

    assert telegram_of(db, operator) == (None, None)
    refreshed = app.test_client().post(
        "/api/v1/staff/auth/refresh", headers={"Authorization": f"Bearer {signed_in['refresh_token']}"}
    )
    assert refreshed.status_code == 401, refreshed.get_json()


def test_a_promotion_that_cannot_end_the_logins_saves_nothing(client, db, admin_claim_headers, operator):
    with patch(
        "business_app.services.session_revocation_service.SessionRevocationService.revoke_all",
        side_effect=RuntimeError("redis down"),
    ):
        client.post(
            f"{ADMIN}/bulk-actions",
            json={
                "action": "assign_role",
                "target_type": "user",
                "target_ids": [operator],
                "parameters": {"role": "admin"},
            },
            headers=admin_claim_headers,
        )

    assert telegram_of(db, operator) == ("700200100", "operator_uz")
    assert db.session.get(User, operator).role == UserRole.OPERATOR
