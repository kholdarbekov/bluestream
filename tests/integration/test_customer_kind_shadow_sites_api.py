"""Every choke point records its old answer (Phase 2, Task 10), driven through the endpoints the clients call, and
the shadow changes no answer. The fixtures hold one app context per test, so `_drive` runs the flush that the
request's own teardown runs in production."""

import ast
from decimal import Decimal
from pathlib import Path

import pytest
from flask import g

import business_app
import business_app.tasks.subscription_tasks  # noqa: F401 -- registers DAILY_BILLING whatever the test order
from business_app.models.subscription import Subscription, SubscriptionItem
from business_app.services import customer_kind_shadow
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.services.customer_kind_shadow import DECISIONS, REFUSED, SETTING_KEY
from business_app.services.subscription_schedule import due_through
from business_app.utils.local_windows import local_date
from business_app.utils.timezone_utils import get_utc_now
from shared.enums import EntitySubtype, PaymentMethod, SubscriptionFrequency, SubscriptionStatus
from tests.integration.contract_pricing_factory import customer_headers, make_contract, make_workplace
from tests.integration.customer_kind_shadow_builders import SHADOW_LOGGER, comparable, extra_address, shadow_lines
from tests.integration.eta_plan_builders import celery_app_module_fixture as celery_app_module  # noqa: F401
from tests.integration.price_courtesy_builders import person
from tests.integration.staff_departure_builders import error_code, every_row, forbid_commit
from tests.integration.tier_discount_factory import post_order
from tests.log_capture import captured_records

pytestmark = pytest.mark.integration
METHODS = "/api/v1/payments/methods?context=order&delivery_address_id={}"
ESTIMATE = "/api/v1/orders/cart/estimate"
DAILY_BILLING = "business_app.tasks.subscription_tasks.process_daily_subscription_billing"
ORDER_DECISIONS = {"may_order", "contract_for_delivery", "tier_allowed"}


@pytest.fixture
def shadow_on(app, db, monkeypatch):
    monkeypatch.setitem(app.config, SETTING_KEY, True)
    yield
    g.pop(customer_kind_shadow._RECORDS, None)  # discarded, not flushed: no line nobody reads reaches the logs
    g.pop(customer_kind_shadow._DROPPED, None)


def _drive(app, call):
    with captured_records(SHADOW_LOGGER) as records:
        response = call(app.test_client(use_cookies=False))
        customer_kind_shadow.flush()  # the request's teardown, in production
    return response, shadow_lines(records)


def _twice(app, monkeypatch, call):
    """The same request with the shadow off, then on: `(off, on, lines)`."""
    off, _ = _drive(app, call)
    monkeypatch.setitem(app.config, SETTING_KEY, True)
    on, lines = _drive(app, call)
    assert on.status_code == off.status_code and comparable(on.get_json()) == comparable(off.get_json())
    return off, on, lines


def _row(line):
    return line["old"], line["new"], line["contract_old"], line["contract_new"], line["expected_diff"]


C = "contract"  # the world's contract: its id as text in old/new, as an int in contract_old/new
MENU = {
    "workplace_office": {
        "bank_transfer_offered": ("true", "true", C, C, "none"),
        "contract_for_delivery": (C, C, C, C, "none"),
        "cod_exempt": ("false", "false", None, C, "none"),
    },
    "workplace_home": {
        "bank_transfer_offered": ("false", "false", None, None, "none"),
        "contract_for_delivery": ("None", "None", None, None, "none"),
        "cod_exempt": ("false", "false", None, None, "none"),
    },
    "grocery_units_bound": {
        "bank_transfer_offered": ("false", "true", None, C, "grocery_units_contract"),
        "cod_exempt": ("true", "false", None, C, "grocery_units_contract"),
    },
    "individual_home": {
        "bank_transfer_offered": ("false", "false", None, None, "none"),
        "cod_exempt": ("false", "false", None, None, "none"),
    },
}


def _menu_world(app, db, product, name):
    if name == "individual_home":
        p = person(app, db, "+998901120001")
        return p.user, p.address.id, None, p.headers
    grocery = name == "grocery_units_bound"
    user, office = make_workplace(db, subtype=EntitySubtype.GROCERY_STORE if grocery else EntitySubtype.WORKPLACE)
    contract, _ = make_contract(db, user, product)
    address_id = extra_address(user, "Home").id if name == "workplace_home" else office.id
    return user, address_id, contract.id, customer_headers(app, user)


@pytest.mark.parametrize("world", sorted(MENU))
def test_the_payment_menu_records_each_decision_once_and_answers_as_before(app, db, sample_product, monkeypatch, world):
    user, address_id, contract_id, headers = _menu_world(app, db, sample_product, world)
    off, _, lines = _twice(app, monkeypatch, lambda c: c.get(METHODS.format(address_id), headers=headers))
    assert off.status_code == 200
    assert sorted(line["decision"] for line in lines) == sorted(MENU[world])

    def resolved(row):
        return tuple((str(contract_id) if i < 2 else contract_id) if v == C else v for i, v in enumerate(row))

    assert {line["decision"]: _row(line) for line in lines} == {d: resolved(r) for d, r in MENU[world].items()}
    assert {(line["user_id"], line["address_id"]) for line in lines} == {(user.id, address_id)}


@pytest.mark.parametrize("world", ["individual_cash_home", "workplace_bank_office"])
def test_a_customer_order_records_its_decisions_and_each_matches(app, db, sample_product, shadow_on, world):
    if world == "individual_cash_home":
        p = person(app, db, "+998901120002")
        headers, address_id, method = p.headers, p.address.id, "cash"
    else:
        user, office = make_workplace(db)
        make_contract(db, user, sample_product)
        headers, address_id, method = customer_headers(app, user), office.id, "business_account"
    response, lines = _drive(
        app,
        lambda _c: post_order(
            app, headers, product_id=sample_product.id, address_id=address_id, payment_method=method, source="telegram"
        ),
    )
    assert response.status_code == 201, response.get_json()
    decisions = [line["decision"] for line in lines]
    assert ORDER_DECISIONS <= set(decisions) and len(decisions) == len(set(decisions))
    assert [line for line in lines if not line["match"]] == []


def test_a_foreign_address_on_the_cart_estimate_answers_as_before_and_is_tagged(
    app, db, sample_product, monkeypatch
):  # RF3
    ali, vali = person(app, db, "+998901120003"), person(app, db, "+998901120004")
    body = {
        "items": [{"product_id": sample_product.id, "quantity": 2}],
        "delivery_address_id": vali.address.id,
        "payment_method": "cash",
        "reward_id": None,
        "add_on": False,
    }
    off, _, lines = _twice(app, monkeypatch, lambda c: c.post(ESTIMATE, json=body, headers=ali.headers))
    assert off.status_code == 200
    foreign = {line["decision"]: line for line in lines if line["address_id"] == vali.address.id}
    assert {"contract_for_delivery", "tier_allowed"} <= set(foreign)
    assert {(line["new"], line["match"], line["expected_diff"]) for line in foreign.values()} == {
        (REFUSED, False, "foreign_address")
    }


def test_linking_a_workplace_is_refused_as_before_and_the_entity_is_tagged(app, db, admin_claim_headers, monkeypatch):
    ali = person(app, db, "+998901120005")
    office_user, _ = make_workplace(db)
    body = {"secondaryUserId": office_user.id, "reason": "Same person, two phones"}
    url = f"/api/v1/admin/users/{ali.user.id}/link"
    off, on, lines = _twice(app, monkeypatch, lambda c: c.post(url, json=body, headers=admin_claim_headers))
    assert (
        (off.status_code, error_code(off)) == (on.status_code, error_code(on)) == (400, "CUSTOMER_LINK_NOT_INDIVIDUAL")
    )
    assert sorted(
        (line["user_id"], line["old"], line["new"], line["expected_diff"], line["site"]) for line in lines
    ) == sorted(
        [
            (ali.user.id, "true", "true", "none", "link_eligibility"),
            (office_user.id, "false", "true", "entity_link_phase5", "link_eligibility"),
        ]
    )


def test_a_phone_order_prices_twice_and_logs_one_contract_line(
    app, db, sample_product, operator_auth_headers, shadow_on, monkeypatch
):
    ali = person(app, db, "+998901120006")
    calls, real = [], CorporateContractService.contract_for_delivery

    def counted(self, *args, **kwargs):
        calls.append(args)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(CorporateContractService, "contract_for_delivery", counted)
    body = {
        "client_id": ali.user.id,
        "items": [{"product_id": sample_product.id, "quantity": 2}],
        "delivery_address_id": ali.address.id,
        "payment_method": "cash",
        "delivery_notes": None,
    }
    response, lines = _drive(
        app, lambda c: c.post("/api/v1/staff/operator/orders", json=body, headers=operator_auth_headers)
    )
    assert response.status_code == 201, response.get_json()
    assert len(calls) >= 2
    assert [line["site"] for line in lines if line["decision"] == "contract_for_delivery"] == ["contract_for_delivery"]


def test_the_address_change_options_record_the_place_cod_check(app, db, sample_product, admin_claim_headers, shadow_on):
    ali = person(app, db, "+998901120007")
    placed = post_order(
        app, ali.headers, product_id=sample_product.id, address_id=ali.address.id, payment_method="cash"
    )
    assert placed.status_code == 201, placed.get_json()
    customer_kind_shadow.flush()  # the order's own lines
    work = extra_address(ali.user, "Work")
    url = f"/api/v1/admin/orders/{placed.get_json()['data']['order']['id']}/address-options"
    response, lines = _drive(app, lambda c: c.get(url, headers=admin_claim_headers))
    assert response.status_code == 200, response.get_json()
    assert [
        (line["site"], line["match"])
        for line in lines
        if (line["decision"], line["address_id"]) == ("cod_exempt", work.id)
    ] == [("place_cod_capped", True)]


def test_the_flush_after_a_refused_order_writes_nothing(app, db, sample_product, shadow_on):
    user, _ = make_workplace(db)
    make_contract(db, user, sample_product)
    home = extra_address(user, "Home")
    with captured_records(SHADOW_LOGGER) as records:
        refused = post_order(
            app,
            customer_headers(app, user),
            product_id=sample_product.id,
            address_id=home.id,
            payment_method="business_account",
        )
        assert refused.status_code == 400, refused.get_json()
        before = every_row(db)
        with forbid_commit(db):
            customer_kind_shadow.flush()
    assert every_row(db) == before
    assert shadow_lines(records) != []


def test_the_daily_billing_job_logs_when_its_task_context_closes(
    app, db, sample_product, celery_app_module, monkeypatch  # noqa: F811 -- the imported fixture
):
    # A Celery app built for THIS app, as test_auto_assign_retry_releases_lock_pg.py:151-152 does; the test puts the
    # module's `_flask_app` back.
    monkeypatch.setattr(celery_app_module, "_flask_app", celery_app_module._flask_app)
    celery = celery_app_module.make_celery(app)
    task = celery.tasks[DAILY_BILLING]
    assert isinstance(task, celery.Task)  # the ContextTask: one app context per run
    monkeypatch.setitem(app.config, SETTING_KEY, True)
    ali, day = person(app, db, "+998901120008"), due_through(local_date())
    subscription = Subscription(
        user_id=ali.user.id,
        name="Water",
        status=SubscriptionStatus.ACTIVE,
        frequency=SubscriptionFrequency.WEEKLY,
        delivery_day_of_week=day.weekday(),
        delivery_address_id=ali.address.id,
        payment_method=PaymentMethod.CASH,
        billing_amount=Decimal("30000.00"),
        start_date=get_utc_now(),
        next_delivery_date=day,
    )
    db.session.add(subscription)
    db.session.flush()
    db.session.add(
        SubscriptionItem(
            subscription_id=subscription.id,
            product_id=sample_product.id,
            quantity=2,
            unit_price=sample_product.base_price,
            total_price=sample_product.base_price * 2,
        )
    )
    db.session.commit()
    with captured_records(SHADOW_LOGGER) as records:
        result = task()
    assert result["successful"] == 1, result
    assert ORDER_DECISIONS <= {line["decision"] for line in shadow_lines(records)}


def test_every_recorded_decision_is_known_and_each_decision_has_a_site():
    seen = set()
    for path in Path(business_app.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            func = getattr(node, "func", None)
            if (
                isinstance(node, ast.Call)
                and isinstance(func, ast.Attribute)
                and func.attr == "record"
                and getattr(func.value, "id", None) == "customer_kind_shadow"
            ):
                seen.add(node.args[0].value)
    assert seen == set(DECISIONS)
