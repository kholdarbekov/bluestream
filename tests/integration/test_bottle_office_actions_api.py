"""What the office settles without the driver on bottle trips (spec 2026-12-16 §5.4): Cancel transfer on a pending
bottle transfer, and Take off trip on a co-driver.

Driven through the routes the Bottle Tracking page calls, `POST /admin/bottles/transfers/<id>/cancel` and
`POST /admin/bottles/sessions/<id>/members/<driver user id>/remove`, each with `{reason}`; the sends, the drivers' own
answers, the closes and the resolves go through their routes too. Only the outbound calls are recorded: the Celery
publish (`enqueued`) and the Slack post (`slack`).
"""

import pytest

from business_app.models.bottle import (
    DriverBottleSession,
    DriverBottleSessionUnit,
    DriverBottleTransfer,
    DriverSessionMembership,
)
from business_app.models.delivery import DeliveryPerson
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.utils.timezone_utils import get_utc_now
from shared.enums import (
    DeliveryStatus,
    DriverBottleSessionStatus,
    DriverBottleTransferStatus,
    DriverSessionMembershipStatus,
    OrderStatus,
    UserRole,
    UserStatus,
)
from tests.integration._van_stock_helpers import operator_claim_headers  # noqa: F401 -- a fixture
from tests.integration.staff_departure_builders import make_departure
from tests.integration.test_bottle_transfer_reject_api import (
    CLOSE,
    CONFIRM,
    FORCE_CLOSE,
    RESOLVE,
    _bring_to,
    _lines,
    _moved_out,
    _reject,
    _sent,
    _status_of,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    big,
    bind,
    co_driver,
    delivery_for,
    driver,
    member,
    order_with_lines,
    owner,
    pushes,
    receiver,
    reoffers,
    sender,
    slack,
    small,
    staff_headers,
    trip,
    trip_customer,
)
from tests.unit.test_staff_bottle_webhook import _post as push_to_the_bot
from tests.unit.test_staff_bottle_webhook import _sent as bot_message
from tests.unit.test_staff_bottle_webhook import real_copy, server  # noqa: F401  (fixtures: the staff bot's webhook)

pytestmark = pytest.mark.integration

ADMIN_TRANSFERS = "/api/v1/admin/bottles/transfers"
CANCEL = ADMIN_TRANSFERS + "/{}/cancel"
SESSION = "/api/v1/admin/bottles/sessions/{}"
REMOVE = SESSION + "/members/{}/remove"
OPEN = "/api/v1/staff/bottles/session/open"
REASON = "Bobur left the company"


def _cancel(client, headers, transfer_id, body=None):
    """The Bottle Transfers tab's Cancel transfer."""
    return client.post(CANCEL.format(transfer_id), json={"reason": REASON} if body is None else body, headers=headers)


def _take_off(client, headers, session_id, driver_user_id, body=None):
    """The session detail's Take off trip."""
    return client.post(
        REMOVE.format(session_id, driver_user_id), json={"reason": REASON} if body is None else body, headers=headers
    )


def _ok(response) -> dict:
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def _refused(response, status, code):
    assert (response.status_code, response.get_json()["error_code"]) == (status, code), response.get_data(as_text=True)


def _listed(client, headers) -> dict:
    """The Bottle Transfers tab's rows, by id."""
    return {row["id"]: row for row in _ok(client.get(ADMIN_TRANSFERS, headers=headers))["items"]}


def _membership(db, membership_id) -> DriverSessionMembership:
    db.session.expire_all()
    return db.session.get(DriverSessionMembership, membership_id)


# --------------------------------------------------------------------------- #
# Cancel transfer
# --------------------------------------------------------------------------- #


def test_the_office_cancels_a_pending_transfer_and_every_line_goes_back(
    client, db, enqueued, slack, sender, receiver, small, manager_user, manager_claim_headers  # noqa: F811
):
    """Aziz (10 full, 4 empties, 6 x 10 L) handed all of it to Bobur, who never answered; the office cancels it."""
    s = trip(db, sender, bottles=10, units={small.id: 6}, collected=4)
    transfer_id = _sent(client, sender, receiver, full=10, empty=4, units={small.id: 6})
    assert _moved_out(db, s.id) == (10, 4, [6])
    enqueued.clear()

    data = _ok(_cancel(client, manager_claim_headers, transfer_id, {"reason": f"  {REASON}  "}))

    assert (data["status"], data["cancelled_by_office"], data["resolved_by_name"], data["resolution_notes"]) == (
        "rejected",
        True,
        "Malika Menejer",
        REASON,
    )
    assert (data["resolved_by_user_id"], data["resolved_at"], data["rejected_at"] is not None) == (
        manager_user.id,
        None,
        True,
    )
    assert data["sender_trip_was_closed"] is False
    assert data["lines"] == _lines(small, full=10, empty=4, units=6)
    # The answer is the list's row, plus what happened to the sender's trip.
    row = _listed(client, manager_claim_headers)[transfer_id]
    assert data == {**row, "sender_trip_was_closed": False}
    assert _moved_out(db, s.id) == (0, 0, [0])
    assert db.session.get(DriverBottleSession, s.id).status == DriverBottleSessionStatus.OPEN
    assert DriverBottleSession.query.filter_by(driver_user_id=receiver.id).count() == 0
    # Both drivers are told, and that the office did it: the sender that every line is back, the receiver that he
    # need not count it (the reason is the office's own note, so neither gets it). Slack's alert says the receiver
    # rejected, so it gets nothing.
    assert pushes(enqueued) == [
        (
            900000004,
            "transfer_rejected",
            {
                "id": transfer_id,
                "transfer_ref": data["transfer_ref"],
                "receiver_name": "Bobur",
                "lines": _lines(small, full=10, empty=4, units=6),
                "sender_trip_was_closed": False,
                "cancelled_by_office": True,
            },
        ),
        (
            900000005,
            "transfer_withdrawn",
            {
                "id": transfer_id,
                "transfer_ref": data["transfer_ref"],
                "sender_name": "Aziz",
                "lines": _lines(small, full=10, empty=4, units=6),
            },
        ),
    ]
    assert slack == []
    assert reoffers(enqueued) == 1


@pytest.mark.parametrize("closer", ["driver", "office"])
def test_a_cancel_onto_a_closed_trip_recomputes_both_discrepancies(
    client, db, enqueued, slack, admin_claim_headers, sender, receiver, small, closer  # noqa: F811
):
    """Aziz sent everything to Bobur, then his trip closed with all of it returned: 14 bottles and 6 x 10 L too many.
    The cancel puts the units back on that closed trip, and both its discrepancies are recomputed to 0."""
    s = trip(db, sender, bottles=10, units={small.id: 6}, collected=4)
    transfer_id = _sent(client, sender, receiver, full=10, empty=4, units={small.id: 6})
    returned = {"bottles_returned_to_warehouse": 14, "units_returned": [{"product_id": small.id, "quantity": 6}]}
    if closer == "driver":
        _ok(client.post(CLOSE, json=returned, headers=staff_headers(sender)))
    else:
        body = {**returned, "reason": "Driver left the trip open"}
        _ok(client.post(FORCE_CLOSE.format(s.id), json=body, headers=admin_claim_headers))
    db.session.expire_all()
    sealed = db.session.get(DriverBottleSession, s.id)
    assert (sealed.discrepancy, [line.discrepancy for line in sealed.unit_lines]) == (-14, [-6])
    enqueued.clear()

    data = _ok(_cancel(client, admin_claim_headers, transfer_id))

    assert (data["status"], data["cancelled_by_office"], data["sender_trip_was_closed"]) == ("rejected", True, True)
    assert _moved_out(db, s.id) == (0, 0, [0])
    recomputed = db.session.get(DriverBottleSession, s.id)
    assert (recomputed.status, recomputed.bottles_returned_to_warehouse, recomputed.discrepancy) == (
        {"driver": DriverBottleSessionStatus.CLOSED, "office": DriverBottleSessionStatus.FORCE_CLOSED}[closer],
        14,
        0,
    )
    line = DriverBottleSessionUnit.query.filter_by(session_id=s.id).one()
    assert (line.returned, line.discrepancy) == (6, 0)
    [(chat, event, payload), (receiver_chat, receiver_event, _payload)] = pushes(enqueued)
    assert (chat, event, payload["sender_trip_was_closed"], payload["cancelled_by_office"]) == (
        900000004,
        "transfer_rejected",
        True,
        True,
    )
    assert (receiver_chat, receiver_event) == (900000005, "transfer_withdrawn")
    assert slack == []
    assert reoffers(enqueued) == 0


@pytest.mark.parametrize("former", ["sender", "receiver"])
def test_a_driver_is_not_told_once_they_are_former_staff(
    client, db, enqueued, sender, receiver, admin_user, admin_claim_headers, former  # noqa: F811
):
    """The one push to a driver (`bottle_notifications._push`, asking `StaffService.staff_push_chat_id`): a person
    removed from staff hears nothing, the other driver still does. A removal refuses to leave an open transfer behind,
    so the departure, and the roles it takes away, are written by hand here."""
    trip(db, sender, bottles=10)
    transfer_id = _sent(client, sender, receiver, full=10)
    person = {"sender": sender, "receiver": receiver}[former]
    make_departure(db, person, actor=admin_user, left_at=get_utc_now())
    person.role, person.staff_roles = UserRole.CUSTOMER, []
    db.session.commit()
    enqueued.clear()

    data = _ok(_cancel(client, admin_claim_headers, transfer_id))

    assert (data["status"], data["cancelled_by_office"]) == ("rejected", True)
    told = {"sender": (900000005, "transfer_withdrawn"), "receiver": (900000004, "transfer_rejected")}[former]
    assert [(chat, event) for chat, event, _payload in pushes(enqueued)] == [told]


@pytest.mark.parametrize("now", ["profile switched off", "account inactive", "back as an operator only"])
@pytest.mark.parametrize("who", ["sender", "receiver"])
def test_a_driver_who_is_not_former_staff_is_still_told(
    client, db, enqueued, sender, receiver, admin_user, admin_claim_headers, who, now  # noqa: F811
):
    """Only former staff are skipped (ruling 18, C17 narrowed): a driver whose profile an admin switched off, whose
    account is inactive, or who was removed and is back in another role only, still hears of the office's cancel. The
    flags are written by hand: the office's own switches refuse while the transfer is open."""
    trip(db, sender, bottles=10)
    transfer_id = _sent(client, sender, receiver, full=10)
    person = {"sender": sender, "receiver": receiver}[who]
    if now == "profile switched off":
        DeliveryPerson.query.filter_by(user_id=person.id).one().is_active = False
    elif now == "account inactive":
        person.status = UserStatus.INACTIVE
    else:
        make_departure(db, person, actor=admin_user, left_at=get_utc_now(), returned_at=get_utc_now())
        person.role, person.staff_roles = UserRole.OPERATOR, ["operator"]
    db.session.commit()
    enqueued.clear()

    data = _ok(_cancel(client, admin_claim_headers, transfer_id))

    assert (data["status"], data["cancelled_by_office"]) == ("rejected", True)
    assert [(chat, event) for chat, event, _payload in pushes(enqueued)] == [
        (900000004, "transfer_rejected"),
        (900000005, "transfer_withdrawn"),
    ]


@pytest.mark.parametrize("status", ["confirmed", "disputed", "resolved", "rejected"])
def test_only_a_pending_transfer_can_be_cancelled(
    client, db, enqueued, slack, admin_claim_headers, sender, receiver, small, status  # noqa: F811
):
    """A transfer Bobur answered is settled, or (disputed) waits for Resolve: nothing moves and nobody is told."""
    s = trip(db, sender, bottles=12, units={small.id: 8}, collected=4)
    transfer_id = _sent(client, sender, receiver, full=10, empty=4, units={small.id: 6})
    _bring_to(client, db, admin_claim_headers, receiver, small, transfer_id, status)
    moved, before = _moved_out(db, s.id), _listed(client, admin_claim_headers)[transfer_id]
    published, posted = list(enqueued), list(slack)

    _refused(_cancel(client, admin_claim_headers, transfer_id), 409, "BOTTLE_TRANSFER_NOT_PENDING")

    assert _moved_out(db, s.id) == moved
    assert _listed(client, admin_claim_headers)[transfer_id] == before
    _refused(_cancel(client, admin_claim_headers, 987654), 404, "BOTTLE_TRANSFER_NOT_FOUND")
    assert (enqueued, slack) == (published, posted)


def test_the_receiver_cannot_confirm_or_reject_after_the_office_cancel(
    client, db, enqueued, slack, admin_claim_headers, sender, receiver, small  # noqa: F811
):
    s = trip(db, sender, bottles=10, units={small.id: 6}, collected=4)
    transfer_id = _sent(client, sender, receiver, full=10, empty=4, units={small.id: 6})
    _ok(_cancel(client, admin_claim_headers, transfer_id))

    confirmed = client.post(
        CONFIRM.format(transfer_id), json={"confirmAsDeclared": True}, headers=staff_headers(receiver)
    )

    _refused(confirmed, 409, "BOTTLE_TRANSFER_NOT_PENDING")
    _refused(_reject(client, receiver, transfer_id), 409, "BOTTLE_TRANSFER_NOT_PENDING")
    assert _status_of(db, transfer_id) == DriverBottleTransferStatus.REJECTED
    assert _moved_out(db, s.id) == (0, 0, [0])
    assert DriverBottleSession.query.filter_by(driver_user_id=receiver.id).count() == 0


def test_a_receivers_reject_is_not_an_office_cancel(
    client, db, enqueued, slack, admin_claim_headers, sender, receiver, small  # noqa: F811
):
    """Nor is an office resolve, which names who resolved it."""
    trip(db, sender, bottles=20, units={small.id: 12}, collected=8)
    rejected_id = _sent(client, sender, receiver, full=10, empty=4, units={small.id: 6})
    data = _ok(_reject(client, receiver, rejected_id))
    assert (data["status"], data["cancelled_by_office"], data["resolved_by_name"]) == ("rejected", False, None)

    resolved_id = _sent(client, sender, receiver, full=10, empty=4, units={small.id: 6})
    _bring_to(client, db, admin_claim_headers, receiver, small, resolved_id, "resolved")

    rows = _listed(client, admin_claim_headers)
    assert (rows[rejected_id]["cancelled_by_office"], rows[rejected_id]["resolved_by_name"]) == (False, None)
    assert rows[resolved_id]["cancelled_by_office"] is False
    assert rows[resolved_id]["resolved_by_name"]


def test_an_office_person_without_a_name_is_named_by_phone(
    client, db, enqueued, slack, sender, receiver, manager_user, manager_claim_headers  # noqa: F811
):
    manager_user.first_name = manager_user.last_name = None
    db.session.commit()
    trip(db, sender, bottles=10)
    transfer_id = _sent(client, sender, receiver, full=4)

    data = _ok(_cancel(client, manager_claim_headers, transfer_id))

    assert data["resolved_by_name"] == manager_user.phone


@pytest.mark.parametrize("has_phone", [True, False], ids=["phone", "id"])
def test_a_receiver_without_a_name_is_named_in_the_senders_message(
    client, db, enqueued, slack, sender, receiver, manager_claim_headers, server, real_copy, has_phone  # noqa: F811
):
    """Bobur signed up with a phone only (or, once, with neither): the sender still reads whom the transfer was for,
    in the payload and in the sentence the bot sends."""
    trip(db, sender, bottles=10)
    transfer_id = _sent(client, sender, receiver, full=4)
    receiver.first_name = receiver.last_name = None
    if not has_phone:
        receiver.phone = None
    db.session.commit()
    label = receiver.phone if has_phone else f"#{receiver.id}"
    enqueued.clear()

    data = _ok(_cancel(client, manager_claim_headers, transfer_id))

    [(_chat, event, payload), _to_the_receiver] = pushes(enqueued)
    assert (event, payload["receiver_name"]) == ("transfer_rejected", label)
    assert push_to_the_bot(server, event, payload=payload).status == 200
    assert bot_message(server)["text"].startswith(
        f"❌ The office cancelled transfer #{data['transfer_ref'][:8]} to {label}. "
    )


def test_the_lists_do_not_read_who_cancelled_row_by_row(
    client,
    db,
    enqueued,
    slack,
    admin_claim_headers,
    manager_claim_headers,
    sender,
    receiver,
    count_queries,  # noqa: F811
):
    """Two transfers cancelled by two people cost the list, and the trip's detail, what one costs."""
    s = trip(db, sender, bottles=10)
    by_the_admin, by_the_manager = (_sent(client, sender, receiver, full=4) for _ in range(2))

    def cost(url):
        db.session.expunge_all()
        with count_queries() as counter:
            _ok(client.get(url, headers=admin_claim_headers))
        return counter.count

    urls = (ADMIN_TRANSFERS, SESSION.format(s.id))
    for url in urls:
        cost(url)  # anything read once per process is read here
    pending = [cost(url) for url in urls]
    _ok(_cancel(client, admin_claim_headers, by_the_admin))
    _ok(_cancel(client, manager_claim_headers, by_the_manager))

    assert [cost(url) for url in urls] == pending


@pytest.mark.parametrize("who", ["office", "receiver"])
def test_a_final_read_that_fails_still_answers_the_transfer(
    client, db, monkeypatch, enqueued, slack, sender, receiver, admin_claim_headers, who  # noqa: F811
):
    """The write has committed and the last read of it fails: the answer is the copy read right after the commit,
    which names who cancelled it without going back to the database."""
    trip(db, sender, bottles=10)
    transfer_id = _sent(client, sender, receiver, full=4)
    enqueued.clear()
    original = BottleTrackingService._committed_transfer
    # The read after the commit, then one per message: the sender's, then for an office cancel the receiver's, and
    # for a reject Slack's before the sender's.
    reads_that_work = {"office": 3, "receiver": 3}[who]
    reads = []

    def fails_last(read_id):
        reads.append(read_id)
        if len(reads) > reads_that_work:
            raise RuntimeError("server closed the connection unexpectedly")
        return original(read_id)

    monkeypatch.setattr(BottleTrackingService, "_committed_transfer", staticmethod(fails_last))

    if who == "office":
        data = _ok(_cancel(client, admin_claim_headers, transfer_id))
    else:
        data = _ok(_reject(client, receiver, transfer_id))

    assert len(reads) == reads_that_work + 1
    assert (data["status"], data["cancelled_by_office"], bool(data["resolved_by_name"])) == (
        "rejected",
        who == "office",
        who == "office",
    )
    expected = ["transfer_rejected", "transfer_withdrawn"] if who == "office" else ["transfer_rejected"]
    assert [event for _chat, event, _payload in pushes(enqueued)] == expected


# --------------------------------------------------------------------------- #
# Take off trip
# --------------------------------------------------------------------------- #


def test_the_office_takes_one_co_driver_off_a_trip(
    client, db, enqueued, slack, owner, co_driver, driver, small, manager_user, manager_claim_headers  # noqa: F811
):
    """Olim's trip carries Kamol and Dilshod. The office takes Kamol off; Dilshod and the trip stay as they were."""
    s = trip(db, owner, bottles=10, units={small.id: 6})
    off, stays = member(db, s, co_driver), member(db, s, driver)
    off.notes = "Joined at the depot"
    db.session.commit()
    off_id, stays_id = off.id, stays.id

    data = _ok(_take_off(client, manager_claim_headers, s.id, co_driver.id))

    note = f"Joined at the depot\nTaken off by Malika Menejer (#{manager_user.id}): {REASON}"
    assert {m["membership_id"]: (m["status"], m["left_at"] is not None, m["notes"]) for m in data["members"]} == {
        off_id: ("revoked", True, note),
        stays_id: ("active", False, None),
    }
    assert (data["id"], data["status"], data["bottles_loaded"]) == (s.id, "open", 10)
    assert data == _ok(client.get(SESSION.format(s.id), headers=manager_claim_headers))
    # Kamol alone is told, whose trip it was (the reason is the office's own note, so it is not sent). No Slack.
    assert enqueued == [
        ("staff.push_bottle_event", (900000003, "member_removed", {"session_id": s.id, "owner_name": "Olim"}), {})
    ]
    assert slack == []

    opened = client.post(
        OPEN, json={"lines": [{"product_id": small.id, "quantity": 4}]}, headers=staff_headers(co_driver)
    )
    assert opened.status_code in (200, 201), opened.get_data(as_text=True)
    assert DriverBottleSession.query.filter_by(driver_user_id=co_driver.id).one().status == (
        DriverBottleSessionStatus.OPEN
    )


def _stop_of(db, session, taker, product, status):
    """A stop `taker` accepted onto the crew's trip, at `status`."""
    order = order_with_lines(db, trip_customer(db), [(product, 2)], status=OrderStatus.OUT_FOR_DELIVERY)
    bind(db, session, order, taker)
    return delivery_for(db, order, taker, status)


@pytest.mark.parametrize("status", [DeliveryStatus.IN_TRANSIT, DeliveryStatus.ARRIVED], ids=lambda s: s.value)
def test_a_co_driver_with_stops_on_their_way_is_not_taken_off(
    client, db, enqueued, owner, co_driver, big, manager_claim_headers, status  # noqa: F811
):
    s = trip(db, owner, bottles=10)
    membership_id = member(db, s, co_driver).id
    _stop_of(db, s, co_driver, big, status)
    _stop_of(db, s, owner, big, status)  # the owner's own stop is not Kamol's
    enqueued.clear()

    refused = _take_off(client, manager_claim_headers, s.id, co_driver.id)

    assert pushes(enqueued) == []

    _refused(refused, 409, "BOTTLE_SESSION_LEAVE_HAS_PROMISED_STOPS")
    assert refused.get_json()["details"] == {"count": 1}
    membership = _membership(db, membership_id)
    assert (membership.status, membership.left_at, membership.notes) == (
        DriverSessionMembershipStatus.ACTIVE,
        None,
        None,
    )


@pytest.mark.parametrize("status", [DeliveryStatus.ASSIGNED, DeliveryStatus.PICKED_UP], ids=lambda s: s.value)
def test_stops_that_hold_no_bottles_yet_do_not_keep_him_on(
    client, db, owner, co_driver, big, manager_claim_headers, status  # noqa: F811
):
    s = trip(db, owner, bottles=10)
    membership_id = member(db, s, co_driver).id
    stop = _stop_of(db, s, co_driver, big, status)

    _ok(_take_off(client, manager_claim_headers, s.id, co_driver.id))

    assert _membership(db, membership_id).status == DriverSessionMembershipStatus.REVOKED
    db.session.refresh(stop)
    assert (stop.delivery_person_id, stop.status) == (co_driver.id, status)


def test_a_member_of_another_trip_is_not_found(
    client, db, enqueued, owner, co_driver, sender, manager_claim_headers  # noqa: F811
):
    """Kamol rides with Olim, not with Aziz; Olim owns his trip, he is not a co-driver on it."""
    s, another = trip(db, owner, bottles=10), trip(db, sender, bottles=5)
    membership_id = member(db, s, co_driver).id
    code = "BOTTLE_SESSION_MEMBERSHIP_NOT_FOUND"
    enqueued.clear()

    _refused(_take_off(client, manager_claim_headers, another.id, co_driver.id), 404, code)
    _refused(_take_off(client, manager_claim_headers, 987654, co_driver.id), 404, code)
    _refused(_take_off(client, manager_claim_headers, s.id, owner.id), 404, code)
    assert _membership(db, membership_id).status == DriverSessionMembershipStatus.ACTIVE
    assert pushes(enqueued) == []

    _ok(_take_off(client, manager_claim_headers, s.id, co_driver.id))
    note = _membership(db, membership_id).notes
    _refused(_take_off(client, manager_claim_headers, s.id, co_driver.id, {"reason": "Once more"}), 404, code)
    assert _membership(db, membership_id).notes == note


def test_a_dispute_refused_for_a_co_driving_receiver_resolves_after_he_is_taken_off(
    client, db, enqueued, slack, admin_claim_headers, sender, receiver, owner, small  # noqa: F811
):
    """Bobur counted 0 of Aziz's 3 full + 6 x 10 L with nothing open, then joined Olim's trip. The resolve would open
    him a trip of his own, so it is refused; once he is off Olim's trip the same resolve goes through."""
    trip(db, sender, bottles=10, units={small.id: 6})
    olims = trip(db, owner, bottles=40)
    transfer_id = _sent(client, sender, receiver, full=3, units={small.id: 6})
    counted = {"confirmedFull": 0, "confirmedEmpty": 0, "units": [{"productId": small.id, "quantity": 0}]}
    _ok(client.post(CONFIRM.format(transfer_id), json=counted, headers=staff_headers(receiver)))
    assert _status_of(db, transfer_id) == DriverBottleTransferStatus.DISPUTED
    member(db, olims, receiver)

    def resolve():
        body = {
            "resolvedFull": 3,
            "resolvedEmpty": 0,
            "resolvedUnits": [{"productId": small.id, "quantity": 5}],
            "resolutionNotes": "Counted again at the depot",
        }
        return client.post(RESOLVE.format(transfer_id), json=body, headers=admin_claim_headers)

    _refused(resolve(), 409, "BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE")

    _ok(_take_off(client, admin_claim_headers, olims.id, receiver.id))
    data = _ok(resolve())

    his_own = DriverBottleSession.query.filter_by(driver_user_id=receiver.id).one()
    assert (data["status"], data["receiver_session_id"]) == ("resolved", his_own.id)
    assert (his_own.bottles_transferred_in, [line.transferred_in for line in his_own.unit_lines]) == (3, [5])


# --------------------------------------------------------------------------- #
# Both routes
# --------------------------------------------------------------------------- #


@pytest.fixture
def pending_world(client, db, enqueued, slack, sender, receiver, owner, co_driver):  # noqa: F811
    """A pending transfer and a co-driver on a trip: one call per office action, and a check that neither wrote."""
    sent_from = trip(db, sender, bottles=10)
    transfer_id = _sent(client, sender, receiver, full=4)
    s = trip(db, owner, bottles=10)
    membership_id, session_id, co_driver_id = member(db, s, co_driver).id, s.id, co_driver.id
    published = list(enqueued)

    def call(action, headers, body=None):
        if action == "cancel":
            return _cancel(client, headers, transfer_id, body)
        return _take_off(client, headers, session_id, co_driver_id, body)

    def nothing_written():
        assert _moved_out(db, sent_from.id) == (4, 0, [])
        transfer = db.session.get(DriverBottleTransfer, transfer_id)
        assert (transfer.status, transfer.resolved_by_user_id, transfer.resolution_notes) == (
            DriverBottleTransferStatus.PENDING,
            None,
            None,
        )
        membership = _membership(db, membership_id)
        assert (membership.status, membership.notes) == (DriverSessionMembershipStatus.ACTIVE, None)
        assert (enqueued, slack) == (published, [])

    return call, nothing_written


@pytest.mark.parametrize("action", ["cancel", "take_off"])
def test_the_action_stands_when_the_message_cannot_be_queued(
    client,
    db,
    monkeypatch,
    enqueued,
    slack,
    sender,
    receiver,
    owner,
    co_driver,  # noqa: F811
    manager_claim_headers,
    action,
):
    """The broker is down: the office's action has committed before any message is queued, so it stands and the page
    gets its answer."""
    from business_app.tasks.staff_tasks import push_bottle_event

    trip(db, sender, bottles=10)
    transfer_id = _sent(client, sender, receiver, full=4)
    s = trip(db, owner, bottles=10)
    membership_id = member(db, s, co_driver).id

    def broker_down(*_args, **_kwargs):
        raise ConnectionError("broker unreachable")

    monkeypatch.setattr(push_bottle_event, "delay", broker_down)

    if action == "cancel":
        data = _ok(_cancel(client, manager_claim_headers, transfer_id))
        assert (data["status"], data["cancelled_by_office"]) == ("rejected", True)
        assert _status_of(db, transfer_id) == DriverBottleTransferStatus.REJECTED
    else:
        data = _ok(_take_off(client, manager_claim_headers, s.id, co_driver.id))
        assert data["id"] == s.id
        assert _membership(db, membership_id).status == DriverSessionMembershipStatus.REVOKED


def test_the_bot_tells_each_driver_in_their_words(
    client,
    db,
    enqueued,
    slack,
    sender,
    receiver,
    owner,
    co_driver,  # noqa: F811
    manager_claim_headers,
    server,
    real_copy,  # noqa: F811
):
    """The pushes the two routes published, through the staff bot's real webhook: the sentence each driver reads."""
    trip(db, sender, bottles=10)
    transfer_id = _sent(client, sender, receiver, full=4)
    s = trip(db, owner, bottles=10)
    member(db, s, co_driver)
    enqueued.clear()

    ref = _ok(_cancel(client, manager_claim_headers, transfer_id))["transfer_ref"][:8]
    _ok(_take_off(client, manager_claim_headers, s.id, co_driver.id))

    texts = []
    for _chat, event, payload in pushes(enqueued):
        assert push_to_the_bot(server, event, payload=payload).status == 200
        texts.append(bot_message(server)["text"])
    assert texts[1:] == [
        f"The office cancelled transfer #{ref} from Aziz. You don't need to count it.",
        "The office took you off Olim's trip. Your own stops did not change.",
    ]


@pytest.mark.parametrize("action", ["cancel", "take_off"])
def test_the_reason_is_required(pending_world, manager_claim_headers, action):
    call, nothing_written = pending_world
    for body in ({}, {"reason": "   "}, {"reason": "ab"}, {"reason": "x" * 501}, {"reason": REASON, "note": "x"}):
        response = call(action, manager_claim_headers, body)
        assert response.status_code == 400, (body, response.get_data(as_text=True))
    nothing_written()


@pytest.mark.parametrize("action", ["cancel", "take_off"])
def test_an_operator_is_refused(pending_world, operator_claim_headers, action):  # noqa: F811
    call, nothing_written = pending_world
    response = call(action, operator_claim_headers)
    assert response.status_code == 403, response.get_data(as_text=True)
    nothing_written()
