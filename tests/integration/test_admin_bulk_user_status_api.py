"""Admin bulk user actions: the body `adminService.performBulkAction` sends. `suspend` and `delete` are removed
(owner decision B1): the route refuses them with 400 and writes nothing."""

import pytest

from business_app.models.user import User
from shared.enums import UserRole, UserStatus

pytestmark = pytest.mark.integration

BULK_ACTIONS = "/api/v1/admin/bulk-actions"


def bulk(client, headers, action, user_ids):
    # `adminService.performBulkAction(action, targetType, targetIds, parameters = {})`; the route's valid type is
    # "user".
    return client.post(
        BULK_ACTIONS,
        json={"action": action, "target_type": "user", "target_ids": user_ids, "parameters": {}},
        headers=headers,
    )


def stored(db, user):
    db.session.expire_all()
    row = db.session.get(User, user.id)
    return UserStatus(row.status.value if hasattr(row.status, "value") else row.status)


def test_bulk_deactivate_then_activate_round_trips(client, db, admin_claim_headers, sample_user):
    response = bulk(client, admin_claim_headers, "deactivate", [sample_user.id])

    assert response.status_code == 200, response.get_json()
    results = response.get_json()["data"]["results"]
    assert (results["success_count"], results["failed_count"]) == (1, 0), results
    assert stored(db, sample_user) == UserStatus.INACTIVE

    back = bulk(client, admin_claim_headers, "activate", [sample_user.id])
    assert back.get_json()["data"]["results"]["success_count"] == 1
    assert stored(db, sample_user) == UserStatus.ACTIVE


def test_bulk_suspend_is_refused_and_changes_nothing(client, db, admin_claim_headers, sample_user):
    before = stored(db, sample_user)

    response = bulk(client, admin_claim_headers, "suspend", [sample_user.id])

    assert response.status_code == 400, response.get_json()
    assert before == UserStatus.ACTIVE
    assert stored(db, sample_user) == UserStatus.ACTIVE


def test_bulk_delete_is_refused_and_changes_nothing(client, db, admin_claim_headers, sample_user):
    before = stored(db, sample_user)

    response = bulk(client, admin_claim_headers, "delete", [sample_user.id])

    assert response.status_code == 400, response.get_json()
    assert before == UserStatus.ACTIVE
    assert db.session.get(User, sample_user.id) is not None
    assert stored(db, sample_user) == UserStatus.ACTIVE


def test_bulk_send_email_is_refused_and_changes_nothing(client, db, admin_claim_headers, sample_user):
    response = bulk(client, admin_claim_headers, "send_email", [sample_user.id])

    assert response.status_code == 400, response.get_json()
    assert 'Invalid action "send_email" for user' in str(response.get_json())
    assert stored(db, sample_user) == UserStatus.ACTIVE


def test_bulk_deactivate_refuses_only_the_admin_himself(client, db, admin_claim_headers, admin_user, sample_user):
    other = User(
        email="bulk-other@example.com",
        phone="+998901112299",
        password_hash="x",
        first_name="Other",
        last_name="Person",
        role=UserRole.CUSTOMER,
        is_verified=True,
    )
    db.session.add(other)
    db.session.commit()

    response = bulk(client, admin_claim_headers, "deactivate", [sample_user.id, other.id, admin_user.id])

    assert response.status_code == 200, response.get_json()
    results = response.get_json()["data"]["results"]
    assert (results["success_count"], results["failed_count"]) == (2, 1), results
    assert results["errors"] == [
        {
            "user_id": admin_user.id,
            "error": "Cannot suspend or ban your own account",
            "error_code": "OWN_ACCOUNT_OUT_OF_SERVICE",
        }
    ]
    assert stored(db, sample_user) == UserStatus.INACTIVE
    assert stored(db, other) == UserStatus.INACTIVE
    assert stored(db, admin_user) == UserStatus.ACTIVE
