"""Saved addresses inside the delivery zone, for tests whose orders must pass the zone rule.

Owner decision 2026-12-14 (docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §7): an order whose address
`address_in_delivery_zone` refuses (no address, no pin, or a pin outside TASHKENT_POLYGON) is never confirmed,
rescheduled or card-paid. Tests that ask a different question give their orders one of these addresses, so the zone
answer stays out of the way.
"""

from business_app.models.user import UserAddress

# Central Tashkent, inside TASHKENT_POLYGON.
IN_ZONE_LATITUDE = 41.2995
IN_ZONE_LONGITUDE = 69.2401


def in_zone_address(db, user_id, **columns) -> UserAddress:
    """A saved `UserAddress` of `user_id` pinned inside the delivery zone, flushed so it has an id."""
    columns.setdefault("full_address", "Chilonzor 12-kv, Tashkent")
    columns.setdefault("city", "Tashkent")
    address = UserAddress(user_id=user_id, latitude=IN_ZONE_LATITUDE, longitude=IN_ZONE_LONGITUDE, **columns)
    db.session.add(address)
    db.session.flush()
    return address
