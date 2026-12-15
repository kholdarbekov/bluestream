"""
Delivery-zone enforcement — single source of truth.

``shared.constants.TASHKENT_POLYGON`` defines the official delivery coverage
area, and ``shared.constants.is_within_tashkent`` is the canonical point-in-zone
test. Every backend path that persists or updates an address coordinate funnels
through :func:`ensure_within_delivery_zone` so a coordinate outside the polygon
can never be stored.

Enforcement is layered:
- Service / API layers call :func:`ensure_within_delivery_zone` (or
  ``is_within_tashkent`` directly) to reject early with a clean, localized 400.
- Coordinate-bearing models register :func:`register_delivery_zone_listeners`
  as a ``before_insert`` / ``before_update`` backstop — ``UserAddress`` (see
  [business_app/models/user.py](../models/user.py)), ``Outlet`` (see
  [business_app/models/sales.py](../models/sales.py)) and ``TrialContactAddress``
  (a try-out's address, owner decision 2026-12-14, see
  [business_app/models/tryout.py](../models/tryout.py)) — so no write path,
  present or future, can bypass the zone check.
- :func:`address_in_delivery_zone` is THE order-address coverage rule (owner
  decision 2026-12-14): a placed pin inside the polygon. Every order creator,
  confirm, release and card-payment guard asks it (directly, through
  :func:`ensure_address_in_delivery_zone`, or through
  ``OrderZoneService``), ``UserAddress.to_dict()`` publishes its answer as
  ``in_delivery_zone`` for the bots and the JS, and
  ``DeliveryService.create_delivery`` asks it once more as the final guard,
  so an address saved before the save-time guard, or outside a zone made
  smaller since, never reaches the drivers. The zone is the only coverage
  rule: there is no distance limit.
- A refusal of an order's address is :func:`order_address_outside_zone_error`:
  a plain ``ValidationError`` (400 ``VALIDATION_ERROR`` on every route, never
  a subclass that ``ExceptionMapper`` would answer 500) carrying
  :data:`ORDER_ADDRESS_OUTSIDE_ZONE_CODE`.
"""

from typing import Optional

from shared.constants import TASHKENT_COORDINATES, TASHKENT_DISTRICTS, is_within_tashkent
from business_app.utils.exceptions import ValidationError

# Reuses the same translation key already served by the reverse-geocode endpoint
# so the message is consistent across every channel.
_OUTSIDE_AREA_KEY = "api.addresses.error.coordinates_outside_supported_area"
_OUTSIDE_AREA_FALLBACK = "The selected location is outside our delivery area (Tashkent)."

# The refusal of an ORDER whose address the zone refuses (owner 2026-12-14): the code every client maps, and its
# customer sentence (scripts/seed_backend_translations.py, English fallback here).
ORDER_ADDRESS_OUTSIDE_ZONE_CODE = "ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE"
_ORDER_OUTSIDE_ZONE_KEY = "api.orders.error.address_outside_delivery_zone"
_ORDER_OUTSIDE_ZONE_FALLBACK = (
    "We don't deliver to this address: it is outside our delivery area (Tashkent). "
    "Choose another address or add a new one."
)


# A try-out address pin the zone refuses (owner decision 2026-12-14: a try-out is allowed only inside
# TASHKENT_POLYGON). The save-time refusal's own copy (`outside_delivery_zone_message`) under the code the admin UI and
# the staff bot read; `TryoutService` raises it, and the sales field door re-raises it as `SALES_TRYOUT_OUTSIDE_ZONE`.
TRYOUT_ADDRESS_OUTSIDE_ZONE_CODE = "TRYOUT_ADDRESS_OUTSIDE_ZONE"


# Placeholder points a geocoder or the UI falls back to when it has no real pin: the city centre and every
# district centre. A saved pin equal to one of these (after rounding to 6 places) is not a placed pin.
_FALLBACK_POINTS = frozenset(
    {(round(TASHKENT_COORDINATES["latitude"], 6), round(TASHKENT_COORDINATES["longitude"], 6))}
    | {(round(d["center"][0], 6), round(d["center"][1], 6)) for d in TASHKENT_DISTRICTS.values()}
)


def is_fallback_point(latitude, longitude) -> bool:
    """True when the pair is the city centre or a district centre; missing or non-numeric values are False."""
    try:
        return (round(float(latitude), 6), round(float(longitude), 6)) in _FALLBACK_POINTS
    except (TypeError, ValueError):
        return False


def is_in_delivery_zone(latitude, longitude) -> bool:
    """Return ``True`` if the coordinate pair lies inside the delivery polygon."""
    return is_within_tashkent(float(latitude), float(longitude))


def address_in_delivery_zone(address) -> bool:
    """THE order-address coverage rule (owner 2026-12-14): a placed pin inside ``TASHKENT_POLYGON``.

    No address, a missing or half pin, or a non-numeric pin is outside. Duck-typed (``.latitude`` /
    ``.longitude``: a ``UserAddress``, an ``Outlet``'s address, a query row) so this module still never imports a
    model. Built on :func:`is_in_delivery_zone`, so the polygon test lives once.
    """
    if address is None:
        return False
    latitude, longitude = getattr(address, "latitude", None), getattr(address, "longitude", None)
    if latitude is None or longitude is None:
        return False
    try:
        return is_in_delivery_zone(latitude, longitude)
    except (TypeError, ValueError):
        return False


def order_address_outside_zone_message() -> str:
    """The localized sentence of an order refused for its address (`api.orders.error.address_outside_delivery_zone`)."""
    return _translated(_ORDER_OUTSIDE_ZONE_KEY, _ORDER_OUTSIDE_ZONE_FALLBACK)


def order_address_outside_zone_error(message: Optional[str] = None) -> ValidationError:
    """THE refusal of an order whose address the zone refuses: a plain :class:`ValidationError` (no subclass:
    ``ExceptionMapper`` maps by exact type, so a subclass would answer 500) carrying
    :data:`ORDER_ADDRESS_OUTSIDE_ZONE_CODE`. ``message`` defaults to :func:`order_address_outside_zone_message`.
    Callers ``raise order_address_outside_zone_error(...)``; code that must recognise the refusal compares
    ``getattr(e, "error_code", None) == ORDER_ADDRESS_OUTSIDE_ZONE_CODE``."""
    return ValidationError(message or order_address_outside_zone_message(), error_code=ORDER_ADDRESS_OUTSIDE_ZONE_CODE)


def ensure_address_in_delivery_zone(address) -> None:
    """Raise :func:`order_address_outside_zone_error` unless :func:`address_in_delivery_zone` accepts ``address``."""
    if not address_in_delivery_zone(address):
        raise order_address_outside_zone_error()


def ensure_within_delivery_zone(
    latitude: Optional[float], longitude: Optional[float], *, error_code: Optional[str] = None
) -> None:
    """Raise :class:`ValidationError` when a *complete* coordinate pair is out of zone.

    No-op when either coordinate is missing — text-only addresses (no GPS) are
    out of scope for polygon validation and are handled separately.

    Args:
        latitude: Latitude, or ``None``.
        longitude: Longitude, or ``None``.
        error_code: The code the refusal carries for a caller whose clients branch on it (a try-out's
            :data:`TRYOUT_ADDRESS_OUTSIDE_ZONE_CODE`); ``None`` keeps the plain ``VALIDATION_ERROR``.

    Raises:
        ValidationError: If both coordinates are present and the point falls
            outside ``TASHKENT_POLYGON`` (or the values are not numeric).
    """
    if latitude is None or longitude is None:
        return

    try:
        lat = float(latitude)
        lng = float(longitude)
    except (TypeError, ValueError):
        raise ValidationError(outside_delivery_zone_message(), error_code=error_code)

    if not is_within_tashkent(lat, lng):
        raise ValidationError(outside_delivery_zone_message(), error_code=error_code)


def register_delivery_zone_listeners(model_cls) -> None:
    """Attach the SSOT backstop to any model carrying ``latitude``/``longitude``.

    Never persist a coordinate outside ``TASHKENT_POLYGON``: refuse on insert,
    and on update whenever either coordinate actually changed — so legacy
    out-of-zone rows can still be edited for unrelated fields (title,
    is_default, ...). Service / API layers already reject out-of-zone
    coordinates early with a localized 400; this last-line guard makes the
    invariant impossible to bypass from any present or future write path.
    Coordinate-less rows (text-only addresses, un-pinned outlets) are skipped.

    One rule, one implementation: ``UserAddress``, ``Outlet`` and
    ``TrialContactAddress`` all register through here rather than restating the
    listener trio per model.
    """
    from sqlalchemy import event
    from sqlalchemy import inspect as sa_inspect

    def _enforce(target) -> None:
        if target.latitude is None or target.longitude is None:
            return
        ensure_within_delivery_zone(target.latitude, target.longitude)

    @event.listens_for(model_cls, "before_insert")
    def _zone_before_insert(mapper, connection, target):
        _enforce(target)

    @event.listens_for(model_cls, "before_update")
    def _zone_before_update(mapper, connection, target):
        state = sa_inspect(target)
        if state.attrs.latitude.history.has_changes() or state.attrs.longitude.history.has_changes():
            _enforce(target)


def outside_delivery_zone_message() -> str:
    """The localized "outside our delivery area" text a refused coordinate (an address or outlet pin being saved)
    shows. An ORDER refused for its address says :func:`order_address_outside_zone_message` instead."""
    # Imported lazily so this module stays import-safe for the model layer
    # (translations may touch the DB / app context).
    return _translated(_OUTSIDE_AREA_KEY, _OUTSIDE_AREA_FALLBACK)


def _translated(key: str, fallback: str) -> str:
    """``key``'s localized text, or the English ``fallback`` while the key is not seeded."""
    from business_app.utils.translations import get_translation

    message = get_translation(key)
    if not message or message == key:
        return fallback
    return message
