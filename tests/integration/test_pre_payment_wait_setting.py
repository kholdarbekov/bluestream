"""Settings > Payments > Fiscalization: PRE_PAYMENT_UTILISATION_WAIT_SECONDS, driven the way the admin UI drives it.

The admin saves the wait with `PATCH /api/v1/admin/settings`; the customer's checkout (`POST /api/v1/orders/` on Click,
the body the website's checkout sends) then answers `payment_ready_in_seconds`, the one number the bot and the website
wait on before they show the Click link. With no override row it is the config value (45 s), as before.

Only external I/O is mocked: the Click link and the Tax Committee pre-utilisation.
"""

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.app_setting import AppSetting
from shared.enums import UserStatus
from tests.integration.test_customer_order_actions_fixtures import (  # noqa: F401  (fixtures)
    CLICK_URL,
    cups,
    every_day_slot,
    world,
)
from tests.integration.test_my_subscriptions_page import seeded  # noqa: F401  (autouse fixture)
from tests.integration.test_web_payment_return_pages import _place, _pre_utilisation

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
KEY = "PRE_PAYMENT_UTILISATION_WAIT_SECONDS"


@pytest.fixture(autouse=True)
def click_link():
    with patch(
        "business_app.services.payment_service.PaymentService.create_payment_link",
        lambda self, payment_id, **_: {"payment_url": CLICK_URL},
    ):
        yield


@pytest.fixture
def admin(app, db, admin_user):
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _wait_on_a_slow_click_checkout(world) -> int:
    """The seconds a Click checkout whose codes were just utilised (pool did not cover it) tells the client to wait."""
    with _pre_utilisation({"utilised_at": datetime.now(UTC), "fast_path": False}):
        response = _place(world)
    assert response.status_code == 201, response.get_json()
    return response.get_json()["data"]["payment_ready_in_seconds"]


def test_with_no_override_the_checkout_waits_the_config_value(app, world):
    assert AppSetting.query.filter_by(key=KEY).count() == 0
    expected = dict(app.config)[KEY]                # the config class's own value (env, else 45)
    assert expected == 45
    assert expected - 1 <= _wait_on_a_slow_click_checkout(world) <= expected


@pytest.mark.parametrize("saved", [120, 0])
def test_the_saved_wait_is_what_the_checkout_tells_the_client(app, world, admin, saved):
    response = app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": {KEY: saved}}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)

    assert max(saved - 1, 0) <= _wait_on_a_slow_click_checkout(world) <= saved


def test_a_reset_returns_the_checkout_to_todays_wait(app, world, admin):
    client = app.test_client(use_cookies=False)
    assert client.patch(SETTINGS, json={"changes": {KEY: 90}}, headers=admin).status_code == 200
    assert client.post(RESET, json={"keys": [KEY]}, headers=admin).status_code == 200

    assert 44 <= _wait_on_a_slow_click_checkout(world) <= 45


def test_a_fast_path_checkout_never_waits_whatever_is_saved(app, world, admin):
    response = app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": {KEY: 90}}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)

    with _pre_utilisation({"utilised_at": datetime.now(UTC), "fast_path": True}):
        placed = _place(world)
    assert placed.status_code == 201, placed.get_json()
    assert placed.get_json()["data"]["payment_ready_in_seconds"] == 0


# Above 120 s the customer bot would hold one of its shared update slots for too long (telegram_bot/bot.py).
@pytest.mark.parametrize("bad", [-1, 121])
def test_a_wait_outside_0_to_120_seconds_is_refused(app, db, admin, bad):
    response = app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": {KEY: bad}}, headers=admin)
    assert response.status_code == 400, response.get_data(as_text=True)
    assert KEY in response.get_json()["data"]["errors"]
    assert AppSetting.query.count() == 0
