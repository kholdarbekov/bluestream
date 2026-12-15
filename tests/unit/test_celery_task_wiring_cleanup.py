"""Regression/wiring tests for 5 dormant cleanup / growth-prevention Celery tasks.

These tasks all exist with real logic delegating to services (SessionCleanupService,
InventoryService, direct model deletes) but historically had no beat_schedule entry.
Before wiring each into `business_app/tasks/celery_app.py`, prove it actually runs
clean against a seeded/empty DB (TDD gate) — a task that raises, or that always
returns an ``"error"`` key because it references a nonexistent column/attribute,
must NOT be wired.

Also asserts the beat_schedule carries an entry for every task that *is* wired,
and that each entry's dotted task path resolves to a real, importable task.
"""

import importlib
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest import mock

import pytest

from business_app.models.payment import PaymentTransaction
from business_app.tasks import payment_tasks, sales_agent_tasks, session_tasks, inventory_tasks


@pytest.fixture(scope="module")
def celery_app_module(app):
    """Import ``business_app.tasks.celery_app`` exactly once, safely.

    Its module-level ``celery = make_celery()`` calls the bare ``create_app()``
    (no config override). Under FLASK_ENV=testing (the whole suite's env) that
    trips a pre-existing, unrelated ordering bug in ``create_app()``:
    ``TestingConfig.init_app()`` runs ``db.create_all()`` before
    ``db.init_app(app)`` has bound ``db`` to the freshly constructed Flask app,
    raising RuntimeError. Fixing that is out of scope for this task (it is a
    general create_app() bootstrap issue, not one of the 6 cleanup tasks), so
    instead we monkeypatch ``business_app.create_app`` for the single call
    ``make_celery()`` makes at import time, handing back the already-initialized
    pytest ``app`` fixture instead of letting it build a broken one from scratch.
    """
    module_name = "business_app.tasks.celery_app"
    if module_name not in sys.modules:
        with mock.patch("business_app.create_app", return_value=app):
            import business_app.tasks.celery_app  # noqa: F401
    return sys.modules[module_name]


@pytest.mark.unit
class TestCleanupInactiveUsersTask:
    """session_tasks.cleanup_inactive_users_task — delegates to SessionCleanupService.cleanup_inactive_users."""

    def test_runs_clean_and_marks_stale_user_inactive(self, db, sample_user):
        stale = datetime.now(timezone.utc) - timedelta(days=400)
        sample_user.last_login = stale
        sample_user.created_at = stale
        sample_user.status = "active"
        db.session.commit()

        result = session_tasks.cleanup_inactive_users_task.run()

        assert result.get("errors", 0) == 0, f"task reported errors: {result}"
        assert result["users_marked_inactive"] >= 1


@pytest.mark.unit
class TestCleanupOrphanedDataTask:
    """session_tasks.cleanup_orphaned_data_task — delegates to SessionCleanupService.cleanup_orphaned_data."""

    def test_runs_clean_against_empty_db(self, db):
        result = session_tasks.cleanup_orphaned_data_task.run()

        assert result.get("errors", 0) == 0, f"task reported errors: {result}"
        assert "orphaned_sessions_removed" in result

    def test_runs_clean_and_clears_expired_reset_token(self, db, sample_user):
        sample_user.password_reset_token = "some-token"
        sample_user.password_reset_expires = datetime.now(timezone.utc) - timedelta(hours=1)
        db.session.commit()

        result = session_tasks.cleanup_orphaned_data_task.run()

        assert result.get("errors", 0) == 0, f"task reported errors: {result}"
        assert result["password_reset_tokens_cleared"] >= 1


@pytest.mark.unit
class TestSessionCleanupHealthCheck:
    """session_tasks.session_cleanup_health_check — read-only threshold check."""

    def test_runs_clean_against_empty_db(self, db):
        result = session_tasks.session_cleanup_health_check.run()

        assert result["status"] in ("healthy", "warning", "error")
        assert "statistics" in result


@pytest.mark.unit
class TestCleanupOldPaymentRecords:
    """payment_tasks.cleanup_old_payment_records — deletes old PaymentTransaction rows."""

    def test_runs_clean_and_deletes_old_transaction(self, db, sample_payment):
        old = datetime.now(timezone.utc) - timedelta(days=1900)  # past the five-year retention (1825 days)
        txn = PaymentTransaction(
            payment_id=sample_payment.id,
            transaction_type="charge",
            amount=Decimal("15000.00"),
            currency="UZS",
            status="success",
            success=True,
        )
        db.session.add(txn)
        db.session.commit()
        txn.created_at = old
        db.session.commit()

        result = payment_tasks.cleanup_old_payment_records.run()

        assert "error" not in result, f"task failed: {result}"
        assert result["deleted_count"] >= 1


@pytest.mark.unit
class TestCleanupExpiredInventoryReservations:
    """inventory_tasks.cleanup_expired_inventory_reservations — delegates to InventoryService.cleanup_expired_reservations."""

    def test_runs_clean_against_empty_reservations(self, db):
        # InventoryService lazily initializes its Redis client on first use and
        # caches it on the module-level singleton for the life of the process —
        # exactly what happens in a real celery worker once any order flow calls
        # reserve_inventory(). Prime it the same way here so this test reflects a
        # warm worker rather than an artificial cold-start.
        from business_app.services.inventory_service import get_inventory_service

        get_inventory_service()._get_redis_client()

        result = inventory_tasks.cleanup_expired_inventory_reservations.run()

        assert "error" not in result, f"task failed: {result}"
        assert result["success"] is True
        assert result["cleaned_count"] == 0


@pytest.mark.unit
class TestBeatScheduleWiring:
    """Every task wired in this batch must have a beat_schedule entry whose
    dotted `task` path resolves to a real, registered Celery task."""

    EXPECTED_KEYS = [
        "cleanup-inactive-users",
        "cleanup-orphaned-data",
        "session-cleanup-health-check",
        "cleanup-old-payment-records",
        "cleanup-expired-inventory-reservations",
    ]

    @pytest.mark.parametrize("key", EXPECTED_KEYS)
    def test_beat_entry_exists_and_task_is_registered(self, celery_app_module, key):
        schedule = celery_app_module.celery.conf.beat_schedule
        assert key in schedule, f"missing beat_schedule entry: {key}"

        entry = schedule[key]
        task_path = entry["task"]
        module_path, _, attr_name = task_path.rpartition(".")
        module = importlib.import_module(module_path)
        task_obj = getattr(module, attr_name, None)
        assert task_obj is not None, f"beat entry {key!r} points at unresolvable task {task_path!r}"
        assert hasattr(task_obj, "run"), f"{task_path!r} does not look like a Celery task"

        has_time_limit = "time_limit" in entry or "time_limit" in entry.get("options", {})
        assert has_time_limit, f"beat entry {key!r} has no time_limit"


@pytest.mark.unit
class TestSalesPayLedgerSync:
    """sales_agent_tasks.sync_pay_ledger: the nightly sales-pay ledger sync (spec §4.14).

    Addressed by `name="sales.sync_pay_ledger"`, so `TestBeatScheduleWiring`'s dotted-path
    import cannot resolve it: tests/unit/test_sales_beat_entries.py pins its name and
    schedule against the registry, and this class pins the rest of this file's contract.
    """

    def test_runs_clean_before_pay_has_started(self, db):
        result = sales_agent_tasks.sync_pay_ledger.run()

        assert result == {
            "success": True,
            "agents": 0,
            "credited": 0,
            "reversed": 0,
            "differences": 0,
            "bonuses": 0,
            "skipped_no_terms": [],
            "skipped_future": [],
            "failed": [],
            "conflicts": 0,
            "skipped": "not_started",
        }

    def test_its_beat_entry_carries_a_time_limit(self, celery_app_module):
        entry = celery_app_module.celery.conf.beat_schedule["sync-sales-pay-ledger"]

        assert entry["options"] == {"time_limit": 900}
