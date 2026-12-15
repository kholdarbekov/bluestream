"""Company legal identity on the admin Settings page (spec 2026-12-13, group `company`): COMPANY_LEGAL_NAME and
COMPANY_TIN, saved through PATCH /api/v1/admin/settings the way the admin UI saves them, then read by their real
consumers: the website's Organization JSON-LD, the payment fiscalization diagnosis, and the Click receipt's
CommissionInfo. With no row, each consumer reads exactly what it read before (the config class / .env).
"""

import json
import re
from decimal import Decimal

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.app_setting import AppSetting
from business_app.models.payment import Payment
from business_app.services.payment_fiscalization_service import PaymentFiscalizationService
from business_app.utils.exceptions import ValidationError
from shared.enums import PaymentMethod, PaymentStatus, UserStatus
from shared.settings import get_setting

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
TIN_ERROR = "Must be the company's 9-digit TIN (STIR), such as 123456789"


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


def _organization(app):
    """The Organization JSON-LD block of the public /contact page, as search engines and AI assistants read it."""
    response = _client(app).get("/contact")
    assert response.status_code == 200
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', response.get_data(as_text=True),
                            re.S):
        data = json.loads(block)
        if data.get("@type") == "Organization":
            return data
    raise AssertionError("no Organization JSON-LD on /contact")


@pytest.fixture
def click_payment(db, sample_user):
    payment = Payment(
        user_id=sample_user.id,
        payment_method=PaymentMethod.CLICK,
        amount=Decimal("33000.00"),
        currency="UZS",
        status=PaymentStatus.COMPLETED,
        payment_id="click-legal-identity-test",
    )
    db.session.add(payment)
    db.session.commit()
    return payment


def _tin_issues(payment):
    """The TIN issues of the fiscalization diagnosis GET /admin/payments/<id> shows (that route cannot be driven here:
    it fails to JSON-serialize the payment's enums, a separate pre-existing bug), so its own service call."""
    issues = PaymentFiscalizationService().diagnose_fiscalization_gap(payment)["issues"]
    return [issue for issue in issues if issue.endswith("company_tin")]


def test_the_legal_name_in_the_sites_structured_data_follows_the_setting(app, db, admin):
    # No row: what the config class (.env) says today; empty leaves legalName out.
    before = app.config["COMPANY_LEGAL_NAME"]
    assert get_setting("COMPANY_LEGAL_NAME") == before
    assert _organization(app).get("legalName") == (before or None)

    saved = _patch(app, admin, {"COMPANY_LEGAL_NAME": "  OOO Test Legal  "})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == []
    assert _organization(app)["legalName"] == "OOO Test Legal"

    assert _patch(app, admin, {"COMPANY_LEGAL_NAME": ""}).status_code == 200
    assert "legalName" not in _organization(app)

    assert _client(app).post(RESET, json={"keys": ["COMPANY_LEGAL_NAME"]}, headers=admin).status_code == 200
    assert _organization(app).get("legalName") == (before or None)


@pytest.mark.parametrize("tin", ["", "   ", "12345678", "1234567890", "12345678A", "123 456 789"])
def test_a_tin_that_is_not_nine_digits_is_refused_and_nothing_is_saved(app, db, admin, tin):
    before = app.config["COMPANY_TIN"]

    response = _patch(app, admin, {"COMPANY_TIN": tin})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"] == {"COMPANY_TIN": TIN_ERROR}
    assert AppSetting.query.count() == 0
    assert get_setting("COMPANY_TIN") == before


def test_the_saved_tin_is_the_one_click_receipts_and_the_fiscal_diagnosis_use(app, db, admin, click_payment,
                                                                              monkeypatch):
    # A mistyped .env value: the diagnosis flags it and the Click receipt refuses to build, as today.
    monkeypatch.setitem(app.config, "COMPANY_TIN", "12345")
    assert _tin_issues(click_payment) == ["invalid_company_tin"]
    with pytest.raises(ValidationError, match="9-digit"):
        PaymentFiscalizationService._build_commission_info(click_payment)

    saved = _patch(app, admin, {"COMPANY_TIN": " 306522134 "})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    row = next(r for r in _client(app).get(SETTINGS, headers=admin).get_json()["data"]["settings"]
               if r["key"] == "COMPANY_TIN")
    assert (row["override_value"], row["source"], row["warning"] is not None) == ("306522134", "override", True)

    assert _tin_issues(click_payment) == []
    assert PaymentFiscalizationService._build_commission_info(click_payment) == {"TIN": "306522134"}

    # Resetting onto the mistyped .env value is refused (the rule runs on the value the reset leaves): receipts keep
    # the saved TIN.
    refused = _client(app).post(RESET, json={"keys": ["COMPANY_TIN"]}, headers=admin)
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["errors"] == {"COMPANY_TIN": TIN_ERROR}
    assert _tin_issues(click_payment) == []

    # Once .env holds a valid TIN, reset returns to it.
    monkeypatch.setitem(app.config, "COMPANY_TIN", "123456789")
    assert _client(app).post(RESET, json={"keys": ["COMPANY_TIN"]}, headers=admin).status_code == 200
    assert PaymentFiscalizationService._build_commission_info(click_payment) == {"TIN": "123456789"}


def test_the_retired_mail_and_pinfl_keys_are_gone(app):
    # Brevo sends every email; the Flask-Mail transport keys and COMPANY_PINFL had no reader.
    retired = ("MAIL_SERVER", "MAIL_PORT", "MAIL_USE_TLS", "MAIL_USERNAME", "MAIL_PASSWORD", "MAIL_BACKEND",
               "MAIL_FILE_PATH", "MAIL_SUBJECT_PREFIX", "MAIL_SUPPRESS_SEND", "COMPANY_PINFL")
    assert [key for key in retired if key in app.config] == []
    assert "mail" not in app.extensions
