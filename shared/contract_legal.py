"""Contract legal data: the one rule (spec 2026-12-15 §5.2, §5.7, §7 Phase 2; plan 2026-12-21 O1-O3).

Read by the model CHECKs (business_app/models/corporate.py), the migration's frozen copy
(20261222_1000_add_contract_legal_fields.py), the dual-write in CorporateContractService.create_contract,
scripts/backfill_contract_legal.py, the admin's legal edit in CorporateContractService.update_contract
(`check_legal_edit`, Phase 3) and the Phase 3 worklist's legal section, scripts/customer_type_phase3_worklist.py
(`stored_legal_findings`). tests/integration/test_contract_legal_pg_constraints.py proves that the Python check and the
database CHECK agree. Pure: never imports business_app, because the backfill may not (spec §7 rules).
"""

import re
from dataclasses import dataclass
from typing import Any, Optional, Union

LEGAL_FORMS: tuple[str, ...] = ("llc", "yatt", "private_enterprise", "jsc", "other")

# O1 (D11, accountant). Anchored patterns that Python (`re.fullmatch`) and Postgres (`~`) read the same way: ASCII
# [0-9] only, never \d. A tax ID with no legal form is held to `other`'s range.
TAX_ID_PATTERNS: dict[Optional[str], str] = {
    "llc": "^[0-9]{9}$",
    "yatt": "^([0-9]{9}|[0-9]{14})$",
    "private_enterprise": "^[0-9]{9}$",
    "jsc": "^[0-9]{9}$",
    "other": "^[0-9]{9,14}$",
    None: "^[0-9]{9,14}$",
}
LEGAL_NAME_MAX_LENGTH = 255
TAX_ID_MAX_LENGTH = 14
LEGAL_FORM_MAX_LENGTH = 20
REVIEW_REASONS: tuple[str, ...] = (
    "legal_name_from_contract_name",
    "legal_form_unmapped",
    "outlet_tax_id_nonconforming",
    "owner_tax_id_nonconforming",
    "tax_id_sources_differ",
    "inn_differs",
    "several_outlets",
)

# Spec §5.7, as written there. Each canonical value also maps to itself. The Cyrillic spellings are literal Cyrillic
# letters, not Latin look-alikes (the trailing comments repeat them).
_SPELLINGS = {
    "llc": ("OOO", "MChJ", "ООО"),  # ООО
    "yatt": ("YaTT", "ИП", "YATT"),  # ИП
    "private_enterprise": ("XK", "ЧП"),  # ЧП
    "jsc": ("AJ", "АО"),  # АО
    "other": (),
}
_SURROUNDING = " \t\r\n \"'`.«»“”„‘’"
# Lower-case Cyrillic letters that read as Latin ones (а в е к м н о р с т у х).
_LATIN_LOOKALIKES = str.maketrans(
    "авекмнорстух",
    "abekmhopctyx",
)
_TAX_ID_NOISE = re.compile(r"[\s-]+")


def _spelling_key(text: str) -> str:
    return text.strip(_SURROUNDING).casefold().translate(_LATIN_LOOKALIKES)


_FORM_BY_KEY = {_spelling_key(s): form for form, spellings in _SPELLINGS.items() for s in (form, *spellings)}


def normalize_tax_id(raw: Optional[str]) -> Optional[str]:
    """Drop whitespace and "-" only (no case change); an empty result is None."""
    if raw is None:
        return None
    return _TAX_ID_NOISE.sub("", raw) or None


def tax_id_conforms(legal_form: Optional[str], tax_id: Optional[str]) -> bool:
    """Twin of the database CHECK: sees the stored value, so it does not normalise. None conforms."""
    if tax_id is None:
        return True
    pattern = TAX_ID_PATTERNS.get(legal_form)
    return pattern is not None and re.fullmatch(pattern, tax_id) is not None


def contract_legal_form_from_outlet(text: Optional[str]) -> Optional[str]:
    """Map an outlet's free-text legal form to a LEGAL_FORMS value (§5.7); anything else is None."""
    if not text:
        return None
    return _FORM_BY_KEY.get(_spelling_key(text))


def tax_id_check_sql() -> str:
    """The CHECK body as one CASE: every arm is a definite boolean (a NULL result would let a row through)."""
    arms = [f"WHEN legal_form IS NULL THEN tax_id ~ '{TAX_ID_PATTERNS[None]}'"]
    arms += [f"WHEN legal_form = '{form}' THEN tax_id ~ '{TAX_ID_PATTERNS[form]}'" for form in LEGAL_FORMS]
    return "CASE WHEN tax_id IS NULL THEN true " + " ".join(arms) + " ELSE false END"


@dataclass(frozen=True)
class ContractLegal:
    legal_name: str
    legal_form: Optional[str]
    tax_id: Optional[str]
    review_reasons: tuple[str, ...]


def resolve_contract_legal(
    *,
    contract_name: str,
    owner_company_name: Optional[str],
    owner_tax_id: Optional[str],
    outlet_legal_form: Optional[str] = None,
    outlet_tax_id: Optional[str] = None,
    bank_details_inn: Optional[str] = None,
    outlet_count: int = 0,
) -> ContractLegal:
    """Pick the legal data to store on a contract. Never returns a value that violates either CHECK."""
    found: set[str] = set()

    # str(): the admin create route takes raw JSON, so a name may arrive as a number (Postgres would cast it).
    legal_name = str(owner_company_name or "").strip()[:LEGAL_NAME_MAX_LENGTH]
    if not legal_name:
        legal_name = str(contract_name or "").strip()[:LEGAL_NAME_MAX_LENGTH]
        found.add("legal_name_from_contract_name")

    legal_form = contract_legal_form_from_outlet(outlet_legal_form)
    if legal_form is None and (outlet_legal_form or "").strip():
        found.add("legal_form_unmapped")

    outlet_tax = normalize_tax_id(outlet_tax_id)
    owner_tax = normalize_tax_id(owner_tax_id)
    outlet_ok = outlet_tax is not None and tax_id_conforms(legal_form, outlet_tax)
    owner_ok = owner_tax is not None and tax_id_conforms(legal_form, owner_tax)
    if outlet_tax is not None and not outlet_ok:
        found.add("outlet_tax_id_nonconforming")
    if owner_tax is not None and not owner_ok:
        found.add("owner_tax_id_nonconforming")
    if outlet_ok and owner_ok and outlet_tax != owner_tax:
        found.add("tax_id_sources_differ")
    tax_id = outlet_tax if outlet_ok else (owner_tax if owner_ok else None)

    if _inn_differs(bank_details_inn, tax_id):
        found.add("inn_differs")

    if outlet_count > 1:
        found.add("several_outlets")

    return ContractLegal(legal_name, legal_form, tax_id, tuple(r for r in REVIEW_REASONS if r in found))


# Phase 3 (plan 2026-12-21, Task 1): what an admin may store, and what the review lists about stored values.
LEGAL_EDIT_PROBLEMS: tuple[str, ...] = (
    "legal_name_required",
    "legal_name_too_long",
    "legal_form_unknown",
    "tax_id_nonconforming",
)
STORED_FINDINGS: tuple[str, ...] = (
    "legal_name_missing",
    "legal_name_is_contract_name",
    "legal_form_missing",
    "tax_id_missing",
    "inn_differs",
)
# Decides a worklist row's `done` flag only, never the Phase 4 gate (plan R7).
BLOCKING_STORED_FINDINGS: frozenset[str] = frozenset({"legal_name_missing", "tax_id_missing", "inn_differs"})


@dataclass(frozen=True)
class LegalEdit:
    legal_name: str
    legal_form: Optional[str]
    tax_id: Optional[str]


@dataclass(frozen=True)
class LegalEditProblem:
    field: str  # "legal_name" | "legal_form" | "tax_id"
    reason: str  # in LEGAL_EDIT_PROBLEMS


def check_legal_edit(
    *, legal_name: Optional[str], legal_form: Optional[str], tax_id: Optional[str]
) -> Union[LegalEdit, LegalEditProblem]:
    """Normalise an admin's legal edit, or name the first field it refuses (name, then form, then tax ID).

    str(): the values come from raw JSON, so a tax ID may arrive as a number. The name is refused, never truncated.
    The form must be a canonical LEGAL_FORMS value (the page's select sends those; spellings are the outlet map's job).
    The tax ID is held to the same rule as the database CHECK.
    """
    name = ("" if legal_name is None else str(legal_name)).strip()
    if not name:
        return LegalEditProblem("legal_name", "legal_name_required")
    if len(name) > LEGAL_NAME_MAX_LENGTH:
        return LegalEditProblem("legal_name", "legal_name_too_long")

    form = ("" if legal_form is None else str(legal_form)).strip() or None
    if form is not None and form not in LEGAL_FORMS:
        return LegalEditProblem("legal_form", "legal_form_unknown")

    tax = normalize_tax_id(None if tax_id is None else str(tax_id))
    if not tax_id_conforms(form, tax):
        return LegalEditProblem("tax_id", "tax_id_nonconforming")

    return LegalEdit(name, form, tax)


def _inn_differs(bank_details_inn: Any, tax_id: Optional[str]) -> bool:
    """The one INN comparison: a bank-details INN that is set and is not the tax ID."""
    inn = normalize_tax_id(None if bank_details_inn is None else str(bank_details_inn))
    return inn is not None and inn != tax_id


def stored_legal_findings(
    *,
    contract_name: Optional[str],
    legal_name: Optional[str],
    legal_form: Optional[str],
    tax_id: Optional[str],
    bank_details_inn: Optional[str],
) -> tuple[str, ...]:
    """What the review lists about a contract's stored legal values, in STORED_FINDINGS order."""
    found: set[str] = set()
    name = (legal_name or "").strip()
    if not name:
        found.add("legal_name_missing")
    elif name.casefold() == (contract_name or "").strip().casefold():
        found.add("legal_name_is_contract_name")
    if legal_form is None:
        found.add("legal_form_missing")
    if tax_id is None:
        found.add("tax_id_missing")
    if _inn_differs(bank_details_inn, tax_id):
        found.add("inn_differs")
    return tuple(f for f in STORED_FINDINGS if f in found)
