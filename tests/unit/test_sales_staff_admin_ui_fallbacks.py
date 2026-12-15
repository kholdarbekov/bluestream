"""The admin UI's fallbacks for the `sales_staff` client settings equal the defs' defaults.

Visits and Outlets read SALES_REPORT_DEFAULT_DAYS and SALES_OUTLET_VISITS_WINDOW_DAYS through
`useClientSetting(key, fallback)`; the fallback is what the page uses until
`GET /admin/settings/client` answers, or when it fails. If a def's default moved and the JS literal did not, a page
would show the old value for a moment and the new one once the settings load, or the old one whenever the request
fails. Each literal is read from its source file, so this fails the moment either side changes alone.
"""

import re
from pathlib import Path

import pytest

from shared.settings import REGISTRY

ADMIN_UI_SRC = Path(__file__).resolve().parents[2] / "admin_ui" / "src"

# key -> (file, the JS constant that file passes to useClientSetting as the key's fallback)
FALLBACKS = {
    "SALES_REPORT_DEFAULT_DAYS": ("pages/Visits.js", "DEFAULT_WINDOW_DAYS"),
    "SALES_OUTLET_VISITS_WINDOW_DAYS": ("pages/Outlets.js", "OUTLET_VISITS_WINDOW_DAYS"),
}


@pytest.mark.parametrize("key", sorted(FALLBACKS))
def test_the_admin_ui_fallback_is_the_defs_default(key):
    relative, constant = FALLBACKS[key]
    source = (ADMIN_UI_SRC / relative).read_text(encoding="utf-8")
    # The page reads this key with this constant as its fallback ...
    assert re.search(rf"useClientSetting\(\s*'{key}'\s*,\s*{constant}\s*\)", source), (relative, key)
    # ... and the constant is the def's default.
    literal = re.search(rf"^(?:export\s+)?const\s+{constant}\s*=\s*(\d+)\s*;", source, re.M)
    assert literal, f"{constant} not found in admin_ui/src/{relative}"
    definition = REGISTRY[key]
    assert definition.group == "sales_staff" and definition.client
    assert int(literal.group(1)) == definition.default()
