"""No admin page reads another page's translation (decision batch 2026-12-02, B21).

`admin_ui/src/i18n.js` sets `fallbackNS: ['common']`, and `common` is the union of every `ui` and `ui_*` row.
While page seeds stored BARE keys, a page that read a key its own seed did not write fell through to `common` and
showed whichever page's row held that key: the DeliveryPersons drawer titled `t('staff:details')` read
"Subscription", the Operators search box `t('staff:search_placeholder')` read "Search categories...". Page rows are
now stored as ``<category>.<key>``, so that fallthrough finds nothing — and the page shows its key instead, unless
its own seed writes it. This static scan of `admin_ui/src` keeps both halves true:

(a) a bare key a page reads under namespace N that another namespace's seed writes is also written by N's seed
    (`common` has no bare seed, so a bare `common:` read of a page word fails: use `ui.common.*`);
(b) a bare key read under a scoped namespace with NO inline fallback is written by that namespace's seed, except
    the frozen `UNSEEDED_NO_FALLBACK_ALLOWLIST` (79 English-only `staff:` keys);
(c) that allowlist is not stale.

How a call is read: each file's `const { t } = useTranslation(...)` gives the namespace list (first = default; a
file with several bindings uses the nearest preceding one); every `t('[ns:]key' ...)` with a literal key and no `.`
in it is checked under its explicit `ns:` or the default. Dynamic keys (template literals, `'staff:' + role`) and a
`t` received through props are out of reach of a static scan.
"""

import importlib.util
import re
from collections import defaultdict
from pathlib import Path

from business_app.services.admin_ui_translation_service import AdminUiTranslationService

ROOT = Path(__file__).resolve().parents[2]
ADMIN_SRC = ROOT / "admin_ui" / "src"
LANGUAGES = ("en", "uz", "ru")

# Bare keys read with no inline fallback under a scoped namespace that NO seed writes: the English-only `staff:`
# keys of the staff pages (Operators, DeliveryPersons, StaffManagement, AssignDeliveryModal, DeliveryMap, ...). They
# render as their key until seeded. Seeding them is a separate item (owner question Q-B21, out of scope of B21; 192
# `staff:` keys are seeded nowhere, these 80 of them also have no fallback). Frozen at what the scan found after the
# B21 fix: 80 entries; 79 since the driver form lost its delivery limit (owner decision 16, `max_concurrent`). Shrink
# it as keys get seeded or pages stop reading them; never grow it.
UNSEEDED_NO_FALLBACK_ALLOWLIST: frozenset[tuple[str, str]] = frozenset(
    ("staff", key)
    for key in (
        "active_deliveries", "active_drivers", "active_now", "active_operators", "add_delivery_person", "add_operator",
        "assign_delivery", "availability", "available", "available_now", "avg_delivery_time", "banned", "bicycle",
        "busy", "car", "cash_collected", "cash_reconciliation", "deliveries", "deliveries_today", "delivery_assigned",
        "delivery_count", "delivery_driver", "delivery_map", "delivery_person_created", "delivery_person_updated",
        "delivery_persons", "delivery_reassigned", "driver_name", "edit_delivery_person", "edit_operator",
        "emergency_contact", "employee_id", "generate_invite", "grand_total", "hide_map", "hire_date", "last_login",
        "last_update", "minutes", "motorcycle", "mute", "no_locations_available", "notifications",
        "notifications_updated", "operator", "operator_created", "operator_details", "operator_updated", "operators",
        "orders_today", "overview", "pending_orders", "performance_stats", "rating", "reassign", "reassign_delivery",
        "reassign_info", "roles", "roles_updated", "select_delivery_person", "select_person_placeholder", "select_role",
        "select_staff_member", "show_map", "staff_management", "success_rate", "total_deliveries", "total_drivers",
        "total_operators", "total_staff", "truck", "unassigned_deliveries", "unmute", "vehicle", "vehicle_number",
        "view_on_map", "working_hours", "working_hours_end", "working_hours_start",
    )
)

_BINDING = re.compile(r"\{[^}]*\bt\b[^}]*\}\s*=\s*useTranslation\(\s*([^)]*?)\s*\)")
_NAMESPACE = re.compile(r"""['"]([a-z_]+)['"]""")
_CALL = re.compile(r"""(?<![\w.$])t\(\s*(['"])([^'"\n]+)\1""")


def _seed_keys_by_category():
    """{category: {bare key}} across every `scripts/seed_ui_*.py`, read from the modules' real tables."""
    found = defaultdict(set)
    for path in sorted((ROOT / "scripts").glob("seed_ui_*.py")):
        spec = importlib.util.spec_from_file_location(f"_bleed_seed_{path.stem}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        category = next(
            value
            for name, value in vars(module).items()
            if name.endswith("CATEGORY") and isinstance(value, str) and value.startswith("ui_")
        )
        for value in vars(module).values():
            if not isinstance(value, dict) or not value:
                continue
            if set(LANGUAGES) <= set(value) and all(isinstance(v, dict) for v in value.values()):
                for lang in LANGUAGES:
                    found[category] |= set(value[lang])
            elif all(isinstance(v, tuple) and len(v) == len(LANGUAGES) for v in value.values()):
                found[category] |= set(value)
    assert found, "no seed_ui_* table found"
    return found


def _seeded(namespace, seeds):
    """The bare keys namespace's own seed writes (`common` has none)."""
    category = AdminUiTranslationService.category_for(namespace)
    return seeds.get(category, set()) if category != AdminUiTranslationService.SHARED_UI_CATEGORY else set()


def _has_fallback(source, end):
    """Whether the `t(` call whose key literal ends at `end` passes an English fallback.

    True for a second argument that is a string or an options object carrying `defaultValue`; None when the key is
    not a literal at all (`'staff:' + role`)."""
    index = end
    while source[index].isspace():
        index += 1
    if source[index] == ")":
        return False
    if source[index] != ",":
        return None
    index += 1
    while source[index].isspace():
        index += 1
    if source[index] in "'\"`":
        return True
    if source[index] != "{":
        return False
    depth, cursor = 0, index
    while True:
        char = source[cursor]
        if char in "'\"`":
            cursor += 1
            while source[cursor] != char:
                cursor += 2 if source[cursor] == "\\" else 1
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return "defaultValue" in source[index:cursor]
        cursor += 1


def _calls():
    """Every literal bare `t()` read in admin_ui/src: (file, line, namespace, key, has_fallback)."""
    found = []
    for path in sorted(ADMIN_SRC.rglob("*")):
        if path.suffix not in (".js", ".jsx") or "__tests__" in path.parts or ".test." in path.name:
            continue
        source = path.read_text(encoding="utf-8")
        bindings = [
            (match.start(), _NAMESPACE.findall(match.group(1)) or ["common"]) for match in _BINDING.finditer(source)
        ]
        if not bindings:
            continue
        for match in _CALL.finditer(source):
            namespace, _, key = match.group(2).rpartition(":")
            if not key or "." in key:
                continue
            fallback = _has_fallback(source, match.end())
            if fallback is None:
                continue
            preceding = [names for start, names in bindings if start < match.start()]
            default = (preceding[-1] if preceding else bindings[0][1])[0]
            line = source.count("\n", 0, match.start()) + 1
            found.append((str(path.relative_to(ROOT)), line, namespace or default, key, fallback))
    assert len(found) > 1000, f"the scan matched only {len(found)} calls: did the call shape change?"
    return found


def test_no_page_reads_a_key_only_another_page_seeds():
    seeds = _seed_keys_by_category()
    offenders = defaultdict(list)
    for file, line, namespace, key, _ in _calls():
        if key in _seeded(namespace, seeds):
            continue
        owners = sorted(category for category, keys in seeds.items() if key in keys)
        if owners:
            offenders[(namespace, key)].append(f"{file}:{line} (seeded by {', '.join(owners)})")
    lines = [f"  {ns}:{key} at {'; '.join(sites)}" for (ns, key), sites in sorted(offenders.items())]
    assert not offenders, (
        f"{len(offenders)} (namespace, key) reads would show another page's text, or the bare key:\n"
        + "\n".join(lines)
        + "\nSeed the key in the namespace's own seed (en = the call-site fallback), or read a shared word as "
        "`ui.common.<key>`."
    )


def test_a_scoped_read_without_fallback_is_seeded_in_its_own_namespace():
    seeds = _seed_keys_by_category()
    unseeded = defaultdict(list)
    for file, line, namespace, key, fallback in _calls():
        if fallback or namespace == "common" or key in _seeded(namespace, seeds):
            continue
        if (namespace, key) not in UNSEEDED_NO_FALLBACK_ALLOWLIST:
            unseeded[(namespace, key)].append(f"{file}:{line}")
    lines = [f"  {ns}:{key} at {', '.join(sites)}" for (ns, key), sites in sorted(unseeded.items())]
    assert not unseeded, (
        "These reads have no fallback and no row in their own namespace, so the admin sees the raw key:\n"
        + "\n".join(lines)
        + "\nSeed them in the namespace's seed, or pass the English fallback at the call site."
    )


def test_the_unseeded_allowlist_is_not_stale():
    seeds = _seed_keys_by_category()
    still_read = {(namespace, key) for _, _, namespace, key, fallback in _calls() if not fallback}
    stale = sorted(
        (namespace, key)
        for namespace, key in UNSEEDED_NO_FALLBACK_ALLOWLIST
        if (namespace, key) not in still_read or key in _seeded(namespace, seeds)
    )
    assert not stale, f"no longer read without a fallback, or now seeded — drop from the allowlist: {stale}"


def test_the_binding_reads_t_wherever_it_sits():
    assert _BINDING.search("const { i18n, t } = useTranslation(['staff'])").group(1) == "['staff']"
    assert _BINDING.search("const { t } = useTranslation('orders')").group(1) == "'orders'"
