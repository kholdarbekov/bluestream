"""`BotUserRepository`'s quantity-screen window: which screen a typed number answers.

The window is a ROUTING HINT that lives beside whatever prompt the customer has
armed, not in the single ``awaiting_input`` slot. So:

* recording it must not disarm "Report an issue" (or any other prompt);
* arming or disarming another prompt must not wipe it;
* closing it touches nothing else.

Also the arm/disarm contract every preserved key relies on (moved here from the
deleted ``test_address_draft_store.py``, whose draft is gone, spec 2026-12-08 §5).

Local fixtures: the harness's ``FakeDatabase`` behind the real repository, so the
real read-modify-write SQL path runs.
"""

import json

import pytest

from database import BotUserRepository
from ptb_harness import DEFAULT_USER_ID, FakeDatabase

pytestmark = pytest.mark.anyio

SCREEN = {'product_id': 5, 'message_id': 321, 'shown_at': '2026-09-23T09:00:00+00:00'}


@pytest.fixture
def database() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def repo(database: FakeDatabase) -> BotUserRepository:
    return BotUserRepository(database)


@pytest.fixture
def user_id() -> int:
    return DEFAULT_USER_ID


async def remember(repo, user_id):
    await repo.remember_quantity_screen(
        user_id, product_id=5, message_id=321, shown_at=SCREEN['shown_at'],
    )


async def test_opening_the_screen_leaves_an_armed_issue_report_armed(repo, user_id):
    await repo.arm_awaiting_input(user_id, 'support_message', support_order_id=1042)

    await remember(repo, user_id)

    state = await repo.get_user_state(user_id)
    assert state['awaiting_input'] == 'support_message'
    assert state['support_order_id'] == 1042
    assert state['quantity_screen'] == SCREEN


async def test_arming_and_disarming_another_prompt_keep_the_window(repo, user_id):
    await remember(repo, user_id)

    await repo.arm_awaiting_input(user_id, 'edit_profile_name')
    assert (await repo.get_user_state(user_id))['quantity_screen'] == SCREEN

    await repo.disarm(user_id, 'edit_profile_name')
    assert await repo.get_user_state(user_id) == {'quantity_screen': SCREEN}


async def test_closing_the_window_touches_nothing_else(repo, user_id):
    await repo.arm_awaiting_input(user_id, 'support_message', support_order_id=1042)
    await remember(repo, user_id)

    closed = await repo.forget_quantity_screen(user_id)

    assert closed is True
    assert await repo.get_user_state(user_id) == {
        'awaiting_input': 'support_message', 'support_order_id': 1042,
    }


async def test_closing_a_window_that_is_not_open_writes_nothing(repo, user_id, database):
    writes_before = len(database.executed)

    assert await repo.forget_quantity_screen(user_id) is False
    assert len(database.executed) == writes_before
    assert json.loads(database.user['bot_state']) == {}


# ---------------------------------------------------------------------------
# The arm/disarm contract the window (and every other preserved key) relies on
# ---------------------------------------------------------------------------


async def test_arming_a_new_flow_drops_the_previous_flows_companions(repo, user_id):
    """Only `_PRESERVED_KEYS` survive an arm. A merge-shaped arm would carry a stale `support_order_id` forward,
    and the customer's next message would be prefixed with the OLD order number."""
    await repo.update_user_state(user_id, {
        'awaiting_input': 'support_message', 'support_order_id': 1042, 'quantity_screen': SCREEN,
    })

    await repo.arm_awaiting_input(user_id, 'edit_profile_name')

    assert await repo.get_user_state(user_id) == {'awaiting_input': 'edit_profile_name', 'quantity_screen': SCREEN}


async def test_disarming_a_flow_you_do_not_own_changes_nothing(repo, database, user_id):
    await repo.update_user_state(user_id, {'awaiting_input': 'edit_profile_name', 'quantity_screen': SCREEN})
    writes_before = len(database.executed)

    assert await repo.disarm(user_id, 'support_message') is False

    assert await repo.get_user_state(user_id) == {'awaiting_input': 'edit_profile_name', 'quantity_screen': SCREEN}
    assert len(database.executed) == writes_before, "a not-mine disarm issues no write, not even a timestamp bump"


async def test_a_leftover_address_draft_is_dropped_by_the_next_arm_and_disarm(repo, user_id):
    """Rows written before spec 2026-12-08 §5 may still hold `address_draft`. It is no longer preserved, so the next
    arm (and the disarm after it) rebuilds the document without it; nothing reads it."""
    await repo.update_user_state(user_id, {'address_draft': {'step': 'apartment'}, 'quantity_screen': SCREEN})

    await repo.arm_awaiting_input(user_id, 'support_message', support_order_id=1042)
    assert 'address_draft' not in await repo.get_user_state(user_id)

    await repo.disarm(user_id, 'support_message')
    assert await repo.get_user_state(user_id) == {'quantity_screen': SCREEN}
