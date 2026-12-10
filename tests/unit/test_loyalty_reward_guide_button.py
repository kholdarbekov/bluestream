"""The "AquaCoins earned" Telegram message carries the Aqua Club "📖 How it works" button.

Customers who never opened Aqua Club asked "what is AquaCoin?" on receiving the award message, so the
message itself links the public loyalty guide, with the very button (label, emoji, URL) the Aqua Club menu shows.

Drives the REAL path an award takes: `LoyaltyService.award_points` -> the enqueued
`send_loyalty_notification_task` (its body, run in-process) -> `send_loyalty_notification` -> `send_notification`
-> `_send_telegram_notification`. Only the outbound `requests.post` is faked (tests/notification_send_fakes.py).
"""

from unittest.mock import patch

import pytest

from business_app.models.loyalty import LoyaltyProgram
from business_app.models.translation import Translation
from business_app.services.loyalty_service import LoyaltyService
from business_app.tasks.notification_tasks import send_loyalty_notification_task
from business_app.utils.constants import LoyaltyActionType
from shared.website_links import LOYALTY_GUIDE_BUTTON_KEY
from tests.notification_send_fakes import live_send_path

# The seeded label (scripts/seed_backend_translations.py), the one the bot's Aqua Club menu reads.
GUIDE_LABEL = {"en": "How it works", "uz": "Qanday ishlaydi", "ru": "Как это работает"}
GUIDE_URL = {
    "uz": "https://aqua-element.uz/loyalty-guide",
    "ru": "https://aqua-element.uz/loyalty-guide?lang=ru",
    "en": "https://aqua-element.uz/loyalty-guide?lang=en",
}


@pytest.fixture
def live_send(app, monkeypatch):
    with live_send_path(
        app, monkeypatch, bot_url="https://t.me/aqua_test_bot", extra_config={"TELEGRAM_BOT_TOKEN": "test-token"}
    ) as post_mock:
        yield post_mock


@pytest.fixture
def telegram_member(db, sample_user):
    """A bot-connected customer, a loyalty program to award from, and the seeded button label."""
    db.session.add(
        LoyaltyProgram(
            name="Default Program", is_active=True, is_default=True, uzs_per_point=250, points_expiry_days=365
        )
    )
    for language, value in GUIDE_LABEL.items():
        db.session.add(
            Translation(key=LOYALTY_GUIDE_BUTTON_KEY, language=language, value=value, category="telegram", is_active=True)
        )
    sample_user.telegram_id = "830000001"
    sample_user.is_bot_active = True
    db.session.commit()
    return sample_user


def _award_and_deliver(user, points=40):
    """Award `points` for a purchase and run what the award enqueued, as the Celery worker would."""
    enqueued = []
    with patch(
        "business_app.tasks.notification_tasks.send_loyalty_notification_task.delay",
        side_effect=lambda *args: enqueued.append(args),
    ):
        LoyaltyService().award_points(user.id, points, "Purchase", LoyaltyActionType.PURCHASE, commit=True)
    assert [args[1] for args in enqueued] == ["earned"]
    for args in enqueued:
        send_loyalty_notification_task.run(*args)


@pytest.mark.unit
@pytest.mark.parametrize("language", ["uz", "ru", "en"])
def test_coins_earned_message_carries_the_how_it_works_button(
    db, telegram_member, live_send, monkeypatch, language
):
    monkeypatch.setenv("COMPANY_WEBSITE", "https://aqua-element.uz")
    telegram_member.preferred_language = language
    db.session.commit()

    _award_and_deliver(telegram_member)

    assert live_send.call_count == 1
    payload = live_send.call_args.kwargs["json"]
    assert live_send.call_args.args[0] == "https://api.telegram.org/bottest-token/sendMessage"
    assert payload["chat_id"] == "830000001"
    assert "40" in payload["text"]
    assert payload["reply_markup"] == {
        "inline_keyboard": [[{"text": f"📖 {GUIDE_LABEL[language]}", "url": GUIDE_URL[language]}]]
    }


@pytest.mark.unit
def test_on_a_non_public_site_the_message_is_sent_without_the_button(db, telegram_member, live_send, monkeypatch):
    """Telegram refuses a localhost URL button and with it the whole message, so the coins news goes out plain."""
    monkeypatch.setenv("COMPANY_WEBSITE", "http://localhost:5000")

    _award_and_deliver(telegram_member)

    assert live_send.call_count == 1
    payload = live_send.call_args.kwargs["json"]
    assert "40" in payload["text"]
    assert "reply_markup" not in payload


@pytest.mark.unit
def test_other_aquacoins_messages_stay_plain(db, telegram_member, live_send, monkeypatch):
    """Only the award message carries the button; e.g. the coins-expired notice is unchanged."""
    monkeypatch.setenv("COMPANY_WEBSITE", "https://aqua-element.uz")

    send_loyalty_notification_task.run(telegram_member.id, "points_expired", {"points": 10, "balance": 90})

    assert live_send.call_count == 1
    assert "reply_markup" not in live_send.call_args.kwargs["json"]
