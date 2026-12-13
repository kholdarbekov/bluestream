"""delivery_routes: one route row per driver and day

Revision ID: 7c2e9a4d1f60
Revises: e7a4c9f32db5
Create Date: 2026-12-13 12:00:00.000000

Route-engine audit 2026-12-12, B24 (docs/route_engine_audit_2026_12_12.md). `RouteOptimizationService._upsert_route`
selected today's row and inserted one when it found none, so two re-plans of a driver with no route yet could both
insert. The dispatch board, the bot and the ETA engine read only the newest row, so the other was dead and its stops
could disagree with it. With this index the second insert fails, and the re-plan starts over on the row the first one
wrote (`RouteMoved`).

The legacy `/admin/delivery-routes` write endpoints, the only other writer of these rows, are removed in the same
change (D10). Every row the optimiser creates carries the driver's day start as `route_date`.

Duplicate rows already in the table make the index impossible to build. The upgrade refuses then rather than delete
anything, and names the pairs; docs/route_engine_concurrency_deploy_runbook.md has the pre-check and the clean-up.

Rollback strategy:
    downgrade() drops the index. Nothing else changes.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "7c2e9a4d1f60"
down_revision = "e7a4c9f32db5"
branch_labels = None
depends_on = None

INDEX = "uq_delivery_routes_driver_route_date"

DUPLICATES = sa.text(
    """
    SELECT delivery_person_id, route_date, COUNT(*) AS n
    FROM delivery_routes
    GROUP BY delivery_person_id, route_date
    HAVING COUNT(*) > 1
    ORDER BY delivery_person_id, route_date
    """
)


def upgrade():
    duplicates = op.get_bind().execute(DUPLICATES).fetchall()
    if duplicates:
        listed = ", ".join(f"driver {row[0]} on {row[1]} ({row[2]} rows)" for row in duplicates[:20])
        raise RuntimeError(
            f"delivery_routes has {len(duplicates)} driver/day pair(s) with more than one row: {listed}. "
            "Run the clean-up in docs/route_engine_concurrency_deploy_runbook.md, then migrate again."
        )
    op.create_index(INDEX, "delivery_routes", ["delivery_person_id", "route_date"], unique=True)


def downgrade():
    op.drop_index(INDEX, table_name="delivery_routes")
