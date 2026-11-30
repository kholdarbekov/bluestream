"""The staff bot's real copy for the journey tests, resolved from the seed script.

Hand-pasting the strings would let a future edit to the seed leave a test asserting copy production no longer ships.
`_curated_value` is the very function `seed_translations()` calls, so what a test asserts is what a driver reads.
"""

import importlib.util
from pathlib import Path
from typing import Dict, Iterable, Optional, Tuple

SEED_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "seed_staff_translations.py"
LANGUAGES = ("en", "uz", "ru")


def _load_seed_module():
    spec = importlib.util.spec_from_file_location("seed_staff_translations", SEED_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SEED = _load_seed_module()


def curated(key: str, language: str = "en") -> str:
    """The seeded copy of `key` in `language`; a key the seed lacks fails here, naming it."""
    value = SEED._curated_value(key, language)
    assert value, (
        f"{key} has no curated {language} value in scripts/seed_staff_translations.py — "
        "production would render a humanised placeholder for it, and this test would "
        "be asserting against that placeholder rather than the copy a driver sees"
    )
    return value


def translation_table(keys: Iterable[str], overrides: Optional[dict] = None) -> Dict[Tuple[str, str], str]:
    """`{(language, key): copy}` for every key in every language, then `overrides`: the table a harness runs on."""
    table = {(language, key): curated(key, language) for key in keys for language in LANGUAGES}
    table.update(overrides or {})
    return table
