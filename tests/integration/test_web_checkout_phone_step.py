"""Checkout phone step (spec 2026-12-10 D7, F4): an account with no verified phone is offered "Add phone number"
first, the place-order buttons wait, the add-phone round trip returns to /checkout, and the write guard still refuses
in the customer's language. One rule decides both: `OrderService.self_service_phone_missing` (a number the customer
verified), which POST /orders enforces and `OnboardingService.next_step` publishes."""

import re
from urllib.parse import parse_qs, quote, urlparse

import pytest
import redis

from business_app.models.order import Order
from business_app.utils.local_windows import local_date
from business_app.models.translation import Translation
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from scripts.seed_web_ui_auth_translations import CATEGORY as AUTH_CATEGORY, TRANSLATIONS as AUTH
from shared.safe_paths import safe_next_path
from tests.integration.reorder_reminder_builders import make_customer, seed_translations
from tests.integration.test_web_auth_verify import _post, no_rate_limits  # noqa: F401
from tests.integration.test_web_checkout_addresses import _address, _browser
from tests.integration.test_web_checkout_flow import (  # noqa: F401
    _call,
    _freeze_tashkent,
    _get,
    _island,
    _order_body,
    _verified_browser,
    flow_copy,
)
from tests.integration.test_web_phone_signup_e2e import captured_sms  # noqa: F401

BACKEND_KEYS = (
    "Add your phone so the driver can reach you",
    "Add phone number",
    "Back to checkout",
    "api.orders.phone_required",
)
CONTINUE = "web.auth.verify_phone.continue"  # a web.auth.* key: shipped by the auth-pages seeder
KEYS = BACKEND_KEYS + (CONTINUE,)
T = {**BACKEND_TRANSLATIONS, CONTINUE: {lang: AUTH[lang][CONTINUE] for lang in AUTH}}
NEW_PHONE = "+998907654321"


@pytest.fixture
def phone_copy(app, db):
    seed_translations(db, BACKEND_KEYS)
    for lang, value in T[CONTINUE].items():
        db.session.add(Translation(key=CONTINUE, language=lang, value=value, category=AUTH_CATEGORY))
    db.session.commit()
    app.jinja_env.cache.clear()
    yield
    app.jinja_env.cache.clear()


def _email_registrant(db, language="ru"):
    return make_customer(db, phone=None, email="dilnoza@example.com", registration_source="email", language=language)


@pytest.mark.parametrize("lang", ("uz", "ru", "en"))
def test_an_email_registrant_at_checkout_is_offered_the_phone_step_first(app, db, flow_copy, phone_copy, lang):
    user = _email_registrant(db)
    browser, _ = _browser(app, user)
    soup, html = _get(browser, "/checkout", lang)
    step = soup.select_one("#phone-step")
    assert step is not None
    assert step.find_next("fieldset") == soup.select_one("#address-section")  # the first step, before Where
    assert T["Add your phone so the driver can reach you"][lang] in step.get_text(" ", strip=True)
    link = step.select_one('a[data-action="add-phone"]')
    assert link["href"] == "/verify-phone?next=%2Fcheckout"
    assert link.get_text(strip=True) == T["Add phone number"][lang]
    assert all(b.has_attr("disabled") for b in soup.select('[data-action="place-order"]'))
    assert _island(soup)["phone_needed"] is True
    assert "+998" not in link["href"]  # no number ever rides in the URL (§12.1)


def test_a_customer_with_a_verified_phone_sees_checkout_unchanged(app, db, sample_user, flow_copy, phone_copy):
    browser, _ = _verified_browser(app, db, sample_user)
    soup, _ = _get(browser, "/checkout", "en")
    assert soup.select_one("#phone-step") is None
    assert not any(b.has_attr("disabled") for b in soup.select('[data-action="place-order"]'))
    assert _island(soup)["phone_needed"] is False


def test_the_add_phone_round_trip_returns_to_a_placeable_checkout(
    app, db, flow_copy, phone_copy, captured_sms, no_rate_limits  # noqa: F811
):
    """/checkout -> the step's link -> send-otp + verify-phone (provider faked) -> Back to checkout -> no step."""
    user = _email_registrant(db, language="en")
    browser, csrf = _browser(app, user)
    soup, _ = _get(browser, "/checkout", "en")
    href = soup.select_one('#phone-step a[data-action="add-phone"]')["href"]
    page, _ = _get(browser, href, "en")
    back = page.select_one('#successMessage a[data-action="back-to-checkout"]')
    assert back["href"] == "/checkout" and back.get_text(strip=True) == T["Back to checkout"]["en"]
    assert _post(browser, csrf, "/auth/send-otp", {"phone": NEW_PHONE}).status_code == 200
    code = redis.from_url(app.config["REDIS_URL"]).get(f"sms_verification:{user.id}").decode()
    assert _post(browser, csrf, "/auth/verify-phone", {"otp": code}).status_code == 200
    soup, _ = _get(browser, back["href"], "en")
    assert soup.select_one("#phone-step") is None and _island(soup)["phone_needed"] is False


@pytest.mark.parametrize(
    "unsafe", ["//evil.example/x", "https://evil.example", "/\\evil", "/" + "a" * 3000, "javascript:alert(1)"]
)
def test_an_unsafe_next_is_ignored(app, db, sample_user, flow_copy, phone_copy, unsafe):
    assert safe_next_path(unsafe) is None  # the real rule decides; the test only feeds it
    browser, _ = _browser(app, sample_user)
    soup, _ = _get(browser, f"/verify-phone?next={quote(unsafe, safe='')}", "en")
    assert soup.select_one('[data-action="back-to-checkout"]') is None
    assert soup.select_one('#successMessage a[href="/profile-settings"]') is not None


@pytest.mark.parametrize("lang", ("uz", "ru", "en"))
def test_another_safe_next_gets_a_neutral_continue_not_back_to_checkout(app, db, sample_user, flow_copy, phone_copy, lang):
    """"Back to checkout" only when the way on is /checkout; any other safe `next` gets the seeded Continue."""
    browser, _ = _browser(app, sample_user)
    soup, _ = _get(browser, "/verify-phone?next=%2Fcart", lang)
    assert soup.select_one('[data-action="back-to-checkout"]') is None
    onward = soup.select_one('#successMessage a[data-action="continue"]')
    assert onward["href"] == "/cart"
    assert onward.get_text(strip=True) == T["web.auth.verify_phone.continue"][lang]
    assert T["Back to checkout"][lang] not in soup.get_text(" ", strip=True)


def test_signed_out_add_phone_link_keeps_next_through_login(app):
    response = app.test_client().get("/verify-phone?next=%2Fcheckout", headers={"Sec-Fetch-Site": "same-origin"})
    assert response.status_code in (302, 303)
    assert parse_qs(urlparse(response.headers["Location"]).query)["next"] == ["/verify-phone?next=%2Fcheckout"]


def _unverified_phone_registrant(db, language="ru"):
    """A website registrant who typed a phone at sign-up and never verified it (or a number an admin saved)."""
    return make_customer(db, email="dilnoza@example.com", registration_source="web", language=language,
                         phone_verified=False)


@pytest.mark.parametrize("lang", ("uz", "ru", "en"))
def test_a_typed_but_unverified_phone_is_offered_the_phone_step(app, db, flow_copy, phone_copy, lang):
    """The phone POST /orders asks for is a verified one, so the page says so instead of enabling Place order."""
    user = _unverified_phone_registrant(db)
    browser, _ = _browser(app, user)
    soup, _ = _get(browser, "/checkout", lang)
    assert soup.select_one('#phone-step a[data-action="add-phone"]')["href"] == "/verify-phone?next=%2Fcheckout"
    assert all(b.has_attr("disabled") for b in soup.select('[data-action="place-order"]'))
    assert _island(soup)["phone_needed"] is True


@pytest.mark.parametrize("make", (_email_registrant, _unverified_phone_registrant), ids=("no_phone", "unverified"))
@pytest.mark.parametrize("lang", ("uz", "ru", "en"))
def test_place_order_without_a_verified_phone_is_refused_in_the_customers_language(
    app, db, sample_product, flow_copy, phone_copy, lang, make, monkeypatch
):
    """The write guard stays (§12.1): the exact body checkout.js posts, as the real account (no stamp faked),
    refused 400 with the seeded sentence in `message` (no `errors`, so checkout.js refusalMessage shows it), nothing
    created."""
    _freeze_tashkent(monkeypatch, 8)
    user = make(db, language=lang)
    address = _address(db, user)
    browser, csrf = _browser(app, user)
    response = _call(
        browser, csrf, "POST", f"/orders/?lang={lang}", _order_body(sample_product, 2, address.id, local_date().isoformat())
    )
    body = response.get_json()
    assert response.status_code == 400 and body["success"] is False, body
    assert body["message"] == T["api.orders.phone_required"][lang]
    assert not body.get("errors")
    assert Order.query.filter_by(user_id=user.id).count() == 0


def test_the_phone_step_copy_is_seeded_in_three_languages():
    for key in KEYS:
        row = T[key]
        assert all(row.get(lang) for lang in ("en", "uz", "ru")), key
        if not key.startswith(("api.", "web.")):  # English-as-key copy; dotted keys carry their own English
            assert row["en"] == key
        for value in row.values():
            assert not re.search(r"\bcall\b|звон|qoʻngʻiroq", value, re.I), value
