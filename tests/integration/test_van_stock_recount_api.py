"""The driver's answer to an office count, and the recount after he disagrees (spec 2026-11-18 §6.15, §6.16).

Driven through the routes the apps call: `POST /staff/stock/counts/<id>/answer` (the staff bot's Agree / Disagree),
`GET /admin/van-stock/counts/new?recount_of_id=` (the Count screen's refusal) and `POST /admin/van-stock/counts` with
`recount_of_id` (the recount). Celery publishes are read from the `enqueued` recorder; the two Slack posts come from
`van_stock.alert_count_disputed` and `van_stock.alert_own_recount`, run here by hand against the `slack` recorder.
The clock is the one clock (`timezone_utils.get_utc_now`), pinned by `van_stock_clock`.
"""

from datetime import timedelta

import pytest

from business_app.models.van_stock import StockCase, StockCount, StockMovement
from business_app.serializers.sales_serializers import _iso
from business_app.tasks.van_stock_tasks import alert_count_disputed, alert_own_recount
from business_app.utils.timezone_utils import ensure_utc
from shared.enums import DriverBottleSessionStatus, UserRole
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (`slack`, `van_stock_clock`: fixtures)
    A_TG,
    ALERT,
    COUNTS,
    PUSH,
    ZERO,
    as_driver,
    aziz,
    blocked,
    bobur,
    pump,
    ride_along,
    van,
    van_row,
    make_van,
    count_dialog,
    office_count,
    put_on_van,
    slack,
    trip_on_van,
    van_stock_clock,
)
from tests.integration.trip_unit_builders import ADMIN_SITE
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

ANSWER = "/api/v1/staff/stock/counts/{}/answer"


def answer(client, app, driver, count, value):
    """The staff bot's Agree / Disagree tap, with the driver's own token."""
    return client.post(ANSWER.format(count.id), json={"answer": value}, headers=driver_headers(app, driver))


def recount(client, headers, van, count, counted):
    """The Count screen's Save on a disputed count: `counted` is `[(product, n)]`, plus the count it replaces."""
    return client.post(
        COUNTS,
        json={
            "vehicle_id": van.id,
            "recount_of_id": count.id,
            "lines": [{"product_id": p.id, "counted": n} for p, n in counted],
        },
        headers=headers,
    )


@pytest.fixture
def disputed(client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers):
    """A manager counted 2 pumps on a van that should hold 3; Aziz, its driver, disagreed. Returns the count."""
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    assert office_count(client, manager_claim_headers, van, [(pump, 2)]).status_code == 201
    count = StockCount.query.one()
    assert answer(client, app, aziz, count, "disagree").status_code == 200
    enqueued.clear()
    return count


# --------------------------------------------------------------------------- #
# The answer
# --------------------------------------------------------------------------- #


def test_disagree_supersedes_the_cases_and_blocks_other_counts(
    client, app, db, van_stock_clock, enqueued, slack, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    office_count(client, manager_claim_headers, van, [(pump, 2)])
    count = StockCount.query.one()
    case = StockCase.query.one()
    assert van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 2, "free": 2}]
    enqueued.clear()
    van_stock_clock.advance(hours=1)

    r = answer(client, app, aziz, count, "disagree")

    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"] == {
        "id": count.id,
        "kind": "office",
        "vehicle": {"id": van.id, "name": "Damas", "plate_number": "01A123BC"},
        "counter_name": "Malika Menejer",
        "answering_driver_name": "Aziz",
        "counted_at": _iso(van_stock_clock.value - timedelta(hours=1)),
        "answer": "disagreed",
        "can_close_answer": False,
        "answer_closed": None,
        "matched": False,
        "flagged_self": False,
        "lines": [{"product_id": pump.id, "name": "Qo'l nasosi", "expected": 3, "counted": 2, "difference": -1}],
        "cases": [{"id": case.id, "kind": "van_short", "product_id": pump.id, "quantity": 1, "status": "superseded"}],
    }
    db.session.expire_all()
    count, case = StockCount.query.one(), StockCase.query.one()
    assert (count.answer, count.recount_pending) == ("disagreed", True)
    assert ensure_utc(count.answered_at) == van_stock_clock.value
    assert (case.status, case.decision, ensure_utc(case.decided_at), case.decided_by_user_id) == (
        "superseded",
        "superseded",
        van_stock_clock.value,
        None,
    )
    # The missing unit goes back on the van, one movement out of the case.
    back = StockMovement.query.filter_by(case_id=case.id, movement_type="from_case").one()
    assert (back.quantity, back.from_place, back.to_place, back.to_vehicle_id, back.count_id) == (
        1,
        "case",
        "vehicle",
        van.id,
        count.id,
    )
    assert back.actor_user_id == aziz.id
    assert van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 3, "free": 3}]
    assert enqueued == [("van_stock.alert_count_disputed", (count.id,), {})]
    assert slack == []  # the post is the task's, after the commit

    # Another office count of the van waits for the recount, on the dialog and on the save.
    assert count_dialog(client, admin_claim_headers, van).get_json()["data"]["block_code"] == "recount_pending"
    blocked(office_count(client, admin_claim_headers, van, [(pump, 3)]), "recount_pending")
    assert StockCount.query.count() == 1


def test_the_disputed_count_alert_posts_slack(
    client, app, db, monkeypatch, van_stock_clock, enqueued, slack, aziz, pump, van, manager_claim_headers
):
    monkeypatch.setenv("FLASK_ENV", "testing")
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    office_count(client, manager_claim_headers, van, [(pump, 2)])
    count = StockCount.query.one()
    answer(client, app, aziz, count, "disagree")
    enqueued.clear()

    assert alert_count_disputed.run(count.id) is True

    assert slack == [
        (
            (
                f"⚠️ *Van stock count disputed* — #{count.id}\n"
                "Van: Damas 01A123BC | Driver: Aziz\n"
                "Counted by: Malika Menejer | Counted: 2026-11-19 12:00\n"
                "Time: 2026-11-19 12:00:00 +0500 | Env: testing\n"
                f"Action: {ADMIN_SITE}/delivery/van-stock?count={count.id}",
            ),
            {},
        )
    ]
    assert enqueued == []


def test_agree_changes_nothing_but_the_answer(
    client, app, db, van_stock_clock, enqueued, slack, aziz, pump, van, manager_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    office_count(client, manager_claim_headers, van, [(pump, 2)])
    count = StockCount.query.one()
    enqueued.clear()

    r = answer(client, app, aziz, count, "agree")

    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"]["answer"] == "agreed"
    db.session.expire_all()
    count, case = StockCount.query.one(), StockCase.query.one()
    assert (count.answer, count.recount_pending) == ("agreed", False)
    assert (case.status, case.decision) == ("open", None)
    assert StockMovement.query.filter_by(movement_type="from_case").count() == 0
    assert van_row(client, manager_claim_headers, van)["lines"] == [{"product_id": pump.id, "balance": 2, "free": 2}]
    assert (enqueued, slack) == ([], [])


def test_a_second_answer_is_stale(client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    office_count(client, manager_claim_headers, van, [(pump, 2)])
    count = StockCount.query.one()
    assert answer(client, app, aziz, count, "agree").status_code == 200
    enqueued.clear()

    for second in ("disagree", "agree"):
        r = answer(client, app, aziz, count, second)
        assert r.status_code == 409, r.get_json()
        assert r.get_json()["error_code"] == "STOCK_ANSWER_STALE"

    db.session.expire_all()
    count, case = StockCount.query.one(), StockCase.query.one()
    assert (count.answer, count.recount_pending, case.status) == ("agreed", False, "open")
    assert enqueued == []


def test_only_the_answering_driver_answers(
    client, app, db, van_stock_clock, aziz, bobur, pump, van, manager_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    office_count(client, manager_claim_headers, van, [(pump, 2)])
    count = StockCount.query.one()

    r = answer(client, app, bobur, count, "disagree")

    assert r.status_code == 404, r.get_json()
    assert r.get_json()["error_code"] == "STOCK_COUNT_NOT_FOUND"
    assert (
        client.post(ANSWER.format(count.id), json={"answer": "maybe"}, headers=driver_headers(app, aziz)).status_code
        == 400
    )
    db.session.expire_all()
    assert StockCount.query.one().answer is None


def test_cases_are_decidable_once_agreed_or_24_hours_after_the_count(
    client, app, db, van_stock_clock, aziz, pump, van, manager_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    office_count(client, manager_claim_headers, van, [(pump, 2)])
    count = StockCount.query.one()

    assert count.cases_decidable is False
    van_stock_clock.advance(hours=23, minutes=59)
    assert count.cases_decidable is False
    van_stock_clock.advance(minutes=1)
    assert count.cases_decidable is True

    # An answer settles it at once, whatever the clock: agreed opens the cases, disagreed leaves none to decide.
    van_stock_clock.set_utc(ensure_utc(count.counted_at))
    assert count.cases_decidable is False
    answer(client, app, aziz, count, "agree")
    db.session.expire_all()
    assert StockCount.query.one().cases_decidable is True


def test_a_disagreed_count_has_no_decidable_cases_even_after_24_hours(client, app, db, van_stock_clock, disputed):
    van_stock_clock.advance(hours=48)

    assert StockCount.query.one().cases_decidable is False


def test_a_warehouse_count_is_decidable_right_after_submit(client, db, van_stock_clock, pump, manager_claim_headers):
    """No driver step: nobody answers a warehouse count, so its cases wait for no one."""
    assert office_count(client, manager_claim_headers, None, [(pump, 2)]).status_code == 201

    assert StockCount.query.one().cases_decidable is True


def test_a_van_with_no_accountable_driver_is_decidable_right_after_submit(
    client, db, van_stock_clock, pump, van, manager_claim_headers
):
    put_on_van(db, van, pump, 3)

    assert office_count(client, manager_claim_headers, van, [(pump, 2)]).status_code == 201

    count = StockCount.query.one()
    assert count.answering_driver_id is None
    assert count.cases_decidable is True


def test_a_disagree_on_a_recount_leaves_its_cases_decidable(
    client, app, db, van_stock_clock, enqueued, disputed, aziz, pump, van, admin_claim_headers
):
    assert recount(client, admin_claim_headers, van, disputed, [(pump, 1)]).status_code == 201
    again = StockCount.query.filter_by(kind="recount").one()
    assert answer(client, app, aziz, again, "disagree").status_code == 200

    db.session.expire_all()
    assert StockCount.query.get(again.id).cases_decidable is True


def test_a_disagree_after_a_case_was_decided_is_stale(
    client, app, db, van_stock_clock, enqueued, slack, aziz, pump, van, manager_claim_headers
):
    """Decisions arrive in Task 12: the decided case is a setup-only row here."""
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 4)
    office_count(client, manager_claim_headers, van, [(pump, 2)])
    count = StockCount.query.one()
    first = StockCase.query.one()
    first.status, first.decision = "decided", "found"
    db.session.commit()
    enqueued.clear()

    r = answer(client, app, aziz, count, "disagree")

    assert r.status_code == 409, r.get_json()
    assert r.get_json()["error_code"] == "STOCK_ANSWER_STALE"
    db.session.expire_all()
    count = StockCount.query.one()
    assert (count.answer, count.recount_pending) == (None, False)
    assert StockMovement.query.filter_by(movement_type="from_case").count() == 0
    assert (enqueued, slack) == ([], [])


def test_a_disagree_on_a_matching_count_still_waits_for_a_recount(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    office_count(client, manager_claim_headers, van, [(pump, 3)])
    count = StockCount.query.one()
    enqueued.clear()

    assert answer(client, app, aziz, count, "disagree").status_code == 200

    db.session.expire_all()
    assert StockCount.query.one().recount_pending is True
    assert enqueued == [("van_stock.alert_count_disputed", (count.id,), {})]


# --------------------------------------------------------------------------- #
# The recount
# --------------------------------------------------------------------------- #


def test_the_manager_who_counted_cannot_recount(
    client, db, van_stock_clock, enqueued, disputed, pump, van, manager_claim_headers
):
    dialog = client.get(
        COUNTS + "/new",
        query_string={"vehicle_id": van.id, "recount_of_id": disputed.id},
        headers=manager_claim_headers,
    )
    assert dialog.get_json()["data"]["block_code"] == "recount_by_counter"

    blocked(recount(client, manager_claim_headers, van, disputed, [(pump, 3)]), "recount_by_counter")

    db.session.expire_all()
    assert StockCount.query.count() == 1
    assert StockCount.query.one().recount_pending is True
    assert enqueued == []


def test_a_second_office_person_recounts(
    client, db, van_stock_clock, enqueued, disputed, aziz, pump, van, admin_user, admin_claim_headers
):
    dialog = client.get(
        COUNTS + "/new", query_string={"vehicle_id": van.id, "recount_of_id": disputed.id}, headers=admin_claim_headers
    )
    assert dialog.get_json()["data"]["block_code"] is None
    van_stock_clock.advance(hours=2)

    r = recount(client, admin_claim_headers, van, disputed, [(pump, 1)])

    assert r.status_code == 201, r.get_json()
    again = StockCount.query.filter_by(kind="recount").one()
    case = StockCase.query.filter_by(count_id=again.id).one()
    assert r.get_json()["data"] == {
        "id": again.id,
        "kind": "recount",
        "vehicle": {"id": van.id, "name": "Damas", "plate_number": "01A123BC"},
        "counter_name": "Admin User",
        "answering_driver_name": "Aziz",
        "counted_at": _iso(van_stock_clock.value),
        "answer": None,
        "can_close_answer": True,
        "answer_closed": None,
        "matched": False,
        "flagged_self": False,
        "lines": [{"product_id": pump.id, "name": "Qo'l nasosi", "expected": 3, "counted": 1, "difference": -2}],
        "cases": [{"id": case.id, "kind": "van_short", "product_id": pump.id, "quantity": 2, "status": "open"}],
    }
    # Blind and final: the case names the disputed count's driver, the recount is not flagged, the dispute is over.
    assert (again.recount_of_id, again.flagged_self, again.recount_pending, again.counter_user_id) == (
        disputed.id,
        False,
        False,
        admin_user.id,
    )
    assert again.answering_driver_id == aziz.id
    assert (case.driver_id, case.opened_by_user_id, case.flagged_self) == (aziz.id, admin_user.id, False)
    assert StockCount.query.get(disputed.id).recount_pending is False
    assert StockCase.query.filter_by(count_id=disputed.id).one().status == "superseded"
    assert enqueued == [
        (ZERO, (pump.id,), {}),
        (
            PUSH,
            (
                A_TG,
                "count_recorded",
                {
                    "count_id": again.id,
                    "kind": "recount",
                    "vehicle_name": "Damas",
                    "plate_number": "01A123BC",
                    "counter_name": "Admin User",
                    "counted_at": _iso(van_stock_clock.value),
                    "lines": [{"product_name": "Qo'l nasosi", "counted": 1, "expected_if_different": 3}],
                },
            ),
            {},
        ),
        (ALERT, (case.id,), {}),
    ]
    # The block is lifted: the next office count of the van goes through.
    assert office_count(client, admin_claim_headers, van, [(pump, 1)]).status_code == 201


def test_an_admin_recounts_his_own_count_flagged_with_one_slack(
    client, app, db, monkeypatch, van_stock_clock, enqueued, slack, aziz, pump, van, admin_user, admin_claim_headers
):
    monkeypatch.setenv("FLASK_ENV", "testing")
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    office_count(client, admin_claim_headers, van, [(pump, 2)])
    first = StockCount.query.one()
    assert answer(client, app, aziz, first, "disagree").status_code == 200
    enqueued.clear()
    van_stock_clock.advance(hours=1)
    dialog = client.get(
        COUNTS + "/new", query_string={"vehicle_id": van.id, "recount_of_id": first.id}, headers=admin_claim_headers
    )
    assert dialog.get_json()["data"]["block_code"] is None

    r = recount(client, admin_claim_headers, van, first, [(pump, 3)])

    assert r.status_code == 201, r.get_json()
    again = StockCount.query.filter_by(kind="recount").one()
    assert (again.flagged_self, again.counter_user_id, again.recount_of_id) == (True, admin_user.id, first.id)
    # The Counts tab draws the flag from the row the route answers.
    assert r.get_json()["data"]["flagged_self"] is True
    assert StockCase.query.filter_by(count_id=again.id).count() == 0  # it matched, so no case: the dispute is over
    assert StockCount.query.get(first.id).recount_pending is False
    assert [call[0] for call in enqueued] == [PUSH, "van_stock.alert_own_recount"]
    assert enqueued[1] == ("van_stock.alert_own_recount", (again.id,), {})
    assert slack == []

    assert alert_own_recount.run(again.id) is True

    assert slack == [
        (
            (
                f"🚩 *Van stock recount by the admin who counted* — #{again.id} (recount of #{first.id})\n"
                "Van: Damas 01A123BC | Driver: Aziz\n"
                "Recounted by: Admin User | Counted: 2026-11-19 13:00\n"
                "Time: 2026-11-19 13:00:00 +0500 | Env: testing\n"
                f"Action: {ADMIN_SITE}/delivery/van-stock?count={again.id}",
            ),
            {},
        )
    ]


def test_a_recount_of_a_count_nobody_disputed_is_refused(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    office_count(client, manager_claim_headers, van, [(pump, 3)])
    count = StockCount.query.one()
    enqueued.clear()

    dialog = client.get(
        COUNTS + "/new", query_string={"vehicle_id": van.id, "recount_of_id": count.id}, headers=admin_claim_headers
    )
    assert dialog.get_json()["data"]["block_code"] == "not_disputed"
    blocked(recount(client, admin_claim_headers, van, count, [(pump, 3)]), "not_disputed")
    blocked(
        client.post(
            COUNTS,
            json={"vehicle_id": van.id, "recount_of_id": 99999, "lines": [{"product_id": pump.id, "counted": 3}]},
            headers=admin_claim_headers,
        ),
        "not_disputed",
    )

    assert StockCount.query.count() == 1
    assert enqueued == []


def test_a_recount_names_the_van_of_the_disputed_count(
    client, db, van_stock_clock, enqueued, disputed, pump, admin_claim_headers
):
    other = make_van(db, "Labo", "01B456CD")

    blocked(recount(client, admin_claim_headers, other, disputed, [(pump, 0)]), "not_disputed")

    assert StockCount.query.count() == 1


@pytest.mark.parametrize("who", ["disagreeing_driver", "crew_member", "accountable_driver"])
def test_recount_by_someone_on_the_van_is_self_record(
    who,
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    aziz,
    bobur,
    pump,
    van,
    admin_user,
    manager_user,
    admin_claim_headers,
):
    """The count is the admin's, the driver Aziz disagrees; then the person who recounts is, in turn, Aziz himself
    (an office person who is also the van's former driver, now off it), a rider of the van's open trip, and the
    van's accountable driver."""
    from flask_jwt_extended import create_access_token

    session = trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    office_count(client, admin_claim_headers, van, [(pump, 2)])
    count = StockCount.query.one()
    assert answer(client, app, aziz, count, "disagree").status_code == 200

    if who == "disagreeing_driver":
        # Aziz closes his trip and Bobur opens the van's next one: Aziz is on the van no more, he only disagreed.
        session.status = DriverBottleSessionStatus.CLOSED
        trip_on_van(db, bobur, van)
        as_driver(db, aziz).role = UserRole.MANAGER
        actor = aziz
    elif who == "crew_member":
        ride_along(db, session, manager_user)
        actor = manager_user
    else:
        session.driver_user_id = as_driver(db, manager_user).id
        actor = manager_user
    db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(actor.id), additional_claims={"role": "manager"})
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    enqueued.clear()

    dialog = client.get(
        COUNTS + "/new", query_string={"vehicle_id": van.id, "recount_of_id": count.id}, headers=headers
    )
    assert dialog.get_json()["data"]["block_code"] == "self_record"
    blocked(recount(client, headers, van, count, [(pump, 3)]), "self_record")

    db.session.expire_all()
    assert StockCount.query.count() == 1
    assert StockCount.query.one().recount_pending is True
    assert enqueued == []


def test_the_incoming_driver_of_a_handover_count_cannot_recount(
    client, db, van_stock_clock, enqueued, disputed, pump, van, admin_user, admin_claim_headers
):
    """`incoming_driver_id` is written by the handover count (Task 19); here it is set on the count row directly."""
    disputed.incoming_driver_id = admin_user.id
    db.session.commit()
    enqueued.clear()

    dialog = client.get(
        COUNTS + "/new", query_string={"vehicle_id": van.id, "recount_of_id": disputed.id}, headers=admin_claim_headers
    )
    assert dialog.get_json()["data"]["block_code"] == "self_record"
    blocked(recount(client, admin_claim_headers, van, disputed, [(pump, 3)]), "self_record")

    assert StockCount.query.count() == 1
    assert enqueued == []


def test_the_drivers_answer_to_a_recount_is_informational(
    client, app, db, van_stock_clock, enqueued, slack, disputed, aziz, pump, van, admin_claim_headers
):
    assert recount(client, admin_claim_headers, van, disputed, [(pump, 1)]).status_code == 201
    again = StockCount.query.filter_by(kind="recount").one()
    enqueued.clear()

    r = answer(client, app, aziz, again, "disagree")

    assert r.status_code == 200, r.get_json()
    db.session.expire_all()
    again = StockCount.query.get(again.id)
    assert (again.answer, again.recount_pending) == ("disagreed", False)
    assert StockCase.query.filter_by(count_id=again.id).one().status == "open"
    assert (enqueued, slack) == ([], [])
    # Nothing is pending, so the van can be counted again.
    assert count_dialog(client, admin_claim_headers, van).get_json()["data"]["block_code"] is None
