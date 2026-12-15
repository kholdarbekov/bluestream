"""The sales agent's screens and Settings draw only the buttons that do something (spec 2026-11-25 §16.5, button audit
B-40…B-46, B-48), driven through the real dispatcher.

The backend answers are the recorded fixtures (`tests/fixtures/button_rules/`), changed only where a case says so,
and the copy is the seed's uz table. The bot decides on its own state (its basket, the language it speaks) or on a
field the backend publishes (`meta.has_next`, `can_create_tryout`, `tryout_blocked_reason`, `can_set_phone`,
`agent_open_visit`, `can_order`, `order_blocked_reason`, `min_order_quantity`, `penalties`, `pipeline.count`); it
derives none of them.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from tests.settings_overrides import push_settings
from tests.staff_bot.conftest import button_fixture
from tests.staff_bot.ptb_harness import (
    DEFAULT_DRIVER_TELEGRAM_ID,
    FakeStaffDatabase,
    build_staff_harness,
    staff_backend_wire,
)
from tests.staff_bot.sales_visit_payloads import stock_row, visit_payload
from tests.staff_bot.test_sales_hub_journey import KEYS, LOGIN, OUTLETS
from tests.staff_bot.test_sales_visit_journey import CURRENT, PRODUCTS, STOCK_CHECK

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

_spec = importlib.util.spec_from_file_location(
    "seed_staff_translations", Path(__file__).resolve().parents[2] / "scripts" / "seed_staff_translations.py"
)
_SEED = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_SEED)

LANGUAGE = "uz"
LANGUAGES = ("en", "uz", "ru")
APPROVALS = "/api/v1/staff/sales/activation-requests"
EARNINGS = "/api/v1/staff/sales/me/earnings"

# The copy these screens draw beyond the sales hub's table, production's own wording.
EXTRA_KEYS = (
    "staff.sales.resume_visit_at",
    "staff.sales.order_blocked.not_active",
    "staff.sales.order_blocked.no_payment_method",
    "staff.sales.card.tryout_no_phone_locked",
    "staff.sales.approvals.title", "staff.sales.approvals.empty", "staff.sales.approvals.showing_n_of_total",
    "staff.sales.earnings.title", "staff.sales.earnings.not_started", "staff.sales.earnings.penalties",
    "staff.sales.earnings.pipeline_title", "staff.sales.earnings.refresh",
    "staff.language_changed", "staff.select_language",
)


def _table() -> dict:
    """The hub journey's keys plus this file's; a key the seed lacks is left out (its test then fails on the copy,
    naming it)."""
    table = {}
    for key in (*KEYS, *EXTRA_KEYS):
        for language in LANGUAGES:
            value = _SEED._curated_value(key, language)
            if value is not None:
                table[(language, key)] = value
    return table


def uz(key: str, **fields) -> str:
    value = _SEED._curated_value(key, LANGUAGE)
    assert value, f"{key} has no uz value in scripts/seed_staff_translations.py"
    return value.format(**fields) if fields else value


async def _staff(monkeypatch, roles=("sales_agent",)):
    row = {"id": 55, "telegram_id": str(DEFAULT_DRIVER_TELEGRAM_ID), "first_name": "Sardor", "last_name": "Agent",
           "phone": "+998901234577", "preferred_language": LANGUAGE, "role": roles[0], "status": "active",
           "staff_roles": json.dumps(list(roles)), "staff_bot_state": "{}"}
    harness = await build_staff_harness(monkeypatch, translations=_table(), database=FakeStaffDatabase(staff_user=row))
    harness.backend.route("POST", LOGIN, lambda _c: {
        "access_token": "staff-access-token", "refresh_token": "staff-refresh-token", "expires_in": 3600,
        "user": {"id": 55, "first_name": "Sardor", "last_name": "Agent", "phone": "+998901234577",
                 "preferred_language": LANGUAGE, "staff_roles": list(roles), "delivery_person_id": None,
                 "sales_agent_profile_id": 3},
    })
    ops = harness.updates()
    await harness.send(ops.command("start"))
    harness.telegram.reset()
    harness.backend.calls.clear()
    return harness, ops


def _calls(harness, method, endpoint):
    return [call for call in harness.backend.calls if call.method == method and call.endpoint == endpoint]


def _card(name: str, **over) -> dict:
    """A recorded card answer, changed only in `over`."""
    body = button_fixture(name)["response"]
    body["outlet"].update(over)
    return body


# ---------------------------------------------------------------------------
# B-40: Next ▶️ on `meta.has_next`
# ---------------------------------------------------------------------------


def serve_outlet_page(harness, **meta):
    """`sales_outlets_page_exact_multiple`: page 2 of 2, twenty rows (40 outlets), with `meta` changed by `meta`."""
    body = button_fixture("sales_outlets_page_exact_multiple")["response"]
    body["meta"].update(meta)
    harness.backend.route("GET", OUTLETS, lambda _call: staff_backend_wire(body))


async def test_next_hides_at_an_exact_multiple(monkeypatch):
    harness, ops = await _staff(monkeypatch)
    serve_outlet_page(harness)

    await harness.send(ops.tap("staff_sales_list_all_2"))

    page = harness.telegram.last_shown()
    assert len(page.callback_data()) == 20 + 2
    assert page.callback_data()[20:] == ["staff_sales_list_all_1", "staff_sales_hub"]
    # The page size is the backend's own default: the bot sends none.
    assert [call.params for call in _calls(harness, "GET", OUTLETS)] == [{"scope": "all", "page": 2}]


async def test_next_shows_when_the_backend_has_another_page(monkeypatch):
    harness, ops = await _staff(monkeypatch)
    serve_outlet_page(harness, has_next=True, pages=3, total=41)

    await harness.send(ops.tap("staff_sales_list_all_2"))

    page = harness.telegram.last_shown()
    assert page.callback_data()[20:] == ["staff_sales_list_all_1", "staff_sales_list_all_3", "staff_sales_hub"]


def _approval_row(index: int) -> dict:
    return {"id": index, "name": f"Dokon {index}", "stage": "activation_requested", "contacts": [],
            "outlet_type": "grocery_store", "can_approve": True, "account_candidate": None}


async def test_the_approvals_list_says_when_it_is_cut(monkeypatch):
    harness, ops = await _staff(monkeypatch, roles=("operator",))
    harness.backend.route("GET", APPROVALS, lambda _call: {"items": [_approval_row(i) for i in range(1, 24)]})

    await harness.send(ops.tap("staff_sales_approvals"))

    screen = harness.telegram.last_shown()
    assert screen.callback_data() == [f"staff_sales_review_{i}" for i in range(1, 21)] + ["staff_back_to_main"]
    assert screen.text == "\n".join((
        f"⏳ <b>{uz('staff.sales.approvals.title')}</b>",
        uz("staff.sales.approvals.showing_n_of_total", shown=20, total=23),
    ))


async def test_the_approvals_list_draws_the_saved_number_of_rows(monkeypatch):
    """SALES_APPROVALS_SHOWN (Settings page), as the bot's settings snapshot holds it after a save: the screen draws
    that many rows and its trailer names the same number."""
    harness, ops = await _staff(monkeypatch, roles=("operator",))
    push_settings(monkeypatch, SALES_APPROVALS_SHOWN=5)
    harness.backend.route("GET", APPROVALS, lambda _call: {"items": [_approval_row(i) for i in range(1, 8)]})

    await harness.send(ops.tap("staff_sales_approvals"))

    screen = harness.telegram.last_shown()
    assert screen.callback_data() == [f"staff_sales_review_{i}" for i in range(1, 6)] + ["staff_back_to_main"]
    assert screen.text.endswith(uz("staff.sales.approvals.showing_n_of_total", shown=5, total=7))


async def test_a_short_approvals_list_says_nothing_about_a_cut(monkeypatch):
    harness, ops = await _staff(monkeypatch, roles=("operator",))
    harness.backend.route("GET", APPROVALS, lambda _call: {"items": [_approval_row(i) for i in range(1, 21)]})

    await harness.send(ops.tap("staff_sales_approvals"))

    screen = harness.telegram.last_shown()
    assert screen.text == f"⏳ <b>{uz('staff.sales.approvals.title')}</b>"
    assert len(screen.callback_data()) == 21


# ---------------------------------------------------------------------------
# B-41: 🧪 Try-out on `can_create_tryout`
# ---------------------------------------------------------------------------


async def test_tryout_hides_without_a_phone(monkeypatch):
    """A prospect with no contact phone: no 🧪, and the 📞 Add phone row is the remedy."""
    harness, ops = await _staff(monkeypatch)
    harness.backend.route("GET", f"{OUTLETS}/1", lambda _call: _card("sales_outlet_card_no_phone"))

    await harness.send(ops.tap("staff_sales_outlet_1"))

    card = harness.telegram.last_shown()
    assert card.callback_data() == ["staff_sales_setphone_1", "staff_sales_hub"]
    assert card.button_labels()[0] == f"📞 {uz('staff.sales.card.add_phone')}"
    assert uz("staff.sales.card.tryout_no_phone_locked") not in card.text


async def test_a_card_that_cannot_take_a_phone_names_why_there_is_no_tryout(monkeypatch):
    harness, ops = await _staff(monkeypatch)
    harness.backend.route(
        "GET", f"{OUTLETS}/1", lambda _call: _card("sales_outlet_card_no_phone", can_set_phone=False)
    )

    await harness.send(ops.tap("staff_sales_outlet_1"))

    card = harness.telegram.last_shown()
    assert card.callback_data() == ["staff_sales_hub"]
    assert card.text.endswith(f"\n\n⚠️ {uz('staff.sales.card.tryout_no_phone_locked')}")


async def test_an_active_outlet_without_a_phone_is_not_told_to_get_one(monkeypatch):
    """An active shop with no contact phone: the backend gives the stage as the reason (a phone would not bring a
    try-out back) and no 📞, so the card says nothing about a phone."""
    harness, ops = await _staff(monkeypatch)
    harness.backend.route("GET", f"{OUTLETS}/1", lambda _call: _card(
        "sales_outlet_card_no_phone", stage="active", can_set_phone=False, can_request_activation=False,
        can_create_tryout=False, tryout_blocked_reason="stage",
    ))

    await harness.send(ops.tap("staff_sales_outlet_1"))

    card = harness.telegram.last_shown()
    assert "staff_sales_tryout_1" not in card.callback_data()
    assert "staff_sales_setphone_1" not in card.callback_data()
    assert uz("staff.sales.card.tryout_no_phone_locked") not in card.text


async def test_tryout_follows_the_published_field_not_the_stage(monkeypatch):
    """An active outlet the backend says may take a try-out gets 🧪; a prospect it refuses for its stage does not,
    and says nothing (only `no_phone` with no 📞 names a reason)."""
    harness, ops = await _staff(monkeypatch)
    harness.backend.route("GET", f"{OUTLETS}/1", lambda _call: _card(
        "sales_outlet_card_visit_elsewhere", stage="active", agent_open_visit=None, can_request_activation=False,
    ))
    await harness.send(ops.tap("staff_sales_outlet_1"))
    assert "staff_sales_tryout_1" in harness.telegram.last_shown().callback_data()

    harness.backend.route("GET", f"{OUTLETS}/1", lambda _call: _card(
        "sales_outlet_card_visit_elsewhere", agent_open_visit=None, can_create_tryout=False,
        tryout_blocked_reason="stage",
    ))
    await harness.send(ops.tap("staff_sales_outlet_1"))
    card = harness.telegram.last_shown()
    assert "staff_sales_tryout_1" not in card.callback_data()
    assert "⚠️" not in card.text


# ---------------------------------------------------------------------------
# B-42: ▶️ Start visit becomes ⏯ Resume visit at {outlet}
# ---------------------------------------------------------------------------


async def test_start_becomes_resume_elsewhere(monkeypatch):
    """The agent's open visit is at "A dokon"; the card of an outlet where ▶️ would be drawn offers to resume it.
    (`stage` is set to one the visit button is drawn for.)"""
    harness, ops = await _staff(monkeypatch)
    harness.backend.route(
        "GET", f"{OUTLETS}/1", lambda _call: _card("sales_outlet_card_visit_elsewhere", stage="active")
    )

    await harness.send(ops.tap("staff_sales_outlet_1"))

    card = harness.telegram.last_shown()
    assert "staff_sales_visit_start_1" not in card.callback_data()
    assert card.callback_data()[0] == "staff_sales_visit_resume"
    assert card.button_labels()[0] == f"⏯ {uz('staff.sales.resume_visit_at', outlet='A dokon')}"

    harness.backend.route("GET", CURRENT, lambda _call: button_fixture("sales_visit_current_trial")["response"])
    await harness.send(ops.tap("staff_sales_visit_resume"))
    assert [call.endpoint for call in harness.backend.calls[-1:]] == [CURRENT]


# ---------------------------------------------------------------------------
# B-43: the order step on `can_order`
# ---------------------------------------------------------------------------


async def test_a_trial_visit_offers_no_order_only(monkeypatch):
    """A visit at a trial outlet resumed on the order step: only ⏭ No order and Abandon, with the reason."""
    harness, ops = await _staff(monkeypatch)
    body = button_fixture("sales_visit_current_trial")["response"]
    body["visit"]["current_step"] = "order"
    harness.backend.route("GET", CURRENT, lambda _call: body)

    await harness.send(ops.tap("staff_sales_visit_resume"))

    screen = harness.telegram.last_shown()
    assert screen.callback_data() == ["staff_sales_v_noorder", "staff_sales_v_abandon"]
    assert screen.text.endswith(f"\n⚠️ {uz('staff.sales.order_blocked.not_active')}")


async def test_an_outlet_without_a_payment_method_says_so_on_the_order_step(monkeypatch):
    harness, ops = await _staff(monkeypatch)
    body = button_fixture("sales_visit_current_trial")["response"]
    body["visit"]["current_step"] = "order"
    body["order_blocked_reason"] = "no_payment_method"
    harness.backend.route("GET", CURRENT, lambda _call: body)

    await harness.send(ops.tap("staff_sales_visit_resume"))

    screen = harness.telegram.last_shown()
    assert screen.callback_data() == ["staff_sales_v_noorder", "staff_sales_v_abandon"]
    assert screen.text.endswith(f"\n⚠️ {uz('staff.sales.order_blocked.no_payment_method')}")


# ---------------------------------------------------------------------------
# B-44 / B-45: the basket and its quantity grid
# ---------------------------------------------------------------------------


async def _resume_on_order(harness, ops, *, suggested_qty):
    harness.backend.route("GET", CURRENT, lambda _call: {
        "visit": visit_payload(current_step="order", checkin_skipped=True,
                               stock_checks=[stock_row(suggested_qty=suggested_qty)]),
        "outlet": {"id": 7, "name": "Bahor market"},
    })
    await harness.send(ops.tap("staff_sales_visit_resume"))


async def test_continue_hides_on_an_empty_basket(monkeypatch):
    harness, ops = await _staff(monkeypatch)
    await _resume_on_order(harness, ops, suggested_qty=0)

    await harness.send(ops.tap("staff_sales_v_orderedit"))
    assert harness.telegram.last_shown().callback_data() == [
        "staff_sales_v_oqty_3", "staff_sales_v_orderback", "staff_sales_v_abandon",
    ]

    await harness.send(ops.tap("staff_sales_v_oqty_3"))
    await harness.send(ops.tap("staff_sales_v_oqtyset_3_4"))
    assert harness.telegram.last_shown().callback_data() == [
        "staff_sales_v_oqty_3", "staff_sales_v_orderdone", "staff_sales_v_orderback", "staff_sales_v_abandon",
    ]

    await harness.send(ops.tap("staff_sales_v_oqty_3"))
    await harness.send(ops.tap("staff_sales_v_oqtyset_3_0"))
    assert "staff_sales_v_orderdone" not in harness.telegram.last_shown().callback_data()


async def test_the_grid_starts_at_the_minimum(monkeypatch):
    """`sales_stock_check_min_qty`: product 4 has a minimum order of 6. Its grid offers 0 (remove) and the steps from
    6 up, and ⬅️ Back to the basket."""
    harness, ops = await _staff(monkeypatch)
    harness.backend.route("GET", CURRENT, lambda _call: {
        "visit": visit_payload(current_step="stock", checkin_skipped=True), "outlet": {"id": 7, "name": "Bahor market"},
    })
    harness.backend.route("GET", PRODUCTS, lambda _call: button_fixture("sales_stock_check_min_qty")["response"])
    harness.backend.route("POST", STOCK_CHECK, lambda _call: {
        "visit": visit_payload(current_step="order", checkin_skipped=True),
        "items": [stock_row(product_id=4, product_name="Suv 19 litr", suggested_qty=6, last_order_qty=None)],
    })
    await harness.send(ops.tap("staff_sales_visit_resume"))
    await harness.send(ops.tap("staff_sales_v_stock_4"))
    await harness.send(ops.tap("staff_sales_v_qty_4_2"))
    await harness.send(ops.tap("staff_sales_v_stockback"))
    await harness.send(ops.tap("staff_sales_v_stockdone"))
    await harness.send(ops.tap("staff_sales_v_orderedit"))

    await harness.send(ops.tap("staff_sales_v_oqty_4"))

    grid = harness.telegram.last_shown()
    assert grid.callback_data() == [
        *(f"staff_sales_v_oqtyset_4_{step}" for step in (0, 6, 8, 10, 15, 20, 30, 50)),
        "staff_sales_v_orderedit", "staff_sales_v_abandon",
    ]
    assert grid.button_labels()[:2] == ["0", "• 6"]
    assert grid.button_labels()[-2] == f"⬅️ {uz('staff.sales.visit.back')}"

    await harness.send(ops.tap("staff_sales_v_orderedit"))
    assert harness.telegram.last_shown().callback_data() == [
        "staff_sales_v_oqty_4", "staff_sales_v_orderdone", "staff_sales_v_orderback", "staff_sales_v_abandon",
    ]


def test_a_minimum_above_the_grid_extends_the_steps_from_it():
    from staff_bot.keyboards.sales import SalesKeyboards

    assert SalesKeyboards.order_quantity_steps(1) == (0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30, 50)
    assert SalesKeyboards.order_quantity_steps(7) == (0, 7, 8, 10, 15, 20, 30, 50)
    assert SalesKeyboards.order_quantity_steps(60) == (0, 60, 120, 180, 240, 300)


# ---------------------------------------------------------------------------
# B-46: ⚠️ Penalties / ⏳ Not counted yet
# ---------------------------------------------------------------------------


def serve_earnings(harness, **over):
    """`sales_earnings_empty` with pay started (`state: ok`) and `over` applied."""
    body = {**button_fixture("sales_earnings_empty")["response"], "state": "ok", **over}
    harness.backend.route("GET", EARNINGS, lambda _call: body)


async def test_empty_penalties_hide(monkeypatch):
    harness, ops = await _staff(monkeypatch)
    serve_earnings(harness)

    await harness.send(ops.tap("staff_sales_earn"))

    assert harness.telegram.last_shown().callback_data() == ["staff_sales_earn", "staff_profile"]


async def test_penalties_and_the_pipeline_show_their_count(monkeypatch):
    harness, ops = await _staff(monkeypatch)
    penalty = {"id": 17, "incident_date": "2026-10-14", "type_names": {"uz": "Tashrif qoldirildi"},
               "reason": "", "amount": 50000.0, "status": "confirmed", "posting_month": "2026-10", "is_late": False}
    serve_earnings(harness, penalties=[penalty, {**penalty, "id": 18}],
                   pipeline={"count": 3, "estimated_total": 30000.0, "items": []})

    await harness.send(ops.tap("staff_sales_earn"))

    card = harness.telegram.last_shown()
    assert card.callback_data() == ["staff_sales_earn_p", "staff_sales_earn_x", "staff_sales_earn", "staff_profile"]
    assert card.button_labels()[:2] == [
        f"⏳ {uz('staff.sales.earnings.pipeline_title')} (3)", f"⚠️ {uz('staff.sales.earnings.penalties')} (2)",
    ]


# ---------------------------------------------------------------------------
# B-48: the ✓ language
# ---------------------------------------------------------------------------


async def test_tapping_the_current_language_only_toasts(monkeypatch):
    harness, ops = await _staff(monkeypatch)
    harness.database.executed.clear()  # the sign-in's own writes

    await harness.send(ops.tap(f"staff_set_language_{LANGUAGE}"))

    assert harness.telegram.shown == []
    assert [call.params.get("text") for call in harness.telegram.of("answerCallbackQuery")] == ["O'zbekcha"]
    assert harness.database.executed == []


async def test_tapping_another_language_still_switches(monkeypatch):
    harness, ops = await _staff(monkeypatch)
    harness.database.executed.clear()

    await harness.send(ops.tap("staff_set_language_en"))

    assert harness.telegram.texts() == [
        _SEED._curated_value("staff.language_changed", "en"), _SEED._curated_value("staff.menu.title", "en"),
    ]
    assert len([query for query in harness.database.executed if "SET preferred_language" in query]) == 1
