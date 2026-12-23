"""Every backend error code is either translated for staff, handled by name, or
declared unreachable from the staff bot — never silently left to fall back."""
import re
from pathlib import Path

from staff_bot.handlers.base import BaseHandler

ROOT = Path(__file__).resolve().parents[2]
_CODE = re.compile(r"""error_code\s*=\s*["']([A-Z][A-Z0-9_]+)["']|["']error_code["']\s*:\s*["']([A-Z][A-Z0-9_]+)["']""")

# Branched on by name in staff_bot/ before the resolver sees them.
BESPOKE = {
    "LOCATION_REQUIRED": "active_delivery.py share-location prompt",
    "LOCATION_TOO_COARSE": "location.py coarse-location copy",
    "SALES_VISIT_ALREADY_OPEN": "visit.py resume offer (also mapped)",
    "BOTTLE_SESSION_ALREADY_OPEN": "bottle_collection.py /open short copy + session menu (also mapped, for join)",
    "BOTTLE_SESSION_REQUIRED": "start/join-session buttons (DeliveryKeyboards.session_required_remedy): orders_pool.py "
    "accept, and base.py API_ERROR_REMEDY_KEYBOARDS for every other refusal (also mapped)",
    "STAFF_INVALID_INVITE_TOKEN": "start.py login refusal copy (also mapped)",
    "STATE_CHANGED": "price_lines.py price_changed_quote: operator/create_order.py and sales/visit.py redraw the "
    "quote on details.reason price_changed; the hand-in answers hand_in_changed only to a button that sends a basis",
    "ADDRESS_POSSIBLE_DUPLICATE": "manage_address.py duplicate screen",
    "TRIP_LINE_NOT_ASKED": "bottle_collection.py close picker: a line no longer asked since the trip was read "
    "(CLOSE_LINES_CHANGED_CODES) re-reads the trip and redraws the picker, numbers kept, under "
    "staff.trip.unit_not_counted_redrawn",
}

# The two shapes a reason may take (Task 12 ruling). A code no staff-bot route
# raises says where it IS raised. A code a staff route can raise, but only for an
# input the bot never sends or in a race, says why — and that such a refusal
# shows the backend's own sentence (the backend-reason fallback), not silence.
_NOT_ON_ROUTE = "not raised on any staff-bot route"
_BOT_NEVER_SENDS = "staff route, but the bot never sends this input"
_RACE_ONLY = "staff route, but race-only"
_FALLBACK = " — backend-reason fallback applies"
_EXPENSE_CLAIM_BODY = (
    f"{_BOT_NEVER_SENDS} (claims.py submit: the bot mints one key per draft, sends a tuple category and a "
    f"Telegram file id){_FALLBACK}"
)
_EXPENSE_DECISION = f"{_NOT_ON_ROUTE} (driver_expense/decision.py: admin /admin/driver-expenses/<id>/*)"
_EXPENSE_RECEIPT = f"{_NOT_ON_ROUTE} (driver_expense/receipt.py: admin /admin/driver-expenses/<id>/receipt)"
_VEHICLE = f"{_NOT_ON_ROUTE} (vehicle_service.py: admin /admin/vehicles*)"
_PRODUCT_SAVE = f"{_NOT_ON_ROUTE} (product_service.py: admin /admin/products*, /admin/categories*)"
_IMAGE_UPLOAD = (
    f"{_NOT_ON_ROUTE} (file_validation.py, file_storage_service.py: admin /admin/upload/image; the delivery photo "
    "route answers its own sentence without the code)"
)
_STOCK_OWNER = (
    f"{_NOT_ON_ROUTE} (stock_ownership.py refuse_van_stock_write: admin /admin/products*, /admin/inventory/*, "
    "/admin/bulk-actions)"
)
# The stock ledger: the admin warehouse doors now; staff routes reach it from Tasks 15, 20 and 22.
_STOCK_LEDGER_ROUTES = (
    "van_stock/ledger.py StockLedger.move: admin /admin/van-stock/receipts and /admin/van-stock/write-offs, "
    "staff transfer/handover/Delivered routes (Tasks 15, 20, 22)"
)
# A manager's or admin's decision on a stock case (spec 2026-11-18 §6.16): the admin Cases tab only.
_STOCK_CASE_DECISION = f"{_NOT_ON_ROUTE} (van_stock/cases.py: admin /admin/van-stock/cases/<id>/decide)"
# The admin "Mark delivered anyway" (spec 2026-11-18 §6.14): the flag is sent by the two admin routes only.
_STOCK_OVERRIDE = f"{_NOT_ON_ROUTE} (van_stock/booking.py: admin /admin/orders/<id>/status, /admin/deliveries/<id>)"
# The removal of a person from staff (spec 2026-12-16 §6.6): the admin pages' dialog only.
_DEPARTURE = f"{_NOT_ON_ROUTE} (staff_departure/service.py remove: admin POST /admin/staff/users/<id>/departure)"
# The pin rules: the customer rules on the customer and legacy routes; the staff OUTLET rule on the admin edit
# (ADDRESS_PIN_OUTLET only). The operator create has no pin rules, and no staff-bot route edits a pin.
_ADDRESS_PIN_RULE = (
    f"{_NOT_ON_ROUTE} (address_guard_service.py assert_pin_movable: customer /auth/addresses and legacy "
    "/addresses/ routes; admin /admin/users/<id>/addresses, the staff OUTLET rule)"
)

# Raised only on paths no staff-bot route reaches. One reason per line.
NOT_STAFF_FACING: dict[str, str] = {
    "BOTTLE_ADJUSTMENT_KEY_CONFLICT": f"{_NOT_ON_ROUTE} (admin bottle adjustment)",
    # Spec 2026-12-08 Part 2: only the admin Adjust Balance dialog names a driver (`driver_user_id`).
    "BOTTLE_ADJUSTMENT_NO_OPEN_TRIP": f"{_NOT_ON_ROUTE} (admin bottle adjustment naming a driver)",
    "BOTTLE_ADJUSTMENT_FRACTIONAL_WITH_DRIVER": f"{_NOT_ON_ROUTE} (admin bottle adjustment naming a driver)",
    # Customer / admin auth (middleware/auth_middleware.py is used only by /auth/*; staff routes use
    # require_staff_roles, whose codes are mapped).
    "ACCESS_DENIED": f"{_NOT_ON_ROUTE} (auth_middleware.py:269 verify_user_ownership, used by no route)",
    "ACCOUNT_INACTIVE": f"{_NOT_ON_ROUTE} (auth_middleware.py:78 require_role: /auth/admin/*)",
    "ACCOUNT_MATCH_FOUND": f"{_NOT_ON_ROUTE} (api/auth.py:1921 /auth/telegram-register, customer bot)",
    "AUTH_FAILED": f"{_NOT_ON_ROUTE} (auth_middleware.py:100/153/277: /auth/admin/* and unused decorators)",
    "AUTH_REQUIRED": f"{_NOT_ON_ROUTE} (auth_middleware.py:32/65/128/221/303/495: /auth/platform-status, "
    "/auth/admin/*)",
    "EMAIL_VERIFICATION_REQUIRED": f"{_NOT_ON_ROUTE} (auth_middleware.py:511 require_verified_user, used by no route)",
    "INSUFFICIENT_PERMISSIONS": f"{_NOT_ON_ROUTE} (auth_middleware.py:90 require_role: /auth/admin/*)",
    "INVALID_OTP": f"{_NOT_ON_ROUTE} (auth_service.py:748: /auth/phone/register/verify; "
    "verify_phone_link_and_merge_accounts: customer bot /auth/link-phone-account/verify)",
    "INVALID_REQUEST": f"{_NOT_ON_ROUTE} (auth_middleware.py:238 verify_user_ownership, used by no route)",
    "INVALID_SESSION": f"{_NOT_ON_ROUTE} (auth_middleware.py:450 unused; token_service.py:438: /auth/validate-token)",
    "OTP_EXPIRED": f"{_NOT_ON_ROUTE} (auth_service.py:722: /auth/phone/register/verify; "
    "verify_phone_link_and_merge_accounts: customer bot /auth/link-phone-account/verify)",
    "OTP_MAX_ATTEMPTS": f"{_NOT_ON_ROUTE} (auth_service.py:613/711/741/868: /auth/phone/register/*, "
    "/auth/phone/resend-otp)",
    "PERMISSION_DENIED": f"{_NOT_ON_ROUTE} (auth_middleware.py:143 require_permission, used by no route)",
    "PHONE_ALREADY_REGISTERED": f"{_NOT_ON_ROUTE} (auth_service.py:590/758/848: customer /auth/phone/*)",
    "RATE_LIMIT_ERROR": f"{_NOT_ON_ROUTE} (auth_middleware.py:315 rate_limit_by_user, used by no route)",
    "RESEND_COOLDOWN": f"{_NOT_ON_ROUTE} (auth_service.py:603/858: /auth/phone/register/init, /auth/phone/resend-otp; "
    "api/auth.py _code_still_valid_response: /auth/send-otp (web /verify-phone, customer bot), /auth/change-phone, "
    "/auth/resend-sms-verification)",
    "SESSION_VALIDATION_FAILED": f"{_NOT_ON_ROUTE} (auth_middleware.py:469, a decorator no route uses)",
    "TOKEN_BLACKLISTED": f"{_NOT_ON_ROUTE} (token_service.py:426 validate_token_integrity: /auth/validate-token)",
    "TOKEN_EXPIRED": f"{_NOT_ON_ROUTE} (token_service.py:443: /auth/validate-token)",
    "TOKEN_INVALID": f"{_NOT_ON_ROUTE} (auth_middleware.py:358 unused; token_service.py:445: /auth/validate-token)",
    "TOKEN_REVOKED": f"{_NOT_ON_ROUTE} (auth_middleware.py:348 check_token_blacklist, used by no route)",
    "USER_INACTIVE": f"{_NOT_ON_ROUTE} (token_service.py:434: /auth/validate-token)",
    "USER_NOT_FOUND": f"{_NOT_ON_ROUTE} (auth_middleware.py:72/257/502, token_service.py:431: /auth/admin/*, "
    "/auth/validate-token; auth_service.py verify_phone_link_and_merge_accounts: customer bot "
    "/auth/link-phone-account/verify)",
    "USER_NOT_REGISTERED": f"{_NOT_ON_ROUTE} (api/auth.py:1801 /auth/telegram-login, customer bot)",
    "VALIDATION_FAILED": f"{_NOT_ON_ROUTE} (token_service.py:448: /auth/validate-token)",
    "VERIFICATION_CHECK_FAILED": f"{_NOT_ON_ROUTE} (auth_middleware.py:527 require_verified_user, used by no route)",
    "ERROR_CODE": f"{_NOT_ON_ROUTE} (utils/swagger_config.py:57, a placeholder in the API docs, never raised)",
    # Customer sign-in refusals (auth_service.login_user: web POST /auth/login). Staff sign in at /staff/auth/login.
    "INVALID_CREDENTIALS": f"{_NOT_ON_ROUTE} (auth_service.py login_user: web /auth/login)",
    "ACCOUNT_DISABLED": f"{_NOT_ON_ROUTE} (auth_service.py login_user: web /auth/login)",
    "TELEGRAM_PASSWORD_REQUIRED": f"{_NOT_ON_ROUTE} (auth_service.py login_user: web /auth/login)",
    # The web checkout's schedule judge (api/orders.py _judge_checkout_schedule): customer POST /orders/ and
    # /orders/cart/estimate. The staff bot places no order through either.
    "SCHEDULE_MALFORMED": f"{_NOT_ON_ROUTE} (api/orders.py _judge_checkout_schedule: web /orders/, /orders/cart/estimate)",
    # The customer bot's phone-link merge (auth_service.py verify_phone_link_and_merge_accounts).
    "ACCOUNTS_LINKING_FAILED": f"{_NOT_ON_ROUTE} (auth_service.py verify_phone_link_and_merge_accounts: customer bot "
    "/auth/link-phone-account/verify)",
    "PHONE_LINK_NOT_AVAILABLE": f"{_NOT_ON_ROUTE} (auth_service.py verify_phone_link_and_merge_accounts: customer bot "
    "/auth/link-phone-account/verify)",
    # Customer web-to-Telegram link (customer_telegram_link_service.py): the web tap and the customer bot.
    "TELEGRAM_ALREADY_HAS_ACCOUNT": f"{_NOT_ON_ROUTE} (customer_telegram_link_service.py: customer bot /bot/web-link/*)",
    "TELEGRAM_LINK_NOT_AVAILABLE": f"{_NOT_ON_ROUTE} (customer_telegram_link_service.py issue_link: web POST /auth/telegram-link)",
    "TELEGRAM_LINK_STORE_UNAVAILABLE": f"{_NOT_ON_ROUTE} (customer_telegram_link_service.py: web POST /auth/telegram-link, "
    "customer bot /bot/web-link/*)",
    "WEB_LINK_EXPIRED": f"{_NOT_ON_ROUTE} (customer_telegram_link_service.py: customer bot /bot/web-link/*)",
    "WEB_LINK_NOT_AVAILABLE": f"{_NOT_ON_ROUTE} (customer_telegram_link_service.py: customer bot /bot/web-link/*)",
    # Customer ordering and payments.
    "ASL_BELGISI_UNAVAILABLE": f"{_NOT_ON_ROUTE} (api/orders.py:442, customer POST /orders card path)",
    "MARKING_CODES_POOL_SHORT": f"{_NOT_ON_ROUTE} (payment_service.create_payment: customer POST "
    "/orders/<id>/retry-payment; admin payment-method edit)",
    "ORDER_NOT_CUSTOMER_CANCELLABLE": f"{_NOT_ON_ROUTE} (order_service.py cancel_order_as_customer: customer "
    "POST /orders/<id>/cancel)",
    "PAY_REFUSED": f"{_NOT_ON_ROUTE} (customer order/subscription writes)",
    "PAYMENT_NOT_CANCELLABLE": f"{_NOT_ON_ROUTE} (api/payments.py:694 /payments/<id>/cancel)",
    "RAIL_MOVE_NOT_ALLOWED": f"{_NOT_ON_ROUTE} (payment_service.create_payment: customer POST "
    "/orders/<id>/retry-payment)",
    "PAYMENT_NOT_REFUNDABLE": f"{_NOT_ON_ROUTE} (api/payments.py:1196 /payments/refund)",
    "REPEAT_LEGACY_ORDER_UNSUPPORTED": f"{_NOT_ON_ROUTE} (order_service.py:812: customer /orders/repeat/<id>)",
    "SALES_CONFIRMATION_ACTION_INVALID": f"{_NOT_ON_ROUTE} (agent_order_confirmation_service.py:215: customer "
    "/orders/<id>/agent-confirmation)",
    "SALES_CONFIRMATION_NOT_PENDING": f"{_NOT_ON_ROUTE} (agent_order_confirmation_service.py:210: customer "
    "/orders/<id>/agent-confirmation)",
    "SUBSCRIPTION_ITEM_BELOW_MIN_ORDER_QUANTITY": f"{_NOT_ON_ROUTE} (subscription_service.py "
    "_ensure_meets_min_order_quantity: customer /subscriptions/*, admin /admin/subscriptions/*)",
    # The subscription action guards (spec 2026-10-26 B1, B8, B9): customer and admin subscription routes only.
    "SUBSCRIPTION_ACTION_NOT_ALLOWED": f"{_NOT_ON_ROUTE} (subscription_service.py _require: customer "
    "/subscriptions/*, admin /admin/subscriptions/*, /admin/bulk-actions)",
    "SUBSCRIPTION_SCHEDULE_INVALID": f"{_NOT_ON_ROUTE} (subscription_service.py _ensure_schedule_valid: customer "
    "POST /subscriptions/ and PUT /subscriptions/<id>, admin POST /admin/subscriptions and PUT "
    "/admin/subscriptions/<id>)",
    # W6, subscriptions are water only (spec 2026-11-18 §6.8): the customer and admin subscription item paths only.
    "SUBSCRIPTION_PRODUCT_NOT_SUBSCRIBABLE": f"{_NOT_ON_ROUTE} (subscription_service.py _ensure_subscribable: "
    "customer /subscriptions/*, admin /admin/subscriptions/*)",
    "SUBSCRIPTION_PAYMENT_METHOD_NOT_OFFERED": f"{_NOT_ON_ROUTE} (subscription_service.py "
    "_ensure_payment_method_offered: customer /subscriptions/*, admin /admin/subscriptions/*)",
    # The customer's subscription address change (spec 2026-10-27 §7, §17 Q6).
    "SUBSCRIPTION_PAYMENT_METHOD_REQUIRED": f"{_NOT_ON_ROUTE} (subscription_service.py "
    "update_subscription_for_user: customer PUT /subscriptions/<id> with delivery_address_id)",
    "ORDER_WITH_DRIVER": f"{_NOT_ON_ROUTE} (order_address_change_service.py change(for_customer=True): the customer "
    "PUT /subscriptions/<id> address change, which reports it per order as orders_at_old_address)",
    # The same-day hold (compensation spec C14).
    "ORDER_AWAITING_STAFF_APPROVAL": f"{_NOT_ON_ROUTE} (order_service.update_order_status guard: a held order "
    "has no delivery, so no staff-bot route confirms one)",
    "SALES_ORDER_APPROVAL_NOT_FOUND": f"{_NOT_ON_ROUTE} (api/admin_sales.py: order-approval queue)",
    "SALES_ORDER_APPROVAL_NOT_PENDING": f"{_NOT_ON_ROUTE} (api/admin_sales.py: order-approval queue)",
    # Admin order edits, cash corrections, reports.
    "ORDER_ADDRESS_LOCKED": f"{_NOT_ON_ROUTE} (order_address_change_service.py assert_open: admin "
    "/orders/<id>/address-options, /orders/<id>/delivery-address)",
    "DELIVERY_ADDRESS_LOCKED": f"{_NOT_ON_ROUTE} (order_address_change_service.py assert_open: admin "
    "/orders/<id>/address-options, /orders/<id>/delivery-address)",
    "ADDRESS_CURRENT": f"{_NOT_ON_ROUTE} (order_address_change_service.py change: admin PATCH "
    "/orders/<id>/delivery-address)",
    "ADDRESS_NO_PIN": f"{_NOT_ON_ROUTE} (order_address_change_service.py change: admin PATCH "
    "/orders/<id>/delivery-address)",
    "ADDRESS_OUTSIDE_ZONE": f"{_NOT_ON_ROUTE} (order_address_change_service.py change: admin PATCH "
    "/orders/<id>/delivery-address)",
    "BOTTLE_CORRECTION_SCOPE_NOT_LIVE": f"{_NOT_ON_ROUTE} (order_edit_service.py:962: admin /orders/<id>/edit)",
    "BOTTLE_SESSION_ACTIVE_CONFLICT": f"{_NOT_ON_ROUTE} (bottle_tracking_service.py:3404: admin order edit)",
    "BOTTLE_SESSION_NOT_REOPENABLE": f"{_NOT_ON_ROUTE} (bottle_tracking_service.py:3387: admin order edit)",
    "ORDER_EDIT_BLOCKED": f"{_NOT_ON_ROUTE} (order_edit_service.py:231: admin /orders/<id>/edit)",
    "ADMIN_REASON_REQUIRED": f"{_NOT_ON_ROUTE} (order_service.py require_admin_reason: admin PUT "
    "/orders/<id>/status cancel/return, admin PUT /deliveries/<id> return)",
    "ADMIN_REASON_TOO_LONG": f"{_NOT_ON_ROUTE} (order_service.py require_admin_reason: admin PUT "
    "/orders/<id>/status cancel/return, admin PUT /deliveries/<id> return)",
    "CASH_SESSION_ACTIVE_CONFLICT": f"{_NOT_ON_ROUTE} (driver_reconciliation_service.py:823: admin cash edit)",
    # Admin prepayment return (spec 2026-11-10): prepayment_payout_service.py, admin
    # /staff/cash-reconciliation/customers/<id>/prepayment-payouts[/preview] only.
    "PAYOUT_AMOUNT_INVALID": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "PAYOUT_AMOUNT_OR_TARGET": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "PAYOUT_PAID_BY_INVALID": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "PAYOUT_DRIVER_REQUIRED": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "PAYOUT_DRIVER_NOT_ALLOWED": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "PAYOUT_PAID_AT_INVALID": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "PAYOUT_REASON_REQUIRED": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "PAYOUT_REASON_TOO_LONG": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "PAYOUT_IDEMPOTENCY_KEY_REQUIRED": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "PAYOUT_IDEMPOTENCY_KEY_REUSED": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "PAYOUT_BODY_INVALID": f"{_NOT_ON_ROUTE} (api/admin.py json_body_as_sent: admin prepayment payout)",
    "PAYOUT_BLOCKED": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "PAYOUT_UNDO_BLOCKED": f"{_NOT_ON_ROUTE} (prepayment_payout_service.py: admin prepayment payout)",
    "EVENT_FUNDS_PREPAYMENT_RETURN": f"{_NOT_ON_ROUTE} (cash_collection_service.py: admin collected-cash correction)",
    "CASH_SESSION_NOT_FORCE_CLOSEABLE": f"{_NOT_ON_ROUTE} (driver_reconciliation_service.py:729: admin force-close)",
    "CASH_SESSION_NOT_EMPTY": f"{_NOT_ON_ROUTE} (driver_reconciliation_service.py close_empty_session: the removal "
    "from staff)",
    "CASH_SESSION_EXPENSES_PENDING": f"{_NOT_ON_ROUTE} (driver_reconciliation_service.py verify/resolve/force_close: "
    "admin cash-reconciliation routes)",
    "EVENT_FUNDS_DRIVER_EXPENSE": f"{_NOT_ON_ROUTE} (cash_collection_service.adjust_event_amount, "
    "order_cash_edit_service.apply_edit: admin routes)",
    "INVALID_REPORT_TYPE": f"{_NOT_ON_ROUTE} (admin_report_service.py:75: admin /reports/generate)",
    "UNSUPPORTED_REPORT_TYPE": f"{_NOT_ON_ROUTE} (admin_report_service.py:103: admin /reports/generate)",
    "GROCERY_FLAG_BLOCKED_WHILE_LINKED": f"{_NOT_ON_ROUTE} (auth_service.py:1388: admin user and try-out edits)",
    # Admin bottle tools and the place-group / customer-link lifecycle (customer_link_service.py).
    "BOTTLE_DECOUPLED_KEY_REQUIRED": f"{_NOT_ON_ROUTE} (bottle_tracking_service.py:1218: admin place merge only)",
    "BOTTLE_INITIAL_BALANCE_EXISTS": f"{_NOT_ON_ROUTE} (bottle_tracking_service.py:1498: admin_bottles.py:227)",
    "BOTTLE_SCOPE_UNREACHABLE": f"{_NOT_ON_ROUTE} (bottle_tracking_service.py:599: frozen scopes of admin fine "
    "waive/pay and order-edit corrections; staff writes resolve the live scope)",
    "CUSTOMER_LINK_ADDRESS_NOT_FOUND": f"{_NOT_ON_ROUTE} (customer_link_service.py:865/1843/1886/2564: admin)",
    "CUSTOMER_LINK_DISTINCT_CONFLICT": f"{_NOT_ON_ROUTE} (customer_link_service.py:244: admin /users/<id>/link)",
    "CUSTOMER_LINK_GROCERY_ACCOUNT": f"{_NOT_ON_ROUTE} (customer_link_service.py:220: admin /users/<id>/link)",
    "CUSTOMER_LINK_NOT_INDIVIDUAL": f"{_NOT_ON_ROUTE} (customer_link_service.py:229: admin /users/<id>/link)",
    "CUSTOMER_LINK_SELF": f"{_NOT_ON_ROUTE} (customer_link_service.py:211: admin /users/<id>/link)",
    "CUSTOMER_LINK_USER_NOT_FOUND": f"{_NOT_ON_ROUTE} (customer_link_service.py:209/334: admin link/unlink)",
    "MERGE_EXCLUSION_NOT_ELIGIBLE": f"{_NOT_ON_ROUTE} (bottle_tracking_service.py:1982, customer_link_service.py:1270: "
    "admin place-group merge)",
    "MERGE_PREVIEW_STALE": f"{_NOT_ON_ROUTE} (customer_link_service.py:1227: admin place-group merge)",
    "MERGE_REASON_REQUIRED": f"{_NOT_ON_ROUTE} (customer_link_service.py:1185: admin place-group merge)",
    "PLACE_GROUP_ADDRESS_ALREADY_GROUPED": f"{_NOT_ON_ROUTE} (customer_link_service.py:827: admin place groups)",
    "PLACE_GROUP_ADDRESS_NOT_DELETABLE": f"{_NOT_ON_ROUTE} (customer_link_service.py:2081: customer and admin "
    "address DELETE)",
    "PLACE_GROUP_DISSOLVED": f"{_NOT_ON_ROUTE} (customer_link_service.py:1689: admin place groups)",
    "PLACE_GROUP_ENTITY_MEMBER": f"{_NOT_ON_ROUTE} (customer_link_service.py:821: admin place groups)",
    "PLACE_GROUP_GROCERY_MEMBER": f"{_NOT_ON_ROUTE} (customer_link_service.py:814: admin place groups)",
    "PLACE_GROUP_LABEL_INVALID": f"{_NOT_ON_ROUTE} (customer_link_service.py: admin place groups, rename)",
    "PLACE_GROUP_MIN_ADDRESSES": f"{_NOT_ON_ROUTE} (customer_link_service.py:1588: admin place groups)",
    "PLACE_GROUP_NOT_FOUND": f"{_NOT_ON_ROUTE} (customer_link_service.py:1683/1846/1865/1887: admin place groups)",
    "PLACE_GROUP_NOTES_INVALID": f"{_NOT_ON_ROUTE} (admin place-group write)",
    "PLACE_GROUP_REASON_REQUIRED": f"{_NOT_ON_ROUTE} (customer_link_service.py:1837: admin place groups)",
    "PLACE_SPLIT_INVALID": f"{_NOT_ON_ROUTE} (customer_link_service.py:1756-1771: admin place-group address removal)",
    # Admin shared-place resolve (spec 2026-11-10 §4.5): POST /admin/shared-place-cases/<id>/resolve only.
    "SHARED_PLACE_RESOLVE_INVALID": f"{_NOT_ON_ROUTE} (admin shared-place resolve)",
    "SHARED_PLACE_NOT_VERIFIED": f"{_NOT_ON_ROUTE} (admin shared-place resolve)",
    "SHARED_PLACE_RESOLUTION_CONFLICT": f"{_NOT_ON_ROUTE} (admin shared-place resolve)",
    # Admin decisions on driver expense claims (spec 2026-11-17 §6.4): the admin Driver expenses page only.
    "VEHICLE_NOT_FOUND": _VEHICLE,
    "VEHICLE_NAME_TAKEN": _VEHICLE,
    "VEHICLE_PLATE_TAKEN": _VEHICLE,
    "VEHICLE_HOLDS_STOCK": _VEHICLE,
    "STAFF_DRIVER_HOLDS_STOCK": f"{_NOT_ON_ROUTE} (staff_service.assert_driver_can_be_deactivated: admin staff, "
    "user-status and bulk-action routes)",
    "ROLE_CHANGE_ADMIN_ONLY": f"{_NOT_ON_ROUTE} (admin_account_guard.check_may_assign_roles: admin bulk actions)",
    "BLOG_TRANSLATION_ADMIN_ONLY": f"{_NOT_ON_ROUTE} (blog_translation_guard: admin translation routes)",
    "ADMIN_ACCOUNT_PROTECTED": f"{_NOT_ON_ROUTE} (admin_account_guard.check_may_change_account: admin staff, "
    "user-status and bulk-action routes)",
    "LAST_ADMIN": f"{_NOT_ON_ROUTE} (admin_account_guard.check_leaves_an_active_admin: admin staff, user-status and "
    "bulk-action routes)",
    "STAFF_FORMER": f"{_NOT_ON_ROUTE} (staff_departure/former.py refuse_former_staff: admin staff routes and "
    "bulk actions)",
    "STAFF_ROLE_NEEDS_REMOVAL": f"{_NOT_ON_ROUTE} (staff_service._refuse_dropped_roles: admin PUT "
    "/admin/staff/users/<id>/roles and /admin/staff/operators/<id>; staff_departure/former.py refuse_role_change: "
    "admin bulk actions and the command line)",
    "STAFF_RETURN_REFUSED": f"{_NOT_ON_ROUTE} (staff_departure/former.py return_refused: admin POST "
    "/admin/staff/users/<id>/return, and the admin staff routes that add a role)",
    "STAFF_DEPARTURE_REFUSED": _DEPARTURE,
    "STAFF_DEPARTURE_BLOCKED": _DEPARTURE,
    "STAFF_DEPARTURE_BUSY": _DEPARTURE,
    "STAFF_DEPARTURE_OUTLETS_REQUIRED": _DEPARTURE,
    "STOCK_PRODUCT_NOT_FOUND": f"{_BOT_NEVER_SENDS} ({_STOCK_LEDGER_ROUTES}; StockLedger.lock_products: the bot sends "
    f"only product ids the backend published){_FALLBACK}",
    "STOCK_PRODUCT_NOT_ACCESSORY": f"{_BOT_NEVER_SENDS} ({_STOCK_LEDGER_ROUTES}; the bot builds its lines from "
    f"published accessory rows, and move is the one place that refuses a non-accessory product){_FALLBACK}",
    "STOCK_ACTION_BLOCKED": f"{_RACE_ONLY} ({_STOCK_LEDGER_ROUTES}; balance_below_zero sits behind transfer_block / "
    f"free_units, and on the Delivered behind VanStockBooking.book_block (STOCK_NOT_ON_BOARD, mapped), under the same "
    f"product locks; idempotency_key_reused needs a retry key reused for another movement: the bot mints one key per "
    f"action, and a Delivered's deliver:<order>:<product> key is written by the one transition its claim lets "
    f"through; the count_block refusals are admin /admin/van-stock/counts only){_FALLBACK}",
    "STOCK_OVERRIDE_FORBIDDEN": _STOCK_OVERRIDE,
    "STOCK_CASE_DECISION_BLOCKED": _STOCK_CASE_DECISION,
    "STOCK_CASE_SELF_DECISION": _STOCK_CASE_DECISION,
    "STOCK_CHARGE_EVIDENCE_REQUIRED": _STOCK_CASE_DECISION,
    "DRIVER_EXPENSE_DECISION_BLOCKED": _EXPENSE_DECISION,
    "DRIVER_EXPENSE_SELF_DECISION": _EXPENSE_DECISION,
    "DRIVER_EXPENSE_REASON_REQUIRED": _EXPENSE_DECISION,
    "DRIVER_EXPENSE_REASON_TOO_LONG": _EXPENSE_DECISION,
    # Admin receipt photo (spec 2026-11-17 §6.8): GET /admin/driver-expenses/<id>/receipt only.
    "DRIVER_EXPENSE_NO_RECEIPT": _EXPENSE_RECEIPT,
    "DRIVER_EXPENSE_RECEIPT_UNAVAILABLE": _EXPENSE_RECEIPT,
    # Price-change transition (spec 2026-11-16): switch runs in Celery; courtesy routes are admin-UI only.
    "PRICE_CHANGE_PRODUCT_DISCOUNTED": f"{_NOT_ON_ROUTE} (price_change/switch.py: raised inside the Celery switch, "
    "logged, never answered over HTTP)",
    "PRICE_COURTESY_ALREADY_USED": f"{_NOT_ON_ROUTE} (price_change/courtesy.py mark_used: internal guard, a "
    "ConflictError clients never reach)",
    "PRICE_COURTESY_REASON_REQUIRED": f"{_NOT_ON_ROUTE} (price_change/courtesy.py grant_exception: answered by the "
    "admin-UI route POST /api/v1/admin/customers/<id>/price-courtesy)",
    # Admin dispatch map.
    "DISPATCH_DUPLICATE_STOP": f"{_NOT_ON_ROUTE} (route_edit_service.py:75: admin dispatch)",
    "DISPATCH_ROUTE_NOT_FOUND": f"{_NOT_ON_ROUTE} (route_edit_service.py:80: admin dispatch)",
    "DISPATCH_ROUTE_STALE": f"{_NOT_ON_ROUTE} (route_edit_service.py:36, admin_dispatch.py:222)",
    "DISPATCH_SAME_DRIVER": f"{_NOT_ON_ROUTE} (route_edit_service.py:210: admin dispatch)",
    "STAFF_DELIVERY_NOT_POOLABLE": f"{_NOT_ON_ROUTE} (staff_service.py:1227: admin dispatch Return to pool only)",
    "STAFF_ORDER_NOT_ACTIVE": f"{_NOT_ON_ROUTE} (staff_service.py:1240: admin dispatch Return to pool only)",
    # Admin sales back office.
    "SALES_AGENT_PROFILE_REQUIRED": f"{_NOT_ON_ROUTE} (staff_service.py:834, outlet_service.py:1359: admin_sales.py)",
    "SALES_CONTACT_NOT_FOUND": f"{_NOT_ON_ROUTE} (outlet_service.py:632: admin outlet-contact edit/delete)",
    "SALES_CONTACT_PRIMARY_REQUIRED": f"{_NOT_ON_ROUTE} (outlet_service.py:646: admin outlet-contact edit)",
    "SALES_EXCEPTION_TYPE_INVALID": f"{_NOT_ON_ROUTE} (exception_feed_service.py:455: admin /sales/exceptions)",
    "SALES_LOST_REASON_INVALID": f"{_NOT_ON_ROUTE} (outlet_service.py:1648: admin /sales/outlets/<id>/mark-lost)",
    "SALES_PAYMENT_TERMS_INVALID": f"{_NOT_ON_ROUTE} (outlet_service.py:1099: admin outlet PUT; the agent PUT drops "
    "payment_terms, staff_sales.py AGENT_EDITABLE_OUTLET_FIELDS)",
    "SALES_PHOTO_NOT_FOUND": f"{_NOT_ON_ROUTE} (visit_service.py:981: admin /sales/visit-photos/<id>/file)",
    "SALES_PHOTO_UNAVAILABLE": f"{_NOT_ON_ROUTE} (visit_service.py:992: admin /sales/visit-photos/<id>/file)",
    "SALES_VISIT_PHOTO_FILTER_INVALID": f"{_NOT_ON_ROUTE} (visit_service.py:860: admin /sales/visits)",
    "STAFF_INVALID_EMPLOYMENT_TYPE": f"{_NOT_ON_ROUTE} (staff_service.py:780: admin /staff/sales-agents)",
    "STAFF_SALES_AGENT_EXISTS": f"{_NOT_ON_ROUTE} (staff_service.py:792: admin POST /staff/sales-agents)",
    # Admin sales pay: the plan, terms and period services behind api/admin_sales_pay.py.
    "SALES_PAY_ALREADY_STARTED": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_AMOUNT_INVALID": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_DATE_INVALID": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_MONTH_LOCKED": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_NOT_FOUND": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_PLAN_INVALID": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_SYNC_INCOMPLETE": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_TERMS_MISSING": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_NOT_STARTED": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_REASON_REQUIRED": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_PERIOD_NOT_ENDED": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_PREVIOUS_PERIOD_NOT_APPROVED": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_PREVIOUS_PERIOD_OPEN": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_STATE_INVALID": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    "SALES_PAY_TERMS_INVALID": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    # Sales-agent pay (spec 2026-09-28): the admin pay routes and the pure pay rules.
    "SALES_PAY_MONTH_INVALID": f"{_BOT_NEVER_SENDS} (GET /staff/sales/me/earnings/lines ?month= and "
    f"/staff/sales/me/statements/<month>: the bot only echoes months the backend gave it){_FALLBACK}",
    # The admin outlet-plan routes too (final-review I1); the staff outlet PUT never carries class or cadence.
    "SALES_PAY_SELF_DECISION": f"{_NOT_ON_ROUTE} (pay_rules.check_self_decision: M2, OA2/OA3, admin outlet plan, "
    "admin outlet Move pin, admin order address change)",
    # Sales-agent pay: a retired penalty type (compensation spec §4.16).
    "SALES_PAY_PENALTY_TYPE_INACTIVE": f"{_NOT_ON_ROUTE} (api/admin_sales_pay.py: admin pay)",
    # Staff routes the bot reaches, but never with the input or timing these need.
    "BOTTLE_IDEMPOTENCY_KEY_INVALID": f"{_BOT_NEVER_SENDS}: the retry token is uuid4().hex, always inside the "
    f"pattern (bottle_tracking_service.py:285, bottle_collection.py _new_intent_token){_FALLBACK}",
    "BOTTLE_SCOPE_INVALID": f"{_BOT_NEVER_SENDS}: a pre-CHECK-constraint legacy balance row, not a driver action "
    f"(bottle_tracking_service.py:2027){_FALLBACK}",
    "BOTTLE_SCOPE_LOCK_NOT_HELD": f"{_BOT_NEVER_SENDS}: a lock-coverage probe that only a backend programming error "
    f"trips (bottle_tracking_service.py:563){_FALLBACK}",
    "BOTTLE_SESSION_JOIN_OWN": f"{_BOT_NEVER_SENDS}: /bottles/sessions/joinable excludes the caller's sessions and "
    f"available-drivers excludes the owner (bottle_tracking_service.py:3501/3631){_FALLBACK}",
    "TRIP_LINE_DUPLICATE": f"{_BOT_NEVER_SENDS}: the picker sends one line per published product{_FALLBACK}",
    "TRANSFER_LINE_NOT_ASKED": f"{_BOT_NEVER_SENDS}: the count picker offers only the asked lines{_FALLBACK}",
    "INVITE_MEMBER_REQUIRED": f"{_BOT_NEVER_SENDS}: the invite always carries the picked driver's id from the button "
    f"(staff.py:1514, bottle_session.py execute_invite_driver){_FALLBACK}",
    "STAFF_COLLECTION_AMOUNT_REQUIRED": f"{_BOT_NEVER_SENDS}: cash_collection.py posts only after checking the "
    f"customer and amount (staff.py:685){_FALLBACK}",
    "STAFF_CUSTOMER_ID_REQUIRED": f"{_BOT_NEVER_SENDS}: cash_collection.py posts only after checking the customer "
    f"and amount (staff.py:683){_FALLBACK}",
    "STAFF_INVALID_ACCURACY": f"{_BOT_NEVER_SENDS}: horizontal_accuracy is Telegram's own 0-1500 m value, never "
    f"NaN or negative (staff_service.py:2069/2074){_FALLBACK}",
    "INVALID_DELIVERY_ADDRESS": f"{_BOT_NEVER_SENDS}: the agent's visit order sends no address; the backend passes "
    f"the outlet's own address_id (visit_service.py:613), refused only if that row belongs to another "
    f"account{_FALLBACK}",
    "DELIVERY_DATE_REQUIRED": f"{_BOT_NEVER_SENDS}: re-dispatch always passes a date, the one the operator tapped "
    f"or local today when none is sent (order_schedule_service.py _apply_reschedule, staff_service.py "
    f"redispatch_failed_delivery){_FALLBACK}",
    "ORDER_ITEM_BELOW_MIN_QUANTITY": f"{_BOT_NEVER_SENDS}: the visit order refuses a line under the product "
    f"minimum first, as SALES_ORDER_MIN_QTY (visit_service.py), before create_order reads it{_FALLBACK}",
    "ORDER_RESCHEDULE_REASON_TOO_LONG": f"{_BOT_NEVER_SENDS}: the re-dispatch POST carries no reason "
    f"(order_schedule_service.py _normalize_reason, api_client.redispatch_delivery){_FALLBACK}",
    "SALES_CONTACT_ROLE_INVALID": f"{_BOT_NEVER_SENDS}: a new outlet's contact is always role 'owner' and the bot "
    f"never calls the agent contacts POST (outlet_service.py:516, new_outlet.py){_FALLBACK}",
    "SALES_OUTLET_CLASS_INVALID": f"{_BOT_NEVER_SENDS}: the class keyboard sends only A/B/C or nothing "
    f"(outlet_service.py:488/1065, new_outlet.py){_FALLBACK}",
    "SALES_OUTLET_NAME_REQUIRED": f"{_BOT_NEVER_SENDS}: the typed name is stripped and re-asked when empty "
    f"(outlet_service.py:455, new_outlet.py){_FALLBACK}",
    "SALES_OUTLET_TYPE_INVALID": f"{_BOT_NEVER_SENDS}: the type comes from a keyboard checked against OUTLET_TYPES "
    f"(outlet_service.py:452, new_outlet.py){_FALLBACK}",
    "SALES_WINDOW_INVALID": f"{_BOT_NEVER_SENDS}: raised by the outlet PUT (outlet_service.py:1044/1056), which "
    f"the bot never calls{_FALLBACK}",
    # Driver cash expenses: the body checks the bot's own draft always passes.
    "DRIVER_EXPENSE_IDEMPOTENCY_KEY_REUSED": _EXPENSE_CLAIM_BODY,
    "DRIVER_EXPENSE_CATEGORY_INVALID": _EXPENSE_CLAIM_BODY,
    "DRIVER_EXPENSE_IDEMPOTENCY_KEY_REQUIRED": _EXPENSE_CLAIM_BODY,
    "DRIVER_EXPENSE_RECEIPT_INVALID": _EXPENSE_CLAIM_BODY,
    "DRIVER_EXPENSE_NOT_FOUND": f"{_BOT_NEVER_SENDS} (claims.py withdraw: the bot sends only ids it listed for this "
    f"driver){_FALLBACK}",
    "ORDER_NOT_FOUND": f"{_RACE_ONLY}: re-dispatch reads the delivery first (STAFF_DELIVERY_NOT_FOUND); this needs "
    f"an admin to delete the order inside the lock window (order_schedule_service.py _apply_reschedule){_FALLBACK}",
    "ORDER_RESCHEDULE_WINDOW_INVALID": f"{_RACE_ONLY}: the bot sends no window and re-dispatch passes the order's "
    f"own, so a window is judged only if an admin changed it between the unlocked read and the lock, and that "
    f"re-date already took the row out of FAILED (order_schedule_service.py _refuse_disallowed_schedule){_FALLBACK}",
    "ORDER_RESCHEDULE_WINDOW_PASSED": f"{_RACE_ONLY}: the bot sends no window and re-dispatch passes the order's "
    f"own, so a window is judged only if an admin changed it between the unlocked read and the lock, and that "
    f"re-date already took the row out of FAILED (order_schedule_service.py _refuse_disallowed_schedule){_FALLBACK}",
    # Duplicate-address guard.
    "ADDRESS_PIN_WITH_DRIVER": _ADDRESS_PIN_RULE,
    "ADDRESS_PIN_SHARED_PLACE": _ADDRESS_PIN_RULE,
    "ADDRESS_PIN_OUTLET": _ADDRESS_PIN_RULE,
    "OUTLET_ADDRESS_CHANGED": f"{_NOT_ON_ROUTE} (address_pin_service.py apply_pin_change with an outlet: admin "
    "/admin/tryouts/<id>/convert, admin /admin/sales/outlets/<id>/pin)",
    "ADDRESS_MOVE_TOO_FAR": _ADDRESS_PIN_RULE,
    "ADDRESS_MOVE_NEEDS_PIN": f"{_NOT_ON_ROUTE} (auth_service.py move_user_address: customer POST "
    "/auth/addresses/<id>/move)",
    # The product's bottle-trip setting.
    "TRIP_UNIT_ON_RETURNABLE": f"{_NOT_ON_ROUTE} (product_service.py check_product_save: admin /admin/products)",
    "TRIP_UNIT_SETTING_BLOCKED": f"{_NOT_ON_ROUTE} (product_service.py check_product_save: admin /admin/products)",
    "PRODUCT_ACCESSORY_RETURNABLE": _PRODUCT_SAVE,
    "PRODUCT_COUNTED_TWICE": _PRODUCT_SAVE,
    "PRODUCT_ACCESSORY_TRYOUT": _PRODUCT_SAVE,
    "PRODUCT_STOCK_NOT_ZERO": _PRODUCT_SAVE,
    "PRODUCT_STOCK_MANAGED_BY_VAN_STOCK": _STOCK_OWNER,
    "PRODUCT_FACT_CHANGE_BLOCKED": _PRODUCT_SAVE,
    "PRODUCT_CATEGORY_KIND_LOCKED": _PRODUCT_SAVE,
    "PRODUCT_NAMED_BY_REWARD": _PRODUCT_SAVE,
    "FILE_TYPE_NOT_ALLOWED": _IMAGE_UPLOAD,
    "FILE_CONTENT_MISMATCH": _IMAGE_UPLOAD,
    "FILE_TOO_LARGE": _IMAGE_UPLOAD,
    "IMAGE_TOO_MANY_PIXELS": _IMAGE_UPLOAD,
    "IMAGE_UNREADABLE": _IMAGE_UPLOAD,
    # The accessories' money rules (spec 2026-11-18 §6.8): admin pages only.
    "REWARD_PRODUCT_NOT_ELIGIBLE": f"{_NOT_ON_ROUTE} (loyalty_service.py validate_reward_product: admin "
    "/admin/loyalty/rewards*)",
    "CONTRACT_BANK_PRICE_CASH_ONLY": f"{_NOT_ON_ROUTE} (corporate_contract_service.py upsert_contract_prices: admin "
    "/admin/corporate/contracts/<id>/prices)",
    # The menus' basket query (spec 2026-11-18 §6.4).
    "BASKET_ITEMS_INVALID": f"{_BOT_NEVER_SENDS} (basket_serializers.parse_basket_items_query: the bot builds items "
    f"from its own lines){_FALLBACK}",
    # The receiver's count of a transfer.
    "BOTTLE_TRANSFER_COUNT_INCOMPLETE": f"{_BOT_NEVER_SENDS}: the bot answers every line the backend publishes in "
    f"lines{_FALLBACK}",
    # Which addresses a contract covers (spec 2026-12-07 §3): the admin Contracts page only.
    "CONTRACT_ADDRESS_FOREIGN": f"{_NOT_ON_ROUTE} (corporate_contract_service.py set_contract_addresses: admin "
    "/admin/corporate/contracts/<id>/addresses)",
    "CONTRACT_ADDRESS_OVERLAP": f"{_NOT_ON_ROUTE} (corporate_contract_service.py set_contract_addresses / "
    "update_contract: admin /admin/corporate/contracts*; an outlet approval's contract step reaches the staff bot "
    "as SALES_APPROVAL_STEP_FAILED)",
    # Moving an order across contracts (spec 2026-12-07 §5): the admin Change address window, and the customer's
    # subscription address change as a per-order reason_code; no staff-bot route moves an order's address.
    "ADDRESS_OTHER_CONTRACT": f"{_NOT_ON_ROUTE} (order_address_change_service.py _refuse_unpickable: admin "
    "/admin/orders/<id>/delivery-address)",
    "ADDRESS_MOVE_REPRICES_PAID_ORDER": f"{_NOT_ON_ROUTE} (order_address_change_service.py _refuse_unpickable: admin "
    "/admin/orders/<id>/delivery-address)",
    # Spec 2026-12-07 §9 Q2: a customer's own address edit/delete, the admin's user-address delete, and the
    # customer bot's phone-link merge; contract creation needs its addresses (admin Contracts page).
    "ADDRESS_ON_CONTRACT": f"{_NOT_ON_ROUTE} (corporate_contract_service.py assert_address_not_on_contract: "
    "customer /addresses, /auth/addresses and admin /admin/users/<id>/addresses)",
    # Phase 3 (plan 2026-12-21 Task 2): the admin's contract edit locks the customer and the number, checks legal data.
    "CONTRACT_CONTACT_LOCKED": f"{_NOT_ON_ROUTE} (corporate_contract_service.py update_contract: admin PUT "
    "/admin/corporate/contracts/<id>)",
    "CONTRACT_NUMBER_LOCKED": f"{_NOT_ON_ROUTE} (corporate_contract_service.py update_contract: admin PUT "
    "/admin/corporate/contracts/<id>)",
    "CONTRACT_LEGAL_INVALID": f"{_NOT_ON_ROUTE} (corporate_contract_service.py update_contract: admin PUT "
    "/admin/corporate/contracts/<id>)",
    # Phase 3 (plan 2026-12-21 Task 4): the admin user edit refuses a type change its contracts forbid.
    "USER_TYPE_CONTRACT_CONFLICT": f"{_NOT_ON_ROUTE} (corporate_contract_service.py refuse_type_change: admin PUT "
    "/admin/users/<id>)",
    "ACCOUNT_MERGE_CONTRACT": f"{_NOT_ON_ROUTE} (cross_platform_sync_service.py refuse_contract_merge: the customer "
    "bot's /auth/link-phone-account)",
    # Owner decision 2026-12-17: a phone link never merges a staff account.
    "ACCOUNT_MERGE_STAFF": f"{_NOT_ON_ROUTE} (cross_platform_sync_service.py refuse_staff_merge: the customer bot's "
    "/auth/link-phone-account)",
    "CONTRACT_ADDRESSES_REQUIRED": f"{_NOT_ON_ROUTE} (corporate_contract_service.py create_contract: admin "
    "/admin/corporate/contracts)",
    # The admin Settings page (spec 2026-12-13 §6): a refused save or reset of `app_settings` overrides.
    "SETTINGS_INVALID": f"{_NOT_ON_ROUTE} (settings_service.py SettingsValidationError: admin PATCH "
    "/admin/settings, POST /admin/settings/reset)",
}


def _backend_codes() -> set[str]:
    codes = set()
    for path in (ROOT / "business_app").rglob("*.py"):
        for a, b in _CODE.findall(path.read_text(errors="ignore")):
            codes.add(a or b)
    return codes


def test_every_backend_error_code_is_classified():
    unclassified = sorted(
        _backend_codes()
        - set(BaseHandler.API_ERROR_CODE_KEY_MAP)
        - set(BESPOKE)
        - set(NOT_STAFF_FACING)
    )
    assert not unclassified, (
        "these backend error codes are neither translated for staff, handled by "
        "name, nor declared unreachable from the staff bot:\n  " + "\n  ".join(unclassified)
    )


def test_not_staff_facing_does_not_hide_a_mapped_code():
    assert not set(NOT_STAFF_FACING) & set(BaseHandler.API_ERROR_CODE_KEY_MAP)


def test_every_not_staff_facing_reason_says_why():
    """A reason names where the code is raised, or why a staff route that can raise
    it never does so for the bot — and then that staff see the backend's sentence."""
    for code, reason in NOT_STAFF_FACING.items():
        if reason.startswith(_NOT_ON_ROUTE):
            continue
        assert reason.startswith((_BOT_NEVER_SENDS, _RACE_ONLY)), f"{code}: {reason}"
        assert reason.endswith(_FALLBACK), f"{code}: {reason}"


def test_declarations_name_real_backend_codes():
    """A code renamed or deleted in the backend leaves no stale declaration behind."""
    stale = sorted((set(BESPOKE) | set(NOT_STAFF_FACING)) - _backend_codes())
    assert not stale, "declared here but raised nowhere in business_app/:\n  " + "\n  ".join(stale)
