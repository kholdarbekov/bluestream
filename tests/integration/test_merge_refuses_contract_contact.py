"""A phone-link merge never deletes a contract's contact (spec 2026-12-15 §9 Q2; plan 2026-12-21 Phase 3, O4, R5).
Today the delete fails on corporate_contracts.user_id NOT NULL and the customer reads "linking failed".
Driven through the routes the customer bot calls (helpers from test_phone_link_refuses_staff)."""

from datetime import UTC, datetime

import pytest

from business_app.models.corporate import CorporateContract, CorporateContractStatus
from business_app.models.user import User
from business_app.services.cross_platform_sync_service import CrossPlatformSyncService
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared.enums import CorporateContractTrackingMode
from tests.integration.reorder_reminder_builders import seed_translations
from tests.integration.staff_departure_builders import every_row
from tests.integration.test_phone_link_refuses_staff import (  # noqa: F401 (sms is a fixture)
    CHECK_PHONE,
    PHONE,
    TELEGRAM_ID,
    _ask_for_the_code,
    _two_customers,
    _type_the_code,
    sms,
)

pytestmark = pytest.mark.integration
CODE = "ACCOUNT_MERGE_CONTRACT"


def _contact_of_an_ended_contract(db, user):
    contract = CorporateContract(
        user_id=user.id,
        contract_number=f"T-{user.id}",
        name="Old office",
        status=CorporateContractStatus.TERMINATED,
        is_active=False,
        currency="UZS",
        start_date=datetime(2025, 1, 1, tzinfo=UTC),
        tracking_mode=CorporateContractTrackingMode.UNITS,
    )
    db.session.add(contract)
    db.session.commit()
    return contract


def test_contact_of_a_terminated_unbound_contract_is_never_merged(db, signed_bot_post, sms):  # noqa: F811 (Focus 4)
    people = _two_customers(db)
    contract = _contact_of_an_ended_contract(db, people.caller)
    offer = signed_bot_post(CHECK_PHONE, {"phone": PHONE, "telegram_id": TELEGRAM_ID}).get_json()["data"]
    before = every_row(db)

    sent = _ask_for_the_code(signed_bot_post)
    merged = CrossPlatformSyncService().auto_link_accounts(people.owner, people.caller, link_type="merge")

    assert offer["can_link"] is False
    assert sent.status_code == 409 and sent.get_json()["error_code"] == CODE
    assert sms == []
    assert (merged["success"], merged["error_code"]) == (False, CODE)
    assert every_row(db) == before
    assert db.session.get(CorporateContract, contract.id).user_id == people.caller.id


def test_a_contract_made_after_the_sms_stops_the_merge(db, signed_bot_post, sms):  # noqa: F811
    people = _two_customers(db)
    assert _ask_for_the_code(signed_bot_post).status_code == 200
    _contact_of_an_ended_contract(db, people.caller)

    response = _type_the_code(signed_bot_post, sms)

    assert response.status_code == 409 and response.get_json()["error_code"] == CODE
    db.session.expire_all()
    assert db.session.get(User, people.caller.id) is not None
    again = _type_the_code(signed_bot_post, sms)
    assert (again.status_code, again.get_json()["error_code"]) == (404, "OTP_EXPIRED")


def test_a_contract_made_while_the_merge_starts_ends_the_link_with_its_sentence(
    db, signed_bot_post, sms, monkeypatch  # noqa: F811
):
    """The verify route's own check passes (the contract arrives a moment later); the merge's check refuses. The route
    ends the link with the merge's sentence (MERGE_REFUSED_FOR_GOOD), never "linking failed", and nothing is merged."""
    people = _two_customers(db)
    seed_translations(db, ["api.auth.error.merge_contract"])
    assert _ask_for_the_code(signed_bot_post).status_code == 200
    _contact_of_an_ended_contract(db, people.caller)
    real = CrossPlatformSyncService.merge_blocked_by_contract
    checked = []

    def the_route_check_passes(absorbed):
        checked.append(absorbed.id)
        return False if len(checked) == 1 else real(absorbed)

    monkeypatch.setattr(CrossPlatformSyncService, "merge_blocked_by_contract", staticmethod(the_route_check_passes))

    response = _type_the_code(signed_bot_post, sms)

    assert checked == [people.caller.id, people.caller.id]  # the route's check, then the merge's own
    body = response.get_json()
    assert response.status_code == 409, body
    assert body["error_code"] == CODE
    assert body["message"] in BACKEND_TRANSLATIONS["api.auth.error.merge_contract"].values()
    db.session.expire_all()
    assert db.session.get(User, people.caller.id) is not None
    again = _type_the_code(signed_bot_post, sms)
    assert (again.status_code, again.get_json()["error_code"]) == (404, "OTP_EXPIRED")


def test_both_merge_sentences_point_to_this_chat_not_to_a_button():
    """They are shown only at the sign-up phone-link step: the bot has taken the keyboard down and a customer with no
    phone has no main menu, so there is no Support button to name. Free text in the chat reaches the Support Inbox."""
    for key in ("api.auth.error.merge_contract", "api.auth.error.merge_staff_account"):
        sentences = BACKEND_TRANSLATIONS[key]
        assert set(sentences) == {"en", "uz", "ru"}, key
        assert "right here in this chat" in sentences["en"], key
        assert "Shu chatga bizga yozing" in sentences["uz"], key
        assert "прямо в этот чат" in sentences["ru"], key
        for sentence in sentences.values():
            assert not [word for word in ("Support", "Поддержк", "bo'limi", "🆘") if word in sentence], (key, sentence)
