"""The admin UI's fallbacks for its own Settings-page values equal the defs' defaults.

`CLIENT_SETTING_FALLBACKS` (admin_ui/src/utils/constants.js) is what the admin UI uses until
`GET /admin/settings/client` answers, or when it fails; the defs (shared/settings/defs/system.py, section
'admin_panel') are what the backend publishes with no override row. If the two drifted, a page would show one value
for a moment and another once the settings load, or the wrong one whenever the request fails.
"""

import ast
import re
from pathlib import Path

from shared.settings import REGISTRY

CONSTANTS_JS = Path(__file__).resolve().parents[2] / "admin_ui" / "src" / "utils" / "constants.js"


def _js_fallbacks():
    source = CONSTANTS_JS.read_text(encoding="utf-8")
    block = re.search(r"CLIENT_SETTING_FALLBACKS = Object\.freeze\(\{(.*?)\}\);", source, re.S)
    assert block, "CLIENT_SETTING_FALLBACKS not found in admin_ui/src/utils/constants.js"
    pairs = re.findall(r"^\s*([A-Z][A-Z0-9_]*):\s*([^,\n]+),?\s*$", block.group(1), re.M)
    return {key: ast.literal_eval(value.strip()) for key, value in pairs}


def _admin_panel_defs():
    return {key: d for key, d in REGISTRY.items() if d.group == "system" and d.section == "admin_panel"}


def test_every_admin_panel_setting_is_a_client_setting_of_the_admin_ui():
    defs = _admin_panel_defs()
    assert defs
    for key, definition in defs.items():
        assert definition.client, key
        # The admin UI reads each one; the backend may too (ADMIN_DASHBOARD_DEFAULT_DAYS: its analytics defaults).
        assert "admin_ui" in definition.services, key


def test_the_admin_ui_fallbacks_are_the_defs_defaults():
    assert _js_fallbacks() == {key: d.default() for key, d in _admin_panel_defs().items()}
