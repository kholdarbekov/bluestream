"""The words of the sign-up, address and cart reminders (spec 2026-12-10 §8; contract C-13).

Pure text builders: no handler imports, nothing sent. Paragraphs are joined by a blank line.
"""

from typing import Mapping, Optional, Sequence

from config import config
from i18n import i18n
from utils import format_money

_REMAINING_STEPS = ("address", "payment", "confirm")


def _join(paragraphs: Sequence[str]) -> str:
    return "\n\n".join(paragraphs)


def language_step_text() -> str:
    """One line per supported language: the customer has not chosen one yet."""
    return "\n".join(i18n.get("telegram.nudge.language_line", lang) for lang in config.localization.supported_languages)


def phone_step_text(
    language: str, *, welcome_coins: Optional[int], last_touch: bool, resend_code: bool = False
) -> str:
    paragraphs = [
        i18n.get("telegram.nudge.phone.progress", language),
        i18n.get("telegram.nudge.phone.resend_code" if resend_code else "telegram.nudge.phone.body", language),
        i18n.get("telegram.registration.phone_why", language),
    ]
    if welcome_coins:
        paragraphs.append(i18n.get("telegram.nudge.welcome_coins", language, coins=welcome_coins))
    if last_touch:
        paragraphs.append(i18n.get("telegram.nudge.last.signup", language))
    return _join(paragraphs)


def with_last_signup_line(text: str, language: str) -> str:
    """A sign-up question's text closed by the last-reminder line (same paragraph join as the step texts)."""
    return _join([text, i18n.get("telegram.nudge.last.signup", language)])


def address_step_text(language: str, *, last_touch: bool) -> str:
    paragraphs = [i18n.get("telegram.nudge.address.body", language)]
    if last_touch:
        paragraphs.append(i18n.get("telegram.nudge.last.address", language))
    return _join(paragraphs)


def cart_step_text(
    language: str, *, items: Sequence[Mapping], estimate_total: Optional[float],
    remaining: Sequence[str], last_touch: bool,
) -> str:
    """The cart reminder: the items, an estimate only when one is known, what is left. Never the dated
    coming-price line."""
    lines = [i18n.get("telegram.nudge.cart.body", language)]
    lines.extend(
        i18n.get("telegram.nudge.cart.item", language, name=item["name"], quantity=item["quantity"])
        for item in items
    )
    if estimate_total is not None:
        lines.append(i18n.get("telegram.nudge.cart.estimate", language, amount=format_money(estimate_total, language)))
    steps = " / ".join(
        i18n.get(f"telegram.nudge.remaining.{step}", language) for step in remaining if step in _REMAINING_STEPS
    )
    paragraphs = ["\n".join(lines), i18n.get("telegram.nudge.cart.left", language, steps=steps)]
    if last_touch:
        paragraphs.append(i18n.get("telegram.nudge.last.cart", language))
    return _join(paragraphs)


def stopped_text(language: str, *, has_menu: bool) -> str:
    """The answer to a reminder's Stop. With the menu (`menu_keyboard.is_menu_customer`) it names the real path back,
    from the menu labels themselves (as the lapsed-customer Stop does); without it (sign-up) it names none."""
    if not has_menu:
        return i18n.get("telegram.nudge.stopped_signup", language)
    return i18n.get(
        "telegram.nudge.stopped",
        language,
        profile_label=i18n.get("telegram.menu.profile", language),
        notifications_label=i18n.get("telegram.profile.notifications", language),
    )


def with_why_prompt(text: str, language: str, *, why: bool) -> str:
    return f"{text}\n\n{i18n.get('telegram.nudge.why.prompt', language)}" if why else text


def reason_reply_key(code: str) -> str:
    return f"telegram.nudge.why.reply.{code}"
