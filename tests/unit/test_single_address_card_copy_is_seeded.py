"""The single-address checkout card asks a question and its confirm button answers it (seeded in en, uz, ru)."""

from pathlib import Path

import pytest

from scripts.seed_backend_translations import BACKEND_TRANSLATIONS

pytestmark = pytest.mark.unit

EXPECTED = {
    "telegram.checkout.delivering_to": {
        "uz": "📍 Shu manzilga yetkazib beraylikmi?",
        "ru": "📍 Доставить по этому адресу?",
        "en": "📍 Deliver to this address?",
    },
    "telegram.checkout.deliver_here": {
        "uz": "✅ Ha, shu manzilga",
        "ru": "✅ Да, по этому адресу",
        "en": "✅ Yes, deliver here",
    },
}

_BOT_DIR = Path(__file__).resolve().parents[2] / "telegram_bot"


@pytest.mark.parametrize("key", sorted(EXPECTED))
@pytest.mark.parametrize("language", ("uz", "ru", "en"))
def test_single_address_card_copy_is_seeded_exactly(key, language):
    assert BACKEND_TRANSLATIONS[key][language] == EXPECTED[key][language]


def test_continue_key_is_gone_from_seed_and_bot_code():
    assert "telegram.checkout.continue" not in BACKEND_TRANSLATIONS
    offenders = [
        str(path) for path in _BOT_DIR.rglob("*.py") if "telegram.checkout.continue" in path.read_text(encoding="utf-8")
    ]
    assert not offenders
