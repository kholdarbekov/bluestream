"""
Shared constants for the Water Business Platform.
These constants are used by both business_app and telegram_bot.
"""

import os

# ─── Timezone (Single Source of Truth) ─────────────────────────────────
# Override via DISPLAY_TIMEZONE / DISPLAY_TIMEZONE_OFFSET in .env
DISPLAY_TIMEZONE = os.environ.get("DISPLAY_TIMEZONE", "Asia/Tashkent")
DISPLAY_TIMEZONE_OFFSET = os.environ.get("DISPLAY_TIMEZONE_OFFSET", "+05:00")

# ─── Status Icon Mappings ───────────────────────────────────────────────

# What customers are shown while an order's failed delivery waits for a staff-picked
# date. A display status, not an `OrderStatus`: the order row keeps its real status,
# and `OrderScheduleService.customer_display_status` is the only place that answers
# with this.
ORDER_DISPLAY_AWAITING_NEW_DATE = "awaiting_new_date"

# The arrival stage a customer is shown (`eta_stage`, honest-ETA spec 2026-11-03 §4.8): "on_the_way" once the
# driver tapped `in_transit` to this stop (S2), "arrived" once they tapped `arrived` (S3). Decided only by
# `DeliveryEtaService.customer_eta`; the bot and the website format it and never work it out again.
ETA_STAGE_ON_THE_WAY = "on_the_way"
ETA_STAGE_ARRIVED = "arrived"
# The stage of the capacity-aware engine's S1 rows (spec §4.8: placed, waiting for the driver to set off). Written only
# by the engine (`engine_s1_v1`), hidden from customers until Phase 3.
ETA_STAGE_WAITING = "waiting"
# `eta_attribution` when the minutes came from Google's live traffic. Google's terms want "Google Maps" shown next
# to the time (§4.12a).
ETA_ATTRIBUTION_GOOGLE = "google_maps"

# ─── Customer bot deep links ────────────────────────────────────────────

# `/start web_<token>`: the one-time link /my-account issues to connect a web-only customer's
# Telegram (CustomerTelegramLinkService). Built by the backend and parsed by the customer bot from
# this one constant; it collides with none of `ref_`, `ai_`, `src_` or `staff_invite_`.
WEB_LINK_START_PREFIX = "web_"
# `/start staff_invite_<token>`: the staff bot's one-time invite link (admin generate_staff_invite_link). The token is a
# secret, so shared/secret_scrub.py hides it wherever a link or a `/start` message carries it.
STAFF_INVITE_START_PREFIX = "staff_invite_"
# `/start order_<id>` and `/start sub_<id>`: the bot chat's link to one order or one subscription. Click's return
# and cancel URLs for a Pay tapped in the bot (business_app/services/customer_links.py); the customer bot opens
# that screen (spec 2026-10-27 §4.5, §16 M5).
ORDER_START_PREFIX = "order_"
SUBSCRIPTION_START_PREFIX = "sub_"

# ─── Account merge ──────────────────────────────────────────────────────

# The phone-link merge refusals no other step changes (staff on either side; the absorbed account is a company
# contract's contact or holds a bound address). The backend (cross_platform_sync_service.MERGE_REFUSED_FOR_GOOD) ends
# the link with its own sentence, and the customer bot ends the step there. One list, read by both.
ACCOUNT_MERGE_REFUSED_FOR_GOOD = ("ACCOUNT_MERGE_STAFF", "ACCOUNT_MERGE_CONTRACT")

ORDER_STATUS_ICONS = {
    "created": "📝",
    "pending": "🕐",
    "confirmed": "✅",
    "preparing": "👨\u200d🍳",
    "out_for_delivery": "🚚",
    "delivered": "📦",
    "cancelled": "❌",
    "returned": "↩️",
    ORDER_DISPLAY_AWAITING_NEW_DATE: "⏳",
}

SUBSCRIPTION_STATUS_ICONS = {
    "active": "✅",
    "paused": "⏸️",
    "cancelled": "❌",
    "expired": "⏰",
    "trial": "🎁",
}

DEFAULT_STATUS_ICON = "📋"

# The accessories row and screens (spec 2026-11-18 §6.9): the one place this icon is written. The customer bot's
# `telegram.products.accessories_button` takes it as `{icon}`; the staff bot imports it too.
ACCESSORIES_ICON = "🚰"

# ─── Geographic Constants ───────────────────────────────────────────────
TASHKENT_COORDINATES = {"latitude": 41.2995, "longitude": 69.2401}

# Tashkent City Polygon Boundary — the SHIPPED delivery coverage zone: the default of the admin setting
# TASHKENT_POLYGON (Settings page, group Delivery). Every address entry point (backend, bots, admin UI, web
# wizard) validates coordinates against the zone in force via is_within_tashkent() / delivery_zone().
# Define the precise delivery area polygon (lat, lng pairs)
TASHKENT_POLYGON = [
    [41.29572219157228, 69.06029803371433],
    [41.29431778348942, 69.04603475906137],
    [41.28466064139431, 69.02364803670824],
    [41.274052079235275, 69.02445987839869],
    [41.2683113123, 69.03758497574776],
    [41.26602318770793, 69.04575681983212],
    [41.260354471618, 69.04719153402891],
    [41.25508864024181, 69.044138389247],
    [41.24798653765683, 69.05161027957226],
    [41.2441345553209, 69.05142992793122],
    [41.241630287400426, 69.05520942068463],
    [41.243165220538316, 69.0611731259371],
    [41.25801122756954, 69.06246272030063],
    [41.260570862488066, 69.06376326309916],
    [41.25994633166749, 69.07429004808418],
    [41.25786454329702, 69.0881132395676],
    [41.250028684701704, 69.0931710944406],
    [41.235039091913336, 69.11058422064374],
    [41.228366595836775, 69.11607138884548],
    [41.223917167265, 69.117619118215],
    [41.2101883, 69.1138855],
    [41.2060634261278, 69.1219623890629],
    [41.196100311061656, 69.12393513017159],
    [41.183038603160185, 69.13408618003979],
    [41.17824743780443, 69.14988963548404],
    [41.1643093, 69.1424794],
    [41.1617989, 69.1564236],
    [41.1591744, 69.1576361],
    [41.156263482157925, 69.1593367326837],
    [41.14392996876069, 69.15594639872955],
    [41.13638659080266, 69.16822652135218],
    [41.1351744, 69.1754349],
    [41.1321568, 69.1784876],
    [41.1302886, 69.1782972],
    [41.124683, 69.1788708],
    [41.1121217, 69.1711261],
    [41.0987469, 69.1617727],
    [41.092129, 69.1592906],
    [41.0860853, 69.1539443],
    [41.0755777, 69.1442049],
    [41.067082, 69.1390467],
    [41.0580956, 69.127701],
    [41.0517534, 69.1238782],
    [41.0451904, 69.1241382],
    [41.0418575, 69.1240063],
    [41.0386239, 69.1245999],
    [41.0356505, 69.1242676],
    [41.0317698, 69.1255207],
    [41.0322673, 69.134095],
    [41.0393817, 69.1389758],
    [41.0441573, 69.1418119],
    [41.0469429, 69.1439225],
    [41.0464957, 69.1656219],
    [41.0649746, 69.2025528],
    [41.0727811, 69.2085929],
    [41.0811091, 69.2127345],
    [41.0981478, 69.2120442],
    [41.1128417, 69.2123894],
    [41.1232863, 69.218947],
    [41.125137870372384, 69.23114312953047],
    [41.12014735556002, 69.24989736538691],
    [41.122918639181364, 69.27596745610782],
    [41.127717993739964, 69.31133875173813],
    [41.1325629, 69.3228439],
    [41.1411384, 69.3222181],
    [41.1545941, 69.3269004],
    [41.1654312, 69.343425],
    [41.1742579, 69.3351567],
    [41.1947538, 69.3387878],
    [41.204484, 69.3456095],
    [41.2168486, 69.369981],
    [41.2239968, 69.3804746],
    [41.2231837, 69.3928533],
    [41.2270206, 69.3959409],
    [41.2373764, 69.3949788],
    [41.2372408, 69.404179],
    [41.2393434, 69.4106388],
    [41.2462612, 69.4170729],
    [41.2468353, 69.4276733],
    [41.2440261, 69.4421114],
    [41.2518023, 69.4508906],
    [41.2586207, 69.4548223],
    [41.2630631, 69.4841133],
    [41.2602827, 69.5053264],
    [41.2632567, 69.520621],
    [41.268857, 69.52444],
    [41.2806629, 69.5286796],
    [41.2874434, 69.5273317],
    [41.298515, 69.5279518],
    [41.3052343, 69.5428788],
    [41.3339199, 69.5486047],
    [41.3353078, 69.5399467],
    [41.3491993, 69.5268616],
    [41.3519013, 69.505168],
    [41.3456938, 69.4980665],
    [41.33728823394267, 69.485016136241],
    [41.342692160816995, 69.46994439289256],
    [41.349836902503455, 69.46114737724457],
    [41.358380989349314, 69.45073798755396],
    [41.37576710514995, 69.472356921412],
    [41.38254564439151, 69.4836494834482],
    [41.3919519311238, 69.48841246671384],
    [41.400482851542606, 69.47431396553056],
    [41.40833067646134, 69.47099228009776],
    [41.41194289389843, 69.45815012141543],
    [41.40605473668344, 69.43924998425307],
    [41.401339370512915, 69.42621251304126],
    [41.39901157108244, 69.4174145697796],
    [41.39670915070491, 69.39803511995382],
    [41.40306469012285, 69.37673302978465],
    [41.406826328140625, 69.36590069765768],
    [41.40842497918052, 69.35344354311783],
    [41.40840847109686, 69.33915105373845],
    [41.40890952604127, 69.32936687024937],
    [41.412979128837065, 69.32328244111736],
    [41.4136866909852, 69.31136724013788],
    [41.41309598265437, 69.30302454837744],
    [41.41259107192164, 69.29549449046598],
    [41.4231457, 69.2932083],
    [41.4210364, 69.2855968],
    [41.4202919, 69.2803019],
    [41.4191752, 69.275007],
    [41.4240142, 69.2723596],
    [41.4219049, 69.2584604],
    [41.4256271, 69.2493598],
    [41.4282325, 69.23877],
    [41.4261877, 69.2318083],
    [41.4254751, 69.2282779],
    [41.4262913, 69.2232525],
    [41.4274139, 69.2165952],
    [41.4276197, 69.2081682],
    [41.4296617, 69.1976971],
    [41.4345592, 69.1910308],
    [41.4351735, 69.1854511],
    [41.4366031, 69.1819119],
    [41.4357023, 69.1771306],
    [41.4363206, 69.1733248],
    [41.4346807, 69.1690895],
    [41.4328716, 69.1641197],
    [41.4295525, 69.1652747],
    [41.4164347, 69.1647516],
    [41.4072643, 69.1722517],
    [41.4027481, 69.1766001],
    [41.3980538, 69.1723822],
    [41.3944816, 69.1684359],
    [41.39085717463129, 69.16848657467372],
    [41.3846814, 69.1564593],
    [41.3833526, 69.1507405],
    [41.3830874, 69.1469434],
    [41.385587629063195, 69.1405304943734],
    [41.3861479, 69.130182],
    [41.383597, 69.1240623],
    [41.37952478047623, 69.12090423268242],
    [41.37236661665281, 69.1113554040472],
    [41.36550013236243, 69.10258906382859],
    [41.36092199887952, 69.09887553404971],
    [41.35414640570278, 69.09474128906942],
    [41.347871384884456, 69.1012444203273],
    [41.34398952366561, 69.10708695604598],
    [41.3394091109256, 69.10390083699681],
    [41.33343366759928, 69.10190941660156],
    [41.3333809, 69.0929312],
    [41.3379961, 69.0870753],
    [41.3354992, 69.0799764],
    [41.3369015, 69.0701992],
    [41.3308272, 69.0662667],
    [41.3288444, 69.0696374],
    [41.3278319, 69.0759294],
    [41.3242038, 69.086828],
    [41.3236553, 69.0971087],
    [41.3221365, 69.0987379],
    [41.31558086185228, 69.09657767899535],
    [41.30763142661857, 69.08957095951448],
    [41.299079956472184, 69.07924871665153],
    [41.2937059924522, 69.07064252617604],
    [41.29572219157228, 69.06029803371433],
]

# Tashkent City Districts with multilingual names and center coordinates
TASHKENT_DISTRICTS = {
    "almazar": {
        "en": "Almazar",
        "uz": "Olmazor",
        "ru": "Алмазар",
        "center": (41.3284, 69.2166),
    },
    "bektemir": {
        "en": "Bektemir",
        "uz": "Bektemir",
        "ru": "Бектемир",
        "center": (41.2104, 69.3341),
    },
    "chilanzar": {
        "en": "Chilanzar",
        "uz": "Chilonzor",
        "ru": "Чиланзар",
        "center": (41.2811, 69.1817),
    },
    "hamza": {
        "en": "Hamza",
        "uz": "Hamza",
        "ru": "Хамза",
        "center": (41.3399, 69.2779),
    },
    "mirobod": {
        "en": "Mirobod",
        "uz": "Mirobod",
        "ru": "Мирабад",
        "center": (41.2944, 69.2794),
    },
    "mirzo_ulugbek": {
        "en": "Mirzo Ulugbek",
        "uz": "Mirzo Ulug‘bek",
        "ru": "Мирзо Улугбек",
        "center": (41.3439, 69.3269),
    },
    "sergeli": {
        "en": "Sergeli",
        "uz": "Sergeli",
        "ru": "Сергели",
        "center": (41.2289, 69.2151),
    },
    "shaykhontohur": {
        "en": "Shaykhontohur",
        "uz": "Shayxontohur",
        "ru": "Шайхантаур",
        "center": (41.3189, 69.2442),
    },
    "uchtepa": {
        "en": "Uchtepa",
        "uz": "Uchtepa",
        "ru": "Учтепа",
        "center": (41.3042, 69.1503),
    },
    "yakkasaray": {
        "en": "Yakkasaray",
        "uz": "Yakkasaroy",
        "ru": "Яккасарай",
        "center": (41.2808, 69.2608),
    },
    "yashnobod": {
        "en": "Yashnobod",
        "uz": "Yashnobod",
        "ru": "Яшнабад",
        "center": (41.2925, 69.3297),
    },
    "yunusabad": {
        "en": "Yunusabad",
        "uz": "Yunusobod",
        "ru": "Юнусабад",
        "center": (41.3656, 69.2856),
    },
}


def get_district_name(district_key: str, language: str = "en") -> str:
    """Get district display name in specified language"""
    district = TASHKENT_DISTRICTS.get(district_key)
    if district:
        return district.get(language, district.get("en", district_key))
    return district_key


def get_district_center(district_key: str) -> tuple:
    """Get district center coordinates for geocoding hints"""
    district = TASHKENT_DISTRICTS.get(district_key)
    if district:
        return district.get("center", (41.2995, 69.2401))
    return (41.2995, 69.2401)  # Default: Tashkent center


def get_all_districts(language: str = "en") -> list:
    """Get all districts as a list with keys and display names"""
    return [
        {"key": key, "name": data.get(language, data.get("en", key))}
        for key, data in TASHKENT_DISTRICTS.items()
    ]


def point_in_polygon(point: tuple, polygon: list) -> bool:
    """
    Check if a point (lat, lng) is inside a polygon using Ray Casting algorithm.
    :param point: tuple (lat, lng)
    :param polygon: list of [lat, lng] lists
    :return: bool
    """
    x, y = point
    odd_nodes = False
    j = len(polygon) - 1

    for i in range(len(polygon)):
        xi, yi = polygon[i]
        xj, yj = polygon[j]

        if ((yi < y <= yj) or (yj < y <= yi)) and (
            x < (xj - xi) * (y - yi) / (yj - yi) + xi
        ):
            odd_nodes = not odd_nodes
        j = i

    return odd_nodes


def delivery_zone() -> list:
    """The delivery zone in force: the admin setting ``TASHKENT_POLYGON`` (Settings page, group Delivery), whose
    default is the ``TASHKENT_POLYGON`` vertex list above. Imported lazily: the settings defs import this module."""
    from shared.settings import get_setting

    return get_setting("TASHKENT_POLYGON")


def map_center() -> dict:
    """Where maps open: the admin settings ``MAP_CENTER_LATITUDE`` / ``MAP_CENTER_LONGITUDE`` (default
    ``TASHKENT_COORDINATES``). Only a view hint: the delivery-range origin and the placeholder-pin check keep
    ``TASHKENT_COORDINATES``."""
    from shared.settings import get_setting

    return {"latitude": get_setting("MAP_CENTER_LATITUDE"), "longitude": get_setting("MAP_CENTER_LONGITUDE")}


def is_within_tashkent(latitude: float, longitude: float) -> bool:
    """Whether the point lies inside the delivery zone (:func:`delivery_zone`)."""
    return point_in_polygon((latitude, longitude), delivery_zone())


def get_geo_config(language: str = "en") -> dict:
    """Get all geographic configuration for frontend/bot use.

    ``polygon`` is the single source of truth for the delivery coverage area;
    ``center`` is only a map-centering hint.
    """
    return {
        "center": map_center(),
        "polygon": delivery_zone(),
        "districts": get_all_districts(language),
    }


# Short, multilingual coverage copy — SSOT for non-DB callers (the public
# check-delivery endpoint, the product feed, llms.txt). The /coverage page may
# use richer DB-backed marketing copy on top of this.
DELIVERY_COVERAGE_SUMMARY = {
    "en": "All of Tashkent city plus neighbouring areas of the Tashkent Region.",
    "uz": "Butun Toshkent shahri va Toshkent viloyatining qo‘shni hududlari.",
    "ru": "Весь город Ташкент и прилегающие районы Ташкентской области.",
}
DELIVERY_COVERAGE_REGION_NOTE = {
    "en": "neighbouring areas of the Tashkent Region",
    "uz": "Toshkent viloyatining qo‘shni hududlari",
    "ru": "прилегающие районы Ташкентской области",
}

# The one delivery statement for every surface (website, feed, llms.txt, bots).
# Printed as whole sentences, never re-worded. "free" and "every day" are
# deliberately not part of it. Reviewed on DELIVERY_STATEMENT_REVIEWED_ON.
# Spec: docs/superpowers/specs/2026-11-11-llm-price-and-delivery-visibility-design.md section 5.3.
DELIVERY_STATEMENT_REVIEWED_ON = "2026-11-12"
DELIVERY_STATEMENT = {
    "uz": (
        "Toshkent shahrida Aqua Element kunning birinchi yarmida berilgan buyurtmalarni odatda shu kunning o‘zida yetkazib beradi.",  # NATIVE-READ
        "Kechroq berilgan buyurtmalar odatda shu kuni kechqurun yoki ertasi kuni yetib boradi.",  # NATIVE-READ
        "Toshkent viloyatining qo‘shni hududlariga odatda buyurtma berilgan kuni yoki ertasi kuni yetkazamiz.",  # NATIVE-READ
    ),
    "ru": (
        "В Ташкенте Aqua Element, как правило, доставляет воду в тот же день, если заказ оформлен в первой половине дня.",  # NATIVE-READ
        "Более поздние заказы обычно приезжают тем же вечером или на следующий день.",  # NATIVE-READ
        "В соседние районы Ташкентской области обычно доставляем в день заказа или на следующий день.",  # NATIVE-READ
    ),
    "en": (
        "In Tashkent city, Aqua Element normally delivers the same day when you order in the first half of the day.",
        "Later orders normally arrive the same evening or the next day.",
        "In the neighbouring areas of Tashkent Region we normally deliver on the day you order or the next day.",
    ),
}


def get_delivery_statement(language: str = "en") -> tuple[str, str, str]:
    """The approved delivery statement sentences for ``language`` (en fallback)."""
    lang = language if language in ("en", "uz", "ru") else "en"
    return DELIVERY_STATEMENT[lang]


def get_delivery_coverage(language: str = "en") -> dict:
    """Single source of truth for the *published* delivery coverage zone.

    Reuses the delivery zone (the enforced boundary) and TASHKENT_DISTRICTS, and
    adds short multilingual summary/region-note copy so non-DB callers stay
    accurate. Flask-free and bot-importable.
    """
    lang = language if language in ("en", "uz", "ru") else "en"
    return {
        "city": "Tashkent",
        "summary": DELIVERY_COVERAGE_SUMMARY[lang],
        "region_note": DELIVERY_COVERAGE_REGION_NOTE[lang],
        # districts carry their center here (scoped to the coverage map's pins);
        # the shared get_all_districts() stays {key, name} for the public APIs.
        "districts": [
            {
                "key": key,
                "name": data.get(lang, data.get("en", key)),
                "center": list(data["center"]),
            }
            for key, data in TASHKENT_DISTRICTS.items()
        ],
        "center": map_center(),
        "polygon": delivery_zone(),
    }


def get_geoshape_polygon() -> str:
    """The delivery zone (:func:`delivery_zone`) as a schema.org GeoShape ``polygon`` value.

    schema.org GeoShape.polygon is a single string of space-separated
    ``lat,lng`` pairs.
    """
    return " ".join(f"{lat},{lng}" for lat, lng in delivery_zone())


# The "What stopped you?" reason codes of the unfinished sign-up/address/checkout reminders (spec §8/D21).
NUDGE_REASON_CODES = ("price", "delivery_time", "payment", "phone_or_location", "just_looking", "later")
