"""The delivery-time windows, change-message, weekly-fit and accuracy-page settings on the admin Settings page reach the
code that uses them (spec 2026-12-13, group `delivery`, chunk 2).

Each case saves through `PATCH /api/v1/admin/settings` with an admin token, the way the page does, then drives the real
consumer: the accuracy page's route (`GET /api/v1/admin/eta/accuracy`, its go-live gate, its default range and the
change messages the rule would send), the Monday fit task (`fit_eta_model`), and the windows a stop is promised. A
deploy with no saved rows keeps today's values (the GET row's default is the config's own).
"""

from datetime import timedelta

import pytest

from business_app.api import admin_eta
from business_app.models.app_setting import AppSetting
from business_app.models.eta_model_fit import EtaModelFit
from business_app.services.eta_plan.params import EtaParams
from business_app.services.eta_plan.windows import bucket_key, by_only, display_window, lo_hi
from business_app.tasks import delivery_eta_tasks
from business_app.utils.local_windows import local_instant_at_minutes, work_day_bounds
from business_app.utils.timezone_utils import ensure_utc
from shared import business_config
from shared.settings import REGISTRY
from tests.integration.eta_plan_builders import REPORT_DAY as DAY
from tests.integration.eta_plan_builders import REPORT_NOW
from tests.integration.eta_plan_builders import make_driver
from tests.integration.eta_plan_builders import report_day_at as at
from tests.integration.test_admin_eta_accuracy import delivered, placed, promised
from tests.unit.test_eta_plan_calibration import MONDAY
from tests.unit.test_eta_plan_calibration import NOW as FIT_NOW
from tests.unit.test_eta_plan_calibration import SEEDS, alternating, plan_day, worked

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
REPORT = "/api/v1/admin/eta/accuracy"

TODAY = DAY + timedelta(days=1)
ONE_DAY = {"start_date": DAY.isoformat(), "end_date": DAY.isoformat()}

CHUNK = (
    "ETA_CHANGE_LATER_MINUTES", "ETA_CHANGE_EARLIER_MINUTES", "ETA_CHANGE_MIN_GAP_MINUTES", "ETA_CHANGE_MAX_PER_ORDER",
    "ETA_QUIET_START_MINUTES", "ETA_QUIET_END_MINUTES", "ETA_FIT_WINDOW_DAYS", "ETA_FIT_MIN_LEGS_PER_BIN",
    "ETA_FIT_MIN_DEPOT_PAIRS", "ETA_FIT_MAX_KMH", "ETA_FIT_MIN_PICKUP_TO_DELIVERED_MINUTES", "ETA_GATE_KEPT_SHARE",
    "ETA_REPORT_DEFAULT_DAYS", "ETA_WINDOW_MIN_PROMISES", "ETA_WINDOW_ROUND_MINUTES", "ETA_WINDOW_BY_ONLY_HOURS",
)


@pytest.fixture(autouse=True)
def report_clock(monkeypatch):
    """The accuracy route reads the clock once; it reads `REPORT_NOW` (15:00 in Tashkent, the day after `DAY`)."""
    monkeypatch.setattr(admin_eta, "get_utc_now", lambda: REPORT_NOW)


def _client(app):
    return app.test_client(use_cookies=False)


def _saved(app, headers, changes):
    response = _client(app).patch(SETTINGS, json={"changes": changes}, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)


def _reset(app, headers, *keys):
    response = _client(app).post(RESET, json={"keys": list(keys)}, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)


def _report(app, headers, **params):
    response = _client(app).get(REPORT, query_string=params, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def test_with_no_saved_rows_every_setting_keeps_today_s_value(app, db, admin_claim_headers):
    response = _client(app).get(SETTINGS, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    rows = {row["key"]: row for row in response.get_json()["data"]["settings"]}

    for key in CHUNK:
        shipped = getattr(business_config, key)
        row = rows[key]
        assert row["group"] == "delivery" and REGISTRY[key].apply == "live", key
        assert (row["default_value"], row["effective_value"], row["override_value"]) == (shipped, shipped, None), key
        assert app.config[key] == shipped, key


def test_the_saved_target_and_range_are_the_accuracy_page_s(app, db, admin_claim_headers):
    driver = make_driver(db)
    kept, missed = placed(db, driver), placed(db, driver)
    promised(db, kept, at(9), at(10), at(12))
    delivered(db, kept, at(11))
    promised(db, missed, at(9), at(10), at(12))  # never delivered: a miss

    gate = _report(app, admin_claim_headers, **ONE_DAY)["gate"]
    assert (gate["kept_share"], gate["target"], gate["passes"]) == (0.5, 0.90, False)
    no_range = _report(app, admin_claim_headers)
    assert (no_range["start_date"], no_range["end_date"]) == ("2026-10-22", "2026-11-04")  # 14 days

    _saved(app, admin_claim_headers, {"ETA_GATE_KEPT_SHARE": 0.5, "ETA_REPORT_DEFAULT_DAYS": 7})
    gate = _report(app, admin_claim_headers, **ONE_DAY)["gate"]
    assert (gate["target"], gate["passes"]) == (0.5, True)
    no_range = _report(app, admin_claim_headers)
    assert (no_range["start_date"], no_range["end_date"]) == ("2026-10-29", "2026-11-04")  # 7 days

    _reset(app, admin_claim_headers, "ETA_GATE_KEPT_SHARE", "ETA_REPORT_DEFAULT_DAYS")
    assert _report(app, admin_claim_headers, **ONE_DAY)["gate"]["passes"] is False


def test_the_saved_change_rule_and_quiet_hours_decide_which_messages_are_counted(app, db, admin_claim_headers):
    """One order's window end moves 45 minutes later at 10:00; another's moves an hour later at 23:00, inside the quiet
    hours, and it is delivered at 07:30 before they end."""
    driver = make_driver(db)
    daytime = placed(db, driver)
    promised(db, daytime, at(9), at(12), at(14))
    promised(db, daytime, at(10), at(12, 45), at(14, 45))
    delivered(db, daytime, at(13))
    overnight = placed(db, driver)
    promised(db, overnight, at(9), at(10, day=TODAY), at(12, day=TODAY))
    promised(db, overnight, at(23), at(11, day=TODAY), at(13, day=TODAY))
    delivered(db, overnight, at(7, 30, day=TODAY))

    def none_share():
        figures = _report(app, admin_claim_headers, **ONE_DAY)["change_messages"]
        assert figures["n"] == 2
        return figures["none_share"]

    assert none_share() == 0.5  # the daytime move is worth a message; the overnight one is held and never sent

    _saved(app, admin_claim_headers, {"ETA_CHANGE_LATER_MINUTES": 60})
    assert none_share() == 1.0  # 45 minutes is no longer worth one; 60 is, but the quiet hours still hold it

    _saved(app, admin_claim_headers, {"ETA_QUIET_START_MINUTES": 23 * 60 + 30})
    assert none_share() == 0.5  # quiet from 23:30: the 23:00 move goes out

    _saved(app, admin_claim_headers, {"ETA_CHANGE_MAX_PER_ORDER": 0})
    assert none_share() == 1.0

    _reset(app, admin_claim_headers, "ETA_CHANGE_LATER_MINUTES", "ETA_QUIET_START_MINUTES", "ETA_CHANGE_MAX_PER_ORDER")
    assert none_share() == 0.5


def test_the_monday_fit_reads_the_saved_days_and_bin_minimum(app, db, admin_claim_headers, monkeypatch):
    monkeypatch.setattr(delivery_eta_tasks, "get_utc_now", lambda: FIT_NOW)
    driver = make_driver(db)
    # 30 stops alternating 1 and 3 km: 29 legs in the 1-3 km band, one short of the shipped minimum of 30.
    worked(db, driver, plan_day(2), alternating(1.0, 3.0, 30, first=660, every=25))

    _saved(app, admin_claim_headers, {"ETA_SHADOW_ENGINE_ENABLED": True, "ETA_FIT_MIN_LEGS_PER_BIN": 29})
    summary = delivery_eta_tasks.fit_eta_model()

    fit = EtaModelFit.query.one()
    assert summary["fit_id"] == fit.id
    assert ensure_utc(fit.data_from) == ensure_utc(work_day_bounds(MONDAY - timedelta(days=28))[0])  # 28 days
    assert "bin:2" not in summary["kept_previous"]  # the band with 29 legs is relearned
    assert "bin:3" in summary["kept_previous"]


def test_a_shorter_saved_fit_window_leaves_older_days_out(app, db, admin_claim_headers, monkeypatch):
    monkeypatch.setattr(delivery_eta_tasks, "get_utc_now", lambda: FIT_NOW)
    driver = make_driver(db)
    worked(db, driver, plan_day(2), alternating(1.0, 3.0, 30, first=660, every=25))  # 26 days before the fit

    _saved(app, admin_claim_headers, {"ETA_SHADOW_ENGINE_ENABLED": True, "ETA_FIT_WINDOW_DAYS": 7})
    delivery_eta_tasks.fit_eta_model()

    fit = EtaModelFit.query.one()
    assert ensure_utc(fit.data_from) == ensure_utc(work_day_bounds(MONDAY - timedelta(days=7))[0])
    assert fit.rows_used["cycle"] == 0
    assert fit.params["cycle_points"] == [list(point) for point in SEEDS]


def test_the_saved_window_settings_shape_the_promised_window(app, db, admin_claim_headers):
    expected = local_instant_at_minutes(DAY, 14 * 60 + 7)
    now = local_instant_at_minutes(DAY, 9 * 60)
    assert display_window(expected, -10, 20, now) == (at(13, 30), at(14, 30))
    four_and_a_half = (at(10), at(14, 30))
    assert by_only(*four_and_a_half) is True
    params = EtaParams(
        cycle_points=SEEDS,
        depot_line=business_config.ETA_DEPOT_LEG_SEED,
        window_buckets={bucket_key(0, True): {"lo": -5, "hi": 25, "n": 20}},
        source="fit:1",
    )
    assert lo_hi(params, 0, True)[2] is True  # 20 promises: under 30, so the seed stands

    _saved(
        app,
        admin_claim_headers,
        {"ETA_WINDOW_ROUND_MINUTES": 15, "ETA_WINDOW_BY_ONLY_HOURS": 5, "ETA_WINDOW_MIN_PROMISES": 20},
    )

    assert display_window(expected, -10, 20, now) == (at(13, 45), at(14, 30))
    assert by_only(*four_and_a_half) is False
    assert lo_hi(params, 0, True) == (-5, 25, False)


@pytest.mark.parametrize(
    "changes",
    [
        {"ETA_GATE_KEPT_SHARE": 1.5},
        {"ETA_REPORT_DEFAULT_DAYS": 91},
        {"ETA_QUIET_START_MINUTES": 1440},
        {"ETA_WINDOW_ROUND_MINUTES": 0},
        {"ETA_FIT_WINDOW_DAYS": 6},
    ],
)
def test_out_of_range_values_are_refused(app, db, admin_claim_headers, changes):
    response = _client(app).patch(SETTINGS, json={"changes": changes}, headers=admin_claim_headers)
    assert response.status_code == 400, response.get_data(as_text=True)
    assert set(response.get_json()["data"]["errors"]) == set(changes)
    assert AppSetting.query.count() == 0
