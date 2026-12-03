"""scripts/seed_ui_product_categories_translations.py must not take over another admin page's copy.

Several bare keys of the categories page (`created`, `name_required`, `search_placeholder`, `actions`, ...) are also
the Time slots, Try-outs and Bottle tracking pages' keys. While page seeds stored bare keys in a table unique on
(key, language), running this seed (a step of the accessories deploy) rewrote those pages' rows: on the dev drive of
2026-12-01 the Time slots page's `created` "Time slot created successfully" became "Created". A stop-gap made the
seed skip every row another page held. Rows are now stored under the page's own prefix
(`AdminUiTranslationService.seed_namespace`, decision batch 2026-12-02, B21), so the seed writes all of its keys and
still cannot touch another page's row.
"""

import pytest

from business_app.models.translation import Translation
from business_app.services.admin_ui_translation_service import AdminUiTranslationService
from scripts.seed_ui_product_categories_translations import (
    UI_PRODUCT_CATEGORIES_CATEGORY,
    UI_PRODUCT_CATEGORIES_TRANSLATIONS,
    seed_ui_product_categories_translations,
)


def _row(db, key, language, value, category):
    row = Translation(key=key, language=language, value=value, category=category, is_active=True)
    db.session.add(row)
    db.session.commit()
    return row.id


@pytest.mark.unit
def test_another_pages_row_of_the_same_word_keeps_its_value_and_category(app, db):
    with app.app_context():
        time_slots = _row(db, "ui_time_slots.created", "uz", "Vaqt oralig'i muvaffaqiyatli yaratildi", "ui_time_slots")
        # A row from before the B21 migration: bare, in the Try-outs category.
        tryouts = _row(db, "search_placeholder", "en", "Search try-out / phone / name", "ui_tryouts")

        assert seed_ui_product_categories_translations() is None

        assert (db.session.get(Translation, time_slots).value, db.session.get(Translation, time_slots).category) == (
            "Vaqt oralig'i muvaffaqiyatli yaratildi",
            "ui_time_slots",
        )
        assert (db.session.get(Translation, tryouts).value, db.session.get(Translation, tryouts).category) == (
            "Search try-out / phone / name",
            "ui_tryouts",
        )
        assert AdminUiTranslationService.get_translations("uz", "time_slots")["created"] == (
            "Vaqt oralig'i muvaffaqiyatli yaratildi"
        )
        assert AdminUiTranslationService.get_translations("en", "tryouts")["search_placeholder"] == (
            "Search try-out / phone / name"
        )
        # ... and the categories page has its own copy of both words.
        assert AdminUiTranslationService.get_translations("uz", "product_categories")["created"] == "Yaratilgan"
        assert AdminUiTranslationService.get_translations("en", "product_categories")["search_placeholder"] == (
            "Search categories..."
        )


@pytest.mark.unit
def test_the_seed_writes_and_updates_its_own_rows(app, db):
    with app.app_context():
        _row(db, "ui_product_categories.category_kind", "uz", "eski", UI_PRODUCT_CATEGORIES_CATEGORY)

        seed_ui_product_categories_translations()

        for language in ("en", "uz", "ru"):
            served = AdminUiTranslationService.get_translations(language, "product_categories")
            assert served == UI_PRODUCT_CATEGORIES_TRANSLATIONS[language], language
