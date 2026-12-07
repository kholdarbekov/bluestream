"""The sales visit payloads the staff API answers with (`serialize_visit`, `serialize_stock_check`), shared by the
sales journey tests. The ids are the visit journeys' one vocabulary."""

OUTLET_ID, VISIT_ID = 7, 31
WATER_ID = 3


def visit_payload(**over):
    """``serialize_visit`` — the keys the staff API answers with."""
    base = {
        "id": VISIT_ID, "outlet_id": OUTLET_ID, "agent_user_id": 55, "status": "in_progress",
        "planned": True, "current_step": "checkin", "started_at": "2026-09-08T05:10:00+00:00",
        "checkin_at": None, "checkin_latitude": None, "checkin_longitude": None,
        "checkin_accuracy_m": None, "distance_m": None, "in_radius": None, "checkin_skipped": False,
        "ended_at": None, "outcome": None, "no_order_reason": None, "dm_present": None,
        "notes": None, "next_visit_at": None, "order": None, "stock_checks": [],
        # Controller ruling 29: what the LAST completed visit counted. Empty
        # here, so the default fixture is a first-ever visit.
        "previous_stock": [],
    }
    base.update(over)
    return base


def stock_row(**over):
    """``serialize_stock_check`` — twelve keys; the POST reply adds ``last_order_qty``.

    SHARED WITH ``tests/staff_bot/test_sales_visit_orders_journey.py``, and
    the defaults are part of that contract: Task 12's basket assertions are
    computed from ``suggested_qty=20`` and ``last_order_qty=15`` on product 3.
    Keyword-only, so a caller names what it is changing and the row keeps the
    backend's own key names.
    """
    base = {
        "product_id": WATER_ID,
        "product_name": "Pure Water 19L",
        "is_accessory": False,
        "is_in_stock": True,
        "orderable_up_to": None,
        "on_hand_qty": 4,
        "empties_qty": None, "is_sold_out": False, "is_low": False,
        "suggested_qty": 20, "accepted_qty": None,
        "rate_per_day": 1.857, "rate_source": "stock_checks", "last_order_qty": 15,
    }
    base.update(over)
    return base
