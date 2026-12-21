"""What the office settles without the driver in van stock (spec 2026-12-16 §5.4): Cancel transfer on a pending
van-to-van transfer, and Close without an answer on a count its driver has not answered.

Driven through the routes the Van stock page calls, `POST /admin/van-stock/transfers/<id>/cancel` and
`POST /admin/van-stock/counts/<id>/close-answer`, each with `{reason}`; the lists, the case decisions and the drivers'
own answers go through their routes too. Celery publishes are read from the `enqueued` recorder, Slack posts from the
`slack` recorder, and the clock is the one clock (`van_stock_clock`).
"""

import pytest

from business_app.models.van_stock import StockCount, StockMovement
from business_app.serializers.sales_serializers import _iso
from business_app.utils.timezone_utils import ensure_utc
from shared.enums import UserRole
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `slack`, `van_stock_clock`, ...)
    A_TG,
    COUNTS,
    PUSH,
    aziz,
    bobur,
    case_json,
    decide,
    operator_claim_headers,
    pump,
    slack,
    van,
    van_stock_clock,
)
from tests.integration.staff_departure_builders import make_departure
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.test_van_stock_cases_api import (
    COUNT_ANSWER,
    DECISIONS,
    agree,
    counted,
    decided,
    rules,
    short_on_van,
)
from tests.integration.test_van_stock_transfers_api import (  # noqa: F401  (`other` is a fixture)
    ADMIN_TRANSFERS,
    B_TG,
    _moves,
    _on_two_vans,
    _outcome,
    _pump_line,
    _transfer,
    answer,
    cancel,
    other,
    reject,
    sent,
)

pytestmark = pytest.mark.integration

REASON = "Aziz left the company"


def office_cancel(client, headers, transfer_id, body=None):
    """The Transfers tab's Cancel transfer."""
    body = {"reason": REASON} if body is None else body
    return client.post(f"{ADMIN_TRANSFERS}/{transfer_id}/cancel", json=body, headers=headers)


def close_answer(client, headers, count_id, body=None):
    """The Counts tab's Close without an answer."""
    body = {"reason": REASON} if body is None else body
    return client.post(f"{COUNTS}/{count_id}/close-answer", json=body, headers=headers)


def listed(client, headers, url, row_id) -> dict:
    """The row of a tab's list, read by id as its deep link does."""
    r = client.get(url, query_string={"id": row_id}, headers=headers)
    assert r.status_code == 200, r.get_json()
    [row] = r.get_json()["data"]["items"]
    return row


def stale(response):
    assert (response.status_code, response.get_json()["error_code"]) == (409, "STOCK_ANSWER_STALE")


def not_found(response, code):
    assert (response.status_code, response.get_json()["error_code"]) == (404, code)


def count_row(db, count_id) -> StockCount:
    db.session.expire_all()
    return db.session.get(StockCount, count_id)


def _waiting_count(client, app, db, office_headers, driver, van, pump):  # noqa: F811
    """An office count one pump short that `driver` has not answered: `(count id, case id)`."""
    case_id = short_on_van(client, app, db, office_headers, driver, van, pump, agree_now=False)
    return decided(case_id).count_id, case_id


# --------------------------------------------------------------------------- #
# Cancel transfer
# --------------------------------------------------------------------------- #


def test_the_office_cancels_a_pending_transfer(
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    slack,
    aziz,
    bobur,
    van,
    other,
    pump,
    manager_user,
    manager_claim_headers,
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    van_stock_clock.advance(hours=1)
    enqueued.clear()

    r = office_cancel(client, manager_claim_headers, transfer_id, {"reason": "  Aziz left  "})

    assert r.status_code == 200, r.get_json()
    outcome = _outcome(
        transfer_id,
        "cancelled",
        [{"product_id": pump.id, "name": "Qo'l nasosi", "sent": 2, "counted": None}],
        to_vehicle_name=None,
        cancelled_by_office=True,
    )
    assert r.get_json()["data"] == outcome
    assert _pump_line(client, app, aziz, pump) == (3, 3)
    assert _moves(transfer_id) == [
        ("transfer_send", 2, "vehicle", van.id, "transit", None),
        ("transfer_return", 2, "transit", None, "vehicle", van.id),
    ]
    back = StockMovement.query.filter_by(transfer_id=transfer_id, movement_type="transfer_return").one()
    assert back.actor_user_id == manager_user.id
    row = _transfer(db, transfer_id)
    assert (row.cancelled_by_user_id, row.cancel_reason) == (manager_user.id, "Aziz left")
    assert ensure_utc(row.answered_at) == van_stock_clock.value
    # Both drivers get the outcome push, which says the office cancelled; Slack gets nothing, as for his own cancel.
    assert enqueued == [
        (PUSH, (A_TG, "transfer_outcome", outcome), {}),
        (PUSH, (B_TG, "transfer_outcome", outcome), {}),
    ]
    assert slack == []
    published = listed(client, manager_claim_headers, ADMIN_TRANSFERS, transfer_id)
    assert (published["status"], published["cancelled_by_name"], published["cancel_reason"]) == (
        "cancelled",
        "Malika Menejer",
        "Aziz left",
    )


def test_a_drivers_late_answer_or_cancel_after_the_office_cancel_is_stale(
    client, app, db, aziz, bobur, van, other, pump, manager_claim_headers
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    assert office_cancel(client, manager_claim_headers, transfer_id).status_code == 200
    moved = _moves(transfer_id)

    stale(answer(client, app, bobur, transfer_id, [(pump, 2)]))
    stale(cancel(client, app, aziz, transfer_id))

    assert _moves(transfer_id) == moved
    assert _transfer(db, transfer_id).status == "cancelled"


@pytest.mark.parametrize("ended", ["received", "rejected", "cancelled"])
def test_the_office_cannot_cancel_an_answered_transfer(
    client, app, db, aziz, bobur, van, other, pump, manager_claim_headers, ended
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    end = {
        "received": lambda: answer(client, app, bobur, transfer_id, [(pump, 2)]),
        "rejected": lambda: reject(client, app, bobur, transfer_id),
        "cancelled": lambda: cancel(client, app, aziz, transfer_id),
    }[ended]
    assert end().status_code == 200
    moved = _moves(transfer_id)

    stale(office_cancel(client, manager_claim_headers, transfer_id))

    row = _transfer(db, transfer_id)
    assert (row.status, row.cancelled_by_user_id, row.cancel_reason) == (ended, None, None)
    assert _moves(transfer_id) == moved
    not_found(office_cancel(client, manager_claim_headers, 987654), "STOCK_TRANSFER_NOT_FOUND")


def test_a_drivers_own_cancel_names_no_office(client, app, db, aziz, bobur, van, other, pump, manager_claim_headers):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    assert cancel(client, app, aziz, transfer_id).status_code == 200

    row = listed(client, manager_claim_headers, ADMIN_TRANSFERS, transfer_id)

    assert (row["status"], row["cancelled_by_name"], row["cancel_reason"]) == ("cancelled", None, None)


# --------------------------------------------------------------------------- #
# Close without an answer
# --------------------------------------------------------------------------- #


def test_closing_a_count_makes_its_cases_decidable_now(
    client,
    app,
    db,
    van_stock_clock,
    enqueued,
    slack,
    aziz,
    pump,
    van,
    manager_user,
    manager_claim_headers,
    admin_claim_headers,
):
    count_id, case_id = _waiting_count(client, app, db, admin_claim_headers, aziz, van, pump)
    waiting = listed(client, manager_claim_headers, COUNTS, count_id)
    assert (waiting["can_close_answer"], waiting["answer_closed"]) == (True, None)
    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == rules(
        DECISIONS["van_short"], "waiting_for_answer"
    )
    enqueued.clear()

    r = close_answer(client, manager_claim_headers, count_id, {"reason": "  Aziz left  "})

    assert r.status_code == 200, r.get_json()
    closed = {
        **waiting,
        "can_close_answer": False,
        "answer_closed": {"at": _iso(van_stock_clock.value), "by_name": "Malika Menejer", "reason": "Aziz left"},
    }
    assert closed["answer"] is None
    assert r.get_json()["data"] == closed == listed(client, manager_claim_headers, COUNTS, count_id)
    count = count_row(db, count_id)
    assert (count.answer, count.answered_at, count.answer_closed_by_user_id) == (None, None, manager_user.id)
    # Aziz is told he no longer needs to answer it; the reason is the office's own note, so it is not sent. No Slack.
    assert enqueued == [
        (
            PUSH,
            (A_TG, "count_closed", {"id": count_id, "vehicle_name": "Damas", "counted_at": waiting["counted_at"]}),
            {},
        )
    ]
    assert slack == []
    # The clock has not moved: the same case is decidable now.
    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == rules(DECISIONS["van_short"])
    assert decide(client, manager_claim_headers, case_id, "found").status_code == 200
    assert (decided(case_id).status, decided(case_id).decision) == ("decided", "found")


def test_a_count_can_still_be_closed_after_24_hours(
    client, app, db, van_stock_clock, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    count_id, _case_id = _waiting_count(client, app, db, admin_claim_headers, aziz, van, pump)
    van_stock_clock.advance(hours=25)

    r = close_answer(client, manager_claim_headers, count_id)

    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"]["answer_closed"]["at"] == _iso(van_stock_clock.value)


def test_a_charge_after_a_close_still_needs_evidence(
    client, app, db, van_stock_clock, aziz, pump, van, manager_claim_headers, admin_claim_headers
):
    count_id, case_id = _waiting_count(client, app, db, admin_claim_headers, aziz, van, pump)
    assert close_answer(client, manager_claim_headers, count_id).status_code == 200

    r = decide(client, manager_claim_headers, case_id, "charge")
    assert (r.status_code, r.get_json()["error_code"]) == (422, "STOCK_CHARGE_EVIDENCE_REQUIRED")
    assert decided(case_id).status == "open"

    r = decide(client, manager_claim_headers, case_id, "charge", witness_note="Bobur saw him refuse to write one")
    assert r.status_code == 200, r.get_json()
    assert decided(case_id).decision == "charge"


@pytest.mark.parametrize("value", ["agree", "disagree"])
def test_a_late_driver_answer_after_a_close_is_stale(
    client, app, db, van_stock_clock, aziz, pump, van, manager_claim_headers, admin_claim_headers, value
):
    count_id, case_id = _waiting_count(client, app, db, admin_claim_headers, aziz, van, pump)
    assert close_answer(client, manager_claim_headers, count_id).status_code == 200
    moved = StockMovement.query.count()

    stale(client.post(COUNT_ANSWER.format(count_id), json={"answer": value}, headers=driver_headers(app, aziz)))

    count = count_row(db, count_id)
    assert (count.answer, count.recount_pending, decided(case_id).status) == (None, False, "open")
    assert StockMovement.query.count() == moved


def _agreed(client, app, count_id, driver, _headers):
    agree(client, app, driver, count_id)


def _disagreed(client, app, count_id, driver, _headers):
    r = client.post(COUNT_ANSWER.format(count_id), json={"answer": "disagree"}, headers=driver_headers(app, driver))
    assert r.status_code == 200, r.get_json()


def _already_closed(client, _app, count_id, _driver, headers):
    assert close_answer(client, headers, count_id, {"reason": "The first reason"}).status_code == 200


@pytest.mark.parametrize("settle", [_agreed, _disagreed, _already_closed], ids=["agreed", "disagreed", "closed"])
def test_only_a_count_waiting_for_its_driver_can_be_closed(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers, settle
):
    count_id, _case_id = _waiting_count(client, app, db, admin_claim_headers, aziz, van, pump)
    settle(client, app, count_id, aziz, manager_claim_headers)
    before = listed(client, manager_claim_headers, COUNTS, count_id)
    assert before["can_close_answer"] is False
    enqueued.clear()

    stale(close_answer(client, manager_claim_headers, count_id))

    # Nothing is rewritten, the first close's reason included, and nobody is told anything.
    assert listed(client, manager_claim_headers, COUNTS, count_id) == before
    not_found(close_answer(client, manager_claim_headers, 987654), "STOCK_COUNT_NOT_FOUND")
    assert enqueued == []


def test_the_close_stands_when_the_message_cannot_be_queued(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers, monkeypatch
):
    """The broker is down: the close is committed before the message is queued, so it stands, and the page gets its
    row."""
    from business_app.tasks.staff_tasks import push_stock_event

    count_id, case_id = _waiting_count(client, app, db, admin_claim_headers, aziz, van, pump)

    def broker_down(*_args, **_kwargs):
        raise ConnectionError("broker unreachable")

    monkeypatch.setattr(push_stock_event, "delay", broker_down)

    r = close_answer(client, manager_claim_headers, count_id)

    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"]["answer_closed"]["reason"] == REASON
    assert count_row(db, count_id).answer_closed_at is not None
    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == rules(DECISIONS["van_short"])


def test_a_removed_driver_is_not_told_his_count_was_closed(
    client, app, db, van_stock_clock, enqueued, aziz, pump, van, admin_user, manager_claim_headers, admin_claim_headers
):
    """Aziz left staff with a count still waiting for him (the departure, and the role the removal takes away, are
    written by hand: the removal refuses to leave one behind); the office closes it, and nothing reaches the chat of
    somebody who is no longer staff."""
    count_id, _case_id = _waiting_count(client, app, db, admin_claim_headers, aziz, van, pump)
    make_departure(db, aziz, actor=admin_user, left_at=van_stock_clock.value)
    aziz.role, aziz.staff_roles = UserRole.CUSTOMER, []
    db.session.commit()
    enqueued.clear()

    assert close_answer(client, manager_claim_headers, count_id).status_code == 200

    assert count_row(db, count_id).answer_closed_at is not None
    assert enqueued == []


def test_a_warehouse_count_waits_for_nobody(client, db, pump, manager_claim_headers):
    row = counted(client, manager_claim_headers, None, [(pump, 0)])
    assert (row["can_close_answer"], row["answer_closed"]) == (False, None)

    stale(close_answer(client, manager_claim_headers, row["id"]))

    assert count_row(db, row["id"]).answer_closed_at is None


# --------------------------------------------------------------------------- #
# Both
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "body",
    [{}, {"reason": "ab"}, {"reason": "   "}, {"reason": "x" * 501}, {"reason": REASON, "note": "more"}],
    ids=["missing", "too short", "blank", "too long", "extra key"],
)
def test_the_reason_is_required(
    client, app, db, aziz, bobur, van, other, pump, manager_claim_headers, admin_claim_headers, body
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    count_id = counted(client, admin_claim_headers, van, [(pump, 3)])["id"]
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])

    assert office_cancel(client, manager_claim_headers, transfer_id, body).status_code == 400
    assert close_answer(client, manager_claim_headers, count_id, body).status_code == 400

    assert (_transfer(db, transfer_id).status, len(_moves(transfer_id))) == ("pending", 1)
    assert count_row(db, count_id).answer_closed_at is None


def test_the_shortest_and_the_longest_reason_are_kept(
    client, app, db, aziz, bobur, van, other, pump, manager_claim_headers, admin_claim_headers
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    count_id = counted(client, admin_claim_headers, van, [(pump, 3)])["id"]
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])

    assert office_cancel(client, manager_claim_headers, transfer_id, {"reason": "abc"}).status_code == 200
    assert close_answer(client, manager_claim_headers, count_id, {"reason": f" {'x' * 500} "}).status_code == 200

    assert _transfer(db, transfer_id).cancel_reason == "abc"
    assert count_row(db, count_id).answer_closed_reason == "x" * 500


def test_an_operator_is_refused(
    client, app, db, aziz, bobur, van, other, pump, operator_claim_headers, admin_claim_headers
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    count_id = counted(client, admin_claim_headers, van, [(pump, 3)])["id"]
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])

    assert office_cancel(client, operator_claim_headers, transfer_id).status_code == 403
    assert close_answer(client, operator_claim_headers, count_id).status_code == 403

    assert _transfer(db, transfer_id).status == "pending"
    assert count_row(db, count_id).answer_closed_at is None


@pytest.mark.parametrize("phone", ["+998901239002", None], ids=["phone", "id"])
def test_an_office_person_with_no_name_is_shown_by_phone_else_by_id(
    client, app, db, aziz, bobur, van, other, pump, manager_user, manager_claim_headers, admin_claim_headers, phone
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    count_id = counted(client, admin_claim_headers, van, [(pump, 3)])["id"]
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    manager_user.first_name = manager_user.last_name = ""
    manager_user.phone = phone
    db.session.commit()
    label = phone or f"#{manager_user.id}"
    assert office_cancel(client, manager_claim_headers, transfer_id).status_code == 200
    assert close_answer(client, manager_claim_headers, count_id).status_code == 200

    transfer = listed(client, manager_claim_headers, ADMIN_TRANSFERS, transfer_id)
    count = listed(client, manager_claim_headers, COUNTS, count_id)

    assert (transfer["cancelled_by_name"], count["answer_closed"]["by_name"]) == (label, label)


def test_a_receiver_with_no_name_is_named_by_phone_in_the_cancel_push(
    client, app, db, enqueued, aziz, bobur, van, other, pump, manager_claim_headers
):
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 2)])
    bobur.first_name = bobur.last_name = None
    db.session.commit()
    enqueued.clear()

    assert office_cancel(client, manager_claim_headers, transfer_id).status_code == 200

    names = [(args[2]["sender_name"], args[2]["receiver_name"]) for _task, args, _kwargs in enqueued]
    assert names == [("Aziz", bobur.phone)] * 2
