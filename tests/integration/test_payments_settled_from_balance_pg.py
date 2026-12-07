"""Postgres: `payments.settled_from_balance` and the relaxed `ck_payments_cash_completed_requires_collector`.

Owner rule 7 (no phantom collector, B4 rework 2026-12-03): a CASH payment completed by money with no banknotes
behind it (late Click debit, cancelled Click/card order credit) records NO collector and is marked as settled from
the customer's balance. The CHECK becomes "cash AND completed => collected_by IS NOT NULL OR settled_from_balance".

The first four tests run on the migrated template copy (`pg_db`): the real CHECK fires on the raw row, its text names
the flag, and the model's column agrees with the migration's. The last two replay the migration on an EMPTY
transient database: the downgrade refuses (naming the rows, writing nothing) while a payment depends on the flag,
and otherwise restores the old CHECK and drops the column.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from business_app.models.user import User
from business_app.utils.password_security import hash_password
from shared.enums import UserRole, UserType
from tests.app_configs import postgres_app_config
from tests.integration.conftest import transient_pg_database
from tests.integration.test_sales_agent_pg_constraints import _constraint_def

CHECK_NAME = "ck_payments_cash_completed_requires_collector"
REVISION = "b4e7a2c9d031"
PARENT_REVISION = "5d3b9e1a7c24"

_INSERT_CASH_COMPLETED = (
    "INSERT INTO payments (payment_id, user_id, amount, currency, payment_method, status, amount_collected, "
    "outstanding_amount, collected_by, settled_from_balance, consume_marking_codes, paid_at, created_at, updated_at) "
    "VALUES (:payment_id, :user_id, 30000, 'UZS', 'cash', 'completed', 30000, 0, NULL, :settled, false, now(), "
    "now(), now()) RETURNING id"
)


def _make_customer(pg_db):
    user = User(
        email="settled.balance.pg@example.com",
        phone="+998900000231",
        password_hash=hash_password("CustPassword123!"),
        first_name="Balance",
        last_name="Customer",
        user_type=UserType.INDIVIDUAL,
        role=UserRole.CUSTOMER,
        is_verified=True,
        created_at=datetime.now(UTC),
    )
    pg_db.session.add(user)
    pg_db.session.flush()
    return user


def _insert_cash_completed(session_or_conn, *, user_id, settled, payment_id):
    return session_or_conn.execute(
        text(_INSERT_CASH_COMPLETED),
        {"payment_id": payment_id, "user_id": user_id, "settled": settled},
    ).scalar_one()


@pytest.mark.integration
class TestSettledFromBalanceCheck:
    def test_the_check_lets_balance_settle_a_cash_payment(self, pg_app, pg_db):
        customer = _make_customer(pg_db)
        pid = _insert_cash_completed(pg_db.session, user_id=customer.id, settled=True, payment_id="settled-bal-ok")
        pg_db.session.commit()

        persisted = pg_db.session.execute(
            text("SELECT status, collected_by, settled_from_balance FROM payments WHERE id = :pid"), {"pid": pid}
        ).one()
        assert tuple(persisted) == ("completed", None, True)

    def test_a_cash_payment_with_neither_still_breaks_the_named_check(self, pg_app, pg_db):
        customer = _make_customer(pg_db)
        pg_db.session.commit()

        with pytest.raises(IntegrityError) as exc_info:
            _insert_cash_completed(pg_db.session, user_id=customer.id, settled=False, payment_id="settled-bal-bad")
            pg_db.session.commit()
        pg_db.session.rollback()

        assert CHECK_NAME in str(exc_info.value)

    def test_the_check_text_names_the_flag(self, pg_app, pg_db):
        definition = _constraint_def(pg_db, "payments", CHECK_NAME)
        assert definition is not None
        assert "settled_from_balance" in definition
        assert "collected_by IS NOT NULL" in definition

    def test_model_matches_migration_for_the_flag(self, pg_app, pg_db):
        """Scoped to `payments.settled_from_balance` so unrelated drift never fails this; the CHECK text (which
        alembic does not compare) is pinned above."""
        from alembic.autogenerate import compare_metadata
        from alembic.migration import MigrationContext

        def include_object(obj, name, type_, reflected, compare_to):
            if type_ == "table":
                return name == "payments"
            return type_ == "column" and name == "settled_from_balance"

        context = MigrationContext.configure(
            pg_db.session.connection(),
            opts={"compare_type": True, "compare_server_default": True, "include_object": include_object},
        )

        assert compare_metadata(context, pg_db.metadata) == []


# --------------------------------------------------------------------------- #
# Downgrade policy, on an empty database replaying the real chain
# --------------------------------------------------------------------------- #
def _migration_app(database_url):
    from business_app import create_app

    return create_app(postgres_app_config(database_url))


def _rows(engine, sql, **params):
    """On a connection of its own: no session may hold a lock the migration's ALTER TABLE waits for."""
    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(sql), params)]


def _revision(engine):
    return _rows(engine, "SELECT version_num FROM alembic_version")[0][0]


def _has_flag_column(engine):
    return _rows(
        engine,
        "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'public' "
        "AND table_name = 'payments' AND column_name = 'settled_from_balance'",
    ) == [(1,)]


def _check_def(engine):
    return _rows(
        engine,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name "
        "AND conrelid = to_regclass('payments')::oid",
        name=CHECK_NAME,
    )[0][0]


@pytest.mark.integration
def test_downgrade_refuses_while_a_payment_was_settled_from_balance():
    """Rolling back would leave a CASH completed payment with no collector under the old CHECK. No collector is
    invented: the downgrade names the payment ids and refuses, writing nothing."""
    from alembic import command

    from business_app import db

    with transient_pg_database("settled_bal") as url:
        app = _migration_app(url)
        with app.app_context():
            config = app.extensions["migrate"].migrate.get_config()
            command.upgrade(config, REVISION)
            assert _revision(db.engine) == REVISION

            user_id = db.session.execute(
                User.__table__.insert().values(
                    phone="+998900000232", password_hash="not-a-real-hash", first_name="Balance"
                )
            ).inserted_primary_key[0]
            pid = _insert_cash_completed(db.session, user_id=user_id, settled=True, payment_id="settled-bal-mig")
            db.session.commit()
            db.session.remove()

            with pytest.raises(RuntimeError) as exc_info:
                command.downgrade(config, PARENT_REVISION)

            assert f"payment ids: [{pid}]" in str(exc_info.value)
            assert CHECK_NAME in str(exc_info.value)
            assert _revision(db.engine) == REVISION
            assert _has_flag_column(db.engine)
            assert "settled_from_balance" in _check_def(db.engine)
            assert _rows(
                db.engine, "SELECT collected_by, settled_from_balance FROM payments WHERE id = :pid", pid=pid
            ) == [(None, True)]
            db.engine.dispose()


@pytest.mark.integration
def test_downgrade_restores_the_old_check_when_nothing_needs_the_flag():
    from alembic import command

    from business_app import db

    with transient_pg_database("settled_bal") as url:
        app = _migration_app(url)
        with app.app_context():
            config = app.extensions["migrate"].migrate.get_config()
            command.upgrade(config, REVISION)

            command.downgrade(config, PARENT_REVISION)
            assert _revision(db.engine) == PARENT_REVISION
            assert not _has_flag_column(db.engine)
            old_check = _check_def(db.engine)
            assert "settled_from_balance" not in old_check
            assert "collected_by IS NOT NULL" in old_check

            command.upgrade(config, REVISION)
            assert _revision(db.engine) == REVISION
            assert _has_flag_column(db.engine)
            assert "settled_from_balance" in _check_def(db.engine)
            db.engine.dispose()
