from datetime import datetime, timezone
from decimal import Decimal

import pytest
from flask_jwt_extended import create_access_token

from business_app import db
from business_app.models.delivery import Delivery, DeliveryPerson
from business_app.models.payment import Payment
from business_app.models.user import User
from business_app.services.cash_collection_service import CashCollectionService
from business_app.utils.password_security import hash_password
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod, UserRole, UserType


def _headers(app, user_id):
    with app.app_context():
        token = create_access_token(identity=str(user_id))
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _make_staff(db, role, email):
    u = User(
        email=email, phone=f"+9989011{role.value[:5]:0>5}", password_hash=hash_password("Passw0rd!"),
        first_name=role.value, last_name="Staff", user_type=UserType.STAFF, role=role, is_verified=True,
    )
    db.session.add(u)
    db.session.commit()
    return u


@pytest.fixture
def seeded_cod(db, sample_order, sample_user, delivery_driver):
    sample_order.status = OrderStatus.DELIVERED
    sample_order.payment_method = PaymentMethod.CASH
    sample_order.total_amount = Decimal("54000")
    sample_order.paid_at = datetime.now(timezone.utc)
    db.session.add(DeliveryPerson(
        user_id=delivery_driver.id, full_name="D", phone=delivery_driver.phone,
        email=delivery_driver.email, is_active=True, is_available=True))
    delivery = Delivery(
        order_id=sample_order.id, delivery_person_id=delivery_driver.id, status=DeliveryStatus.DELIVERED,
        scheduled_date=datetime.now(timezone.utc), scheduled_time_slot="09:00-12:00",
        actual_delivery_time=datetime.now(timezone.utc))
    db.session.add(delivery)
    db.session.commit()
    svc = CashCollectionService()
    svc.ensure_cod_payment_for_order(sample_order)
    svc.post_collection(
        customer_id=sample_user.id, amount=Decimal("54000"), source="delivery_completion",
        collector_user_id=delivery_driver.id, recorded_by_user_id=delivery_driver.id,
        order_id=sample_order.id, delivery_id=delivery.id, notes="seed")
    return sample_order


def test_manager_and_operator_forbidden(app, client, db, seeded_cod):
    manager = _make_staff(db, UserRole.MANAGER, "mgr.cash@example.com")
    operator = _make_staff(db, UserRole.OPERATOR, "op.cash@example.com")
    body = {"new_amount": 60000, "reason": "manager attempt"}
    for user in (manager, operator):
        r = client.post(f"/api/v1/admin/orders/{seeded_cod.id}/collected-cash",
                        json=body, headers=_headers(app, user.id))
        assert r.status_code == 403


def test_admin_preview_then_apply(app, client, db, admin_user, sample_user, seeded_cod):
    preview = client.post(f"/api/v1/admin/orders/{seeded_cod.id}/collected-cash/preview",
                          json={"new_amount": 60000}, headers=_headers(app, admin_user.id))
    assert preview.status_code == 200
    data = preview.get_json()["data"]
    assert data["applied_to_order"] == 54000
    assert data["customer_credit_delta"] == 6000
    assert data["is_editable"] is True

    apply = client.post(f"/api/v1/admin/orders/{seeded_cod.id}/collected-cash",
                        json={"new_amount": 60000, "reason": "driver collected 60k"},
                        headers=_headers(app, admin_user.id))
    assert apply.status_code == 200
    apply_body = apply.get_json()["data"]
    assert apply_body["order_id"] == seeded_cod.id
    assert apply_body["replacement_event_id"] is not None
    assert apply_body["summary"]["applied_to_order"] == 54000
    assert isinstance(apply_body["warnings"], list)
    payment = Payment.query.filter_by(order_id=seeded_cod.id).first()
    assert Decimal(str(payment.amount_collected)) == Decimal("54000")
    assert CashCollectionService().get_customer_prepaid_balance(sample_user.id) == Decimal("6000")


def test_admin_apply_requires_reason(app, client, db, admin_user, seeded_cod):
    r = client.post(f"/api/v1/admin/orders/{seeded_cod.id}/collected-cash",
                    json={"new_amount": 60000, "reason": "x"}, headers=_headers(app, admin_user.id))
    assert r.status_code == 400


# --------------------------------------------------------------------------- #
# B4-02 characterization: the preview's ring holds a prepaid COMPLETED Click payment
# --------------------------------------------------------------------------- #
#
# The customer's one delivery address, three delivered orders, oldest first:
#   D  a cash order of 1 water (15 000), 10 000 collected at the door: 5 000 still owed (the older cash debt);
#   C  a Click order of 2 waters, paid 30 000 online, grown at the door to 3 (45 000): its 15 000 extra paid 10 000
#      from the customer's balance and 5 000 in cash at the door, so COMPLETED;
#   E  a cash order of 2 waters (30 000), 40 000 collected at the door: the 10 000 surplus is the balance that paid C.
# Delivered in the order E, C, D (each the way the staff bot reports it), then dated D, C, E.
# The admin lowers E's collection to 32 000. Undone, E's event gives back its 30 000 to E and its 10 000 to C; the
# 32 000 is laid out again oldest first: D 5 000, C 10 000, E 17 000. E still owes 13 000; no credit is left.

WATER_PRICE = Decimal("15000.00")


def _water(db):
    from business_app.models.product import ProductFiscalProfile
    from tests.integration.trip_unit_builders import ten_litre, trip_category

    product = ten_litre(db, trip_category(db), counted=False)
    product.base_price = WATER_PRICE
    db.session.add(
        ProductFiscalProfile(
            product_id=product.id,
            spic="SPIC-B402",
            package_code="PACK-B402",
            units="1",
            vat_percent=Decimal("12.00"),
            fiscalization_enabled=True,
            requires_marking_codes=False,
        )
    )
    db.session.commit()
    return product


def _at_the_door(db, order, driver, address_id):
    from tests.integration.trip_unit_builders import delivery_for

    order.delivery_address_id = address_id
    db.session.commit()
    return delivery_for(db, order, driver, DeliveryStatus.ARRIVED)


def _delivered(client, app, db, delivery, driver, cash):
    """The staff bot's Delivered with the cash taken at the door, the body its API client builds."""
    from staff_bot.api_client import StaffAPIClient
    from tests.integration._prepayment_payout_helpers import driver_headers

    body = StaffAPIClient.delivery_status_body(
        "delivered", {"cash_collected": str(cash)}, delivery_address_id=delivery.order.delivery_address_id
    )
    response = client.put(
        f"/api/v1/staff/delivery/{delivery.id}/status", json=body, headers=driver_headers(app, driver)
    )
    assert response.status_code == 200, response.get_json()
    db.session.expire_all()


def _paid_click_order(db, customer, water):
    """A Click order of 2 waters, paid online, its receipt filed: what the Click completion leaves."""
    from business_app.models.payment import PaymentFiscalization
    from shared.enums import FiscalizationStatus, PaymentStatus
    from tests.integration.trip_unit_builders import order_with_lines

    order = order_with_lines(
        db, customer, [(water, 2)], status=OrderStatus.OUT_FOR_DELIVERY, payment_method=PaymentMethod.CLICK
    )
    total = Decimal(str(order.total_amount))
    payment = Payment(
        order_id=order.id,
        user_id=order.user_id,
        payment_method=PaymentMethod.CLICK,
        status=PaymentStatus.COMPLETED,
        amount=total,
        amount_collected=total,
        outstanding_amount=Decimal("0.00"),
        currency="UZS",
        payment_id=f"b402-{order.id}",
        provider_transaction_id=f"click-tx-b402-{order.id}",
    )
    db.session.add(payment)
    db.session.flush()
    payment.paid_at = payment.created_at
    order.is_paid = True
    order.paid_at = payment.created_at
    db.session.add(
        PaymentFiscalization(
            payment_id=payment.id,
            provider_name="click",
            status=FiscalizationStatus.COMPLETED,
            provider_receipt_id=f"RCPT-{order.id}",
            provider_receipt_url="https://ofd.example/receipt/b402",
            provider_status="completed",
            attempts=1,
        )
    )
    db.session.commit()
    return order


def _money(order_id):
    """`(status, amount, amount_collected, outstanding_amount)` of the order's payment."""
    payment = Payment.query.filter_by(order_id=order_id).one()
    return (payment.status, payment.amount, payment.amount_collected, payment.outstanding_amount)


def test_the_preview_matches_the_apply_when_a_prepaid_click_payment_is_in_the_ring(
    app, client, db, admin_claim_headers
):
    from datetime import timedelta

    from business_app.models.order import Order
    from shared.enums import PaymentStatus
    from tests.integration._prepayment_payout_helpers import balance
    from tests.integration._van_stock_helpers import make_van, trip_on_van
    from tests.integration.trip_unit_builders import order_with_lines, trip_customer, trip_driver

    water = _water(db)
    customer = trip_customer(db)
    driver = trip_driver(db, "Aziz", telegram_id="940200001")
    trip_on_van(db, driver, make_van(db, "B402", "01B402BB"))

    # E: 40 000 for 30 000 of water; the 10 000 surplus is the customer's balance.
    e = order_with_lines(db, customer, [(water, 2)], status=OrderStatus.OUT_FOR_DELIVERY)
    _delivered(client, app, db, _at_the_door(db, e, driver, e.delivery_address_id), driver, 40000)
    address_id = db.session.get(Order, e.id).delivery_address_id
    assert balance(customer.id) == Decimal("10000.00")

    # C: the office adds a third water at the door (Orders.js Edit items); the balance pays 10 000 of the extra and
    # the driver collects the 5 000 left.
    c = _paid_click_order(db, customer, water)
    c_delivery = _at_the_door(db, c, driver, address_id)
    grown = client.post(
        f"/api/v1/admin/orders/{c.id}/edit",
        json={"items": [{"product_id": water.id, "quantity": 3}], "reason": "Customer asked at the door"},
        headers=admin_claim_headers,
    )
    assert grown.status_code == 200, grown.get_json()
    db.session.expire_all()
    _delivered(client, app, db, c_delivery, driver, 5000)
    assert _money(c.id) == (PaymentStatus.COMPLETED, Decimal("45000.00"), Decimal("45000.00"), Decimal("0.00"))
    assert balance(customer.id) == Decimal("0.00")

    # D: 10 000 collected on 15 000: the older cash debt.
    d = order_with_lines(db, customer, [(water, 1)], status=OrderStatus.OUT_FOR_DELIVERY)
    _delivered(client, app, db, _at_the_door(db, d, driver, address_id), driver, 10000)
    assert _money(d.id) == (PaymentStatus.PARTIALLY_PAID, Decimal("15000.00"), Decimal("10000.00"), Decimal("5000.00"))

    now = datetime.now(timezone.utc)
    for hours, order_id in ((3, d.id), (2, c.id), (1, e.id)):
        db.session.get(Order, order_id).created_at = now - timedelta(hours=hours)
    db.session.commit()

    body = {"new_amount": 32000}
    preview = client.post(f"/api/v1/admin/orders/{e.id}/collected-cash/preview", json=body, headers=admin_claim_headers)
    assert preview.status_code == 200, preview.get_json()
    plan = preview.get_json()["data"]
    assert plan["blocking_reasons"] == []
    applied = client.post(
        f"/api/v1/admin/orders/{e.id}/collected-cash",
        json={**body, "reason": "driver miscounted the cash"},
        headers=admin_claim_headers,
    )
    assert applied.status_code == 200, applied.get_json()
    db.session.expire_all()

    # The preview's figures for E ...
    assert (
        plan["applied_to_order"],
        plan["projected_outstanding"],
        plan["projected_payment_status"],
        plan["customer_credit_delta"],
    ) == (17000.0, 13000.0, "partially_paid", 0.0)
    # ... are what the correction wrote: E's payment, and no credit left for the customer.
    assert _money(e.id) == (PaymentStatus.PARTIALLY_PAID, Decimal("30000.00"), Decimal("17000.00"), Decimal("13000.00"))
    assert balance(customer.id) == Decimal("0.00")
    # The ring: D's debt and C's reopened extra were paid first, oldest first.
    assert _money(d.id) == (PaymentStatus.COMPLETED, Decimal("15000.00"), Decimal("15000.00"), Decimal("0.00"))
    assert _money(c.id) == (PaymentStatus.COMPLETED, Decimal("45000.00"), Decimal("45000.00"), Decimal("0.00"))
