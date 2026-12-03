"""The B21 data migration (`5d3b9e1a7c24`) re-keys admin page rows in place, and its downgrade undoes it.

Upgrade: every row of a page category (`ui_<ns>`) whose key is neither a dotted shared `ui.*` key nor already
prefixed becomes ``<category>.<key>`` — the shape `AdminUiTranslationService.seed_namespace` writes — on the SAME
row, so an admin's edit survives. Downgrade: un-prefix, keeping one row per bare `(key, language)` (the lowest id,
which is the row that existed before the upgrade) so the old code's unique `(key, language)` holds again.

Both directions run on SQLite (the suite's database) and on a migrated Postgres copy (production's), because the
statements lean on `LIKE ... ESCAPE`, `substr`, `length` and `||`, whose quoting differs between the two.
"""

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import func

from business_app.models.translation import Translation
from business_app.services.admin_ui_translation_service import AdminUiTranslationService

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[2]
    / "business_app"
    / "migrations"
    / "versions"
    / "20261202_1200_admin_ui_page_owned_keys.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location("_admin_ui_page_owned_keys_migration", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


migration = _load_migration()


@pytest.fixture(params=["sqlite", "postgres"])
def database(request):
    return request.getfixturevalue("db" if request.param == "sqlite" else "pg_db")


def _add(database, key, language, value, category):
    row = Translation(key=key, language=language, value=value, category=category, is_active=True)
    database.session.add(row)
    database.session.commit()
    return row.id


def _run(database, step):
    count = step(database.session.connection())
    database.session.commit()
    database.session.expire_all()
    return count


def _rows(database):
    return {
        row.id: (row.key, row.language, row.value, row.category)
        for row in Translation.query.filter(Translation.key.like("%b21probe%")).all()
    }


@pytest.mark.integration
def test_the_migration_chains_on_the_address_move_origin_head():
    assert (migration.revision, migration.down_revision) == ("5d3b9e1a7c24", "8c2d6f4a1b97")


@pytest.mark.integration
def test_rekey_prefixes_page_rows_and_leaves_dotted_and_shared_rows(database):
    created = _add(database, "b21probe_created", "uz", "Vaqt oralig'i yaratildi", "ui_time_slots")
    status = _add(database, "b21probe_status", "uz", "Holati", "ui_tryouts")
    pay = _add(database, "pay.b21probe", "en", "Pay", "ui_sales_agents")
    # `_` is a LIKE wildcard: this key only LOOKS prefixed to `LIKE category || '.%'`.
    lookalike = _add(database, "uiXtryouts.b21probe", "en", "Lookalike", "ui_tryouts")
    dotted = _add(database, "ui.nav.b21probe", "uz", "Yo'nalish", "ui_delivery")
    shared = _add(database, "ui.common.b21probe", "uz", "Bekor qilish", "ui")
    # `ui_` must be matched literally, not as `ui` + any character.
    not_a_page = _add(database, "b21probe_other", "uz", "Boshqa", "uix")

    assert _run(database, migration.rekey_scoped_ui_rows) == 4

    assert _rows(database) == {
        created: ("ui_time_slots.b21probe_created", "uz", "Vaqt oralig'i yaratildi", "ui_time_slots"),
        status: ("ui_tryouts.b21probe_status", "uz", "Holati", "ui_tryouts"),
        pay: ("ui_sales_agents.pay.b21probe", "en", "Pay", "ui_sales_agents"),
        lookalike: ("ui_tryouts.uiXtryouts.b21probe", "en", "Lookalike", "ui_tryouts"),
        dotted: ("ui.nav.b21probe", "uz", "Yo'nalish", "ui_delivery"),
        shared: ("ui.common.b21probe", "uz", "Bekor qilish", "ui"),
        not_a_page: ("b21probe_other", "uz", "Boshqa", "uix"),
    }
    assert _run(database, migration.rekey_scoped_ui_rows) == 0

    assert AdminUiTranslationService.get_translations("uz", "time_slots")["b21probe_created"] == (
        "Vaqt oralig'i yaratildi"
    )
    assert AdminUiTranslationService.get_translations("uz", "tryouts")["b21probe_status"] == "Holati"
    assert AdminUiTranslationService.get_translations("en", "sales_agents")["pay.b21probe"] == "Pay"


@pytest.mark.integration
def test_rekey_keeps_admin_edits_on_the_same_row(database):
    """Re-keyed in place, never deleted and re-inserted: the admin's wording and the row's history stay."""
    row_id = _add(database, "b21probe_title", "ru", "Пробные выдачи (правка админа)", "ui_tryouts")

    _run(database, migration.rekey_scoped_ui_rows)

    row = database.session.get(Translation, row_id)
    assert (row.key, row.value, row.category) == (
        "ui_tryouts.b21probe_title",
        "Пробные выдачи (правка админа)",
        "ui_tryouts",
    )


@pytest.mark.integration
def test_rekey_drops_a_bare_row_its_prefixed_row_already_shadows(database):
    """Seeds run on the new code before the upgrade already wrote the prefixed row, which the new code serves
    over the bare one; re-keying the bare row on top of it would break the unique `(key, language)`."""
    bare = _add(database, "b21probe_name", "uz", "Nomi (eski)", "ui_time_slots")
    prefixed = _add(database, "ui_time_slots.b21probe_name", "uz", "Nomi", "ui_time_slots")

    _run(database, migration.rekey_scoped_ui_rows)

    assert _rows(database) == {prefixed: ("ui_time_slots.b21probe_name", "uz", "Nomi", "ui_time_slots")}
    assert database.session.get(Translation, bare) is None


@pytest.mark.integration
def test_unkey_keeps_the_lowest_id_per_bare_key_and_restores_the_unique_shape(database):
    status = _add(database, "b21probe_status", "uz", "Holati (sinov)", "ui_tryouts")
    created = _add(database, "b21probe_created", "uz", "Yaratildi", "ui_time_slots")
    _run(database, migration.rekey_scoped_ui_rows)
    # After the upgrade: another page's seed writes the same bare key under its own prefix (higher id) ...
    _add(database, "ui_bottle_tracking.b21probe_status", "uz", "Holati (idish)", "ui_bottle_tracking")
    # ... an admin adds a bare row for a third key, and that key's seed writes the prefixed row too.
    admin_title = _add(database, "b21probe_title", "uz", "Admin sarlavhasi", "ui_tryouts")
    _add(database, "ui_tryouts.b21probe_title", "uz", "Sinovlar", "ui_tryouts")

    assert _run(database, migration.unkey_scoped_ui_rows) == 2

    assert _rows(database) == {
        status: ("b21probe_status", "uz", "Holati (sinov)", "ui_tryouts"),
        created: ("b21probe_created", "uz", "Yaratildi", "ui_time_slots"),
        admin_title: ("b21probe_title", "uz", "Admin sarlavhasi", "ui_tryouts"),
    }
    duplicates = (
        database.session.query(Translation.key, Translation.language)
        .group_by(Translation.key, Translation.language)
        .having(func.count(Translation.id) > 1)
        .all()
    )
    assert duplicates == []
    assert _run(database, migration.unkey_scoped_ui_rows) == 0
