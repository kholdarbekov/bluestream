"""The Settings page's groups (spec 2026-12-13 §8): id, English label and description, and the dedicated admin pages
that own related configuration (linked from the group header, never copied onto the Settings page).

`related_pages[*].path` is an admin UI route (admin_ui/src/App.js); `label` is the English link text and the i18n
fallback of `group.<id>.link.<slug>` in the `settings` namespace.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class RelatedPage:
    slug: str
    label: str
    path: str


@dataclass(frozen=True)
class SettingGroup:
    id: str
    label: str
    description: str
    related_pages: Tuple[RelatedPage, ...] = ()


GROUPS: Tuple[SettingGroup, ...] = (
    SettingGroup(
        id="company",
        label="Company",
        description="Company name and contacts, website and search-engine ids, mail sender, bot and social links, "
        "opening hours.",
        related_pages=(RelatedPage("translations", "Translations", "/translations"),),
    ),
    SettingGroup(
        id="orders",
        label="Orders",
        description="Minimum order, item and quantity limits, delivery fees, scheduling horizon, edit and cancel "
        "windows, add-ons, subscriptions and checkout.",
        related_pages=(
            RelatedPage("time_slots", "Delivery time slots", "/delivery-time-slots"),
            RelatedPage("price_changes", "Price changes", "/price-changes"),
        ),
    ),
    SettingGroup(
        id="payments",
        label="Payments",
        description="Payment timeouts and reconciliation, Click and Payme options, cash-on-delivery limits and "
        "reminders, fiscalization, the sales-agent pay limit.",
        related_pages=(RelatedPage("marking_codes", "Marking codes", "/marking-codes"),),
    ),
    SettingGroup(
        id="delivery",
        label="Delivery",
        description="Route engine and dispatch, delivery-time estimates, driver location, warehouse, maps and the "
        "address checks.",
        related_pages=(
            RelatedPage("dispatch", "Dispatch", "/delivery/dispatch"),
            RelatedPage("time_slots", "Delivery time slots", "/delivery-time-slots"),
        ),
    ),
    SettingGroup(
        id="engagement",
        label="Engagement",
        description="Reorder reminders and who counts as lapsed, unfinished sign-up, address and checkout reminders "
        "(sent by the backend and inside the bot), customer segments, loyalty rules not on the Loyalty programs page, "
        "notification campaigns and bulk sends.",
        related_pages=(
            RelatedPage("loyalty_programs", "Loyalty programs", "/loyalty/programs"),
            RelatedPage("lapsed_customers", "Lapsed customers", "/lapsed-customers"),
            RelatedPage("onboarding_reminders", "Onboarding reminders", "/onboarding-reminders"),
        ),
    ),
    SettingGroup(
        id="sales_staff",
        label="Sales and staff",
        description="Sales agents, staff bot limits, van stock, driver expenses and bottles.",
        related_pages=(
            RelatedPage("sales_pay", "Sales pay", "/sales/compensation"),
            RelatedPage("van_stock", "Van stock", "/delivery/van-stock"),
        ),
    ),
    SettingGroup(
        id="security",
        label="Security",
        description="Password policy, sign-in attempts and lockout, session lifetimes, one-time codes, phone rules, "
        "rate limits and upload sizes.",
    ),
    SettingGroup(
        id="bots",
        label="Bots",
        description="Customer and staff bot flow timeouts, page sizes, retries and the reminder ladders the bots run.",
        related_pages=(RelatedPage("translations", "Translations", "/translations"),),
    ),
    SettingGroup(
        id="system",
        label="System",
        description="Scheduled job times, backup and audit-log retention, logging, analytics jobs, cache lifetimes "
        "and admin dashboard constants.",
    ),
)

GROUPS_BY_ID: Dict[str, SettingGroup] = {group.id: group for group in GROUPS}
