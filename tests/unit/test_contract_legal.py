"""shared/contract_legal.py: the one legal-data rule (spec 2026-12-15 §5.2, §5.7, §7 Phase 2; plan 2026-12-21 O1, O3).

TAX_ID_CASES is DATA transcribed from O1, not a re-derivation. Task 2's Postgres test
(tests/integration/test_contract_legal_pg_constraints.py) runs the same rows through the real CHECK. Cyrillic is written
as escapes, because look-alike letters are the point of several cases.
"""

from dataclasses import FrozenInstanceError

import pytest

from shared.contract_legal import (
    LEGAL_FORM_MAX_LENGTH,
    LEGAL_FORMS,
    LEGAL_NAME_MAX_LENGTH,
    REVIEW_REASONS,
    TAX_ID_MAX_LENGTH,
    TAX_ID_PATTERNS,
    ContractLegal,
    contract_legal_form_from_outlet,
    normalize_tax_id,
    resolve_contract_legal,
    tax_id_check_sql,
    tax_id_conforms,
)
from tests.unit.test_shared_modules_load_without_the_backend import _load_without_the_backend

pytestmark = pytest.mark.unit

NINE, TEN, ELEVEN, THIRTEEN, FOURTEEN = "123456789", "1234567890", "12345678901", "1234567890123", "12345678901234"
OOO_CYR, IP, CHP, AO_CYR = "ООО", "ИП", "ЧП", "АО"  # ООО, ИП, ЧП, АО

# (legal_form, tax_id as stored, conforms). O1: LLC / private enterprise / JSC 9 digits; YaTT 9 or 14; other and no
# form 9-14. The CHECK never normalises, so these are raw stored values.
TAX_ID_CASES = [
    ("llc", None, True),
    ("yatt", None, True),
    ("private_enterprise", None, True),
    ("jsc", None, True),
    ("other", None, True),
    (None, None, True),
    ("llc", NINE, True),
    ("llc", "12345678", False),
    ("llc", TEN, False),
    ("llc", FOURTEEN, False),
    ("private_enterprise", NINE, True),
    ("private_enterprise", FOURTEEN, False),
    ("jsc", NINE, True),
    ("jsc", TEN, False),
    ("yatt", NINE, True),
    ("yatt", FOURTEEN, True),
    ("yatt", TEN, False),
    ("yatt", THIRTEEN, False),
    ("other", NINE, True),
    ("other", ELEVEN, True),
    ("other", FOURTEEN, True),
    ("other", "12345678", False),
    (None, NINE, True),
    (None, ELEVEN, True),
    (None, FOURTEEN, True),
    (None, "12345678", False),
    ("llc", "123-456-789", False),
    (None, "123 456 789", False),
    ("llc", "123456789\n", False),
    ("llc", "AB-123", False),
    (None, "AB12345678", False),
    ("other", "1234567890123A", False),
    (None, "", False),
    ("llc", "١٢٣٤٥٦٧٨٩", False),  # Arabic-Indic digits are not [0-9]
    (None, "123456789012345", False),
    ("other", "123456789012345", False),  # longer than the column
]

NORMALIZE_CASES = [
    (None, None),
    ("", None),
    ("   ", None),
    ("-", None),
    (" - - ", None),
    (NINE, NINE),
    (" 123 456 789 ", NINE),
    ("123-456-789", NINE),
    ("12 34\t56\n789", NINE),  # no-break space, tab and newline are whitespace
    ("ab-123", "ab123"),  # letters stay as typed: no case change
    ("12/345/6789", "12/345/6789"),  # a slash is not stripped
    ("123–456–789", "123–456–789"),  # an en dash is not "-"
]

FORM_CASES = [
    # spec §5.7, every spelling as written there
    ("OOO", "llc"),
    ("MChJ", "llc"),
    (OOO_CYR, "llc"),
    ("YaTT", "yatt"),
    (IP, "yatt"),
    ("YATT", "yatt"),
    ("XK", "private_enterprise"),
    (CHP, "private_enterprise"),
    ("AJ", "jsc"),
    (AO_CYR, "jsc"),
    # case
    ("ooo", "llc"),
    ("mchj", "llc"),
    ("MCHJ", "llc"),
    ("ооо", "llc"),
    ("ип", "yatt"),
    ("yatt", "yatt"),
    ("Xk", "private_enterprise"),
    ("aj", "jsc"),
    # surrounding spaces, quotes and dots
    ("  OOO  ", "llc"),
    ('"MChJ"', "llc"),
    (f"«{OOO_CYR}»", "llc"),
    ("YaTT.", "yatt"),
    (f"'{IP}'", "yatt"),
    ("“XK”", "private_enterprise"),
    (f" {AO_CYR}. ", "jsc"),
    # Latin and Cyrillic look-alikes swapped or mixed
    ("OОO", "llc"),
    ("AO", "jsc"),
    ("ХК", "private_enterprise"),
    # canonical values map to themselves
    ("llc", "llc"),
    ("yatt", "yatt"),
    ("private_enterprise", "private_enterprise"),
    ("jsc", "jsc"),
    ("other", "other"),
    ("LLC", "llc"),
    ("Private_Enterprise", "private_enterprise"),
    # anything else
    (None, None),
    ("", None),
    ("   ", None),
    ('""', None),
    ("Kooperativ", None),
    ("OOO MChJ", None),
    (f"{OOO_CYR} «Ромашка»", None),  # ООО «Ромашка»: a form plus a name
    ("O.O.O", None),
    ("МЧЖ", None),
    ("ЯТТ", None),
    ("АЖ", None),  # МЧЖ, ЯТТ, АЖ: not in §5.7
]

C = dict(contract_name="C", owner_company_name="Co", owner_tax_id=None)
RESOLVE_CASES = [
    pytest.param(  # the approval copies the outlet tax ID onto the new user too (outlet_service.py:968)
        dict(
            contract_name="Shop (sales agent onboarding)",
            owner_company_name="Shop",
            owner_tax_id="AB-123",
            outlet_legal_form="MChJ",
            outlet_tax_id="AB-123",
            outlet_count=1,
        ),
        ContractLegal("Shop", "llc", None, ("outlet_tax_id_nonconforming", "owner_tax_id_nonconforming")),
        id="spec-phase2-MChJ-AB-123",
    ),
    pytest.param(dict(C), ContractLegal("Co", None, None, ()), id="nothing-to-review"),
    pytest.param(
        dict(C, owner_tax_id="987654321", outlet_tax_id="123 456 789", outlet_count=1),
        ContractLegal("Co", None, NINE, ("tax_id_sources_differ",)),
        id="outlet-first",
    ),
    pytest.param(
        dict(C, owner_tax_id="987-654-321", outlet_legal_form="OOO", outlet_tax_id=FOURTEEN, outlet_count=1),
        ContractLegal("Co", "llc", "987654321", ("outlet_tax_id_nonconforming",)),
        id="llc-14-falls-to-owner",
    ),
    pytest.param(
        dict(C, outlet_legal_form=IP, outlet_tax_id=FOURTEEN, outlet_count=1),
        ContractLegal("Co", "yatt", FOURTEEN, ()),
        id="yatt-pinfl",
    ),
    pytest.param(dict(C, owner_tax_id="1234-5678-9012-34"), ContractLegal("Co", None, FOURTEEN, ()), id="O1-no-form"),
    pytest.param(
        dict(C, owner_tax_id=NINE, outlet_tax_id="123-456-789", outlet_count=1),
        ContractLegal("Co", None, NINE, ()),
        id="same-tax-id-after-normalising",
    ),
    pytest.param(
        dict(C, contract_name="  suv ", owner_company_name=None),
        ContractLegal("suv", None, None, ("legal_name_from_contract_name",)),
        id="no-company-dev-contract-6",
    ),
    pytest.param(
        dict(C, contract_name=5, owner_company_name=None),
        ContractLegal("5", None, None, ("legal_name_from_contract_name",)),
        id="numeric-contract-name-from-raw-admin-json",
    ),
    pytest.param(
        dict(C, contract_name="suv", owner_company_name="   "),
        ContractLegal("suv", None, None, ("legal_name_from_contract_name",)),
        id="blank-company",
    ),
    pytest.param(
        dict(C, owner_company_name="  " + "A" * 300 + " "),
        ContractLegal("A" * 255, None, None, ()),
        id="company-trimmed-to-255",
    ),
    pytest.param(
        dict(C, outlet_legal_form="Kooperativ", outlet_tax_id=NINE, outlet_count=1),
        ContractLegal("Co", None, NINE, ("legal_form_unmapped",)),
        id="unmapped-form-keeps-a-good-tax-id",
    ),
    pytest.param(
        dict(C, owner_tax_id=NINE, bank_details_inn="111111111"),
        ContractLegal("Co", None, NINE, ("inn_differs",)),
        id="O3-inn-differs",
    ),
    pytest.param(
        dict(C, owner_tax_id=NINE, bank_details_inn="123-456-789"),
        ContractLegal("Co", None, NINE, ()),
        id="O3-inn-equal-after-normalising",
    ),
    pytest.param(dict(C, bank_details_inn=""), ContractLegal("Co", None, None, ()), id="O3-empty-inn-dev-shape"),
    pytest.param(
        dict(C, bank_details_inn=NINE), ContractLegal("Co", None, None, ("inn_differs",)), id="O3-inn-is-never-copied"
    ),
    pytest.param(dict(C, outlet_count=2), ContractLegal("Co", None, None, ("several_outlets",)), id="several-outlets"),
    pytest.param(
        dict(
            contract_name="suv",
            owner_company_name=None,
            owner_tax_id="XY-2",
            outlet_legal_form="Kooperativ",
            outlet_tax_id="AB-1",
            bank_details_inn="5",
            outlet_count=3,
        ),
        ContractLegal(
            "suv",
            None,
            None,
            (
                "legal_name_from_contract_name",
                "legal_form_unmapped",
                "outlet_tax_id_nonconforming",
                "owner_tax_id_nonconforming",
                "inn_differs",
                "several_outlets",
            ),
        ),
        id="every-reason-in-REVIEW_REASONS-order",
    ),
]


def test_the_vocabulary_and_the_lengths_are_pinned():
    assert LEGAL_FORMS == ("llc", "yatt", "private_enterprise", "jsc", "other")
    assert set(TAX_ID_PATTERNS) == {*LEGAL_FORMS, None}
    assert (LEGAL_NAME_MAX_LENGTH, TAX_ID_MAX_LENGTH, LEGAL_FORM_MAX_LENGTH) == (255, 14, 20)
    assert max(len(form) for form in LEGAL_FORMS) <= LEGAL_FORM_MAX_LENGTH
    assert REVIEW_REASONS == (
        "legal_name_from_contract_name",
        "legal_form_unmapped",
        "outlet_tax_id_nonconforming",
        "owner_tax_id_nonconforming",
        "tax_id_sources_differ",
        "inn_differs",
        "several_outlets",
    )


@pytest.mark.parametrize("legal_form, tax_id, conforms", TAX_ID_CASES)
def test_tax_id_conforms(legal_form, tax_id, conforms):
    assert tax_id_conforms(legal_form, tax_id) is conforms


def test_every_pattern_is_anchored_and_safe_inside_a_sql_literal():
    for pattern in TAX_ID_PATTERNS.values():
        assert pattern.startswith("^") and pattern.endswith("$"), pattern
        assert "'" not in pattern and "\\" not in pattern, pattern  # Postgres and Python read it alike


@pytest.mark.parametrize("raw, normalized", NORMALIZE_CASES)
def test_normalize_tax_id_drops_only_whitespace_and_dashes(raw, normalized):
    assert normalize_tax_id(raw) == normalized


@pytest.mark.parametrize("text, legal_form", FORM_CASES)
def test_contract_legal_form_from_outlet(text, legal_form):
    assert contract_legal_form_from_outlet(text) == legal_form


@pytest.mark.parametrize("sources, expected", RESOLVE_CASES)
def test_resolve_contract_legal(sources, expected):
    legal = resolve_contract_legal(**sources)

    assert legal == expected
    assert tax_id_conforms(legal.legal_form, legal.tax_id)  # never a CHECK violation
    assert legal.legal_form is None or legal.legal_form in LEGAL_FORMS
    assert len(legal.legal_name) <= LEGAL_NAME_MAX_LENGTH
    assert list(legal.review_reasons) == [r for r in REVIEW_REASONS if r in legal.review_reasons]


def test_contract_legal_is_frozen():
    legal = resolve_contract_legal(**C)
    with pytest.raises(FrozenInstanceError):
        legal.tax_id = NINE


def test_tax_id_check_sql_is_one_case_with_an_arm_per_form():
    sql = tax_id_check_sql()

    assert sql.startswith(
        f"CASE WHEN tax_id IS NULL THEN true WHEN legal_form IS NULL THEN tax_id ~ '{TAX_ID_PATTERNS[None]}' "
    )
    for form in LEGAL_FORMS:
        assert sql.count(f" WHEN legal_form = '{form}' THEN tax_id ~ '{TAX_ID_PATTERNS[form]}'") == 1, form
    assert sql.endswith(" ELSE false END")
    assert sql.count("WHEN ") == len(LEGAL_FORMS) + 2


def test_the_module_loads_without_business_app():
    result = _load_without_the_backend("shared.contract_legal")
    assert result.returncode == 0, result.stderr
