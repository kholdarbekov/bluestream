"""One module per Settings group, each exporting `DEFS: list[SettingDef]` (spec 2026-12-13 §8).

`GROUP_MODULES` is the order the registry reads them in; a new group needs a module here AND a `SettingGroup` in
`shared/settings/groups.py`.
"""

from shared.settings.defs import bots, company, delivery, engagement, orders, payments, sales_staff, security, system

GROUP_MODULES = (company, orders, payments, delivery, engagement, sales_staff, security, bots, system)
