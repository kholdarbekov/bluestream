"""Task 1's parity on a migrated Postgres: prod's `json` column cast to text and its `user_role` enum. A naive
negation kept only 10 of the 25 dev non-staff users here (it dropped the 15 SQL-NULL rows); the two-valued clause keeps all 25."""
import pytest

from business_app.models.user import User
from business_app.services.staff_service import StaffService
from shared.enums import UserType
from tests.unit.test_staff_member_parity import (
    assert_python_equals_sql, make_user, shape_rows, stored_staff_roles_is_sql_null,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("user_type", list(UserType), ids=lambda t: t.value)
def test_is_staff_matches_staff_member_clause_on_postgres(pg_db, user_type):
    assert_python_equals_sql(pg_db, shape_rows(pg_db, user_type))


def test_non_staff_clause_keeps_a_sql_null_customer_on_postgres(pg_db):
    customer = make_user(pg_db)
    assert stored_staff_roles_is_sql_null(pg_db, customer)
    assert User.query.filter(StaffService.non_staff_clause(), User.id == customer.id).count() == 1
    assert User.query.filter(StaffService.staff_member_clause(), User.id == customer.id).count() == 0
