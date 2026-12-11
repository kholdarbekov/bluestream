"""`OnboardingService.next_step` and GET /api/v1/onboarding/next-step (spec 2026-12-10 §1; C-3, C-9)."""

from business_app.models.cart import Cart, CartItem
from business_app.services.onboarding_service import NextStep, OnboardingService
from business_app.services.order_service import OrderService
from shared.enums import UserType
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS as T
from tests.integration.reorder_reminder_builders import (
    customer_headers,
    home_address,
    link,
    make_customer,
    seed_translations,
)

NEXT = "/api/v1/onboarding/next-step"


def _empty_cart(db, user):
    cart = Cart(user_id=user.id)
    db.session.add(cart)
    db.session.commit()
    return cart


def _cart(db, user, product, quantity):
    cart = _empty_cart(db, user)
    db.session.add(CartItem(cart_id=cart.id, product_id=product.id, quantity=quantity))
    db.session.commit()
    return cart


def test_missing_phone_is_the_one_phone_rule(db):
    seed_translations(db, ["api.orders.phone_required"])
    phoneless = make_customer(db, phone=None)
    assert OrderService.missing_phone(make_customer(db, phone=None)) is True
    assert OrderService.missing_phone(make_customer(db, phone="")) is True
    assert OrderService.missing_phone(make_customer(db)) is False
    assert OrderService.customer_order_refusal(phoneless) == T["api.orders.phone_required"][phoneless.preferred_language]


def test_no_phone_is_the_phone_step(db):
    assert OnboardingService.next_step(make_customer(db, phone=None)) == NextStep("phone", ("phone", "address", "order"))


def test_empty_phone_is_the_phone_step(db):
    assert OnboardingService.next_step(make_customer(db, phone="")).step == "phone"


def test_phone_beats_an_unassigned_entity(db):
    shop = make_customer(db, phone=None, user_type=UserType.ENTITY, company_name="Oqtepa")
    assert OnboardingService.next_step(shop).step == "phone"


def test_an_unassigned_entity_has_no_step(db, sample_product):
    shop = make_customer(db, user_type=UserType.ENTITY, company_name="Oqtepa")
    _cart(db, shop, sample_product, 2)
    assert OnboardingService.next_step(shop) is None


def test_cart_beats_address(db, sample_product):
    ali = make_customer(db)
    _cart(db, ali, sample_product, 2)
    assert OnboardingService.next_step(ali) == NextStep("checkout", ("address", "payment", "confirm"))


def test_checkout_with_an_address_has_payment_and_confirm_left(db, sample_product):
    ali = make_customer(db)
    home_address(db, ali)
    _cart(db, ali, sample_product, 2)
    assert OnboardingService.next_step(ali) == NextStep("checkout", ("payment", "confirm"))


def test_an_empty_cart_row_is_not_checkout(db):
    ali = make_customer(db)
    _empty_cart(db, ali)
    assert OnboardingService.next_step(ali) == NextStep("address", ("address", "order"))


def test_phone_and_address_and_no_cart_is_done(db):
    ali = make_customer(db)
    home_address(db, ali)
    assert OnboardingService.next_step(ali) is None


def test_next_step_reads_only_the_row(db):
    ali, sibling = make_customer(db), make_customer(db)
    link(db, ali, sibling)
    home_address(db, sibling)
    assert OnboardingService.next_step(ali).step == "address"  # the cluster is the predicates' job (§1, T4)


def test_to_dict():
    assert NextStep("checkout", ("payment", "confirm")).to_dict() == {
        "step": "checkout",
        "remaining": ["payment", "confirm"],
    }


def test_route_answers_checkout_after_a_cart_add(app, client, db, sample_product):
    ali = make_customer(db)
    added = client.post(
        "/api/v1/cart/items",
        json={"product_id": sample_product.id, "quantity": 2},
        headers=customer_headers(app, ali),
    )
    assert added.status_code == 200, added.get_json()
    response = client.get(NEXT, headers=customer_headers(app, ali))
    assert response.status_code == 200
    assert response.get_json() == {
        "success": True,
        "data": {"step": "checkout", "remaining": ["address", "payment", "confirm"]},
    }


def test_route_answers_phone_for_an_email_registrant(app, client, db):  # the D7 case
    web = make_customer(db, phone=None, email="ali@example.com", registration_source="web")
    assert client.get(NEXT, headers=customer_headers(app, web)).get_json()["data"] == {
        "step": "phone",
        "remaining": ["phone", "address", "order"],
    }


def test_route_answers_phone_for_a_typed_but_unverified_phone(app, client, db, sample_product):
    """POST /orders needs a verified phone (`self_service_phone_missing`), so a number nobody verified (typed at web
    sign-up, saved by an admin) is still the phone step, cart or not: no reminder sends it to a refused order."""
    web = make_customer(db, email="ali@example.com", registration_source="web", phone_verified=False)
    _cart(db, web, sample_product, 2)
    assert OrderService.missing_phone(web) is False and OrderService.self_service_phone_missing(web) is True
    assert client.get(NEXT, headers=customer_headers(app, web)).get_json()["data"] == {
        "step": "phone",
        "remaining": ["phone", "address", "order"],
    }


def test_route_answers_null_when_nothing_is_left(app, client, db):
    ali = make_customer(db)
    home_address(db, ali)
    assert client.get(NEXT, headers=customer_headers(app, ali)).get_json()["data"] == {"step": None, "remaining": []}


def test_route_needs_a_login(app, db):
    assert app.test_client().get(NEXT).status_code == 401  # fresh client: no leaked JWT cookie
