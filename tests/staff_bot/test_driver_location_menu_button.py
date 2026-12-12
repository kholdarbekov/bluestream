"""The driver's reply keyboard ends with a permanent 📍 button that asks Telegram for the current location.

The copy is the seed's own ('Joylashuvim'); the tap is driven through the real dispatcher.
"""

from __future__ import annotations

import pytest

from staff_bot.i18n import i18n
from staff_bot.keyboards.menu import MenuKeyboards
from tests.staff_bot.staff_copy import curated
from tests.staff_bot.test_staff_operator_journey_dispatcher import (
    _translation_table,
    build_staff,
    capture_errors,
    sign_in,
)

KEY = "staff.menu.share_location"
LOCATION_ENDPOINT = "/api/v1/staff/delivery/me/location"


@pytest.fixture
def seeded_copy(monkeypatch):
    """The unit tests build the keyboard straight from `i18n`; give it the seed's copy."""
    for language in ("en", "uz", "ru"):
        monkeypatch.setitem(i18n.translations.setdefault(language, {}), KEY, curated(KEY, language))


def _buttons(markup):
    return [button for row in markup.keyboard for button in row]


@pytest.mark.unit
def test_driver_reply_menu_ends_with_a_location_request_button(seeded_copy):
    keyboard = MenuKeyboards.main_menu("uz", ["delivery_driver"]).keyboard
    last_row = keyboard[-1]
    assert len(last_row) == 1
    assert last_row[0].request_location is True
    assert last_row[0].text == "📍 Joylashuvim"
    assert MenuKeyboards.location_button_label("uz") == "📍 Joylashuvim"
    assert MenuKeyboards.LOCATION_BUTTON_KEY == KEY


@pytest.mark.unit
@pytest.mark.parametrize("roles", [["operator"], ["sales_agent"]])
def test_non_driver_menus_have_no_location_button(seeded_copy, roles):
    assert not any(getattr(b, "request_location", None) for b in _buttons(MenuKeyboards.main_menu("uz", roles)))


@pytest.mark.unit
def test_inline_menu_has_no_location_button(seeded_copy):
    inline = MenuKeyboards.main_menu_inline("uz", ["delivery_driver"]).inline_keyboard
    assert not any("Joylashuvim" in button.text for row in inline for button in row)


@pytest.mark.integration
@pytest.mark.anyio
async def test_tapping_the_location_button_shares_location(monkeypatch):
    harness = await build_staff(
        monkeypatch,
        roles=["delivery_driver"],
        language="uz",
        translations=_translation_table({("uz", KEY): curated(KEY, "uz")}),
    )
    harness.errors = capture_errors(harness)
    ops, labels = await sign_in(harness)
    assert labels[-1] == "📍 Joylashuvim"
    harness.backend.route("POST", LOCATION_ENDPOINT, lambda _c: {"active_deliveries": []})

    await harness.send(ops.location(41.31, 69.28))

    posts = [c for c in harness.backend.calls if c.method == "POST" and c.endpoint == LOCATION_ENDPOINT]
    assert len(posts) == 1
    assert posts[0].data["latitude"] == 41.31 and posts[0].data["longitude"] == 69.28
    assert not harness.errors
    reply_menus = [
        call.reply_markup["keyboard"] for call in harness.telegram.shown if "keyboard" in call.reply_markup
    ]
    assert reply_menus, "the location ack did not bring the main menu back"
    assert reply_menus[-1][-1][0]["text"] == "📍 Joylashuvim"
    assert reply_menus[-1][-1][0]["request_location"] is True
