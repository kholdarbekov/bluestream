"""Website checkout and the delivery zone (zone refusal, owner 2026-12-14; plan
docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §3 web rows, Batch E).

The page is fetched the way a signed-in customer's browser fetches it (the storefront's httpOnly cookie), in uz, ru and
en, with the rows the checkout seed ships. A saved address the zone refuses (a legacy pin outside the polygon, or no
pin) is drawn disabled with the zone line, and the pre-selected card is the first address an order may go to: the
template reads the model's `in_delivery_zone`, the same answer `GET /api/v1/auth/addresses` publishes, so the page and
the API never disagree. The order the page sends to such an address is refused with the code checkout.js maps
(`data.error_code`), and nothing is written.

`tests/fixtures/web_checkout/zone_shell.html` is the rendered markup + islands
(admin_ui/src/__tests__/web/checkoutZoneAddress.test.js runs the shipped scripts over it); UPDATE_WEB_FIXTURES=1
rewrites it. Legacy out-of-zone pins are written with a core UPDATE: the ORM zone listener refuses such a write.
"""

import os
import re
from pathlib import Path

import pytest
from sqlalchemy import update

from business_app.models.order import Order
from business_app.models.translation import Translation
from business_app.models.user import UserAddress
from business_app.utils.geo_validation import ORDER_ADDRESS_OUTSIDE_ZONE_CODE
from business_app.utils.local_windows import local_date
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS, _category_for
from scripts.seed_web_ui_checkout_translations import TRANSLATIONS as CHECKOUT
from tests.integration.test_web_checkout_addresses import _address
from tests.integration import test_web_checkout_flow as checkout_flow
from tests.integration.test_web_checkout_flow import (
    LANGS,
    _call,
    _freeze_tashkent,
    _get,
    _island,
    _order_body,
    _verified_browser,
)

pytestmark = pytest.mark.integration

# The checkout flow's copy fixture (the storefront, checkout, shop and cabinet rows the page prints), shared as is.
flow_copy = checkout_flow.flow_copy

ZONE_LINE = "web.checkout.co.address_outside_zone"
ORDER_REFUSAL = "api.orders.error.address_outside_delivery_zone"
SAMARKAND = (39.6542, 66.9597)
ZONE_SHELL = Path(__file__).resolve().parents[1] / "fixtures" / "web_checkout" / "zone_shell.html"


def _legacy(db, user, pin, **fields):
    """A saved address whose pin the zone refuses (`pin` outside the polygon, or None for no pin): saved in zone, then
    moved with a core UPDATE that bypasses the save-time listener, as a row saved before the polygon was."""
    address = _address(db, user, **fields)
    latitude, longitude = pin if pin is not None else (None, None)
    db.session.execute(
        update(UserAddress).where(UserAddress.id == address.id).values(latitude=latitude, longitude=longitude)
    )
    db.session.commit()
    db.session.expire(address)
    return address


def _cards(soup):
    return soup.select("#address-grid .address-card[data-action=select-address][data-address-id]")


def _refused(card):
    """What the page draws for a card the zone refuses, read off the markup: (class, aria-disabled, radio disabled,
    zone line shown)."""
    radio = card.select_one("input[type=radio]")
    zone = card.select_one(".ae-co-addr__zone")
    return (
        "is-disabled" in card["class"],
        card.get("aria-disabled") == "true",
        radio.has_attr("disabled"),
        zone is not None and not zone.has_attr("hidden"),
    )


@pytest.mark.parametrize("lang", LANGS)
def test_an_out_of_zone_card_is_drawn_disabled_and_the_first_in_zone_card_is_preselected(
    app, db, sample_user, flow_copy, lang, monkeypatch
):
    _freeze_tashkent(monkeypatch, 8)  # every window still open: the shell fixture is the same at any hour
    # The main address leads the list, but the zone refuses it: the in-zone one after it is the one pre-selected.
    outside = _legacy(db, sample_user, SAMARKAND, title="Dacha", is_default=True)
    inside = _address(db, sample_user, title="Uy", delivery_instructions="2-podyezd")
    unpinned = _legacy(db, sample_user, None, title="Ofis")
    browser, csrf = _verified_browser(app, db, sample_user)

    soup, html = _get(browser, "/checkout", lang)

    assert "web.checkout." not in html
    cards = _cards(soup)
    assert [card["data-address-id"] for card in cards] == [str(outside.id), str(inside.id), str(unpinned.id)]
    out_card, in_card, unpinned_card = cards
    assert _refused(out_card) == (True, True, True, True)
    assert _refused(unpinned_card) == (True, True, True, True)
    assert _refused(in_card) == (False, False, False, False)
    for card in (out_card, unpinned_card):
        assert card.select_one(".ae-co-addr__zone").get_text(strip=True) == CHECKOUT[lang][ZONE_LINE]
        assert "selected" not in card["class"]
        assert not card.select_one("input[type=radio]").has_attr("checked")
    assert "selected" in in_card["class"]
    assert in_card.select_one("input[type=radio]").has_attr("checked")
    # The <template> card checkout.js clones for the wizard's rows carries the zone line, hidden.
    # (soupsieve never matches inside a <template>'s content, so the tag is searched directly.)
    template = soup.select_one("template#address-card-template").find(class_="ae-co-addr__zone")
    assert template is not None and template.has_attr("hidden")
    assert _island(soup)["i18n"]["address_outside_zone"] == CHECKOUT[lang][ZONE_LINE]

    # One answer: the page greys out exactly the rows the API publishes `in_delivery_zone: false` for.
    listed = _call(browser, csrf, "GET", "/auth/addresses")
    assert listed.status_code == 200, listed.get_json()
    published = {row["id"]: row["in_delivery_zone"] for row in listed.get_json()["data"]["addresses"]}
    assert published == {int(card["data-address-id"]): not _refused(card)[0] for card in cards}

    if lang == "en":
        _check_zone_shell(soup, {outside.id: 201, inside.id: 202, unpinned.id: 203})


def _check_zone_shell(soup, ids):
    """The markup + data islands checkoutZoneAddress.test.js runs the shipped scripts over (the same parts and the
    same normalisation as test_web_checkout_flow's shell.html), with the address ids and today's date fixed."""
    parts = [
        str(soup.select_one(selector))
        for selector in ("div.ae-co", "#addressWizardModal", "#address-wizard-data", "#page-data")
    ]
    shell = re.sub(r"\?v=\d+", "", "\n".join(parts)) + "\n"
    shell = re.sub(r"\d{4}-\d{2}-\d{2}", "2026-01-01", shell)
    shell = re.sub(r'"max_label": "[^"]*"', '"max_label": "16 January"', shell)
    for real, fixed in ids.items():
        shell = re.sub(rf'(data-address-id|value)="{real}"', rf'\1="{fixed}"', shell)
    if os.environ.get("UPDATE_WEB_FIXTURES"):
        ZONE_SHELL.parent.mkdir(parents=True, exist_ok=True)
        ZONE_SHELL.write_text(shell, encoding="utf-8")
    assert ZONE_SHELL.exists(), f"{ZONE_SHELL} is missing: run with UPDATE_WEB_FIXTURES=1"
    assert ZONE_SHELL.read_text(encoding="utf-8") == shell, "stale zone shell: rerun with UPDATE_WEB_FIXTURES=1"


def test_with_no_address_the_zone_takes_nothing_is_preselected(app, db, sample_user, flow_copy):
    _legacy(db, sample_user, SAMARKAND, title="Dacha", is_default=True)
    _legacy(db, sample_user, None, title="Ofis")
    browser, _csrf = _verified_browser(app, db, sample_user)

    soup, _html = _get(browser, "/checkout", "ru")

    cards = _cards(soup)
    assert len(cards) == 2
    assert all(_refused(card) == (True, True, True, True) for card in cards)
    assert not any("selected" in card["class"] for card in cards)
    assert soup.select("#address-grid input[type=radio][checked]") == []
    # The list still shows (with "Add address"); the empty state is for a customer with no address at all.
    assert not soup.select_one("#address-grid").has_attr("hidden")
    assert soup.select_one("#address-empty").has_attr("hidden")


@pytest.mark.parametrize("method", ["cash", "click"])
@pytest.mark.parametrize("lang", ["uz", "ru", "en"])
def test_the_order_checkout_sends_to_an_out_of_zone_address_is_refused_with_the_code_the_page_maps(
    app, db, sample_user, sample_product, flow_copy, lang, method, monkeypatch
):
    """A stale page (the card was drawn before the zone, or the zone moved): the body checkout.js `orderBody()` sends
    is refused with `data.error_code` (refusedAddress() keys on it) and the backend's sentence in the visitor's language
    (said under the address step); no order is written."""
    for language in ("uz", "ru", "en"):
        db.session.add(
            Translation(
                key=ORDER_REFUSAL,
                language=language,
                value=BACKEND_TRANSLATIONS[ORDER_REFUSAL][language],
                category=_category_for(ORDER_REFUSAL),
                is_active=True,
            )
        )
    db.session.commit()
    _freeze_tashkent(monkeypatch, 10)
    outside = _legacy(db, sample_user, SAMARKAND, title="Dacha")
    browser, csrf = _verified_browser(app, db, sample_user)
    orders_before = db.session.query(Order).filter(Order.user_id == sample_user.id).count()

    response = _call(
        browser,
        csrf,
        "POST",
        f"/orders/?lang={lang}",
        _order_body(sample_product, 10, outside.id, local_date().isoformat(), method=method),
    )

    body = response.get_json()
    assert response.status_code == 400, body
    assert body["success"] is False
    assert body["data"]["error_code"] == ORDER_ADDRESS_OUTSIDE_ZONE_CODE
    assert body["message"] == BACKEND_TRANSLATIONS[ORDER_REFUSAL][lang]
    assert not body.get("errors"), "the page says `message`; a validation envelope would be worded generically"
    db.session.expire_all()
    assert db.session.query(Order).filter(Order.user_id == sample_user.id).count() == orders_before
