"""No client reads the published address kind yet (plan 2026-12-21 Task 8, spec 2026-12-15 §7 Phase 2: "nothing
reads it yet"). In Phase 2 the value is wrong for legacy grocery UNITS contracts (D9: dev contract 5 publishes
`workplace`) and `business_name` is null until the backfill. Phase 4 adds the readers, together with the switch, and
deletes this test in the same change."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLIENT_SOURCES = ("admin_ui/src", "telegram_bot", "staff_bot", "business_app/static", "business_app/templates")
SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".py", ".html"}
PHASE_4_KEYS = ("commercial_kind", "business_name")


def test_no_client_source_reads_the_address_kind_before_phase_4():
    readers = sorted(
        f"{path.relative_to(ROOT)}: {key}"
        for folder in CLIENT_SOURCES
        for path in (ROOT / folder).rglob("*")
        if path.is_file() and path.suffix in SUFFIXES
        for key in PHASE_4_KEYS
        if key in path.read_text(encoding="utf-8", errors="ignore")
    )

    assert readers == []
    assert all((ROOT / folder).is_dir() for folder in CLIENT_SOURCES)  # a moved folder must not pass vacuously
