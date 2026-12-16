"""Phase 1 Task 8 (spec §6.9 row 5; owner decisions O8, O9). The admin user form's type fences guard the
retired stored value 'staff', never staff-ness. Nobody is given 'staff'. A legacy staff-typed row keeps its
type and, from Phase 1, its company, tax ID and subtype on every save. A staff member by role (a promoted
customer, the dev 66/67 shape) keeps an editable customer type. Driven through the admin endpoints with
the body the Users page sends."""

from uuid import uuid4

import pytest

from business_app.models.user import User
from business_app.services.staff_service import StaffService
from business_app.utils.user_types import has_legacy_staff_type
from shared.enums import EntitySubtype, UserType
from tests.integration.reorder_reminder_builders import make_customer
from tests.integration.test_role_change_ends_sessions import _delivery_persons_form

pytestmark = pytest.mark.integration

ADMIN_USERS = "/api/v1/admin/users"
COMPANY, TAX_ID = "Dual Price Co", "301234567"


def _send(app, headers, method, url, body=None):
    return app.test_client().open(url, method=method, json=body, headers=headers)


def _published(app, headers, user_id):
    resp = _send(app, headers, "GET", f"{ADMIN_USERS}/{user_id}")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["data"]["user"]


def users_page_save(row, **edits):
    """Users.js: handleEditUser seeds the form from `row` (:898-912); handleCreateOrEditSubmit sends it (:915-933)."""
    values = {
        "first_name": row["first_name"] or "", "last_name": row["last_name"] or "",
        "phone": row["phone"] or "", "email": row["email"] or "",
        "user_type": row["user_type"] or "individual", "entity_subtype": row["entity_subtype"],
        "company_name": row["company_name"] or "", "tax_id": row["tax_id"] or "",
        "date_of_birth": None, "cod_debt_check_exempt": bool(row["cod_debt_check_exempt"]),
        **edits,
    }
    if values["user_type"] != "entity":
        values.update(company_name="", tax_id="", entity_subtype=None)
    return values


def _save(app, headers, user_id, body):
    return _send(app, headers, "PUT", f"{ADMIN_USERS}/{user_id}", body)


def _reloaded(db, user):
    db.session.expire_all()
    return db.session.get(User, user.id)


def _legal(user):
    return (user.user_type, user.entity_subtype, user.company_name, user.tax_id)


def _refused_on_user_type(resp):
    return resp.status_code == 400 and any(e.startswith("user_type:") for e in resp.get_json()["errors"])


def _legacy_row(db):
    """What a pre-Phase-1 promotion left behind: type stamped 'staff', company/tax/subtype kept (map-writers §2.1)."""
    legacy = make_customer(db, user_type=UserType.STAFF, staff_roles=["delivery_driver"],
                           entity_subtype=EntitySubtype.WORKPLACE, company_name=COMPANY)
    legacy.tax_id = TAX_ID
    db.session.commit()
    assert has_legacy_staff_type(legacy)
    return legacy


def test_editing_a_promoted_entity_keeps_company_tax_and_subtype(app, db, admin_claim_headers):
    person = make_customer(db, user_type=UserType.ENTITY, entity_subtype=EntitySubtype.WORKPLACE, company_name=COMPANY)
    person.tax_id = TAX_ID
    db.session.commit()
    promoted = _send(app, admin_claim_headers, *_delivery_persons_form(person))
    assert promoted.status_code == 201, promoted.get_data(as_text=True)
    person = _reloaded(db, person)
    assert StaffService.is_staff(person) and not has_legacy_staff_type(person)   # Task 7 kept the type
    row = _published(app, admin_claim_headers, person.id)
    assert row["user_type"] == "entity"

    saved = _save(app, admin_claim_headers, person.id, users_page_save(row, first_name="Bobur"))

    assert saved.status_code == 200, saved.get_data(as_text=True)
    person = _reloaded(db, person)
    assert _legal(person) == (UserType.ENTITY, EntitySubtype.WORKPLACE, COMPANY, TAX_ID)
    assert person.first_name == "Bobur"
    assert StaffService.is_staff(person)


def test_a_staff_roles_individual_may_be_retyped_like_any_customer(app, db, admin_claim_headers):
    driver = make_customer(db, staff_roles=["delivery_driver"])          # dev 66/67: individual, role customer
    assert StaffService.is_staff(driver) and not has_legacy_staff_type(driver)

    to_entity = _save(app, admin_claim_headers, driver.id, users_page_save(
        _published(app, admin_claim_headers, driver.id),
        user_type="entity", entity_subtype="workplace", company_name="Retyped LLC", tax_id=TAX_ID))
    assert to_entity.status_code == 200, to_entity.get_data(as_text=True)
    assert _legal(_reloaded(db, driver)) == (UserType.ENTITY, EntitySubtype.WORKPLACE, "Retyped LLC", TAX_ID)

    back = _save(app, admin_claim_headers, driver.id,
                 users_page_save(_published(app, admin_claim_headers, driver.id), user_type="individual"))
    assert back.status_code == 200, back.get_data(as_text=True)
    assert _legal(_reloaded(db, driver)) == (UserType.INDIVIDUAL, None, None, None)


def test_requesting_the_staff_type_is_refused_on_create_and_update(app, db, admin_claim_headers):
    phone = f"+99893{uuid4().int % 10**7:07d}"
    created = _send(app, admin_claim_headers, "POST", ADMIN_USERS,
                    {"first_name": "Ali", "last_name": "Valiyev", "phone": phone, "user_type": "staff"})
    assert _refused_on_user_type(created), created.get_data(as_text=True)
    assert User.query.filter_by(phone=phone).count() == 0

    customer, staff_by_role = make_customer(db), make_customer(db, staff_roles=["operator"])
    assert StaffService.is_staff(staff_by_role)
    for person in (customer, staff_by_role):
        asked = _save(app, admin_claim_headers, person.id,
                      users_page_save(_published(app, admin_claim_headers, person.id), user_type="staff"))
        assert _refused_on_user_type(asked), asked.get_data(as_text=True)
        assert _reloaded(db, person).user_type == UserType.INDIVIDUAL


def test_a_legacy_staff_typed_row_keeps_its_type_and_legal_data_on_save(app, db, admin_claim_headers):
    legacy = _legacy_row(db)
    row = _published(app, admin_claim_headers, legacy.id)
    body = users_page_save(row, first_name="Renamed")
    assert (body["user_type"], body["company_name"], body["tax_id"], body["entity_subtype"]) == ("staff", "", "", None)

    saved = _save(app, admin_claim_headers, legacy.id, body)

    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["user"]["company_name"] == COMPANY
    legacy = _reloaded(db, legacy)
    assert _legal(legacy) == (UserType.STAFF, EntitySubtype.WORKPLACE, COMPANY, TAX_ID)
    assert legacy.first_name == "Renamed"

    # A direct API caller cannot rewrite them either: the row has no customer type to edit (O9).
    rewrite = {**users_page_save(_published(app, admin_claim_headers, legacy.id)),
               "company_name": "Other LLC", "tax_id": "999999999", "entity_subtype": "grocery_store"}
    again = _save(app, admin_claim_headers, legacy.id, rewrite)
    assert again.status_code == 200, again.get_data(as_text=True)
    assert _legal(_reloaded(db, legacy)) == (UserType.STAFF, EntitySubtype.WORKPLACE, COMPANY, TAX_ID)


@pytest.mark.parametrize("asked", ["entity", "individual"])
def test_a_legacy_staff_typed_row_cannot_change_type(app, db, admin_claim_headers, asked):
    legacy = _legacy_row(db)
    edits = {"user_type": asked}
    if asked == "entity":
        edits.update(entity_subtype="workplace", company_name=COMPANY)

    refused = _save(app, admin_claim_headers, legacy.id,
                    users_page_save(_published(app, admin_claim_headers, legacy.id), **edits))

    assert _refused_on_user_type(refused), refused.get_data(as_text=True)
    assert _legal(_reloaded(db, legacy)) == (UserType.STAFF, EntitySubtype.WORKPLACE, COMPANY, TAX_ID)


def test_saving_a_legacy_staff_row_with_a_malformed_stored_tax_id_still_works(app, db, admin_claim_headers):
    """Outlet approval can copy a tax ID the admin validator rejects; the save leaves it alone, so never checks it."""
    legacy = _legacy_row(db)
    legacy.tax_id = "ab 1"
    db.session.commit()
    row = _published(app, admin_claim_headers, legacy.id)

    saved = _save(app, admin_claim_headers, legacy.id, users_page_save(row, phone="+998901234599"))

    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert _legal(_reloaded(db, legacy)) == (UserType.STAFF, EntitySubtype.WORKPLACE, COMPANY, "ab 1")
