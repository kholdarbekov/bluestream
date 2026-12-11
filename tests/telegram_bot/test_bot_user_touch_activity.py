"""`BotUserRepository.touch_activity`: stamp the customer's last bot interaction and nothing else (spec 2026-12-10)."""

import pytest

from database import BotUserRepository
from ptb_harness import DEFAULT_USER_ID, FakeDatabase

pytestmark = pytest.mark.anyio


class RecordingDatabase(FakeDatabase):
    def __init__(self):
        super().__init__()
        self.writes = []

    async def execute(self, query, *args):
        self.writes.append((" ".join(query.split()), args))
        return await super().execute(query, *args)


async def test_touch_activity_stamps_last_bot_interaction_and_nothing_else():
    database = RecordingDatabase()
    await BotUserRepository(database).touch_activity(DEFAULT_USER_ID)
    assert database.writes == [
        ("UPDATE users SET last_bot_interaction = CURRENT_TIMESTAMP WHERE telegram_id = $1", (str(DEFAULT_USER_ID),))
    ]
