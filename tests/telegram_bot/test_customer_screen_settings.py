"""The admin's Settings-page values for the customer bot's screens (page sizes, saved addresses shown, quantity
buttons) reach the bot (spec 2026-12-13, group `bots`, section customer_screens).

Each value is saved the way the admin UI saves it (`PATCH /api/v1/admin/settings` with an admin token) into the real
`app_settings` table; the bot then re-reads the rows the way its JobQueue tick does (`load_settings_snapshot`). The
screens are driven through the real PTB dispatcher, and what reached the backend (the `per_page` asked for) or what the
customer saw (the buttons) is asserted. Every value is read per screen: no restart. A reset brings today's screens back.
"""

from __future__ import annotations

import pytest

# Module-level, before anything below touches them, so `utils`, `i18n` and `config` resolve as the BOT's versions.
import bot as bot_module  # noqa: F401
from keyboards import SubscriptionKeyboards
from tests.telegram_bot.ptb_harness import build_bot_harness, menu_already_installed
from tests.telegram_bot.test_bot_limit_and_language_settings import (  # noqa: F401  (fixtures)
    SETTINGS,
    _reset,
    _save,
    admin,
    bot_reads_the_table,
)
from tests.telegram_bot.test_cart_and_quantity_journeys import (
    TRANSLATIONS as CART_TRANSLATIONS,
    WATER_CATEGORY,
    WATER_ID,
    WATER_MIN_QTY,
    ServerCart,
    build_catalogue,
    expire_dedup_window,
    install_cart_backend,
    open_quantity_screen,
)
from tests.telegram_bot.test_checkout_journey_dispatcher import backend_calls
from tests.telegram_bot.test_orders_list_pagination import (
    ORDERS,
    TRANSLATIONS as ORDERS_TRANSLATIONS,
    requested_pages,
    serve_orders,
)
from tests.telegram_bot.web_fixtures import HISTORY_PATH

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def _always_allowed(*_args, **_kwargs):
    return True


async def tap(bot, user, data, **kwargs):
    """A deliberate tap, seconds after the last one: the 2 s double-tap guard (keyed by the button) lets it through."""
    expire_dedup_window()
    await bot.send(user.tap(data, **kwargs))


@pytest.fixture
async def bot(monkeypatch):
    import utils as utils_module

    harness = await build_bot_harness(monkeypatch, translations=ORDERS_TRANSLATIONS)
    monkeypatch.setattr(utils_module.rate_limiter, "allow_request", _always_allowed)
    await menu_already_installed(harness)
    return harness


@pytest.fixture
async def cart_bot(monkeypatch):
    harness = await build_bot_harness(monkeypatch, translations=CART_TRANSLATIONS)
    install_cart_backend(harness.backend, ServerCart(build_catalogue()))
    await menu_already_installed(harness)
    return harness


async def test_my_orders_asks_for_the_admins_page_size(app, admin, bot_reads_the_table, bot):
    serve_orders(bot, 23)
    user = bot.updates()

    await bot_reads_the_table()
    await tap(bot, user, "orders_page_1")
    assert requested_pages(bot)[-1] == {"page": 1, "per_page": 10}, "no override: the owner's 10 per page"

    _save(app, admin, {"TELEGRAM_ORDERS_PAGE_SIZE": 4})
    await bot_reads_the_table()
    await tap(bot, user, "orders_page_2")
    assert requested_pages(bot)[-1] == {"page": 2, "per_page": 4}
    shown = [data for data in bot.telegram.last_shown().callback_data() if data.startswith("order_")]
    assert len(shown) == 4

    _reset(app, admin, "TELEGRAM_ORDERS_PAGE_SIZE")
    await bot_reads_the_table()
    await tap(bot, user, "orders_page_1")
    assert requested_pages(bot)[-1] == {"page": 1, "per_page": 10}
    assert backend_calls(bot, "GET", ORDERS)


async def test_the_catalogue_loyalty_and_subscription_history_ask_for_the_admins_page_sizes(
    app, admin, bot_reads_the_table, bot
):
    user = bot.updates()

    async def asked():
        await tap(bot, user, f"category_{WATER_CATEGORY}")
        await tap(bot, user, "loyalty_history")
        await tap(bot, user, "subhist_1_1")
        return (
            backend_calls(bot, "GET", "/api/v1/products")[-1].params["per_page"],
            backend_calls(bot, "GET", "/api/v1/loyalty/history")[-1].params["per_page"],
            backend_calls(bot, "GET", HISTORY_PATH)[-1].params["per_page"],
        )

    await bot_reads_the_table()
    assert await asked() == (6, 10, 5), "no override: today's 6 products, 10 coin rows, 5 subscription orders"

    _save(app, admin, {
        "TELEGRAM_PRODUCTS_PAGE_SIZE": 3,
        "TELEGRAM_LOYALTY_HISTORY_PAGE_SIZE": 15,
        "TELEGRAM_SUBSCRIPTION_HISTORY_PAGE_SIZE": 8,
    })
    await bot_reads_the_table()
    assert await asked() == (3, 15, 8)

    _reset(app, admin, "TELEGRAM_PRODUCTS_PAGE_SIZE", "TELEGRAM_LOYALTY_HISTORY_PAGE_SIZE",
           "TELEGRAM_SUBSCRIPTION_HISTORY_PAGE_SIZE")
    await bot_reads_the_table()
    assert await asked() == (6, 10, 5)


async def test_my_addresses_lists_as_many_saved_addresses_as_the_admin_says(app, admin, bot_reads_the_table, bot):
    addresses = [{"id": 100 + n, "display_label": f"Manzil {n}", "is_default": n == 1} for n in range(1, 9)]
    bot.backend.route("GET", "/api/v1/auth/addresses", lambda call: {"data": {"addresses": addresses}})
    user = bot.updates()

    async def listed():
        await tap(bot, user, "manage_addresses")
        return [data for data in bot.telegram.last_shown().callback_data() if data.startswith("view_address_")]

    await bot_reads_the_table()
    assert await listed() == [f"view_address_{100 + n}" for n in range(1, 6)], "no override: today's 5"

    _save(app, admin, {"TELEGRAM_MAX_DISPLAYED_ADDRESSES": 7})
    await bot_reads_the_table()
    assert await listed() == [f"view_address_{100 + n}" for n in range(1, 8)]

    _reset(app, admin, "TELEGRAM_MAX_DISPLAYED_ADDRESSES")
    await bot_reads_the_table()
    assert len(await listed()) == 5


async def quantity_screen(bot, user, **kwargs):
    expire_dedup_window()
    return await open_quantity_screen(bot, user, **kwargs)


def _presets(screen) -> list[int]:
    return [int(data.rsplit("_", 1)[-1]) for data in screen.callback_data() if data.startswith("qty_set_")]


async def test_the_quantity_screen_offers_the_admins_quick_picks(app, admin, bot_reads_the_table, cart_bot):
    user = cart_bot.updates()

    await bot_reads_the_table()
    assert _presets(await quantity_screen(cart_bot, user)) == [
        WATER_MIN_QTY + offset for offset in (3, 6, 10, 13, 18)
    ], "no override: today's jumps"

    _save(app, admin, {"TELEGRAM_QUANTITY_PRESET_OFFSETS": [1, 2, 4]})
    await bot_reads_the_table()
    screen = await quantity_screen(cart_bot, user, message_id=2)
    assert _presets(screen) == [WATER_MIN_QTY + 1, WATER_MIN_QTY + 2, WATER_MIN_QTY + 4]

    # A quick pick the admin added is a working button: it moves the screen to its number.
    await tap(cart_bot, user, f"qty_set_{WATER_ID}_{WATER_MIN_QTY + 4}")
    assert f"qty_inc_{WATER_ID}_{WATER_MIN_QTY + 4}" in cart_bot.telegram.last_shown().callback_data()

    _reset(app, admin, "TELEGRAM_QUANTITY_PRESET_OFFSETS")
    await bot_reads_the_table()
    assert _presets(await quantity_screen(cart_bot, user, message_id=3)) == [
        WATER_MIN_QTY + offset for offset in (3, 6, 10, 13, 18)
    ]


def _ladder(min_order_qty: int) -> list[list[str]]:
    markup = SubscriptionKeyboards.quantity_selector("uz", min_order_qty=min_order_qty)
    return [[button.callback_data for button in row] for row in markup.inline_keyboard[:-1]]


async def test_the_subscription_quantity_buttons_follow_the_admins_steps(app, admin, bot_reads_the_table):
    await bot_reads_the_table()
    assert _ladder(2) == [["sub_qty_2", "sub_qty_3", "sub_qty_4"], ["sub_qty_5", "sub_qty_6", "sub_qty_11"]]

    _save(app, admin, {"TELEGRAM_SUBSCRIPTION_QUANTITY_OFFSETS": [0, 5, 10]})
    await bot_reads_the_table()
    # Three steps fill the first row; no empty second row is sent to Telegram.
    assert _ladder(2) == [["sub_qty_2", "sub_qty_7", "sub_qty_12"]]

    _reset(app, admin, "TELEGRAM_SUBSCRIPTION_QUANTITY_OFFSETS")
    await bot_reads_the_table()
    assert _ladder(1) == [["sub_qty_1", "sub_qty_2", "sub_qty_3"], ["sub_qty_4", "sub_qty_5", "sub_qty_10"]]


def _refused(app, admin, changes) -> dict:
    response = app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": changes}, headers=admin)
    assert response.status_code == 400, response.get_data(as_text=True)
    return response.get_json()["data"]["errors"]


@pytest.mark.parametrize("steps, why", [
    ([1, 2, 3], "The first number must be 0"),
    ([0, 3, 2], "The numbers must rise"),
    ([0, 2, 2], "The numbers must rise"),
    ([0], "Give 2 to 8 numbers"),
    ([0, 1, 2, 3, 4, 5, 6, 7, 8], "Give 2 to 8 numbers"),
    ([0, 1, 100], "The largest step must be below the maximum quantity of one product (100)"),
])
def test_the_page_refuses_subscription_steps_the_bot_could_not_honour(app, admin, steps, why):
    assert _refused(app, admin, {"TELEGRAM_SUBSCRIPTION_QUANTITY_OFFSETS": steps})[
        "TELEGRAM_SUBSCRIPTION_QUANTITY_OFFSETS"
    ].startswith(why)


def test_lowering_the_per_product_cap_below_the_subscription_steps_is_refused(app, admin):
    """A subscription button above the cap makes a line every billing refuses; the cap's own save runs the rule."""
    errors = _refused(app, admin, {"MAX_QUANTITY_PER_ITEM": 9})
    assert errors["TELEGRAM_SUBSCRIPTION_QUANTITY_OFFSETS"].startswith("The largest step must be below the maximum "
                                                                        "quantity of one product (9)")
    # Today's largest step 9 still fits. The sales stock grid (largest 50) is held to the same cap, so it comes down too.
    _save(app, admin, {"MAX_QUANTITY_PER_ITEM": 10, "SALES_STOCK_QTY_CHOICES": [0, 1, 2, 3, 4, 5, 6, 8, 10]})
    _reset(app, admin, "MAX_QUANTITY_PER_ITEM", "SALES_STOCK_QTY_CHOICES")


@pytest.mark.parametrize("picks, why", [
    ([], "Give 1 to 8 numbers"),
    ([1, 2, 3, 4, 5, 6, 7, 8, 9], "Give 1 to 8 numbers"),
    ([3, 3], "Each number may appear only once"),
    ([0, 3], "Must be at least 1"),
])
def test_the_page_refuses_quick_picks_that_do_not_fit_one_row(app, admin, picks, why):
    assert _refused(app, admin, {"TELEGRAM_QUANTITY_PRESET_OFFSETS": picks})[
        "TELEGRAM_QUANTITY_PRESET_OFFSETS"
    ].startswith(why)
