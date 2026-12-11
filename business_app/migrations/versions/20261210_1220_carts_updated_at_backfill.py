"""carts updated_at backfill: a cart's last activity is the newest of its own stamp and its lines'

Revision ID: e7a4c9f32db5
Revises: d6f3b8e21ca4
Create Date: 2026-12-10 12:20:00.000000

Spec: docs/superpowers/specs/2026-12-10-unfinished-signup-checkout-reminders-design.md §6.
Until now a line change (add, quantity, remove) left `carts.updated_at` behind, so a cart looked idle while its
lines were fresh. `CartService` now stamps the cart on every line change; this moves the existing stamps to
`greatest(carts.updated_at, max(cart_items.updated_at))`. Data only, no schema change. Rows already at or past
their newest line are untouched, so a second run moves nothing.

Rollback strategy:
    downgrade() is a no-op. The upgrade only moved stamps forward to a truer value; the earlier, wrong stamps are
    not kept, and nothing reads them.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "e7a4c9f32db5"
down_revision = "d6f3b8e21ca4"
branch_labels = None
depends_on = None

BACKFILL = sa.text(
    """
    UPDATE carts SET updated_at = (SELECT MAX(ci.updated_at) FROM cart_items ci WHERE ci.cart_id = carts.id)
    WHERE EXISTS (SELECT 1 FROM cart_items ci WHERE ci.cart_id = carts.id AND ci.updated_at > carts.updated_at)
    """
)


def backfill(bind) -> int:
    """Move every cart's stamp to its newest line's, when that is newer. Returns the rows moved."""
    return bind.execute(BACKFILL).rowcount


def upgrade():
    backfill(op.get_bind())


def downgrade():
    """No-op: the upgrade only moved stamps forward to a truer value; nothing to restore."""
