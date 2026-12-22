"""A phone link never merges a staff account (spec 2026-12-16 remove-from-staff; owner decision 2026-12-17).

The customer bot's phone link deletes the Telegram caller's account and gives its Telegram to the account that owns the
phone. Neither may be staff now. The deleted one, the caller, may not be named by a departure either (former staff, or
the one who removed or brought back a person): that record holds on to the account. The kept one may: a former staff
member claims their own account by phone (spec §5.5, §7.9).

Driven through the routes the bot calls, signed as it signs them: POST /auth/check-phone-availability (the offer),
/auth/link-phone-account/send-otp and /auth/link-phone-account/verify. Only the SMS gateway is mocked. The last tests
are REAL POSTGRES: an admin gives a role, through the Users page's route, while the merge runs.
"""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from business_app.models.delivery import DeliveryPerson
from business_app.models.notification import Notification
from business_app.models.order import Order
from business_app.models.staff_departure import StaffDeparture
from business_app.models.user import User, UserAddress
from business_app.services.cross_platform_sync_service import CrossPlatformSyncService, cross_platform_sync_service
from business_app.services.staff_service import StaffService
from business_app.utils.bot_webhook import _get_webhook_signature
from business_app.utils.constants import NotificationChannel
from business_app.utils.password_security import hash_password
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared.enums import UserRole, UserStatus, UserType
from tests.integration.driver_counter_builders import use_suite_redis
from tests.integration.pg_race_harness import admin_bearer, double_tap, make_user, tables_waited_on
from tests.integration.reorder_reminder_builders import seed_translations
from tests.integration.staff_departure_builders import every_row, make_departure, remove_from_staff, stop_of
from tests.integration.trip_unit_builders import trip_driver

pytestmark = pytest.mark.integration

CHECK_PHONE = "/api/v1/auth/check-phone-availability"
SEND_OTP = "/api/v1/auth/link-phone-account/send-otp"
VERIFY = "/api/v1/auth/link-phone-account/verify"
BULK_ACTIONS = "/api/v1/admin/bulk-actions"

TELEGRAM_ID = 777000222
PHONE = "+998901117799"
CODE = "ACCOUNT_MERGE_STAFF"
TEXT = "api.auth.error.merge_staff_account"
LEFT_AT = datetime(2026, 12, 1, 9, tzinfo=UTC)


@pytest.fixture
def sms(monkeypatch):
    """Every verification SMS the backend sends."""
    sent = []

    def _sms_task(user_id, otp_code, phone_number=None):
        sent.append({"user_id": user_id, "otp": otp_code, "phone": phone_number})
        return {"success": True}  # the provider took it, as the real task answers

    monkeypatch.setattr("business_app.services.auth_service.send_verification_sms_task", _sms_task)
    return sent


def _account(db, name, **fields) -> User:
    user = User(
        **{
            "email": f"{name.lower()}@example.com",
            "password_hash": hash_password("TestPassword123!"),
            "first_name": name,
            "last_name": "Test",
            "user_type": UserType.INDIVIDUAL,
            "role": UserRole.CUSTOMER,
            "status": UserStatus.ACTIVE,
            "is_verified": True,
            "created_at": datetime.now(UTC),
            **fields,
        }
    )
    db.session.add(user)
    db.session.commit()
    return user


def _two_customers(db, *, caller_phone=None) -> SimpleNamespace:
    """The account that owns the phone, and the bot account that shares the number."""
    return SimpleNamespace(
        owner=_account(db, "Owner", phone=PHONE, registration_source="web"),
        caller=_account(db, "Caller", phone=caller_phone, telegram_id=str(TELEGRAM_ID), registration_source="telegram"),
    )


def _driver_by_staff_roles(db, person):
    person.staff_roles = ["delivery_driver"]


def _with_role(role):
    def give(db, person):
        person.role = role

    return give


def _boss(db) -> User:
    return _account(db, "Boss", phone="+998901117711")  # PostgreSQL's schema asks every account for a phone


def _aziz(db) -> User:
    return _account(db, "Aziz", phone="+998901117722")


def _former_staff(db, person):
    make_departure(db, person, actor=_boss(db), left_at=LEFT_AT)


def _once_left_and_returned(db, person):
    make_departure(db, person, actor=_boss(db), left_at=LEFT_AT, returned_at=LEFT_AT + timedelta(days=3))


def _once_removed_somebody(db, person):
    make_departure(db, _aziz(db), actor=person, left_at=LEFT_AT)


def _once_brought_somebody_back(db, person):
    row = make_departure(db, _aziz(db), actor=_boss(db), left_at=LEFT_AT, returned_at=LEFT_AT + timedelta(days=3))
    row.returned_by_user_id = person.id


# What makes the person staff now. Every one is an active account.
STAFF_NOW = {
    "driver by staff_roles only": _driver_by_staff_roles,
    "operator by role": _with_role(UserRole.OPERATOR),
    "manager": _with_role(UserRole.MANAGER),
    "admin": _with_role(UserRole.ADMIN),
}
# What ties a customer account to a departure. Every one is an active customer.
NAMED_BY_A_DEPARTURE = {
    "former staff": _former_staff,
    "left and returned": _once_left_and_returned,
    "removed somebody": _once_removed_somebody,
    "brought somebody back": _once_brought_somebody_back,
}
KINDS = {**STAFF_NOW, **NAMED_BY_A_DEPARTURE}
# Staff now refuses on either side; a departure refuses only on the side the merge deletes, the caller's.
REFUSED = [(kind, side) for kind in STAFF_NOW for side in ("owner", "caller")]
REFUSED += [(kind, "caller") for kind in NAMED_BY_A_DEPARTURE]
every_refused_account = pytest.mark.parametrize(
    ("kind", "side"), REFUSED, ids=[f"{kind} as the {side}" for kind, side in REFUSED]
)
on_either_side = pytest.mark.parametrize("side", ["owner", "caller"])


def _make(db, kind, person):
    KINDS[kind](db, person)
    db.session.commit()


def _ask_for_the_code(post):
    return post(SEND_OTP, {"telegram_id": TELEGRAM_ID, "phone": PHONE})


def _type_the_code(post, sms):
    return post(VERIFY, {"telegram_id": TELEGRAM_ID, "otp": sms[-1]["otp"]})


def _assert_refused(response):
    assert response.status_code == 409, response.get_json()
    assert response.get_json()["error_code"] == CODE
    assert response.get_json()["message"] in BACKEND_TRANSLATIONS[TEXT].values()


# --------------------------------------------------------------------------- the offer, the SMS, the code


@every_refused_account
def test_no_sms_for_a_staff_account(db, signed_bot_post, sms, kind, side):
    people = _two_customers(db)
    _make(db, kind, getattr(people, side))
    seed_translations(db, [TEXT])
    before = every_row(db)

    response = _ask_for_the_code(signed_bot_post)

    _assert_refused(response)
    assert sms == []
    assert every_row(db) == before


@every_refused_account
def test_the_offer_is_not_made(db, signed_bot_post, kind, side):
    people = _two_customers(db)
    _make(db, kind, getattr(people, side))

    response = signed_bot_post(CHECK_PHONE, {"phone": PHONE, "telegram_id": TELEGRAM_ID})

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"] == {"available": False, "can_link": False, "existing_user_masked": None}


@every_refused_account
def test_a_role_given_after_the_sms_stops_the_merge(db, signed_bot_post, sms, kind, side):
    """Nothing is written, not even that the phone was proved, and the link request is gone."""
    people = _two_customers(db)
    seed_translations(db, [TEXT])
    assert _ask_for_the_code(signed_bot_post).status_code == 200
    _make(db, kind, getattr(people, side))
    before = every_row(db)

    response = _type_the_code(signed_bot_post, sms)

    _assert_refused(response)
    assert every_row(db) == before
    again = _type_the_code(signed_bot_post, sms)
    assert (again.status_code, again.get_json()["error_code"]) == (404, "OTP_EXPIRED")


def test_two_customers_still_merge(db, signed_bot_post, sms):
    people = _two_customers(db)
    owner_id, caller_id = people.owner.id, people.caller.id
    offer = signed_bot_post(CHECK_PHONE, {"phone": PHONE, "telegram_id": TELEGRAM_ID}).get_json()["data"]
    assert (offer["can_link"], offer["existing_user_masked"]["registration_source"]) == (True, "web")
    assert _ask_for_the_code(signed_bot_post).status_code == 200

    response = _type_the_code(signed_bot_post, sms)

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"]["user"]["id"] == owner_id
    db.session.expire_all()
    assert db.session.get(User, caller_id) is None
    assert db.session.get(User, owner_id).telegram_id == str(TELEGRAM_ID)


def _claim(post, sms, owner_id, caller_id):
    """The customer bot's whole phone link, as the caller: the offer, the code, the merge. The owner is kept."""
    offer = post(CHECK_PHONE, {"phone": PHONE, "telegram_id": TELEGRAM_ID})
    assert offer.status_code == 200, offer.get_json()
    assert offer.get_json()["data"]["can_link"] is True
    assert _ask_for_the_code(post).status_code == 200
    response = _type_the_code(post, sms)
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"]["user"]["id"] == owner_id


@pytest.mark.parametrize("kind", NAMED_BY_A_DEPARTURE)
def test_a_departure_on_the_kept_account_does_not_stop_the_claim(db, signed_bot_post, sms, kind):
    """The phone's owner left staff, or once removed somebody: the merge keeps that account, and its departure row."""
    people = _two_customers(db)
    owner_id, caller_id = people.owner.id, people.caller.id
    _make(db, kind, people.owner)

    _claim(signed_bot_post, sms, owner_id, caller_id)

    db.session.expire_all()
    assert db.session.get(User, caller_id) is None
    assert db.session.get(User, owner_id).telegram_id == str(TELEGRAM_ID)


def _office_driver(db) -> User:
    """A driver the office created on the staff form: no Telegram, and a water order of his own."""
    driver = _account(
        db,
        "Driver",
        phone=PHONE,
        registration_source="admin",
        role=UserRole.DELIVERY_DRIVER,
        staff_roles=["delivery_driver"],
    )
    db.session.add(DeliveryPerson(user_id=driver.id, full_name="Driver Test", phone=PHONE, is_active=True))
    db.session.add(UserAddress(user_id=driver.id, title="Home", full_address="7 Sample Street", city="Tashkent"))
    db.session.commit()
    stop_of(db, trip_driver(db, "Bobur", telegram_id="930000303"), customer=driver)
    return driver


def test_a_former_driver_claims_his_own_account_in_the_customer_bot(
    db, client, admin_claim_headers, signed_bot_post, sms
):
    """Spec §5.5 and §7.9: removed, he opens the customer bot and shares his phone; his account takes this Telegram,
    with his orders and addresses as they were."""
    driver_id = _office_driver(db).id
    remove_from_staff(client, admin_claim_headers, driver_id)
    caller_id = _account(db, "Caller", telegram_id=str(TELEGRAM_ID), registration_source="telegram").id
    db.session.expire_all()
    orders = [(order.id, order.user_id) for order in Order.query.filter_by(user_id=driver_id)]
    addresses = sorted(address.id for address in UserAddress.query.filter_by(user_id=driver_id))
    assert (len(orders), len(addresses)) == (1, 2)
    assert db.session.get(User, driver_id).registration_source == "admin_created"

    _claim(signed_bot_post, sms, driver_id, caller_id)

    db.session.expire_all()
    driver = db.session.get(User, driver_id)
    assert (driver.telegram_id, driver.role, driver.staff_roles) == (str(TELEGRAM_ID), UserRole.CUSTOMER, [])
    assert db.session.get(User, caller_id) is None
    assert [(order.id, order.user_id) for order in Order.query.filter_by(user_id=driver_id)] == orders
    assert sorted(address.id for address in UserAddress.query.filter_by(user_id=driver_id)) == addresses
    assert StaffDeparture.query.filter_by(user_id=driver_id, returned_at=None).count() == 1


def test_the_sentence_never_says_the_other_account_is_staff():
    """The one who reads it may be a customer who typed a colleague's number."""
    sentences = BACKEND_TRANSLATIONS[TEXT]
    assert sentences["en"] == "These two accounts can't be joined. Write to us right here in this chat and we'll help."
    assert set(sentences) == {"en", "uz", "ru"}
    for sentence in sentences.values():
        assert not [word for word in ("staff", "xodim", "сотрудник") if word in sentence.lower()]


def test_the_number_taken_sentence_is_true_whatever_the_reason():
    """E59: the bot says it for every refused number, an account with no Telegram (staff, inactive, linked) included,
    so it never says "another Telegram account"."""
    assert BACKEND_TRANSLATIONS["telegram.phone.already_linked_other_account"] == {
        "en": "❌ This phone number already belongs to another account.\nPlease use a different phone number.",
        "uz": "❌ Bu telefon raqami boshqa akkauntga tegishli.\nIltimos, boshqa raqam kiriting.",
        "ru": "❌ Этот номер телефона уже принадлежит другому аккаунту.\nПожалуйста, укажите другой номер.",
    }


# --------------------------------------------------------------------------- REAL POSTGRES: a role given meanwhile


def _bot_post(app, client):
    """`signed_bot_post` for the Postgres app."""

    def post(path, payload):
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        signature = _get_webhook_signature(body, app.config["BOT_WEBHOOK_SECRET"])
        headers = {"Content-Type": "application/json", "X-Bot-Webhook-Signature": signature}
        return client.post(path, data=body, headers=headers)

    return post


@pytest.fixture
def race(pg_app, pg_db, sms):
    """Two customers whose link code was sent, and an admin who makes one of them an operator on the Users page."""
    use_suite_redis()
    people = _two_customers(pg_db, caller_phone="+998901117700")  # the migrated schema asks for one
    admin = make_user(pg_db, "+998901255299", role=UserRole.ADMIN, user_type=UserType.STAFF)
    headers = admin_bearer(admin)
    assert _ask_for_the_code(_bot_post(pg_app, pg_app.test_client())).status_code == 200

    def make_operator(user_id):
        body = {
            "action": "assign_role",
            "target_type": "user",
            "target_ids": [user_id],
            "parameters": {"role": "operator"},
        }
        return lambda client: client.post(BULK_ACTIONS, json=body, headers=headers)

    return SimpleNamespace(
        ids={"owner": people.owner.id, "caller": people.caller.id},
        verify=lambda client: _type_the_code(_bot_post(pg_app, client), sms),
        make_operator=make_operator,
    )


def _assert_nobody_merged(pg_db, ids, operator_id):
    pg_db.session.expire_all()
    owner, caller = pg_db.session.get(User, ids["owner"]), pg_db.session.get(User, ids["caller"])
    assert (owner.telegram_id, caller.telegram_id) == (None, str(TELEGRAM_ID))
    assert pg_db.session.get(User, operator_id).role == UserRole.OPERATOR


@pytest.mark.e2e
@pytest.mark.usefixtures("no_new_deadlocks")
@on_either_side
def test_a_role_saved_during_the_merge_is_never_deleted(pg_app, pg_db, monkeypatch, race, side):
    """The role is saved, not committed yet, when the code is typed: the merge waits for it and is refused."""
    saved, merged = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StaffService,
        held_method="set_account_role",
        first_tap=race.make_operator(race.ids[side]),
        second_tap=race.verify,
    )

    assert saved[1]["data"]["results"]["success_count"] == 1, saved
    assert (merged[0], merged[1]["error_code"]) == (409, CODE), merged
    _assert_nobody_merged(pg_db, race.ids, race.ids[side])


@pytest.mark.e2e
@pytest.mark.usefixtures("no_new_deadlocks")
@on_either_side
def test_the_merge_itself_reads_the_role_under_its_lock(pg_app, pg_db, monkeypatch, race, side):
    """The merge alone, with both accounts read before the role was committed."""

    def merge(_client):
        owner, caller = (pg_db.session.get(User, race.ids[who]) for who in ("owner", "caller"))
        result = cross_platform_sync_service.auto_link_accounts(primary_user=owner, secondary_user=caller)
        return SimpleNamespace(status_code=200, get_json=lambda: result)

    _saved, (_status, result) = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StaffService,
        held_method="set_account_role",
        first_tap=race.make_operator(race.ids[side]),
        second_tap=merge,
        must_wait=False,
    )

    assert (result["success"], result.get("error_code")) == (False, CODE), result
    _assert_nobody_merged(pg_db, race.ids, race.ids[side])


@pytest.mark.e2e
@pytest.mark.usefixtures("no_new_deadlocks")
def test_a_role_given_once_the_merge_has_asked_is_refused_not_lost(pg_app, pg_db, monkeypatch, race):
    """The merge has asked and is moving rows when the admin saves: the save waits, then says there is no such
    account, instead of answering "done" for a role the merge deletes."""
    merged, saved = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=CrossPlatformSyncService,
        held_method="_merge_carts",
        first_tap=race.verify,
        second_tap=race.make_operator(race.ids["caller"]),
        must_wait=False,
    )

    assert merged[0] == 200, merged
    assert saved[1]["data"]["results"]["success_count"] == 0, saved
    pg_db.session.expire_all()
    assert pg_db.session.get(User, race.ids["caller"]) is None
    assert pg_db.session.get(User, race.ids["owner"]).role == UserRole.CUSTOMER


@pytest.mark.e2e
@pytest.mark.usefixtures("no_new_deadlocks")
def test_a_row_that_points_at_the_kept_account_never_waits_for_the_merge(pg_app, pg_db, monkeypatch, race):
    """E63: the merge holds both accounts FOR NO KEY UPDATE, the strength a role save takes, never FOR UPDATE. A
    notification, an order or a payment written for the kept account meanwhile (its foreign-key check is FOR KEY SHARE)
    goes straight through, and the merge still finishes."""
    owner_id, waited_on = race.ids["owner"], []

    def notify_the_kept_account(_client):
        pg_db.session.add(
            Notification(
                user_id=owner_id,
                notification_type="order_status_update",
                channel=NotificationChannel.TELEGRAM,
                title="Order",
                message="On its way",
            )
        )
        pg_db.session.commit()
        return SimpleNamespace(status_code=201, get_json=lambda: {})

    merged, notified = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=CrossPlatformSyncService,
        held_method="_merge_carts",
        first_tap=race.verify,
        second_tap=notify_the_kept_account,
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
        must_wait=False,
    )

    assert waited_on == [], f"the write for the kept account waited on {waited_on}"
    assert (merged[0], notified[0]) == (200, 201), (merged, notified)
    pg_db.session.expire_all()
    assert pg_db.session.get(User, race.ids["caller"]) is None
    assert Notification.query.filter_by(user_id=owner_id).count() == 1


@pytest.mark.e2e
@pytest.mark.usefixtures("no_new_deadlocks")
def test_a_row_for_the_deleted_account_waits_for_the_merge(pg_app, pg_db, monkeypatch, race):
    """The merge holds the account it deletes FOR UPDATE (the kept one only FOR NO KEY UPDATE): a notification written
    for it once its rows have moved waits on that row, instead of slipping in and failing the merge's DELETE. When the
    merge commits, the account is gone, so that write is refused by its foreign key; the merge itself stands."""
    caller_id, waited_on = race.ids["caller"], []

    def notify_the_deleted_account(_client):
        pg_db.session.add(
            Notification(
                user_id=caller_id,
                notification_type="order_status_update",
                channel=NotificationChannel.TELEGRAM,
                title="Order",
                message="On its way",
            )
        )
        try:
            pg_db.session.commit()
        except IntegrityError:
            pg_db.session.rollback()
            return SimpleNamespace(status_code=409, get_json=lambda: {})
        return SimpleNamespace(status_code=201, get_json=lambda: {})

    merged, notified = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=CrossPlatformSyncService,
        held_method="_transfer_user_references",
        first_tap=race.verify,
        second_tap=notify_the_deleted_account,
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
        must_wait=False,
    )

    assert waited_on == [["users"]], f"the write for the deleted account waited on {waited_on}"
    assert (merged[0], notified[0]) == (200, 409), (merged, notified)
    pg_db.session.expire_all()
    assert pg_db.session.get(User, caller_id) is None
    assert Notification.query.filter_by(user_id=caller_id).count() == 0


# --------------------------------------------------------------------------- REAL POSTGRES: the departure's keys hold


@pytest.mark.e2e
@pytest.mark.usefixtures("no_new_deadlocks")
@pytest.mark.parametrize("kind", NAMED_BY_A_DEPARTURE)
@pytest.mark.parametrize("side", ["owner", "caller"])
def test_a_departure_row_never_loses_its_account(pg_app, pg_db, sms, kind, side):
    """Foreign keys enforced: the kept account keeps its departure rows through the merge, and a departure on the
    account the merge would delete refuses it before anything is written."""
    use_suite_redis()
    people = _two_customers(pg_db, caller_phone="+998901117700")  # the migrated schema asks for one
    ids = {"owner": people.owner.id, "caller": people.caller.id}
    _make(pg_db, kind, getattr(people, side))
    pg_db.session.expire_all()
    departures = sorted(
        (row.id, row.user_id, row.left_by_user_id, row.returned_by_user_id) for row in StaffDeparture.query.all()
    )
    seed_translations(pg_db, [TEXT])
    post = _bot_post(pg_app, pg_app.test_client())

    if side == "owner":
        _claim(post, sms, ids["owner"], ids["caller"])
    else:
        _assert_refused(_ask_for_the_code(post))

    pg_db.session.expire_all()
    assert (pg_db.session.get(User, ids["caller"]) is None) is (side == "owner")
    assert (
        sorted(
            (row.id, row.user_id, row.left_by_user_id, row.returned_by_user_id) for row in StaffDeparture.query.all()
        )
        == departures
    )
