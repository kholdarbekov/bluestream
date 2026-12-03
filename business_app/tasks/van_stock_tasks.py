"""Van stock background work (spec 2026-11-18 §6.21): the Slack post for a new stock case and the explanation request to
the driver it names (one of each per disputed load, `alert_load_disputed`), the timeout alert of a van-to-van transfer
nobody answered (beat `van-stock-transfer-alerts`), the "sold out" alert (published after the commit by
`utils/van_stock_zero_dispatch.py`), the daily digest (beat `van-stock-daily-digest`, 09:00 Tashkent) and the nightly
integrity check (beat `van-stock-integrity-check`, 03:30).

Registered through the `include` list in `tasks/celery_app.py`.
"""

from celery import shared_task


@shared_task(name="van_stock.alert_case_opened")
def alert_case_opened(case_id: int) -> bool:
    """Post one Slack alert for a new stock case, then ask each driver it names for his explanation. Returns whether
    Slack accepted the post; never retried, so a refusal costs one missed post and never a second one (the case stays
    in the daily digest until decided)."""
    from business_app.services.van_stock.alerts import VanStockAlerts

    return VanStockAlerts.announce_case_opened(case_id)


@shared_task(name="van_stock.alert_load_disputed")
def alert_load_disputed(load_id: int) -> bool:
    """Post ONE Slack alert for a load its driver disputed, naming every product's case, then ask him ONCE for his
    explanation of the whole load (B22). Never retried (see `alert_case_opened`)."""
    from business_app.services.van_stock.alerts import VanStockAlerts

    return VanStockAlerts.announce_load_disputed(load_id)


@shared_task(name="van_stock.alert_count_disputed")
def alert_count_disputed(count_id: int) -> bool:
    """Post one Slack alert for a count its driver disagreed with. Never retried (see `alert_case_opened`)."""
    from business_app.services.van_stock.alerts import VanStockAlerts

    return VanStockAlerts.announce_count_disputed(count_id)


@shared_task(name="van_stock.alert_own_recount")
def alert_own_recount(count_id: int) -> bool:
    """Post one Slack alert for an admin's recount of his own count. Never retried (see `alert_case_opened`)."""
    from business_app.services.van_stock.alerts import VanStockAlerts

    return VanStockAlerts.announce_own_recount(count_id)


@shared_task(name="van_stock.alert_force_close_crew_stops")
def alert_force_close_crew_stops(session_id: int, stops: list) -> bool:
    """Post one Slack alert for a trip force-closed while its co-drivers had stops holding an accessory On the way or
    Arrived (`stops`: `[{order_id, driver_name}]`, read before the close revoked the crew). Never retried (see
    `alert_case_opened`)."""
    from business_app.services.van_stock.alerts import VanStockAlerts

    return VanStockAlerts.announce_force_close_crew_stops(session_id, stops)


@shared_task(name="van_stock.alert_transfer_rejected")
def alert_transfer_rejected(transfer_id: int) -> bool:
    """Post one Slack alert for a van-to-van transfer its receiver rejected. Never retried (see `alert_case_opened`)."""
    from business_app.services.van_stock.alerts import VanStockAlerts

    return VanStockAlerts.announce_transfer_rejected(transfer_id)


@shared_task(name="van_stock.transfer_alerts")
def transfer_alerts() -> int:
    """Every 15 minutes (beat `van-stock-transfer-alerts`): each van-to-van transfer still unanswered
    `STOCK_TRANSFER_ALERT_HOURS` after it was sent gets one Slack post and a reminder to both drivers, once
    (`StockTransfers.send_due_alerts`). Returns how many were alerted."""
    from business_app.services.van_stock.transfers import StockTransfers

    return StockTransfers.send_due_alerts()


@shared_task(name="van_stock.alert_sellable_zero")
def alert_sellable_zero(product_id: int) -> bool:
    """Post one Slack alert when the accessory is out of stock, at most once per product per Tashkent day
    (`VanStockAlerts.announce_sellable_zero`). Published after every commit that lowered its availability; a product
    still available posts nothing. Never retried (see `alert_case_opened`)."""
    from business_app.services.van_stock.alerts import VanStockAlerts

    return VanStockAlerts.announce_sellable_zero(product_id)


@shared_task(name="van_stock.daily_digest")
def daily_digest() -> int:
    """09:00 Tashkent (beat `van-stock-daily-digest`): the previous Tashkent day's digest, one Slack post, or none when
    there is nothing to list (`VanStockDigest.post`). Returns the number of item lines."""
    from business_app.services.van_stock.digest import VanStockDigest

    return VanStockDigest.post()


@shared_task(name="van_stock.integrity_check")
def integrity_check() -> int:
    """03:30 Tashkent (beat `van-stock-integrity-check`): every accessory whose log and places disagree, one Slack post
    or none. Read-only: it fixes nothing (`StockIntegrity.post`). Returns how many drift."""
    from business_app.services.van_stock.digest import StockIntegrity

    return StockIntegrity.post()
