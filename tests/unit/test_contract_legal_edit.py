"""The admin's legal edit and the stored-value review (plan 2026-12-21 Phase 3, Task 1). Pure: no app, no database."""

import pytest

from shared.contract_legal import (
    BLOCKING_STORED_FINDINGS,
    LEGAL_EDIT_PROBLEMS,
    LEGAL_FORMS,
    STORED_FINDINGS,
    LegalEdit,
    LegalEditProblem,
    check_legal_edit,
    stored_legal_findings,
    tax_id_conforms,
)
from tests.unit.test_contract_legal import TAX_ID_CASES

pytestmark = pytest.mark.unit


def test_vocabularies():
    assert LEGAL_EDIT_PROBLEMS == (
        "legal_name_required",
        "legal_name_too_long",
        "legal_form_unknown",
        "tax_id_nonconforming",
    )
    assert STORED_FINDINGS == (
        "legal_name_missing",
        "legal_name_is_contract_name",
        "legal_form_missing",
        "tax_id_missing",
        "inn_differs",
    )
    assert BLOCKING_STORED_FINDINGS == {"legal_name_missing", "tax_id_missing", "inn_differs"}


def test_a_clean_edit_is_normalised():
    assert check_legal_edit(legal_name="  Acme LLC ", legal_form=" llc ", tax_id="123 456-789") == LegalEdit(
        legal_name="Acme LLC", legal_form="llc", tax_id="123456789"
    )


@pytest.mark.parametrize("form, tax", [("", ""), (None, None), ("", None)])
def test_empty_form_and_tax_clear(form, tax):
    assert check_legal_edit(legal_name="Acme", legal_form=form, tax_id=tax) == LegalEdit("Acme", None, None)


def test_a_number_from_json_is_read_as_text():
    assert check_legal_edit(legal_name="Acme", legal_form="llc", tax_id=123456789) == LegalEdit(
        "Acme", "llc", "123456789"
    )


@pytest.mark.parametrize(
    "kwargs, problem",
    [
        ({"legal_name": None}, LegalEditProblem("legal_name", "legal_name_required")),
        ({"legal_name": " \t"}, LegalEditProblem("legal_name", "legal_name_required")),
        ({"legal_name": "x" * 256}, LegalEditProblem("legal_name", "legal_name_too_long")),
        # Spellings are the outlet map's job: the edit takes only the canonical values.
        ({"legal_form": "OOO"}, LegalEditProblem("legal_form", "legal_form_unknown")),
        ({"legal_form": "LLC"}, LegalEditProblem("legal_form", "legal_form_unknown")),
        ({"legal_form": "llc", "tax_id": "12345678901234"}, LegalEditProblem("tax_id", "tax_id_nonconforming")),
        ({"legal_form": None, "tax_id": "12345678"}, LegalEditProblem("tax_id", "tax_id_nonconforming")),
        ({"legal_form": "other", "tax_id": "12345678A"}, LegalEditProblem("tax_id", "tax_id_nonconforming")),
    ],
)
def test_problems_name_the_field_and_the_reason(kwargs, problem):
    base = {"legal_name": "Acme", "legal_form": None, "tax_id": None}
    assert check_legal_edit(**{**base, **kwargs}) == problem


def test_a_name_of_the_longest_length_is_accepted():
    assert check_legal_edit(legal_name="x" * 255, legal_form=None, tax_id=None) == LegalEdit("x" * 255, None, None)


def test_name_is_checked_before_form_before_tax():
    assert check_legal_edit(legal_name="", legal_form="bad", tax_id="1").field == "legal_name"
    assert check_legal_edit(legal_name="A", legal_form="bad", tax_id="1").field == "legal_form"


@pytest.mark.parametrize("form, tax, expected", TAX_ID_CASES)
def test_the_edit_agrees_with_the_check_rule(form, tax, expected):
    """The edit refuses exactly what the CHECK refuses, for every digit-only case Phase 2 pinned."""
    if tax is None or not tax.isdigit() or (form is not None and form not in LEGAL_FORMS):
        pytest.skip("not a digit-only case under a known form")
    result = check_legal_edit(legal_name="Acme", legal_form=form, tax_id=tax)
    assert isinstance(result, LegalEdit) is tax_id_conforms(form, tax) is expected


@pytest.mark.parametrize(
    "stored, findings",
    [
        ({}, ()),
        ({"legal_name": None}, ("legal_name_missing",)),
        ({"legal_name": "  "}, ("legal_name_missing",)),
        ({"legal_name": " water office "}, ("legal_name_is_contract_name",)),
        ({"legal_form": None}, ("legal_form_missing",)),
        ({"tax_id": None}, ("tax_id_missing",)),
        ({"bank_details_inn": "987654321"}, ("inn_differs",)),
        ({"bank_details_inn": " 123-456-789 "}, ()),
        ({"bank_details_inn": ""}, ()),
        (
            {"legal_name": None, "legal_form": None, "tax_id": None, "bank_details_inn": "1"},
            ("legal_name_missing", "legal_form_missing", "tax_id_missing", "inn_differs"),
        ),
    ],
)
def test_stored_findings(stored, findings):
    base = {
        "contract_name": "Water Office",
        "legal_name": "Acme LLC",
        "legal_form": "llc",
        "tax_id": "123456789",
        "bank_details_inn": None,
    }
    assert stored_legal_findings(**{**base, **stored}) == findings
