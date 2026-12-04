"""The van-stock code reads one clock: `timezone_utils.get_utc_now()`, looked up at call time.

A second clock (`datetime.now()`, `local_now()`, the DB's `now()`) would make a count, a load and a charge
deadline disagree about what day it is. Files that do not exist yet are skipped; the list is the contract.
"""

import re
from glob import glob
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VAN_STOCK_FILES = [
    "business_app/models/vehicle.py",
    "business_app/models/van_stock.py",
    "business_app/services/van_stock_service.py",
    "business_app/services/vehicle_service.py",
    "business_app/api/admin_van_stock.py",
    "business_app/tasks/van_stock_tasks.py",
    *sorted(str(Path(p).relative_to(ROOT)) for p in glob(str(ROOT / "business_app/services/van_stock/*.py"))),
]
BANNED = (
    r"datetime\.now\(",
    r"datetime\.utcnow\(",
    r"\blocal_now\(",
    r"\blocal_date\(\)",
    r"func\.now\(",
    r"text\([\"']now\(\)[\"']\)",
    r"from business_app\.utils\.timezone_utils import[^\n]*\bget_utc_now\b",
)


def _offences(text):
    return [pattern for pattern in BANNED if re.search(pattern, text)]


def test_van_stock_code_reads_only_the_one_clock():
    existing = [ROOT / name for name in VAN_STOCK_FILES if (ROOT / name).exists()]
    assert existing, "the guard must watch at least the two models"
    offences = {str(path.relative_to(ROOT)): _offences(path.read_text()) for path in existing}
    assert {name: found for name, found in offences.items() if found} == {}


def test_the_guard_bites():
    samples = {
        BANNED[0]: "x = datetime.now(UTC)",
        BANNED[1]: "x = datetime.utcnow()",
        BANNED[2]: "x = local_now()",
        BANNED[3]: "x = local_date()",
        BANNED[4]: "default=func.now()",
        BANNED[5]: 'default=text("now()")',
        BANNED[6]: "from business_app.utils.timezone_utils import local_date, get_utc_now",
    }
    for pattern, text in samples.items():
        assert pattern in _offences(text), pattern
    assert _offences("x = timezone_utils.get_utc_now()") == []


def test_the_handover_clock_reads_like_the_one_clock():
    """`BottleTrackingService._utc_now` (the handover rule's clock) gives what `timezone_utils.get_utc_now()` gives:
    an aware datetime in UTC, the same instant (AC-38)."""
    from datetime import timezone

    from business_app.services.bottle_tracking_service import BottleTrackingService
    from business_app.utils import timezone_utils

    before = timezone_utils.get_utc_now()
    value = BottleTrackingService._utc_now()
    after = timezone_utils.get_utc_now()
    assert type(value) is type(before)
    assert value.tzinfo is timezone.utc and value.tzinfo is before.tzinfo
    assert before <= value <= after


def test_the_handover_clock_is_the_one_clock(monkeypatch):
    """It reads `timezone_utils.get_utc_now` at call time, so pinning the one clock pins the handover rule too."""
    from datetime import datetime, timezone

    from business_app.services.bottle_tracking_service import BottleTrackingService
    from business_app.utils import timezone_utils

    pinned = datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(timezone_utils, "get_utc_now", lambda: pinned)
    assert BottleTrackingService._utc_now() is pinned
