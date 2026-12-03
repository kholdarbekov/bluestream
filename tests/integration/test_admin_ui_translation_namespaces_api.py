"""Each admin page's namespace serves its OWN copy through the real multi-load URL (decision batch 2026-12-02, B21).

The admin UI loads every namespace in one request, `GET /api/v1/translations/<lng>/<ns+ns+...>` (i18next-http-backend
with `allowMultiLoading`). Page seeds used to store BARE keys in a table unique on `(key, language)`, so two pages
using the same word (`created`, `details`) shared one row: the last seed run decided the text for both and the
other page lost the key. These tests run the real seed functions — in both orders, because no runbook fixes one —
and read the bundles exactly as the UI does.
"""

import pytest

from business_app.models.translation import Translation
from scripts.seed_ui_product_categories_translations import (
    UI_PRODUCT_CATEGORIES_TRANSLATIONS,
    seed_ui_product_categories_translations,
)
from scripts.seed_ui_staff_translations import seed_ui_staff_translations
from scripts.seed_ui_subscriptions_translations import seed_ui_subscriptions_translations
from scripts.seed_ui_time_slots_translations import (
    UI_TIME_SLOTS_TRANSLATIONS,
    seed_ui_time_slots_translations,
)

URL = "/api/v1/translations/{lang}/{ns}"


def _bundles(client, lang, *namespaces):
    response = client.get(URL.format(lang=lang, ns="+".join(namespaces)))
    assert response.status_code == 200
    body = response.get_json()
    assert set(body) == {lang}
    return body[lang]


@pytest.mark.integration
@pytest.mark.parametrize(
    "seeds",
    [
        (seed_ui_time_slots_translations, seed_ui_product_categories_translations),
        (seed_ui_product_categories_translations, seed_ui_time_slots_translations),
    ],
    ids=["time_slots_first", "product_categories_first"],
)
def test_two_pages_keep_their_own_created_text_whichever_seed_runs_last(app, db, client, seeds):
    with app.app_context():
        for seed in seeds:
            seed()

    bundles = _bundles(client, "uz", "time_slots", "product_categories")

    time_slots_created = UI_TIME_SLOTS_TRANSLATIONS["uz"]["created"]
    categories_created = UI_PRODUCT_CATEGORIES_TRANSLATIONS["uz"]["created"]
    assert time_slots_created != categories_created  # the two pages really say different things
    assert bundles["time_slots"]["created"] == time_slots_created
    assert bundles["product_categories"]["created"] == categories_created


@pytest.mark.integration
def test_the_staff_pages_read_their_own_details_not_the_subscriptions_page(app, db, client):
    """DeliveryPersons titles its drawer `t('staff:details')`; it used to read the Subscriptions page's
    "Subscription" through the `common` union."""
    with app.app_context():
        seed_ui_staff_translations()
        seed_ui_subscriptions_translations()

    bundles = _bundles(client, "en", "staff", "common")

    assert bundles["staff"]["details"] == "Details"
    assert "details" not in bundles["common"]


@pytest.mark.integration
def test_a_bare_row_is_still_served_and_a_prefixed_row_of_the_same_key_wins(app, db, client):
    """An admin can add a bare row in a page's category through the Translations page; it keeps working, and the
    seed's prefixed row overrides it."""
    with app.app_context():
        db.session.add(Translation(key="status", language="uz", value="Eski holat", category="ui_tryouts"))
        db.session.commit()

    assert _bundles(client, "uz", "tryouts", "common")["tryouts"]["status"] == "Eski holat"

    with app.app_context():
        db.session.add(
            Translation(key="ui_tryouts.status", language="uz", value="Yangi holat", category="ui_tryouts")
        )
        db.session.commit()

    bundle = _bundles(client, "uz", "tryouts", "common")["tryouts"]
    assert bundle["status"] == "Yangi holat"
    assert "ui_tryouts.status" not in bundle


@pytest.mark.integration
def test_dotted_rows_in_a_page_category_and_the_shared_ui_rows_are_served_as_they_are(app, db, client):
    """The dispatch seed writes dotted `ui.*` keys into `ui_delivery`; `common` serves the shared `ui` rows."""
    with app.app_context():
        db.session.add(Translation(key="ui.dispatch.title", language="en", value="Dispatch", category="ui_delivery"))
        db.session.add(Translation(key="ui.common.cancel", language="en", value="Cancel", category="ui"))
        db.session.commit()

    bundles = _bundles(client, "en", "delivery", "common")

    assert bundles["delivery"]["ui.dispatch.title"] == "Dispatch"
    assert bundles["common"]["ui.common.cancel"] == "Cancel"
