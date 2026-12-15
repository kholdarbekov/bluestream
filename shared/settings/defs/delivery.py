"""Settings group `delivery` (spec 2026-12-13 §8). See `shared/settings/registry.py` for how to add a def.

The ETA and route-engine tunables keep their FLASK_CONFIG default: `business_app/config/base.py` defines each (env var,
else the shipped number, or a copy of `shared/business_config.py`), and every reader is a call-time
`current_app.config[...]` read, so the settings-aware config serves an override on the next run with no restart.
A value that lived only as a code literal (no config key) has that literal as its default and is read through
`get_setting`.
"""

import math
from typing import Any, List, Mapping, Optional

from shared import business_config, constants
from shared.settings.types import FLASK_CONFIG, SettingDef

_BACKEND = ("business_app", "celery_worker")

_DISPATCH = "dispatch"
_ROUTES = "route_planning"
_DRIVER_LOCATION = "driver_location"
_WAREHOUSE = "warehouse"
_MAPS = "maps_and_road_engine"
_CACHES = "cached_road_times_and_map_lines"
_ZONE = "delivery_zone_and_map"
_PLACES = "addresses_and_places"
_ON_THE_WAY = "on_the_way_estimate"
_PLAN = "delivery_time_plan"
_DRIVER_DAY = "driver_day_and_load"
_WINDOWS = "delivery_windows"
_CHANGES = "eta_change_messages"
_FIT = "eta_weekly_fit"
_REPORT = "eta_accuracy_report"


def _at_most(other: str, message: str):
    """A rule: this value may not exceed `other`'s post-save value."""

    def rule(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
        return message if value > effective[other] else None

    return rule


def _before(other: str, message: str):
    """A rule: this value must be below `other`'s post-save value."""

    def rule(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
        return message if value >= effective[other] else None

    return rule


def _delivery_zone(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """The delivery zone: a list of at least 3 `[latitude, longitude]` number pairs, each a real coordinate, around
    the map centre.

    `shared.constants.point_in_polygon` unpacks every point as a pair, so anything else would break every address
    check (backend, website, both bots). Tashkent's longitude (~69) is also a valid latitude, so a zone pasted in
    GeoJSON `[longitude, latitude]` order passes the range check and would then refuse every pin: requiring the map
    centre inside the zone catches it (a zone moved to another city is saved together with its new map centre).
    """
    if not isinstance(value, list) or len(value) < 3:
        return "Must be a list of at least 3 [latitude, longitude] points"
    for point in value:
        if not isinstance(point, list) or len(point) != 2:
            return "Each point must be a [latitude, longitude] pair"
        if not all(isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c) for c in point):
            return "Each point must be a [latitude, longitude] pair of numbers"
        latitude, longitude = point
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            return "Each latitude must be within -90..90 and each longitude within -180..180"
    if not constants.point_in_polygon((effective["MAP_CENTER_LATITUDE"], effective["MAP_CENTER_LONGITUDE"]), value):
        return (
            "The map centre must lie inside the zone: write each point as [latitude, longitude], not "
            "[longitude, latitude], and move the map centre together with the zone"
        )
    return None


def _first_try_before_the_sweep(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """The first automatic assignment must come before the pool sweep re-offers the delivery: the sweep hands every
    driverless pool row older than STALE_POOL_REENQUEUE_MINUTES to automatic assignment, so a longer head start would
    never be given (the sweep assigns first and the delayed try then finds the row taken)."""
    sweep_seconds = effective["STALE_POOL_REENQUEUE_MINUTES"] * 60
    if value >= sweep_seconds:
        return (
            f"Must be shorter than the pool sweep's wait ({effective['STALE_POOL_REENQUEUE_MINUTES']} min = "
            f"{sweep_seconds} seconds), or the sweep assigns the delivery first"
        )
    return None


_MAPS_API_KEYS = {"google": "GOOGLE_MAPS_API_KEY", "yandex": "YANDEX_MAPS_API_KEY"}


def _maps_provider_has_key(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """Google and Yandex lookups need their API key (a secret, never a setting): `MapsService` reads it from the
    backend config, so a provider without one would fail every address lookup. Only the backend's
    `SettingsService.update` runs a rule, so Flask is imported here, when it runs."""
    from flask import current_app

    key_name = _MAPS_API_KEYS.get(value)
    if key_name and not current_app.config.get(key_name):
        return f"{key_name} is not set in the server's .env: every address lookup would fail. Add the key first"
    return None


DEFS: List[SettingDef] = [
    # ── Dispatch: the admin delivery list, the overdue-delivery alert and how the pool reaches drivers ──
    SettingDef(
        key="DELIVERY_PRIORITY_SOON_HOURS",
        group="delivery",
        section=_DISPATCH,
        type="int",
        # Was the literal `timedelta(hours=2)` in AdminDeliveryService._derive_priority.
        default=lambda: 2,
        label="Due soon on the delivery list",
        description="On the admin Deliveries page a delivery scheduled within this many hours from now is marked "
        "medium priority (urgent orders are always high). 0 marks only deliveries already due.",
        unit="hours",
        min=0,
        max=48,
        services=("business_app",),
    ),
    SettingDef(
        key="DELIVERY_DELAY_ALERT_HOURS",
        group="delivery",
        section=_DISPATCH,
        type="int",
        # Was the literal `12 * 60` minutes in monitor_delivery_delays.
        default=lambda: 12,
        label="Overdue delivery alert after",
        description="Admins and managers are alerted about a delivery that is still assigned, picked up or on the way "
        "this many hours after its estimated delivery time. The check runs on its own schedule, set in the System "
        "group.",
        unit="hours",
        min=1,
        max=72,
        services=("celery_worker",),
    ),
    SettingDef(
        key="DEFAULT_DISPATCH_OPEN_TIME",
        group="delivery",
        section=_DISPATCH,
        type="time_hhmm",
        default=FLASK_CONFIG,
        label="Scheduled orders open to drivers at",
        description="An order booked for a later day reaches the drivers' pool on that day at the earliest start "
        "time of the active drivers' working hours. Only when no active driver has working hours set, it opens at "
        "this time (Tashkent), so a booked order never waits for ever.",
        services=_BACKEND,
    ),
    SettingDef(
        key="AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS",
        group="delivery",
        section=_DISPATCH,
        type="int",
        # Was the literal `countdown=300` in DeliveryService._schedule_delivery_assignment.
        default=lambda: 300,
        label="First automatic assignment after",
        description="A delivery that reaches the drivers' pool (a new order, a booked order on its day, a "
        "rescheduled order) waits this many seconds for a driver to take it in the bot before automatic "
        "assignment first picks a driver for it. Must be shorter than the pool sweep's wait below.",
        unit="seconds",
        min=30,
        # Well under the Redis broker's visibility timeout (kombu default 3600 s, task_acks_late on): a countdown that
        # long is redelivered while it waits and assigns twice.
        max=1800,
        # Scheduled post-commit from request code and from Celery tasks that release or reschedule a pool row.
        services=_BACKEND,
        validate=_first_try_before_the_sweep,
        depends_on=("STALE_POOL_REENQUEUE_MINUTES",),
    ),
    SettingDef(
        key="AUTO_ASSIGN_NO_DRIVER_RETRY_MINUTES",
        group="delivery",
        section=_DISPATCH,
        type="int",
        # Was the literal `self.retry(countdown=900)` in auto_assign_delivery_task.
        default=lambda: 15,
        label="Try automatic assignment again after",
        description="When automatic assignment finds no driver on shift for a new delivery, it tries again after "
        "this many minutes, up to 3 times. After that the pool sweep below offers it again. A delivery no "
        "on-shift driver can carry is not retried this way: it is offered again when a driver gains water.",
        unit="min",
        min=1,
        max=240,
        services=("celery_worker",),
    ),
    SettingDef(
        key="STALE_POOL_REENQUEUE_MINUTES",
        group="delivery",
        section=_DISPATCH,
        type="int",
        # Was STALE_POOL_REENQUEUE_MINUTES_DEFAULT = 10 in delivery_monitoring_tasks (the config key was never set).
        default=lambda: 10,
        label="Offer a waiting pool delivery again after",
        description="A delivery that has waited in the pool with no driver for longer than this many minutes is "
        "given to automatic assignment again by the periodic pool sweep. The sweep's own schedule is in the System "
        "group.",
        unit="min",
        min=1,
        max=1440,
        services=("celery_worker",),
    ),
    # ── Route planning: when a driver's route is re-planned and how it is measured ──
    SettingDef(
        key="ROUTE_RESEQUENCE_MIN_GAIN_MINUTES",
        group="delivery",
        section=_ROUTES,
        type="float",
        default=FLASK_CONFIG,
        label="Reorder a published route only to save",
        description="A re-plan changes the stop order a driver already has only when the new order saves at least "
        "this many minutes of driving, and also the share below. Otherwise the order stays and a new stop joins it "
        "at its cheapest place. A re-plan the driver or dispatch asked for always applies.",
        unit="min",
        min=0,
        max=120,
        services=_BACKEND,
    ),
    SettingDef(
        key="ROUTE_RESEQUENCE_MIN_GAIN_RATIO",
        group="delivery",
        section=_ROUTES,
        type="float",
        default=FLASK_CONFIG,
        label="Share of driving the new order must also save",
        description="The same rule as a share of the kept order's driving time (0.08 = 8%). Both must be met.",
        min=0,
        max=1,
        services=_BACKEND,
    ),
    SettingDef(
        key="ROUTE_OPTIMIZE_DEBOUNCE_SECONDS",
        group="delivery",
        section=_ROUTES,
        type="int",
        default=FLASK_CONFIG,
        label="Re-plan on a location share at most every",
        description="A driver's location share re-plans their route at most once in this many seconds. 0 re-plans "
        "on every share (if the driver moved far enough, below).",
        unit="seconds",
        min=0,
        max=3600,
        services=_BACKEND,
    ),
    SettingDef(
        key="ROUTE_OPTIMIZE_MIN_MOVE_METERS",
        group="delivery",
        section=_ROUTES,
        type="float",
        default=FLASK_CONFIG,
        label="Driver must have moved",
        description="A location share re-plans the route only when the driver is at least this far from where the "
        "route was last planned from. The dispatch map's road line also follows the driver in steps of this size.",
        unit="meters",
        min=1,
        max=5000,
        services=_BACKEND,
    ),
    SettingDef(
        key="ROUTE_DIVERSION_MIN_GAIN_MINUTES",
        group="delivery",
        section=_ROUTES,
        type="float",
        default=FLASK_CONFIG,
        label="Offer \"go here first\" when it saves",
        description="A new order in the pool is offered to a driver as \"go here first, before your current stop\" "
        "only when that saves at least this many minutes of driving.",
        unit="min",
        min=0,
        max=120,
        services=_BACKEND,
    ),
    SettingDef(
        key="ROUTE_SERVICE_TIME_MINUTES",
        group="delivery",
        section=_ROUTES,
        type="float",
        default=FLASK_CONFIG,
        label="Minutes per stop in route totals",
        description="Minutes added for each stop (parking, handing over) to a route's total time shown to drivers and "
        "on the dispatch board. It does not change the stop order.",
        unit="min",
        min=0,
        max=60,
        services=_BACKEND,
    ),
    SettingDef(
        key="COMMITTED_STOP_MAX_AGE_HOURS",
        group="delivery",
        section=_ROUTES,
        type="int",
        default=FLASK_CONFIG,
        label="A started stop leads the route for",
        description="The stop a driver set off to (On the way or Arrived) stays first on their route for this many "
        "hours after that tap. Older, it is still delivered and routed but no longer pinned first, so a delivery "
        "never finished cannot hold the route forever. The delivery-time plan uses the same rule.",
        unit="hours",
        min=1,
        max=168,
        services=_BACKEND,
    ),
    # ── Driver location: when a shared position is current, refused or due again ──
    SettingDef(
        key="DRIVER_LOCATION_FRESH_SECONDS",
        group="delivery",
        section=_DRIVER_LOCATION,
        type="int",
        default=FLASK_CONFIG,
        label="A shared position is current for",
        description="A driver's last shared position older than this many seconds is stale: route planning starts "
        "from their last door or the depot instead, the driver is asked to share a new one before optimising, the "
        "dispatch map marks it old, and the delivery-time plan and the on-the-way estimate stop using it.",
        unit="seconds",
        min=60,
        max=86400,
        services=_BACKEND,
    ),
    SettingDef(
        key="DRIVER_LOCATION_NUDGE_SECONDS",
        group="delivery",
        section=_DRIVER_LOCATION,
        type="int",
        default=FLASK_CONFIG,
        label="Ask for a new position after",
        description="An on-shift driver with no stop under way whose last position is older than this many seconds "
        "is asked in the staff bot, on their next tap, to share it. Each reminder ignored in a row doubles the wait "
        "before the next one, as far as the limit below.",
        unit="seconds",
        min=60,
        max=86400,
        services=_BACKEND,
    ),
    SettingDef(
        key="DRIVER_LOCATION_MAX_ACCURACY_METERS",
        group="delivery",
        section=_DRIVER_LOCATION,
        type="int",
        # Was LOCATION_MAX_ACCURACY_DEFAULT_METERS in route_optimization_service (the config key was never set).
        default=lambda: 500,
        label="Coarsest position accepted",
        description="A shared position whose phone-reported accuracy is worse than this many meters is refused and "
        "the previous position kept: a route planned around a point that far off is worse than one from an older, "
        "precise position. A share with no accuracy is accepted.",
        unit="meters",
        min=10,
        max=5000,
        services=("business_app",),
    ),
    SettingDef(
        key="DRIVER_LOCATION_NUDGE_MAX_DOUBLINGS",
        group="delivery",
        section=_DRIVER_LOCATION,
        type="int",
        # Was MAX_BACKOFF_EXPONENT = 2 in staff_bot/utils/location_nudge.py.
        default=lambda: 2,
        label="Longest wait between position reminders",
        description="Each position reminder a driver ignores in a row doubles the wait before the next one, at most "
        "this many times: 2 means 1x, 2x, then 4x the reminder interval above (20, 40, 80 minutes for 20). 0 keeps "
        "the wait at the interval. Sharing a position resets it.",
        min=0,
        max=5,
        services=("staff_bot",),
    ),
    SettingDef(
        key="AUTO_ARRIVAL_RADIUS_METERS",
        group="delivery",
        section=_DRIVER_LOCATION,
        type="int",
        default=lambda: business_config.AUTO_ARRIVAL_RADIUS_METERS,
        label="Mark a stop arrived within",
        description="A driver's shared position this close to one of their on-the-way stops marks that stop "
        "Arrived, as if they had tapped Arrived: the customer gets the usual arrival message. The nearest stop only.",
        unit="meters",
        min=10,
        max=1000,
        services=("business_app",),
    ),
    SettingDef(
        key="AUTO_ARRIVAL_MAX_ACCURACY_METERS",
        group="delivery",
        section=_DRIVER_LOCATION,
        type="int",
        default=lambda: business_config.AUTO_ARRIVAL_MAX_ACCURACY_METERS,
        label="Arrive automatically only with accuracy within",
        description="A shared position whose phone-reported accuracy is worse than this many meters, or not "
        "reported at all, never marks a stop arrived.",
        unit="meters",
        min=5,
        max=1000,
        services=("business_app",),
    ),
    # ── The depot ──
    SettingDef(
        key="WAREHOUSE_LATITUDE",
        group="delivery",
        section=_WAREHOUSE,
        type="float",
        default=FLASK_CONFIG,
        label="Depot latitude",
        description="Where the depot is: the route start when nothing newer is known about a driver, the position "
        "stamped when a driver loads or returns bottles, and where the delivery-time plan starts each car. Never a "
        "delivery stop, and not the point delivery distance is measured from.",
        min=-90,
        max=90,
        services=_BACKEND,
        warning="Moves every route that starts at the depot and every planned delivery time. A driver last stamped "
        "at the old depot counts as at a customer's door until they load or return bottles again.",
    ),
    SettingDef(
        key="WAREHOUSE_LONGITUDE",
        group="delivery",
        section=_WAREHOUSE,
        type="float",
        default=FLASK_CONFIG,
        label="Depot longitude",
        description="The depot's longitude; see the latitude.",
        min=-180,
        max=180,
        services=_BACKEND,
        warning="Moves every route that starts at the depot and every planned delivery time.",
    ),
    # ── Maps and the road engine: which service looks up addresses, what answers when our road engine does not ──
    SettingDef(
        key="MAPS_PROVIDER",
        group="delivery",
        section=_MAPS,
        type="enum",
        default=FLASK_CONFIG,
        label="Address lookup service",
        description="The map service that turns a typed address into a pin and a pin into an address (website, both "
        "bots, admin pages) and finds nearby places. google = Google Maps, yandex = Yandex Maps, osm = "
        "OpenStreetMap. Road times for routes and the dispatch map's road line come from our own road engine "
        "whatever is chosen here.",
        choices=("google", "yandex", "osm"),
        services=_BACKEND,
        validate=_maps_provider_has_key,
        warning="Google and Yandex need their API key in the server's .env (OpenStreetMap needs none). Without it "
        "every address lookup fails. Google and Yandex lookups can be billed per request.",
    ),
    SettingDef(
        key="OSRM_PUBLIC_FALLBACK_ENABLED",
        group="delivery",
        section=_MAPS,
        type="bool",
        default=FLASK_CONFIG,
        label="Use the public OSRM server when ours is down",
        description="On: when our own road engine does not answer, route road times and the dispatch map's road "
        "line come from the public OSRM demo server. Off: route times fall back to a straight-line estimate and "
        "the map draws straight dashed legs.",
        services=_BACKEND,
        warning="The public server's usage policy forbids production use and it promises no uptime. Switch it on "
        "only during an outage of our engine, and off again once it is back.",
    ),
    SettingDef(
        key="LEGACY_MATRIX_PROVIDERS_ENABLED",
        group="delivery",
        section=_MAPS,
        type="bool",
        default=FLASK_CONFIG,
        label="Ask Yandex for road times when ours is down",
        description="On: when our own road engine does not answer, route road times are asked from Yandex first. "
        "Only when the address lookup service is yandex and a Yandex key is set.",
        services=_BACKEND,
        warning="Our Yandex key has no road-time plan today: every call fails and adds about 1.5 seconds to each "
        "route optimisation.",
    ),
    SettingDef(
        key="AVG_CITY_SPEED_KMH",
        group="delivery",
        section=_MAPS,
        type="float",
        # Was the literal `_AVG_CITY_SPEED_KMH = 25.0` in business_app/utils/distance_matrix.py.
        default=lambda: 25.0,
        label="Speed for straight-line estimates",
        description="When no road engine answers for a trip, its minutes are the straight-line distance driven at "
        "this speed. Also used for a single stop the engine cannot reach.",
        unit="km/h",
        min=5,
        max=80,
        services=_BACKEND,
    ),
    # ── Cached road times and map lines ──
    SettingDef(
        key="MATRIX_CACHE_TTL_STATIC_SECONDS",
        group="delivery",
        section=_CACHES,
        type="int",
        default=FLASK_CONFIG,
        label="Keep stop-to-stop road times for",
        description="Road times between two stops are kept this many seconds and reused, so a driver moving or the "
        "stops being reordered needs no new lookup. Applies to times stored after the change.",
        unit="seconds",
        min=300,
        max=604800,
        services=_BACKEND,
    ),
    SettingDef(
        key="MATRIX_CACHE_TTL_TRAFFIC_SECONDS",
        group="delivery",
        section=_CACHES,
        type="int",
        default=FLASK_CONFIG,
        label="Keep traffic-aware road times for",
        description="The same, for stop-to-stop times that came with live traffic. Only Yandex gives those (when "
        "asked, above), and they go stale sooner.",
        unit="seconds",
        min=60,
        max=86400,
        services=_BACKEND,
    ),
    SettingDef(
        key="MATRIX_LIVE_ORIGIN_TTL_SECONDS",
        group="delivery",
        section=_CACHES,
        type="int",
        default=FLASK_CONFIG,
        label="Keep road times from the driver's position for",
        description="Road times from where a driver is to each of their stops are reused for this many seconds, "
        "covering the repeat lookups of one route optimisation. A driver who has moved gets new ones anyway.",
        unit="seconds",
        min=10,
        max=3600,
        services=_BACKEND,
    ),
    SettingDef(
        key="GEOMETRY_CACHE_TTL_SECONDS",
        group="delivery",
        section=_CACHES,
        type="int",
        # Was the module constant GEOMETRY_CACHE_TTL_SECONDS = 900 in business_app/api/admin_dispatch.py.
        default=lambda: 900,
        label="Keep a route's map line for",
        description="The road line the dispatch map draws for a driver's route is reused for this many seconds. A "
        "route whose stops change, or whose start moves, gets a new line at once.",
        unit="seconds",
        min=60,
        max=86400,
        services=("business_app",),
    ),
    SettingDef(
        key="GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS",
        group="delivery",
        section=_CACHES,
        type="int",
        # Was the module constant GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS = 60 in business_app/api/admin_dispatch.py.
        default=lambda: 60,
        label="Retry a missing map line after",
        description="When the road engine returns a route with no line, the dispatch map draws straight dashed "
        "legs and asks again after this many seconds.",
        unit="seconds",
        min=5,
        max=900,
        services=("business_app",),
    ),
    # ── The delivery zone and where maps open ──
    SettingDef(
        key="TASHKENT_POLYGON",
        group="delivery",
        section=_ZONE,
        type="json",
        # The vertex list stays in shared/constants.py as the shipped zone.
        default=lambda: constants.TASHKENT_POLYGON,
        label="Delivery zone",
        description="The area we deliver to, as a list of [latitude, longitude] corner points in order around its "
        "edge. Every address pin is checked against it: the website, both bots, the admin pages and the server "
        "refuse a pin outside it. An order is passed to the drivers only when its address lies inside it (there is "
        "no separate distance limit). The website's coverage page and address maps draw it.",
        services=("business_app", "celery_worker", "telegram_bot", "staff_bot"),
        validate=_delivery_zone,
        depends_on=("MAP_CENTER_LATITUDE", "MAP_CENTER_LONGITUDE"),
        warning="Saved addresses outside a smaller zone are not changed or removed, but no pin can be placed or "
        "moved outside it any more, and an order to such an address is not passed to the drivers. The website's "
        "coverage text (\"All of Tashkent city plus neighbouring areas\") does not change with the zone.",
    ),
    SettingDef(
        key="MAP_CENTER_LATITUDE",
        group="delivery",
        section=_ZONE,
        type="float",
        default=lambda: constants.TASHKENT_COORDINATES["latitude"],
        label="Map centre latitude",
        description="Where maps open before a pin is chosen: the website's address and coverage maps and the "
        "admin's delivery and operations maps. It only moves the view: it does not change the delivery zone or the "
        "depot. It must lie inside the delivery zone.",
        min=-90,
        max=90,
        services=("business_app", "admin_ui"),
        client=True,
    ),
    SettingDef(
        key="MAP_CENTER_LONGITUDE",
        group="delivery",
        section=_ZONE,
        type="float",
        default=lambda: constants.TASHKENT_COORDINATES["longitude"],
        label="Map centre longitude",
        description="The map centre's longitude; see the latitude.",
        min=-180,
        max=180,
        services=("business_app", "admin_ui"),
        client=True,
    ),
    # ── Addresses and places: duplicate pins, pin moves, shared places ──
    SettingDef(
        key="ADDRESS_DUPLICATE_RADIUS_M",
        group="delivery",
        section=_PLACES,
        type="int",
        default=FLASK_CONFIG,
        label="Possible duplicate address within",
        description="When a customer saves or moves an address this close to another address of theirs, they are "
        "asked whether it is the same place (never refused). Two different apartment numbers are never a duplicate.",
        unit="meters",
        min=5,
        max=1000,
        services=_BACKEND,
    ),
    SettingDef(
        key="ADDRESS_MOVE_MAX_M",
        group="delivery",
        section=_PLACES,
        type="int",
        default=FLASK_CONFIG,
        label="Furthest a delivered-to pin may move",
        description="A customer may move the pin of an address that has had a delivery at most this far from where "
        "it was delivered (or where staff last corrected it). A bigger move needs a new address.",
        unit="meters",
        min=10,
        max=5000,
        services=_BACKEND,
    ),
    SettingDef(
        key="PLACE_SUGGESTION_RADIUS_M",
        group="delivery",
        section=_PLACES,
        type="float",
        default=FLASK_CONFIG,
        label="Suggest one place for addresses within",
        description="Addresses of different customers this close together are suggested to admins as one place "
        "(an office or a shop). Only a suggestion: an admin confirms every place.",
        unit="meters",
        min=1,
        # The suggestion sweep is a pair search whose cell grows with the radius, run inside the request
        # (CustomerLinkService): far past the 10 m default the place-suggestion panel slows down.
        max=100,
        services=_BACKEND,
    ),
    SettingDef(
        key="SHARED_PLACE_CANDIDATE_RADIUS_M",
        group="delivery",
        section=_PLACES,
        type="float",
        default=FLASK_CONFIG,
        label="Neighbours a driver is asked about within",
        description="When a customer hands back empty bottles on their first order, customers with bottles whose "
        "pins are this close are offered to the driver as where the empties may have come from.",
        unit="meters",
        min=5,
        max=500,
        services=_BACKEND,
    ),
    SettingDef(
        key="SHARED_PLACE_DRIVER_ANSWER_WINDOW_S",
        group="delivery",
        section=_PLACES,
        type="int",
        default=FLASK_CONFIG,
        label="Driver's time to answer about the empties",
        description="Admins are alerted about such a case when the driver has not answered within this many "
        "seconds. A change applies to the alerts of cases opened after it; the admin case list shows "
        "\"waiting for the driver\" by the new value at once.",
        unit="seconds",
        min=60,
        max=86400,
        services=_BACKEND,
    ),
    SettingDef(
        key="PLACE_COD_COLLECTION_ENABLED",
        group="delivery",
        section=_PLACES,
        type="bool",
        # Not FLASK_CONFIG: the staff bot reads it too, and both read business_config's value today.
        default=lambda: business_config.PLACE_COD_COLLECTION_ENABLED,
        label="Collect a place's whole cash debt",
        description="On: at an address that belongs to a place (an admin-made group), the driver collects the "
        "place's whole unpaid cash-on-delivery debt directly, the staff debtor list shows each debtor's place debt, "
        "and an admin cash collection posts against the place. Off: every collection is the customer's own debt only.",
        services=("business_app", "staff_bot"),
        warning="Switch it outside collection hours: the staff bot follows within about 10 seconds, so a driver "
        "half-way through a collection may be offered one amount and post another.",
    ),
    SettingDef(
        key="SHARED_PLACE_DRIVER_NOTE_MAX_CHARS",
        group="delivery",
        section=_PLACES,
        type="int",
        # Not FLASK_CONFIG: the staff bot refuses a longer note before sending it, the server refuses it again.
        default=lambda: business_config.SHARED_PLACE_DRIVER_NOTE_MAX_CHARS,
        label="Longest driver note about the empties",
        description="The longest note a driver may write when answering where a first-order customer's empty "
        "bottles came from. The staff bot asks for a shorter one; the server refuses a longer one.",
        unit="characters",
        min=20,
        max=4000,
        services=("business_app", "staff_bot"),
    ),
    SettingDef(
        key="CUSTOMER_LINK_SUGGESTION_RADIUS_KM",
        group="delivery",
        section=_PLACES,
        type="float",
        default=FLASK_CONFIG,
        label="Suggest linking customers with addresses within",
        description="On a customer's page, other individual customers with an address this close to one of theirs "
        "are suggested as possibly the same person with another phone number (0.05 km = 50 m). Closer ranks higher. "
        "Only a suggestion: an admin confirms every link.",
        unit="km",
        min=0.005,
        max=1,
        services=("business_app",),
    ),
    SettingDef(
        key="CUSTOMER_LINK_SHARED_GEO_DAMPEN_CUTOFF",
        group="delivery",
        section=_PLACES,
        type="int",
        default=FLASK_CONFIG,
        label="A point shared by more customers than this is a building",
        description="When more than this many different customers have an address at the same point, it is taken "
        "for an office or apartment block, and link suggestions there rank lower the more customers share it.",
        unit="customers",
        min=2,
        max=100,
        services=("business_app",),
    ),
    # ── The "driver is on the way" estimate (Google live traffic at the in-transit tap) ──
    SettingDef(
        key="GOOGLE_ROUTES_DAILY_CAP",
        group="delivery",
        section=_ON_THE_WAY,
        type="int",
        default=FLASK_CONFIG,
        label="Google Routes calls per day",
        description="The most Google live-traffic requests one Tashkent day may make. Each one prices a customer's "
        "\"driver is on the way\" estimate; once the day's count is reached, the customer sees \"On the way\" with no "
        "time until midnight. 0 switches Google off.",
        unit="calls/day",
        min=0,
        max=5000,
        services=_BACKEND,
        warning="Google's free allowance is 5,000 calls a month: above about 160 a day a 31-day month starts to be "
        "billed.",
    ),
    SettingDef(
        key="ETA_POSITION_MAX_AGE_SECONDS",
        group="delivery",
        section=_ON_THE_WAY,
        type="int",
        default=FLASK_CONFIG,
        label="Oldest position Google is asked from",
        description="Google's live traffic prices the on-the-way promise only from a driver position at most this "
        "many seconds old at the tap. An older one, while still current (Driver location), gets our own engine's "
        "time plus an allowance below and no Google call is spent.",
        unit="seconds",
        min=60,
        max=3600,
        services=_BACKEND,
        # The stale path covers positions from this age up to the current-position age; above it there is none.
        validate=_at_most(
            "DRIVER_LOCATION_FRESH_SECONDS", "Must not be more than the age a shared position is current for"
        ),
        depends_on=("DRIVER_LOCATION_FRESH_SECONDS",),
    ),
    SettingDef(
        key="ETA_OFF_ROAD_MINUTES",
        group="delivery",
        section=_ON_THE_WAY,
        type="int",
        default=FLASK_CONFIG,
        label="Minutes at the door",
        description="Minutes added to the drive time for parking, the walk and the stairs when a customer is "
        "promised \"on the way, by HH:MM\".",
        unit="min",
        min=0,
        max=60,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_HEADROOM_SEED",
        group="delivery",
        section=_ON_THE_WAY,
        type="float",
        default=FLASK_CONFIG,
        label="Starting headroom on Google's time",
        description="Google's drive time is multiplied by this factor in the on-the-way promise until enough real "
        "drives are recorded to learn the factor (1.3 = 30% extra).",
        min=1.0,
        max=3.0,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_HEADROOM_MIN_LEGS",
        group="delivery",
        section=_ON_THE_WAY,
        type="int",
        default=FLASK_CONFIG,
        label="Drives needed to learn the headroom",
        description="Recorded drives (in-transit tap to delivered, last four weeks) needed before the headroom is "
        "learned from them instead of the starting headroom.",
        min=1,
        max=1000,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_HEADROOM_PRIOR_LEGS",
        group="delivery",
        section=_ON_THE_WAY,
        type="int",
        default=FLASK_CONFIG,
        label="Weight of the starting headroom",
        description="Once the headroom is learned, the starting headroom still counts as this many drives, so a few "
        "odd days cannot swing the promise. 0 trusts the recorded drives alone.",
        min=0,
        max=1000,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_STALE_DOOR_ALLOWANCE_MINUTES",
        group="delivery",
        section=_ON_THE_WAY,
        type="int",
        default=FLASK_CONFIG,
        label="Allowance from an old position at a door",
        description="When the driver's last position is too old for Google and was at a customer's door or a pin, "
        "the promise is our own engine's drive time plus these minutes.",
        unit="min",
        min=0,
        max=180,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_STALE_DEPOT_ALLOWANCE_MINUTES",
        group="delivery",
        section=_ON_THE_WAY,
        type="int",
        default=FLASK_CONFIG,
        label="Allowance from an old position at the depot",
        description="The same allowance when the driver's last position is the depot's (stamped when bottles were "
        "loaded or returned).",
        unit="min",
        min=0,
        max=180,
        services=_BACKEND,
    ),
    # ── The capacity-aware delivery-time plan (every waiting order planned onto the day's cars) ──
    SettingDef(
        key="ETA_SHADOW_ENGINE_ENABLED",
        group="delivery",
        section=_PLAN,
        type="bool",
        default=FLASK_CONFIG,
        label="Delivery-time plan",
        description="Plans every waiting order onto the day's cars on each change and on the recompute schedule set "
        "in System > Delivery schedules. It feeds the per-stop arrival times staff see on the dispatch board and in "
        "the staff bot, the hidden promise records and the weekly model fit.",
        services=_BACKEND,
        warning="Off stops the plan at once: staff stop seeing per-stop arrival times, no promises are recorded and "
        "the weekly fit is skipped.",
    ),
    SettingDef(
        key="ETA_PLAN_SNAPSHOT_TTL_SECONDS",
        group="delivery",
        section=_PLAN,
        type="int",
        default=FLASK_CONFIG,
        label="How long staff keep the last plan",
        description="If plan runs stop, staff keep seeing the last plan's arrival times for this long, then see none "
        "rather than old ones. The plan also runs on the recompute schedule set in System > Delivery schedules.",
        unit="seconds",
        # Below one run interval plus a run's time limit the times would blink off between two healthy runs.
        # The floor fits the shipped 10-minute schedule; the warning covers a slower saved schedule.
        min=900,
        max=86400,
        services=_BACKEND,
        warning="Keep it above the time between two recompute runs (System > Delivery schedules) plus about 2 "
        "minutes, or staff see no arrival times between two healthy runs.",
    ),
    SettingDef(
        key="ETA_UNCONFIRMED_HORIZON_DAYS",
        group="delivery",
        section=_PLAN,
        type="int",
        default=FLASK_CONFIG,
        label="Days planned ahead",
        description="Plan days after today the plan fills. A stop no car can take within them is unconfirmed: it "
        "gets no time and no window. Each extra day adds planning work to every run.",
        unit="days",
        min=0,
        max=14,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_NOT_STARTED_EXTRA_HI_MINUTES",
        group="delivery",
        section=_PLAN,
        type="int",
        default=FLASK_CONFIG,
        label="Extra window for a car not yet out",
        description="Minutes added to the end of a stop's window when its car has not started yet and the window "
        "comes from the starting model (a fitted window already holds that spread).",
        unit="min",
        min=0,
        max=480,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_RECORD_MOVE_MINUTES",
        group="delivery",
        section=_PLAN,
        type="int",
        default=FLASK_CONFIG,
        label="Window move worth recording",
        description="A new hidden promise record is written when a stop's window end moves by at least this much "
        "(and on any change of stage or day).",
        unit="min",
        min=1,
        max=240,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_UNKNOWN_LEG_KM",
        group="delivery",
        section=_PLAN,
        type="float",
        default=FLASK_CONFIG,
        label="Distance assumed for a stop without a pin",
        description="Straight-line kilometres the plan assumes from the previous point to a stop whose address has "
        "no coordinates.",
        unit="km",
        min=0,
        max=50,
        services=_BACKEND,
    ),
    # ── When each car works, and how much it carries ──
    SettingDef(
        key="ETA_SESSION_ACTIVITY_HOURS",
        group="delivery",
        section=_DRIVER_DAY,
        type="int",
        default=FLASK_CONFIG,
        label="Open bottle session counts as working for",
        description="A driver's open bottle session counts as a car working today only if, within this many hours, "
        "it was opened, delivered an order or had a bottle transfer.",
        unit="hours",
        min=1,
        max=72,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_HISTORY_WORK_DAYS",
        group="delivery",
        section=_DRIVER_DAY,
        type="int",
        default=FLASK_CONFIG,
        label="Work days a driver's usual hours come from",
        description="A driver's usual start (median) and end (75th percentile) come from their last this-many days "
        "with deliveries.",
        unit="days",
        min=1,
        max=60,
        services=_BACKEND,
        validate=_at_most("ETA_HISTORY_LOOKBACK_DAYS", "Must not be more than the days searched for them"),
        depends_on=("ETA_HISTORY_LOOKBACK_DAYS",),
    ),
    SettingDef(
        key="ETA_HISTORY_LOOKBACK_DAYS",
        group="delivery",
        section=_DRIVER_DAY,
        type="int",
        default=FLASK_CONFIG,
        label="Days searched for those work days",
        description="How far back the work days above are looked for.",
        unit="days",
        min=7,
        max=365,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_MIN_DRIVER_DAYS",
        group="delivery",
        section=_DRIVER_DAY,
        type="int",
        default=FLASK_CONFIG,
        label="Work days before a driver's own hours are used",
        description="With fewer work days than this, the fleet's usual start and end stand in for the driver's.",
        unit="days",
        min=1,
        max=60,
        services=_BACKEND,
        validate=_at_most("ETA_HISTORY_WORK_DAYS", "Must not be more than the work days a driver's hours come from"),
        depends_on=("ETA_HISTORY_WORK_DAYS",),
    ),
    SettingDef(
        key="ETA_FLEET_START_SEED_MINUTES",
        group="delivery",
        section=_DRIVER_DAY,
        type="int",
        default=FLASK_CONFIG,
        label="Fleet start with no history",
        description="When no driver has history yet, cars are assumed to start this many minutes after midnight "
        "(700 = 11:40). Never before a driver's rostered start.",
        unit="min",
        min=0,
        max=1740,
        services=_BACKEND,
        validate=_before("ETA_FLEET_END_SEED_MINUTES", "Must be before the fleet end with no history"),
        depends_on=("ETA_FLEET_END_SEED_MINUTES",),
    ),
    SettingDef(
        key="ETA_FLEET_END_SEED_MINUTES",
        group="delivery",
        section=_DRIVER_DAY,
        type="int",
        default=FLASK_CONFIG,
        label="Fleet end with no history",
        description="When no driver has history yet, cars are assumed to finish this many minutes after midnight "
        "(1200 = 20:00; a plan day runs to 05:00, so up to 1740). Never after a driver's rostered end.",
        unit="min",
        min=0,
        max=1740,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_START_GRACE_MINUTES",
        group="delivery",
        section=_DRIVER_DAY,
        type="int",
        default=FLASK_CONFIG,
        label="Late start grace",
        description="A car that has neither loaded nor picked up an order by its usual start plus these minutes is "
        "treated as late.",
        unit="min",
        min=0,
        max=240,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_START_ROLL_MINUTES",
        group="delivery",
        section=_DRIVER_DAY,
        type="int",
        default=FLASK_CONFIG,
        label="Late car starts in",
        description="A late car's start is moved to now plus these minutes on every plan run.",
        unit="min",
        min=0,
        max=120,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_LOADING_ALLOWANCE_MINUTES",
        group="delivery",
        section=_DRIVER_DAY,
        type="int",
        default=FLASK_CONFIG,
        label="Loading time at the depot",
        description="Minutes a car spends loading at the depot before it leaves for its first stop.",
        unit="min",
        min=0,
        max=120,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_FULL_LOAD_SESSIONS",
        group="delivery",
        section=_DRIVER_DAY,
        type="int",
        default=FLASK_CONFIG,
        label="Sessions a full load is taken from",
        description="A driver's full load is the median bottles loaded over their last this-many closed bottle "
        "sessions (the fleet's median when they have none).",
        min=1,
        max=100,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_RELOAD_FULL_BOTTLES_DEFAULT",
        group="delivery",
        section=_DRIVER_DAY,
        type="int",
        default=FLASK_CONFIG,
        label="Full load with no history",
        description="Bottles a car is assumed to carry when full, when no closed session has a load yet. The plan "
        "sends a car back to reload at most once a day.",
        unit="bottles",
        min=1,
        max=500,
        services=_BACKEND,
    ),
    # ── The time window a stop is promised ──
    SettingDef(
        key="ETA_WINDOW_MIN_PROMISES",
        group="delivery",
        section=_WINDOWS,
        type="int",
        default=FLASK_CONFIG,
        label="Promises a window size needs",
        description="A window size (by stops ahead, and whether the car has set off) is learned by the weekly fit "
        "only from at least this many delivered promises; with fewer, the next larger size is used. A lower number "
        "takes effect for sizes the next weekly fit learns.",
        min=1,
        max=1000,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_WINDOW_ROUND_MINUTES",
        group="delivery",
        section=_WINDOWS,
        type="int",
        default=FLASK_CONFIG,
        label="Windows rounded to",
        description="A stop's window is widened to whole steps of this many minutes on the Tashkent clock (30 = "
        "14:00-16:30, never 14:07-16:22).",
        unit="min",
        min=5,
        max=120,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_WINDOW_BY_ONLY_HOURS",
        group="delivery",
        section=_WINDOWS,
        type="int",
        default=FLASK_CONFIG,
        label="Widest window shown with a start",
        description="A window wider than this many hours is shown as \"by HH:MM\", its end only.",
        unit="hours",
        min=1,
        max=24,
        services=_BACKEND,
    ),
    # ── When a moved promise is worth a message (counted on the accuracy page; nothing is sent yet) ──
    SettingDef(
        key="ETA_CHANGE_LATER_MINUTES",
        group="delivery",
        section=_CHANGES,
        type="int",
        default=FLASK_CONFIG,
        label="Later by",
        description="A promised window whose end moves this many minutes later or more is worth a message to the "
        "customer. Today the messages are only counted on the delivery-time accuracy page.",
        unit="min",
        min=1,
        max=600,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_CHANGE_EARLIER_MINUTES",
        group="delivery",
        section=_CHANGES,
        type="int",
        default=FLASK_CONFIG,
        label="Earlier by",
        description="A promised window whose end moves this many minutes earlier or more is worth a message (good "
        "news).",
        unit="min",
        min=1,
        max=600,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_CHANGE_MIN_GAP_MINUTES",
        group="delivery",
        section=_CHANGES,
        type="int",
        default=FLASK_CONFIG,
        label="Minimum gap between two messages",
        description="A change within this many minutes of the last message waits until the gap has passed, and goes "
        "out then if it still holds. 0 allows messages back to back.",
        unit="min",
        min=0,
        max=1440,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_CHANGE_MAX_PER_ORDER",
        group="delivery",
        section=_CHANGES,
        type="int",
        default=FLASK_CONFIG,
        label="Messages per order",
        description="The most change messages one order may get. 0 sends none.",
        min=0,
        max=20,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_QUIET_START_MINUTES",
        group="delivery",
        section=_CHANGES,
        type="int",
        default=FLASK_CONFIG,
        label="Quiet hours start",
        description="No change message goes out from this many minutes after midnight (1320 = 22:00) until the quiet "
        "hours end; a held change goes out at their end if it still holds. The span may run over midnight. The same "
        "start and end means no quiet hours.",
        unit="min",
        min=0,
        max=1439,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_QUIET_END_MINUTES",
        group="delivery",
        section=_CHANGES,
        type="int",
        default=FLASK_CONFIG,
        label="Quiet hours end",
        description="Minutes after midnight the quiet hours end (480 = 08:00).",
        unit="min",
        min=0,
        max=1439,
        services=_BACKEND,
    ),
    # ── The weekly fit (Monday) that learns the plan's drive times and windows ──
    SettingDef(
        key="ETA_FIT_WINDOW_DAYS",
        group="delivery",
        section=_FIT,
        type="int",
        default=FLASK_CONFIG,
        label="Days the weekly fit reads",
        description="The Monday fit learns stop-to-stop times, the depot drive and window sizes from this many plan "
        "days before the day it runs.",
        unit="days",
        min=7,
        max=180,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_FIT_MIN_LEGS_PER_BIN",
        group="delivery",
        section=_FIT,
        type="int",
        default=FLASK_CONFIG,
        label="Drives a distance band needs",
        description="A distance band of the stop-to-stop curve is relearned only from at least this many drives; "
        "with fewer, its previous value is kept.",
        min=1,
        max=1000,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_FIT_MIN_DEPOT_PAIRS",
        group="delivery",
        section=_FIT,
        type="int",
        default=FLASK_CONFIG,
        label="Driver days the depot drive needs",
        description="The drive from the depot to the first stop is relearned only from at least this many driver "
        "days (each: the first pickup to that day's first delivery); with fewer, the previous one is kept.",
        min=1,
        max=1000,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_FIT_MAX_KMH",
        group="delivery",
        section=_FIT,
        type="int",
        default=FLASK_CONFIG,
        label="Fastest believable speed",
        description="A drive of 1 km or more faster than this straight-line speed is an unreliable tap and is left "
        "out; a learned curve that ends faster than this is rejected and the previous one kept.",
        unit="km/h",
        min=10,
        max=150,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_FIT_MIN_PICKUP_TO_DELIVERED_MINUTES",
        group="delivery",
        section=_FIT,
        type="int",
        default=FLASK_CONFIG,
        label="Shortest believable pickup to delivery",
        description="A stop whose Picked up and Delivered taps are fewer than this many minutes apart was tapped "
        "together, so the fit leaves it out.",
        unit="min",
        min=0,
        max=60,
        services=_BACKEND,
    ),
    # ── The delivery-time accuracy page ──
    SettingDef(
        key="ETA_GATE_KEPT_SHARE",
        group="delivery",
        section=_REPORT,
        type="float",
        default=FLASK_CONFIG,
        label="Go-live target",
        description="The share of orders delivered by the end of their first promised window that the accuracy "
        "page's go-live check asks for, overall and for orders placed before 11:00 (0.90 = 90%).",
        min=0.5,
        max=1.0,
        services=_BACKEND,
    ),
    SettingDef(
        key="ETA_REPORT_DEFAULT_DAYS",
        group="delivery",
        section=_REPORT,
        type="int",
        default=FLASK_CONFIG,
        label="Days the accuracy page shows",
        description="The accuracy page's range when no dates are picked: this many days, ending today.",
        unit="days",
        min=1,
        # Never above the longest report period (SALES_METRICS_MAX_RANGE_DAYS, at least 90), so the page's own
        # default range is never refused; the bounds keep that without a cross-field rule.
        max=90,
        services=_BACKEND,
    ),
]
