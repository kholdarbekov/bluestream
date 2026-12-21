"""The customer-kind shadow (Phase 2, R1, O4, O6): recorded on flask.g with no query, flushed when the app context
closes (first teardown hook), one line per (decision, user, address, order), never raises, never commits."""

import logging
import re
from unittest import mock

import pytest
from flask import g

from business_app.config.base import BaseConfig
from business_app.config.testing import TestingConfig
from business_app.services import customer_kind_shadow
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.services.customer_kind_shadow import (
    EXPECTED_DIFF_TAGS,
    NO_EXPECTED_DIFF,
    PERSON_LOYALTY_RULE,
    REFUSED,
    SETTING_KEY,
    classify_expected_diff,
    record,
)
from shared.enums import CorporateContractTrackingMode, EntitySubtype, UserType
from shared.settings.registry import REGISTRY
from tests.integration.contract_pricing_factory import make_contract, make_workplace
from business_app.services.loyalty_service import LoyaltyService
from business_app.services.purchase_context_service import PurchaseContextService
from tests.integration.customer_kind_shadow_builders import (
    SHADOW_LOGGER,
    comparable,
    extra_address,
    flush_lines,
    shadow_errors,
    shadow_lines,
)
from tests.integration.eta_plan_builders import celery_app_module_fixture as celery_app_module  # noqa: F401
from tests.integration.price_courtesy_builders import person
from tests.integration.staff_departure_builders import every_row, forbid_commit
from tests.log_capture import captured_records

pytestmark = pytest.mark.integration
SAME = mock.patch.object(customer_kind_shadow, "new_answer", return_value=(True, None))


@pytest.fixture
def shadow_on(app, db, monkeypatch):
    monkeypatch.setitem(app.config, SETTING_KEY, True)
    yield
    # Nothing a test left on the fixture's context reaches the next test. Discarded, not flushed: a flush here would
    # compute real answers for a test's probe ids and log lines no test reads.
    g.pop(customer_kind_shadow._RECORDS, None)
    g.pop(customer_kind_shadow._DROPPED, None)


def test_the_switch_is_on_in_production_off_in_tests_and_live(app):
    assert (BaseConfig.CUSTOMER_KIND_SHADOW_ENABLED, TestingConfig.CUSTOMER_KIND_SHADOW_ENABLED) == (True, False)
    definition = REGISTRY[SETTING_KEY]
    assert (definition.type, definition.apply, definition.section) == ("bool", "live", "diagnostics")
    assert set(definition.services) == {"business_app", "celery_worker"}


def test_an_admin_switches_it_on_with_no_restart(app, db, admin_claim_headers, sample_user):
    saved = app.test_client(use_cookies=False).patch(
        "/api/v1/admin/settings", json={"changes": {SETTING_KEY: True}}, headers=admin_claim_headers
    )
    assert saved.status_code == 200 and saved.get_json()["data"]["restart_required"] == []
    with SAME, captured_records(SHADOW_LOGGER) as records:
        with app.app_context():
            record("may_order", site="probe", user_id=sample_user.id, old=True)
    lines = shadow_lines(records)
    assert [(line["decision"], line["match"], line["site"]) for line in lines] == [("may_order", True, "probe")]


def test_record_reads_nothing_and_never_raises(app, db, sample_user, shadow_on, count_queries):
    record("may_order", site="warm", user_id=sample_user.id, old=True)  # primes the settings snapshot
    with count_queries() as counter:
        record("cod_exempt", site="probe", user_id=sample_user.id, old=False, address_id=7)
    assert counter.count == 0
    with captured_records(SHADOW_LOGGER) as records:
        record("may_order", site="bad", user_id="x", old=True)
        record("no_such_decision", site="bad", user_id=sample_user.id, old=True)
    errors = shadow_errors(records)
    assert [e.getMessage() for e in errors] == [
        "customer_kind_shadow_error decision=may_order site=bad",
        "customer_kind_shadow_error decision=no_such_decision site=bad",
    ]
    assert all(e.levelno == logging.WARNING and e.exc_info for e in errors)


def test_one_line_per_decision_user_address_and_order(app, db, sample_user, shadow_on):
    uid = sample_user.id
    answers = mock.patch.object(
        customer_kind_shadow, "new_answer", side_effect=lambda d, **k: (False, 9) if d == "cod_exempt" else (True, None)
    )
    with answers, captured_records(SHADOW_LOGGER) as records:
        with app.app_context():
            record("may_order", site="first", user_id=uid, old=True)
            record("may_order", site="second", user_id=str(uid), old=True)  # a JWT identity (api/payments.py:198)
            record("cod_exempt", site="menu", user_id=uid, old=True, address_id=5)
            record("cod_exempt", site="menu", user_id=uid, old=True, address_id=6)
    tail = "order_id=None contract_old=None contract_new="
    *decision_lines, last = [r.getMessage() for r in records]
    assert re.fullmatch(r"customer_kind_shadow_flush records=3 dropped=0 duration_ms=[0-9]+", last)
    assert decision_lines == [
        f"customer_kind_shadow decision=may_order match=true old=true new=true user_id={uid} address_id=None "
        f"{tail}None expected_diff=none site=first",
        f"customer_kind_shadow decision=cod_exempt match=false old=true new=false user_id={uid} address_id=5 "
        f"{tail}9 expected_diff=none site=menu",
        f"customer_kind_shadow decision=cod_exempt match=false old=true new=false user_id={uid} address_id=6 "
        f"{tail}9 expected_diff=none site=menu",
    ]
    assert [line["level"] for line in shadow_lines(records)] == [logging.INFO, logging.WARNING, logging.WARNING]
    assert shadow_lines(records)[1]["match"] is False and shadow_lines(records)[1]["contract_new"] == 9


def test_the_flush_is_the_first_teardown_hook_and_runs_at_every_context_exit(app, db, sample_user, shadow_on):
    names = [hook.__name__ for hook in app.teardown_appcontext_funcs]
    assert names[-1] == "flush_customer_kind_shadow"  # reversed at teardown: runs first, before close_db
    assert {"_teardown_session", "close_db", "cleanup_services"} <= set(names[:-1])
    with SAME, captured_records(SHADOW_LOGGER) as records:
        with app.app_context():
            record("may_order", site="ctx", user_id=sample_user.id, old=True)
            assert shadow_lines(records) == []
        assert [line["site"] for line in shadow_lines(records)] == ["ctx"]


def test_a_failing_answer_logs_an_error_line_and_the_rest_still_log(app, db, sample_user, shadow_on):
    def answer(decision, **_):
        if decision == "cod_exempt":
            raise RuntimeError("boom")
        return True, None

    with mock.patch.object(customer_kind_shadow, "new_answer", side_effect=answer), captured_records(
        SHADOW_LOGGER
    ) as records:
        with app.app_context():
            record("cod_exempt", site="menu", user_id=sample_user.id, old=False, address_id=3)
            record("may_order", site="refusal", user_id=sample_user.id, old=True)
    errors = shadow_errors(records)
    assert [e.getMessage() for e in errors] == ["customer_kind_shadow_error decision=cod_exempt site=menu"]
    assert errors[0].exc_info[0] is RuntimeError
    assert [line["decision"] for line in shadow_lines(records)] == ["may_order"]


def test_a_foreign_address_is_a_refusal_tagged_foreign_address(app, db, shadow_on):
    ali, vali = person(app, db, "+998901110001"), person(app, db, "+998901110002")
    with captured_records(SHADOW_LOGGER) as records:
        with app.app_context():
            record(
                "contract_for_delivery",
                site="cart_estimate",
                user_id=ali.user.id,
                old=None,
                address_id=vali.address.id,
            )
    assert [r.getMessage() for r in records if not r.getMessage().startswith("customer_kind_shadow_flush ")] == [
        f"customer_kind_shadow decision=contract_for_delivery match=false old=None new={REFUSED} "
        f"user_id={ali.user.id} address_id={vali.address.id} order_id=None contract_old=None contract_new=None "
        "expected_diff=foreign_address site=cart_estimate"
    ]
    assert records[0].refusal == "INVALID_DELIVERY_ADDRESS" and records[0].levelno == logging.WARNING


def test_flush_writes_nothing_and_commits_nothing(app, db, shadow_on):
    ali, vali = person(app, db, "+998901110001"), person(app, db, "+998901110002")
    before = every_row(db)
    with forbid_commit(db), captured_records(SHADOW_LOGGER) as records:
        record("contract_for_delivery", site="probe", user_id=ali.user.id, old=None, address_id=ali.address.id)
        record("cod_exempt", site="probe", user_id=ali.user.id, old=False, address_id=vali.address.id)
        record("may_order", site="probe", user_id=vali.user.id, old=True)
        customer_kind_shadow.flush()
        assert not (db.session.new or db.session.dirty or db.session.deleted)
    assert every_row(db) == before
    assert len(shadow_lines(records)) == 3


def test_nothing_is_recorded_while_paused(app, db, sample_user, shadow_on):
    with SAME, captured_records(SHADOW_LOGGER) as records:
        with app.app_context():
            with customer_kind_shadow.paused():
                record("may_order", site="sweep", user_id=sample_user.id, old=True)
            record("may_order", site="after", user_id=sample_user.id, old=True)
    assert [line["site"] for line in shadow_lines(records)] == ["after"]


def test_records_left_when_the_flush_budget_is_spent_are_dropped_and_logged_once(
    app, db, sample_user, shadow_on, monkeypatch
):
    ticks = iter([0.0, 0.0])  # flush's start, then the first record: inside the budget; every later read: spent
    monkeypatch.setattr(customer_kind_shadow, "_clock", lambda: next(ticks, customer_kind_shadow.FLUSH_BUDGET_SECONDS))
    with SAME, captured_records(SHADOW_LOGGER) as records:
        with app.app_context():
            for address_id, site in ((1, "first"), (2, "second"), (3, "third")):
                record("may_order", site=site, user_id=sample_user.id, old=True, address_id=address_id)
    assert [line["site"] for line in shadow_lines(records)] == ["first"]
    truncated = [r.getMessage() for r in records if r.getMessage().startswith("customer_kind_shadow_truncated")]
    assert truncated == ["customer_kind_shadow_truncated dropped=2"]
    # its wall time is the budget the clock says was spent: the client waited that long
    assert flush_lines(records) == [{"records": 3, "dropped": 2, "duration_ms": 2000}]


def test_each_flush_logs_its_own_wall_time_once(app, db, sample_user, shadow_on, monkeypatch):
    """The Flask request histogram stops before teardown, so this line is the only measure of the shadow's cost."""
    ticks = iter([10.0, 10.0, 10.0])  # flush's start, then one read per record; the last read is the end
    monkeypatch.setattr(customer_kind_shadow, "_clock", lambda: next(ticks, 10.25))
    with SAME, captured_records(SHADOW_LOGGER) as records:
        with app.app_context():
            record("may_order", site="one", user_id=sample_user.id, old=True)
            record("cod_exempt", site="two", user_id=sample_user.id, old=True, address_id=4)
    assert flush_lines(records) == [{"records": 2, "dropped": 0, "duration_ms": 250}]
    assert records[-1].getMessage() == "customer_kind_shadow_flush records=2 dropped=0 duration_ms=250"
    assert records[-1].levelno == logging.INFO and records[-1].event == "customer_kind_shadow_flush"
    with captured_records(SHADOW_LOGGER) as quiet:
        with app.app_context():
            pass  # nothing recorded: no flush line
    assert quiet == []


def test_records_over_the_cap_are_dropped_and_counted(app, db, sample_user, shadow_on, monkeypatch):
    monkeypatch.setattr(customer_kind_shadow, "MAX_RECORDS_PER_CONTEXT", 2)
    with SAME, captured_records(SHADOW_LOGGER) as records:
        with app.app_context():
            for address_id in (1, 2, 3, 4):
                record("may_order", site=f"a{address_id}", user_id=sample_user.id, old=True, address_id=address_id)
            record("may_order", site="again", user_id=sample_user.id, old=True, address_id=1)  # a kept key: no drop
    assert [line["site"] for line in shadow_lines(records)] == ["a1", "a2"]
    truncated = [r.getMessage() for r in records if r.getMessage().startswith("customer_kind_shadow_truncated")]
    assert truncated == ["customer_kind_shadow_truncated dropped=2"]
    assert [(f["records"], f["dropped"]) for f in flush_lines(records)] == [(2, 2)]


def test_the_person_loyalty_sentinel_is_resolved_at_flush_with_the_live_rule(app, db, sample_user, shadow_on):
    """`old=PERSON_LOYALTY_RULE` is read at teardown through LoyaltyService.is_user_loyalty_eligible, never logged as
    the sentinel. An individual is eligible; an entity with no eligible contract is not."""
    entity, _office = make_workplace(db)
    users = (sample_user, entity)
    expected = {u.id: LoyaltyService.is_user_loyalty_eligible(u) for u in users}
    assert set(expected.values()) == {True, False}  # both arms of the rule are exercised
    with SAME, captured_records(SHADOW_LOGGER) as records:
        with app.app_context():
            for u in users:
                record("tier_allowed", site="price_order", user_id=u.id, old=PERSON_LOYALTY_RULE, address_id=1)
    lines = {line["user_id"]: line for line in shadow_lines(records)}
    for user_id, eligible in expected.items():
        assert lines[user_id]["old"] == ("true" if eligible else "false")
        assert lines[user_id]["match"] is eligible  # new is True (SAME)


def test_one_purchase_context_per_key_per_flush(app, db, shadow_on):
    """Every decision at one (user, address, at) shares one for_delivery build; the memo dies with the flush."""
    ali = person(app, db, "+998901110004")
    built = mock.patch.object(PurchaseContextService, "for_delivery", wraps=PurchaseContextService.for_delivery)

    def three_decisions():
        for decision in ("bank_transfer_offered", "cod_exempt", "may_order"):
            record(decision, site="menu", user_id=ali.user.id, old=True, address_id=ali.address.id)

    with built as spy, captured_records(SHADOW_LOGGER) as records:
        with app.app_context():
            three_decisions()
        assert spy.call_count == 1
        with app.app_context():
            three_decisions()
        assert spy.call_count == 2
    assert len(shadow_lines(records)) == 6 and shadow_errors(records) == []


def test_a_raising_flush_never_stops_the_other_teardown_hooks(app, db, sample_user, shadow_on, monkeypatch):
    ran = []
    monkeypatch.setattr(
        app, "teardown_appcontext_funcs", [lambda _exc: ran.append("last"), *app.teardown_appcontext_funcs]
    )
    with mock.patch.object(customer_kind_shadow, "flush", side_effect=RuntimeError("boom")), captured_records(
        SHADOW_LOGGER
    ) as records:
        with app.app_context():
            pass
    assert ran == ["last"]
    assert [e.getMessage() for e in shadow_errors(records)] == [
        "customer_kind_shadow_error decision=flush site=teardown_hook"
    ]


def test_a_celery_task_flushes_when_its_context_closes(
    app, db, sample_user, celery_app_module, monkeypatch  # noqa: F811 -- the imported fixture
):
    # A Celery app built for THIS app (precedent tests/integration/test_auto_assign_retry_releases_lock_pg.py:151-152):
    # the module's own `celery` closes over whichever app imported it first in this worker. `make_celery` rebinds the
    # module's `_flask_app`; the test puts it back.
    monkeypatch.setattr(celery_app_module, "_flask_app", celery_app_module._flask_app)
    celery = celery_app_module.make_celery(app)
    monkeypatch.setitem(app.config, SETTING_KEY, True)
    user_id = sample_user.id

    def probe():
        record("may_order", site="celery", user_id=user_id, old=True)

    task = celery.task(name="tests.customer_kind_shadow_probe")(probe)
    with SAME, captured_records(SHADOW_LOGGER) as records:
        task()  # ContextTask.__call__: `with app.app_context(): run()`
    assert [line["site"] for line in shadow_lines(records)] == ["celery"]


CONTRACT = object()


def _world(app, db, product, name):
    """`(user, address id, contract id at that address or None)`."""
    if name == "individual_home":
        p = person(app, db, "+998901110003")
        return p.user, p.address.id, None
    subtype = {"null_subtype": None}.get(
        name, EntitySubtype.GROCERY_STORE if name.startswith("grocery") else EntitySubtype.WORKPLACE
    )
    user, office = make_workplace(db, subtype=subtype)
    amount = name == "grocery_amount_home"
    mode = CorporateContractTrackingMode.AMOUNT if amount else CorporateContractTrackingMode.UNITS
    contract, _ = make_contract(db, user, product, tracking_mode=mode)
    if name in ("grocery_amount_home", "workplace_home_non_eligible"):
        contract.is_loyalty_points_eligible = name != "workplace_home_non_eligible"
        db.session.commit()
        return user, extra_address(user, "Home").id, None
    if name == "eligible_office_non_eligible_branch":
        branch = extra_address(user, "Branch")
        other, _ = make_contract(db, user, product, bind=False)
        contract.is_loyalty_points_eligible, other.is_loyalty_points_eligible = True, False
        CorporateContractService().set_contract_addresses(other.id, [branch.id])
        db.session.commit()
        return user, branch.id, other.id
    if name in ("dormant", "staff_owned"):
        user.user_type = UserType.INDIVIDUAL if name == "dormant" else UserType.STAFF
        db.session.commit()
    if name == "staff_role_owned":  # staff by role (Phase 0/1), an ordinary stored type: never the legacy arm
        user.user_type, user.staff_roles = UserType.INDIVIDUAL, ["delivery_driver"]
        db.session.commit()
    return user, office.id, contract.id


TABLE = [  # world, decision, old, new, refusal, expected tag
    ("grocery_units", "bank_transfer_offered", False, True, None, "grocery_units_contract"),
    ("workplace_home_non_eligible", "loyalty_earns", False, True, None, "entity_unbound_address"),
    ("grocery_amount_home", "cod_exempt", True, False, None, "shop_owner_home"),
    ("null_subtype", "may_order", False, True, None, "null_subtype"),
    ("dormant", "contract_for_delivery", None, CONTRACT, None, "dormant_binding"),
    ("staff_owned", "contract_for_delivery", None, CONTRACT, None, "staff_owned_contract"),
    ("staff_role_owned", "contract_for_delivery", None, CONTRACT, None, "staff_owned_contract"),
    ("individual_home", "contract_for_delivery", None, REFUSED, "INVALID_DELIVERY_ADDRESS", "foreign_address"),
    ("eligible_office_non_eligible_branch", "tier_allowed", True, False, None, "non_eligible_contract_here"),
    ("workplace_office", "link_eligible", False, True, None, "entity_link_phase5"),
    ("individual_home", "cod_exempt", False, True, None, NO_EXPECTED_DIFF),  # unexplained stays unexplained
    ("individual_home", "link_eligible", True, False, None, NO_EXPECTED_DIFF),
]


@pytest.mark.parametrize("world, decision, old, new, refusal, expected", TABLE, ids=[f"{r[0]}-{r[1]}" for r in TABLE])
def test_each_expected_difference_is_tagged(app, db, sample_product, world, decision, old, new, refusal, expected):
    user, address_id, contract_id = _world(app, db, sample_product, world)
    tag = classify_expected_diff(
        decision,
        user=user,
        address_id=address_id,
        old=old,
        new=contract_id if new is CONTRACT else new,
        old_contract_id=None,
        new_contract_id=contract_id,
        refusal=refusal,
    )
    assert tag == expected


def test_every_tag_has_a_world():
    assert {row[5] for row in TABLE} - {NO_EXPECTED_DIFF} == set(EXPECTED_DIFF_TAGS)


def test_comparable_masks_random_tokens_and_never_a_number():
    """The twin tests compare through comparable(): money written as text, phones and ids must stay exact."""
    token = "3f2a9c41b7d84e0f9a6c2b1d5e7f8a90"
    assert comparable(
        {
            "amount": "150000.00",
            "phone": "+998901240001",
            "ref": f"auto:{token}",
            "uuid": "3f2a9c41-b7d8-4e0f-9a6c-2b1d5e7f8a90",
            "email": "wp-3f2a9c41@example.com",
            "at": "2026-12-21T09:00:00Z",
        }
    ) == {
        "amount": "150000.00",
        "phone": "+998901240001",
        "ref": "auto:<random>",
        "uuid": "<random>",
        "email": "wp-<random>@example.com",
        "at": "<time>",
    }
    assert comparable("150000.00") != comparable("180000.00")
