"""Which unique key a write lost on: the one reader of an `IntegrityError`'s violated constraint.

A check before a write reads what is committed, so two concurrent writers can both pass it; the unique index is the
last line. A service that maps that race to a 409 asks this which constraint was violated and maps only the names it
owns, re-raising anything else (a fault, not a race).
"""

from typing import Optional

from sqlalchemy.exc import IntegrityError


def violated_constraint(exc: IntegrityError) -> Optional[str]:
    """The name of the constraint (or unique index) `exc` violated, as Postgres reports it; None when the driver
    reports none (SQLite)."""
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
