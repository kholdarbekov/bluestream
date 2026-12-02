"""Who manages van stock and who writes stock off (spec 2026-11-18): one rule, read everywhere.

Every `/admin/vehicles` (and later `/admin/van-stock`) route guards with
`validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))`, and `AuthService.get_user_permissions` publishes
`can_manage_van_stock` from `has_admin_permission` over the same tuple, so the admin UI can never disagree with the
routes. MANAGER holds `manage_products`; ADMIN holds it through "all". `write_off_stock` is granted to no role by name:
only the ADMIN "all" wildcard satisfies it, which is the "only admins write off warehouse stock" ruling.

No imports beyond typing: `auth_service` imports this module.
"""

from typing import Tuple

STOCK_MANAGE_PERMISSIONS: Tuple[str, ...] = ("manage_products",)
STOCK_WRITE_OFF_PERMISSIONS: Tuple[str, ...] = ("write_off_stock",)
