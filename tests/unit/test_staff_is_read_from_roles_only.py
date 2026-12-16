"""Staff is a role, read from roles only (spec §5.1 rule 2, §7 Phase 1, D13).

`StaffService.is_staff(user)`, and in SQL `StaffService.staff_member_clause()` / `non_staff_clause()`, are the only
way to ask "is this person staff"; clients render the published `is_staff`. Nothing in the app, the bots or the
admin UI reads the stored `users.user_type` for it: not the retired `User.is_staff_user` / `is_staff_user_type`,
not `UserType.STAFF`, not a `'staff'` literal, not the `user_type IN (individual, entity)` whitelist.

The stored value 'staff' survives on legacy rows until the column goes (Phase 6/7). The few lines that still name
it answer "is this REQUEST, or this row's STORED type, the retired value", never "is this person staff". They are
listed in ALLOWED as exact (path, stripped line) pairs with a count, never by line number.

`tests/` is not scanned (tests build legacy staff-typed rows on purpose). `scripts/` and the Jinja templates are
scanned only for the retired names `is_staff_user` / `is_staff_user_type`. Each failure names ``file:line``.

This guard is a tripwire against the KNOWN spellings, not a proof. Aliased enums (`T = UserType; T.STAFF`),
a literal held in a variable, and comparisons split over several lines are out of its reach. The JS `case 'staff'`
check is a same-file heuristic: it fires on any `case 'staff':` in a file that also has a `switch` on
`user_type` / `userType`, whether or not that case belongs to that switch.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

PY_ROOTS = ("business_app", "shared", "telegram_bot", "staff_bot")
PY_SKIP = ("business_app/migrations/",)
JS_ROOT = "admin_ui/src"
JS_SUFFIXES = {".js", ".jsx", ".ts", ".tsx"}
TEMPLATE_ROOT = "business_app/templates"
TEMPLATE_SUFFIXES = {".html", ".htm", ".jinja", ".jinja2", ".j2", ".txt", ".xml"}
SCRIPTS_ROOT = "scripts"

PY = re.compile(
    r"\bis_staff_user(?:_type)?\b"                            # the retired type-first rule, any mention
    r"|UserType\.STAFF\b"                                     # the enum member (and .value)
    r"|UserType\(\s*['\"]staff['\"]\s*\)"                     # the enum built from the literal
    r"|user_type\)?\s*(?:==|!=|<>|=)\s*['\"]staff['\"]"       # Python or SQL literal compare / write
    r"|['\"]staff['\"]::user_type"                            # PG cast
    r"|user_type\.in_\(\s*[\[(]\s*UserType\.(?:INDIVIDUAL|ENTITY)(?:\.value)?\s*,"
    r"\s*UserType\.(?:INDIVIDUAL|ENTITY)(?:\.value)?\s*,?\s*[\])]\s*\)"   # the "not staff" whitelist
    r"|user_type['\"]?(?:\s*,[^()]*)?\)?\s+(?:not\s+)?in\s+[(\[{][^)\]}]*['\"]staff['\"]"      # membership test: in / not in (..), [..], {..}
    r"|user_type\.(?:in_|notin_)\(\s*[(\[][^)\]]*['\"]staff['\"]"                  # SQLAlchemy user_type.in_([...'staff'...]) / .notin_
    r"|(?i:user_type\s+(?:NOT\s+)?IN\s*\([^)]*['\"]staff['\"])"             # SQL user_type IN ('staff', ...)
)
JS = re.compile(
    r"(?:user_type|userType)\s*(?:===?|!==?)\s*['\"]staff['\"]"
    r"|\[[^\]]*['\"]staff['\"][^\]]*\]\.includes\(\s*[\w.?]*(?:user_type|userType)\s*\)"
)
# `case 'staff':` only counts inside a file that switches on the type (same-file heuristic, see the docstring).
JS_SWITCH_ON_TYPE = re.compile(r"switch\s*\([^)]*(?:user_type|userType)[^)]*\)")
JS_CASE_STAFF = re.compile(r"\bcase\s+['\"]staff['\"]\s*:")
# The retired reader's names, hunted where the main patterns do not look: Jinja templates and scripts.
RETIRED_NAME = re.compile(r"\bis_staff_user(?:_type)?\b")

# (path, stripped line) -> how many times that exact line may appear in that file.
ALLOWED = {
    # The admin create fence and the update fence (Task 8, O8) check a REQUESTED 'staff' (input checks): nobody may
    # ask for it, except a legacy stored-'staff' row resending its locked value. Go with the field (Phase 6).
    ("business_app/services/auth_service.py", "if user_type.strip().lower() == UserType.STAFF.value:"): 2,
    # VALID_USER_TYPE_VALUES: the column still holds 'staff' on legacy rows (Phase 6/7).
    ("business_app/utils/user_types.py", "UserType.STAFF.value,"): 1,
    # normalize_user_type's fallback for a NULL or invalid stored value (Phase 6).
    ("business_app/utils/user_types.py", "return UserType.STAFF.value"): 1,
    # has_legacy_staff_type (Task 8): "is this row's stored type the retired value". Goes with the column.
    ("business_app/utils/user_types.py",
     'return _normalize_enum_or_string(getattr(user, "user_type", None)) == UserType.STAFF.value'): 1,
    # The Users page locks the type Select on a legacy stored-'staff' row (Task 8); the Staff tag reads is_staff.
    ("admin_ui/src/pages/Users.js", "const isLegacyStaffType = editingUser?.user_type === 'staff';"): 1,
}


def staff_type_reads(source: str, path: str, pattern: re.Pattern) -> list[tuple[str, int, str]]:
    """(path, line number, stripped line) of every line the pattern finds."""
    return [(path, n, line.strip()) for n, line in enumerate(source.splitlines(), 1) if pattern.search(line)]


def js_switch_staff_cases(source: str, path: str) -> list[tuple[str, int, str]]:
    """`case 'staff':` lines, but only in a file that has a `switch` on user_type / userType."""
    if not JS_SWITCH_ON_TYPE.search(source):
        return []
    return staff_type_reads(source, path, JS_CASE_STAFF)


def _sources():
    for root in PY_ROOTS:
        for p in sorted((REPO / root).rglob("*.py")):
            rel = p.relative_to(REPO).as_posix()
            if not rel.startswith(PY_SKIP):
                yield rel, p.read_text(encoding="utf-8"), PY
    for p in sorted((REPO / JS_ROOT).rglob("*")):
        rel = p.relative_to(REPO).as_posix()
        if (
            p.suffix in JS_SUFFIXES
            and "__tests__" not in p.parts
            and ".test." not in p.name
            and ".spec." not in p.name
        ):
            yield rel, p.read_text(encoding="utf-8"), JS
    for p in sorted((REPO / TEMPLATE_ROOT).rglob("*")):
        if p.is_file() and p.suffix in TEMPLATE_SUFFIXES:
            yield p.relative_to(REPO).as_posix(), p.read_text(encoding="utf-8"), RETIRED_NAME
    for p in sorted((REPO / SCRIPTS_ROOT).rglob("*")):
        if p.is_file() and p.suffix in {".py", ".sh", ".sql"}:
            yield p.relative_to(REPO).as_posix(), p.read_text(encoding="utf-8"), RETIRED_NAME


def _all_reads() -> list[tuple[str, int, str]]:
    reads = [hit for path, source, pattern in _sources() for hit in staff_type_reads(source, path, pattern)]
    for path, source, pattern in _sources():
        if pattern is JS:
            reads += js_switch_staff_cases(source, path)
    return reads


def test_the_detector_finds_every_form_and_nothing_else():
    py = (
        "if user.is_staff_user:\n"                                                   # 1
        "getattr(user, 'is_staff_user', False)\n"                                    # 2
        "from business_app.utils.user_types import is_staff_user_type\n"             # 3
        "q.filter(User.user_type != UserType.STAFF)\n"                               # 4
        "user.user_type = UserType.STAFF.value\n"                                    # 5
        "UserType('staff')\n"                                                        # 6
        "if u.user_type == 'staff':\n"                                               # 7
        "if getattr(u.user_type, 'value', u.user_type) != \"staff\":\n"              # 8
        "text(\"SELECT id FROM users WHERE user_type <> 'staff'\")\n"                # 9
        "text(\"SELECT id FROM users WHERE 'staff'::user_type = u.user_type\")\n"    # 10
        "User.user_type.in_([UserType.INDIVIDUAL, UserType.ENTITY])\n"               # 11
        "User.user_type.in_((UserType.ENTITY.value, UserType.INDIVIDUAL.value))\n"   # 12
        "if u.user_type in ('staff', 'admin'):\n"                                    # 13
        "if user_type not in ['staff']:\n"                                           # 14
        "if getattr(u, 'user_type', None) in {'individual', 'staff'}:\n"             # 15
        "q.filter(User.user_type.in_(['individual', 'staff']))\n"                    # 16
        "q.filter(User.user_type.notin_(('staff',)))\n"                              # 17
        "text(\"SELECT id FROM users WHERE user_type IN ('staff', 'entity')\")\n"    # 18
        "text(\"SELECT id FROM users WHERE user_type not in ('staff')\")\n"          # 19
        # near misses from here on
        "UserType.STAFFING\n"
        "StaffService.is_staff(user) and staff_member_clause()\n"
        "UI_STAFF_NAMESPACE = 'staff'\n"
        "return 'staff'\n"
        "'by': 'staff' if by_staff else 'customer'\n"
        "price_changed_response(e, quote, envelope='staff')\n"
        "u.user_type == UserType.ENTITY.value and user_type == 'staffing'\n"
        "t('ui.users.user_type_staff')\n"
        "STAFF = 'staff'\n"
        "user.is_staff_member\n"
        "if u.user_type in ('individual', 'entity'):\n"
        "User.user_type.in_(['individual', 'entity'])\n"
        "Translation.category.in_(['staff', 'ui_staff'])\n"
        "if role in ('staff', 'admin'):\n"
        "text(\"SELECT id FROM users WHERE role IN ('staff')\")\n"
    )
    assert [n for _p, n, _t in staff_type_reads(py, "x.py", PY)] == list(range(1, 20))

    js = (
        "if (userType === 'staff') {\n"                                       # 1
        "const locked = editingUser?.user_type === 'staff';\n"                # 2
        "return record.user_type !== \"staff\";\n"                            # 3
        "if (user.user_type == 'staff') {}\n"                                 # 4
        "if (['staff', 'admin'].includes(user_type)) {}\n"                   # 5
        "return ['admin', \"staff\"].includes(record.userType);\n"             # 6
        # near misses
        "['staff', 'admin'].includes(role)\n"
        "['individual', 'entity'].includes(userType)\n"
        "const { t } = useTranslation(['staff', 'common']);\n"
        "[{ value: 'staff', labelKey: 'ui.users.user_type_staff' }]\n"
        "record.is_staff ? <Tag /> : null\n"
        "t('staff:van_stock.title')\n"
    )
    assert [n for _p, n, _t in staff_type_reads(js, "x.js", JS)] == [1, 2, 3, 4, 5, 6]

    switch = (
        "switch (record.user_type) {\n"
        "  case 'staff':\n"                    # 2
        "    return 1;\n"
        "  case \"entity\":\n"
        "    return 2;\n"
        "}\n"
    )
    assert [n for _p, n, _t in js_switch_staff_cases(switch, "x.js")] == [2]
    other_switch = "switch (record.kind) {\n  case 'staff':\n    return 1;\n}\n"
    assert js_switch_staff_cases(other_switch, "x.js") == []

    retired = "{% if user.is_staff_user %}\nuser.is_staff_user_type\nuser.is_staff\nis_staff_users\n"
    assert [n for _p, n, _t in staff_type_reads(retired, "x.html", RETIRED_NAME)] == [1, 2]


def test_nothing_reads_the_stored_type_for_staff_ness():
    for root in (*PY_ROOTS, JS_ROOT):
        assert (REPO / root).is_dir(), f"{root} is gone, so the guard would scan nothing there"
    reads = _all_reads()
    seen = Counter((path, text) for path, _n, text in reads)
    offenders = [f"{path}:{n}: {text}" for path, n, text in reads if seen[(path, text)] > ALLOWED.get((path, text), 0)]
    assert offenders == [], (
        "Staff is a role: ask StaffService.is_staff(user), or staff_member_clause() / non_staff_clause() in SQL, and "
        "render the published is_staff in clients. Never read users.user_type for it: " + ", ".join(offenders)
    )


def test_every_allowed_line_still_exists():
    seen = Counter((path, text) for path, _n, text in _all_reads())
    stale = [
        f"{path}: {text!r} (allowed {count}, found {seen[(path, text)]})"
        for (path, text), count in sorted(ALLOWED.items())
        if seen[(path, text)] < count
    ]
    assert stale == [], "ALLOWED names lines the code no longer has; delete or correct them: " + ", ".join(stale)
