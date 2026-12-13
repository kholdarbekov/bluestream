"""Read-only: the honest-ETA shadow engine's accuracy report (the Phase 3 gate) as JSON, for three ranges.

Run on the prod server:

    docker compose exec -T business_app python - < scripts/eta_phase3_gate_report.py > eta_gate.json

It builds the same report the admin "ETA accuracy" page shows (`EtaAccuracyReport.build`), inside a read-only
transaction that is rolled back, and prints only the report: shares, medians and counts, no names, phones or addresses.
Ranges (plan days, 05:00 to 05:00 local): the last 14 days (the gate's window), the last 28 days, and everything since
the first weekly fit (2026-11-16).
"""

import json
import sys
from datetime import date, timedelta

_stdout = sys.stdout
sys.stdout = sys.stderr  # app start-up prints; only the report goes to the real stdout
from business_app import create_app, db  # noqa: E402

app = create_app()

with app.app_context():
    db.session.execute(db.text("SET TRANSACTION READ ONLY"))
    from business_app.services.eta_plan.report import EtaAccuracyReport
    from business_app.utils.local_windows import local_date
    from business_app.utils.timezone_utils import get_utc_now

    now = get_utc_now()
    today = local_date(now)
    ranges = {
        "last_14_days": (today - timedelta(days=13), today),
        "last_28_days": (today - timedelta(days=27), today),
        "since_first_fit": (date(2026, 11, 16), today),
    }
    out = {"generated_at": now.isoformat()}
    for name, (start, end) in ranges.items():
        out[name] = EtaAccuracyReport.build(start_date=start, end_date=end, now=now)
    db.session.rollback()

sys.stdout = _stdout
print(json.dumps(out, indent=2, default=str))
