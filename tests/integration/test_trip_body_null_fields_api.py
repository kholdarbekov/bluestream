"""An explicit `null` is a field not sent, on every trip body (spec 2026-11-25 §6.4, `_one_trip_shape`).

One helper decides the shape of all six request models (open, close, force-close, send, confirm, resolve): a field
counts as sent only when it is in `model_fields_set` with a value other than `null`. So a client that serializes an
unused field as `null` beside the other shape (the admin page's cleared box, a JSON encoder that writes every key) is
read as the shape it does send, never refused as mixed. Each test drives the route its client calls, with the body
it sends plus the `null`. Only the outbound calls are recorded: the Celery publish (`enqueued`) and the Slack post
(`slack`).
"""

import pytest

from business_app.models.bottle import DriverBottleSession
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    big,
    driver,
    receiver,
    sender,
    slack,
    small,
    staff_headers,
    trip,
)

pytestmark = pytest.mark.integration

OPEN = "/api/v1/staff/bottles/session/open"
CLOSE = "/api/v1/staff/bottles/session/close"
FORCE_CLOSE = "/api/v1/admin/bottles/sessions/{}/force-close"
SEND = "/api/v1/staff/bottles/transfers"
CONFIRM = SEND + "/{}/confirm"
RESOLVE = "/api/v1/admin/bottles/transfers/{}/resolve"


def _stored(db, session_id):
    db.session.expire_all()
    return db.session.get(DriverBottleSession, session_id)


def _sent_five_full(client, db, sender, receiver, big):
    """Aziz (10 x 19 L) sends Bobur 5 x 19 L by lines; returns the transfer id."""
    trip(db, sender, bottles=10)
    sent = client.post(
        SEND,
        json={"receiver_driver_id": receiver.id, "lines": [{"product_id": big.id, "quantity": 5}]},
        headers=staff_headers(sender),
    )
    assert sent.status_code == 201, sent.get_data(as_text=True)
    return sent.get_json()["data"]["id"]


def test_open_reads_a_null_old_field_beside_lines_as_not_sent(client, db, enqueued, driver, big, small):
    opened = client.post(
        OPEN,
        json={"lines": [{"product_id": big.id, "quantity": 40}], "bottles_loaded": None, "notes": None},
        headers=staff_headers(driver),
    )

    assert opened.status_code == 201, opened.get_data(as_text=True)
    assert opened.get_json()["data"]["bottles_loaded"] == 40


def test_open_reads_a_null_lines_beside_the_old_body_as_not_sent(client, db, enqueued, driver, big, small):
    opened = client.post(OPEN, json={"bottles_loaded": 30, "lines": None}, headers=staff_headers(driver))

    assert opened.status_code == 201, opened.get_data(as_text=True)
    assert opened.get_json()["data"]["bottles_loaded"] == 30


def test_close_reads_a_null_beside_either_shape_as_not_sent(client, db, enqueued, driver, big):
    by_lines = trip(db, driver, bottles=40)

    closed = client.post(
        CLOSE,
        json={"lines": [{"product_id": big.id, "quantity": 39}], "bottles_returned_to_warehouse": None},
        headers=staff_headers(driver),
    )

    assert closed.status_code == 200, closed.get_data(as_text=True)
    stored = _stored(db, by_lines.id)
    assert (stored.bottles_returned_to_warehouse, stored.discrepancy) == (39, 1)

    legacy = trip(db, driver, bottles=12)
    closed = client.post(
        CLOSE,
        json={"bottles_returned_to_warehouse": 11, "lines": None},
        headers=staff_headers(driver),
    )

    assert closed.status_code == 200, closed.get_data(as_text=True)
    stored = _stored(db, legacy.id)
    assert (stored.bottles_returned_to_warehouse, stored.discrepancy) == (11, 1)


def test_force_close_reads_a_null_beside_the_new_shape_as_not_sent(client, db, admin_claim_headers, driver, big):
    session = trip(db, driver, bottles=40)

    closed = client.post(
        FORCE_CLOSE.format(session.id),
        json={
            "reason": "Driver left",
            "lines": [{"product_id": big.id, "quantity": 38}],
            "bottles_returned_to_warehouse": None,
            "units_returned": None,
        },
        headers=admin_claim_headers,
    )

    assert closed.status_code == 200, closed.get_data(as_text=True)
    stored = _stored(db, session.id)
    assert (stored.bottles_returned_to_warehouse, stored.discrepancy) == (38, 2)


def test_send_reads_a_null_old_quantity_beside_lines_as_not_sent(client, db, enqueued, sender, receiver, big):
    trip(db, sender, bottles=10)

    sent = client.post(
        SEND,
        json={"receiver_driver_id": receiver.id, "lines": [{"product_id": big.id, "quantity": 5}], "quantity": None},
        headers=staff_headers(sender),
    )

    assert sent.status_code == 201, sent.get_data(as_text=True)
    assert sent.get_json()["data"]["declared_full"] == 5


def test_confirm_reads_a_null_confirmed_full_beside_lines_as_not_sent(client, db, enqueued, sender, receiver, big):
    transfer_id = _sent_five_full(client, db, sender, receiver, big)

    counted = client.post(
        CONFIRM.format(transfer_id),
        json={"lines": [{"product_id": big.id, "quantity": 5}], "confirmed_full": None},
        headers=staff_headers(receiver),
    )

    assert counted.status_code == 200, counted.get_data(as_text=True)
    assert counted.get_json()["data"]["status"] == "confirmed"


def test_resolve_reads_a_null_resolved_full_beside_resolved_lines_as_not_sent(
    client, db, admin_claim_headers, enqueued, slack, sender, receiver, big
):
    transfer_id = _sent_five_full(client, db, sender, receiver, big)
    counted = client.post(
        CONFIRM.format(transfer_id),
        json={"lines": [{"product_id": big.id, "quantity": 4}]},
        headers=staff_headers(receiver),
    )
    assert counted.get_json()["data"]["status"] == "disputed", counted.get_data(as_text=True)

    resolved = client.post(
        RESOLVE.format(transfer_id),
        json={
            "resolvedLines": [{"productId": big.id, "quantity": 4}],
            "resolvedFull": None,
            "resolutionNotes": "Counted again",
        },
        headers=admin_claim_headers,
    )

    assert resolved.status_code == 200, resolved.get_data(as_text=True)
    assert resolved.get_json()["data"]["status"] == "resolved"
