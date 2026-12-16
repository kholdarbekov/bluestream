"""Campaign audiences leave staff out (owner decision D13, "marketing no"; Phase 1 O10).

Staff-ness is the role SSOT (`StaffService.is_staff` / `non_staff_clause`), never the stored customer type. A staff
member who orders at home is still a customer by `role`, so every audience the backend builds must drop them:
all, active and new customers, loyalty members, and a criteria segment. Recipients the admin chose by id
(`specific_user_ids`, a segment's `user_ids`) are sent as chosen.

Each campaign is created and sent the way the admin panel does it (Notifications.js `normalizeCampaignPayload`,
then Send now). Only Celery's `apply_async` is faked. The promoted person is promoted through the panel's
Delivery persons form.
"""

from datetime import datetime, timedelta, timezone

import pytest

from business_app.models.analytics import UserSegment
from business_app.models.loyalty import LoyaltyProgram
from business_app.models.notification import NotificationCampaign
from business_app.models.user import User
from business_app.services.staff_service import StaffService
from shared.enums import UserRole, UserType
from tests.integration.reorder_reminder_builders import at, delivered_order, make_customer
from tests.integration.test_admin_picked_datetimes_are_instants import _campaign_body, apply_async  # noqa: F401  (fixture)
from tests.integration.test_role_change_ends_sessions import _delivery_persons_form
from tests.integration.tier_discount_factory import seed_account
from tests.unit.test_staff_member_parity import sql_null_staff_roles

pytestmark = pytest.mark.integration

CAMPAIGNS = "/api/v1/admin/notification-campaigns"

CUSTOMERS = {"plain", "null_staff_roles", "legacy_staff_type_no_role"}
STAFF = {"driver_roles_typed_individual", "promoted", "role_only_admin"}


@pytest.fixture
def people(app, db, admin_claim_headers):
    """Six accounts, each signed up yesterday, with one delivered order and a loyalty account, so every audience
    would reach all of them if role and staff-ness were not read."""
    recent = datetime.now(timezone.utc) - timedelta(days=1)
    program = LoyaltyProgram(name="Club", is_active=True, is_default=True, uzs_per_point=250)
    db.session.add(program)
    db.session.commit()
    built = {
        "plain": make_customer(db, created_at=recent),
        "null_staff_roles": make_customer(db, created_at=recent),
        "legacy_staff_type_no_role": make_customer(db, user_type=UserType.STAFF, created_at=recent),  # O2
        "driver_roles_typed_individual": make_customer(db, staff_roles=["delivery_driver"], created_at=recent),  # dev 66, 67
        "promoted": make_customer(db, created_at=recent),
        "role_only_admin": make_customer(db, role=UserRole.ADMIN, created_at=recent),  # bulk assign_role shape
    }
    sql_null_staff_roles(db, built["null_staff_roles"])  # SQL NULL, not the JSON text 'null' (15 of 30 on dev)

    method, url, body = _delivery_persons_form(built["promoted"])
    promoted = app.test_client().open(url, method=method, headers=admin_claim_headers, json=body)
    assert promoted.status_code == 201, promoted.get_json()

    db.session.expire_all()
    built = {name: db.session.get(User, user.id) for name, user in built.items()}
    for user in built.values():
        delivered_order(db, user, at(-10))
        seed_account(db, user, program)
    assert {name for name, user in built.items() if StaffService.is_staff(user)} == STAFF
    assert built["promoted"].role == UserRole.CUSTOMER
    return built


def _names(people, ids):
    by_id = {user.id: name for name, user in people.items()}
    return {by_id.get(user_id, f"user {user_id}") for user_id in ids}


def _queued(app, db, headers, **audience):
    """Create, then Send now, as the panel does; returns the recipient snapshot the send task works through."""
    client = app.test_client()
    body = _campaign_body(None, specific_user_ids=[], scheduled_at=None)
    body.update(audience)
    created = client.post(CAMPAIGNS, json=body, headers=headers)
    assert created.status_code == 201, created.get_json()
    campaign_id = created.get_json()["data"]["campaign"]["id"]
    sent = client.post(f"{CAMPAIGNS}/{campaign_id}/send", json={"send_now": True}, headers=headers)
    assert sent.status_code == 200, sent.get_json()
    db.session.expire_all()
    snapshot = set(db.session.get(NotificationCampaign, campaign_id).recipient_ids_snapshot)
    assert sent.get_json()["data"]["campaign"]["recipient_count"] == len(snapshot)
    return snapshot


@pytest.mark.parametrize("audience", ["all_customers", "active_customers", "new_customers", "loyalty_members"])
def test_no_customer_audience_includes_a_staff_member(app, db, people, admin_claim_headers, apply_async, audience):
    recipients = _queued(app, db, admin_claim_headers, target_audience=audience)

    assert _names(people, recipients) == CUSTOMERS


def test_a_custom_segment_leaves_staff_out(app, db, people, admin_claim_headers, apply_async):
    segment = UserSegment(name="Ordered at least once", criteria={"has_orders": True}, is_active=True)
    db.session.add(segment)
    db.session.commit()

    recipients = _queued(
        app, db, admin_claim_headers, target_audience="custom_segment", target_segment_id=segment.id
    )

    assert _names(people, recipients) == CUSTOMERS


@pytest.mark.parametrize("chosen_by", ["specific_user_ids", "segment_user_ids"])
def test_explicitly_chosen_recipients_are_sent_as_chosen(app, db, people, admin_claim_headers, apply_async, chosen_by):
    chosen = sorted(user.id for user in people.values())
    if chosen_by == "specific_user_ids":
        audience = {"target_audience": "custom_segment", "specific_user_ids": chosen}
    else:
        segment = UserSegment(name="Hand-picked", criteria={"user_ids": chosen}, is_active=True)
        db.session.add(segment)
        db.session.commit()
        audience = {"target_audience": "custom_segment", "target_segment_id": segment.id}

    recipients = _queued(app, db, admin_claim_headers, **audience)

    assert _names(people, recipients) == CUSTOMERS | STAFF
