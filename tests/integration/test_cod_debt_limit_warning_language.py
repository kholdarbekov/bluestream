"""The COD debt-limit Telegram warning speaks the customer's language and says so'm / сум, never UZS (Task X2).

Real path: `StaffService._notify_customer_cod_debt_limit` -> the real `NotificationService.send_notification`
(language resolution included) -> the Telegram channel. Only the last hop (the Telegram HTTP call) is replaced
by a recorder with the real signature, which renders the template the way the real sender does.
"""

import re
from decimal import Decimal

import pytest

from business_app.models.translation import Translation
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.notification_service import NotificationService
from business_app.services.staff_service import StaffService
from business_app.utils.exceptions import ValidationError
from business_app.utils.translations import get_translation
from scripts.seed_prepayment_translations import PREPAYMENT_TRANSLATIONS
from shared.business_config import COD_ACTIVE_DEBT_LIMIT, COD_DEBT_AMOUNT_THRESHOLD
from tests.unit._scope_money_helpers import delivered_cod_order

pytestmark = pytest.mark.integration

_LIMIT = COD_ACTIVE_DEBT_LIMIT
_SUBJECT_KEY = "telegram.orders.cod_restricted_subject"
_BODY_KEY = "telegram.orders.cod_restricted_push"
_PICKER_KEY = "telegram.orders.cod_restricted_person"
_WORD = {"en": "so'm", "uz": "so'm", "ru": "сум"}


@pytest.fixture
def seeded_copy(db):
    """The seeded rows, as the seed script writes them (the DB is the copy's only home)."""
    for key in (_SUBJECT_KEY, _BODY_KEY, _PICKER_KEY):
        for language, value in PREPAYMENT_TRANSLATIONS[key].items():
            db.session.add(
                Translation(key=key, language=language, value=value, category="telegram", is_active=True)
            )
    db.session.commit()


@pytest.fixture
def sent(monkeypatch):
    """Records what `send_notification` would send, with its real signature.

    The suite's autouse guard already replaces `send_notification` (no real delivery); this recorder replaces
    that stand-in. It resolves the language the way the real method does (the user's stored preference through
    the real `_normalize_language_code`) and renders the override's subject and body for it.
    """
    out = []

    def record(
        self,
        user_id,
        notification_type,
        channels=None,
        template_data=None,
        priority="normal",
        template_override=None,
        campaign_id=None,
        email_headers=None,
        language=None,
    ):
        user = db_user(user_id)
        resolved = self._normalize_language_code(language or getattr(user, "preferred_language", "en"))
        out.append(
            {
                "user_id": user_id,
                "channels": [c.value for c in channels],
                "language": resolved,
                "subject": template_override.get_translated("subject", resolved),
                "body": template_override.get_translated("content", resolved),
            }
        )
        return {"telegram": {"success": True}}

    def db_user(user_id):
        from business_app.models.user import User

        return User.query.get(user_id)

    monkeypatch.setattr(NotificationService, "send_notification", record)
    return out


def _restricted_customer(db, user, language):
    user.telegram_id = 424242
    user.preferred_language = language
    db.session.commit()
    each = Decimal(COD_DEBT_AMOUNT_THRESHOLD) + Decimal("1000.00")
    for _ in range(_LIMIT):
        delivered_cod_order(db, user, total=each)
    return each * _LIMIT


@pytest.mark.parametrize("language", ["en", "uz", "ru"])
def test_the_warning_speaks_the_customers_language(db, sample_user, seeded_copy, sent, language):
    net_total = _restricted_customer(db, sample_user, language)

    StaffService._notify_customer_cod_debt_limit(sample_user.id)

    assert len(sent) == 1
    message = sent[0]
    assert message["language"] == language
    assert message["user_id"] == sample_user.id
    assert message["channels"] == ["telegram"]
    assert message["subject"] == get_translation(_SUBJECT_KEY, language)
    assert message["body"] == get_translation(
        _BODY_KEY,
        language,
        net_debt_total=f"{net_total:,.0f}",
        threshold=f"{COD_DEBT_AMOUNT_THRESHOLD:,.0f}",
    )
    assert _WORD[language] in message["body"]
    # The push has no order or menu beside it, so it is the picker sentence without the card clause.
    assert message["body"] != get_translation(
        _PICKER_KEY,
        language,
        net_debt_total=f"{net_total:,.0f}",
        threshold=f"{COD_DEBT_AMOUNT_THRESHOLD:,.0f}",
    )
    assert not re.search(r"(?i)naqd|наличн|cash|\bCOD\b", message["subject"] + message["body"])
    assert "UZS" not in message["subject"] + message["body"]
    assert "{" not in message["body"]


def test_a_regional_language_code_still_reads_in_its_language(db, sample_user, seeded_copy, sent):
    _restricted_customer(db, sample_user, "uz-UZ")

    StaffService._notify_customer_cod_debt_limit(sample_user.id)

    assert sent[0]["subject"] == get_translation(_SUBJECT_KEY, "uz")


def test_no_warning_without_a_person_restriction(db, sample_user, seeded_copy, sent):
    sample_user.telegram_id = 424242
    db.session.commit()
    for _ in range(_LIMIT):
        delivered_cod_order(db, sample_user, total=Decimal("280.00"))

    StaffService._notify_customer_cod_debt_limit(sample_user.id)

    assert sent == []


# Q-B11b: the English refusal `POST /api/v1/orders/` answers on pay-on-delivery. The web cash rescue shows it as is.
def _post_cash_order(app, headers, product_id, address_id):
    return app.test_client().post(
        "/api/v1/orders/",
        json={
            "items": [{"product_id": product_id, "quantity": 2}],
            "delivery_address_id": address_id,
            "payment_method": "cash",
        },
        headers=headers,
    )


def test_the_person_refusal_offers_card_and_never_names_cash(
    app, db, sample_user, sample_product, user_address, auth_headers
):
    from datetime import UTC, datetime

    from shared import business_config

    sample_user.phone_verified_at = datetime.now(UTC)
    db.session.commit()
    for _ in range(_LIMIT):
        delivered_cod_order(db, sample_user, total=Decimal("6000.00"))

    resp = _post_cash_order(app, auth_headers, sample_product.id, user_address.id)

    assert resp.status_code == 400, resp.get_json()
    body = resp.get_json()
    assert body["message"] == (
        "Pay-on-delivery returns once your open balance of 12,000 so'm is settled "
        f"(limit: {business_config.COD_DEBT_AMOUNT_THRESHOLD:,} so'm). Card payment is ready for this order."
    )
    assert body["data"]["error_code"] == "COD_DEBT_LIMIT_REACHED"
    # `details` is not on the HTTP body (`_refusal_response` sends the code only): read it off the raised refusal.
    with pytest.raises(ValidationError) as refusal:
        CashCollectionService().validate_customer_can_use_cod(sample_user.id)
    assert refusal.value.error_code == "COD_DEBT_LIMIT_REACHED"
    assert refusal.value.details == {
        "debt_total": 12000.0,
        "debt_limit": float(business_config.COD_DEBT_AMOUNT_THRESHOLD),
    }


def test_the_place_refusal_offers_card_and_never_names_cash(
    app, db, sample_user, sample_product, user_address, auth_headers
):
    from datetime import UTC, datetime

    from tests.unit._scope_money_helpers import make_address, make_place_group, make_user

    sample_user.phone_verified_at = datetime.now(UTC)
    db.session.commit()
    first, second = make_user(db), make_user(db)
    first_address, second_address = make_address(db, first), make_address(db, second)
    make_place_group(db, first_address, second_address, user_address)
    delivered_cod_order(db, first, address=first_address, total=Decimal("6000.00"))
    delivered_cod_order(db, second, address=second_address, total=Decimal("6000.00"))

    resp = _post_cash_order(app, auth_headers, sample_product.id, user_address.id)

    assert resp.status_code == 400, resp.get_json()
    body = resp.get_json()
    assert body["message"] == (
        "Pay-on-delivery returns once the 2 open deliveries at this address are settled. "
        "Card payment is ready for this order."
    )
    assert body["data"]["error_code"] == "COD_DEBT_LIMIT_REACHED"
    with pytest.raises(ValidationError) as refusal:
        CashCollectionService().validate_customer_can_use_cod(sample_user.id, delivery_address_id=user_address.id)
    assert refusal.value.error_code == "COD_DEBT_LIMIT_REACHED"
    assert refusal.value.details == {"place_debt_count": 2}
