"""The pool re-offer after a transfer, for every product on the trip (spec 2026-11-25, owner decision 5).

Full water of any trip product coming back onto an OPEN trip (a receiver's count, a reject, the office resolve)
offers the pool to auto-assign again; empties alone never do. Driven through the routes the staff bot and the admin
page call, with the bodies they send; only the Celery publish (`enqueued`) is recorded.
"""

import pytest

from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    receiver,
    reoffers,
    sender,
    small,
    staff_headers,
    trip,
)

pytestmark = pytest.mark.integration

TRANSFERS = "/api/v1/staff/bottles/transfers"
CONFIRM = TRANSFERS + "/{}/confirm"
REJECT = TRANSFERS + "/{}/reject"
CLOSE = "/api/v1/staff/bottles/session/close"
RESOLVE = "/api/v1/admin/bottles/transfers/{}/resolve"


def _sent(client, giver, taker, *, empty=0, units=None):
    """The staff bot's send body; its transfer's id."""
    body = {"receiver_driver_id": taker.id, "full_quantity": 0, "empty_quantity": empty}
    if units is not None:
        body["units"] = [{"product_id": product_id, "quantity": quantity} for product_id, quantity in units.items()]
    sent = client.post(TRANSFERS, json=body, headers=staff_headers(giver))
    assert sent.status_code == 201, sent.get_data(as_text=True)
    return sent.get_json()["data"]["id"]


def _confirm(client, taker, transfer_id, body):
    answer = client.post(CONFIRM.format(transfer_id), json=body, headers=staff_headers(taker))
    assert answer.status_code == 200, answer.get_data(as_text=True)


def _close(client, giver, returned):
    """The bot's Close with 10 L lines only: `returned` = {product_id: count}."""
    body = {
        "bottles_returned_to_warehouse": 0,
        "units_returned": [{"productId": pid, "quantity": n} for pid, n in returned.items()],
    }
    answer = client.post(CLOSE, json=body, headers=staff_headers(giver))
    assert answer.status_code == 200, answer.get_data(as_text=True)


def _disputed(client, giver, taker, small, *, declared, counted):  # noqa: F811
    """`declared` x 10 L sent, counted as `counted` by the receiver: DISPUTED."""
    transfer_id = _sent(client, giver, taker, units={small.id: declared})
    _confirm(
        client,
        taker,
        transfer_id,
        {"confirmedFull": 0, "confirmedEmpty": 0, "units": [{"productId": small.id, "quantity": counted}]},
    )
    return transfer_id


def _resolve(client, admin_claim_headers, transfer_id, small, quantity):  # noqa: F811
    return client.post(
        RESOLVE.format(transfer_id),
        json={
            "resolvedFull": 0,
            "resolvedEmpty": 0,
            "resolvedUnits": [{"productId": small.id, "quantity": quantity}],
            "resolutionNotes": "Counted again at the depot",
        },
        headers=admin_claim_headers,
    )


def test_ten_litre_confirmed_onto_an_open_trip_reoffers(client, db, enqueued, sender, receiver, small):  # noqa: F811
    trip(db, sender, units={small.id: 6})
    transfer_id = _sent(client, sender, receiver, units={small.id: 6})
    enqueued.clear()

    _confirm(client, receiver, transfer_id, {"confirmAsDeclared": True})

    assert reoffers(enqueued) == 1


def test_empties_alone_reoffer_nothing(client, db, enqueued, sender, receiver, small):  # noqa: F811
    trip(db, sender, collected=4)
    transfer_id = _sent(client, sender, receiver, empty=4)
    enqueued.clear()

    _confirm(client, receiver, transfer_id, {"confirmAsDeclared": True})

    assert reoffers(enqueued) == 0


def test_a_ten_litre_reject_onto_an_open_trip_reoffers(client, db, enqueued, sender, receiver, small):  # noqa: F811
    trip(db, sender, units={small.id: 6})
    transfer_id = _sent(client, sender, receiver, units={small.id: 6})
    enqueued.clear()

    rejected = client.post(REJECT.format(transfer_id), headers=staff_headers(receiver))

    assert rejected.status_code == 200, rejected.get_data(as_text=True)
    assert reoffers(enqueued) == 1


def test_a_ten_litre_reject_onto_a_closed_trip_reoffers_nothing(
    client, db, enqueued, sender, receiver, small  # noqa: F811
):
    trip(db, sender, units={small.id: 8})
    transfer_id = _sent(client, sender, receiver, units={small.id: 6})
    _close(client, sender, {small.id: 2})
    enqueued.clear()

    rejected = client.post(REJECT.format(transfer_id), headers=staff_headers(receiver))

    assert rejected.status_code == 200, rejected.get_data(as_text=True)
    assert rejected.get_json()["data"]["sender_trip_was_closed"] is True
    assert reoffers(enqueued) == 0


def test_a_resolve_crediting_an_open_trip_reoffers(
    client, db, enqueued, admin_claim_headers, sender, receiver, small  # noqa: F811
):
    """Aziz sent 6 x 10 L, Bobur (a trip open) counted 4; the office resolves 6: 2 x 10 L more land on his open trip."""
    trip(db, sender, units={small.id: 10})
    trip(db, receiver, units={small.id: 2})
    transfer_id = _disputed(client, sender, receiver, small, declared=6, counted=4)
    enqueued.clear()

    resolved = _resolve(client, admin_claim_headers, transfer_id, small, 6)

    assert resolved.status_code == 200, resolved.get_data(as_text=True)
    assert reoffers(enqueued) == 1


def test_a_resolve_taking_water_back_to_an_open_sender_reoffers(
    client, db, enqueued, admin_claim_headers, sender, receiver, small  # noqa: F811
):
    """The office resolves 3 of the 6 sent: 3 x 10 L stay on Aziz's open trip (his out drops by 3)."""
    trip(db, sender, units={small.id: 10})
    trip(db, receiver, units={small.id: 2})
    transfer_id = _disputed(client, sender, receiver, small, declared=6, counted=4)
    enqueued.clear()

    resolved = _resolve(client, admin_claim_headers, transfer_id, small, 3)

    assert resolved.status_code == 200, resolved.get_data(as_text=True)
    assert reoffers(enqueued) == 1


def test_a_resolve_onto_closed_trips_reoffers_nothing(
    client, db, enqueued, admin_claim_headers, sender, receiver, small  # noqa: F811
):
    """Both trips closed before the office resolves 5 (Aziz's out drops by 1, Bobur's in rises by 1): no open truck."""
    trip(db, sender, units={small.id: 10})
    trip(db, receiver, units={small.id: 2})
    transfer_id = _disputed(client, sender, receiver, small, declared=6, counted=4)
    _close(client, sender, {small.id: 4})
    _close(client, receiver, {small.id: 6})
    enqueued.clear()

    resolved = _resolve(client, admin_claim_headers, transfer_id, small, 5)

    assert resolved.status_code == 200, resolved.get_data(as_text=True)
    assert reoffers(enqueued) == 0
