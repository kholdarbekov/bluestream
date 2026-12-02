"""PUT /api/v1/admin/users/<id>/status: nobody takes their own account out of service; and
POST /api/v1/admin/users/<id>/unlock: nobody unlocks their own account.

The Users page offers Deactivate (`inactive`) since Task 43 replaced its "Suspend" (`suspended`, which the route refuses
as invalid). An inactive account cannot sign in, so the self-guard refuses any status but `active` on yourself, with
its existing 400 and message. Driven through the route the Users page calls, with the body it sends and an admin
role-claim token (`manager_or_higher_required` reads the claim).
"""

import pytest

from business_app.models.user import User
from shared.enums import UserStatus

STATUS = "/api/v1/admin/users/{}/status"
UNLOCK = "/api/v1/admin/users/{}/unlock"


@pytest.mark.integration
@pytest.mark.parametrize("status", ["inactive", "banned", "pending_verification"])
def test_an_admin_cannot_take_his_own_account_out_of_service(client, db, admin_user, admin_claim_headers, status):
    response = client.put(
        STATUS.format(admin_user.id), json={"status": status, "reason": "x"}, headers=admin_claim_headers
    )

    assert response.status_code == 400, response.get_json()
    body = response.get_json()
    assert "Cannot suspend or ban your own account" in str(body)
    db.session.expire_all()
    assert db.session.get(User, admin_user.id).status == UserStatus.ACTIVE


@pytest.mark.integration
def test_an_admin_may_keep_himself_active(client, db, admin_user, admin_claim_headers):
    response = client.put(
        STATUS.format(admin_user.id), json={"status": "active", "reason": "x"}, headers=admin_claim_headers
    )

    assert response.status_code == 200, response.get_json()


@pytest.mark.integration
def test_an_admin_may_deactivate_another_user(client, db, admin_claim_headers, sample_user):
    response = client.put(
        STATUS.format(sample_user.id), json={"status": "inactive", "reason": "x"}, headers=admin_claim_headers
    )

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert db.session.get(User, sample_user.id).status == UserStatus.INACTIVE


# Both self-guards compare the JWT identity (a string) with the route's `<int:user_id>`: until Task 43 they compared the
# two as they came, so neither ever fired.


def _admin_claim_token_headers(app, user):
    from flask_jwt_extended import create_access_token

    with app.app_context():
        token = create_access_token(identity=str(user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


@pytest.mark.integration
def test_an_admin_cannot_unlock_his_own_account(app, client, db, admin_user):
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()

    response = client.post(UNLOCK.format(admin_user.id), headers=_admin_claim_token_headers(app, admin_user))

    assert response.status_code == 400, response.get_json()
    assert "Cannot unlock your own account" in str(response.get_json())


@pytest.mark.integration
def test_an_admin_may_unlock_another_user(app, client, db, admin_user, sample_user):
    from datetime import UTC, datetime, timedelta

    admin_user.status = UserStatus.ACTIVE.value
    sample_user.account_locked_until = datetime.now(UTC) + timedelta(minutes=30)
    sample_user.failed_login_attempts = 5
    db.session.commit()

    response = client.post(UNLOCK.format(sample_user.id), headers=_admin_claim_token_headers(app, admin_user))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    unlocked = db.session.get(User, sample_user.id)
    assert (unlocked.account_locked_until, unlocked.failed_login_attempts) == (None, 0)
