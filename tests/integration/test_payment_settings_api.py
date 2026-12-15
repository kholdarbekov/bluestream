"""Settings > Payments (chunk 1: timeouts, Click merchant API, Payme, gateway callbacks), driven the way the admin UI
drives it — `PATCH /api/v1/admin/settings` with an admin token — and then through each value's real consumer:

* the customer's Pay (`POST /orders/<id>/retry-payment`) stamps no Click link expiry: the link lifetime setting is
  gone (owner decision 25, 2026-12-14);
* the reconcile task's Click merchant API calls follow the retry count and the circuit breaker policy, even on a
  breaker built before the change;
* the Click and Payme webhook endpoints refuse callers outside the address lists and answer 503 past the per-gateway
  limit; production refuses a save that empties either list (owner decision 5, 2026-12-14);
* a second Click COMPLETE on a paid order is reversed or not by CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED;
* the cross-field rules (replay memory >= twice the clock gap, first backoff <= longest, one Click call with its
  retries inside the task time limit) and the IP list check refuse a bad save and write nothing.

With no override row every value is what the code used before (the zero-rows defaults below). Only external I/O is
mocked: the Click merchant API HTTP call, the retry sleep and the reversal task's publish.
"""

import base64
from datetime import datetime, timedelta, timezone

import pytest
import requests
from flask_jwt_extended import create_access_token

import business_app.utils.http_client as http_client
from business_app.config.development import DevelopmentConfig
from business_app.config.production import ProductionConfig
from business_app.config.testing import TestingConfig
from business_app.models.app_setting import AppSetting
from business_app.models.payment import Payment, PaymentTransaction
from business_app.services.payment_service import PaymentService
from business_app.utils.timezone_utils import get_utc_now
from shared.enums import UserStatus
from shared.redis_keyspace import RedisKeyspace
from shared.settings import get_setting
from tests.integration.customer_action_matrix import ROW, seed
from tests.integration.fake_gateways import (
    TEST_CLICK_SHOP_SECRET_KEY,
    TEST_PAYME_SECRET_KEY,
    apply_test_provider_secrets,
    make_click_webhook_form,
    make_payme_webhook_body,
)
from tests.integration.payment_builders import seed_click_payment

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
WEBHOOK = "/api/v1/payments/webhook/{provider}"
OUTSIDE_IP = "203.0.113.10"        # documentation range: never the test client's 127.0.0.1


# --------------------------------------------------------------------------- fixtures and helpers


@pytest.fixture
def gateways(app):
    """The real Click/Payme configuration the webhook matrix uses; the app config is put back after (session app)."""
    before = dict(app.config)
    apply_test_provider_secrets(app)
    app.config["PAYME_MERCHANT_ID_WITH_BILLING"] = app.config["PAYME_MERCHANT_ID"]
    app.config["PAYME_SECRET_KEY_WITH_BILLING"] = app.config["PAYME_SECRET_KEY"]
    yield app
    for key in set(app.config) - set(before):
        del app.config[key]
    app.config.update(before)


@pytest.fixture
def admin(app, db, admin_user):
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _patch(app, admin, changes):
    return app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": changes}, headers=admin)


def _save(app, admin, changes):
    response = _patch(app, admin, changes)
    assert response.status_code == 200, response.get_data(as_text=True)


def _reset(app, admin, keys):
    response = app.test_client(use_cookies=False).post(RESET, json={"keys": keys}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _click_prepare(app, order, click_trans_id):
    form = make_click_webhook_form(
        action="0",
        click_trans_id=click_trans_id,
        merchant_trans_id=order.order_number,
        amount=str(int(order.total_amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        click_paydoc_id="5231141285",
    )
    return app.test_client().post(
        WEBHOOK.format(provider="click"), data=form, content_type="application/x-www-form-urlencoded"
    )


def _click_complete(app, order, payment, click_trans_id, click_paydoc_id):
    form = make_click_webhook_form(
        action="1",
        click_trans_id=click_trans_id,
        merchant_trans_id=order.order_number,
        amount=str(int(order.total_amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        merchant_prepare_id=str(payment.id),
        click_paydoc_id=click_paydoc_id,
    )
    return app.test_client().post(
        WEBHOOK.format(provider="click"), data=form, content_type="application/x-www-form-urlencoded"
    )


def _payme_check(app, order):
    credentials = base64.b64encode(f"Paycom:{TEST_PAYME_SECRET_KEY}".encode()).decode("ascii")
    body = make_payme_webhook_body(
        method="CheckPerformTransaction",
        params={"amount": int(order.total_amount) * 100, "account": {"order_id": order.order_number}},
    )
    return app.test_client().post(
        WEBHOOK.format(provider="payme"), json=body, headers={"Authorization": f"Basic {credentials}"}
    )


# --------------------------------------------------------------------------- zero rows: today's values


def test_with_no_override_every_payment_setting_is_todays_value(app, db, admin):
    rows = {
        row["key"]: row
        for row in app.test_client(use_cookies=False).get(SETTINGS, headers=admin).get_json()["data"]["settings"]
    }
    config = dict(app.config)       # the config classes' own values (env, else the class default)
    expected = {
        "PAYMENT_RECONCILE_AFTER_MINUTES": config["PAYMENT_RECONCILE_AFTER_MINUTES"],
        "CLICK_MERCHANT_API_TIMEOUT_SECONDS": config["CLICK_MERCHANT_API_TIMEOUT_SECONDS"],
        "CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED": config["CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED"],
        "CLICK_CALLBACK_ALLOWLIST": config["CLICK_CALLBACK_ALLOWLIST"],
        # The literals the code carried before they moved into the defs.
        "CLICK_MERCHANT_API_MAX_RETRIES": 2,
        "CLICK_MERCHANT_API_BACKOFF_BASE_SECONDS": 0.5,
        "CLICK_MERCHANT_API_BACKOFF_MAX_SECONDS": 8.0,
        "CLICK_MERCHANT_API_CIRCUIT_FAILURE_THRESHOLD": 5,
        "CLICK_MERCHANT_API_CIRCUIT_RECOVERY_SECONDS": 30,
        "PAYME_REQUEST_TIMEOUT_SECONDS": 30,
        "PAYME_WEBHOOK_IPS": [],
        "WEBHOOK_TIMESTAMP_TOLERANCE": 300,
        "WEBHOOK_NONCE_TTL": 3600,
        "PROVIDER_WEBHOOK_GLOBAL_LIMIT": 600,
        "PROVIDER_WEBHOOK_WINDOW_SECONDS": 60,
    }
    assert {key: rows[key]["effective_value"] for key in expected} == expected
    assert {key: rows[key]["group"] for key in expected} == {key: "payments" for key in expected}
    assert all(rows[key]["apply"] == "live" for key in expected)
    # The dead legacy attribute is gone; its env name still feeds CLICK_MERCHANT_API_TIMEOUT_SECONDS.
    assert "CLICK_TIMEOUT_SECONDS" not in config
    # The Click link lifetime stamped an expiry nothing acted on: removed (owner decision 25).
    assert "PAYMENT_TIMEOUT_MINUTES" not in config and "PAYMENT_TIMEOUT_MINUTES" not in rows


# --------------------------------------------------------------------------- no Click link expiry (decision 25)


def test_the_customers_pay_stamps_no_link_expiry(app, db, gateways, sample_user):
    with app.app_context():
        token = create_access_token(identity=str(sample_user.id))
    customer = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    order = seed(db, sample_user, ROW["click_pending"], now=get_utc_now())

    response = app.test_client().post(
        f"/api/v1/orders/{order.id}/retry-payment?lang=en",
        json={"channel": "bot", "expected_amount": "30000.00"},
        headers=customer,
    )

    assert response.status_code == 200, response.get_json()
    link = response.get_json()["data"]["payment_link"]
    assert link["payment_url"].startswith("http") and "expires_at" not in link, link
    payment = Payment.query.filter_by(order_id=order.id).one()
    assert payment.payment_link == link["payment_url"] and payment.payment_link_expires_at is None


def test_the_reconcile_age_saves_on_its_own_and_the_link_lifetime_is_no_setting(app, db, admin):
    # 60 or more was refused while it had to stay below the 60-minute link lifetime.
    _save(app, admin, {"PAYMENT_RECONCILE_AFTER_MINUTES": 90})
    assert app.config["PAYMENT_RECONCILE_AFTER_MINUTES"] == 90     # what reconcile_pending_payments reads

    refused = _patch(app, admin, {"PAYMENT_TIMEOUT_MINUTES": 240})
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["errors"] == {"PAYMENT_TIMEOUT_MINUTES": "Unknown setting"}


# --------------------------------------------------------------------------- Click merchant API policy


@pytest.fixture
def click_merchant_api_down(app, monkeypatch):
    """Click's merchant API unreachable: every HTTP attempt fails with a connection error and is counted. Live mode
    (test mode answers status calls locally), fresh breakers, no real sleep between retries."""
    calls = []

    def unreachable(method, url, timeout, **kwargs):
        calls.append(timeout)
        raise requests.ConnectionError("Click unreachable")

    monkeypatch.setitem(app.config, "CLICK_TEST_MODE", False)
    monkeypatch.setattr(http_client.requests, "request", unreachable)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr(http_client, "_CIRCUIT_BREAKERS", {})
    return calls


@pytest.fixture
def aged_click_payment(db, gateways, order_with_address):
    """A Click payment past the reconcile age, so the sweep asks Click for its status."""
    payment = seed_click_payment(db, order_with_address)
    payment.created_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db.session.commit()
    return payment


def _reconcile():
    from business_app.tasks.payment_tasks import reconcile_pending_payments

    return reconcile_pending_payments.run()


def test_the_reconcile_sweep_follows_the_saved_click_timeout_and_retry_count(
    app, db, admin, aged_click_payment, click_merchant_api_down
):
    _reconcile()
    assert click_merchant_api_down == [30, 30, 30]       # today: 30 s per attempt, 2 retries

    _save(app, admin, {"CLICK_MERCHANT_API_MAX_RETRIES": 0, "CLICK_MERCHANT_API_TIMEOUT_SECONDS": 12})
    click_merchant_api_down.clear()
    _reconcile()

    assert click_merchant_api_down == [12]
    db.session.expire_all()
    assert db.session.get(Payment, aged_click_payment.id).status.value == "pending"    # nothing cancelled


def test_a_lower_failure_threshold_reaches_the_breaker_already_built(
    app, db, admin, aged_click_payment, click_merchant_api_down
):
    _reconcile()        # builds the breaker with today's policy (5 failures): one failure, still closed
    _reconcile()        # two failures, still closed
    assert len(click_merchant_api_down) == 6

    _save(app, admin, {"CLICK_MERCHANT_API_CIRCUIT_FAILURE_THRESHOLD": 3})
    _reconcile()        # the third failure opens it under the saved threshold
    click_merchant_api_down.clear()
    _reconcile()

    assert click_merchant_api_down == []      # failing fast: Click is not called while the breaker is open
    assert not http_client._CIRCUIT_BREAKERS["click_merchant_api"].allow_request()


@pytest.mark.parametrize("key", ["CLICK_MERCHANT_API_TIMEOUT_SECONDS", "PAYME_REQUEST_TIMEOUT_SECONDS"])
def test_a_gateway_response_wait_past_the_web_servers_page_wait_is_refused(app, db, admin, key):
    # Admin actions and the customer's card saving call the gateway while the page waits (60 s at the web server).
    refused = _patch(app, admin, {key: 51})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert set(refused.get_json()["data"]["errors"]) == {key}
    _save(app, admin, {key: 50})
    assert get_setting(key) == 50


def test_one_click_call_with_its_retries_and_waits_must_end_inside_the_task_time_limit(
    app, db, admin, aged_click_payment, click_merchant_api_down
):
    # Today: 30 s x 3 tries + 2 waits of up to 8 s (+25%) = 110 s. Five retries with 60 s waits: 180 + 375 s.
    refused = _patch(
        app, admin, {"CLICK_MERCHANT_API_MAX_RETRIES": 5, "CLICK_MERCHANT_API_BACKOFF_MAX_SECONDS": 60}
    )
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["errors"] == {
        "CLICK_MERCHANT_API_TIMEOUT_SECONDS": "Too long with the retries and waits below: one Click call could take "
        "555 s, and it must end within 240 s"
    }
    # The longest wait each try may take, at today's three tries: 50 x 3 + 20 = 170 s.
    _save(app, admin, {"CLICK_MERCHANT_API_TIMEOUT_SECONDS": 50})
    # One more retry at 50 s: 200 + 30 = 230 s fits; two more: 250 + 40 = 290 s does not.
    _save(app, admin, {"CLICK_MERCHANT_API_MAX_RETRIES": 3})
    refused = _patch(app, admin, {"CLICK_MERCHANT_API_MAX_RETRIES": 4})
    assert set(refused.get_json()["data"]["errors"]) == {"CLICK_MERCHANT_API_TIMEOUT_SECONDS"}

    _reconcile()      # what the reconcile task then does against a Click that never answers
    assert click_merchant_api_down == [50, 50, 50, 50]


def test_the_first_retry_wait_cannot_exceed_the_longest(app, db, admin):
    refused = _patch(app, admin, {"CLICK_MERCHANT_API_BACKOFF_BASE_SECONDS": 9})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["errors"] == {
        "CLICK_MERCHANT_API_BACKOFF_BASE_SECONDS": "Must not be longer than the longest wait between retries"
    }
    # Both saved together, out of order: the first wait's rule runs on the merged values.
    refused = _patch(
        app, admin, {"CLICK_MERCHANT_API_BACKOFF_BASE_SECONDS": 2, "CLICK_MERCHANT_API_BACKOFF_MAX_SECONDS": 1}
    )
    assert refused.get_json()["data"]["errors"] == {
        "CLICK_MERCHANT_API_BACKOFF_BASE_SECONDS": "Must not be longer than the longest wait between retries"
    }
    assert AppSetting.query.count() == 0


# --------------------------------------------------------------------------- duplicate-charge reversal


def test_the_saved_switch_decides_whether_a_duplicate_click_charge_is_reversed(
    app, db, admin, gateways, order_with_address, no_fiscalization, monkeypatch
):
    from business_app.tasks import payment_tasks

    enqueued = []
    monkeypatch.setattr(payment_tasks.reverse_click_payment_task, "delay", lambda *a, **k: enqueued.append(a))
    order = order_with_address
    payment = seed_click_payment(db, order)
    assert _click_complete(app, order, payment, "930001", "778001").get_json()["error"] == 0

    _save(app, admin, {"CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED": False})
    assert _click_complete(app, order, payment, "930002", "778002").get_json()["error"] == -4
    assert enqueued == []

    _reset(app, admin, ["CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED"])       # back to today's on
    assert _click_complete(app, order, payment, "930003", "778003").get_json()["error"] == -4
    assert enqueued == [(payment.id, "778003", "930003")]
    db.session.expire_all()
    assert PaymentTransaction.query.filter_by(
        payment_id=payment.id, transaction_type="click_duplicate_charge"
    ).count() == 2      # the duplicate is recorded either way


# --------------------------------------------------------------------------- callback address lists


@pytest.fixture
def click_order(db, order_with_address, no_fiscalization):
    seed_click_payment(db, order_with_address)
    return order_with_address


def test_a_saved_click_address_list_refuses_other_callers_until_it_names_them(app, db, admin, gateways, click_order):
    _save(app, admin, {"CLICK_CALLBACK_ALLOWLIST": [OUTSIDE_IP]})

    refused = _click_prepare(app, click_order, "950001")
    assert refused.get_json() == {"error": -1, "error_note": "Sign check failed"}

    _save(app, admin, {"CLICK_CALLBACK_ALLOWLIST": [OUTSIDE_IP, "127.0.0.1"]})
    assert _click_prepare(app, click_order, "950002").get_json()["error"] == 0

    _reset(app, admin, ["CLICK_CALLBACK_ALLOWLIST"])            # today's empty list: no address check
    assert _click_prepare(app, click_order, "950003").get_json()["error"] == 0


def test_a_saved_payme_address_list_refuses_other_callers(app, db, admin, gateways, click_order):
    insufficient = {"code": -32504, "message": "Insufficient privileges"}
    assert _payme_check(app, click_order).get_json().get("error") != insufficient      # zero rows: no check

    _save(app, admin, {"PAYME_WEBHOOK_IPS": [OUTSIDE_IP]})

    assert _payme_check(app, click_order).get_json()["error"] == insufficient
    assert get_setting("PAYME_WEBHOOK_IPS") == [OUTSIDE_IP]


@pytest.mark.parametrize("key", ["CLICK_CALLBACK_ALLOWLIST", "PAYME_WEBHOOK_IPS"])
def test_an_address_list_entry_that_is_not_an_ip_is_refused(app, db, admin, key):
    refused = _patch(app, admin, {key: ["127.0.0.1", "10.0.0.0/8"]})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["errors"] == {
        key: "'10.0.0.0/8' is not an IP address; write each address on its own, such as 203.0.113.10"
    }
    assert AppSetting.query.count() == 0


def test_only_production_refuses_a_save_that_empties_a_callback_address_list():
    # The config class each server starts from decides it (business_app/config): development and tests may run
    # with no address check, the live server may not lose it to one save.
    assert ProductionConfig.PAYMENT_CALLBACK_ADDRESS_LISTS_REQUIRED is True
    assert DevelopmentConfig.PAYMENT_CALLBACK_ADDRESS_LISTS_REQUIRED is False
    assert TestingConfig.PAYMENT_CALLBACK_ADDRESS_LISTS_REQUIRED is False


@pytest.fixture
def live_server(app, monkeypatch):
    """The app as production configures it for this rule (ProductionConfig's flag)."""
    monkeypatch.setitem(app.config, "PAYMENT_CALLBACK_ADDRESS_LISTS_REQUIRED", True)


EMPTY_LIST_REFUSED = "The live server needs at least one address: an empty list accepts callbacks from any address"


@pytest.mark.usefixtures("live_server")
@pytest.mark.parametrize("key", ["CLICK_CALLBACK_ALLOWLIST", "PAYME_WEBHOOK_IPS"])
def test_on_the_live_server_an_address_list_cannot_be_emptied_by_a_save_or_a_reset(
    app, db, admin, gateways, click_order, key
):
    # Zero rows, both lists empty as the env leaves them today: other payment settings still save.
    _save(app, admin, {"WEBHOOK_TIMESTAMP_TOLERANCE": 120})

    refused = _patch(app, admin, {key: []})
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["errors"] == {key: EMPTY_LIST_REFUSED}

    _save(app, admin, {key: ["127.0.0.1"]})           # the test client's own address: callbacks still arrive
    assert get_setting(key) == ["127.0.0.1"]
    if key == "CLICK_CALLBACK_ALLOWLIST":
        assert _click_prepare(app, click_order, "970001").get_json()["error"] == 0

    # Reset puts back today's empty default, which is the same mistake: refused, the saved list stays.
    reset = app.test_client(use_cookies=False).post(RESET, json={"keys": [key]}, headers=admin)
    assert reset.status_code == 400, reset.get_data(as_text=True)
    assert reset.get_json()["data"]["errors"] == {key: EMPTY_LIST_REFUSED}
    assert get_setting(key) == ["127.0.0.1"]

    # A wrong entry is still named as such, not as an empty list.
    refused = _patch(app, admin, {key: ["10.0.0.0/8"]})
    assert refused.get_json()["data"]["errors"][key].startswith("'10.0.0.0/8' is not an IP address")


def test_off_the_live_server_an_address_list_may_still_be_emptied(app, db, admin):
    _save(app, admin, {"PAYME_WEBHOOK_IPS": [OUTSIDE_IP]})
    _save(app, admin, {"PAYME_WEBHOOK_IPS": []})
    assert get_setting("PAYME_WEBHOOK_IPS") == []


def test_an_ipv6_entry_must_be_written_the_way_the_server_sees_it(app, db, admin):
    # The webhook compares the caller's address with each entry as text: "2001:DB8::0001" would never match.
    refused = _patch(app, admin, {"PAYME_WEBHOOK_IPS": ["2001:DB8::0001"]})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["errors"] == {
        "PAYME_WEBHOOK_IPS": "Write '2001:DB8::0001' as '2001:db8::1', the way the server sees it"
    }
    _save(app, admin, {"PAYME_WEBHOOK_IPS": ["2001:db8::1", OUTSIDE_IP]})
    assert get_setting("PAYME_WEBHOOK_IPS") == ["2001:db8::1", OUTSIDE_IP]


# --------------------------------------------------------------------------- replay window and per-gateway limit


def test_the_replay_memory_must_cover_the_accepted_clock_gap_both_ways(app, db, admin):
    # Today's clock gap is 300 s, accepted either side of the server clock: a callback stays acceptable for up to
    # 600 s after it first arrives, so a shorter memory lets its replay through.
    refused = _patch(app, admin, {"WEBHOOK_NONCE_TTL": 599})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["errors"] == {
        "WEBHOOK_NONCE_TTL": "Must be at least twice the accepted clock gap, or a replayed callback gets through"
    }
    # Widening the gap alone is checked against today's memory (3600 s) too.
    refused = _patch(app, admin, {"WEBHOOK_TIMESTAMP_TOLERANCE": 1801})
    assert set(refused.get_json()["data"]["errors"]) == {"WEBHOOK_NONCE_TTL"}
    assert AppSetting.query.count() == 0
    _save(app, admin, {"WEBHOOK_TIMESTAMP_TOLERANCE": 60, "WEBHOOK_NONCE_TTL": 120})
    # What the next webhook's verifier is built with (PaymentService is built per request).
    service = PaymentService()
    assert (service.webhook_tolerance_seconds, service.webhook_nonce_ttl) == (60, 120)
    assert (service._webhook_signature_verifier._tolerance, service._webhook_signature_verifier._nonce_ttl) == (60, 120)


@pytest.fixture
def click_rate_key(app):
    redis_client = PaymentService().redis_client
    key = RedisKeyspace.webhook_provider_rate("click")
    redis_client.delete(key)
    yield redis_client, key
    redis_client.delete(key)


def test_the_saved_gateway_limit_and_window_are_the_ones_the_webhook_endpoint_enforces(
    app, db, admin, gateways, click_order, click_rate_key
):
    redis_client, key = click_rate_key
    redis_client.set(key, 100, ex=60)
    assert _click_prepare(app, click_order, "960001").get_json()["error"] == 0     # 101 of today's 600

    _save(app, admin, {"PROVIDER_WEBHOOK_GLOBAL_LIMIT": 60, "PROVIDER_WEBHOOK_WINDOW_SECONDS": 30})
    redis_client.delete(key)
    redis_client.set(key, 60)                                    # a counter with no expiry gets the saved window

    refused = _click_prepare(app, click_order, "960002")

    assert refused.status_code == 503, refused.get_data(as_text=True)
    assert refused.get_json() == {"error": "Provider webhook rate limit exceeded", "provider": "click"}
    assert 0 < int(refused.headers["Retry-After"]) <= 30
    assert 0 < redis_client.ttl(key) <= 30

    _reset(app, admin, ["PROVIDER_WEBHOOK_GLOBAL_LIMIT", "PROVIDER_WEBHOOK_WINDOW_SECONDS"])
    assert _click_prepare(app, click_order, "960003").get_json()["error"] == 0     # 62 of 600 again
