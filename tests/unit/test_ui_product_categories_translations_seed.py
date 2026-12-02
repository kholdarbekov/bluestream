"""scripts/seed_ui_product_categories_translations.py must not take over another admin page's copy.

The admin UI serves each scoped namespace from the rows of its own category with BARE keys
(AdminUiTranslationService), while `translations` is unique on (key, language) alone. Several bare keys of the
categories page (`created`, `name_required`, `search_placeholder`, `actions`, ...) are also the Time slots, Try-outs
and Bottle tracking pages' keys. The shared upsert (`Translation.bulk_create_or_update`) rewrites the existing row's
value AND category, so running this seed (a step of the accessories deploy) moved those rows out of the other pages'
namespaces: on the dev drive of 2026-12-01 it rewrote 42 rows, e.g. the Time slots page's `created` "Time slot created
successfully" became "Created" under `ui_product_categories`, and the Time slots page lost the key.

The seed now writes only the rows its own category holds or nobody holds, and reports the rest; the other pages keep
their copy, as they had it before the seed ran.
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
    return row


@pytest.mark.unit
def test_a_bare_key_another_page_holds_keeps_its_value_and_category(app, db):
    with app.app_context():
        _row(db, "created", "uz", "Vaqt oralig'i muvaffaqiyatli yaratildi", "ui_time_slots")
        _row(db, "search_placeholder", "en", "Search try-out / phone / name", "ui_tryouts")

        skipped = seed_ui_product_categories_translations()

        created = Translation.query.filter_by(key="created", language="uz").one()
        assert (created.value, created.category) == ("Vaqt oralig'i muvaffaqiyatli yaratildi", "ui_time_slots")
        search = Translation.query.filter_by(key="search_placeholder", language="en").one()
        assert (search.value, search.category) == ("Search try-out / phone / name", "ui_tryouts")
        assert AdminUiTranslationService.get_translations("uz", "time_slots")["created"] == (
            "Vaqt oralig'i muvaffaqiyatli yaratildi"
        )
        assert ("created", "uz", "ui_time_slots") in skipped
        assert ("search_placeholder", "en", "ui_tryouts") in skipped
        # The same key in a language nobody else holds is the categories page's.
        assert Translation.query.filter_by(key="created", language="en").one().category == (
            UI_PRODUCT_CATEGORIES_CATEGORY
        )


@pytest.mark.unit
def test_the_seed_still_writes_and_updates_its_own_rows(app, db):
    with app.app_context():
        _row(db, "category_kind", "uz", "eski", UI_PRODUCT_CATEGORIES_CATEGORY)

        assert seed_ui_product_categories_translations() == []

        for language in ("en", "uz", "ru"):
            served = AdminUiTranslationService.get_translations(language, "product_categories")
            for key in ("category_kind", "category_kind_water", "category_kind_accessory", "error_kind_locked"):
                assert served[key] == UI_PRODUCT_CATEGORIES_TRANSLATIONS[language][key], (language, key)
