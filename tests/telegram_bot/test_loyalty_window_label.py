"""The customer bot's loyalty screen names the tier window the backend publishes (owner decision 31, 2026-12-14).

`GET /api/v1/loyalty/points` publishes `qualifying_window` (`tier_window_period`: 12 months for the 365-day window,
else the days), the period its `qualifying_points` covers; the screen labels the figure with it instead of a fixed
"Last 12 months". Driven through the real Application (PTB dispatcher harness) with the seeded copy, so a key, a
placeholder or a plural form the seed lacks shows up as a humanised key here, as it would for a customer. The
backend's side of the contract is pinned in tests/integration/test_engagement_segment_loyalty_settings.py.
"""

import pytest

from tests.telegram_bot.ptb_harness import build_bot_harness  # first: it puts telegram_bot's `config` on the path
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS  # noqa: E402,I001

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

POINTS = "/api/v1/loyalty/points"
REWARDS = "/api/v1/loyalty/rewards"

# Every seeded loyalty-screen row, in every language, as the bot's i18n table holds it.
TRANSLATIONS = {
    (language, key): copy[language]
    for key, copy in BACKEND_TRANSLATIONS.items()
    if key.startswith("telegram.loyalty.") or key in ("telegram.menu.loyalty",)
    for language in ("en", "uz", "ru")
}


async def _qualifying_line(monkeypatch, language, window):
    bot = await build_bot_harness(monkeypatch, translations=TRANSLATIONS)
    bot.database.user["preferred_language"] = language
    bot.backend.route(
        "GET", POINTS,
        lambda _call: {"data": {"current_balance": 40, "qualifying_points": 3488, "qualifying_window": window}},
    )
    bot.backend.route("GET", REWARDS, lambda _call: {"data": {"rewards": []}})

    await bot.send(bot.updates().tap("menu_loyalty"))

    texts = [call.text for call in bot.telegram.shown if call.text and "3488" in call.text]
    assert texts, f"the loyalty screen was not shown: {[c.text for c in bot.telegram.shown]}"
    (line,) = [line for line in texts[-1].splitlines() if "3488" in line]
    return line.removeprefix("📈 ").split(": ")[0]


@pytest.mark.parametrize(
    "window, labels",
    [
        # The 365-day window: the wording the screen has always had.
        ({"count": 12, "unit": "months"}, ("Last 12 months", "So'nggi 12 oy", "За последние 12 месяцев")),
        ({"count": 90, "unit": "days"}, ("Last 90 days", "So'nggi 90 kun", "За последние 90 дней")),
        ({"count": 31, "unit": "days"}, ("Last 31 days", "So'nggi 31 kun", "За последний 31 день")),
        ({"count": 32, "unit": "days"}, ("Last 32 days", "So'nggi 32 kun", "За последние 32 дня")),
    ],
)
async def test_the_screen_labels_the_figure_with_the_published_window(monkeypatch, window, labels):
    shown = tuple([await _qualifying_line(monkeypatch, language, window) for language in ("en", "uz", "ru")])

    assert shown == labels
