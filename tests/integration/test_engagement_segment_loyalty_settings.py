"""The customer-segment thresholds and the two loyalty rules on the admin Settings page (spec 2026-12-13, group
`engagement`), driven for real.

Each test saves through `PATCH /api/v1/admin/settings` with an admin role-claim token, the way the Settings page does,
then runs the consumer: the customer-segment section the daily/weekly report tasks store, the customer's
`GET /api/v1/loyalty/points` and the `/loyalty-guide` page (tier window), and the customer's
`GET /api/v1/loyalty/referral` plus the public `GET /api/public/loyalty.json` feed (the referee's share), and the
tier-downgrade message's Celery task down to the provider POST (the tier window's label). With no rows saved every key
reads today's value; a pair of thresholds that leaves the medium segment empty is refused on save.
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import update

from business_app.frontend.routes import get_loyalty_handbook_context, get_public_loyalty_facts
from business_app.models.app_setting import AppSetting
from business_app.models.loyalty import LoyaltyPoints, LoyaltyProgram, LoyaltyTransaction
from business_app.models.translation import Translation
from business_app.services.analytics_service import AnalyticsService
from business_app.services.loyalty_service import LoyaltyService, referee_bonus_points, tier_qualifying_window_days
from business_app.tasks.notification_tasks import send_loyalty_notification_task
from business_app.utils.constants import LoyaltyActionType, LoyaltyTransactionType
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS, _category_for
from shared import business_config
from shared.constants import DISPLAY_TIMEZONE
from shared.settings import get_setting
from tests.integration.test_admin_settings_api import _patch, _rows, admin  # noqa: F401  (fixture)
from tests.notification_send_fakes import BREVO_URL, live_send_path

pytestmark = pytest.mark.integration

FAR_FUTURE = datetime(2999, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _silence_loyalty_notifications(loyalty_notification_spy):
    return loyalty_notification_spy


@pytest.fixture
def program(db):
    row = LoyaltyProgram(name="Aqua Club", is_active=True, is_default=True, referral_bonus=500)
    db.session.add(row)
    db.session.commit()
    return row


def _client(app):
    return app.test_client(use_cookies=False)


def _saved(app, headers, changes):
    response = _patch(app, headers, changes)
    assert response.status_code == 200, response.get_data(as_text=True)


# ------------------------------------------------------------------------------------------ zero rows


def test_with_nothing_saved_every_key_reads_todays_value(app, db, admin, program):  # noqa: F811
    rows = _rows(app, admin)

    for key in ("CUSTOMER_SEGMENT_HIGH_VALUE_UZS", "CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS"):
        today = getattr(business_config, key)
        assert rows[key]["group"] == "engagement", key
        assert (rows[key]["default_value"], rows[key]["effective_value"], get_setting(key)) == (today,) * 3, key
    window = rows["LOYALTY_TIER_QUALIFYING_WINDOW_DAYS"]
    assert (window["default_value"], window["effective_value"], tier_qualifying_window_days()) == (365,) * 3
    share = rows["LOYALTY_REFEREE_BONUS_PERCENT"]
    assert (share["default_value"], share["effective_value"]) == (50, 50)
    # 50 % rounded down is the old `// 2` for every bonus, odd ones included.
    assert [referee_bonus_points(bonus) for bonus in (0, 1, 25, 50, 51, 500)] == [0, 0, 12, 25, 25, 250]


# ------------------------------------------------------------------------- refused on save


@pytest.mark.parametrize(
    "changes, key, message",
    [
        (
            {"CUSTOMER_SEGMENT_HIGH_VALUE_UZS": 25000},
            "CUSTOMER_SEGMENT_HIGH_VALUE_UZS",
            "The high-value threshold must be greater than the medium-value one (25000 UZS)",
        ),
        # A save of the medium threshold alone re-checks the high one it now reaches.
        (
            {"CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS": 100000},
            "CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS",
            "The high-value threshold must be greater than the medium-value one (100000 UZS)",
        ),
        ({"LOYALTY_TIER_QUALIFYING_WINDOW_DAYS": 7}, "LOYALTY_TIER_QUALIFYING_WINDOW_DAYS", "Must be at least 30"),
        ({"LOYALTY_REFEREE_BONUS_PERCENT": 101}, "LOYALTY_REFEREE_BONUS_PERCENT", "Must be at most 100"),
    ],
)
def test_a_value_out_of_its_rule_is_refused_and_nothing_is_written(app, db, admin, changes, key, message):  # noqa: F811
    response = _patch(app, admin, changes)

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"][key] == message
    assert AppSetting.query.count() == 0


def test_both_thresholds_saved_together_are_checked_together(app, db, admin):  # noqa: F811
    _saved(app, admin, {"CUSTOMER_SEGMENT_HIGH_VALUE_UZS": 300000, "CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS": 150000})

    assert get_setting("CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS") == 150000


# ------------------------------------------------------------------------- the consumers, for real


def _daily_report_segments():
    """The segments the daily and weekly report tasks store (`report_data["sales"]["customer_segments"]`).

    The report's other sections group by func.date(), which SQLite returns as text (Postgres: a date), so the task
    itself cannot run on the test database; this is the section it stores, over the task's own range (last 24 h).
    """
    end = datetime.now(timezone.utc)
    return AnalyticsService()._get_customer_segment_analysis(end - timedelta(days=1), end)


def test_the_saved_thresholds_move_a_customer_between_segments_in_the_daily_report(
    app, db, admin, sample_order  # noqa: F811
):
    # 18 000 UZS spent today: below the 25 000 medium threshold.
    assert _daily_report_segments() == {"high_value": 0, "medium_value": 0, "low_value": 1}

    _saved(app, admin, {"CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS": 15000})
    assert _daily_report_segments() == {"high_value": 0, "medium_value": 1, "low_value": 0}

    _saved(app, admin, {"CUSTOMER_SEGMENT_HIGH_VALUE_UZS": 18000})
    assert _daily_report_segments() == {"high_value": 1, "medium_value": 0, "low_value": 0}


def test_the_saved_tier_window_decides_which_points_count_and_what_the_pages_say(
    app, db, admin, program, sample_user, auth_headers  # noqa: F811
):
    db.session.add(LoyaltyPoints(user_id=sample_user.id, program_id=program.id, total_earned=300, current_balance=300))
    now = datetime.now(timezone.utc)
    for points, age_days in ((100, 20), (200, 120)):
        db.session.add(
            LoyaltyTransaction(
                user_id=sample_user.id,
                transaction_type=LoyaltyTransactionType.EARNED,
                points=points,
                remaining_points=points,
                description="seed",
                expires_at=FAR_FUTURE,
                created_at=now - timedelta(days=age_days),
            )
        )
    db.session.commit()

    def qualifying():
        """The figure and its period, as the customer bot's loyalty screen reads them."""
        response = _client(app).get("/api/v1/loyalty/points", headers=auth_headers)
        assert response.status_code == 200, response.get_data(as_text=True)
        data = response.get_json()["data"]
        return data["qualifying_points"], data["qualifying_window"]

    # Both lots inside today's 365 days, labelled "12 months" as the bot always did.
    assert qualifying() == (300, {"count": 12, "unit": "months"})

    _saved(app, admin, {"LOYALTY_TIER_QUALIFYING_WINDOW_DAYS": 90})

    assert qualifying() == (100, {"count": 90, "unit": "days"})  # the 120-day-old lot no longer counts
    # The guide page renders with the figure the rule now uses (the context /loyalty-guide and /my-loyalty print).
    assert _client(app).get("/loyalty-guide").status_code == 200
    with app.test_request_context("/loyalty-guide"):
        assert get_loyalty_handbook_context()["tier_window_days"] == 90


@pytest.fixture
def posts(app, db, monkeypatch):
    """The real send path, with only the provider POST faked (Telegram sendMessage, Brevo email), and the tier-window
    label rows as scripts/seed_backend_translations.py writes them (the same rows the customer bot's loyalty screen
    renders)."""
    for key, values in BACKEND_TRANSLATIONS.items():
        if key.startswith("telegram.loyalty.qualifying_window."):
            for language, value in values.items():
                db.session.add(Translation(key=key, language=language, value=value, category=_category_for(key)))
    db.session.commit()
    extra = {"TELEGRAM_BOT_TOKEN": "123456:test-token"}
    with live_send_path(app, monkeypatch, bot_url="https://t.me/test_bot", extra_config=extra) as post:
        yield post


def _send_downgrade(db, user, language, *, telegram):
    """The tier-downgrade message, sent by its Celery task to `user` in `language` (by Telegram or else email)."""
    user.preferred_language = language
    user.telegram_id = 700100200 if telegram else None
    user.is_bot_active = telegram
    db.session.commit()
    send_loyalty_notification_task.run(
        user.id, "tier_downgrade", {"tier": "Bronze", "qualifying_points": 3488, "required_points": 4000}
    )


def _telegram_window_line(db, user, language, posts):
    _send_downgrade(db, user, language, telegram=True)
    url, payload = posts.call_args.args[0], posts.call_args.kwargs["json"]
    assert url.endswith("/sendMessage"), url
    return payload["text"].splitlines()[-1]


def test_the_downgrade_message_labels_the_figure_with_the_saved_tier_window(
    app, db, admin, sample_user, posts  # noqa: F811
):
    # Nothing saved: the wording the message has always had, byte for byte.
    assert [_telegram_window_line(db, sample_user, lang, posts) for lang in ("uz", "ru", "en")] == [
        "So'nggi 12 oy: 3488 AquaCoins (4000 talab qilinadi)",
        "За последние 12 месяцев: 3488 AquaCoins (нужно 4000)",
        "Last 12 months: 3488 AquaCoins (4000 required)",
    ]

    _saved(app, admin, {"LOYALTY_TIER_QUALIFYING_WINDOW_DAYS": 90})

    assert [_telegram_window_line(db, sample_user, lang, posts) for lang in ("uz", "ru", "en")] == [
        "So'nggi 90 kun: 3488 AquaCoins (4000 talab qilinadi)",
        "За последние 90 дней: 3488 AquaCoins (нужно 4000)",
        "Last 90 days: 3488 AquaCoins (4000 required)",
    ]

    _saved(app, admin, {"LOYALTY_TIER_QUALIFYING_WINDOW_DAYS": 31})

    assert _telegram_window_line(db, sample_user, "ru", posts) == "За последний 31 день: 3488 AquaCoins (нужно 4000)"


@pytest.mark.parametrize(
    "language, line",
    [
        ("en", "<p>Last 180 days: 3488 AquaCoins (4000 required)</p>"),
        ("ru", "<p>За последние 180 дней: 3488 AquaCoins (нужно 4000)</p>"),
        ("uz", "<p>So'nggi 180 kun: 3488 AquaCoins (4000 talab qilinadi)</p>"),
    ],
)
def test_the_downgrade_email_names_the_saved_tier_window(
    app, db, admin, sample_user, posts, language, line  # noqa: F811
):
    """A customer with no bot gets the email instead, with the same label."""
    _saved(app, admin, {"LOYALTY_TIER_QUALIFYING_WINDOW_DAYS": 180})

    _send_downgrade(db, sample_user, language, telegram=False)

    url, payload = posts.call_args.args[0], posts.call_args.kwargs["json"]
    assert url == BREVO_URL
    assert line in payload["htmlContent"]


def test_the_saved_referee_share_is_what_the_customer_and_the_public_feed_are_told(
    app, db, admin, program, sample_user, auth_headers  # noqa: F811
):
    def told():
        mine = _client(app).get("/api/v1/loyalty/referral", headers=auth_headers)
        public = _client(app).get("/api/public/loyalty.json")
        assert mine.status_code == 200, mine.get_data(as_text=True)
        assert public.status_code == 200, public.get_data(as_text=True)
        rewards = mine.get_json()["data"]["rewards"]
        return rewards["referrer_points"], rewards["referee_points"], public.get_json()["earnRules"][
            "referralBonusReferee"
        ]

    assert told() == (500, 250, 250)  # nothing saved: half, as before

    _saved(app, admin, {"LOYALTY_REFEREE_BONUS_PERCENT": 30})

    assert told() == (500, 150, 150)  # the inviter keeps the full bonus


# ------------------------------------------------------------------- the guide's bonus figures


@pytest.mark.parametrize("with_program", [False, True])
def test_the_public_guide_quotes_what_the_grants_really_pay(app, db, sample_user, with_program):
    """The guide and `/api/public/loyalty.json` read the bonuses through the grant's rule (`program_bonus`). With no
    program, or an empty column, both quote the 50 / 25 fallback the customer is really paid (owner decision 15)."""
    if with_program:
        program = LoyaltyProgram(name="Aqua Club", is_active=True, is_default=True, referral_bonus=80)
        db.session.add(program)
        db.session.commit()
        # An empty column, as an old row can hold: None on insert would take the column default (25) instead.
        db.session.execute(update(LoyaltyProgram).where(LoyaltyProgram.id == program.id).values(birthday_bonus=None))
        db.session.commit()
        db.session.expire_all()
    service = LoyaltyService()

    with app.test_request_context("/api/public/loyalty.json"):
        facts = get_public_loyalty_facts()["program"]
    public = _client(app).get("/api/public/loyalty.json")
    assert public.status_code == 200, public.get_data(as_text=True)

    # The birthday grant, run for a customer whose birthday is today on the business calendar.
    today = datetime.now(ZoneInfo(DISPLAY_TIMEZONE))
    sample_user.date_of_birth = datetime(2000, today.month, today.day, tzinfo=timezone.utc)
    db.session.commit()
    assert service.grant_birthday_bonuses()["granted"] == 1
    bonuses = LoyaltyTransaction.query.filter_by(user_id=sample_user.id, transaction_type=LoyaltyTransactionType.BONUS)
    (birthday_paid,) = [
        row.points
        for row in bonuses
        if (row.extra_data or {}).get("action_type") == LoyaltyActionType.BIRTHDAY_BONUS.value
    ]

    granted = (service.get_referrer_bonus_points(), service.get_referee_bonus_points(), birthday_paid)
    assert granted == ((80, 40, 25) if with_program else (50, 25, 25))
    quoted = (facts["referral_bonus"], facts["referee_bonus"], facts["birthday_bonus"])
    assert quoted == granted
    earn = public.get_json()["earnRules"]
    assert (earn["referralBonusReferrer"], earn["referralBonusReferee"], earn["birthdayBonus"]) == granted
