"""admin UI page-owned keys: store each page's rows as `<category>.<key>`

Revision ID: 5d3b9e1a7c24
Revises: 8c2d6f4a1b97
Create Date: 2026-12-02 12:00:00.000000

`translations` is unique on `(key, language)` only, and the admin page seeds wrote BARE keys into their `ui_<ns>`
categories, so two pages using one word (`status`, `created`) shared ONE row: the last seed run decided its text and
category for both, and every page reading a key its own seed lacked fell through to another page's row via the
`common` union (decision batch 2026-12-02, B21). `AdminUiTranslationService.seed_namespace` now stores a page's key
as `<category>.<key>` and the service strips that prefix when it serves the namespace (still serving bare rows, with
the prefixed row winning), so this data migration re-keys the existing rows into that shape.

Upgrade re-keys IN PLACE, so an admin's edit survives on its own row. The 15 keys two seeds wrote with different text
keep the row that won last. Until the page seeds run again, the page that lost each of those keys, and every page that
read a key only through another page's row, shows that key's English fallback; re-running the page seeds fills them.

Downgrade strips the prefix again, keeping ONE row per bare `(key, language)`: the lowest id. That is the row that
existed before the upgrade (re-keyed in place, admin edits included), so the downgrade restores the exact
pre-upgrade table; higher ids came from post-upgrade seeds, and the old seeds recreate them. A no-op downgrade would
leave the old code serving prefixed keys, so every page would show English until reseeded.

The SQL is portable between Postgres and SQLite (`||`, `substr`, `length`). `_` is a LIKE wildcard, so the page
categories are matched with an escaped `ui\\_%`, and "already prefixed" is an exact `substr` comparison rather than
`LIKE category || '.%'`.
"""

import sqlalchemy as sa
from alembic import op

revision = "5d3b9e1a7c24"
down_revision = "8c2d6f4a1b97"
branch_labels = None
depends_on = None

# A row of an admin page category (`ui_<ns>`; not the shared `ui` category).
_PAGE_CATEGORY = r"{t}.category LIKE 'ui\_%' ESCAPE '\'"
# Its key carries the page prefix `<category>.`.
_PREFIXED = "substr({t}.key, 1, length({t}.category) + 1) = {t}.category || '.'"
# A page row the upgrade re-keys: neither a shared dotted `ui.*` key (the dispatch seed's) nor already prefixed.
_BARE = "{t}.key NOT LIKE 'ui.%' AND substr({t}.key, 1, length({t}.category) + 1) <> {t}.category || '.'"
# The key without its page prefix.
_UNPREFIXED = "substr({t}.key, length({t}.category) + 2)"


def _sql(template: str, table: str = "translations") -> str:
    return template.format(t=table)


def rekey_scoped_ui_rows(bind) -> int:
    """Store every bare page row as `<category>.<key>`; returns the number of rows re-keyed (0 when re-run).

    A bare row whose prefixed row already exists (a page seed run on the new code before this upgrade) is deleted
    first: the new code already serves the prefixed row over it, and re-keying it would break `(key, language)`.
    """
    bind.execute(
        sa.text(
            f"DELETE FROM translations WHERE {_sql(_PAGE_CATEGORY)} AND {_sql(_BARE)} "
            "AND EXISTS (SELECT 1 FROM translations owned "
            "WHERE owned.key = translations.category || '.' || translations.key "
            "AND owned.language = translations.language)"
        )
    )
    result = bind.execute(
        sa.text(f"UPDATE translations SET key = category || '.' || key WHERE {_sql(_PAGE_CATEGORY)} AND {_sql(_BARE)}")
    )
    return result.rowcount


def unkey_scoped_ui_rows(bind) -> int:
    """Strip the page prefix, keeping the lowest id per bare `(key, language)`; returns the rows un-prefixed."""
    # A bare row of the same key already exists (an admin's row): it stays, the prefixed row goes.
    bind.execute(
        sa.text(
            f"DELETE FROM translations WHERE {_sql(_PAGE_CATEGORY)} AND {_sql(_PREFIXED)} "
            "AND EXISTS (SELECT 1 FROM translations bare "
            f"WHERE bare.key = {_sql(_UNPREFIXED)} AND bare.language = translations.language)"
        )
    )
    # Two pages' prefixed rows of one bare key: the lowest id (the pre-upgrade row) stays.
    bind.execute(
        sa.text(
            f"DELETE FROM translations WHERE {_sql(_PAGE_CATEGORY)} AND {_sql(_PREFIXED)} "
            "AND EXISTS (SELECT 1 FROM translations older "
            f"WHERE {_sql(_PAGE_CATEGORY, 'older')} AND {_sql(_PREFIXED, 'older')} "
            f"AND {_sql(_UNPREFIXED, 'older')} = {_sql(_UNPREFIXED)} "
            "AND older.language = translations.language AND older.id < translations.id)"
        )
    )
    result = bind.execute(
        sa.text(
            f"UPDATE translations SET key = substr(key, length(category) + 2) "
            f"WHERE {_sql(_PAGE_CATEGORY)} AND {_sql(_PREFIXED)}"
        )
    )
    return result.rowcount


def upgrade():
    rekey_scoped_ui_rows(op.get_bind())


def downgrade():
    unkey_scoped_ui_rows(op.get_bind())
