"""Settings > Payments: the side-effect repair sweep's reach and the marking-code shelf life (chunk 5), driven the way
the admin UI drives them — `PATCH /api/v1/admin/settings` with an admin token — and then through each value's real
consumer:

* PAYMENT_SIDE_EFFECT_SWEEP_DAYS / PAYMENT_FISCALIZATION_STALE_MINUTES: the 15-minute Celery task
  `reconcile_completed_payment_side_effects` re-files a lost receipt only for payments inside the window, and re-sends
  an unfinished one only when it has not moved for the stale time. The stale time must stay longer than the fiscal
  receipt re-ask wait (CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS), or the sweep would re-send a receipt that is
  waiting for its scheduled re-ask.
* TAX_COMMITTEE_DEFAULT_EXPIRE_DAYS: the admin's "Retry fiscalization" utilises the codes with the Tax Committee and
  reports this shelf life for a product with none of its own.

With no override row every value is what the code used before (7 days, 30 minutes, 180 days). Only external I/O is
mocked: Celery dispatch, the Click fiscal API and the Tax Committee HTTP calls.
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import business_app.services.tax_committee_service as tax_committee_module
from business_app.models.app_setting import AppSetting
from business_app.models.payment import PaymentFiscalization
from business_app.models.product import Product
from business_app.services.payment_service import PaymentService
from business_app.tasks import payment_tasks
from business_app.tasks.payment_tasks import reconcile_completed_payment_side_effects
from shared.enums import FiscalizationStatus, PaymentStatus
from shared.settings import get_setting
from tests.integration.payment_builders import seed_click_payment
from tests.integration.test_payment_fiscal_settings_api import (  # noqa: F401  (fixtures)
    _client,
    _retry,
    _save,
    admin,
    click_fiscal_api,
    click_fiscal_context,
    paid_click_payment,
)

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"


def _patch(app, admin, changes):
    return _client(app).patch(SETTINGS, json={"changes": changes}, headers=admin)


# --------------------------------------------------------------------------- zero rows


def test_with_no_override_the_new_payment_settings_are_todays_values(app, db, admin):
    rows = {row["key"]: row for row in _client(app).get(SETTINGS, headers=admin).get_json()["data"]["settings"]}
    config = dict(app.config)       # the config classes' own values (env, else the class default)
    expected = {
        "PRE_PAYMENT_UTILISATION_WAIT_SECONDS": (config["PRE_PAYMENT_UTILISATION_WAIT_SECONDS"], "fiscalization"),
        "TAX_COMMITTEE_DEFAULT_EXPIRE_DAYS": (180, "fiscalization"),
        "PAYMENT_SIDE_EFFECT_SWEEP_DAYS": (7, "recovery"),
        "PAYMENT_FISCALIZATION_STALE_MINUTES": (30, "recovery"),
    }
    assert {key: (rows[key]["effective_value"], rows[key]["section"]) for key in expected} == expected
    assert config["PRE_PAYMENT_UTILISATION_WAIT_SECONDS"] == 45
    assert {rows[key]["group"] for key in expected} == {"payments"}


# --------------------------------------------------------------------------- the repair sweep


@pytest.fixture
def sweep_calls(monkeypatch):
    """Celery dispatch is external I/O: record what the sweep would queue instead."""
    calls = {"filed": [], "re-sent": [], "confirmed": []}
    monkeypatch.setattr(PaymentService, "queue_click_fiscalization", lambda self, pid: calls["filed"].append(pid))
    monkeypatch.setattr(
        PaymentService, "dispatch_payment_confirmation", lambda self, p: calls["confirmed"].append(p.id) or True
    )
    monkeypatch.setattr(
        payment_tasks.process_click_fiscalization_task, "delay", lambda pid, *a, **k: calls["re-sent"].append(pid)
    )
    return calls


def _completed_click_payment(db, order, *, paid_ago):
    payment = seed_click_payment(db, order, f"PAY_SWEEP_{int(paid_ago.total_seconds())}")
    payment.status = PaymentStatus.COMPLETED
    payment.paid_at = datetime.now(timezone.utc) - paid_ago
    db.session.commit()
    return payment


def test_the_saved_window_is_how_far_back_the_sweep_repairs(app, db, admin, sample_order, sweep_calls):
    payment = _completed_click_payment(db, sample_order, paid_ago=timedelta(days=10))

    reconcile_completed_payment_side_effects.run()
    assert sweep_calls["filed"] == []                   # zero rows: 10 days is outside today's 7

    _save(app, admin, {"PAYMENT_SIDE_EFFECT_SWEEP_DAYS": 14})
    counts = reconcile_completed_payment_side_effects.run()
    assert sweep_calls["filed"] == [payment.id]
    assert counts["scanned"] == 1

    sweep_calls["filed"].clear()
    assert _client(app).post(RESET, json={"keys": ["PAYMENT_SIDE_EFFECT_SWEEP_DAYS"]}, headers=admin).status_code == 200
    reconcile_completed_payment_side_effects.run()
    assert sweep_calls["filed"] == []


def test_the_saved_stale_time_decides_when_an_unfinished_receipt_is_re_sent(
    app, db, admin, sample_order, sweep_calls
):
    payment = _completed_click_payment(db, sample_order, paid_ago=timedelta(hours=1))
    untouched_for = timedelta(minutes=20)
    db.session.add(
        PaymentFiscalization(
            payment_id=payment.id,
            status=FiscalizationStatus.PENDING,
            created_at=datetime.now(timezone.utc) - untouched_for,
            updated_at=datetime.now(timezone.utc) - untouched_for,
        )
    )
    db.session.commit()

    reconcile_completed_payment_side_effects.run()
    assert sweep_calls["re-sent"] == []                 # zero rows: 20 minutes is not yet today's 30

    _save(app, admin, {"PAYMENT_FISCALIZATION_STALE_MINUTES": 15})
    reconcile_completed_payment_side_effects.run()
    assert sweep_calls["re-sent"] == [payment.id]


def test_the_stale_time_must_stay_longer_than_the_receipt_re_ask_wait(app, db, admin):
    message = "Must be longer than the wait before asking again for the fiscal receipt"
    assert dict(app.config)["CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS"] == 300

    # Saving only the re-ask wait re-checks the stale time's rule (depends_on).
    refused = _patch(app, admin, {"CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS": 3600})
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["errors"] == {"PAYMENT_FISCALIZATION_STALE_MINUTES": message}

    # A stale time at or under 300 s is refused too.
    refused = _patch(app, admin, {"PAYMENT_FISCALIZATION_STALE_MINUTES": 5})
    assert refused.status_code == 400
    assert "PAYMENT_FISCALIZATION_STALE_MINUTES" in refused.get_json()["data"]["errors"]
    assert AppSetting.query.count() == 0

    _save(app, admin, {"CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS": 3600, "PAYMENT_FISCALIZATION_STALE_MINUTES": 90})
    assert get_setting("PAYMENT_FISCALIZATION_STALE_MINUTES") == 90
    assert app.config["CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS"] == 3600


# --------------------------------------------------------------------------- shelf life sent to the Tax Committee


@pytest.fixture
def utilisation_bodies(monkeypatch):
    """The Tax Committee HTTP API (external I/O): token valid, codes RECEIVED, utilisation accepted. Returns the JSON
    bodies of the utilisation calls."""
    bodies = []

    class _Response:
        status_code = 200
        text = ""

        def __init__(self, body):
            self._body = body

        def json(self):
            return self._body

    def get(url, headers=None, timeout=None, **kwargs):
        return _Response({"isTinCorrect": True})

    def post(url, headers=None, json=None, timeout=None, **kwargs):
        if "/utilisation" in url:
            bodies.append(json)
            return _Response({"reportId": "TC-REPORT-1"})
        return _Response({"results": []})

    monkeypatch.setattr(tax_committee_module.requests, "get", get)
    monkeypatch.setattr(tax_committee_module.requests, "post", post)
    return bodies


def _reported_shelf_life_days(body) -> int:
    produced = datetime.fromisoformat(body["productionDate"])
    expires = datetime.fromisoformat(body["expirationDate"])
    return (expires - produced).days


@pytest.mark.usefixtures("click_fiscal_context")
def test_the_saved_shelf_life_is_reported_for_a_product_without_its_own(
    app, db, admin, sample_product, paid_click_payment, click_fiscal_api, utilisation_bodies
):
    sample_product.expire_days = None
    db.session.commit()

    _save(app, admin, {"TAX_COMMITTEE_DEFAULT_EXPIRE_DAYS": 365})
    response = _retry(app, admin, paid_click_payment)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert [_reported_shelf_life_days(body) for body in utilisation_bodies] == [365]


@pytest.mark.usefixtures("click_fiscal_context")
def test_with_no_override_a_product_without_its_own_reports_180_days(
    app, db, admin, sample_product, paid_click_payment, click_fiscal_api, utilisation_bodies
):
    sample_product.expire_days = None
    db.session.commit()

    response = _retry(app, admin, paid_click_payment)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert [_reported_shelf_life_days(body) for body in utilisation_bodies] == [180]
    assert utilisation_bodies[0]["productionDate"].endswith("+05:00")
    assert datetime.fromisoformat(utilisation_bodies[0]["productionDate"]).date() == datetime.now(
        ZoneInfo("Asia/Tashkent")
    ).date()


@pytest.mark.usefixtures("click_fiscal_context")
def test_a_products_own_shelf_life_wins_over_the_saved_one(
    app, db, admin, sample_product, paid_click_payment, click_fiscal_api, utilisation_bodies
):
    sample_product.expire_days = 90
    db.session.commit()

    _save(app, admin, {"TAX_COMMITTEE_DEFAULT_EXPIRE_DAYS": 365})
    response = _retry(app, admin, paid_click_payment)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert [_reported_shelf_life_days(body) for body in utilisation_bodies] == [90]


def test_a_product_created_without_a_shelf_life_stores_the_saved_one(app, db, admin, sample_category):
    def created():
        product = Product(
            name=f"Shelf life {datetime.now().timestamp()}", base_price=1000, category_id=sample_category.id
        )
        db.session.add(product)
        db.session.commit()
        return product.expire_days

    assert created() == 180                             # zero rows: the old column default
    _save(app, admin, {"TAX_COMMITTEE_DEFAULT_EXPIRE_DAYS": 400})
    assert created() == 400
