"""Clear the cached customer category list when what it says changes (spec 2026-11-18 §6.9).

`GET /api/v1/products/categories` is cached (`@cache_response`, API_CACHE_CATEGORIES_SECONDS) and publishes each
category's `kind` and `has_active_products`, which the customer bot draws the accessories row from. A product
switched on or off and a category changed must reach it at once, from whichever route wrote them (the admin product
save and Delete, the bulk actions, the category create/edit/delete pages). One detector here, rather than a clear in
every one of those routes.

- The detector. One `before_flush` listener flags the session's transaction when the flush inserts or deletes a
  `Product` or a `ProductCategory`, changes `Product.is_active` / `Product.category_id`, or changes any column of a
  `ProductCategory`. Never "the product is dirty": every order decrements a product's stock. Attribute history only,
  so it loads nothing and runs no SQL; a failure inside it is logged, never raised into the write.
- The drain. One `after_commit` listener clears the cached list (every language and query) once per committed
  transaction that was flagged, through `decorators.invalidate_cache`, the clear the price-change switch already uses
  for the product lists. A rollback drops the flag; a SAVEPOINT release or rollback is not the transaction.
Modelled on `indexnow_dispatch`.
"""

import itertools
import logging

from flask import current_app
from sqlalchemy import event
from sqlalchemy import inspect as sa_inspect

from business_app.models.product import Product, ProductCategory
from business_app.utils.decorators import invalidate_cache

logger = logging.getLogger(__name__)

# The session.info flag of a transaction that changed what the customer category list says.
PENDING_KEY = "pending_category_list_clear"

# Guard so repeated create_app() calls (tests) don't stack duplicate listeners.
_REGISTERED = False

# What decides a category's `has_active_products`.
_LISTED_PRODUCT_COLUMNS = (Product.is_active, Product.category_id)


def _changes_listed_facts(session) -> bool:
    for instance in itertools.chain(session.new, session.deleted):
        if isinstance(instance, (Product, ProductCategory)):
            return True
    for instance in session.dirty:
        if isinstance(instance, ProductCategory) and session.is_modified(instance, include_collections=False):
            return True
        if isinstance(instance, Product):
            attrs = sa_inspect(instance).attrs
            if any(attrs[column.key].history.has_changes() for column in _LISTED_PRODUCT_COLUMNS):
                return True
    return False


def clear_cached_category_lists() -> None:
    """Delete every cached `/products/categories` answer (the list and each category, all languages). Never raises."""
    try:
        prefix = current_app.config["API_PREFIX"]
        invalidate_cache(f"response:*:{prefix}/products/categories*")
    except Exception:  # noqa: BLE001 - a cache: the entry expires by itself
        logger.warning("category list: could not clear the cached answers", exc_info=True)


def register_category_cache_dispatch(db) -> None:
    """Attach the detector (before_flush) and the drain (after_commit / after_rollback) to db.session once."""
    global _REGISTERED
    if _REGISTERED:
        return

    session_cls = db.session

    @event.listens_for(session_cls, "before_flush")
    def _detect_listed_facts(session, flush_context, instances):  # noqa: ANN001
        try:
            if not session.info.get(PENDING_KEY) and _changes_listed_facts(session):
                session.info[PENDING_KEY] = True
        except Exception:  # noqa: BLE001 - never fail the write
            logger.warning("category list: the commit detector failed; this flush clears nothing", exc_info=True)

    @event.listens_for(session_cls, "after_commit")
    def _clear_on_commit(session):  # noqa: ANN001
        if session.in_nested_transaction():
            return  # a SAVEPOINT release: the transaction has not committed yet
        if session.info.pop(PENDING_KEY, None):
            clear_cached_category_lists()

    @event.listens_for(session_cls, "after_rollback")
    def _discard_on_rollback(session):  # noqa: ANN001
        if session.in_nested_transaction():
            return  # a SAVEPOINT rollback: the outer transaction may still commit what was flagged before it
        session.info.pop(PENDING_KEY, None)

    _REGISTERED = True
