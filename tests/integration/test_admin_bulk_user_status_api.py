"""Admin bulk suspend / delete on users (Task 23, Step 1): the body `adminService.performBulkAction` sends.

`UserStatus` has no SUSPENDED or DELETED member (shared/enums.py), so both actions raised AttributeError, a 500 for
every user. History (task-23-report.md): both names appear only as usages, never as members, and no migration stores
either value, so the meaning is ambiguous. Owner item O1 default, pending confirmation: `suspend` -> INACTIVE
(reversible), `delete` -> refused per user as `BULK_ACTION_UNSUPPORTED`, nothing written."""

import pytest

from business_app.models.user import User
from shared.enums import UserStatus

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


def test_bulk_suspend_deactivates_the_user_reversibly(client, db, admin_claim_headers, sample_user):
    response = bulk(client, admin_claim_headers, "suspend", [sample_user.id])

    assert response.status_code == 200, response.get_json()
    results = response.get_json()["data"]["results"]
    assert (results["success_count"], results["failed_count"]) == (1, 0), results
    assert stored(db, sample_user) == UserStatus.INACTIVE

    back = bulk(client, admin_claim_headers, "activate", [sample_user.id])
    assert back.get_json()["data"]["results"]["success_count"] == 1
    assert stored(db, sample_user) == UserStatus.ACTIVE


def test_bulk_delete_is_refused_per_user_and_writes_nothing(client, db, admin_claim_headers, sample_user):
    before = stored(db, sample_user)

    response = bulk(client, admin_claim_headers, "delete", [sample_user.id])

    assert response.status_code == 200, response.get_json()
    results = response.get_json()["data"]["results"]
    assert (results["success_count"], results["failed_count"], results["total_errors"]) == (0, 1, 1), results
    assert results["errors"][0]["user_id"] == sample_user.id
    assert results["errors"][0]["error_code"] == "BULK_ACTION_UNSUPPORTED"
    assert stored(db, sample_user) == before
