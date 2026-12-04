"""Setup builders for the stock-status tests: a water product and an open order promising units of a product. Nothing
here decides a rule."""

from datetime import UTC, datetime
from decimal import Decimal

from business_app.models.order import Order, OrderItem
from business_app.models.product import Product
from shared.enums import OrderStatus, PaymentMethod


def water_product(db, category, name, *, stock, alert, tracked=True):
    product = Product(
        name=name,
        category_id=category.id,
        size="19L",
        base_price=Decimal("15000.00"),
        stock_quantity=stock,
        min_stock_level=alert,
        max_stock_level=500,
        track_inventory=tracked,
        is_active=True,
    )
    db.session.add(product)
    db.session.commit()
    return product


def order_for(db, user, product, quantity):
    order = Order(
        user_id=user.id,
        status=OrderStatus.CONFIRMED,
        subtotal=Decimal("1.00"),
        discount_amount=Decimal("0.00"),
        delivery_fee=Decimal("0.00"),
        loyalty_discount=Decimal("0.00"),
        tier_discount=Decimal("0.00"),
        total_amount=Decimal("1.00"),
        payment_method=PaymentMethod.CASH,
        is_paid=False,
        created_at=datetime.now(UTC),
    )
    db.session.add(order)
    db.session.flush()
    db.session.add(
        OrderItem.from_priced_line(
            order.id,
            {
                "product_id": product.id,
                "quantity": quantity,
                "unit_price": Decimal("1.00"),
                "discount_amount": Decimal("0.00"),
                "total_price": Decimal("1.00") * quantity,
            },
        )
    )
    db.session.commit()
    return order
