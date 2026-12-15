"""The order-level delivery-zone rules (owner decisions 2026-12-14; plan docs/superpowers/plans/
2026-12-14-zone-refusal-build-plan.md §1.3).

Both rules are built on the ONE address-level rule, `geo_validation.address_in_delivery_zone` (a placed pin inside
TASHKENT_POLYGON); neither restates the polygon test:

- `zone_hold(order)`: the CONFIRM / RELEASE rule. An open order (Pending, Confirmed, Preparing) with no Delivery row
  whose address the zone refuses is never confirmed, never released to drivers, and is flagged to an admin. A Delivery
  row that already exists is honoured (decision 4).
- `card_payment_refused(order)`: the CARD rule. No card payment link is minted, reopened as Pay, shown or accepted
  (Click PREPARE) for an order whose address the zone refuses, with or without a Delivery row (decision 1).

The admin flag is derived (no column): `zone_hold` answers it, `zone_hold_order_ids` lists it for the Orders filter,
and `alert_once` is the push the two sweeps send, once a week per order.
"""

import logging
import os
from datetime import datetime
from typing import List
from zoneinfo import ZoneInfo

from flask import current_app

from business_app import db, redis_client
from business_app.models.delivery import Delivery
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.services.order_schedule_service import RELEASABLE_ORDER_STATUSES
from business_app.utils import slack_alerts
from business_app.utils.address_helpers import address_display_label
from business_app.utils.geo_validation import address_in_delivery_zone, order_address_outside_zone_error
from business_app.utils.state_validators import coerce_order_status
from shared.constants import DISPLAY_TIMEZONE
from shared.enums import OrderStatus, PaymentStatus
from shared.redis_keyspace import RedisKeyspace

logger = logging.getLogger(__name__)

# Every status an order can be confirmed from or released in: PENDING plus the release sweep's own statuses
# (CONFIRMED, PREPARING), imported, never restated.
ZONE_HOLD_STATUSES = frozenset({OrderStatus.PENDING, *RELEASABLE_ORDER_STATUSES})

# One Slack nudge per held order per week: the sweeps skip a held order every tick.
ZONE_HOLD_ALERT_TTL_SECONDS = 7 * 24 * 3600

ORDERS_PAGE_PATH = "/orders"


class OrderZoneService:
    """The order-level answers of the delivery-zone rule. Stateless."""

    @staticmethod
    def zone_hold(order) -> bool:
        """THE order-level CONFIRM / RELEASE rule. True for an open order (Pending / Confirmed / Preparing) that has
        no Delivery row yet and whose address `address_in_delivery_zone` refuses. Such an order is never confirmed,
        never released and is flagged to an admin. A Delivery row that already exists is honoured (decision 4)."""
        return (
            coerce_order_status(order.status) in ZONE_HOLD_STATUSES
            and order.delivery is None
            and not address_in_delivery_zone(order.delivery_address)
        )

    @staticmethod
    def card_payment_refused(order) -> bool:
        """THE CARD rule (decision 1, second half): no card payment link is minted, reopened as Pay, shown or
        accepted (Click PREPARE) for an order whose address `address_in_delivery_zone` refuses. Address-level on
        purpose: it holds for an order that already has a Delivery row too (held, returned to the pool, FAILED,
        delivered-unpaid), because decision 4 keeps those rows for DRIVERS only. Reads `order.delivery_address`
        only. Callers have already excluded paid / closed orders where that matters."""
        return not address_in_delivery_zone(order.delivery_address)

    @classmethod
    def assert_confirmable(cls, order) -> None:
        """Refuse (`order_address_outside_zone_error`, the coded 400) to confirm an order `zone_hold` holds."""
        if cls.zone_hold(order):
            raise order_address_outside_zone_error()

    @staticmethod
    def zone_hold_order_ids() -> List[int]:
        """Ids of every zone-held order, ascending: one SELECT of the open orders with no Delivery row (outer join
        deliveries, outer join addresses, returning id / latitude / longitude), filtered in Python by
        `address_in_delivery_zone` (the polygon cannot be tested in SQL). A bounded set: open orders not yet handed
        to drivers."""
        rows = (
            db.session.query(Order.id, UserAddress.latitude, UserAddress.longitude)
            .outerjoin(Delivery, Delivery.order_id == Order.id)
            .outerjoin(UserAddress, UserAddress.id == Order.delivery_address_id)
            .filter(Order.status.in_(list(ZONE_HOLD_STATUSES)), Delivery.id.is_(None))
            .order_by(Order.id)
            .all()
        )
        return [row.id for row in rows if not address_in_delivery_zone(row)]

    @classmethod
    def alert_once(cls, order, *, stage: str) -> bool:
        """Post the held order to the admins' Slack alerts channel (`slack_alerts.send_slack_alert`, #alerts-prod, as
        bottle disputes) once per order per ZONE_HOLD_ALERT_TTL_SECONDS: SET NX on
        `RedisKeyspace.order_zone_hold_alert(order.id)`. Redis unavailable (no client, or the SET raises): log ONE
        warning and post nothing (a 5-minute sweep would otherwise post every held order every tick); the Orders
        filter stays the flag. `stage`: "pending" (auto-confirm skipped it) | "confirmed" (the release sweep skipped
        it). A post Slack did not accept (`send_slack_alert` answered False: an HTTP error, a timeout, no webhook; or
        it raised) gives the marker back, best effort, so the next sweep tick tries again instead of the week's one
        alert being lost. Never raises. True when Slack accepted the post."""
        order_id = getattr(order, "id", None)
        try:
            if redis_client is None:
                raise RuntimeError("no Redis client")
            first = bool(
                redis_client.set(
                    RedisKeyspace.order_zone_hold_alert(order_id), "1", nx=True, ex=ZONE_HOLD_ALERT_TTL_SECONDS
                )
            )
        except Exception as exc:  # noqa: BLE001 - a dedupe marker: without it nothing is posted
            logger.warning(
                "order %s is held outside the delivery zone (%s); Redis unavailable (%s), so no Slack alert was "
                "posted: the Orders page filter 'Outside delivery zone' lists it",
                order_id,
                stage,
                type(exc).__name__,
                extra={"flow": "order_zone_hold", "step": "alert_redis_unavailable", "order_id": order_id},
            )
            return False
        if not first:
            return False
        try:
            posted = slack_alerts.send_slack_alert(cls._alert_text(order))
        except Exception as exc:  # noqa: BLE001 - the alert is best-effort: the Orders filter stays the flag
            logger.warning(
                "order %s zone-hold Slack alert failed (%s)",
                order_id,
                type(exc).__name__,
                extra={"flow": "order_zone_hold", "step": "alert_failed", "order_id": order_id},
            )
            posted = False
        if not posted:
            _release_alert_marker(order_id)
            return False
        logger.info(
            "order %s held outside the delivery zone (%s); Slack alert posted",
            order_id,
            stage,
            extra={"flow": "order_zone_hold", "step": "alert_sent", "order_id": order_id, "stage": stage},
        )
        return True

    @staticmethod
    def _alert_text(order) -> str:
        """The Slack message, in English, in the house style of `bottle_notifications.notify_admins_transfer_disputed`:
        the title with the order number, one fact per line, the time in the display timezone with the environment,
        and where to act (the admin Orders page, config `ADMIN_UI_BASE_URL`)."""
        status = coerce_order_status(order.status)
        status_label = status.value.replace("_", " ").capitalize() if status is not None else str(order.status)
        payment = getattr(order, "payment", None)
        method = getattr(order, "payment_method", None) or getattr(payment, "payment_method", None)
        method_label = getattr(method, "value", method) or "none"
        paid = bool(getattr(order, "is_paid", False)) or (
            payment is not None and getattr(payment, "status", None) == PaymentStatus.COMPLETED
        )
        delivery_date = order.delivery_date.isoformat() if order.delivery_date else "none"
        address = order.delivery_address
        if address is None:
            address_line = "none — no address"
        else:
            pin = getattr(address, "latitude", None) is not None and getattr(address, "longitude", None) is not None
            address_line = (
                f"{_slack_text(address_display_label(address) or '')} — "
                f"{'pin outside the zone' if pin else 'no map pin'}"
            )
        timestamp = datetime.now(ZoneInfo(DISPLAY_TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S %z")
        admin_site = (current_app.config.get("ADMIN_UI_BASE_URL") or "").rstrip("/")
        return (
            f"⚠️ *Order outside the delivery zone* — {_slack_text(str(order.order_number))}\n"
            f"Status: {status_label}, payment: {method_label} {'paid' if paid else 'unpaid'}, "
            f"delivery date: {delivery_date}\n"
            f"Address: {address_line}\n"
            "It will not be confirmed or sent to drivers. Change the order's address (Orders page, Change address) "
            "or cancel it.\n"
            f"Time: {timestamp} | Env: {os.environ.get('FLASK_ENV', 'unknown')} | "
            f'Orders page, filter "Outside delivery zone": {admin_site}{ORDERS_PAGE_PATH}'
        )


def _release_alert_marker(order_id) -> None:
    """Give back the week's dedupe marker of a post Slack did not accept, so the next tick retries it. Best effort: a
    marker that cannot be deleted only delays the retry to its expiry."""
    try:
        redis_client.delete(RedisKeyspace.order_zone_hold_alert(order_id))
    except Exception as exc:  # noqa: BLE001 - best effort: the marker expires on its own
        logger.warning(
            "order %s zone-hold alert marker could not be released (%s); the alert retries when it expires",
            order_id,
            type(exc).__name__,
            extra={"flow": "order_zone_hold", "step": "alert_marker_release_failed", "order_id": order_id},
        )


def _slack_text(text: str) -> str:
    """Customer-typed text, safe in a Slack message: `<...>` is a link or a mention there and `&` starts an entity,
    so these three are escaped the way Slack documents (as `bottle_notifications._slack_text` does)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
