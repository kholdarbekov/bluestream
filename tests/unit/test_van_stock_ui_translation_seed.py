"""Guards for scripts/seed_ui_van_stock_translations.py, the admin Van stock copy (category `ui_staff`, bare
`van_stock_*` keys, read as `t('staff:van_stock_...', 'fallback')`; spec 2026-11-18 §6.27).

Two kinds of key live in the seed:
  * the page's own labels, each a literal `t('staff:van_stock_x', 'English')` call somewhere in admin_ui/src: the
    seeded English must equal that fallback byte for byte, every literal key must be seeded, every seeded label must be
    read;
  * the five refusal families (`van_stock_error_<code>`, `van_stock_block_<block_code>`,
    `van_stock_case_block_<block_code>`, `van_stock_vehicle_block_<reason>`, `van_stock_not_on_board_<reason>`), which ONE helper
    (admin_ui/src/components/vanStock/refusalText.js) builds from the refusal, so they count as read through it, and
    each must name a code or reason the backend really writes (the literal appears under business_app/ or shared/);
  * the reason family (`van_stock_reason_<value>`), which ONE helper (admin_ui/src/components/vanStock/reasonText.js)
    builds from a reason the overview publishes or a movement / case carries: exactly one row per such reason;
  * the value families (a case's kind, decision and status, a movement's type and places, a transfer's status), which
    ONE helper (admin_ui/src/components/vanStock/stockWords.js) builds from a shared/enums.py value: exactly one row per
    enum value, and the helper's filter lists name exactly the enum's values.

The seed is read as data; only the last test opens an app context, to resolve the rows through the real
AdminUiTranslationService `staff` namespace.
"""

import ast
import re

import pytest

from tests.unit.test_place_group_translation_seeds import (
    _JS_STRING,
    REPO_ROOT,
    _i18next_placeholders,
    _load,
    _source,
    _unquote_js,
)

SEED = "seed_ui_van_stock_translations"
LANGUAGES = ("en", "uz", "ru")
PREFIX = "van_stock_"
ADMIN_SRC = REPO_ROOT / "admin_ui" / "src"
HELPER = ADMIN_SRC / "components" / "vanStock" / "refusalText.js"
REASON_HELPER = ADMIN_SRC / "components" / "vanStock" / "reasonText.js"
# Built from a published reason value (`GET /admin/van-stock` `receipt_reasons` / `write_off_reasons`).
REASON_PREFIX = "van_stock_reason_"
STOCK_WORDS = ADMIN_SRC / "components" / "vanStock" / "stockWords.js"
# Built from a shared/enums.py value: prefix -> (enum class name, the helper's filter list naming its values, if any).
ENUM_FAMILIES = {
    "van_stock_case_kind_": ("StockCaseKind", "CASE_KINDS"),
    "van_stock_decision_": ("StockCaseDecision", "CASE_DECISIONS"),
    "van_stock_case_status_": ("StockCaseStatus", "CASE_STATUSES"),
    "van_stock_movement_": ("StockMovementType", "MOVEMENT_TYPES"),
    "van_stock_place_": ("StockPlace", None),
    "van_stock_transfer_status_": ("StockTransferStatus", "TRANSFER_STATUSES"),
}
# family prefix -> how the backend spells the member: an error code in upper case, or a block code / reason as is.
FAMILIES = {
    "van_stock_error_": str.upper,
    "van_stock_block_": str,
    "van_stock_case_block_": str,
    "van_stock_vehicle_block_": str,
    "van_stock_not_on_board_": str,
}
# The STOCK_NOT_ON_BOARD family (`details.reason`): the Orders and Delivery pages' Delivered refusal.
NOT_ON_BOARD_PREFIX = "van_stock_not_on_board_"

_USED = re.compile(r"""['"]staff:(van_stock_[a-z0-9_]+)['"]""")
_PAIR = re.compile(
    r"""(['"])staff:(van_stock_[a-z0-9_]+)\1\s*,\s*({s}(?:\s*\+\s*{s})*)""".format(s=_JS_STRING),
    re.S,
)


def _catalog():
    return _load(SEED).VAN_STOCK_TRANSLATIONS


def _admin_sources():
    """Every admin UI source file, tests excluded."""
    for path in sorted(ADMIN_SRC.rglob("*")):
        if path.suffix not in {".js", ".jsx"} or "__tests__" in path.parts or ".test." in path.name:
            continue
        yield path.read_text(encoding="utf-8")


def _used_keys():
    return {key for text in _admin_sources() for key in _USED.findall(text)}


def _fallbacks():
    found = {}
    for text in _admin_sources():
        for _, key, expr in _PAIR.findall(text):
            found.setdefault(key, "".join(_unquote_js(lit) for lit in re.findall(_JS_STRING, expr, re.S)))
    return found


def _family(key):
    return next((prefix for prefix in FAMILIES if key.startswith(prefix)), None)


def _dynamic(key):
    """A key some helper builds at runtime (a refusal, reason or value family), never written literally."""
    return (
        _family(key) is not None
        or key.startswith(REASON_PREFIX)
        or any(key.startswith(prefix) for prefix in ENUM_FAMILIES)
    )


def _backend_literals():
    """Every quoted word under business_app/ and shared/ (the vocabulary the backend writes: a reason like
    `StockNoVanReason`'s lives in shared/)."""
    sources = [*(REPO_ROOT / "business_app").rglob("*.py"), *(REPO_ROOT / "shared").rglob("*.py")]
    text = "\n".join(p.read_text(encoding="utf-8") for p in sources)
    return set(re.findall(r"""["']([A-Za-z0-9_]+)["']""", text))


@pytest.mark.unit
def test_seed_side_effect_is_behind_a_main_guard():
    """Importing the seed (as these tests do) must not write: the only module-level call is under the guard."""
    tree = ast.parse(_source(SEED))
    top_level_calls = [node for node in tree.body if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)]
    assert not top_level_calls
    guards = [node for node in tree.body if isinstance(node, ast.If) and "__main__" in ast.unparse(node.test)]
    assert len(guards) == 1


@pytest.mark.unit
def test_seed_is_ui_staff_bare_van_stock_keys_in_every_language():
    module = _load(SEED)
    assert module.UI_STAFF_CATEGORY == "ui_staff"
    catalog = module.VAN_STOCK_TRANSLATIONS
    assert set(catalog) == set(LANGUAGES)
    keys = set(catalog["en"])
    for lang in LANGUAGES:
        assert set(catalog[lang]) == keys, lang
        for key, value in catalog[lang].items():
            assert key.startswith(PREFIX) and "." not in key, key
            assert value.strip(), f"{key}:{lang}"


@pytest.mark.unit
def test_seed_english_matches_the_admin_ui_fallbacks_exactly():
    """A mismatch means the page changes wording the moment the seed lands."""
    en = _catalog()["en"]
    used = _used_keys()
    fallbacks = _fallbacks()
    assert used, "no t('staff:van_stock_...') call site found: the page moved?"
    assert not used - set(fallbacks), f"rendered with no inline English fallback: {sorted(used - set(fallbacks))}"
    for key in used:
        assert en.get(key) == fallbacks[key], key


@pytest.mark.unit
def test_every_key_the_admin_ui_renders_is_seeded_and_every_seeded_key_is_rendered():
    en = _catalog()["en"]
    used = _used_keys()
    assert not used - set(en), f"unseeded: {sorted(used - set(en))}"
    unread = sorted(key for key in en if key not in used and not _dynamic(key))
    assert not unread, f"seeded but never read: {unread}"


@pytest.mark.unit
def test_the_refusal_families_are_read_through_the_one_helper():
    helper = HELPER.read_text(encoding="utf-8")
    assert "`staff:${key}`" in helper, "the helper no longer builds the staff: key"
    for prefix in FAMILIES:
        assert f"'{prefix}'" in helper, prefix
    # No page spells a family key by hand: the helper is the one place a refusal is worded.
    by_hand = sorted(key for key in _used_keys() if _dynamic(key))
    assert not by_hand, f"family keys written outside the helper: {by_hand}"


@pytest.mark.unit
def test_every_published_reason_and_only_those_has_seeded_copy():
    """The overview publishes the routes' own reasons, a movement or a charged case carries "charged" (set only by a
    charge), and an override's found carries `FOUND_REASON`; each is worded by its `van_stock_reason_<value>` row, read
    through one helper. A new reason without a row would show its raw value; a row with no reason is dead."""
    from business_app.serializers.van_stock_serializers import RECEIPT_REASONS
    from business_app.services.van_stock.booking import FOUND_REASON
    from shared.enums import StockWriteOffReason

    helper = REASON_HELPER.read_text(encoding="utf-8")
    assert f"`staff:{REASON_PREFIX}${{value}}`" in helper, "the reason helper no longer builds the staff: key"
    published = set(RECEIPT_REASONS) | {reason.value for reason in StockWriteOffReason} | {FOUND_REASON}
    for lang in LANGUAGES:
        seeded = {key[len(REASON_PREFIX) :] for key in _catalog()[lang] if key.startswith(REASON_PREFIX)}
        assert seeded == published, f"{lang}: unworded {sorted(published - seeded)}, dead {sorted(seeded - published)}"


def _js_list(source, name):
    block = re.search(rf"export const {name} = \[(.*?)\];", source, re.S)
    assert block, f"{name} moved"
    return re.findall(r"""['"]([a-z_]+)['"]""", block.group(1))


@pytest.mark.unit
def test_every_enum_value_and_only_those_has_seeded_copy_and_a_filter_option():
    """A case's kind, decision and status, a movement's type and places and a transfer's status are worded by
    `<prefix><value>` rows read through stockWords.js, and filtered by its lists: both move with shared/enums.py. A new
    value without a row would show raw; without a list entry it could never be filtered; a row with no value is dead."""
    import shared.enums as enums

    helper = STOCK_WORDS.read_text(encoding="utf-8")
    assert (
        "`staff:${STOCK_WORD_FAMILIES.get(family)}${value}`" in helper
    ), "stockWords.js no longer builds the staff: key"
    for prefix, (enum_name, js_list) in ENUM_FAMILIES.items():
        assert f"'{prefix}'" in helper, prefix
        values = [member.value for member in getattr(enums, enum_name)]
        if js_list is not None:
            assert _js_list(helper, js_list) == values, f"{js_list} != {enum_name}"
        for lang in LANGUAGES:
            seeded = {key[len(prefix) :] for key in _catalog()[lang] if key.startswith(prefix)}
            assert seeded == set(
                values
            ), f"{prefix}:{lang}: unworded {sorted(set(values) - seeded)}, dead {sorted(seeded - set(values))}"


@pytest.mark.unit
def test_every_family_key_names_a_code_or_reason_the_backend_writes():
    literals = _backend_literals()
    stale = []
    for key in _catalog()["en"]:
        prefix = _family(key)
        if prefix is None:
            continue
        member = FAMILIES[prefix](key[len(prefix) :])
        if member not in literals:
            stale.append(f"{key} -> {member!r}")
    assert not stale, f"family keys naming nothing the backend writes: {stale}"


@pytest.mark.unit
def test_a_count_nobody_answered_names_the_offices_way_out():
    """Besides waiting, the office can close the count itself (the Counts tab's "Close without an answer")."""
    key = "van_stock_case_block_waiting_for_answer"
    ways_out = {
        "en": ", or close the count without an answer",
        "uz": " yoki sanoqni javobsiz yoping",
        "ru": ", или закройте подсчёт без ответа",
    }
    for lang, way_out in ways_out.items():
        assert _catalog()[lang][key].endswith(way_out), lang


@pytest.mark.unit
def test_placeholders_are_identical_in_every_language():
    """A dropped ``{{date}}`` is a fact the admin never sees."""
    catalog = _catalog()
    for key, en in catalog["en"].items():
        expected = _i18next_placeholders(en)
        for lang in LANGUAGES:
            assert _i18next_placeholders(catalog[lang][key]) == expected, f"{key}:{lang}"


@pytest.mark.unit
def test_every_uz_and_ru_line_is_marked_for_the_native_read():
    src = _source(SEED)
    for lang in ("uz", "ru"):
        start = src.index(f'\n    "{lang}": {{\n')
        block = src[start : src.index("\n    },", start)]
        rows = [line for line in block.splitlines() if line.strip().startswith(f'"{PREFIX}')]
        assert len(rows) == len(_catalog()[lang]), lang
        for line in rows:
            assert line.rstrip().endswith("# NATIVE-READ"), line


@pytest.mark.unit
def test_no_other_script_seeds_a_van_stock_key():
    """One key, one owning script: a later seed re-assigns the row's category."""
    claim = re.compile(r"""["']van_stock_[a-z0-9_]+["']\s*:""")
    for script in (REPO_ROOT / "scripts").glob("*.py"):
        if script.stem == SEED:
            continue
        assert not claim.search(script.read_text(encoding="utf-8")), f"{script.name} seeds a van_stock_* key"


@pytest.mark.unit
def test_the_rows_resolve_through_the_staff_namespace(app, db):
    from business_app.services.admin_ui_translation_service import AdminUiTranslationService

    module = _load(SEED)
    with app.app_context():
        module.seed_ui_van_stock_translations()
        for lang in LANGUAGES:
            served = AdminUiTranslationService.get_translations(lang, "staff")
            for key in ("van_stock_nav", "van_stock_over_promised", "van_stock_error_vehicle_name_taken"):
                assert served[key] == module.VAN_STOCK_TRANSLATIONS[lang][key], f"{key}:{lang}"


SERVICE = ADMIN_SRC / "services" / "vanStockService.js"
# Seeded `van_stock_error_*` codes that no admin_van_stock route raises: the staff pages' and the order pages'
# refusals, explained there (their own requests name them).
NOT_ADMIN_VAN_STOCK_ROUTE_CODES = {"STAFF_DRIVER_HOLDS_STOCK", "STOCK_OVERRIDE_FORBIDDEN"}
# The family codes the Van stock page words by their reason (refusalText.js FAMILIES).
FAMILY_CODES = {"STOCK_ACTION_BLOCKED", "STOCK_CASE_DECISION_BLOCKED", "VEHICLE_HOLDS_STOCK"}


def _handled_codes():
    """`VAN_STOCK_HANDLED_CODES` as vanStockService.js spells it: the codes api.js does not toast for a van-stock
    write, because its caller shows `vanStockRefusalText`."""
    source = SERVICE.read_text(encoding="utf-8")
    block = re.search(r"export const VAN_STOCK_HANDLED_CODES = \[(.*?)\];", source, re.S)
    assert block, "VAN_STOCK_HANDLED_CODES moved"
    return set(re.findall(r"""['"]([A-Z0-9_]+)['"]""", block.group(1)))


@pytest.mark.unit
def test_every_seeded_van_stock_route_code_is_one_the_page_explains_itself():
    """A seeded refusal the service does not name as handled shows twice (api.js's toast and the dialog's copy); a
    handled code with no copy shows the backend's English. So the two lists move together."""
    handled = _handled_codes()
    prefix = "van_stock_error_"
    seeded = {key[len(prefix) :].upper() for key in _catalog()["en"] if key.startswith(prefix)}
    route_codes = seeded - NOT_ADMIN_VAN_STOCK_ROUTE_CODES
    assert not route_codes - handled, f"seeded but toasted as well: {sorted(route_codes - handled)}"
    assert not FAMILY_CODES - handled, f"family codes toasted as well: {sorted(FAMILY_CODES - handled)}"
    worded = route_codes | FAMILY_CODES
    assert not handled - worded, f"handled with no seeded copy: {sorted(handled - worded)}"


REFUSALS = ADMIN_SRC / "utils" / "vanStockRefusals.js"
# Each list of utils/vanStockRefusals.js and the request builders that name it in `handledErrorCodes`.
REFUSAL_LIST_USERS = {
    "STAFF_HOLDS_STOCK_CODES": ("services/staffService.js", "services/adminService.js"),
    "DELIVERED_REFUSAL_CODES": ("pages/Orders.js", "pages/Delivery.js"),
}


def _refusal_list(name):
    source = REFUSALS.read_text(encoding="utf-8")
    block = re.search(rf"export const {name} = \[(.*?)\];", source, re.S)
    assert block, f"{name} moved"
    return set(re.findall(r"""['"]([A-Z0-9_]+)['"]""", block.group(1)))


@pytest.mark.unit
def test_the_seeded_codes_no_van_stock_route_raises_are_handled_by_the_pages_that_show_them():
    """STAFF_DRIVER_HOLDS_STOCK (the staff pages, the Users page) and STOCK_OVERRIDE_FORBIDDEN (the Delivered dialogs of
    the Orders and Delivery pages) are left out of VAN_STOCK_HANDLED_CODES above on purpose: those pages word them from
    this seed, so their own requests must name them, or api.js toasts the backend's English sentence as well."""
    lists = {name: _refusal_list(name) for name in REFUSAL_LIST_USERS}
    handled = set().union(*lists.values())
    assert NOT_ADMIN_VAN_STOCK_ROUTE_CODES <= handled, sorted(NOT_ADMIN_VAN_STOCK_ROUTE_CODES - handled)
    literals = _backend_literals()
    assert not handled - literals, f"handled codes the backend never raises: {sorted(handled - literals)}"
    for name, users in REFUSAL_LIST_USERS.items():
        for rel in users:
            assert name in (ADMIN_SRC / rel).read_text(encoding="utf-8"), f"{rel} no longer names {name}"


@pytest.mark.unit
def test_every_reason_the_not_on_board_refusal_carries_and_only_those_has_seeded_copy():
    """STOCK_NOT_ON_BOARD's `details.reason` is `no_driver`, `short` (`VanStockBooking`'s `_MESSAGES`) or why the driver
    delivers from no van (`StockNoVanReason`); the Orders and Delivery pages word each as
    `van_stock_not_on_board_<reason>`. A reason without a row would show the backend's English to a uz/ru admin."""
    from business_app.services.van_stock.booking import _MESSAGES
    from shared.staff_constants import StockNoVanReason

    carried = set(_MESSAGES) | {reason.value for reason in StockNoVanReason}
    for lang in LANGUAGES:
        seeded = {key[len(NOT_ON_BOARD_PREFIX) :] for key in _catalog()[lang] if key.startswith(NOT_ON_BOARD_PREFIX)}
        assert seeded == carried, f"{lang}: unworded {sorted(carried - seeded)}, dead {sorted(seeded - carried)}"


@pytest.mark.unit
def test_the_not_on_board_family_is_handled_where_the_refusal_is_shown():
    """STOCK_NOT_ON_BOARD reaches no Van stock route: the Orders and Delivery pages show it, so their requests name it
    (DELIVERED_REFUSAL_CODES) and api.js does not toast the backend's English sentence beside the seeded copy."""
    assert "STOCK_NOT_ON_BOARD" in _refusal_list("DELIVERED_REFUSAL_CODES")
    assert "STOCK_NOT_ON_BOARD" not in _handled_codes()
    assert "['STOCK_NOT_ON_BOARD', { prefix: 'van_stock_not_on_board_', field: 'reason' }]" in HELPER.read_text(
        encoding="utf-8"
    )
