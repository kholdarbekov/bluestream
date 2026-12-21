"""Contract legal data: the one rule (spec 2026-12-15 §5.2, §5.7, §7 Phase 2; plan 2026-12-21 O1-O3).

Read by the model CHECKs (business_app/models/corporate.py), the migration's frozen copy
(20261222_1000_add_contract_legal_fields.py), the dual-write in CorporateContractService.create_contract and
scripts/backfill_contract_legal.py. tests/integration/test_contract_legal_pg_constraints.py proves that the Python
check and the database CHECK agree. Pure: never imports business_app, because the backfill may not (spec §7 rules).
"""

import re
from dataclasses import dataclass
from typing import Optional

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

    inn = normalize_tax_id(bank_details_inn)
    if inn is not None and inn != tax_id:
        found.add("inn_differs")

    if outlet_count > 1:
        found.add("several_outlets")

    return ContractLegal(legal_name, legal_form, tax_id, tuple(r for r in REVIEW_REASONS if r in found))
