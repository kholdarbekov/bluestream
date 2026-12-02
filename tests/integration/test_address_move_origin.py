"""The customer's move cap is measured from the origin, not from the current pin (spec 2026-11-23 §4.2, Q3), end to
end: deliveries go through the doors staff really use, and the customer moves through every customer pin door with
the bodies the clients really send.

The origin is the pin of the address's last delivery (stamped at Delivered), or a later staff correction, whichever
is newer; else the current pin, whose first customer move leaves a lazy anchor behind it, so the walk is closed
either way. An address without history moves freely and keeps no anchor.

Faked: Celery publishing only (`enqueued`, bound against each task's signature). Every radius is read from
`app.config`; every rule is asked through the real routes or imported.
"""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from flask_jwt_extended import create_access_token

from business_app import db
from business_app.models.bottle import BottleBalance
from business_app.models.order import Order, OrderStatusHistory
from business_app.models.user import UserAddress
from business_app.services import address_guard_service as guard
from shared.enums import DeliveryStatus as S
from shared.enums import OrderStatus
from tests.integration._van_stock_helpers import aziz, pump, put_on_van, van  # noqa: F401  fixtures
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.test_accessory_delivered_paths_api import _stop, bot_delivered, on_van  # noqa: F401  fixture
from tests.integration.test_address_duplicate_guard_e2e import (  # noqa: F401  fixture `uy`
    ADMIN_ADDRESSES,
    CREATE,
    YUNUSABAD,
    _saved,
    _stored_pin,
    bot_pin_body,
    uy,
)
from tests.integration.test_address_pin_linked_accounts import CUSTOMER_DOORS, move_through
from tests.integration.test_admin_order_reschedule import _seed, rostered_driver  # noqa: F401  fixture
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  fixture

pytestmark = pytest.mark.integration

ORDER_STATUS = "/api/v1/admin/orders/{}/status"


@pytest.fixture
def w(app, client, auth_headers, admin_claim_headers, sample_user, rostered_driver, local_noon, enqueued):  # noqa: F811
    """The signed-in customer (`auth_headers`), an admin with the role claim, the rostered driver and local today."""
    return SimpleNamespace(
        client=client,
        me=sample_user,
        headers=auth_headers,
        admin=admin_claim_headers,
        driver=rostered_driver,
        today=local_noon.date(),
        cap=app.config["ADDRESS_MOVE_MAX_M"],
    )


def _deliver(w, address) -> int:
    """A confirmed order to `address`, marked Delivered on the admin Orders page. Its stamp is whatever the address's
    pin is at that moment. No driver holds it: a second open trip of one driver is refused, and a confirmed order is
    one the Orders page may deliver."""
    seed = _seed(address, w.driver, None, w.today)
    response = w.client.put(ORDER_STATUS.format(seed.order_id), json={"status": "delivered"}, headers=w.admin)
    assert response.status_code == 200, response.get_data(as_text=True)
    return seed.order_id


def _move(w, address_id, point, door="move"):
    return move_through(w.client, door, address_id, point, w.headers)


def _too_far(response):
    assert response.status_code == 400, response.get_data(as_text=True)
    body = response.get_json()
    return (body["error_code"], body["details"]["reason"]) == ("ADDRESS_MOVE_TOO_FAR", "TOO_FAR")


def _anchor(address_id):
    db.session.expire_all()
    row = db.session.get(UserAddress, address_id)
    return (row.move_anchor_latitude, row.move_anchor_longitude)


def _ok(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return True


@pytest.mark.parametrize("door", CUSTOMER_DOORS)
def test_the_walk_is_closed_from_the_delivered_pin(w, uy, door):  # noqa: F811
    _deliver(w, uy)

    assert _ok(_move(w, uy.id, at(140), door))
    # 280 m from the delivered pin; only 140 m from the current one, which the old rule allowed.
    assert _too_far(_move(w, uy.id, at(280), door))
    assert _stored_pin(uy.id) == pytest.approx(at(140))
    # 100 m from the delivered pin; 240 m from the current one, which the old rule refused.
    assert _ok(_move(w, uy.id, at(-100), door))
    assert _stored_pin(uy.id) == pytest.approx(at(-100))


def test_a_new_delivery_advances_the_origin(w, uy):  # noqa: F811
    _deliver(w, uy)
    assert _ok(_move(w, uy.id, at(140)))

    second = _deliver(w, uy)

    db.session.expire_all()
    order = db.session.get(Order, second)
    assert (order.delivered_pin_latitude, order.delivered_pin_longitude) == pytest.approx(at(140))
    assert _ok(_move(w, uy.id, at(280)))


def _legacy_null_stamp(w, address):
    """Pre-deploy data: an order delivered before the stamp existed, with its DELIVERED history row."""
    seed = _seed(address, w.driver, S.DELIVERED, w.today, order_status=OrderStatus.DELIVERED)
    db.session.add(
        OrderStatusHistory(
            order_id=seed.order_id,
            old_status=OrderStatus.OUT_FOR_DELIVERY,
            new_status=OrderStatus.DELIVERED,
            changed_at=datetime.now(UTC),
        )
    )
    db.session.commit()


def _open_order_only(w, address):
    _seed(address, w.driver, None, w.today, order_status=OrderStatus.PENDING)


def _bottles_only(w, address):
    db.session.add(BottleBalance(address_id=address.id, balance=Decimal("2")))
    db.session.commit()


@pytest.mark.parametrize(
    "history",
    [
        pytest.param(_legacy_null_stamp, id="legacy_null_stamp"),
        pytest.param(_open_order_only, id="open_order_only"),
        pytest.param(_bottles_only, id="bottles_only"),
    ],
)
def test_history_without_a_stamped_delivery_closes_the_walk_with_the_lazy_anchor(w, uy, history):  # noqa: F811
    history(w, uy)

    assert _ok(_move(w, uy.id, at(140)))
    assert _anchor(uy.id) == pytest.approx(BASE)
    assert _too_far(_move(w, uy.id, at(280)))
    assert _stored_pin(uy.id) == pytest.approx(at(140))


def test_an_address_without_history_moves_freely_and_keeps_no_anchor(w, uy):  # noqa: F811
    assert _ok(_move(w, uy.id, at(2000)))
    assert _ok(_move(w, uy.id, at(4000)))

    assert _anchor(uy.id) == (None, None)
    assert _stored_pin(uy.id) == pytest.approx(at(4000))


def test_a_fallback_pin_with_history_takes_its_first_real_pin_freely(w):
    district_centre = _saved(w.me, YUNUSABAD)
    _deliver(w, district_centre)
    first_real = at(-3000, origin=YUNUSABAD)

    assert _ok(_move(w, district_centre.id, first_real))
    assert _anchor(district_centre.id) == pytest.approx(first_real)
    assert _too_far(_move(w, district_centre.id, at(-3300, origin=YUNUSABAD)))
    assert _stored_pin(district_centre.id) == pytest.approx(first_real)


def _staff_edit(w, address, latitude, longitude):
    """The admin Users page's address edit: the pin only."""
    return w.client.put(
        f"{ADMIN_ADDRESSES.format(address.user_id)}/{address.id}",
        json={"latitude": latitude, "longitude": longitude},
        headers=w.admin,
    )


def test_a_staff_correction_becomes_the_origin(w, uy):  # noqa: F811
    _deliver(w, uy)

    assert _ok(_staff_edit(w, uy, *at(400)))

    assert _anchor(uy.id) == pytest.approx(at(400))
    assert _ok(_move(w, uy.id, at(420)))
    assert _too_far(_move(w, uy.id, at(600)))
    assert _stored_pin(uy.id) == pytest.approx(at(420))


def test_a_staff_correction_sent_as_strings_anchors_numbers(w, uy):  # noqa: F811
    _deliver(w, uy)
    corrected = at(400)

    assert _ok(_staff_edit(w, uy, str(corrected[0]), str(corrected[1])))

    anchor = _anchor(uy.id)
    assert all(type(value) is float for value in anchor), anchor
    assert anchor == corrected


def test_the_duplicate_offer_agrees_with_the_write(w, uy):  # noqa: F811
    _deliver(w, uy)
    assert _ok(_move(w, uy.id, at(140)))

    offered = w.client.post(CREATE, json=bot_pin_body(at(180)), headers=w.headers)
    moved = _move(w, uy.id, at(180))

    assert offered.status_code == 409, offered.get_data(as_text=True)
    assert offered.get_json()["details"]["move_address_id"] is None
    assert _too_far(moved)
    assert _stored_pin(uy.id) == pytest.approx(at(140))


def test_an_accessory_only_delivery_is_a_delivery_for_the_origin(
    app, client, db, aziz, van, pump, on_van, enqueued  # noqa: F811
):
    """Ruling R-4b: the driver reached the pin, so a pump delivered on its own anchors the cap like water does (the
    origin reads every delivery, not the reorder reminders' water-only one)."""
    put_on_van(db, van, pump, 1)
    stop = _stop(db, aziz, [(pump, 1)])
    order_id = stop.order_id
    assert _ok(bot_delivered(client, app, stop, aziz))
    db.session.expire_all()
    address = db.session.get(UserAddress, db.session.get(Order, order_id).delivery_address_id)
    assert (address.latitude, address.longitude) == BASE
    headers = {"Authorization": f"Bearer {create_access_token(identity=str(address.user_id))}"}

    facts = guard._pin_facts([address], with_origin=True)[address.id]
    assert guard.move_origin(address, facts) == (guard.as_point(*BASE), "delivered")
    assert _ok(move_through(client, "move", address.id, at(140), headers))
    assert _anchor(address.id) == (None, None)  # a delivered origin needs no lazy anchor
    assert _too_far(move_through(client, "move", address.id, at(280), headers))
