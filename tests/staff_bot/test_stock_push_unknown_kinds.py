"""A word a newer backend sends that this bot has no sentence for (O21b): a load kind, a count kind, a transfer status
or a case kind reads its family's neutral `<prefix>.unknown` line, with the same placeholders filled, never another
member's sentence (before: the first member's, so an unknown load read "the office loaded").

The pushes are the backend's own (recorded by `tests/staff_bot/test_webhook_stock_event.py`'s scenarios through the
real routes), with only the word replaced by "mystery", and they reach the driver through the real
`/internal/stock-event` door. The 🚚 screen reads the real `GET /staff/stock/mine` answer with its case kind replaced.
The copy is the seed's uz table; the expected texts are literals.
"""

from __future__ import annotations

import pytest

from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `aziz`, `bobur`, `pump`, `van`, ...)
    aziz,
    bobur,
    mine,
    pump,
    put_on_van,
    slack,
    trip_on_van,
    van,
    van_stock_clock,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import big  # noqa: F401  (fixture)
from tests.staff_bot.test_staff_bottle_flows_dispatcher import build_driver, sign_in
from tests.staff_bot.test_van_stock_screen_journey import copy_table as every_staff_string
from tests.staff_bot.test_webhook_stock_event import (  # noqa: F401  (`_webhook_secret` autouse; `other`, `world`)
    _counted,
    _sent,
    _webhook_secret,
    a_load,
    a_short_count,
    an_outcome,
    body_for,
    other,
    post,
    stock_door,
    world,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

MINE = "/api/v1/staff/stock/mine"


def _mystery(payload: dict, field: str) -> dict:
    return {**payload, field: "mystery"}


PUSHES = {
    "load_recorded": (
        lambda w: _mystery(a_load(w), "kind"),
        "🚚 Malika Menejer Damas 01A123BC uchun tovar yozdi\n• Ko'tarish dastagi ×3\n• Qo'l nasosi ×2\nTo'g'rimi?",
    ),
    "count_recorded": (
        lambda w: _mystery(a_short_count(w).count, "kind"),
        "🔢 Malika Menejer Damas 01A123BCni sanadi (19.11 12:00)\n• Ko'tarish dastagi: 5\n• Qo'l nasosi: 2 (qaydda 3)",
    ),
    "transfer_outcome": (
        lambda w: _mystery(an_outcome(w), "status"),
        "🚚 O'tkazma Aziz → Bobur: holati yangilandi\n• Qo'l nasosi: berildi 2, sanaldi 1",
    ),
}


@pytest.mark.parametrize("event", sorted(PUSHES))
async def test_unknown_kinds_read_their_neutral_line(monkeypatch, world, event):
    scenario, expected = PUSHES[event]
    payload = scenario(world)

    async with stock_door(monkeypatch, language="uz") as door:
        assert await post(door, body_for(event, payload)) == 200

    assert [call.text for call in _sent(door)] == [expected]


async def test_an_unknown_case_kind_reads_the_screens_neutral_line(monkeypatch, world):
    """The 🚚 screen's case line: a 16.11 count found 2 pumps of 3 (a van_short case of 1), published as "mystery"."""
    w = world
    w.clock.set_local(2026, 11, 16, 18, 0)
    trip_on_van(w.db, w.aziz, w.van)
    put_on_van(w.db, w.van, w.pump, 3)
    _counted(w, [(w.pump, 2)])
    published = mine(w.client, w.app, w.aziz)
    cases = published["cases_needing_explanation"]
    assert [case["kind"] for case in cases] == ["van_short"]
    case_id = cases[0]["case_id"]
    cases[0]["kind"] = "mystery"
    harness = await build_driver(monkeypatch, language="uz", translations=every_staff_string())
    harness.backend.route("GET", MINE, lambda _call: published)
    updates, _labels = await sign_in(harness)

    await harness.send(updates.tap("staff_van_stock"))

    screen = harness.telegram.last_shown()
    assert screen.text.split("\n")[-1] == "⚠️ 16.11: Qo'l nasosi ×1 — izoh kerak"
    assert screen.callback_data()[0] == f"stock_case_explain_{case_id}"
