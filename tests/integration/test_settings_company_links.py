"""The company's bot, Telegram channel and Instagram links on the admin Settings page (spec 2026-12-13, group
`company`, section `links`): COMPANY_TELEGRAM_BOT_URL, COMPANY_TELEGRAM_CHANNEL_URL and COMPANY_INSTAGRAM_URL, saved
through PATCH /api/v1/admin/settings the way the admin UI saves them, then read by their real consumers: the public
/contact page (links, @handles and the Organization JSON-LD) and the Payme checkout link's return address.

With no row each consumer reads what it read before: the bot link from the config class (.env), the channel and
Instagram links from the literals the website used to fall back to. The three @handles are no longer values of their
own (COMPANY_*_HANDLE, code-only literals) and the Payme return link no longer builds its own bot link from
TELEGRAM_BOT_USERNAME with a stale "BlueStreamWaterBot" fallback: each is read from the one link.
"""

import base64
from datetime import UTC, datetime
from urllib.parse import urlsplit

import pytest
from bs4 import BeautifulSoup
from flask_jwt_extended import create_access_token

from business_app.models.app_setting import AppSetting
from business_app.services.payment_service import PaymentService
from shared.enums import OrderStatus, PaymentMethod, PaymentStatus, UserStatus
from shared.settings import get_setting
from tests.integration.customer_action_matrix import Row, seed
from tests.integration.public_page_builders import jsonld

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
LINK_KEYS = ["COMPANY_TELEGRAM_BOT_URL", "COMPANY_TELEGRAM_CHANNEL_URL", "COMPANY_INSTAGRAM_URL"]
BOT_URL = "https://t.me/links_settings_test_bot"
CHANNEL_URL = "https://t.me/links_settings_channel"
INSTAGRAM_URL = "https://instagram.com/links.settings/"
# The links the website fell back to before they were settings (routes.py), and the handles it printed with them.
OLD_CHANNEL, OLD_CHANNEL_HANDLE = "https://t.me/aqua_element_uz", "@aqua_element_uz"
OLD_INSTAGRAM, OLD_INSTAGRAM_HANDLE = "https://www.instagram.com/aqua_element.uz", "@aqua_element.uz"
PAYME_ORDER = Row("links_payme_pending", OrderStatus.PENDING, PaymentMethod.PAYME, PaymentStatus.PENDING)


@pytest.fixture
def admin(app, db, admin_user):
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _client(app):
    return app.test_client(use_cookies=False)


def _patch(app, headers, changes):
    return _client(app).patch(SETTINGS, json={"changes": changes}, headers=headers)


def _contact(app):
    """What a visitor sees on /contact: the bot link and handle, each channel's link and handle, the JSON-LD."""
    app.jinja_env.cache.clear()
    response = _client(app).get("/contact?lang=en", follow_redirects=True)
    assert response.status_code == 200
    soup = BeautifulSoup(response.get_data(as_text=True), "html.parser")
    bot = soup.select_one('[data-contact-channel="bot"]')
    channels = {
        a["data-contact-channel"]: (a["href"], a.select_one(".info-channel__handle").get_text(strip=True))
        for a in soup.select(".info-channels a[data-contact-channel]")
    }
    [page] = jsonld(soup, "ContactPage")
    [organization] = jsonld(soup, "Organization")
    # The ContactPage names the same #organization as every page's Organization block: one sameAs list (decision 35).
    assert page["mainEntity"]["sameAs"] == organization["sameAs"]
    return {
        "bot": (bot.select_one("a")["href"], bot.select_one(".info-bot__handle").get_text(strip=True)),
        "channel": channels["channel"],
        "instagram": channels["instagram"],
        "same_as": page["mainEntity"]["sameAs"],
        "support_url": page["mainEntity"]["contactPoint"]["url"],
    }


def _payme_return_link(app, db, user):
    """The `c=` (return address) inside a fresh Payme checkout link for a pending Payme order of `user`."""
    order = seed(db, user, PAYME_ORDER, now=datetime.now(UTC))
    link = PaymentService().create_payment_link(order.payment.id)["payment_url"]
    params = base64.b64decode(urlsplit(link).path.rsplit("/", 1)[-1]).decode()
    return dict(part.split("=", 1) for part in params.split(";"))["c"]


def test_with_no_row_the_contact_page_shows_what_it_showed_before(app, db):
    bot_url = app.config["COMPANY_TELEGRAM_BOT_URL"]
    assert get_setting("COMPANY_TELEGRAM_BOT_URL") == bot_url
    assert (get_setting("COMPANY_TELEGRAM_CHANNEL_URL"), get_setting("COMPANY_INSTAGRAM_URL")) == (
        OLD_CHANNEL,
        OLD_INSTAGRAM,
    )

    page = _contact(app)

    assert page["bot"] == (bot_url, "@" + bot_url.rsplit("/", 1)[-1])
    assert page["channel"] == (OLD_CHANNEL, OLD_CHANNEL_HANDLE)
    assert page["instagram"] == (OLD_INSTAGRAM, OLD_INSTAGRAM_HANDLE)
    assert page["same_as"][:2] == [OLD_INSTAGRAM, OLD_CHANNEL]
    assert page["support_url"] == bot_url


def test_saved_links_reach_the_contact_page_with_their_handles_and_a_reset_brings_back_the_defaults(app, db, admin):
    before = _contact(app)

    saved = _patch(
        app, admin, {"COMPANY_TELEGRAM_BOT_URL": BOT_URL, "COMPANY_TELEGRAM_CHANNEL_URL": CHANNEL_URL,
                     "COMPANY_INSTAGRAM_URL": f" {INSTAGRAM_URL} "},
    )
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == []

    page = _contact(app)
    assert page["bot"] == (BOT_URL, "@links_settings_test_bot")
    assert page["channel"] == (CHANNEL_URL, "@links_settings_channel")
    # A profile link with a trailing slash still gives the bare handle.
    assert page["instagram"] == (INSTAGRAM_URL, "@links.settings")
    assert page["same_as"][:2] == [INSTAGRAM_URL, CHANNEL_URL]
    assert page["same_as"][2:] == before["same_as"][2:]
    assert page["support_url"] == BOT_URL

    reset = _client(app).post(RESET, json={"keys": LINK_KEYS}, headers=admin)
    assert reset.status_code == 200, reset.get_data(as_text=True)
    assert _contact(app) == before


def test_the_payme_return_link_is_the_bot_link_setting(app, db, admin, sample_user):
    # No row: the configured bot link, which with no COMPANY_TELEGRAM_BOT_URL in the env is the link of
    # TELEGRAM_BOT_USERNAME, the very address Payme returned to before.
    assert _payme_return_link(app, db, sample_user) == app.config["COMPANY_TELEGRAM_BOT_URL"]

    assert _patch(app, admin, {"COMPANY_TELEGRAM_BOT_URL": BOT_URL}).status_code == 200

    assert _payme_return_link(app, db, sample_user) == BOT_URL


@pytest.mark.parametrize(
    ("key", "value", "error"),
    [
        ("COMPANY_TELEGRAM_BOT_URL", "https://t.me/links_settings_test_bot/", "Must be the bot's link"),
        ("COMPANY_TELEGRAM_BOT_URL", "https://t.me/links_settings_test_bot?start=x", "Must be the bot's link"),
        ("COMPANY_TELEGRAM_BOT_URL", "https://t.me/links_settings_channel", "Must be the bot's link"),
        ("COMPANY_TELEGRAM_BOT_URL", "t.me/links_settings_test_bot", "Must be a web address"),
        ("COMPANY_TELEGRAM_CHANNEL_URL", "https://t.me/+AbCdEfInvite", "Must be the channel's link"),
        ("COMPANY_TELEGRAM_CHANNEL_URL", "https://example.com/aqua_element_uz", "Must be the channel's link"),
        ("COMPANY_INSTAGRAM_URL", "https://www.facebook.com/aqua_element.uz", "Must be the profile's link"),
        ("COMPANY_INSTAGRAM_URL", "https://www.instagram.com/p/abc/xyz", "Must be the profile's link"),
    ],
)
def test_a_link_the_website_cannot_read_a_handle_from_is_refused_and_nothing_is_saved(
    app, db, admin, key, value, error
):
    before = get_setting(key)

    response = _patch(app, admin, {key: value})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"][key].startswith(error)
    assert AppSetting.query.count() == 0
    assert get_setting(key) == before
