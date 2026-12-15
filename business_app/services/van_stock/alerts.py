"""What van stock tells Slack and the drivers (spec 2026-11-18 §6.16, §6.21, §6.24).

Every code path that opens a stock case calls `VanStockAlerts.case_opened(case_id)` after its commit. That publishes
`van_stock.alert_case_opened`, whose run (`announce_case_opened`) posts the case to Slack and asks each driver the case
names for his written explanation: this module is the one place that push is sent. A disputed load is the exception
(B22): its cases (one per product) are announced together by `VanStockAlerts.load_disputed(load_id)`, whose run
(`announce_load_disputed`) sends ONE Slack post and ONE explanation request for the whole load. An admin force-close
of a trip whose co-drivers had accessory stops under way publishes `van_stock.alert_force_close_crew_stops` the same way
(`force_close_crew_stops`, spec §6.18). A rejected van-to-van transfer publishes `van_stock.alert_transfer_rejected`
(`transfer_rejected`); one still unanswered after `STOCK_TRANSFER_ALERT_HOURS` is posted from the
`van_stock.transfer_alerts` run itself (`transfer_unanswered`) (spec §6.17, §6.21). A commit that lowered an
accessory's availability publishes `van_stock.alert_sellable_zero` per product (`sellable_zero`, called only by the
commit-time dispatcher `utils/van_stock_zero_dispatch.py`); its run (`announce_sellable_zero`) posts when the product
is out of stock, once per product per Tashkent day (spec §6.21).

House style of `services/driver_expense/alerts.py`: English, escaped (`_slack_text`), one timestamp line, the
environment, and a link to the admin page that decides the case. Times are Tashkent (`DISPLAY_TIMEZONE`), read from
the one clock.
"""

import logging
import os
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from flask import current_app

from business_app import db, redis_client
from business_app.models.bottle import DriverBottleSession
from business_app.models.order import Order
from business_app.models.product import Product
from business_app.models.user import User
from business_app.models.van_stock import StockCase, StockCount, StockLoad, StockTransfer, StockTransferLine
from business_app.models.vehicle import Vehicle
from business_app.services.bottle_notifications import _slack_text
from business_app.services.stock_ownership import stock_status
from business_app.services.van_stock.ledger import StockBalances
from business_app.services.van_stock_service import VanStockService, labels_by_id
from business_app.utils import slack_alerts, timezone_utils
from business_app.utils.local_windows import local_date
from shared.business_config import STOCK_ZERO_ALERT_KEY_TTL_HOURS
from shared.constants import DISPLAY_TIMEZONE
from shared.enums import StockCaseKind, StockCaseStatus, StockPlace, StockTransferStatus
from shared.redis_keyspace import RedisKeyspace
from shared.settings import get_setting

logger = logging.getLogger(__name__)

ADMIN_CASE_PATH = "/delivery/van-stock?case="
ADMIN_COUNT_PATH = "/delivery/van-stock?count="
ADMIN_TRANSFER_PATH = "/delivery/van-stock?transfer="
# The Van stock page: where the office receives, loads and counts (spec 2026-11-18 §6.23).
ADMIN_STOCK_PATH = "/delivery/van-stock"
# Where the office marks a stranded co-driver's stop delivered anyway (spec 2026-11-18 §6.14, §6.18).
ADMIN_ORDERS_PATH = "/orders"

# The English name of each case kind on Slack (spec §6.16 table); the admin page words them from its own seed.
CASE_KIND_LABELS = {
    StockCaseKind.VAN_SHORT.value: "Van count short",
    StockCaseKind.VAN_OVER.value: "Van count over",
    StockCaseKind.LOAD_DISPUTED.value: "Load disputed",
    StockCaseKind.DELIVERED_UNRECORDED.value: "Delivered without a recorded unit",
    StockCaseKind.TRANSFER_SHORT.value: "Transfer short",
    StockCaseKind.TRANSFER_OVER.value: "Transfer over",
    StockCaseKind.WAREHOUSE_SHORT.value: "Warehouse count short",
    StockCaseKind.WAREHOUSE_OVER.value: "Warehouse count over",
}

_WAREHOUSE = "warehouse"


def admin_site() -> str:
    return (current_app.config.get("ADMIN_UI_BASE_URL") or "").rstrip("/")


def local_time(value) -> Any:
    return timezone_utils.ensure_utc(value).astimezone(ZoneInfo(DISPLAY_TIMEZONE))


def chat_id(user_id: Optional[int]) -> Optional[int]:
    """The chat the staff bot reaches this user at, or None (no user, no Telegram id, or one that is not a number:
    logged and skipped, so one bad row costs only its own message)."""
    user = db.session.get(User, user_id) if user_id is not None else None
    if user is None or not user.telegram_id:
        return None
    try:
        return int(user.telegram_id)
    except (TypeError, ValueError):
        logger.warning("van-stock push: user %s has an unusable telegram_id %r", user.id, user.telegram_id)
        return None


def van_text(vehicle: Optional[Vehicle]) -> str:
    return _WAREHOUSE if vehicle is None else _slack_text(" ".join(filter(None, (vehicle.name, vehicle.plate_number))))


def _van_of(vehicle_id: Optional[int]) -> str:
    """A van by id as Slack names it, or "no van"."""
    vehicle = db.session.get(Vehicle, vehicle_id) if vehicle_id is not None else None
    return "no van" if vehicle is None else van_text(vehicle)


def _person_text(user_id: Optional[int], fallback: str) -> str:
    user = db.session.get(User, user_id) if user_id is not None else None
    return fallback if user is None else _slack_text(user.full_name or fallback)


def _push(telegram_id: int, event: str, payload: Dict[str, Any]) -> None:
    from business_app.tasks.staff_tasks import push_stock_event

    push_stock_event.delay(telegram_id, event, payload)


class VanStockAlerts:
    @staticmethod
    def push(user_id: Optional[int], event: str, payload: Dict[str, Any]) -> None:
        """One `STOCK_EVENTS` event to one driver's chat, after the commit; a driver with no chat gets nothing, and a
        publish that fails is logged, never raised: the record it tells about is already committed."""
        telegram_id = chat_id(user_id)
        if telegram_id is None:
            return
        try:
            _push(telegram_id, event, payload)
        except Exception:  # noqa: BLE001 -- after the commit: the driver still sees it on his 🚚 screen
            logger.warning("[VAN STOCK] %s push to user %s was not queued", event, user_id, exc_info=True)

    @staticmethod
    def case_opened(case_id: int) -> None:
        """Publish the new case's alert, after the commit that opened it. Never raises."""
        from business_app.tasks.van_stock_tasks import alert_case_opened

        try:
            alert_case_opened.delay(case_id)
        except Exception:  # noqa: BLE001 -- after the commit: the case is open; the digest lists it until decided
            logger.warning("[VAN STOCK] Slack alert for case %s was not queued", case_id, exc_info=True)

    @staticmethod
    def case_text(case: StockCase) -> str:
        product = db.session.get(Product, case.product_id)
        # The vans it concerns (`VanStockService.case_vans`): one van (None = the warehouse), or a transfer case's two.
        from_id, to_id = VanStockService.case_vans(case)
        vehicle = db.session.get(Vehicle, from_id) if from_id is not None else None
        driver = db.session.get(User, case.driver_id) if case.driver_id is not None else None
        van = van_text(vehicle) if to_id is None else f"{_van_of(from_id)} → {_van_of(to_id)}"
        if driver is None:
            who = _WAREHOUSE if vehicle is None else "none"
        elif case.second_driver_id is None:
            who = _slack_text(driver.full_name or "driver")
        else:
            # A transfer case names both drivers (spec §6.16).
            who = f"{_person_text(case.driver_id, 'driver')} → {_person_text(case.second_driver_id, 'driver')}"
        discovered = local_time(case.discovered_at).strftime("%Y-%m-%d %H:%M")
        timestamp = local_time(timezone_utils.get_utc_now()).strftime("%Y-%m-%d %H:%M:%S %z")
        return (
            f"🚨 *Van stock case* — #{case.id} {CASE_KIND_LABELS[case.kind]}\n"
            f"Van: {van} | Driver: {who}\n"
            f"{_slack_text(product.name)}: {case.quantity} | Discovered: {discovered}\n"
            f"Time: {timestamp} | Env: {os.environ.get('FLASK_ENV', 'unknown')}\n"
            f"Action: {admin_site()}{ADMIN_CASE_PATH}{case.id}"
        )

    @staticmethod
    def announce_case_opened(case_id: int) -> bool:
        """`van_stock.alert_case_opened`'s run: the Slack post, then the explanation request (✍️, `case_opened`) to
        each driver the case names. Returns whether Slack accepted the post; a case that is gone posts nothing."""
        case = db.session.get(StockCase, case_id)
        if case is None:
            logger.warning("van-stock case alert not sent: case %s is gone", case_id)
            return False
        posted = slack_alerts.send_slack_alert(VanStockAlerts.case_text(case))
        payload = VanStockService.case_brief(case)
        for driver_id in dict.fromkeys(d for d in (case.driver_id, case.second_driver_id) if d is not None):
            VanStockAlerts.push(driver_id, "case_opened", payload)
        return posted

    @staticmethod
    def load_disputed(load_id: int) -> None:
        """Publish a disputed load's one alert (all its cases), after the commit that opened them. Never raises."""
        from business_app.tasks.van_stock_tasks import alert_load_disputed

        try:
            alert_load_disputed.delay(load_id)
        except Exception:  # noqa: BLE001 -- after the commit: the cases are open; the digest lists them until decided
            logger.warning("[VAN STOCK] Slack alert for disputed load %s was not queued", load_id, exc_info=True)

    @staticmethod
    def load_disputed_text(load: StockLoad, cases: List[StockCase]) -> str:
        """One Slack post for a disputed load: the van, its driver, when, and one line per product with the admin
        link that decides that product's case."""
        products = labels_by_id(Product, (c.product_id for c in cases), lambda p: p.name)
        vehicle = db.session.get(Vehicle, load.vehicle_id) if load.vehicle_id is not None else None
        discovered = local_time(cases[0].discovered_at).strftime("%Y-%m-%d %H:%M")
        timestamp = local_time(timezone_utils.get_utc_now()).strftime("%Y-%m-%d %H:%M:%S %z")
        lines = [
            f"{_slack_text(products[c.product_id])}: {c.quantity} — #{c.id} {admin_site()}{ADMIN_CASE_PATH}{c.id}"
            for c in cases
        ]
        return "\n".join(
            [
                f"🚨 *Van stock case* — {CASE_KIND_LABELS[StockCaseKind.LOAD_DISPUTED.value]}, load #{load.id}",
                f"Van: {van_text(vehicle)} | Driver: {_person_text(load.accountable_driver_id, 'driver')}",
                f"Discovered: {discovered}",
                *lines,
                f"Time: {timestamp} | Env: {os.environ.get('FLASK_ENV', 'unknown')}",
            ]
        )

    @staticmethod
    def announce_load_disputed(load_id: int) -> bool:
        """`van_stock.alert_load_disputed`'s run: ONE Slack post naming every product the driver disputed, then ONE
        explanation request (✍️, `case_opened`) with the grouped brief (`VanStockService.case_brief`) for the cases
        still open. Returns whether Slack accepted the post; a load that is gone, or has no disputed case, posts
        nothing."""
        load = db.session.get(StockLoad, load_id)
        # Deliberately no status filter (unlike `explained_together`): the post lists every case the load opened, even
        # one decided before this run; only the ✍️ request below is for the cases still open.
        cases = (
            StockCase.query.filter(StockCase.load_id == load_id, StockCase.kind == StockCaseKind.LOAD_DISPUTED.value)
            .order_by(StockCase.id)
            .all()
            if load is not None
            else []
        )
        if not cases:
            logger.warning("van-stock disputed-load alert not sent: load %s has no disputed case", load_id)
            return False
        posted = slack_alerts.send_slack_alert(VanStockAlerts.load_disputed_text(load, cases))
        still_open = next((c for c in cases if c.status == StockCaseStatus.OPEN.value), None)
        if still_open is not None:
            VanStockAlerts.push(still_open.driver_id, "case_opened", VanStockService.case_brief(still_open))
        return posted

    @staticmethod
    def count_disputed(count_id: int) -> None:
        """Publish the disputed count's alert, after the commit that recorded the disagreement. Never raises."""
        from business_app.tasks.van_stock_tasks import alert_count_disputed

        try:
            alert_count_disputed.delay(count_id)
        except Exception:  # noqa: BLE001 -- after the commit: the count stays pending and the digest lists it
            logger.warning("[VAN STOCK] Slack alert for disputed count %s was not queued", count_id, exc_info=True)

    @staticmethod
    def own_recount(count_id: int) -> None:
        """Publish an admin's own-recount alert, after the commit that recorded it. Never raises."""
        from business_app.tasks.van_stock_tasks import alert_own_recount

        try:
            alert_own_recount.delay(count_id)
        except Exception:  # noqa: BLE001 -- after the commit: the recount is flagged and the digest lists it
            logger.warning("[VAN STOCK] Slack alert for own recount %s was not queued", count_id, exc_info=True)

    @staticmethod
    def _count_text(count: StockCount, headline: str, counter_label: str) -> str:
        vehicle = db.session.get(Vehicle, count.vehicle_id) if count.vehicle_id is not None else None
        counted = local_time(count.counted_at).strftime("%Y-%m-%d %H:%M")
        timestamp = local_time(timezone_utils.get_utc_now()).strftime("%Y-%m-%d %H:%M:%S %z")
        return (
            f"{headline}\n"
            f"Van: {van_text(vehicle)} | Driver: {_person_text(count.answering_driver_id, 'driver')}\n"
            f"{counter_label}: {_person_text(count.counter_user_id, 'unknown')} | Counted: {counted}\n"
            f"Time: {timestamp} | Env: {os.environ.get('FLASK_ENV', 'unknown')}\n"
            f"Action: {admin_site()}{ADMIN_COUNT_PATH}{count.id}"
        )

    @staticmethod
    def announce_count_disputed(count_id: int) -> bool:
        """`van_stock.alert_count_disputed`'s run: the Slack post. Returns whether Slack accepted it; a count that is
        gone posts nothing."""
        count = db.session.get(StockCount, count_id)
        if count is None:
            logger.warning("van-stock disputed-count alert not sent: count %s is gone", count_id)
            return False
        text = VanStockAlerts._count_text(count, f"⚠️ *Van stock count disputed* — #{count.id}", "Counted by")
        return slack_alerts.send_slack_alert(text)

    @staticmethod
    def announce_own_recount(count_id: int) -> bool:
        """`van_stock.alert_own_recount`'s run: the Slack post. Returns whether Slack accepted it; a count that is
        gone posts nothing."""
        count = db.session.get(StockCount, count_id)
        if count is None:
            logger.warning("van-stock own-recount alert not sent: count %s is gone", count_id)
            return False
        headline = f"🚩 *Van stock recount by the admin who counted* — #{count.id} (recount of #{count.recount_of_id})"
        return slack_alerts.send_slack_alert(VanStockAlerts._count_text(count, headline, "Recounted by"))

    @staticmethod
    def force_close_crew_stops(session_id: int, stops: List[Dict[str, Any]]) -> None:
        """Publish the alert of a trip force-closed while its co-drivers had stops holding an accessory On the way or
        Arrived (`stops`: `[{order_id, driver_name}]`, `BottleTrackingService.crew_stock_block`), after the commit
        that closed it. Never raises."""
        from business_app.tasks.van_stock_tasks import alert_force_close_crew_stops

        try:
            alert_force_close_crew_stops.delay(session_id, stops)
        except Exception:  # noqa: BLE001 -- after the commit: the trip is closed; the stops stay on the Orders page
            logger.warning("[VAN STOCK] Slack alert for force-closed trip %s was not queued", session_id, exc_info=True)

    @staticmethod
    def force_close_crew_stops_text(session: DriverBottleSession, stops: List[Dict[str, Any]]) -> str:
        orders = {
            order.id: order.order_number
            for order in Order.query.filter(Order.id.in_([stop["order_id"] for stop in stops])).all()
        }
        vehicle = db.session.get(Vehicle, session.vehicle_id) if session.vehicle_id is not None else None
        listed = ", ".join(
            f"{_slack_text(orders.get(stop['order_id']) or str(stop['order_id']))} "
            f"({_slack_text(stop['driver_name'] or 'driver')})"
            for stop in stops
        )
        timestamp = local_time(timezone_utils.get_utc_now()).strftime("%Y-%m-%d %H:%M:%S %z")
        return (
            f"🚧 *Trip force-closed with crew stops under way* — {session.session_ref}\n"
            f"Van: {van_text(vehicle) if vehicle is not None else 'none'} | "
            f"Owner: {_person_text(session.driver_user_id, 'driver')}\n"
            f"On the way or Arrived with an accessory: {listed}\n"
            "Their Delivered is refused until the driver is on a van again; the Orders page can mark it delivered "
            "anyway.\n"
            f"Time: {timestamp} | Env: {os.environ.get('FLASK_ENV', 'unknown')}\n"
            f"Action: {admin_site()}{ADMIN_ORDERS_PATH}"
        )

    @staticmethod
    def announce_force_close_crew_stops(session_id: int, stops: List[Dict[str, Any]]) -> bool:
        """`van_stock.alert_force_close_crew_stops`'s run: the one Slack post listing the stops. Returns whether Slack
        accepted it; a trip that is gone posts nothing."""
        session = db.session.get(DriverBottleSession, session_id)
        if session is None:
            logger.warning("force-close crew-stops alert not sent: trip %s is gone", session_id)
            return False
        return slack_alerts.send_slack_alert(VanStockAlerts.force_close_crew_stops_text(session, stops))

    # --- Transfers between vans (spec §6.17) ------------------------------------------------------------------------

    @staticmethod
    def transfer_text(transfer: StockTransfer, headline: str, outcome: str) -> str:
        """A van-to-van transfer on Slack: both drivers and both vans (the receiver's is the one written at his
        answer, or, while pending, the one he is on now), the sent lines and when, `outcome`, and the link."""
        receiving = (
            VanStockService.receiving_van(transfer.receiver_user_id)
            if transfer.status == StockTransferStatus.PENDING.value
            else transfer.to_vehicle_id
        )
        lines = (
            db.session.query(Product.name, StockTransferLine.sent)
            .join(StockTransferLine, StockTransferLine.product_id == Product.id)
            .filter(StockTransferLine.transfer_id == transfer.id)
            .order_by(Product.name, Product.id)
            .all()
        )
        sent = ", ".join(f"{_slack_text(name)}: {units}" for name, units in lines)
        sent_at = local_time(transfer.sent_at).strftime("%Y-%m-%d %H:%M")
        timestamp = local_time(timezone_utils.get_utc_now()).strftime("%Y-%m-%d %H:%M:%S %z")
        return (
            f"{headline} — #{transfer.id}\n"
            f"From: {_person_text(transfer.sender_user_id, 'driver')} ({_van_of(transfer.from_vehicle_id)}) → "
            f"{_person_text(transfer.receiver_user_id, 'driver')} ({_van_of(receiving)})\n"
            f"Sent: {sent} | Sent at: {sent_at}\n"
            f"{outcome}\n"
            f"Time: {timestamp} | Env: {os.environ.get('FLASK_ENV', 'unknown')}\n"
            f"Action: {admin_site()}{ADMIN_TRANSFER_PATH}{transfer.id}"
        )

    @staticmethod
    def _post_transfer(transfer_id: int, headline: str, outcome) -> bool:
        """Post one transfer alert after the commit that recorded it. Never raises: a refused or failed post is
        logged (the daily digest lists the transfer)."""
        try:
            transfer = db.session.get(StockTransfer, transfer_id)
            if transfer is None:
                logger.warning("van-stock transfer alert not sent: transfer %s is gone", transfer_id)
                return False
            receiver = _person_text(transfer.receiver_user_id, "the receiver")
            return slack_alerts.send_slack_alert(VanStockAlerts.transfer_text(transfer, headline, outcome(receiver)))
        except Exception:  # noqa: BLE001 -- after the commit: the transfer is recorded either way
            db.session.rollback()
            logger.warning("[VAN STOCK] Slack alert for transfer %s was not sent", transfer_id, exc_info=True)
            return False

    @staticmethod
    def transfer_rejected(transfer_id: int) -> None:
        """Publish the rejected transfer's alert (`van_stock.alert_transfer_rejected`), after the commit that recorded
        the reject: every unit went back on the sending van on one driver's word, so Slack hears of each one at once
        (spec §6.17). Never raises."""
        from business_app.tasks.van_stock_tasks import alert_transfer_rejected

        try:
            alert_transfer_rejected.delay(transfer_id)
        except Exception:  # noqa: BLE001 -- after the commit: the reject stands; the digest lists it
            logger.warning(
                "[VAN STOCK] Slack alert for rejected transfer %s was not queued", transfer_id, exc_info=True
            )

    @staticmethod
    def announce_transfer_rejected(transfer_id: int) -> bool:
        """`van_stock.alert_transfer_rejected`'s run: the one Slack post. Returns whether Slack accepted it."""
        return VanStockAlerts._post_transfer(
            transfer_id,
            "❌ *Van stock transfer rejected*",
            lambda receiver: f"{receiver} rejected it, so every unit is back on the sending van",
        )

    @staticmethod
    def transfer_unanswered(transfer_id: int) -> bool:
        """The transfer is still unanswered `STOCK_TRANSFER_ALERT_HOURS` after it was sent (`van_stock.transfer_alerts`,
        once per transfer). Returns whether Slack accepted the post."""
        hours = get_setting("STOCK_TRANSFER_ALERT_HOURS")
        return VanStockAlerts._post_transfer(
            transfer_id,
            "⏰ *Van stock transfer not answered*",
            lambda receiver: f"No answer for {hours} h: the units stay in transit until {receiver} answers",
        )

    # --- Sold out (spec §6.21) --------------------------------------------------------------------------------------

    @staticmethod
    def sellable_zero(product_ids: List[int]) -> None:
        """Publish `van_stock.alert_sellable_zero` for each accessory a committed write made less available, after
        that commit (`utils/van_stock_zero_dispatch.py`, the one caller). Never raises: a publish that fails is logged
        and the digest lists the product."""
        from business_app.tasks.van_stock_tasks import alert_sellable_zero

        for product_id in product_ids:
            try:
                alert_sellable_zero.delay(product_id)
            except Exception:  # noqa: BLE001 -- after the commit: the digest lists a product at or below "Alert at"
                logger.warning("[VAN STOCK] sold-out check for product %s was not queued", product_id, exc_info=True)

    @staticmethod
    def sellable_zero_text(product: Product, available: int) -> str:
        """The sold-out post: what is left to sell (`available`, the caller's `VanStockService.sellable`) and where the
        product's units are."""
        pid = product.id
        warehouse = StockBalances.held([pid], StockPlace.WAREHOUSE)[pid]
        vans = StockBalances.held([pid], StockPlace.VEHICLE)[pid]
        transit = StockBalances.in_transit([pid])[pid]
        promised = StockBalances.on_open_orders([pid])[pid]
        timestamp = local_time(timezone_utils.get_utc_now()).strftime("%Y-%m-%d %H:%M:%S %z")
        return (
            f"🚫 *Accessory sold out* — {_slack_text(product.name)}\n"
            f"Available: {available} | Warehouse: {warehouse} | On vans: {vans} | "
            f"In transit: {transit} | On open orders: {promised}\n"
            f"Time: {timestamp} | Env: {os.environ.get('FLASK_ENV', 'unknown')}\n"
            f"Action: {admin_site()}{ADMIN_STOCK_PATH}"
        )

    @staticmethod
    def announce_sellable_zero(product_id: int) -> bool:
        """`van_stock.alert_sellable_zero`'s run: one Slack post when the active accessory is out of stock (the one
        rule, `stock_ownership.stock_status`: nothing left to sell, or over-promised), at most once per product per
        Tashkent day of the one clock. The day's key (`RedisKeyspace.van_stock_zero_alert`, `SET NX`, a TTL of
        `STOCK_ZERO_ALERT_KEY_TTL_HOURS`) is claimed before the post; a post Slack refuses gives it back, so the next
        lowering write that day tries again. Without Redis it posts anyway (a repeated post beats a missed one).
        Returns whether Slack accepted a post."""
        product = db.session.get(Product, product_id)
        if product is None or not product.is_accessory or not product.is_active:
            return False
        available = VanStockService.sellable(product_id)
        if stock_status(product, available=available) != "out_of_stock":
            return False
        key = RedisKeyspace.van_stock_zero_alert(product_id, local_date(timezone_utils.get_utc_now()))
        try:
            claimed = bool(redis_client.set(key, "1", nx=True, ex=STOCK_ZERO_ALERT_KEY_TTL_HOURS * 3600))
        except Exception:  # noqa: BLE001 -- without the day's key the alert still goes out
            logger.warning("[VAN STOCK] sold-out key for product %s is unavailable; posting", product_id, exc_info=True)
            claimed = None
        if claimed is False:
            return False
        posted = slack_alerts.send_slack_alert(VanStockAlerts.sellable_zero_text(product, available))
        if not posted and claimed:
            try:
                redis_client.delete(key)
            except Exception:  # noqa: BLE001 -- the key expires by itself
                logger.warning("[VAN STOCK] could not give back the sold-out key %s", key, exc_info=True)
        return posted
