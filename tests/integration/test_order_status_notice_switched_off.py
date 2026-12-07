"""The generic "your order is now <status>" notice is switched off (owner decision 2026-12-07).

It never had a template in prod. Driven through the route the admin UI calls to confirm and to
cancel an order, `PUT /api/v1/admin/orders/<id>/status` with `{status, notes}` (+ `reason` for a
cancel, `adminService.updateOrderStatus`), every Celery publish is recorded and none is a
customer status notice. Mocked: only the Celery publish.
"""

import pytest

from business_app.models.order import Order
from business_app.tasks import notification_tasks
from shared.enums import DeliveryStatus, OrderStatus
from tests.integration.test_forward_move_guard_awaiting_new_date import _order
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

ADMIN_STATUS = "/api/v1/admin/orders/{}/status"


def _status_notices(enqueued):  # noqa: F811
    return [call for call in enqueued if "send_order_notification" in call[0]]


def test_the_status_notice_task_no_longer_exists():
    assert not hasattr(notification_tasks, "send_order_notification_task")


def test_an_admin_confirming_then_cancelling_an_order_publishes_no_status_notice(
    client, db, admin_claim_headers, sample_user, enqueued  # noqa: F811
):
    order_id = _order(
        db,
        sample_user,
        number="ORD-NOTICE-OFF",
        order_status=OrderStatus.PENDING,
        delivery_status=DeliveryStatus.SCHEDULED,
    )
    enqueued.clear()

    confirmed = client.put(
        ADMIN_STATUS.format(order_id), json={"status": "confirmed", "notes": "Checked"}, headers=admin_claim_headers
    )

    assert confirmed.status_code == 200, confirmed.get_data(as_text=True)
    assert confirmed.get_json()["data"]["order"]["status"] == "confirmed"
    assert _status_notices(enqueued) == []

    cancelled = client.put(
        ADMIN_STATUS.format(order_id),
        json={"status": "cancelled", "notes": "Sorry", "reason": "Customer asked to cancel"},
        headers=admin_claim_headers,
    )

    assert cancelled.status_code == 200, cancelled.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(Order, order_id).status == OrderStatus.CANCELLED
    assert _status_notices(enqueued) == []
