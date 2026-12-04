"""Postgres: the confirmation unmark waits at most `UNMARK_LOCK_TIMEOUT_MS` for the Payment row (lock audit L9).

`_unmark_for_the_sweep` runs in a session of its own from the after-commit hook. Under eager Celery its caller's
transaction can hold the very payment row it waits for; it used to wait without end. It now gives up at the bound; the
payment keeps its mark, so the side-effect sweep does not re-send that confirmation, and the failure is logged at ERROR
with ids only.
"""

import logging
import threading
import time
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from business_app.models.payment import Payment
from business_app.models.user import User
from business_app.services.payment_service import PaymentService
from business_app.utils.password_security import hash_password
from business_app.utils.payment_confirmation_dispatch import (
    UNMARK_LOCK_TIMEOUT_MS,
    _leave_for_the_sweep,
)
from shared.enums import UserRole, UserType

MARK = "2026-12-03T10:00:00+00:00"
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_new_deadlocks")]


def _click_payment_marked(pg_db) -> int:
    user = User(
        email="unmark.bound.pg@example.com",
        phone="+998900000391",
        password_hash=hash_password("CustPassword123!"),
        first_name="Unmark",
        last_name="Bound",
        user_type=UserType.INDIVIDUAL,
        role=UserRole.CUSTOMER,
        is_verified=True,
        created_at=datetime.now(UTC),
    )
    pg_db.session.add(user)
    pg_db.session.flush()
    payment_id = pg_db.session.execute(
        text(
            "INSERT INTO payments (payment_id, user_id, amount, currency, payment_method, status, amount_collected, "
            "outstanding_amount, consume_marking_codes, provider_data, paid_at, created_at, updated_at) "
            "VALUES ('unmark-bound', :uid, 30000, 'UZS', 'click', 'completed', 30000, 0, false, "
            "CAST(:pd AS json), now(), now(), now()) RETURNING id"
        ),
        {"uid": user.id, "pd": '{"post_payment": {"confirmation_enqueued_at": "%s"}}' % MARK},
    ).scalar_one()
    pg_db.session.commit()
    return payment_id


@pytest.fixture
def dispatch_errors():
    """The ERROR records of the dispatch module's own logger (attached to it: the app's logging config may not
    propagate to the root handler `caplog` uses)."""
    records = []

    class _Collect(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.ERROR:
                records.append(record)

    target = logging.getLogger("business_app.utils.payment_confirmation_dispatch")
    handler = _Collect(level=logging.ERROR)
    target.addHandler(handler)
    previous_disabled = target.disabled
    target.disabled = False
    yield records
    target.removeHandler(handler)
    target.disabled = previous_disabled


def _leave(engine, payment_id) -> None:
    _leave_for_the_sweep(
        engine, payment_id, {"mark": MARK, "rail": "click", "bot_payload": None, "resend": False}
    )


def _post_payment(pg_db, payment_id) -> dict:
    pg_db.session.expire_all()
    return dict(pg_db.session.get(Payment, payment_id).provider_data["post_payment"])


def _pooled_lock_timeout(pg_db) -> str:
    """`SHOW lock_timeout` on a pooled connection: whatever the server and the pool give every session."""
    with pg_db.engine.connect() as connection:
        return connection.execute(text("SHOW lock_timeout")).scalar_one()


def test_an_unmark_behind_a_held_payment_gives_up_within_its_bound(pg_app, pg_db, dispatch_errors):
    payment_id = _click_payment_marked(pg_db)
    # The test's own session holds the payment, as an outer transaction does under eager Celery.
    pg_db.session.execute(text("SELECT id FROM payments WHERE id = :p FOR UPDATE"), {"p": payment_id})

    engine = pg_db.engine  # a thread has no app context
    elapsed = {}

    def _run():
        started = time.monotonic()
        _leave(engine, payment_id)
        elapsed["s"] = time.monotonic() - started

    thread = threading.Thread(target=_run)
    thread.start()
    thread.join(UNMARK_LOCK_TIMEOUT_MS / 1000 + 5)
    alive = thread.is_alive()
    pg_db.session.commit()  # release the row either way
    thread.join(30)

    assert not alive, "the unmark was still waiting past its bound"
    assert UNMARK_LOCK_TIMEOUT_MS / 1000 - 0.5 <= elapsed["s"] < UNMARK_LOCK_TIMEOUT_MS / 1000 + 5
    assert [r.getMessage() for r in dispatch_errors] == [
        f"Failed to unmark payment {payment_id} for the side-effect sweep"
    ]
    # The mark is untouched, so no re-driver (the sweep reads it) sends that confirmation again.
    assert _post_payment(pg_db, payment_id) == {"confirmation_enqueued_at": MARK}
    assert PaymentService.payment_confirmation_dispatched(pg_db.session.get(Payment, payment_id)) is True


def test_an_unmark_of_a_free_payment_is_unchanged_and_the_timeout_does_not_leak(pg_app, pg_db, dispatch_errors):
    payment_id = _click_payment_marked(pg_db)
    lock_timeout_before = _pooled_lock_timeout(pg_db)

    _leave(pg_db.engine, payment_id)

    assert dispatch_errors == []
    post_payment = _post_payment(pg_db, payment_id)
    assert "confirmation_enqueued_at" not in post_payment
    assert post_payment["confirmation_unsent_at"]
    # The bound was local to that one transaction: no pooled connection keeps it.
    assert _pooled_lock_timeout(pg_db) == lock_timeout_before
