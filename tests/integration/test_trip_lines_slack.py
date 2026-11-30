"""Slack names the returnable product like any product (spec 2026-11-25 §7, B26).

The admins' Slack alerts read a transfer's lines through `_slack_transfer_lines` and a closed trip's discrepancies
through `_slack_trip_discrepancies`. The returnable full line reads `{n} × {product name}` like every product line;
its empties follow it as ` + {n} empty` when not 0 (spec §16.1 R2). A closed trip prints the returnable line by name
with its one combined discrepancy of full bottles and empties, whichever body closed it, then each one-way line.

Driven through the routes the staff bot calls, with the bodies it sends; only Slack (`slack`) and the Celery publish
(`enqueued`) are recorded.
"""

from datetime import datetime

import pytest

from business_app.models.bottle import DriverBottleTransfer
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    CLOSE,
    CONFIRM,
    REJECT,
    TASHKENT,
    big,
    dispute_alert,
    posted_alert,
    receiver,
    reject_alert,
    sender,
    sent_transfer,
    slack,
    small,
    staff_headers,
    trip,
)

pytestmark = pytest.mark.integration


def test_a_dispute_names_the_returnable_product(client, db, enqueued, slack, sender, receiver, big, small):  # noqa: F811
    """Aziz sends 10 bottles of water, 4 empties and 2 of the 10 L; Bobur counts one bottle of water short."""
    trip(db, sender, bottles=10, units={small.id: 2}, collected=4)
    trip(db, receiver)
    transfer_id = sent_transfer(client, sender, receiver, full=10, empty=4, units={small.id: 2})

    before = datetime.now(TASHKENT)
    counted = client.post(
        CONFIRM.format(transfer_id),
        json={"confirmed_full": 9, "confirmed_empty": 4, "units": [{"product_id": small.id, "quantity": 2}]},
        headers=staff_headers(receiver),
    )
    after = datetime.now(TASHKENT)

    assert counted.status_code == 200, counted.get_data(as_text=True)
    text, stamp = posted_alert(slack, before, after)
    ref = db.session.get(DriverBottleTransfer, transfer_id).transfer_ref
    assert text == dispute_alert(
        ref,
        sender="Aziz",
        receiver="Bobur",
        declared="10 × 19 Litr suv + 4 empty + 2 × 10 Litr suv",
        counted="9 × 19 Litr suv + 4 empty + 2 × 10 Litr suv",
        difference="19 Litr suv -1, 10 Litr suv 0",
        stamp=stamp,
    )


@pytest.mark.parametrize("shape", ["new", "old"])
def test_a_reject_onto_a_closed_trip_prints_the_returnable_line_by_name(
    client, db, enqueued, slack, sender, receiver, big, small, shape  # noqa: F811
):
    """Aziz sent 2 bottles of water and 1 empty, then closed returning 13, full and empties together, of the 11 he
    still held. Bobur rejects: the 3 are back on the trip, which now holds 14 against 13 returned, one short. Either
    close body prints the same line."""
    trip(db, sender, bottles=10, collected=4)
    transfer_id = sent_transfer(client, sender, receiver, full=2, empty=1)
    new_body = {"lines": [{"product_id": big.id, "quantity": 13}]}
    body = new_body if shape == "new" else {"bottles_returned_to_warehouse": 13}
    closed = client.post(CLOSE, json=body, headers=staff_headers(sender))
    assert closed.status_code == 200, closed.get_data(as_text=True)

    before = datetime.now(TASHKENT)
    rejected = client.post(REJECT.format(transfer_id), headers=staff_headers(receiver))
    after = datetime.now(TASHKENT)

    assert rejected.status_code == 200, rejected.get_data(as_text=True)
    ref = db.session.get(DriverBottleTransfer, transfer_id).transfer_ref
    text, stamp = posted_alert(slack, before, after)
    assert text == reject_alert(
        ref,
        sender="Aziz",
        receiver="Bobur",
        lines="2 × 19 Litr suv + 1 empty",
        trip_line="closed before the reject; discrepancies recomputed: 19 Litr suv +1",
        stamp=stamp,
    )


def test_a_reject_onto_a_ten_litre_only_trip_prints_only_its_line(
    client, db, enqueued, slack, sender, receiver, big, small  # noqa: F811
):
    """Aziz's trip carries 8 x 10 L and nothing else (19 L exists as a product, his trip never had any). He sent Bobur
    3, then closed returning the 5 left. Bobur rejects: the 3 are back on the closed trip, which is 3 short. Slack
    names the lines the trip publishes (`trip_lines`), so no 19 L line and no empties, which the trip never had."""
    trip(db, sender, units={small.id: 8})
    transfer_id = sent_transfer(client, sender, receiver, units={small.id: 3})
    closed = client.post(
        CLOSE, json={"lines": [{"product_id": small.id, "quantity": 5}]}, headers=staff_headers(sender)
    )
    assert closed.status_code == 200, closed.get_data(as_text=True)

    before = datetime.now(TASHKENT)
    rejected = client.post(REJECT.format(transfer_id), headers=staff_headers(receiver))
    after = datetime.now(TASHKENT)

    assert rejected.status_code == 200, rejected.get_data(as_text=True)
    ref = db.session.get(DriverBottleTransfer, transfer_id).transfer_ref
    text, stamp = posted_alert(slack, before, after)
    assert text == reject_alert(
        ref,
        sender="Aziz",
        receiver="Bobur",
        lines="0 × 19 Litr suv + 3 × 10 Litr suv",
        trip_line="closed before the reject; discrepancies recomputed: 10 Litr suv +3",
        stamp=stamp,
    )


def test_a_reject_onto_a_nineteen_only_trip_leaves_out_its_ten_litre_row_at_zero(
    client, db, enqueued, slack, sender, receiver, big, small  # noqa: F811
):
    """The reject above, on a trip whose open gave it a 10 L row at 0 it never carried: the close writes that row's
    return as 0, and Slack leaves it out, as the trip's screens do."""
    trip(db, sender, bottles=10, units={small.id: 0}, collected=4)
    transfer_id = sent_transfer(client, sender, receiver, full=2, empty=1)
    closed = client.post(CLOSE, json={"lines": [{"product_id": big.id, "quantity": 13}]}, headers=staff_headers(sender))
    assert closed.status_code == 200, closed.get_data(as_text=True)

    before = datetime.now(TASHKENT)
    rejected = client.post(REJECT.format(transfer_id), headers=staff_headers(receiver))
    after = datetime.now(TASHKENT)

    assert rejected.status_code == 200, rejected.get_data(as_text=True)
    ref = db.session.get(DriverBottleTransfer, transfer_id).transfer_ref
    text, stamp = posted_alert(slack, before, after)
    assert text == reject_alert(
        ref,
        sender="Aziz",
        receiver="Bobur",
        lines="2 × 19 Litr suv + 1 empty + 0 × 10 Litr suv",
        trip_line="closed before the reject; discrepancies recomputed: 19 Litr suv +1",
        stamp=stamp,
    )
