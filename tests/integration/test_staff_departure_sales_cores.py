"""The sales side of a removal (spec 2026-12-16 §5.3, §6.2), as cores that leave the commit to the caller: the agent's
open visit, his shops and his customer reminders.

Each core runs under `forbid_commit`. The removal's own route comes with a later task; what a route already does with
the same core is driven through that route here.
"""

from datetime import date
from unittest.mock import patch

import pytest

from business_app.models.reorder_reminder import ReorderReminderEpisode, ReorderReminderEvent, ReorderReminderSetting
from business_app.models.sales import Outlet, SalesAgentProfile
from business_app.models.sales_visits import Visit
from business_app.models.staff import StaffActivityLog
from business_app.services.reorder_reminders.settings import FORMER_STAFF_REASON, ReorderReminderSettingsService
from business_app.services.sales.outlet_service import OutletHandOver, OutletService
from business_app.services.sales.visit_service import VisitService
from business_app.services.staff_departure.holdings import StaffHoldings
from business_app.utils.audit_logger import AuditEventType, AuditSeverity
from business_app.utils.exceptions import ForbiddenError, ValidationError
from business_app.utils.timezone_utils import ensure_utc
from shared.enums import UserRole
from tests.integration.reorder_reminder_builders import at, delivered_order, make_customer, make_episode
from tests.integration.sales_pay_builders import make_outlet, make_visit, staff_agent, utc_at
from tests.integration.staff_departure_builders import forbid_commit
from tests.unit.test_visit_service import _visit_with_an_order

pytestmark = pytest.mark.integration

ABANDON = "/api/v1/staff/sales/visits/{}/abandon"
SIGNED_UP_AT = utc_at(2026, 9, 1, 9)
STARTED_AT = utc_at(2026, 9, 14, 7)
ENDED_AT = utc_at(2026, 9, 14, 8)


def an_agent(db, name="Aziz", phone="+998901238501", **kwargs):
    return staff_agent(db, phone=phone, first_name=name, **kwargs)


def a_colleague(db):
    return an_agent(db, "Bobur", "+998901238502")


def shop(db, *, signed_up_by, assigned_to=None, stage="active") -> Outlet:
    return make_outlet(db, onboarded_by=signed_up_by, created_at=SIGNED_UP_AT, assigned_agent=assigned_to, stage=stage)


def owners(db, *outlets):
    """`(assigned to, signed up by)` of each shop, as the database has them now."""
    db.session.expire_all()
    return [(outlet.assigned_agent_user_id, outlet.onboarded_by_user_id) for outlet in outlets]


def log_lines(visit_id):
    rows = StaffActivityLog.query.filter_by(entity_type="visit", entity_id=visit_id).order_by(StaffActivityLog.id)
    return [(line.user_id, line.action, line.metadata_) for line in rows]


# --------------------------------------------------------------------------- his open visit


def test_ending_a_visit_in_a_core_commits_nothing_and_logs_nothing(db):
    agent = an_agent(db)
    outlet = shop(db, signed_up_by=agent, assigned_to=agent)
    visit = make_visit(
        db,
        outlet_id=outlet.id,
        agent_user_id=agent.id,
        started_at=STARTED_AT,
        status="in_progress",
        outcome=None,
        no_order_reason=None,
    )
    visit_id = visit.id

    with forbid_commit(db):
        assert VisitService.end_open_visit(visit, at=ENDED_AT) is visit

        db.session.expire_all()  # what the core flushed, not what it left in memory
        assert (visit.status, ensure_utc(visit.ended_at), visit.outcome) == ("abandoned", ENDED_AT, None)

    db.session.rollback()
    row = db.session.get(Visit, visit_id)
    assert (row.status, row.ended_at) == ("in_progress", None)
    assert StaffActivityLog.query.count() == 0


def test_a_visit_with_an_order_is_completed_by_the_core(db, sample_user):
    """Ruling 74: the shop has already bought water on it, so it is closed, with the date the agent agreed at the
    previous visit."""
    agent, agreed = an_agent(db), date(2026, 9, 20)
    outlet = shop(db, signed_up_by=agent, assigned_to=agent)
    visit = _visit_with_an_order(db, outlet, agent, sample_user, order_number="SA_000501_26")
    outlet.agent_next_visit_at = agreed
    db.session.commit()
    log_before, order_id = StaffActivityLog.query.count(), visit.order.id

    with forbid_commit(db):
        VisitService.end_open_visit(visit, at=ENDED_AT)

        db.session.expire_all()
        assert (visit.status, visit.outcome, visit.no_order_reason, visit.next_visit_at) == (
            "completed",
            "order_placed",
            None,
            agreed,
        )
        assert ensure_utc(visit.ended_at) == ensure_utc(outlet.last_visit_at) == ENDED_AT
        assert outlet.agent_next_visit_at == agreed
        assert StaffActivityLog.query.count() == log_before

    db.session.commit()
    VisitService.log_visit_end(visit, a_colleague(db).id)

    # The line of a visit that was closed is its own agent's, whoever ended it.
    assert log_lines(visit.id)[-1] == (
        agent.id,
        "visit_closed",
        {
            "outlet_id": outlet.id,
            "outcome": "order_placed",
            "no_order_reason": None,
            "order_id": order_id,
            "planned": False,
        },
    )


def test_the_bots_abandon_route_still_writes_one_log_line(client, db, sales_agent_user, sales_agent_auth_headers):
    outlet = shop(db, signed_up_by=sales_agent_user, assigned_to=sales_agent_user)
    visit = VisitService.start(sales_agent_user.id, outlet.id)
    visit_id, outlet_id, agent_id = visit.id, outlet.id, sales_agent_user.id

    response = client.post(ABANDON.format(visit_id), headers=sales_agent_auth_headers)

    assert response.status_code == 200, response.get_json()
    db.session.rollback()
    assert db.session.get(Visit, visit_id).status == "abandoned"
    assert [line for line in log_lines(visit_id) if line[1] != "visit_started"] == [
        (agent_id, "visit_abandoned", {"outlet_id": outlet_id, "by_sweep": False})
    ]


# --------------------------------------------------------------------------- his shops


def test_shops_go_to_the_chosen_agent(db, admin_user):
    leaver, colleague, successor = an_agent(db), a_colleague(db), an_agent(db, "Davron", "+998901238503")
    moved = [
        shop(db, signed_up_by=leaver, assigned_to=leaver),
        shop(db, signed_up_by=colleague, assigned_to=leaver),
        shop(db, signed_up_by=leaver),
        shop(db, signed_up_by=leaver, assigned_to=leaver, stage="lost"),
    ]
    kept = shop(db, signed_up_by=leaver, assigned_to=colleague)
    ids = [outlet.id for outlet in moved]

    with forbid_commit(db):
        result = OutletService.hand_over_outlets(leaver.id, to_agent_id=successor.id, actor_id=admin_user.id)

        assert result == OutletHandOver(moved_ids=ids, no_agent_ids=[], fallback_ids=[])
        assert owners(db, *moved, kept) == [
            (successor.id, leaver.id),
            (successor.id, colleague.id),
            (successor.id, leaver.id),
            (successor.id, leaver.id),
            (colleague.id, leaver.id),
        ]

    db.session.rollback()
    assert owners(db, moved[0], moved[2]) == [(leaver.id, leaver.id), (None, leaver.id)]


def test_shops_left_with_no_agent(db, admin_user):
    """A shop an active colleague signed up falls back to that colleague (spec §5.7); the leaver himself never counts,
    nor does somebody who is no longer an active agent, nor nobody at all."""
    leaver, colleague = an_agent(db), a_colleague(db)
    switched_off = an_agent(db, "Davron", "+998901238503")
    SalesAgentProfile.query.filter_by(user_id=switched_off.id).one().is_active = False
    db.session.commit()
    his_own = shop(db, signed_up_by=leaver, assigned_to=leaver)
    colleagues = shop(db, signed_up_by=colleague, assigned_to=leaver)
    switched_offs = shop(db, signed_up_by=switched_off, assigned_to=leaver)
    nobodys = shop(db, signed_up_by=None, assigned_to=leaver)
    unassigned = shop(db, signed_up_by=leaver)

    with forbid_commit(db):
        result = OutletService.hand_over_outlets(leaver.id, to_agent_id=None, actor_id=admin_user.id)

        assert result == OutletHandOver(
            moved_ids=[],
            no_agent_ids=[his_own.id, switched_offs.id, nobodys.id, unassigned.id],
            fallback_ids=[colleagues.id],
        )
        assert owners(db, his_own, colleagues, switched_offs, nobodys, unassigned) == [
            (None, leaver.id),
            (None, colleague.id),
            (None, switched_off.id),
            (None, None),
            (None, leaver.id),
        ]


def test_a_deactivated_agents_shops_are_still_handed_over(db, admin_user):
    leaver, successor = an_agent(db), a_colleague(db)
    SalesAgentProfile.query.filter_by(user_id=leaver.id).one().is_active = False
    db.session.commit()
    ids = [shop(db, signed_up_by=leaver, assigned_to=leaver).id, shop(db, signed_up_by=leaver).id]

    (held,) = [holding for holding in StaffHoldings.report(leaver.id).settles if holding.code == "outlets"]
    with forbid_commit(db):
        result = OutletService.hand_over_outlets(leaver.id, to_agent_id=successor.id, actor_id=admin_user.id)

    assert held.ids == result.moved_ids == ids


@pytest.mark.parametrize("to_a_successor", [True, False], ids=["to an agent", "to nobody"])
def test_hundreds_of_shops_cost_a_fixed_number_of_queries(db, admin_user, count_queries, to_a_successor):
    admin_id, successor_id = admin_user.id, a_colleague(db).id

    def hand_over(leaver, shops):
        leaver_id = leaver.id
        db.session.add_all(
            Outlet(
                name=f"Shop {n}",
                outlet_type="grocery_store",
                stage="active",
                district="chilanzar",
                assigned_agent_user_id=leaver_id,
                onboarded_by_user_id=leaver_id,
            )
            for n in range(shops)
        )
        db.session.commit()
        db.session.expunge_all()
        with count_queries() as counted:
            result = OutletService.hand_over_outlets(
                leaver_id, to_agent_id=successor_id if to_a_successor else None, actor_id=admin_id
            )
        assert len(result.moved_ids if to_a_successor else result.no_agent_ids) == shops
        assert Outlet.query.filter_by(assigned_agent_user_id=leaver_id).count() == 0
        return counted.count

    few = hand_over(an_agent(db, "Aziz", "+998901238511"), 3)
    many = hand_over(an_agent(db, "Davron", "+998901238512"), 300)

    assert many == few
    assert Outlet.query.filter_by(assigned_agent_user_id=successor_id).count() == (303 if to_a_successor else 0)


def test_a_manager_cannot_hand_shops_to_himself(db):
    leaver = an_agent(db)
    mansur = an_agent(db, "Mansur", "+998901238504", role=UserRole.MANAGER)
    outlet = shop(db, signed_up_by=leaver, assigned_to=leaver)

    with forbid_commit(db), pytest.raises(ForbiddenError) as refused:
        OutletService.hand_over_outlets(leaver.id, to_agent_id=mansur.id, actor_id=mansur.id)

    assert (refused.value.error_code, refused.value.details) == (
        "SALES_PAY_SELF_DECISION",
        {"agent_user_id": mansur.id},
    )
    assert owners(db, outlet) == [(leaver.id, leaver.id)]


@pytest.mark.parametrize("who", ["the leaver", "not an agent"])
def test_shops_go_only_to_another_agent(db, admin_user, sample_user, who):
    leaver = an_agent(db)
    outlet = shop(db, signed_up_by=leaver, assigned_to=leaver)
    to_agent_id = leaver.id if who == "the leaver" else sample_user.id

    with forbid_commit(db), pytest.raises(ValidationError) as refused:
        OutletService.hand_over_outlets(leaver.id, to_agent_id=to_agent_id, actor_id=admin_user.id)

    assert refused.value.error_code == "SALES_AGENT_PROFILE_REQUIRED"
    assert owners(db, outlet) == [(leaver.id, leaver.id)]


# --------------------------------------------------------------------------- his customer reminders


def stored(db, model, key):
    db.session.expire_all()
    return db.session.get(model, key)


def reminder_row(db, user_id):
    row = stored(db, ReorderReminderSetting, user_id)
    return row and (row.enabled, row.changed_by_kind, row.changed_via, row.reason)


def test_reminders_off_for_departure_commits_nothing(db, admin_user):
    person = make_customer(db)
    lapse = make_episode(db, person, anchor=delivered_order(db, person, at(-30)))
    person_id, lapse_id, admin_id = person.id, lapse.id, admin_user.id

    with patch("business_app.services.reorder_reminders.settings.audit_logger.log_event") as audited:
        with forbid_commit(db):
            write = ReorderReminderSettingsService.switch_off_for_departure(
                person_id, actor_user_id=admin_id, now=at(12)
            )

            assert (write.user_id, write.changed, write.before.enabled, write.member_ids) == (
                person_id,
                True,
                True,
                [person_id],
            )
            assert FORMER_STAFF_REASON == "Former staff"
            assert reminder_row(db, person_id) == (False, "admin", "admin_ui", "Former staff")
            suspended = stored(db, ReorderReminderEpisode, lapse_id)
            assert (suspended.status, suspended.suspended_reason) == ("suspended", "admin_off")

        db.session.rollback()
        assert reminder_row(db, person_id) is None
        assert stored(db, ReorderReminderEpisode, lapse_id).status == "open"
        assert ReorderReminderEvent.query.filter_by(user_id=person_id).count() == 0
        # Its row would have survived the rollback, so the caller writes it after the commit.
        audited.assert_not_called()


def test_the_audit_of_reminders_off_is_written_after_the_commit(db, admin_user):
    person = make_customer(db)
    person_id, admin_id = person.id, admin_user.id
    write = ReorderReminderSettingsService.switch_off_for_departure(person_id, actor_user_id=admin_id, now=at(12))
    db.session.commit()

    with patch("business_app.services.reorder_reminders.settings.audit_logger.log_event") as audited:
        after = ReorderReminderSettingsService.audit_write(
            write, actor_kind="admin", via="admin_ui", enabled=False, actor_user_id=admin_id, episode_id=None
        )

    assert (after.admin_off, after.reason, after.changed_at) == (True, "Former staff", at(12))
    audited.assert_called_once_with(
        event_type=AuditEventType.SETTINGS_CHANGED,
        action="reorder_reminders_setting_changed",
        severity=AuditSeverity.MEDIUM,
        resource_type="user",
        resource_id=str(person_id),
        description="Reorder reminders disabled by admin via admin_ui",
        old_values=write.before.to_dict(include_reason=True),
        new_values=after.to_dict(include_reason=True),
        additional_data={"actor_user_id": admin_id, "episode_id": None},
    )


def test_a_customers_own_stop_stays_theirs(db, admin_user):
    """Their own choice stays customer-off: nothing is written, so a return has nothing of the removal's to undo."""
    person = make_customer(db)
    ReorderReminderSettingsService.set(
        person.id, False, actor_kind="customer", via="telegram_button", actor_user_id=person.id, now=at(1)
    )
    events = ReorderReminderEvent.query.count()

    with forbid_commit(db):
        write = ReorderReminderSettingsService.switch_off_for_departure(
            person.id, actor_user_id=admin_user.id, now=at(12)
        )

        assert write is None
        assert reminder_row(db, person.id) == (False, "customer", "telegram_button", None)
        assert ReorderReminderEvent.query.count() == events


def test_an_earlier_admin_off_keeps_its_reason(db, admin_user):
    person = make_customer(db)
    ReorderReminderSettingsService.set(
        person.id, False, actor_kind="admin", via="admin_ui", reason="Paused", actor_user_id=admin_user.id, now=at(1)
    )
    events = ReorderReminderEvent.query.count()

    with forbid_commit(db):
        write = ReorderReminderSettingsService.switch_off_for_departure(
            person.id, actor_user_id=admin_user.id, now=at(12)
        )

        assert write is None
        assert reminder_row(db, person.id) == (False, "admin", "admin_ui", "Paused")
        assert ReorderReminderEvent.query.count() == events
