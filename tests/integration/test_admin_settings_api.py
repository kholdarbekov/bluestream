"""The admin Settings API (spec 2026-12-13 §5-§6), driven the way the admin UI drives it, and the real consumers of
the saved values: the order quote refuses/accepts by the admin's minimum, `current_app.config` serves the override,
the restart-bound setting names its service, the audit row carries before/after unredacted.
"""

import os

import pytest
from flask import current_app
from flask_jwt_extended import create_access_token

from business_app.models.app_setting import AppSetting
from business_app.models.audit import AuditEventType, AuditLog
from shared import business_config
from shared.enums import UserStatus
from shared.settings import GROUPS, REGISTRY, SettingDef, get_setting

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
CLIENT = "/api/v1/admin/settings/client"
QUOTE = "/api/v1/orders/cart/estimate"

FLOAT_BOUNDED = SettingDef(
    key="TEST_FEE_RATIO", group="orders", section="test", type="float", default=lambda: 1.5,
    label="Test ratio", description="A bounded float test setting.", min=0, max=10,
)

RESTART_BOUND = SettingDef(
    key="TEST_STAFF_BOT_PAGE_SIZE", group="bots", section="test", type="int", default=lambda: 5,
    label="Test page size", description="A restart-bound test setting.", min=1, max=50,
    apply="restart", restart_services=("staff_bot",), services=("staff_bot",),
)


def _end_after_start(value, effective):
    return None if value > effective["TEST_WINDOW_START"] else "Must be after the window start"


WINDOW_START = SettingDef(
    key="TEST_WINDOW_START", group="orders", section="test", type="time_hhmm", default=lambda: "09:00",
    label="Test window start", description="A start time another setting's rule reads.",
)

WINDOW_END = SettingDef(
    key="TEST_WINDOW_END", group="orders", section="test", type="time_hhmm", default=lambda: "18:00",
    label="Test window end", description="An end time that must stay after the start.",
    validate=_end_after_start, depends_on=("TEST_WINDOW_START",),
)


def _headers(app, user, role=None):
    claims = {"role": role} if role else {}
    with app.app_context():
        token = create_access_token(identity=str(user.id), additional_claims=claims)
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


@pytest.fixture
def admin(app, db, admin_user):
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    return _headers(app, admin_user, "admin")


@pytest.fixture
def manager(app, db, manager_user):
    manager_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    return _headers(app, manager_user, "manager")


def _client(app):
    return app.test_client(use_cookies=False)


def _patch(app, headers, changes):
    return _client(app).patch(SETTINGS, json={"changes": changes}, headers=headers)


def _rows(app, headers):
    response = _client(app).get(SETTINGS, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return {row["key"]: row for row in response.get_json()["data"]["settings"]}


def _quote(app, user, address, product, quantity):
    """The bot's and the website's quote, with the body they send."""
    return _client(app).post(
        QUOTE,
        headers=_headers(app, user),
        json={
            "items": [{"product_id": product.id, "quantity": quantity}],
            "payment_method": "cash",
            "delivery_address_id": address.id,
        },
    )


def test_the_page_lists_every_group_and_setting_with_its_default_and_source(app, db, admin):
    response = _client(app).get(SETTINGS, headers=admin)

    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.get_json()["data"]
    assert [group["id"] for group in data["groups"]] == [group.id for group in GROUPS]
    orders = next(group for group in data["groups"] if group["id"] == "orders")
    assert {"slug": "time_slots", "label": "Delivery time slots", "path": "/delivery-time-slots"} in orders[
        "related_pages"
    ]
    rows = {row["key"]: row for row in data["settings"]}
    minimum = rows["MIN_ORDER_AMOUNT"]
    assert minimum["group"] == "orders" and minimum["type"] == "int" and minimum["unit"] == "UZS"
    assert minimum["default_value"] == business_config.MIN_ORDER_AMOUNT
    assert minimum["effective_value"] == business_config.MIN_ORDER_AMOUNT
    assert minimum["override_value"] is None and minimum["updated_by"] is None
    assert minimum["source"] == ("environment" if "MIN_ORDER_AMOUNT" in os.environ else "default")
    assert minimum["apply"] == "live" and minimum["min"] == 0
    # A FLASK_CONFIG default is the config class's own value.
    assert rows["COMPANY_PHONE"]["default_value"] == app.config["COMPANY_PHONE"]
    sweep = rows["SCHEDULED_RELEASE_SWEEP_MINUTES"]
    # Beat restarts itself on a change (beat_reload; tests/integration/test_beat_settings_reload.py): live.
    assert (sweep["apply"], sweep["restart_services"]) == ("live", [])


def test_a_refused_save_names_each_bad_key_and_writes_nothing(app, db, admin):
    response = _patch(
        app,
        admin,
        {
            "MIN_ORDER_AMOUNT": "twenty",
            "SCHEDULED_RELEASE_SWEEP_MINUTES": 0,
            "NO_SUCH_SETTING": 1,
            "COMPANY_PHONE": "+998 71 200 00 00",
        },
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    body = response.get_json()
    assert body["data"]["error_code"] == "SETTINGS_INVALID"
    assert body["data"]["errors"] == {
        "MIN_ORDER_AMOUNT": "Must be a whole number",
        "SCHEDULED_RELEASE_SWEEP_MINUTES": "Must be at least 1",
        "NO_SUCH_SETTING": "Unknown setting",
    }
    assert AppSetting.query.count() == 0       # all or nothing: the valid COMPANY_PHONE was not saved either
    assert _client(app).patch(SETTINGS, json={"changes": {}}, headers=admin).status_code == 400


def test_the_saved_minimum_is_the_one_the_order_quote_enforces(app, db, admin, admin_user, sample_user, user_address,
                                                               sample_product):
    # 2 x 15 000 = 30 000 clears today's 20 000 floor.
    assert _quote(app, sample_user, user_address, sample_product, 2).status_code == 200

    saved = _patch(app, admin, {"MIN_ORDER_AMOUNT": 50000})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["changed"] == ["MIN_ORDER_AMOUNT"]
    assert saved.get_json()["data"]["restart_required"] == []

    refused = _quote(app, sample_user, user_address, sample_product, 2)
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["error_code"] == "ORDER_MIN_AMOUNT"
    assert refused.get_json()["details"]["min_amount"] == 50000.0
    # The bots' and validators' read, and the Flask config overlay, all say the same.
    assert get_setting("MIN_ORDER_AMOUNT") == 50000
    assert current_app.config["MIN_ORDER_AMOUNT"] == 50000

    assert _patch(app, admin, {"MIN_ORDER_AMOUNT": 10000}).status_code == 200
    assert _quote(app, sample_user, user_address, sample_product, 1).status_code == 200   # 15 000 >= 10 000

    row = _rows(app, admin)["MIN_ORDER_AMOUNT"]
    assert (row["override_value"], row["effective_value"], row["source"]) == (10000, 10000, "override")
    assert row["updated_by"] == admin_user.full_name and row["updated_at"]

    reset = _client(app).post(RESET, json={"keys": ["MIN_ORDER_AMOUNT"]}, headers=admin)
    assert reset.status_code == 200, reset.get_data(as_text=True)
    assert AppSetting.query.get("MIN_ORDER_AMOUNT") is None
    assert _quote(app, sample_user, user_address, sample_product, 1).status_code == 400   # back to 20 000
    assert _rows(app, admin)["MIN_ORDER_AMOUNT"]["override_value"] is None


def test_every_save_and_reset_writes_one_unredacted_audit_row(app, db, admin, admin_user):
    phone_before = app.config["COMPANY_PHONE"]
    assert _patch(app, admin, {"MIN_ORDER_AMOUNT": 50000, "COMPANY_PHONE": "+998 71 200 00 00"}).status_code == 200
    assert _client(app).post(RESET, json={"keys": ["MIN_ORDER_AMOUNT"]}, headers=admin).status_code == 200
    again = _client(app).post(RESET, json={"keys": ["MIN_ORDER_AMOUNT"]}, headers=admin)   # nothing left to reset
    assert again.status_code == 200 and again.get_json()["data"]["changed"] == []

    saved, reset = AuditLog.query.filter_by(event_type=AuditEventType.SETTINGS_CHANGED).order_by(AuditLog.id).all()
    assert (saved.action, saved.user_id, saved.resource_type) == ("update_settings", admin_user.id, "app_settings")
    # Registry order (company before orders), whatever order the JSON had; a list of rows, never a dict keyed by
    # setting name (the audit sanitizer would redact a name containing "key", "token" or "secret").
    assert saved.old_values == [
        {"setting": "COMPANY_PHONE", "before": phone_before},
        {"setting": "MIN_ORDER_AMOUNT", "before": business_config.MIN_ORDER_AMOUNT},
    ]
    assert saved.new_values == [
        {"setting": "COMPANY_PHONE", "after": "+998 71 200 00 00"},
        {"setting": "MIN_ORDER_AMOUNT", "after": 50000},
    ]
    assert reset.action == "reset_settings"
    assert reset.old_values == [{"setting": "MIN_ORDER_AMOUNT", "before": 50000}]
    assert reset.new_values == [{"setting": "MIN_ORDER_AMOUNT", "after": business_config.MIN_ORDER_AMOUNT}]


def test_the_config_overlay_serves_the_override_and_leaves_everything_else_alone(app, db, admin, monkeypatch):
    monkeypatch.setitem(app.config, "COMPANY_PHONE", "+998 00 000 0000")
    assert current_app.config["COMPANY_PHONE"] == "+998 00 000 0000"      # no override: the dict value, as today

    assert _patch(app, admin, {"COMPANY_PHONE": "+998 71 200 00 00"}).status_code == 200

    assert current_app.config["COMPANY_PHONE"] == "+998 71 200 00 00"
    assert current_app.config.get("COMPANY_PHONE") == "+998 71 200 00 00"
    assert get_setting("COMPANY_PHONE") == "+998 71 200 00 00"
    # A real per-request reader: the public site's footer and header.
    assert "+998 71 200 00 00" in _client(app).get("/contact").get_data(as_text=True)


@pytest.mark.parametrize("phone", ["", "   ", "call me maybe", "+998 00 000 0000"])
def test_a_blank_or_unreal_company_phone_is_refused_and_the_public_pages_keep_theirs(app, db, admin, phone):
    before = app.config["COMPANY_PHONE"]

    response = _patch(app, admin, {"COMPANY_PHONE": phone})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"] == {"COMPANY_PHONE": "Must be a phone number such as +998 71 200 00 00"}
    assert AppSetting.query.count() == 0
    assert get_setting("COMPANY_PHONE") == before
    contact = _client(app).get("/contact")
    assert contact.status_code == 200
    assert 'href="tel:"' not in contact.get_data(as_text=True)


@pytest.mark.parametrize("body", ['{"changes": {"TEST_FEE_RATIO": NaN}}', '{"changes": {"TEST_FEE_RATIO": "nan"}}',
                                  '{"changes": {"TEST_FEE_RATIO": Infinity}}'])
def test_a_non_finite_number_is_refused_on_its_key_not_a_server_error(app, db, admin, monkeypatch, body):
    monkeypatch.setitem(REGISTRY, FLOAT_BOUNDED.key, FLOAT_BOUNDED)

    response = _client(app).patch(SETTINGS, data=body, headers=admin)

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"] == {"TEST_FEE_RATIO": "Must be a number"}
    assert AppSetting.query.count() == 0


def test_a_restart_bound_setting_names_the_services_to_restart_only_when_it_changes(app, db, admin, monkeypatch):
    # No restart-bound def is registered today (the beat-bound sweep restarts beat itself), so register one here.
    monkeypatch.setitem(REGISTRY, RESTART_BOUND.key, RESTART_BOUND)

    first = _patch(app, admin, {RESTART_BOUND.key: 10})
    assert first.status_code == 200, first.get_data(as_text=True)
    assert first.get_json()["data"]["restart_required"] == ["staff_bot"]
    assert get_setting(RESTART_BOUND.key) == 10      # what the bot reads when it restarts

    again = _patch(app, admin, {RESTART_BOUND.key: 10})
    assert again.get_json()["data"]["restart_required"] == []


def test_only_an_active_admin_reads_or_writes(app, db, admin_user, manager, sample_user):
    assert _client(app).get(SETTINGS, headers=manager).status_code == 403
    assert _patch(app, manager, {"MIN_ORDER_AMOUNT": 1}).status_code == 403
    assert _client(app).post(RESET, json={"keys": ["MIN_ORDER_AMOUNT"]}, headers=manager).status_code == 403
    assert _client(app).get(SETTINGS, headers=_headers(app, sample_user)).status_code == 403

    admin_user.status = UserStatus.INACTIVE.value
    db.session.commit()
    assert _patch(app, _headers(app, admin_user, "admin"), {"MIN_ORDER_AMOUNT": 1}).status_code == 403
    assert AppSetting.query.count() == 0


def test_the_permission_flag_follows_the_route_guard(app, db, admin, manager):
    flags = _client(app).get("/api/v1/auth/permissions", headers=admin).get_json()["data"]
    assert flags["can_manage_settings"] is True
    flags = _client(app).get("/api/v1/auth/permissions", headers=manager).get_json()["data"]
    assert flags["can_manage_settings"] is False


def test_the_client_constants_are_read_by_any_admin_ui_role_but_not_a_customer(app, db, manager, sample_user):
    response = _client(app).get(CLIENT, headers=manager)
    assert response.status_code == 200, response.get_data(as_text=True)
    # Exactly the client=True defs, each at its effective value (e.g. orders CHECKOUT_WINDOWS for the order forms).
    published = {key: d.to_json(get_setting(key)) for key, d in REGISTRY.items() if d.client}
    assert "CHECKOUT_WINDOWS" in published
    assert response.get_json()["data"] == published
    assert _client(app).get(CLIENT, headers=_headers(app, sample_user, "customer")).status_code == 403


def test_a_bad_env_value_on_one_setting_does_not_block_saving_another(app, db, admin, monkeypatch):
    # A blank COMPANY_PHONE in .env fails its own rule, but only a save of COMPANY_PHONE runs that rule.
    monkeypatch.setitem(app.config, "COMPANY_PHONE", "")

    saved = _patch(app, admin, {"MIN_ORDER_AMOUNT": 50000})

    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert get_setting("MIN_ORDER_AMOUNT") == 50000
    refused = _patch(app, admin, {"COMPANY_PHONE": ""})
    assert refused.status_code == 400
    assert refused.get_json()["data"]["errors"] == {"COMPANY_PHONE": "Must be a phone number such as +998 71 200 00 00"}
    fixed = _patch(app, admin, {"COMPANY_PHONE": "+998 71 200 00 00"})
    assert fixed.status_code == 200, fixed.get_data(as_text=True)


def test_a_rule_re_runs_when_a_key_it_depends_on_is_saved_or_reset(app, db, admin, monkeypatch):
    monkeypatch.setitem(REGISTRY, WINDOW_START.key, WINDOW_START)
    monkeypatch.setitem(REGISTRY, WINDOW_END.key, WINDOW_END)

    # Saving only the start past today's 18:00 end: the END rule runs and names END.
    refused = _patch(app, admin, {"TEST_WINDOW_START": "19:00"})
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["errors"] == {"TEST_WINDOW_END": "Must be after the window start"}
    assert AppSetting.query.count() == 0

    # Both together, consistent: saved.
    assert _patch(app, admin, {"TEST_WINDOW_START": "06:00", "TEST_WINDOW_END": "08:00"}).status_code == 200
    assert (get_setting("TEST_WINDOW_START"), get_setting("TEST_WINDOW_END")) == ("06:00", "08:00")

    # Resetting the start back to 09:00 would leave the saved 08:00 end before it: refused, nothing deleted.
    reset = _client(app).post(RESET, json={"keys": ["TEST_WINDOW_START"]}, headers=admin)
    assert reset.status_code == 400, reset.get_data(as_text=True)
    assert reset.get_json()["data"]["errors"] == {"TEST_WINDOW_END": "Must be after the window start"}
    assert get_setting("TEST_WINDOW_START") == "06:00"

    # Resetting both returns to the consistent defaults.
    both = _client(app).post(RESET, json={"keys": ["TEST_WINDOW_START", "TEST_WINDOW_END"]}, headers=admin)
    assert both.status_code == 200, both.get_data(as_text=True)
    assert (get_setting("TEST_WINDOW_START"), get_setting("TEST_WINDOW_END")) == ("09:00", "18:00")
