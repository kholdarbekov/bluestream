"""Who manages the admin Settings page (spec 2026-12-13 §6): one rule, read everywhere.

Every `/admin/settings` read and write route guards with `validate_admin_action(list(SETTINGS_MANAGE_PERMISSIONS))`
(the writes also with `super_admin_required`), and `AuthService.get_user_permissions` publishes
`can_manage_settings` from `has_admin_permission` over the same tuple, so the menu item and the page can never promise
what the routes refuse. No role is granted "manage_settings" by name: only the ADMIN "all" wildcard satisfies it.

No imports beyond typing: `auth_service` imports this module.
"""

from typing import Tuple

SETTINGS_MANAGE_PERMISSIONS: Tuple[str, ...] = ("manage_settings",)
