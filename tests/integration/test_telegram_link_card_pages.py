"""The Connect-Telegram card on /my-account, /order-confirmation and /checkout (spec 2026-12-10 §12.2, D7)."""

import os
import re
from pathlib import Path

import pytest

from business_app.services.customer_telegram_link_service import TELEGRAM_LINK_AVAILABLE, CustomerTelegramLinkService
from scripts.seed_backend_translations import TELEGRAM_LINK_WEB_TRANSLATIONS as T
from tests.integration.test_my_account_telegram_link_card import card_copy  # noqa: F401  (fixture)
from tests.integration.test_web_checkout_addresses import _browser
from tests.integration.test_web_checkout_flow import _get, flow_copy  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

PAGES = ("/my-account", "/order-confirmation?order_id={order}", "/checkout")
FAILED = "Something went wrong. Please try again in a minute."
CARD_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "web_telegram_link_card" / "card.html"


def _check_card_fixture(card_html):
    """The markup admin_ui/src/__tests__/web/telegramLinkCard.test.js runs the shipped script over.
    UPDATE_WEB_FIXTURES=1 rewrites it."""
    card = re.sub(r"\?v=\d+", "", card_html) + "\n"
    if os.environ.get("UPDATE_WEB_FIXTURES"):
        CARD_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        CARD_FIXTURE.write_text(card, encoding="utf-8")
    assert CARD_FIXTURE.read_text(encoding="utf-8") == card, "stale card: rerun with UPDATE_WEB_FIXTURES=1"


@pytest.mark.parametrize("lang", ("ru", "en"))
@pytest.mark.parametrize("path", PAGES)
def test_an_unlinked_customer_gets_the_card_on_each_page(app, db, sample_user, sample_order, card_copy, flow_copy, path, lang):  # noqa: F811
    assert CustomerTelegramLinkService.telegram_link_state(sample_user) == TELEGRAM_LINK_AVAILABLE
    browser, _ = _browser(app, sample_user)
    soup, html = _get(browser, path.format(order=sample_order.id), lang)
    (card,) = soup.select("#telegram-link-card")
    assert card.select_one("h3").get_text(strip=True) == T["Get delivery updates in Telegram"][lang]
    assert card["data-language"] == lang and card["data-failed-text"] == T[FAILED][lang]
    assert len(soup.select('[data-action="connect-telegram"]')) == 1
    assert len(soup.select('script[src*="js/telegram-link-card.js"]')) == 1
    assert "start=web_" not in html  # the link is minted on tap, never printed
    if path == "/my-account" and lang == "en":
        script = soup.select_one('script[src*="js/telegram-link-card.js"]')
        _check_card_fixture(str(card) + "\n" + str(script))


@pytest.mark.parametrize("bot_active, state", [(True, "connected"), (False, "connected_blocked")])
def test_no_card_when_the_link_is_not_available(app, db, sample_user, sample_order, card_copy, flow_copy, bot_active, state):  # noqa: F811
    sample_user.telegram_id, sample_user.is_bot_active = "700100200", bot_active
    db.session.commit()
    assert CustomerTelegramLinkService.telegram_link_state(sample_user) == state
    browser, _ = _browser(app, sample_user)
    for path in PAGES:
        soup, _ = _get(browser, path.format(order=sample_order.id), "en")
        assert soup.select_one("#telegram-link-card") is None, path
        assert soup.select('script[src*="js/telegram-link-card.js"]') == [], path
