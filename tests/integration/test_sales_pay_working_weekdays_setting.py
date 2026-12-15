"""Setting `WORKING_WEEKDAYS` (group sales_staff, section sales_pay): the sales agents' working week.

It was the constant `WORKING_WEEKDAYS = frozenset(range(7))` in business_app/services/sales/work_calendar.py, read
only by `is_working_weekday`. Saved here through the real `PATCH /api/v1/admin/settings` with an admin token and read
back through the Pay tab's routes (A2 `GET /periods/<month>`, A7 `PUT /periods/<month>/holidays`, A8
`GET /periods/<month>/agents/<id>`, A3 close, A4 recalculate = "Sync now", A5 approve), the way
tests/integration/test_sales_pay_seven_day_week_api.py drives them with a patched week.

October 2026: the 1st is a Thursday; the Sundays are the 4th, 11th, 18th and 25th, so Monday to Saturday leaves 27
working days. Base 3,000,000, employed since 1 June, pay started for October.
"""

import pytest

from business_app.models.app_setting import AppSetting
from shared.settings import REGISTRY, get_setting
from tests.integration.sales_pay_builders import local_at, move_clock, pay_route, pay_world
from tests.integration.test_admin_settings_api import _patch, admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

MONDAY_TO_SATURDAY = [0, 1, 2, 3, 4, 5]


def _october(db, client, monkeypatch, admin_user, headers, agent, *, at):
    world = pay_world(db, client, monkeypatch, admin_user, headers, agent, employment_start="2026-06-01")
    move_clock(world, at)
    return world


def _base(statement):
    return (
        statement["inputs"]["working_days"],
        statement["inputs"]["worked_days"],
        statement["summary"]["base_amount"],
    )


def _calendar_day(detail, day):
    return next(row for row in detail["calendar"]["days"] if row["date"] == day)


def test_with_no_override_every_day_of_the_week_works(app):
    definition = REGISTRY["WORKING_WEEKDAYS"]
    assert (definition.group, definition.section, definition.type) == ("sales_staff", "sales_pay", "int_list")
    assert definition.default() == [0, 1, 2, 3, 4, 5, 6] == get_setting("WORKING_WEEKDAYS")
    assert definition.warning


def test_a_saved_six_day_week_narrows_the_open_month_on_every_pay_route(
    app, db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user, admin  # noqa: F811
):
    """Before the save A2 publishes 31 working days; after it 27, Sunday the 18th no longer a working day. A7 on
    that Sunday is refused `not_working_day` and writes nothing, and A8's base is 3,000,000 x 27 / 27."""
    world = _october(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user, at=local_at(2026, 10, 15))
    agent = sales_agent_user.id
    before = pay_route(world, "GET", "/periods/2026-10")

    saved = _patch(app, admin, {"WORKING_WEEKDAYS": MONDAY_TO_SATURDAY})
    assert saved.status_code == 200, saved.get_data(as_text=True)

    month = pay_route(world, "GET", "/periods/2026-10")
    holiday = pay_route(world, "PUT", "/periods/2026-10/holidays", {"days": [{"date": "2026-10-18"}]}, status=400)
    statement = pay_route(world, "GET", f"/periods/2026-10/agents/{agent}")

    assert before["calendar"]["working_days"] == 31
    assert month["calendar"]["working_days"] == 27
    assert _calendar_day(month, "2026-10-18")["is_working_day"] is False
    assert _calendar_day(month, "2026-10-17")["is_working_day"] is True
    assert (holiday["error_code"], holiday["details"]["reason"]) == ("SALES_PAY_DATE_INVALID", "not_working_day")
    assert pay_route(world, "GET", "/periods/2026-10")["holidays"] == []
    assert _base(statement) == (27, 27, 3000000.0)


@pytest.mark.parametrize(
    "value",
    [[], [0, 0, 1], [7], [-1, 2]],
    ids=["no-day", "a-day-twice", "past-sunday", "before-monday"],
)
def test_a_week_with_no_day_a_repeat_or_a_number_outside_0_to_6_is_refused(app, db, admin, value):  # noqa: F811
    response = _patch(app, admin, {"WORKING_WEEKDAYS": value})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert AppSetting.query.filter_by(key="WORKING_WEEKDAYS").count() == 0
    assert get_setting("WORKING_WEEKDAYS") == [0, 1, 2, 3, 4, 5, 6]


def test_a_frozen_statement_keeps_its_calendar_until_it_is_re_frozen_and_approved_ones_for_good(
    app, db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user, admin  # noqa: F811
):
    """The setting's warning, checked: October closed under the seven-day week freezes 31 / 31. Saving Monday to
    Saturday leaves the closed statement at 31 / 31 until "Sync now" re-freezes it at 27 / 27. Once approved,
    putting the seven-day week back leaves it at 27 / 27."""
    world = _october(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user, at=local_at(2026, 11, 2))
    statement_path = f"/periods/2026-10/agents/{sales_agent_user.id}"
    pay_route(world, "POST", "/periods/2026-10/close")
    closed = pay_route(world, "GET", statement_path)

    assert _patch(app, admin, {"WORKING_WEEKDAYS": MONDAY_TO_SATURDAY}).status_code == 200
    after_save = pay_route(world, "GET", statement_path)
    pay_route(world, "POST", "/periods/2026-10/recalculate")
    re_frozen = pay_route(world, "GET", statement_path)

    pay_route(world, "POST", "/periods/2026-10/approve")
    assert _patch(app, admin, {"WORKING_WEEKDAYS": [0, 1, 2, 3, 4, 5, 6]}).status_code == 200
    approved = pay_route(world, "GET", statement_path)

    assert (closed["status"], closed["is_estimate"]) == ("closed", False)
    assert _base(closed) == (31, 31, 3000000.0)
    assert _base(after_save) == (31, 31, 3000000.0)
    assert (_base(re_frozen), re_frozen["revision"]) == ((27, 27, 3000000.0), closed["revision"] + 1)
    assert (approved["status"], _base(approved)) == ("approved", (27, 27, 3000000.0))
