/**
 * Single source of truth for admin-UI-internal constants.
 *
 * These are presentation/transport constants for the admin dashboard itself
 * (pagination sizes, query keys, deep links). Business values that
 * originate in the backend (min order amount, delivery fee, loyalty rules) are
 * NOT defined here — they come from API responses / backend config.
 *
 * Import these instead of inlining literals so a change lives in one place.
 */

// ─── Admin panel settings (fallbacks) ──────────────────────────────────────
// The admin UI's own Settings-page values (Settings › System › Admin panel, `GET /admin/settings/client`), read with
// useAdminUiSetting (hooks/useAdminUiSettings.js). These are only the fallbacks used until that answer arrives or
// when it fails; each equals its def's default in shared/settings/defs/system.py, and
// tests/unit/test_admin_ui_client_setting_fallbacks.py keeps the two equal. Cadences are in seconds.
export const CLIENT_SETTING_FALLBACKS = Object.freeze({
  ADMIN_DEFAULT_PAGE_SIZE: 20,
  ADMIN_NAV_BADGE_POLL_SECONDS: 60,
  ADMIN_BACKGROUND_REFRESH_SECONDS: 30,
  ADMIN_DASHBOARD_POLL_SECONDS: 30,
  ADMIN_DASHBOARD_DEFAULT_DAYS: 30,
  ADMIN_DISPATCH_POLL_SECONDS: 30,
  ADMIN_DELIVERY_MAP_POLL_SECONDS: 30,
  ADMIN_SUPPORT_INBOX_POLL_SECONDS: 15,
  ADMIN_SUPPORT_THREAD_POLL_SECONDS: 8,
  ADMIN_MARKING_CODE_STATS_POLL_SECONDS: 15,
  ADMIN_MARKING_CODE_RUNS_POLL_SECONDS: 10,
  ADMIN_MARKING_CODE_POOL_POLL_SECONDS: 30,
  ADMIN_TRANSLATION_STATS_POLL_SECONDS: 3600,
  ADMIN_CUSTOMER_MAP_GREEN_DAYS: 14,
  ADMIN_CUSTOMER_MAP_RED_DAYS: 30,
});

// ─── Pagination ─────────────────────────────────────────────────────────
// Backend caps per_page at 100 (business_app/utils/constants.py::MAX_PAGE_SIZE).
// Never request more than MAX_PAGE_SIZE in a single call — paginate instead.
// A list's default page size is the ADMIN_DEFAULT_PAGE_SIZE setting: read it with usePageSize().
export const MAX_PAGE_SIZE = 100; // hard backend cap
export const EXPORT_PAGE_SIZE = 100; // per-request size when looping to export all rows
export const BULK_LOAD_PAGE_SIZE = 100; // per-request size when looping to fully populate a dropdown

// ─── Shared react-query keys ──────────────────────────────────────────────
// The Lapsed customers summary (reorder-reminders spec §9.1, D17): the page header, the nav badge
// and the Analytics cards read ONE cache entry, and the page's writes invalidate its prefix.
export const LAPSED_CUSTOMERS_SUMMARY_KEY = ['lapsedCustomers', 'summary'];

// Price changes (price-change spec §5.2): every price-change query key starts with this prefix, so a write
// invalidates the whole family (list, detail, unreachable, exceptions) with one call.
export const PRICE_CHANGES_KEY = ['priceChanges'];

// Shared-place cases (the admin review queue): the nav badge reads the open
// count, and every place-group / link write invalidates the whole prefix.
export const SHARED_PLACE_CASES_KEY = ['sharedPlaceCases'];
export const SHARED_PLACE_OPEN_COUNT_KEY = ['sharedPlaceCases', 'openCount'];

// ─── Deep links ─────────────────────────────────────────────────────────────
// /tryouts?tryout_id=<id> opens that try-out's drawer (Tryouts.js reads it; the
// shared-place case screen links to it, where the Adjust Bottles tool lives).
export const TRYOUT_LINK_PARAM = 'tryout_id';
