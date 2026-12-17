"""The admin-UI `staff` namespace keys added for the reconciliation modal must
seed under category='ui_staff' with bare keys, and actually resolve through the
real AdminUiTranslationService (this is the first-ever ui_staff seed)."""
import re

import pytest

from business_app.services.admin_ui_translation_service import AdminUiTranslationService
from business_app.services.staff_departure.holdings import BLOCK_CODES
from scripts.seed_ui_staff_translations import (
    UI_STAFF_TRANSLATIONS,
    seed_ui_staff_translations,
)


@pytest.mark.unit
def test_seed_ui_staff_translations_resolve_via_staff_namespace(app, db):
    with app.app_context():
        seed_ui_staff_translations()

        en = AdminUiTranslationService.get_translations("en", "staff")
        # en seed values must equal the DeliveryReports.js inline fallbacks
        assert en["customer_phone"] == "Phone"
        assert en["allocated"] == "Allocated"
        assert en["result"] == "Result"
        assert en["fully_paid"] == "✓ Fully paid"
        assert en["partially_paid"] == "◐ Partially paid"
        assert en["reversed"] == "Reversed"

        uz = AdminUiTranslationService.get_translations("uz", "staff")
        assert uz["customer_phone"] == UI_STAFF_TRANSLATIONS["uz"]["customer_phone"]
        assert uz["fully_paid"] == UI_STAFF_TRANSLATIONS["uz"]["fully_paid"]

        ru = AdminUiTranslationService.get_translations("ru", "staff")
        assert ru["reversed"] == UI_STAFF_TRANSLATIONS["ru"]["reversed"]
        assert ru["customer_phone"] == "Телефон"


@pytest.mark.unit
def test_cash_columns_copy_is_seeded_and_equals_the_screens_fallbacks():
    """StaffManagement and DeliveryReports label gross collected vs what the driver must hand in."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "admin_ui" / "src" / "pages"
    sources = (root / "StaffManagement.js").read_text() + (root / "DeliveryReports.js").read_text()
    for key in ("cash_gross_collected", "cash_to_hand_in"):
        for lang in ("en", "uz", "ru"):
            assert UI_STAFF_TRANSLATIONS[lang][key].strip(), (key, lang)
        assert f"t('staff:{key}', '{UI_STAFF_TRANSLATIONS['en'][key]}')" in sources, key


@pytest.mark.unit
def test_the_office_reason_modal_copy_is_seeded_and_equals_its_fallbacks():
    """The modal opens on two pages with their own namespaces, so its own words live in `staff`."""
    from pathlib import Path

    modal = Path(__file__).resolve().parents[2] / "admin_ui" / "src" / "components" / "staff" / "OfficeReasonModal.js"
    source = modal.read_text(encoding="utf-8")
    for key in ("reason", "office_reason_short", "office_reason_back"):
        for lang in ("en", "uz", "ru"):
            assert UI_STAFF_TRANSLATIONS[lang][key].strip(), (key, lang)
        assert f"t('staff:{key}', {{ defaultValue: '{UI_STAFF_TRANSLATIONS['en'][key]}' }})" in source, key


@pytest.mark.unit
def test_every_published_block_has_its_line_in_the_deactivate_warning():
    """The page words each `blocks[]` code of `StaffHoldings`; a code with no row would show as the bare code."""
    for lang in ("en", "uz", "ru"):
        rows = {key: text for key, text in UI_STAFF_TRANSLATIONS[lang].items() if key.startswith("holding_")}
        assert set(rows) == {f"holding_{code}" for code in BLOCK_CODES}, lang
        assert all(text.strip() for text in rows.values()), lang


@pytest.mark.unit
def test_the_deactivate_warning_copy_is_seeded_and_equals_its_fallbacks():
    """Each fallback sits beside its key: in a `t('staff:<key>', '<en>'` call, or in the block table of HoldingsWarning,
    which reads `staff:holding_<code>`."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "admin_ui" / "src"
    files = ("components/staff/HoldingsWarning.js", "components/staff/confirmDeactivate.js", "utils/staffRefusals.js")
    sources = "".join((src / rel).read_text(encoding="utf-8") for rel in files)
    en, uz, ru = (UI_STAFF_TRANSLATIONS[lang] for lang in ("en", "uz", "ru"))
    keys = (
        "deactivate_title",
        "deactivate",
        "deactivate_body",
        "holdings_title",
        "holdings_unavailable",
        "cash_nothing_to_hand_in",
        "cash_handed_in_over",
        "error_last_admin",
    )
    for key in keys:
        assert f"t('staff:{key}', '{en[key]}'" in sources, key
    for code in BLOCK_CODES:
        assert f"['{code}', '{en[f'holding_{code}']}']" in sources, code
    for key in (*keys, *(f"holding_{code}" for code in BLOCK_CODES)):
        tokens = set(re.findall(r"{{(\w+)}}", en[key]))
        assert tokens <= {"n", "amount", "name"}, key
        for translated in (uz[key], ru[key]):
            assert translated.strip(), key
            assert set(re.findall(r"{{(\w+)}}", translated)) == tokens, key


@pytest.mark.unit
def test_the_role_save_copy_is_seeded_and_equals_its_fallbacks():
    """The answers to a role save (Roles tab, Operators) and the role names they list. The names are read as
    `t('staff:' + role)` with no fallback, so they need a row in every language."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "admin_ui" / "src"
    files = ("pages/StaffManagement.js", "utils/staffRoles.js")
    sources = "".join((src / rel).read_text(encoding="utf-8") for rel in files)
    en = UI_STAFF_TRANSLATIONS["en"]
    messages = {
        "roles_updated": set(),
        "roles_partly_updated": {"roles"},
        "roles_not_changed_kept": {"roles"},
        "roles_not_changed": set(),
        "select_role": set(),
    }
    for key, tokens in messages.items():
        assert f"t('staff:{key}', '{en[key]}'" in sources, key
        for lang in ("en", "uz", "ru"):
            text = UI_STAFF_TRANSLATIONS[lang][key]
            assert text.strip(), (key, lang)
            assert set(re.findall(r"{{(\w+)}}", text)) == tokens, (key, lang)
    for role in ("delivery_driver", "operator"):
        for lang in ("en", "uz", "ru"):
            assert UI_STAFF_TRANSLATIONS[lang][role].strip(), (role, lang)
