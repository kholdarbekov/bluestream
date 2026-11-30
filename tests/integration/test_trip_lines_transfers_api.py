"""A transfer's lines name the returnable product and say which lines were asked; the send takes `lines`
(spec 2026-11-25 §6.4, §7.1 Send and Count).

Driven through the routes the staff bot calls: `POST /staff/bottles/transfers` takes `{"lines": [{product_id,
quantity}], "empty_quantity"}` (the returnable product's line is the full bottles, every other line its unit), or the
old body (`full_quantity`, `empty_quantity`, `units`); never both. Every transfer `lines` entry carries `returnable`
and `asked` (`BottleTrackingService.transfer_line_asked`), the full line the returnable product's id and name, in the
send's answer, the receiver's inbox, the push and the admin list alike.

The receiver's count (`POST /staff/bottles/transfers/<id>/confirm`) takes `{"lines", "confirmed_empty"}` and the
office resolve (`POST /admin/bottles/transfers/<id>/resolve`) `{"resolvedLines", "resolvedEmpty"}`: each answers the
`asked` lines only, a line not asked is 0 when left out and refused above 0 (TRANSFER_LINE_NOT_ASKED); the old bodies
keep today's acceptance. Only the outbound calls are recorded: the Celery publish (`enqueued`) and the Slack post
(`slack`).
"""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError as PydanticValidationError

from business_app.models.bottle import DriverBottleSession, DriverBottleTransfer
from business_app.serializers.bottle_serializers import DriverBottleTransferCreateRequest
from shared.enums import DriverBottleSessionStatus, DriverBottleTransferStatus
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    big,
    bot_body,
    pushes,
    receiver,
    sender,
    slack,
    small,
    staff_headers,
    trip,
)

pytestmark = pytest.mark.integration

SEND = "/api/v1/staff/bottles/transfers"
PENDING = SEND + "/pending"
ADMIN_TRANSFERS = "/api/v1/admin/bottles/transfers"
MIXED = "Send lines, or the old fields, never both"


def _send(client, sender, body):
    return client.post(SEND, json=body, headers=staff_headers(sender))


def _lines(data):
    """Each transfer line as (kind, product_id, product_name, returnable, declared, asked)."""
    return [
        (line["kind"], line["product_id"], line["product_name"], line["returnable"], line["declared"], line["asked"])
        for line in data["lines"]
    ]


def _loaded_trip(db, sender, small):
    """The sender's trip: 10 x 19 L and 8 x 10 L loaded, 18 empties collected."""
    return trip(db, sender, bottles=10, units={small.id: 8}, collected=18)


def test_the_full_line_is_named_and_every_line_says_whether_it_was_asked(client, db, sender, receiver, big, small):
    _loaded_trip(db, sender, small)

    r = _send(
        client,
        sender,
        {"receiver_driver_id": receiver.id, "lines": [{"product_id": big.id, "quantity": 5}], "empty_quantity": 3},
    )

    assert r.status_code == 201, r.get_data(as_text=True)
    data = r.get_json()["data"]
    assert _lines(data) == [
        ("full", big.id, "19 Litr suv", True, 5, True),
        ("empty", None, None, True, 3, True),
        ("product", small.id, "10 Litr suv", False, 0, False),
    ]
    assert (data["declared_full"], data["declared_empty"]) == (5, 3)


def test_a_ten_litre_only_send_by_lines(client, db, sender, receiver, big, small):
    trip_row = _loaded_trip(db, sender, small)

    r = _send(client, sender, {"receiver_driver_id": receiver.id, "lines": [{"product_id": small.id, "quantity": 6}]})

    assert r.status_code == 201, r.get_data(as_text=True)
    data = r.get_json()["data"]
    assert _lines(data) == [
        ("full", big.id, "19 Litr suv", True, 0, False),
        ("empty", None, None, True, 0, False),
        ("product", small.id, "10 Litr suv", False, 6, True),
    ]
    assert [(unit["product_id"], unit["declared"]) for unit in data["units"]] == [(small.id, 6)]
    db.session.refresh(trip_row)
    assert (trip_row.bottles_transferred_out, trip_row.empties_transferred_out) == (0, 0)
    assert [(line.product_id, line.transferred_out) for line in trip_row.unit_lines] == [(small.id, 6)]


@pytest.mark.parametrize(
    "old",
    ["full_quantity", "full_quantity_zero", "quantity", "units"],
)
def test_lines_and_full_quantity_together_are_refused(client, db, enqueued, sender, receiver, big, small, old):
    """Any old field beside `lines` is refused, `full_quantity: 0` too: it was sent."""
    trip_row = _loaded_trip(db, sender, small)
    old_body = {
        "full_quantity": {"full_quantity": 5},
        "full_quantity_zero": {"full_quantity": 0},
        "quantity": {"quantity": 5},
        "units": {"units": [{"product_id": small.id, "quantity": 2}]},
    }[old]
    body = {"receiver_driver_id": receiver.id, "lines": [{"product_id": big.id, "quantity": 5}], **old_body}

    r = _send(client, sender, body)

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["errors"] == [MIXED]
    with pytest.raises(PydanticValidationError) as refused:
        DriverBottleTransferCreateRequest(**body)
    assert [(e["type"], e["msg"]) for e in refused.value.errors()] == [("trip_lines_mixed", MIXED)]
    assert DriverBottleTransfer.query.filter_by(sender_session_id=trip_row.id).count() == 0
    assert pushes(enqueued) == []


def test_lines_with_send_all_are_refused(client, db, sender, receiver, big, small):
    _loaded_trip(db, sender, small)

    r = _send(
        client,
        sender,
        {"receiver_driver_id": receiver.id, "send_all": True, "lines": [{"product_id": big.id, "quantity": 5}]},
    )

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["errors"] == ["sendAll sends everything; give no amounts with it"]


def test_the_staff_bots_own_picker_send_body_is_what_the_endpoint_takes(
    client, db, monkeypatch, sender, receiver, big, small
):
    """The send picker's body, captured at the bot client's HTTP seam: every picker line (a line left at 0 included)
    plus the empties. The 0 line is booked as declared 0 and not asked, so the receiver is never asked to count it."""
    trip_row = _loaded_trip(db, sender, small)
    endpoint, body = bot_body(
        monkeypatch, "initiate_bottle_transfer", receiver.id,
        lines=[{"product_id": big.id, "quantity": 5}, {"product_id": small.id, "quantity": 0}], empty_quantity=3,
    )
    assert body == {
        "receiver_driver_id": receiver.id,
        "lines": [{"product_id": big.id, "quantity": 5}, {"product_id": small.id, "quantity": 0}],
        "empty_quantity": 3,
    }

    r = client.post(endpoint, json=body, headers=staff_headers(sender))

    assert r.status_code == 201, r.get_data(as_text=True)
    assert _lines(r.get_json()["data"]) == [
        ("full", big.id, "19 Litr suv", True, 5, True),
        ("empty", None, None, True, 3, True),
        ("product", small.id, "10 Litr suv", False, 0, False),
    ]
    db.session.refresh(trip_row)
    assert (trip_row.bottles_transferred_out, trip_row.empties_transferred_out) == (5, 3)
    assert [(line.product_id, line.transferred_out) for line in trip_row.unit_lines] == [(small.id, 0)]


def test_the_old_send_body_still_works(client, db, sender, receiver, big, small):
    _loaded_trip(db, sender, small)

    r = _send(
        client,
        sender,
        {
            "receiver_driver_id": receiver.id,
            "full_quantity": 5,
            "empty_quantity": 3,
            "units": [{"product_id": small.id, "quantity": 2}],
        },
    )

    assert r.status_code == 201, r.get_data(as_text=True)
    assert _lines(r.get_json()["data"]) == [
        ("full", big.id, "19 Litr suv", True, 5, True),
        ("empty", None, None, True, 3, True),
        ("product", small.id, "10 Litr suv", False, 2, True),
    ]


def test_the_pending_list_and_the_push_carry_the_same_lines(client, db, enqueued, sender, receiver, big, small):
    _loaded_trip(db, sender, small)
    sent = _send(
        client,
        sender,
        {"receiver_driver_id": receiver.id, "lines": [{"product_id": small.id, "quantity": 4}], "empty_quantity": 2},
    )
    assert sent.status_code == 201, sent.get_data(as_text=True)

    inbox = client.get(PENDING, headers=staff_headers(receiver))

    assert inbox.status_code == 200, inbox.get_data(as_text=True)
    [row] = inbox.get_json()["data"]
    expected = [
        {
            "kind": "full",
            "product_id": big.id,
            "product_name": "19 Litr suv",
            "returnable": True,
            "declared": 0,
            "confirmed": None,
            "resolved": None,
            "asked": False,
            "empties": {"declared": 2, "confirmed": None, "resolved": None, "asked": True},
        },
        {
            "kind": "empty",
            "product_id": None,
            "product_name": None,
            "returnable": True,
            "declared": 2,
            "confirmed": None,
            "resolved": None,
            "asked": True,
        },
        {
            "kind": "product",
            "product_id": small.id,
            "product_name": "10 Litr suv",
            "returnable": False,
            "declared": 4,
            "confirmed": None,
            "resolved": None,
            "asked": True,
            "empties": None,
        },
    ]
    assert row["lines"] == expected
    [push] = pushes(enqueued)
    assert (push[0], push[1]) == (900000005, "transfer_received")
    assert push[2]["lines"] == expected


@pytest.mark.parametrize(
    "declared_empty, empty_asked",
    [(0, False), (2, True)],
    ids=["no-empties-declared", "empties-declared"],
)
def test_a_transfer_from_before_the_change_reads_asked_from_its_counts(
    client, db, admin_claim_headers, sender, receiver, big, declared_empty, empty_asked
):
    """A transfer confirmed before the empties split: no empties count (NULL), its full count 4."""
    sender_trip = trip(db, sender, bottles=10)
    transfer = DriverBottleTransfer(
        transfer_ref=f"TRF-OLD-{declared_empty}",
        sender_session_id=sender_trip.id,
        sender_driver_id=sender.id,
        receiver_driver_id=receiver.id,
        declared_quantity=4,
        declared_empty_quantity=declared_empty,
        confirmed_quantity=4,
        confirmed_empty_quantity=None,
        status=DriverBottleTransferStatus.CONFIRMED,
        confirmed_at=datetime.now(timezone.utc),
    )
    db.session.add(transfer)
    db.session.commit()

    listed = client.get(ADMIN_TRANSFERS, headers=admin_claim_headers)

    assert listed.status_code == 200, listed.get_data(as_text=True)
    [row] = [row for row in listed.get_json()["data"]["items"] if row["id"] == transfer.id]
    assert [
        (line["kind"], line["product_id"], line["declared"], line["confirmed"], line["asked"]) for line in row["lines"]
    ] == [
        ("full", big.id, 4, 4, True),
        ("empty", None, declared_empty, 0, empty_asked),
    ]


# --------------------------------------------------------------------------- #
# The receiver's count and the office resolve over the asked lines (spec 2026-11-25 §6.4, Q2 default: asked-only)
# --------------------------------------------------------------------------- #

CONFIRM = SEND + "/{}/confirm"
RESOLVE = "/api/v1/admin/bottles/transfers/{}/resolve"


def _sent_five_full_and_three_empties(client, db, sender, receiver, big, small):
    """Aziz (10 x 19 L, 8 x 10 L, 18 empties) sends Bobur 5 x 19 L + 3 empties; Bobur's own trip is open. The transfer
    carries the 10 L line declared 0. Returns (transfer id, Aziz's trip, Bobur's trip)."""
    sender_trip = _loaded_trip(db, sender, small)
    landing = trip(db, receiver, bottles=2)
    sent = _send(
        client,
        sender,
        {"receiver_driver_id": receiver.id, "lines": [{"product_id": big.id, "quantity": 5}], "empty_quantity": 3},
    )
    assert sent.status_code == 201, sent.get_data(as_text=True)
    return sent.get_json()["data"]["id"], sender_trip, landing


def _count(client, receiver, transfer_id, body):
    return client.post(CONFIRM.format(transfer_id), json=body, headers=staff_headers(receiver))


def _counted(data):
    """Each transfer line as (kind, product_id, declared, confirmed, resolved, asked)."""
    return [
        (line["kind"], line["product_id"], line["declared"], line["confirmed"], line["resolved"], line["asked"])
        for line in data["lines"]
    ]


def _stored(db, model, row_id):
    db.session.expire_all()
    return db.session.get(model, row_id)


def test_a_count_over_the_asked_lines_confirms(client, db, enqueued, sender, receiver, big, small):
    transfer_id, _, landing = _sent_five_full_and_three_empties(client, db, sender, receiver, big, small)

    counted = _count(
        client, receiver, transfer_id, {"lines": [{"product_id": big.id, "quantity": 5}], "confirmed_empty": 3}
    )

    assert counted.status_code == 200, counted.get_data(as_text=True)
    data = counted.get_json()["data"]
    assert (data["status"], data["receiver_session_id"], data["admins_alerted"]) == ("confirmed", landing.id, False)
    assert _counted(data) == [
        ("full", big.id, 5, 5, None, True),
        ("empty", None, 3, 3, None, True),
        ("product", small.id, 0, 0, None, False),
    ]
    stored = _stored(db, DriverBottleSession, landing.id)
    assert (stored.bottles_transferred_in, stored.empties_transferred_in) == (5, 3)
    assert stored.unit_lines == []  # the 10 L line came at 0: it adds no line to Bobur's trip


def test_the_staff_bots_own_picker_count_body_is_what_the_endpoint_takes(
    client, db, monkeypatch, enqueued, slack, sender, receiver, big, small
):
    """The count picker's body, captured at the bot client's HTTP seam: the asked full line, changed to 4, and the
    empties as sent. The route takes it, credits the receiver's trip with the count and alerts the admins of the
    dispute (the Slack post is recorded, not sent)."""
    transfer_id, _, landing = _sent_five_full_and_three_empties(client, db, sender, receiver, big, small)
    endpoint, body = bot_body(
        monkeypatch, "confirm_bottle_transfer", transfer_id,
        lines=[{"product_id": big.id, "quantity": 4}], confirmed_empty=3,
    )
    assert (endpoint, body) == (
        CONFIRM.format(transfer_id), {"lines": [{"product_id": big.id, "quantity": 4}], "confirmed_empty": 3},
    )

    counted = client.post(endpoint, json=body, headers=staff_headers(receiver))

    assert counted.status_code == 200, counted.get_data(as_text=True)
    data = counted.get_json()["data"]
    assert (data["status"], data["admins_alerted"], len(slack)) == ("disputed", True, 1)
    assert _counted(data) == [
        ("full", big.id, 5, 4, None, True),
        ("empty", None, 3, 3, None, True),
        ("product", small.id, 0, 0, None, False),
    ]
    stored = _stored(db, DriverBottleSession, landing.id)
    assert (stored.bottles_transferred_in, stored.empties_transferred_in) == (4, 3)


def test_a_count_missing_an_asked_line_is_incomplete(client, db, enqueued, sender, receiver, big, small):
    transfer_id, _, landing = _sent_five_full_and_three_empties(client, db, sender, receiver, big, small)
    received = pushes(enqueued)

    refused = _count(client, receiver, transfer_id, {"lines": []})

    assert refused.status_code == 400, refused.get_data(as_text=True)
    answer = refused.get_json()
    assert (answer["error_code"], answer["details"]) == (
        "BOTTLE_TRANSFER_COUNT_INCOMPLETE",
        {"missing_product_ids": [big.id], "extra_product_ids": [], "missing_empties": True, "validation_errors": []},
    )
    assert _stored(db, DriverBottleTransfer, transfer_id).status == DriverBottleTransferStatus.PENDING
    assert _stored(db, DriverBottleSession, landing.id).bottles_transferred_in == 0
    assert pushes(enqueued) == received


def test_a_non_asked_line_counted_above_zero_is_refused(client, db, enqueued, sender, receiver, big, small):
    transfer_id, _, landing = _sent_five_full_and_three_empties(client, db, sender, receiver, big, small)

    refused = _count(
        client,
        receiver,
        transfer_id,
        {
            "lines": [{"product_id": big.id, "quantity": 5}, {"product_id": small.id, "quantity": 1}],
            "confirmed_empty": 3,
        },
    )

    assert refused.status_code == 400, refused.get_data(as_text=True)
    answer = refused.get_json()
    assert (answer["error_code"], answer["details"]) == (
        "TRANSFER_LINE_NOT_ASKED",
        {"kind": "product", "product_id": small.id, "validation_errors": []},
    )
    assert _stored(db, DriverBottleTransfer, transfer_id).status == DriverBottleTransferStatus.PENDING
    assert _stored(db, DriverBottleSession, landing.id).bottles_transferred_in == 0


def test_the_old_count_body_keeps_todays_acceptance(client, db, enqueued, slack, sender, receiver, big, small):
    """The running bot's body still answers every line, a line that was not asked included: one 10 L more disputes."""
    transfer_id, _, landing = _sent_five_full_and_three_empties(client, db, sender, receiver, big, small)

    counted = _count(
        client,
        receiver,
        transfer_id,
        {"confirmed_full": 5, "confirmed_empty": 3, "units": [{"product_id": small.id, "quantity": 1}]},
    )

    assert counted.status_code == 200, counted.get_data(as_text=True)
    data = counted.get_json()["data"]
    assert (data["status"], data["receiver_session_id"]) == ("disputed", landing.id)
    assert _counted(data) == [
        ("full", big.id, 5, 5, None, True),
        ("empty", None, 3, 3, None, True),
        ("product", small.id, 0, 1, None, True),
    ]


@pytest.mark.parametrize(
    "body, error",
    [
        (
            {"confirm_as_declared": True, "lines": []},
            "send confirmAsDeclared, or lines, never both",
        ),
        (
            {"lines": [], "confirmed_full": 5, "confirmed_empty": 3},
            MIXED,
        ),
    ],
    ids=["confirm-as-declared-with-lines", "lines-with-confirmed-full"],
)
def test_a_count_body_with_lines_and_another_count_is_refused(
    client, db, enqueued, sender, receiver, big, small, body, error
):
    transfer_id, _, _ = _sent_five_full_and_three_empties(client, db, sender, receiver, big, small)

    refused = _count(client, receiver, transfer_id, body)

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["errors"] == [error]
    assert _stored(db, DriverBottleTransfer, transfer_id).status == DriverBottleTransferStatus.PENDING


def _disputed_four_of_five(client, db, sender, receiver, big, small):
    """The transfer of 5 x 19 L + 3 empties, counted by Bobur as 4 x 19 L + 3 empties: DISPUTED."""
    transfer_id, sender_trip, landing = _sent_five_full_and_three_empties(client, db, sender, receiver, big, small)
    counted = _count(
        client, receiver, transfer_id, {"lines": [{"product_id": big.id, "quantity": 4}], "confirmed_empty": 3}
    )
    assert counted.status_code == 200, counted.get_data(as_text=True)
    assert counted.get_json()["data"]["status"] == "disputed"
    return transfer_id, sender_trip, landing


def test_a_resolve_over_the_asked_lines(
    client, db, admin_claim_headers, enqueued, slack, sender, receiver, big, small
):
    transfer_id, sender_trip, landing = _disputed_four_of_five(client, db, sender, receiver, big, small)

    resolved = client.post(
        RESOLVE.format(transfer_id),
        json={
            "resolvedLines": [{"productId": big.id, "quantity": 4}],
            "resolvedEmpty": 3,
            "resolutionNotes": "Counted again",
        },
        headers=admin_claim_headers,
    )

    assert resolved.status_code == 200, resolved.get_data(as_text=True)
    data = resolved.get_json()["data"]
    assert data["status"] == "resolved"
    assert _counted(data) == [
        ("full", big.id, 5, 4, 4, True),
        ("empty", None, 3, 3, 3, True),
        ("product", small.id, 0, 0, 0, False),
    ]
    sent_from = _stored(db, DriverBottleSession, sender_trip.id)
    assert (sent_from.bottles_transferred_out, sent_from.empties_transferred_out) == (4, 3)
    assert [(line.product_id, line.transferred_out) for line in sent_from.unit_lines] == [(small.id, 0)]
    landed = _stored(db, DriverBottleSession, landing.id)
    assert (landed.bottles_transferred_in, landed.empties_transferred_in) == (4, 3)


def test_a_resolve_naming_a_line_that_was_not_asked_is_refused(
    client, db, admin_claim_headers, enqueued, slack, sender, receiver, big, small
):
    transfer_id, sender_trip, _ = _disputed_four_of_five(client, db, sender, receiver, big, small)

    refused = client.post(
        RESOLVE.format(transfer_id),
        json={
            "resolvedLines": [{"productId": big.id, "quantity": 4}, {"productId": small.id, "quantity": 2}],
            "resolvedEmpty": 3,
            "resolutionNotes": "Counted again",
        },
        headers=admin_claim_headers,
    )

    assert refused.status_code == 400, refused.get_data(as_text=True)
    answer = refused.get_json()
    assert (answer["error_code"], answer["details"]) == (
        "TRANSFER_LINE_NOT_ASKED",
        {"kind": "product", "product_id": small.id, "validation_errors": []},
    )
    assert _stored(db, DriverBottleTransfer, transfer_id).status == DriverBottleTransferStatus.DISPUTED
    assert _stored(db, DriverBottleSession, sender_trip.id).bottles_transferred_out == 5


def test_a_pre_change_transfer_resolved_with_resolved_lines(client, db, admin_claim_headers, sender, receiver, big):
    """Disputed before the change: no unit lines, and no empties count (NULL). Aziz declared 4 x 19 L, Bobur counted
    3 and was credited 3. The office sends the full line only: the empties were not asked, so they resolve to 0."""
    sender_trip = trip(db, sender, bottles=10)
    sender_trip.bottles_transferred_out = 4
    landing = trip(db, receiver, bottles=2)
    landing.bottles_transferred_in = 3
    transfer = DriverBottleTransfer(
        transfer_ref="TRF-OLD-DISPUTED",
        sender_session_id=sender_trip.id,
        sender_driver_id=sender.id,
        receiver_driver_id=receiver.id,
        receiver_session_id=landing.id,
        declared_quantity=4,
        declared_empty_quantity=0,
        confirmed_quantity=3,
        confirmed_empty_quantity=None,
        status=DriverBottleTransferStatus.DISPUTED,
        confirmed_at=datetime.now(timezone.utc),
    )
    db.session.add(transfer)
    db.session.commit()

    resolved = client.post(
        RESOLVE.format(transfer.id),
        json={"resolvedLines": [{"productId": big.id, "quantity": 4}], "resolutionNotes": "Counted again"},
        headers=admin_claim_headers,
    )

    assert resolved.status_code == 200, resolved.get_data(as_text=True)
    assert _counted(resolved.get_json()["data"]) == [
        ("full", big.id, 4, 4, 4, True),
        ("empty", None, 0, 0, 0, False),
    ]
    stored = _stored(db, DriverBottleTransfer, transfer.id)
    assert (stored.status, stored.confirmed_quantity, stored.confirmed_empty_quantity) == (
        DriverBottleTransferStatus.RESOLVED,
        4,
        0,
    )
    landed = _stored(db, DriverBottleSession, landing.id)
    assert (landed.bottles_transferred_in, landed.empties_transferred_in or 0) == (4, 0)
    assert _stored(db, DriverBottleSession, sender_trip.id).bottles_transferred_out == 4


def test_the_old_resolve_body_still_resolves(
    client, db, admin_claim_headers, enqueued, slack, sender, receiver, big, small
):
    transfer_id, sender_trip, landing = _disputed_four_of_five(client, db, sender, receiver, big, small)

    resolved = client.post(
        RESOLVE.format(transfer_id),
        json={
            "resolvedFull": 4,
            "resolvedEmpty": 3,
            "resolvedUnits": [{"productId": small.id, "quantity": 0}],
            "resolutionNotes": "Counted again",
        },
        headers=admin_claim_headers,
    )

    assert resolved.status_code == 200, resolved.get_data(as_text=True)
    assert _counted(resolved.get_json()["data"]) == [
        ("full", big.id, 5, 4, 4, True),
        ("empty", None, 3, 3, 3, True),
        ("product", small.id, 0, 0, 0, False),
    ]
    landed = _stored(db, DriverBottleSession, landing.id)
    assert (landed.bottles_transferred_in, landed.empties_transferred_in) == (4, 3)


def test_the_old_resolve_body_still_needs_both_counts(
    client, db, admin_claim_headers, enqueued, slack, sender, receiver, big, small
):
    transfer_id, _, _ = _disputed_four_of_five(client, db, sender, receiver, big, small)

    refused = client.post(
        RESOLVE.format(transfer_id),
        json={"resolvedEmpty": 3, "resolutionNotes": "Counted again"},
        headers=admin_claim_headers,
    )

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["errors"] == ["resolvedFull and resolvedEmpty go together"]
    assert _stored(db, DriverBottleTransfer, transfer_id).status == DriverBottleTransferStatus.DISPUTED


# --------------------------------------------------------------------------- #
# A line for a product the transfer does not carry: 0 is tolerated, above 0 refused (pre-flight row 20 / B11, as the
# close does for a product the trip lacks)
# --------------------------------------------------------------------------- #


def _sent_five_full_from_a_nineteen_only_trip(client, db, sender, receiver, big):
    """Aziz (10 x 19 L, no 10 L line) sends Bobur 5 x 19 L: the transfer carries no 10 L line at all."""
    trip(db, sender, bottles=10)
    sent = _send(client, sender, {"receiver_driver_id": receiver.id, "lines": [{"product_id": big.id, "quantity": 5}]})
    assert sent.status_code == 201, sent.get_data(as_text=True)
    assert [line["kind"] for line in sent.get_json()["data"]["lines"]] == ["full", "empty"]
    return sent.get_json()["data"]["id"]


def test_a_count_line_at_zero_for_a_product_the_transfer_lacks_is_tolerated(
    client, db, enqueued, sender, receiver, big, small
):
    transfer_id = _sent_five_full_from_a_nineteen_only_trip(client, db, sender, receiver, big)

    counted = _count(
        client,
        receiver,
        transfer_id,
        {"lines": [{"product_id": big.id, "quantity": 5}, {"product_id": small.id, "quantity": 0}]},
    )

    assert counted.status_code == 200, counted.get_data(as_text=True)
    data = counted.get_json()["data"]
    assert data["status"] == "confirmed"
    assert _counted(data) == [("full", big.id, 5, 5, None, True), ("empty", None, 0, 0, None, False)]


def test_a_count_line_above_zero_for_a_product_the_transfer_lacks_is_refused(
    client, db, enqueued, sender, receiver, big, small
):
    transfer_id = _sent_five_full_from_a_nineteen_only_trip(client, db, sender, receiver, big)

    refused = _count(
        client,
        receiver,
        transfer_id,
        {"lines": [{"product_id": big.id, "quantity": 5}, {"product_id": small.id, "quantity": 2}]},
    )

    assert refused.status_code == 400, refused.get_data(as_text=True)
    answer = refused.get_json()
    assert (answer["error_code"], answer["details"]) == (
        "BOTTLE_TRANSFER_COUNT_INCOMPLETE",
        {"missing_product_ids": [], "extra_product_ids": [small.id], "missing_empties": False, "validation_errors": []},
    )
    assert _stored(db, DriverBottleTransfer, transfer_id).status == DriverBottleTransferStatus.PENDING


@pytest.mark.parametrize("extra, status", [(0, 200), (2, 400)], ids=["zero-tolerated", "above-zero-refused"])
def test_a_resolve_line_for_a_product_the_transfer_lacks(
    client, db, admin_claim_headers, enqueued, slack, sender, receiver, big, small, extra, status
):
    transfer_id = _sent_five_full_from_a_nineteen_only_trip(client, db, sender, receiver, big)
    counted = _count(client, receiver, transfer_id, {"lines": [{"product_id": big.id, "quantity": 4}]})
    assert counted.get_json()["data"]["status"] == "disputed", counted.get_data(as_text=True)

    resolved = client.post(
        RESOLVE.format(transfer_id),
        json={
            "resolvedLines": [{"productId": big.id, "quantity": 5}, {"productId": small.id, "quantity": extra}],
            "resolutionNotes": "Counted again",
        },
        headers=admin_claim_headers,
    )

    assert resolved.status_code == status, resolved.get_data(as_text=True)
    if status == 200:
        assert _counted(resolved.get_json()["data"]) == [
            ("full", big.id, 5, 5, 5, True),
            ("empty", None, 0, 0, 0, False),
        ]
    else:
        answer = resolved.get_json()
        assert (answer["error_code"], answer["details"]) == (
            "BOTTLE_TRANSFER_COUNT_INCOMPLETE",
            {
                "missing_product_ids": [],
                "extra_product_ids": [small.id],
                "missing_empties": False,
                "validation_errors": [],
            },
        )
        assert _stored(db, DriverBottleTransfer, transfer_id).status == DriverBottleTransferStatus.DISPUTED


# --------------------------------------------------------------------------- #
# The receiver's trip carries the products handed over, and only those (dev drive O2)
# --------------------------------------------------------------------------- #

CURRENT = "/api/v1/staff/bottles/session/current"
CLOSE = "/api/v1/staff/bottles/session/close"


def _trip_lines(client, driver):
    """The driver's open trip as (product_id, transferred_in) per line, and its old `units` key's product ids."""
    data = client.get(CURRENT, headers=staff_headers(driver)).get_json()["data"]
    return (
        [(line["product_id"], line["transferred_in"]) for line in data["lines"]],
        [unit["product_id"] for unit in data["units"]],
    )


def test_a_receiver_handed_only_the_returnable_water_gets_no_line_for_the_rest(
    client, db, enqueued, sender, receiver, big, small
):
    """Aziz (10 x 19 L, 8 x 10 L, 18 empties) hands Bobur, who has nothing open, 5 x 19 L only; Bobur counts them.
    The trip the hand-off opens has the 19 L line (its empties block on it), no 10 L line, so Bobur's Close asks that
    one line and closes with the bot's body."""
    _loaded_trip(db, sender, small)
    sent = _send(client, sender, {"receiver_driver_id": receiver.id, "lines": [{"product_id": big.id, "quantity": 5}]})
    assert sent.status_code == 201, sent.get_data(as_text=True)

    transfer_id = sent.get_json()["data"]["id"]
    counted = _count(client, receiver, transfer_id, {"lines": [{"product_id": big.id, "quantity": 5}]})

    assert counted.status_code == 200, counted.get_data(as_text=True)
    assert counted.get_json()["data"]["status"] == "confirmed"
    assert _trip_lines(client, receiver) == ([(big.id, 5)], [small.id])  # the old `units` key keeps the row at 0
    closed = client.post(
        CLOSE, json={"lines": [{"product_id": big.id, "quantity": 5}]}, headers=staff_headers(receiver)
    )
    assert closed.status_code == 200, closed.get_data(as_text=True)
    closed_lines = closed.get_json()["data"]["lines"]
    returned = [(line["product_id"], line["returned"], line["discrepancy"]) for line in closed_lines]
    assert returned == [(big.id, 5, 0)]


def test_a_receiver_handed_ten_litre_too_gets_its_line(client, db, enqueued, sender, receiver, big, small):
    """The same hand-off with 3 x 10 L beside the 19 L: the receiver's trip has both lines, each with what came in."""
    _loaded_trip(db, sender, small)
    sent = _send(
        client,
        sender,
        {
            "receiver_driver_id": receiver.id,
            "lines": [{"product_id": big.id, "quantity": 5}, {"product_id": small.id, "quantity": 3}],
        },
    )
    assert sent.status_code == 201, sent.get_data(as_text=True)

    counted = _count(
        client,
        receiver,
        sent.get_json()["data"]["id"],
        {"lines": [{"product_id": big.id, "quantity": 5}, {"product_id": small.id, "quantity": 3}]},
    )

    assert counted.status_code == 200, counted.get_data(as_text=True)
    assert _trip_lines(client, receiver) == ([(big.id, 5), (small.id, 3)], [small.id])


def test_a_resolve_that_opens_the_receivers_trip_gives_it_only_what_arrived(
    client, db, admin_claim_headers, enqueued, slack, sender, receiver, big, small
):
    """Bobur counted 0 of Aziz's 5 x 19 L (nothing opened for him); the office resolves 5: the trip it opens for Bobur
    has the 19 L line only, though the transfer also carries Aziz's 10 L line at 0."""
    _loaded_trip(db, sender, small)
    sent = _send(client, sender, {"receiver_driver_id": receiver.id, "lines": [{"product_id": big.id, "quantity": 5}]})
    transfer_id = sent.get_json()["data"]["id"]
    counted = _count(client, receiver, transfer_id, {"lines": [{"product_id": big.id, "quantity": 0}]})
    assert counted.get_json()["data"]["status"] == "disputed", counted.get_data(as_text=True)
    assert DriverBottleSession.query.filter_by(driver_user_id=receiver.id).count() == 0

    resolved = client.post(
        RESOLVE.format(transfer_id),
        json={"resolvedLines": [{"productId": big.id, "quantity": 5}], "resolutionNotes": "Counted again"},
        headers=admin_claim_headers,
    )

    assert resolved.status_code == 200, resolved.get_data(as_text=True)
    assert _trip_lines(client, receiver) == ([(big.id, 5)], [small.id])  # the old `units` key keeps the row at 0


# --------------------------------------------------------------------------- #
# An office resolve after the receiver closed: what it leaves on the closed trip still shows (one presence rule)
# --------------------------------------------------------------------------- #

ADMIN_SESSION = "/api/v1/admin/bottles/sessions/{}"


def test_a_resolve_that_takes_a_closed_trips_hand_off_back_to_zero_still_shows_its_discrepancies(
    client, db, admin_claim_headers, enqueued, slack, sender, receiver, big
):
    """Aziz (10 x 19 L, 5 empties) sends Bobur, who has nothing open, 5 x 19 L and 3 empties; Bobur counts 3 and 2
    (disputed), so his count opens him a trip with what he counted, and he closes it returning exactly that: 5, full
    and empties together. The office then finds nothing really moved and resolves 0 and 0: Bobur's closed trip has
    every tally back at 0 but a typed return of 5, so it is 5 over. The returnable line (with its empties block) still
    shows, with that discrepancy, on the admin trip page."""
    trip(db, sender, bottles=10, collected=5)
    sent = _send(
        client,
        sender,
        {"receiver_driver_id": receiver.id, "lines": [{"product_id": big.id, "quantity": 5}], "empty_quantity": 3},
    )
    transfer_id = sent.get_json()["data"]["id"]
    counted = _count(
        client, receiver, transfer_id, {"lines": [{"product_id": big.id, "quantity": 3}], "confirmed_empty": 2}
    )
    assert counted.get_json()["data"]["status"] == "disputed", counted.get_data(as_text=True)
    closed = client.post(
        CLOSE, json={"lines": [{"product_id": big.id, "quantity": 5}]}, headers=staff_headers(receiver)
    )
    assert closed.status_code == 200, closed.get_data(as_text=True)
    landing_id = closed.get_json()["data"]["id"]

    resolved = client.post(
        RESOLVE.format(transfer_id),
        json={"resolvedLines": [{"productId": big.id, "quantity": 0}], "resolvedEmpty": 0, "resolutionNotes": "None"},
        headers=admin_claim_headers,
    )

    assert resolved.status_code == 200, resolved.get_data(as_text=True)
    data = client.get(ADMIN_SESSION.format(landing_id), headers=admin_claim_headers).get_json()["data"]
    assert [
        (line["product_id"], line["transferred_in"], line["on_board"], line["returned"], line["discrepancy"])
        for line in data["lines"]
    ] == [(big.id, 0, 0, 5, -5)]
    empties = data["lines"][0]["empties"]
    assert (empties["transferred_in"], empties["on_board"]) == (0, 0)
    assert (data["bottles_returned_to_warehouse"], data["discrepancy"], data["has_discrepancy"]) == (5, -5, True)


# --------------------------------------------------------------------------- #
# A product setting changed while a transfer waits: the count and the resolve follow the transfer's own lines
# (lock audit F1; the 10 L design §6.1 lets the save through, since a pending or disputed transfer never blocks it)
# --------------------------------------------------------------------------- #

ADMIN_PRODUCTS = "/api/v1/admin/products"


def _ten_litre_sent_then_made_returnable(client, db, admin_claim_headers, sender, receiver, small, *, count=None):
    """Aziz (3 x 10 L on his trip) sends Bobur, who has nothing open, the 3 x 10 L by `lines` and closes at the depot.
    When `count` is given Bobur counts that many first (0 disputes it and opens him nothing). With no trip open
    anywhere, the office makes the 10 L returnable through the Products page's edit modal (its row from the listing,
    Tracks Returnable Bottles on, the trip setting off): allowed. Returns the transfer id."""
    trip(db, sender, units={small.id: 3})
    sent = _send(client, sender, {"receiver_driver_id": receiver.id, "lines": [{"product_id": small.id, "quantity": 3}]})
    assert sent.status_code == 201, sent.get_data(as_text=True)
    transfer_id = sent.get_json()["data"]["id"]
    closed = client.post(
        CLOSE, json={"lines": [{"product_id": small.id, "quantity": 0}]}, headers=staff_headers(sender)
    )
    assert closed.status_code == 200, closed.get_data(as_text=True)
    if count is not None:
        counted = _count(client, receiver, transfer_id, {"lines": [{"product_id": small.id, "quantity": count}]})
        assert counted.status_code == 200, counted.get_data(as_text=True)
    assert DriverBottleSession.query.filter_by(status=DriverBottleSessionStatus.OPEN).count() == 0

    listing = client.get(ADMIN_PRODUCTS, headers=admin_claim_headers)
    assert listing.status_code == 200, listing.get_data(as_text=True)
    row = next(item for item in listing.get_json()["data"]["items"] if item["id"] == small.id)
    row.update(tracks_returnable_bottles=True, returnable_bottles_per_unit=1, counted_on_bottle_trip=False)
    saved = client.put(f"{ADMIN_PRODUCTS}/{small.id}", json=row, headers=admin_claim_headers)
    assert saved.status_code == 200, saved.get_data(as_text=True)
    relisted = client.get(ADMIN_PRODUCTS, headers=admin_claim_headers).get_json()["data"]["items"]
    assert next(item for item in relisted if item["id"] == small.id)["on_driver_trip_locked"] == "returnable"
    return transfer_id


def test_a_count_after_the_product_turned_returnable_lands_on_the_transfers_own_line(
    client, db, admin_claim_headers, enqueued, sender, receiver, big, small
):
    """Bobur's inbox still shows the 10 L as the transfer's unit line, and his count of 3 lands there: on the
    transfer's 10 L line and on a 10 L line of the trip the count opens him, never on the bottle columns."""
    transfer_id = _ten_litre_sent_then_made_returnable(client, db, admin_claim_headers, sender, receiver, small)

    counted = _count(client, receiver, transfer_id, {"lines": [{"product_id": small.id, "quantity": 3}]})

    assert counted.status_code == 200, counted.get_data(as_text=True)
    data = counted.get_json()["data"]
    assert data["status"] == "confirmed"
    assert _counted(data) == [
        ("full", big.id, 0, 0, None, False),
        ("empty", None, 0, 0, None, False),
        ("product", small.id, 3, 3, None, True),
    ]
    landing = _stored(db, DriverBottleSession, data["receiver_session_id"])
    assert (landing.driver_user_id, landing.bottles_transferred_in, landing.empties_transferred_in) == (
        receiver.id,
        0,
        0,
    )
    assert [(line.product_id, line.transferred_in) for line in landing.unit_lines] == [(small.id, 3)]
    assert _trip_lines(client, receiver) == ([(small.id, 3)], [small.id])


def test_a_resolve_after_the_product_turned_returnable_lands_on_the_transfers_own_line(
    client, db, admin_claim_headers, enqueued, slack, sender, receiver, big, small
):
    """Bobur counted 0 of the 3 x 10 L (disputed, nothing opened for him); the 10 L is then made returnable. The
    office resolves 3 on the transfer's 10 L line: the trip it opens for Bobur gets them on its 10 L line."""
    transfer_id = _ten_litre_sent_then_made_returnable(
        client, db, admin_claim_headers, sender, receiver, small, count=0
    )

    resolved = client.post(
        RESOLVE.format(transfer_id),
        json={"resolvedLines": [{"productId": small.id, "quantity": 3}], "resolutionNotes": "Counted again"},
        headers=admin_claim_headers,
    )

    assert resolved.status_code == 200, resolved.get_data(as_text=True)
    data = resolved.get_json()["data"]
    assert data["status"] == "resolved"
    assert _counted(data) == [
        ("full", big.id, 0, 0, 0, False),
        ("empty", None, 0, 0, 0, False),
        ("product", small.id, 3, 0, 3, True),
    ]
    landing = _stored(db, DriverBottleSession, data["receiver_session_id"])
    assert (landing.driver_user_id, landing.bottles_transferred_in, landing.empties_transferred_in) == (
        receiver.id,
        0,
        0,
    )
    assert [(line.product_id, line.transferred_in) for line in landing.unit_lines] == [(small.id, 3)]
    assert _trip_lines(client, receiver) == ([(small.id, 3)], [small.id])


# --------------------------------------------------------------------------- #
# The trip a later count opens keeps its own lines too: its close, its send and the office force-close sort a request's
# `lines` by the trip's own unit rows under the trip lock, never by the product's setting today (lock audit F1).
# --------------------------------------------------------------------------- #

FORCE_CLOSE = ADMIN_SESSION + "/force-close"


def _bobur_counted_three_after_the_switch(client, db, admin_claim_headers, sender, receiver, small):
    """The audit scenario up to Bobur's count: Aziz sends Bobur 3 x 10 L and closes, the office makes the 10 L
    returnable with no trip open, Bobur counts 3. Bobur's new trip carries the 10 L on its unit line and nothing else.
    Returns his trip's id."""
    transfer_id = _ten_litre_sent_then_made_returnable(client, db, admin_claim_headers, sender, receiver, small)
    counted = _count(client, receiver, transfer_id, {"lines": [{"product_id": small.id, "quantity": 3}]})
    assert counted.status_code == 200, counted.get_data(as_text=True)
    current = client.get(CURRENT, headers=staff_headers(receiver)).get_json()["data"]
    assert [(line["product_id"], line["returnable"], line["on_board"]) for line in current["lines"]] == [
        (small.id, False, 3)
    ]
    assert [line["empties"] for line in current["lines"]] == [None]
    return current["id"]


def _returns(data):
    """Each closed trip line as (product_id, returnable, returned, discrepancy)."""
    return [(line["product_id"], line["returnable"], line["returned"], line["discrepancy"]) for line in data["lines"]]


def _no_bottle_column_figures(db, session_id, *, returned):
    """Bobur's trip as stored: nothing on the 18.9 L columns, and `returned` as its combined return column (None
    while the trip is open)."""
    session = _stored(db, DriverBottleSession, session_id)
    assert (session.bottles_loaded, session.bottles_transferred_in, session.bottles_transferred_out) == (0, 0, 0)
    assert session.bottles_returned_to_warehouse == returned
    return session


def test_a_close_after_the_product_turned_returnable_returns_the_trips_own_line(
    client, db, admin_claim_headers, enqueued, sender, receiver, big, small
):
    """Bobur closes with the new bot's body, one line per line of his trip: the 10 L line. It is returned on the
    trip's 10 L unit row, not refused as a missing line and not booked on the bottle columns."""
    session_id = _bobur_counted_three_after_the_switch(client, db, admin_claim_headers, sender, receiver, small)

    closed = client.post(
        CLOSE, json={"lines": [{"product_id": small.id, "quantity": 3}]}, headers=staff_headers(receiver)
    )

    assert closed.status_code == 200, closed.get_data(as_text=True)
    data = closed.get_json()["data"]
    assert data["status"] == "closed"
    assert _returns(data) == [(small.id, False, 3, 0)]
    assert [line["empties"] for line in data["lines"]] == [None]
    session = _no_bottle_column_figures(db, session_id, returned=0)
    assert [(line.product_id, line.returned, line.discrepancy) for line in session.unit_lines] == [(small.id, 3, 0)]


def test_a_send_after_the_product_turned_returnable_goes_on_the_transfers_unit_line(
    client, db, admin_claim_headers, enqueued, sender, receiver, big, small
):
    """Bobur sends the 3 x 10 L on to Aziz with the new body: they leave his trip's 10 L line and the transfer carries
    them on its 10 L unit line, its full line at 0."""
    session_id = _bobur_counted_three_after_the_switch(client, db, admin_claim_headers, sender, receiver, small)

    sent = _send(client, receiver, {"receiver_driver_id": sender.id, "lines": [{"product_id": small.id, "quantity": 3}]})

    assert sent.status_code == 201, sent.get_data(as_text=True)
    data = sent.get_json()["data"]
    assert _counted(data) == [
        ("full", big.id, 0, None, None, False),
        ("empty", None, 0, None, None, False),
        ("product", small.id, 3, None, None, True),
    ]
    transfer = _stored(db, DriverBottleTransfer, data["id"])
    assert (transfer.declared_quantity, transfer.declared_empty_quantity) == (0, 0)
    assert [(line.product_id, line.declared) for line in transfer.unit_lines] == [(small.id, 3)]
    session = _no_bottle_column_figures(db, session_id, returned=None)
    assert [(line.product_id, line.transferred_out) for line in session.unit_lines] == [(small.id, 3)]


def test_a_force_close_after_the_product_turned_returnable_returns_the_trips_own_line(
    client, db, admin_claim_headers, enqueued, sender, receiver, big, small
):
    """The office force-closes Bobur's trip with the new body, the 10 L line at 3: returned on the trip's 10 L unit
    row, nothing on the bottle columns."""
    session_id = _bobur_counted_three_after_the_switch(client, db, admin_claim_headers, sender, receiver, small)

    closed = client.post(
        FORCE_CLOSE.format(session_id),
        json={"reason": "Driver left the phone at the depot", "lines": [{"productId": small.id, "quantity": 3}]},
        headers=admin_claim_headers,
    )

    assert closed.status_code == 200, closed.get_data(as_text=True)
    data = closed.get_json()["data"]
    assert data["status"] == "force_closed"
    assert _returns(data) == [(small.id, False, 3, 0)]
    session = _no_bottle_column_figures(db, session_id, returned=0)
    assert [(line.product_id, line.returned, line.discrepancy) for line in session.unit_lines] == [(small.id, 3, 0)]
