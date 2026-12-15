"""Settings > Payments > Fiscalization (chunk 2), driven the way the admin UI drives it — `PATCH
/api/v1/admin/settings` (and the Marking codes page's `PUT /api/v1/admin/marking-code-task/config`) with an admin
token — and then through each value's real consumer:

* the admin's "Retry fiscalization" (`POST /api/v1/admin/payments/<id>/fiscalization/retry`) stamps the next fiscal
  receipt (OFD QR) request from CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS and stops asking at
  CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS;
* the same retry calls the Tax Committee with TAX_COMMITTEE_API_TIMEOUT_SECONDS, and utilises codes and waits after
  it by env (TAX_COMMITTEE_UTILISATION_ENABLED / _DELAY_SECONDS) as before: the Marking codes page's fields of the
  same name drive only the proactive pool task (owner decision open);
* the admin Products list (`GET /api/v1/admin/products`) flags "Low labels" from MARKING_CODE_LOW_STOCK_THRESHOLD.

With no override row and no Marking codes row every value is what the code used before. Only external I/O is mocked:
the Click fiscal API and the Tax Committee HTTP calls.
"""

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from flask_jwt_extended import create_access_token

import business_app.services.tax_committee_service as tax_committee_module
from business_app.config.testing import TestingConfig
from business_app.models.app_setting import AppSetting
from business_app.models.marking_code_config import MarkingCodeTaskConfig
from business_app.models.order import OrderItem
from business_app.models.payment import Payment, PaymentFiscalization
from business_app.models.product import ProductFiscalProfile, ProductMarkingCode
from business_app.services.click_payment_provider_service import ClickPaymentProviderService
from business_app.services.payment_fiscalization_service import (
    CLICK_FISCALIZATION_TASK_RETRY_DELAY_SECONDS,
    PaymentFiscalizationService,
)
from business_app.tasks.payment_tasks import process_click_fiscalization_task, process_payment_fiscalization
from shared.enums import FiscalizationStatus, MarkingCodeStatus, PaymentMethod, PaymentStatus, UserStatus

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
MARKING_CODES_PAGE = "/api/v1/admin/marking-code-task/config"
RETRY = "/api/v1/admin/payments/{payment_id}/fiscalization/retry"
PRODUCTS = "/api/v1/admin/products"
# Today's Tax Committee timeout: the config class's own value (env, else 30 s), never what another test left in the
# session app's config.
TODAY_TC_TIMEOUT = TestingConfig.TAX_COMMITTEE_API_TIMEOUT_SECONDS


# --------------------------------------------------------------------------- fixtures and helpers


@pytest.fixture
def admin(app, db, admin_user):
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _client(app):
    return app.test_client(use_cookies=False)


def _save(app, admin, changes):
    response = _client(app).patch(SETTINGS, json={"changes": changes}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _marking_codes_page(app, admin, changes):
    response = _client(app).put(MARKING_CODES_PAGE, json=changes, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _retry(app, admin, payment):
    return _client(app).post(RETRY.format(payment_id=payment.id), headers=admin)


@pytest.fixture
def click_fiscal_context(app, monkeypatch):
    """The Click + Tax Committee configuration fiscalization needs (the session app's config is put back after)."""
    for key, value in {
        "CLICK_SERVICE_ID": "98060",
        "CLICK_SHOP_SERVICE_ID": "98060",
        "CLICK_MERCHANT_ID": "58228",
        "CLICK_SHOP_MERCHANT_ID": "58228",
        "CLICK_SHOP_SECRET_KEY": "click-secret",
        "COMPANY_TIN": "306522134",
        "CLICK_MERCHANT_API_USER_ID": "merchant-user",
        "CLICK_MERCHANT_API_SECRET_KEY": "merchant-secret",
        "TAX_COMMITTEE_API_URL": "https://xtrace.test.uz",
        "TAX_COMMITTEE_BUSINESS_PLACE_ID": "101380",
        "TAX_COMMITTEE_API_TOKEN": "test-tax-token",
        "TAX_COMMITTEE_API_TIMEOUT_SECONDS": TODAY_TC_TIMEOUT,
    }.items():
        monkeypatch.setitem(app.config, key, value)


@pytest.fixture
def click_fiscal_api(monkeypatch):
    """The Click fiscal API (external I/O): it accepts the receipt but the tax office's QR link is not ready yet
    (`submitted_no_qr`), and stays not ready when asked again. Returns the calls it received."""
    calls = []

    def fiscalize_payment(self, payment, payload):
        calls.append(("filed", payment.id))
        return {"status": "submitted_no_qr", "receipt_id": "R-1"}

    def fetch_ofd_data(self, payment):
        calls.append(("receipt asked", payment.id))
        return {"receipt_url": None, "response": {}}

    monkeypatch.setattr(ClickPaymentProviderService, "fiscalize_payment", fiscalize_payment)
    monkeypatch.setattr(ClickPaymentProviderService, "fetch_ofd_data", fetch_ofd_data)
    monkeypatch.setattr(ClickPaymentProviderService, "resolve_click_payment_id", lambda self, payment: 990001)
    return calls


@pytest.fixture
def tax_committee_api(monkeypatch):
    """The Tax Committee (Asl Belgisi) HTTP API (external I/O): the token is valid, every code is RECEIVED and
    utilisation succeeds. Returns every call as `(method, path, timeout)`."""
    calls = []

    class _Response:
        status_code = 200
        text = ""

        def __init__(self, body):
            self._body = body

        def json(self):
            return self._body

    def get(url, headers=None, timeout=None, **kwargs):
        calls.append(("GET", url.split("xtrace.test.uz", 1)[-1], timeout))
        return _Response({"isTinCorrect": True})

    def post(url, headers=None, json=None, timeout=None, **kwargs):
        path = url.split("xtrace.test.uz", 1)[-1]
        calls.append(("POST", path, timeout))
        if "/utilisation" in path:
            return _Response({"reportId": "TC-REPORT-1"})
        return _Response({"results": []})

    monkeypatch.setattr(tax_committee_module.requests, "get", get)
    monkeypatch.setattr(tax_committee_module.requests, "post", post)
    return calls


@pytest.fixture
def fiscal_steps(monkeypatch):
    """Spy on the fiscalization flow's own step log (calls through): `[(step, context)]`."""
    steps = []
    original = PaymentFiscalizationService._log_fiscal_step

    def spy(self, step, *args, **kwargs):
        steps.append((step, kwargs))
        return original(self, step, *args, **kwargs)

    monkeypatch.setattr(PaymentFiscalizationService, "_log_fiscal_step", spy)
    return steps


@pytest.fixture
def paid_click_payment(db, sample_order, sample_product):
    """A completed Click payment for two marked 19 L bottles, two unused marking codes in stock."""
    sample_order.payment_method = PaymentMethod.CLICK
    sample_order.delivery_fee = Decimal("0.00")
    sample_order.subtotal = Decimal("30000.00")
    sample_order.total_amount = Decimal("30000.00")
    sample_product.barcode = "4780012345678"
    db.session.add(
        ProductFiscalProfile(
            product_id=sample_product.id,
            spic="SPIC-19L",
            package_code="PACK-19L",
            units="1213733",
            vat_percent=Decimal("12.00"),
            fiscalization_enabled=True,
            requires_marking_codes=True,
        )
    )
    db.session.flush()
    payment = Payment(
        order_id=sample_order.id,
        user_id=sample_order.user_id,
        payment_method=PaymentMethod.CLICK,
        amount=Decimal("30000.00"),
        currency="UZS",
        status=PaymentStatus.COMPLETED,
        payment_id="click-payment-fiscal-settings",
    )
    db.session.add_all(
        [
            OrderItem(
                order_id=sample_order.id,
                product_id=sample_product.id,
                quantity=2,
                unit_price=Decimal("15000.00"),
                total_price=Decimal("30000.00"),
            ),
            payment,
            *(
                ProductMarkingCode(product_id=sample_product.id, code=code, status=MarkingCodeStatus.AVAILABLE)
                for code in ("MARK-001\x1dV-1", "MARK-002\x1dV-2")
            ),
        ]
    )
    db.session.commit()
    return payment


def _next_retry_in(next_retry_at, before, after):
    """`next_retry_at` (ISO text or datetime) as seconds after the call that stamped it: `(low, high)`."""
    stamped = datetime.fromisoformat(next_retry_at) if isinstance(next_retry_at, str) else next_retry_at
    if stamped.tzinfo is None:
        stamped = stamped.replace(tzinfo=timezone.utc)
    return (stamped - after).total_seconds(), (stamped - before).total_seconds()


# --------------------------------------------------------------------------- zero rows: today's values


def test_with_no_override_every_fiscalization_setting_is_todays_value(app, db, admin):
    rows = {row["key"]: row for row in _client(app).get(SETTINGS, headers=admin).get_json()["data"]["settings"]}
    config = dict(app.config)       # the config classes' own values (env, else the class default)
    expected = {
        "CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS": config["CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS"],
        "CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS": config["CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS"],
        "TAX_COMMITTEE_API_TIMEOUT_SECONDS": config["TAX_COMMITTEE_API_TIMEOUT_SECONDS"],
        # The ProductFiscalService.LOW_STOCK_THRESHOLD literal, moved into the def.
        "MARKING_CODE_LOW_STOCK_THRESHOLD": 10,
    }
    assert {key: rows[key]["effective_value"] for key in expected} == expected
    assert {(rows[key]["group"], rows[key]["section"]) for key in expected} == {("payments", "fiscalization")}
    # Payment-time utilisation stays on env as before (not an admin setting until the owner decides its source).
    assert (config["TAX_COMMITTEE_UTILISATION_ENABLED"], config["TAX_COMMITTEE_UTILISATION_DELAY_SECONDS"]) == (
        TestingConfig.TAX_COMMITTEE_UTILISATION_ENABLED,
        TestingConfig.TAX_COMMITTEE_UTILISATION_DELAY_SECONDS,
    )
    assert "TAX_COMMITTEE_UTILISATION_ENABLED" not in rows
    assert "TAX_COMMITTEE_UTILISATION_DELAY_SECONDS" not in rows
    # The env copies of the Marking codes page's pool fields are gone: that page's row is the one source.
    for gone in (
        "MARKING_CODE_TREND_WINDOW_DAYS",
        "MARKING_CODE_RUNWAY_DAYS",
        "MARKING_CODE_SAFETY_MULTIPLIER",
        "MARKING_CODE_TARGET_MIN",
        "MARKING_CODE_TARGET_MAX",
        "MARKING_CODE_LOW_WATER_RATIO",
        "MARKING_CODE_UTILISATION_BATCH_SIZE",
    ):
        assert gone not in config
        assert gone not in rows


# --------------------------------------------------------------------------- fiscal receipt (OFD QR) re-fetch


@pytest.mark.usefixtures("click_fiscal_context")
def test_the_saved_receipt_wait_and_tries_drive_the_receipt_re_fetch(
    app, db, admin, paid_click_payment, click_fiscal_api, fiscal_steps, monkeypatch
):
    # Utilisation off (env), so this test reaches only the Click side.
    monkeypatch.setitem(app.config, "TAX_COMMITTEE_UTILISATION_ENABLED", False)
    limit_reached = "schedule_ofd_retry_skipped_limit_reached"

    # The admin's "Retry fiscalization": Click files the receipt, its QR link is not ready yet.
    before = datetime.now(timezone.utc)
    response = _retry(app, admin, paid_click_payment)
    after = datetime.now(timezone.utc)
    assert response.status_code == 200, response.get_data(as_text=True)
    fiscalization = response.get_json()["data"]["fiscalization"]
    assert fiscalization["provider_status"] == "submitted_no_qr"
    low, high = _next_retry_in(fiscalization["next_retry_at"], before, after)
    assert low <= 300 <= high + 1           # zero rows: today's 300 s
    assert limit_reached not in [step for step, _ in fiscal_steps]

    _save(
        app,
        admin,
        {"CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS": 900, "CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS": 2},
    )
    fiscal_steps.clear()

    # The re-fetch the worker runs when that wait is over: still no QR link.
    before = datetime.now(timezone.utc)
    process_click_fiscalization_task(paid_click_payment.id)
    after = datetime.now(timezone.utc)

    db.session.expire_all()
    record = PaymentFiscalization.query.filter_by(payment_id=paid_click_payment.id).one()
    assert (record.provider_status, record.attempts) == ("submitted_no_qr", 2)
    low, high = _next_retry_in(record.next_retry_at, before, after)
    assert low <= 900 <= high + 1
    # Two tries in all, so the receipt is not asked for again automatically.
    assert [context["retry_limit"] for step, context in fiscal_steps if step == limit_reached] == [2]
    assert click_fiscal_api == [("filed", paid_click_payment.id), ("receipt asked", paid_click_payment.id)]


@pytest.mark.usefixtures("click_fiscal_context")
def test_a_failed_receipt_shows_admins_the_retry_the_worker_really_makes(
    app, db, admin, paid_click_payment, monkeypatch
):
    """Click's fiscal API fails: the worker's run retries after its tasks' retry delay, and the "next retry" the admin
    API shows is that same delay (it said 5 minutes while the retry came after 60 s)."""
    monkeypatch.setitem(app.config, "TAX_COMMITTEE_UTILISATION_ENABLED", False)

    def click_fiscal_api_down(self, payment, payload):
        raise RuntimeError("Click fiscal API unavailable")

    monkeypatch.setattr(ClickPaymentProviderService, "fiscalize_payment", click_fiscal_api_down)
    monkeypatch.setattr(ClickPaymentProviderService, "resolve_click_payment_id", lambda self, payment: 990001)

    before = datetime.now(timezone.utc)
    with pytest.raises(RuntimeError, match="Click fiscal API unavailable"):     # what the worker retries on
        process_click_fiscalization_task(paid_click_payment.id)
    after = datetime.now(timezone.utc)

    db.session.expire_all()
    # What the admin Orders page reads for the order's fiscal receipt.
    shown = _client(app).get(f"/api/v1/admin/orders/{paid_click_payment.order_id}", headers=admin)
    assert shown.status_code == 200, shown.get_data(as_text=True)
    fiscalization = shown.get_json()["data"]["order"]["fiscalization"]
    assert fiscalization["status"] == FiscalizationStatus.FAILED.value
    low, high = _next_retry_in(fiscalization["next_retry_at"], before, after)
    assert low - 1 <= CLICK_FISCALIZATION_TASK_RETRY_DELAY_SECONDS <= high + 1
    # Both registered fiscalization tasks retry after that same delay.
    delays = {task.default_retry_delay for task in (process_click_fiscalization_task, process_payment_fiscalization)}
    assert delays == {CLICK_FISCALIZATION_TASK_RETRY_DELAY_SECONDS} == {60}


def test_a_receipt_wait_below_the_minimum_is_refused(app, db, admin):
    response = _client(app).patch(
        SETTINGS, json={"changes": {"CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS": 10}}, headers=admin
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    assert "CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS" in response.get_json()["data"]["errors"]
    assert AppSetting.query.count() == 0


@pytest.mark.parametrize(
    "changes, refused_key",
    [
        # 0 and 1 behaved the same (the first sending already counts), so 1 is the floor.
        ({"CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS": 0}, "CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS"),
        # Checkout and the admin's "Retry fiscalization" call the Tax Committee while the page waits (60 s).
        ({"TAX_COMMITTEE_API_TIMEOUT_SECONDS": 51}, "TAX_COMMITTEE_API_TIMEOUT_SECONDS"),
        # A day or more can never sit under the longest "re-sent after" (1440 min).
        ({"CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS": 86400}, "CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS"),
    ],
)
def test_a_fiscalization_value_out_of_its_range_is_refused(app, db, admin, changes, refused_key):
    response = _client(app).patch(SETTINGS, json={"changes": changes}, headers=admin)

    assert response.status_code == 400, response.get_data(as_text=True)
    assert set(response.get_json()["data"]["errors"]) == {refused_key}
    assert AppSetting.query.count() == 0


def test_the_longest_receipt_wait_is_offered_with_the_longest_re_send_time(app, db, admin):
    _save(
        app, admin, {"CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS": 86340, "PAYMENT_FISCALIZATION_STALE_MINUTES": 1440}
    )
    _save(app, admin, {"CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS": 1, "TAX_COMMITTEE_API_TIMEOUT_SECONDS": 50})


# --------------------------------------------------------------------------- Tax Committee: utilisation + API timeout


@pytest.mark.usefixtures("click_fiscal_context")
def test_with_no_marking_codes_row_fiscalization_utilises_and_waits_as_before_and_writes_no_row(
    app, db, admin, paid_click_payment, click_fiscal_api, tax_committee_api
):
    assert MarkingCodeTaskConfig.query.count() == 0

    before = datetime.now(timezone.utc)
    response = _retry(app, admin, paid_click_payment)
    after = datetime.now(timezone.utc)

    assert response.status_code == 200, response.get_data(as_text=True)
    fiscalization = response.get_json()["data"]["fiscalization"]
    # Codes utilised now, so the receipt waits today's 120 s before it goes to Click.
    assert fiscalization["status"] == FiscalizationStatus.PENDING.value
    low, high = _next_retry_in(fiscalization["next_retry_at"], before, after)
    assert low - 1 <= 120 <= high + 1
    assert click_fiscal_api == []
    assert ("POST", "/api/utilisation?productGroup=water", TODAY_TC_TIMEOUT) in tax_committee_api
    # The read is side-effect free: it never seeds the Marking codes row mid-fiscalization.
    assert MarkingCodeTaskConfig.query.count() == 0


@pytest.mark.usefixtures("click_fiscal_context")
def test_the_env_wait_not_the_marking_codes_page_and_the_saved_api_timeout_are_what_fiscalization_uses(
    app, db, admin, paid_click_payment, click_fiscal_api, tax_committee_api, monkeypatch
):
    # The Marking codes page's wait drives only the proactive pool task, as before.
    _marking_codes_page(app, admin, {"tc_utilisation_delay_seconds": 30})
    monkeypatch.setitem(app.config, "TAX_COMMITTEE_UTILISATION_DELAY_SECONDS", 600)
    _save(app, admin, {"TAX_COMMITTEE_API_TIMEOUT_SECONDS": 7})

    before = datetime.now(timezone.utc)
    response = _retry(app, admin, paid_click_payment)
    after = datetime.now(timezone.utc)

    assert response.status_code == 200, response.get_data(as_text=True)
    fiscalization = response.get_json()["data"]["fiscalization"]
    assert fiscalization["status"] == FiscalizationStatus.PENDING.value
    low, high = _next_retry_in(fiscalization["next_retry_at"], before, after)
    assert low - 1 <= 600 <= high + 1
    assert tax_committee_api and {timeout for _, _, timeout in tax_committee_api} == {7}


@pytest.mark.usefixtures("click_fiscal_context")
def test_the_marking_codes_page_switch_leaves_payment_time_utilisation_on(
    app, db, admin, paid_click_payment, click_fiscal_api, tax_committee_api
):
    _marking_codes_page(app, admin, {"tc_utilisation_enabled": False})

    response = _retry(app, admin, paid_click_payment)

    assert response.status_code == 200, response.get_data(as_text=True)
    # As before: env decides at payment time, so the codes are still utilised and the receipt waits.
    assert response.get_json()["data"]["fiscalization"]["status"] == FiscalizationStatus.PENDING.value
    assert ("POST", "/api/utilisation?productGroup=water", TODAY_TC_TIMEOUT) in tax_committee_api
    assert click_fiscal_api == []


@pytest.mark.usefixtures("click_fiscal_context")
def test_switching_utilisation_off_in_env_stops_fiscalization_calling_the_tax_committee(
    app, db, admin, paid_click_payment, click_fiscal_api, tax_committee_api, monkeypatch
):
    monkeypatch.setitem(app.config, "TAX_COMMITTEE_UTILISATION_ENABLED", False)

    response = _retry(app, admin, paid_click_payment)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()["data"]["fiscalization"]["status"] == FiscalizationStatus.COMPLETED.value
    assert tax_committee_api == []
    assert click_fiscal_api == [("filed", paid_click_payment.id)]


# --------------------------------------------------------------------------- low marking-code warning


def test_the_saved_low_code_threshold_is_the_products_page_low_labels_flag(app, db, admin, sample_product):
    sample_product.min_stock_level = 0
    db.session.add(
        ProductFiscalProfile(
            product_id=sample_product.id,
            spic="SPIC-19L",
            package_code="PACK-19L",
            units="1213733",
            vat_percent=Decimal("12.00"),
            fiscalization_enabled=True,
            requires_marking_codes=True,
        )
    )
    db.session.add_all(
        ProductMarkingCode(product_id=sample_product.id, code=f"LOW-{n}\x1dV", status=MarkingCodeStatus.AVAILABLE)
        for n in range(4)
    )
    db.session.commit()

    def flag():
        response = _client(app).get(PRODUCTS, headers=admin)
        assert response.status_code == 200, response.get_data(as_text=True)
        row = next(item for item in response.get_json()["data"]["items"] if item["id"] == sample_product.id)
        return row["marking_codes_low_stock"], row["marking_codes_low_stock_threshold"]

    assert flag() == (True, 10)                 # zero rows: 4 codes < today's 10

    _save(app, admin, {"MARKING_CODE_LOW_STOCK_THRESHOLD": 3})
    assert flag() == (False, 3)

    sample_product.min_stock_level = 5          # the product's own minimum wins when higher
    db.session.commit()
    assert flag() == (True, 5)
