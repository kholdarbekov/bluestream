"""The admin-UI `staff` namespace keys added for the reconciliation modal must
seed under category='ui_staff' with bare keys, and actually resolve through the
real AdminUiTranslationService (this is the first-ever ui_staff seed)."""

import re

import pytest

from business_app.services.admin_ui_translation_service import AdminUiTranslationService
from business_app.services.staff_departure.holdings import BLOCK_CODES, NOTE_CODES, PAY_OWED, SETTLE_CODES
from business_app.services.staff_departure.service import REMOVAL_REFUSALS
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


@pytest.mark.unit
def test_the_staff_write_refusals_are_seeded_and_equal_their_fallbacks():
    """The refusals that send the admin to Return to staff or Remove from staff (staffRefusals.js). A return reason's
    fallback is in the table its `staff:return_refusal_<reason>` call reads."""
    from pathlib import Path

    source = Path(__file__).resolve().parents[2] / "admin_ui" / "src" / "utils" / "staffRefusals.js"
    text = source.read_text(encoding="utf-8")
    en = UI_STAFF_TRANSLATIONS["en"]
    keys = {
        "error_staff_former": {"name"},
        "error_role_needs_removal": {"roles"},
        "return_refusal_admin_only": set(),
        "return_refusal_self": set(),
        "return_refusal_not_former_staff": set(),
        "return_refusal_account_banned": set(),
        "return_refusal_pay_month_approved": {"months"},
    }
    prefix = "return_refusal_"
    for key, tokens in keys.items():
        call = f"['{key[len(prefix):]}', '{en[key]}']" if key.startswith(prefix) else f"t('staff:{key}', '{en[key]}'"
        assert call in text, key
        for lang in ("en", "uz", "ru"):
            assert UI_STAFF_TRANSLATIONS[lang][key].strip(), (key, lang)
            assert _tokens(UI_STAFF_TRANSLATIONS[lang][key]) == tokens, (key, lang)


@pytest.mark.unit
def test_the_one_driver_tag_copy_is_seeded_and_equals_its_fallback():
    from pathlib import Path

    page = Path(__file__).resolve().parents[2] / "admin_ui" / "src" / "pages" / "BottleTracking.js"
    for lang in ("en", "uz", "ru"):
        assert UI_STAFF_TRANSLATIONS[lang]["only_this_driver"].strip(), lang
    en = UI_STAFF_TRANSLATIONS["en"]["only_this_driver"]
    assert f"t('staff:only_this_driver', '{en}')" in page.read_text(encoding="utf-8")


def _tokens(text):
    return set(re.findall(r"{{(\w+)}}", text))


@pytest.mark.unit
def test_every_published_departure_code_has_its_text():
    """The Remove dialog words each code of the preview and draws nothing for a code it does not know. What is owed is
    one code with two texts, by the sign of its amount."""
    notes = {f"note_{code}" for code in NOTE_CODES if code != PAY_OWED}
    expected = {
        "settle_": {f"settle_{code}" for code in SETTLE_CODES},
        "note_": notes | {"note_pay_owed_to_them", "note_pay_owed_by_them"},
        "remove_refusal_": {f"remove_refusal_{code}" for code in REMOVAL_REFUSALS},
    }
    en = UI_STAFF_TRANSLATIONS["en"]
    for prefix, keys in expected.items():
        for lang in ("en", "uz", "ru"):
            rows = {key: text for key, text in UI_STAFF_TRANSLATIONS[lang].items() if key.startswith(prefix)}
            assert set(rows) == keys, (prefix, lang)
            for key, text in rows.items():
                assert text.strip(), (key, lang)
                assert _tokens(text) == _tokens(en[key]), (key, lang)


@pytest.mark.unit
def test_the_remove_dialog_copy_is_seeded_and_equals_its_fallbacks():
    """A fallback sits beside its key in a `t('staff:<key>', '<en>'` call, or in a `['<code>', '<en>']` table that the
    call reads under the code's prefix."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "admin_ui" / "src"
    files = (
        "components/staff/StaffDepartureDialog.js",
        "components/staff/RemoveFromStaffButton.js",
        "components/staff/departureLinks.js",
        "utils/staffRefusals.js",
        "utils/staffRoles.js",
    )
    sources = "".join((src / rel).read_text(encoding="utf-8") for rel in files).replace("\\'", "'")
    en, uz, ru = (UI_STAFF_TRANSLATIONS[lang] for lang in ("en", "uz", "ru"))
    prefixes = ("remove_", "link_", "settle_", "note_", "after_", "last_working_day", "outlets_to", "role_")
    exact = {"stop_reminders", "removed", "removed_shops_left", "removed_shops_link"}
    # `link_copied` is the invite link's.
    keys = [key for key in en if (key.startswith(prefixes) or key in exact) and key != "link_copied"]
    assert len(keys) == 53
    for key in keys:
        in_table = any(
            f"['{key[len(prefix):]}', '{en[key]}']" in sources
            for prefix in ("settle_", "note_", "remove_refusal_")
            if key.startswith(prefix)
        )
        assert in_table or f"t('staff:{key}', '{en[key]}'" in sources or f"['{key}', '{en[key]}']" in sources, key
        for translated in (uz[key], ru[key]):
            assert translated.strip(), key
            assert _tokens(translated) == _tokens(en[key]), key


@pytest.mark.unit
def test_the_former_staff_copy_is_seeded_and_equals_its_fallbacks():
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "admin_ui" / "src"
    files = (
        "components/staff/FormerStaffTab.js",
        "components/staff/StaffReturnDialog.js",
        "components/vanStock/filterOptions.js",
        "pages/DeliveryPersons.js",
        "pages/StaffManagement.js",
        "utils/staffRefusals.js",
    )
    sources = "".join((src / rel).read_text(encoding="utf-8") for rel in files)
    en = UI_STAFF_TRANSLATIONS["en"]
    # `return_refusal_<reason>` has its own test above.
    keys = [
        key
        for key in en
        if key.startswith(("former_", "return_"))
        and not key.startswith("return_refusal_")
        or key in ("former", "returned")
    ]
    assert len(keys) == 22
    for key in keys:
        assert f"t('staff:{key}', '{en[key]}'" in sources, key
        assert _tokens(en[key]) <= {"name"}, key
        for lang in ("uz", "ru"):
            assert UI_STAFF_TRANSLATIONS[lang][key].strip(), (key, lang)
            assert _tokens(UI_STAFF_TRANSLATIONS[lang][key]) == _tokens(en[key]), (key, lang)


@pytest.mark.unit
def test_the_pages_own_remove_labels_say_the_same_words():
    """The Sales agents page and the Users row menu read the button's label from their own namespaces."""
    from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
    from scripts.seed_ui_sales_translations import UI_SALES_TRANSLATIONS

    for lang in ("en", "uz", "ru"):
        text = UI_STAFF_TRANSLATIONS[lang]["remove_from_staff"]
        assert UI_SALES_TRANSLATIONS[lang]["remove_from_staff"] == text
        assert BACKEND_TRANSLATIONS["ui.users.remove_from_staff"][lang] == text


@pytest.mark.unit
def test_the_sales_pages_former_and_no_agent_words_are_seeded_and_equal_their_fallbacks():
    """The sales pages word a former agent from their own namespace, with the staff pages' words."""
    from pathlib import Path

    from scripts.seed_ui_sales_translations import UI_SALES_TRANSLATIONS

    src = Path(__file__).resolve().parents[2] / "admin_ui" / "src"
    files = ("components/sales/useAgentOptions.js", "pages/SalesAgents.js", "pages/Outlets.js")
    sources = "".join((src / rel).read_text(encoding="utf-8") for rel in files)
    for key in ("agent_former", "agent_former_option", "no_agent"):
        assert f"t('sales_agents:{key}', '{UI_SALES_TRANSLATIONS['en'][key]}'" in sources, key
    for lang in ("en", "uz", "ru"):
        for key in ("former", "former_option"):
            assert UI_SALES_TRANSLATIONS[lang][f"agent_{key}"] == UI_STAFF_TRANSLATIONS[lang][key], (key, lang)
        assert UI_SALES_TRANSLATIONS[lang]["no_agent"] == UI_STAFF_TRANSLATIONS[lang]["outlets_to_nobody"], lang
