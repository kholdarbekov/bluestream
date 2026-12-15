"""
Centralized Redis key namespace for BlueStream services.

Rationale (audit RED-001):
    Before this module, every service built Redis keys via ad-hoc f-strings
    (`f"bot:tokens:{telegram_id}"`, `f"rate:otp:{user_id}"`, ...). Prefixes
    drifted between `bot:`, `rate:`, `bs:`, and there was no way to enumerate
    which components shared a namespace or to migrate keys safely.

Rules:
    1. All Redis keys produced anywhere in this codebase SHOULD be built
       through a `RedisKeyspace` static method. No raw f-strings for keys
       outside this module (enforced by code review; see also lint note at
       the bottom of this file).
    2. Key *format* is considered a production contract. Do NOT rename an
       existing method's return value without a documented migration plan
       (dual-read/write or SCAN+RENAME) — doing so silently invalidates
       every outstanding rate-limit window, dedup mark, and cached token.
    3. New keys SHOULD be registered here before first use.

Usage tiers (`RedisUsageTier`) tag each keyspace with its failure semantics
so callers can decide *how* to react when Redis is unreachable:

    TIER_SECURITY      — rate limits, OTP windows, replay guards.
                         Fail closed. Deny the action. (See BOT-005.)
    TIER_RELIABILITY   — webhook dedup, idempotency keys, distributed locks.
                         Fail closed; retry when practical. Duplicating an
                         operation is worse than rejecting it.
    TIER_CACHE         — bot token cache, response caches, computed snapshots.
                         Fall through to source-of-truth with a metric.
                         Degraded performance is acceptable; correctness is not.

    TIER_RESERVATION   — inventory holds. Effectively tier-reliability but
                         called out so ops know stock state lives here.
"""
from __future__ import annotations

from datetime import date
from enum import Enum


# How long a reorder reminder's send claims are held: the customer bot route's two dedup claims
# (the request id and the episode step, telegram_bot/webhook_server.py) and the backend's email
# claim (`reorder_reminders_email_claim`, business_app/services/reorder_reminders/messaging.py).
# The unfinished sign-up/address/checkout reminders' email claim (`onboarding_reminders_email_claim`,
# business_app/services/onboarding_reminders/messaging.py) is held as long: a nudge row stays at one
# touch for days at most (touches 24 h and 72 h after the anchor, a Later tap defers), well inside it.
# Not the 24 h webhook default: the daily run re-publishes a step's queued send about 24 h after the
# first push, and an episode can stay at one step for up to REORDER_REMINDER_GAP_DAYS, so a claim
# that lapsed sooner could send the same reminder twice. One constant for both services.
REORDER_REMINDER_CLAIM_TTL_SECONDS = 31 * 24 * 60 * 60


class RedisUsageTier(Enum):
    TIER_SECURITY = 'security'
    TIER_RELIABILITY = 'reliability'
    TIER_CACHE = 'cache'
    TIER_RESERVATION = 'reservation'


class RedisKeyspace:
    """Single source of truth for Redis key construction.

    Methods return the *current production* key format. Callers should never
    concatenate their own prefix onto the return value.
    """

    # ---- Telegram customer bot -------------------------------------------

    # Tier: CACHE. Token refresh is expensive but tolerable to re-do if the
    # cache misses — we can always hit the backend /auth endpoint.
    @staticmethod
    def bot_token_cache(telegram_id: int) -> str:
        return f"bot:tokens:{telegram_id}"

    # Tier: RELIABILITY. Held during token refresh to prevent stampede.
    @staticmethod
    def bot_refresh_lock(telegram_id: int) -> str:
        return f"bot:refresh_lock:{telegram_id}"

    # Tier: SECURITY. Generic per-user bot rate limit (sliding window).
    @staticmethod
    def bot_rate_limit(user_id: int) -> str:
        return f"rate:bot:{user_id}"

    # Tier: SECURITY. OTP issuance rate limit.
    @staticmethod
    def bot_otp_rate_limit(user_id: int) -> str:
        return f"rate:otp:{user_id}"

    # Tier: RELIABILITY. De-dup marker for backend→bot payment notifications,
    # keyed by order id (see webhook_server + handlers/payments).
    @staticmethod
    def bot_payment_message(order_id: int | str) -> str:
        return f"bot:payment_msg:{order_id}"

    # Tier: RELIABILITY. Dedup marker for inbound /internal/* webhooks from
    # backend → customer bot. Keyed by `(endpoint, request_id)` so the same
    # request_id replayed against a different endpoint doesn't false-positive.
    # 24h TTL: cross-replica safe, survives bot restarts, matches PAY-002 SLA
    # for backend retry storms (gateway-side already capped at <24h). A route whose
    # sender can re-push later than that passes its own TTL to `_is_duplicate_webhook`
    # (`/internal/reorder-reminder` holds its claims 31 days).
    @staticmethod
    def bot_webhook_dedup(endpoint: str, request_id: str) -> str:
        return f"bot:webhook_dedup:{endpoint}:{request_id}"

    # Tier: RELIABILITY. Short-lived dedup lock for inline-button taps from a
    # user. Without this lock, double-taps (or Telegram redelivering the same
    # callback after a network glitch) caused our handlers to run twice
    # against the same `query.message.message_id`: the first run delete-and-
    # replaced the source message (the standard navigation pattern for photo-
    # hosted buttons), and the second run then tried to edit/delete a message
    # that no longer existed — producing the "Message to edit not found" /
    # "Message to delete not found" warning pair seen in production logs.
    # `data_digest` is a short (16-hex-char) sha256 of the raw callback_data,
    # so the key length is bounded and safe regardless of callback payload.
    # TTL is intentionally short (~2s) — long enough to swallow a double-tap
    # or a Telegram redelivery, short enough that a deliberate second tap
    # (e.g. "go back, do it again") still works.
    @staticmethod
    def bot_callback_dedup(user_id: int, data_digest: str) -> str:
        return f"bot:callback_dedup:{user_id}:{data_digest}"

    # Tier: CACHE. The customer bot's persisted `user_data` (telegram_bot/flow_persistence.py), so an open
    # flow's answers survive a deploy. JSON; TTL refreshed on every write. Lost on a Redis outage: the bot
    # starts empty and only restart survival is lost.
    @staticmethod
    def bot_flow_user_data(user_id: int) -> str:
        return f"bot:flow:user_data:{user_id}"

    # Tier: CACHE. One persisted conversation state of the customer bot: the conversation `name`, keyed
    # `(chat_id, user_id)` as PTB keys it. Same store and failure semantics as `bot_flow_user_data`.
    @staticmethod
    def bot_flow_conversation(name: str, chat_id: int, user_id: int) -> str:
        return f"bot:flow:conv:{name}:{chat_id}:{user_id}"

    # ---- Staff bot -------------------------------------------------------

    # Tier: CACHE.
    @staticmethod
    def staff_bot_token_cache(telegram_id: int) -> str:
        return f"staff_bot:tokens:{telegram_id}"

    # Tier: RELIABILITY. Token-refresh stampede lock.
    @staticmethod
    def staff_bot_refresh_lock(telegram_id: int) -> str:
        return f"staff_bot:refresh_lock:{telegram_id}"

    # Tier: RELIABILITY. Webhook event dedup marker (`NX` on `set`).
    @staticmethod
    def staff_bot_webhook_event(event_id: str) -> str:
        return f"staff_bot:webhook_events:{event_id}"

    # Tier: SECURITY. One-time staff invite token (getdel). Token is the
    # secret — keep the key path opaque outside this module.
    @staticmethod
    def staff_bot_invite(invite_token: str) -> str:
        return f"staff_bot:invite:{invite_token}"

    # Tier: CACHE. Mirrors the in-process `pending_*_flow` flag for a driver
    # so the webhook server (running in the same process but outside the PTB
    # update context) can answer "is this user mid-flow?" without poking
    # `Application.user_data`. Value is the active flow name; absence means
    # "not in a text-input flow". TTL is a 30-min upper bound — any flow
    # taking longer than that is almost certainly abandoned, so letting the
    # mirror expire is safer than trusting a stale lock.
    @staticmethod
    def staff_bot_active_flow(telegram_id: int) -> str:
        return f"staff_bot:active_flow:{telegram_id}"

    # Tier: CACHE. Per-driver queue of pool-insertion suggestions deferred
    # while they were mid-flow. The drainer pops from this list when the
    # flow clears (or on the user's next non-flow callback). 15-min TTL
    # because pool composition shifts fast — older suggestions are stale.
    @staticmethod
    def staff_bot_pool_suggestion_queue(telegram_id: int) -> str:
        return f"staff_bot:pool_suggestion_queue:{telegram_id}"

    # Tier: CACHE. The staff bot's per-driver route-card state (card message
    # id, shift date, view, alert throttle). Shared between the PTB handlers
    # and the webhook server; survives bot restarts so the same card message
    # keeps being edited. 48h TTL == Telegram's deleteMessage window.
    @staticmethod
    def staff_bot_route_card(telegram_id: int) -> str:
        return f"staff_bot:route_card:{telegram_id}"

    # Tier: CACHE. The new-order push messages of one delivery, a hash of
    # telegram id -> message id written by the webhook's new-order handler.
    # After a successful accept the bot edits every other copy to "already
    # taken" and deletes the key (button audit B-15). 24h TTL: a pool order is
    # taken or moved within the day. A miss only leaves a stale Accept, which
    # the accept endpoint still refuses.
    @staticmethod
    def staff_bot_new_order_pushes(delivery_id: int) -> str:
        return f"staff_bot:new_order_pushes:{delivery_id}"

    # Tier: CACHE. The staff bot's per-driver location-nudge state: the cached
    # "is a nudge due" answer, the backend's interval, when the last nudge went
    # out, its message id (deleted before the next one and on a share) and how
    # many in a row were ignored (the back-off). 24h TTL: a lost key only means
    # the next navigation tap asks the backend again with the back-off reset.
    @staticmethod
    def staff_bot_location_nudge(telegram_id: int) -> str:
        return f"staff_bot:location_nudge:{telegram_id}"

    # ---- Backend (business_app) ------------------------------------------

    # Tier: SECURITY. Per-provider webhook replay guard.
    @staticmethod
    def webhook_provider_rate(provider: str) -> str:
        return f"bs:webhook:provider_rate:{provider.lower()}"

    # Tier: SECURITY. Per-sending-address payment-webhook limit (PAYMENT_WEBHOOK_RATE_LIMIT a minute), counted for
    # Payme and Click together, as the address is what is limited.
    @staticmethod
    def webhook_address_rate(address: str) -> str:
        return f"bs:webhook:address_rate:{address}"

    # Tier: SECURITY. Payment-webhook nonce replay guard (signature verifier).
    @staticmethod
    def webhook_replay_nonce(provider: str, nonce: str) -> str:
        return f"webhook_nonce:{provider.lower()}:{nonce}"

    # Tier: RESERVATION. Inventory hold (`setex` + TTL).
    @staticmethod
    def inventory_reservation(order_id: int | str, product_id: int | str) -> str:
        return f"inventory_reservation:{order_id}:{product_id}"

    # Tier: RESERVATION. Details hash for an active reservation.
    @staticmethod
    def reservation_details(order_id: int | str, product_id: int | str) -> str:
        return f"reservation_details:{order_id}:{product_id}"

    # Tier: CACHE. The sales-pay on-demand sync throttle (`SET NX EX`): present means the
    # agent's ledger was synced within SALES_PAY_ONDEMAND_SYNC_SECONDS. A throttle, never a
    # lock: the period row lock and the ledger's unique key keep the ledger right, so a Redis
    # failure means "sync anyway".
    @staticmethod
    def sales_pay_fresh(agent_user_id: int) -> str:
        return f"sales_pay:fresh:{agent_user_id}"

    # Tier: RELIABILITY. The daily reorder-reminder run's lock (`SET NX EX`, deleted by its holder
    # only). Every transition the run makes is a conditional update, so the lock only stops two runs
    # doing the same work twice; without Redis the run is skipped (fail closed), and the stale guard
    # and the next day's run absorb the gap.
    @staticmethod
    def reorder_reminders_run_lock() -> str:
        return "bs:reorder_reminders:run_lock"

    # Tier: RELIABILITY. The hourly unfinished sign-up/address/checkout reminder run's lock (`SET NX EX`, deleted by
    # its holder only), as `reorder_reminders_run_lock`: the unique indexes and the send task's checks keep the rows
    # right, so the lock only stops two runs doing the same work twice; without Redis the run is skipped (fail
    # closed) and the next hour's run picks the work up.
    @staticmethod
    def onboarding_reminders_run_lock() -> str:
        return "bs:onboarding_reminders:run_lock"

    # Tier: RELIABILITY. One driver's route re-plans take turns (business_app/utils/route_replan_turn.py): the turn
    # (`SET NX EX`, deleted by its holder only) and the re-plan requests parked while another run held it, a hash
    # holding the first `trigger` and a set of the stops named as left. Only efficiency rides on these: each re-plan
    # re-checks the route under its row lock before writing, so without Redis the re-plans run unserialised (fail
    # open) and stay correct.
    @staticmethod
    def route_replan_turn(driver_id: int) -> str:
        return f"bs:route_replan:turn:{int(driver_id)}"

    @staticmethod
    def route_replan_parked(driver_id: int) -> str:
        return f"bs:route_replan:parked:{int(driver_id)}"

    @staticmethod
    def route_replan_parked_left(driver_id: int) -> str:
        return f"bs:route_replan:parked_left:{int(driver_id)}"

    # Tier: CACHE. The road line of one driver's route on the dispatch map (`api/admin_dispatch.py`), keyed by the
    # route's `geometry_key` (`DispatchService.geometry_key`: its start on a ~150 m grid and its stops in order), so
    # the snapshot tells the page when to ask again. Without Redis the line is fetched on every ask.
    @staticmethod
    def dispatch_route_geometry(driver_id: int, geometry_key: str) -> str:
        return f"dispatch:route_geom:v5:{int(driver_id)}:{geometry_key}"

    # Tier: RELIABILITY. The claim on a reorder-reminder EMAIL for one (episode, step) (`SET NX EX`,
    # taken just before the Brevo call and never released: an email is never retried, spec §12).
    # It closes the two windows the event log cannot: a re-published copy overlapping the original,
    # and a worker that dies between Brevo's 2xx and the `reminder_sent` commit. Unlike the run lock
    # it fails OPEN: without Redis the email still goes out, as the customer bot's reminder route
    # falls back to its in-memory check, because the event log's once-per-step guard still holds
    # and an outage must not silence every email.
    @staticmethod
    def reorder_reminders_email_claim(episode_id: int, step: int) -> str:
        return f"bs:reorder_reminders:email_claim:{episode_id}:{step}"

    # Tier: RELIABILITY. The claim on an unfinished sign-up/address/checkout reminder EMAIL for one
    # (nudge, touch) (`SET NX EX`, taken just before the Brevo call and never released: an email is
    # never retried). The row lock cannot cover the email: the bot's 410 path and the email path both
    # commit, so a re-published copy can pass every check while the first copy is still inside
    # Brevo's call. Fails OPEN, as `reorder_reminders_email_claim`: the row lock and the
    # once-per-touch event guard still hold.
    @staticmethod
    def onboarding_reminders_email_claim(nudge_id: int, touch: int) -> str:
        return f"bs:onboarding_reminders:email_claim:{nudge_id}:{touch}"

    # Tier: SECURITY. One-time web→Telegram link; fail closed, consumed by GETDEL.
    # The token's payload `{user_id, issued_at, language}` (`SETEX`, CustomerTelegramLinkService).
    @staticmethod
    def customer_telegram_link(token: str) -> str:
        return f"bs:telegram_link:{token}"

    # Tier: SECURITY. One-time web→Telegram link; fail closed, consumed by GETDEL.
    # The customer's newest token (`SET ... GET EX`): issuing a link swaps it and deletes the old one.
    @staticmethod
    def customer_telegram_link_pointer(user_id: int) -> str:
        return f"bs:telegram_link_user:{user_id}"

    # Tier: SECURITY. The account's session cut-off (SessionRevocationService): every token issued
    # before it is refused. Kept for the refresh-token lifetime; the per-request read fails open,
    # the write fails loudly.
    @staticmethod
    def tokens_valid_after(user_id: int | str) -> str:
        return f"tokens_valid_after:{user_id}"

    # Tier: SECURITY. "Open on website" (Telegram login button, spec 2026-10-27 §9): a signed hash is good once
    # (`SET NX EX`, kept for as long as the tap could still be fresh); fail closed, Redis down signs nobody in. Keyed
    # on the hash's SHA-256 hex digest, never the hash, so Redis commands and their traces never carry it.
    @staticmethod
    def telegram_login_hash(hash_digest: str) -> str:
        return f"bs:telegram_login_hash:{hash_digest}"

    # Tier: SECURITY. "Open on website": the sign-ins of one Telegram account this hour (`INCR`, expiring an hour
    # after the first); fail closed.
    @staticmethod
    def telegram_login_attempts(telegram_id: int | str) -> str:
        return f"bs:telegram_login_rate:{telegram_id}"

    # Tier: SECURITY. Password sign-in lockout (`AuthService.login_user`): the wrong passwords counted (`INCR`, expiring
    # LOCKOUT_DURATION after the last) and the lock set when they reach MAX_LOGIN_ATTEMPTS. A typed identifier that
    # names an account spends that ACCOUNT's budget, whichever of its address or number, in whatever format, was typed.
    # One that names no account spends its own, under the legacy `login_attempts:` / `account_lockout:` keys, so an
    # unknown identifier is refused like a known one. The prefixes differ, so nothing typed can name an account's key.
    @staticmethod
    def sign_in_attempts(user_id: int) -> str:
        return f"bs:sign_in_attempts:{user_id}"

    @staticmethod
    def sign_in_lockout(user_id: int) -> str:
        return f"bs:sign_in_lockout:{user_id}"

    @staticmethod
    def sign_in_attempts_unknown(identifier: str) -> str:
        return f"login_attempts:{identifier}"

    @staticmethod
    def sign_in_lockout_unknown(identifier: str) -> str:
        return f"account_lockout:{identifier}"

    # Tier: CACHE. The Google Routes calls made on one Tashkent day (`INCR`, expiring two days after the first), the
    # cap `GOOGLE_ROUTES_DAILY_CAP` is checked against (`google_routes.get_traffic_aware_leg`). A bill guard, never a
    # gate, like `sales_pay_fresh`: it fails OPEN, so without Redis the call goes ahead. An operator reads a day's count
    # with `GET google_routes:calls:<YYYY-MM-DD>`; the count includes the calls the cap refused. `day` is a local
    # (Tashkent) date, never a UTC one: the budget turns over at local midnight.
    @staticmethod
    def google_routes_calls(day: date) -> str:
        return f"google_routes:calls:{day.isoformat()}"

    # Tier: CACHE. The capacity-aware ETA engine's "a recompute is already queued" marker (`SET NX EX`
    # ETA_RECOMPUTE_SCHEDULED_TTL_SECONDS, deleted by the run as it starts, and by a request whose publish failed). It
    # debounces a burst of commits into one recompute; losing it costs one extra recompute, never a missed one.
    @staticmethod
    def eta_recompute_scheduled() -> str:
        return "bs:eta_recompute:scheduled"

    # Tier: RELIABILITY. The ETA recompute's run lock (`SET NX EX` ETA_RECOMPUTE_LOCK_SECONDS, an owner token, deleted
    # by its holder only). It keeps two recomputes from interleaving; a run that finds it held re-requests itself for
    # the lock's remaining TTL instead of waiting.
    @staticmethod
    def eta_recompute_lock() -> str:
        return "bs:eta_recompute:lock"

    # Tier: CACHE. The ETA engine's latest whole plan, kept for staff (`eta_plan/published.py`, owner decision D13):
    # one JSON value each run writes (`SET EX` ETA_PLAN_SNAPSHOT_TTL_SECONDS), read by the dispatch snapshot and the
    # staff bot's active list for their per-stop times and finish. There is no other source: lost, staff see no
    # times until the next run.
    @staticmethod
    def eta_plan_snapshot() -> str:
        return "bs:eta_plan:snapshot:v1"

    # Tier: CACHE. The IndexNow submission's "a submission is already queued" marker (`SET NX EX` twice the
    # INDEXNOW_COUNTDOWN_SECONDS setting, deleted by the run as it starts, and by a request whose publish failed). It
    # debounces a burst of saves into one submission; losing it costs one extra submission, never a missed one.
    @staticmethod
    def indexnow_submit_scheduled() -> str:
        return "bs:indexnow:scheduled"

    # Tier: RELIABILITY. Van stock's "sold out" Slack alert of one accessory on one Tashkent day (`SET NX EX`
    # STOCK_ZERO_ALERT_KEY_TTL_HOURS, `VanStockAlerts.announce_sellable_zero`): the first run that sets it posts, every
    # other run that day posts nothing; a post Slack refused deletes it again. `day` is a local (Tashkent) date, never a
    # UTC one: the alert turns over at local midnight.
    @staticmethod
    def van_stock_zero_alert(product_id: int, day: date) -> str:
        return f"van_stock:zero:{product_id}:{day.isoformat()}"

    # Tier: RELIABILITY. The one daily warning that Click's status_by_mti lookup keeps refusing requests
    # (`ClickPaymentProviderService._warn_mti_lookup_failing`, `SET NX EX`): the first refused check of a Tashkent day
    # logs it, every other check that day logs only its INFO step. Losing the key costs one repeated warning.
    @staticmethod
    def click_mti_lookup_failing_alert(day: date) -> str:
        return f"bs:click:mti_lookup_failing:{day.isoformat()}"

    # Tier: RELIABILITY. The one Slack nudge a week about an order the delivery zone holds (`OrderZoneService.
    # alert_once`, `SET NX EX` ZONE_HOLD_ALERT_TTL_SECONDS): the auto-confirm and release sweeps skip such an order
    # every tick, and only the first skip of the week posts. Without Redis nothing is posted (the admin Orders filter
    # stays the flag); losing the key costs one repeated post.
    @staticmethod
    def order_zone_hold_alert(order_id: int) -> str:
        return f"bs:order:zone_hold_alert:{order_id}"

    # Tier: RELIABILITY. The one "AquaCoins expire soon" notice of one customer's batch of coins, the batch being the
    # coins that expire on one Tashkent day (`send_points_expiring_soon_reminders`, `SET NX EX` until two days past
    # that day): the first daily run that sets it sends, later runs skip the batch; a send no channel delivered (no
    # template yet, a provider refusal) deletes it again, so the next run retries. Losing the key costs one repeat.
    @staticmethod
    def loyalty_points_expiring_notice(user_id: int, expiry_day: date) -> str:
        return f"loyalty:points_expiring_notice:{user_id}:{expiry_day.isoformat()}"

    # ---- Scan patterns ---------------------------------------------------
    # SCAN patterns use `*` wildcards. Callers should prefer these helpers
    # over inlining `f"{prefix}:*"` so the wildcard shape stays in sync
    # with the writer above.

    @staticmethod
    def inventory_reservation_pattern(order_id: int | str) -> str:
        return f"inventory_reservation:{order_id}:*"

    @staticmethod
    def reservation_details_pattern(order_id: int | str) -> str:
        return f"reservation_details:{order_id}:*"

    @staticmethod
    def inventory_reservation_by_product_pattern(product_id: int | str) -> str:
        return f"inventory_reservation:*:{product_id}"

    @staticmethod
    def all_reservation_details_pattern() -> str:
        return "reservation_details:*"

    @staticmethod
    def bot_flow_user_data_pattern() -> str:
        return "bot:flow:user_data:*"

    @staticmethod
    def bot_flow_conversation_pattern(name: str) -> str:
        return f"bot:flow:conv:{name}:*"


# Mapping used by ops tooling / dashboards to group keys by failure-mode tier.
# Kept adjacent to the methods above so a new keyspace without a tier entry is
# obvious in code review.
KEYSPACE_TIERS: dict[str, RedisUsageTier] = {
    'bot_token_cache':                   RedisUsageTier.TIER_CACHE,
    'bot_refresh_lock':                  RedisUsageTier.TIER_RELIABILITY,
    'bot_rate_limit':                    RedisUsageTier.TIER_SECURITY,
    'bot_otp_rate_limit':                RedisUsageTier.TIER_SECURITY,
    'bot_payment_message':               RedisUsageTier.TIER_RELIABILITY,
    'bot_webhook_dedup':                 RedisUsageTier.TIER_RELIABILITY,
    'bot_callback_dedup':                RedisUsageTier.TIER_RELIABILITY,
    'bot_flow_user_data':                RedisUsageTier.TIER_CACHE,
    'bot_flow_conversation':             RedisUsageTier.TIER_CACHE,
    'staff_bot_token_cache':             RedisUsageTier.TIER_CACHE,
    'staff_bot_refresh_lock':            RedisUsageTier.TIER_RELIABILITY,
    'staff_bot_webhook_event':           RedisUsageTier.TIER_RELIABILITY,
    'staff_bot_invite':                  RedisUsageTier.TIER_SECURITY,
    'staff_bot_active_flow':             RedisUsageTier.TIER_CACHE,
    'staff_bot_pool_suggestion_queue':   RedisUsageTier.TIER_CACHE,
    'staff_bot_route_card':              RedisUsageTier.TIER_CACHE,
    'staff_bot_new_order_pushes':        RedisUsageTier.TIER_CACHE,
    'staff_bot_location_nudge':          RedisUsageTier.TIER_CACHE,
    'webhook_provider_rate':             RedisUsageTier.TIER_SECURITY,
    'webhook_address_rate':              RedisUsageTier.TIER_SECURITY,
    'webhook_replay_nonce':              RedisUsageTier.TIER_SECURITY,
    'inventory_reservation':             RedisUsageTier.TIER_RESERVATION,
    'reservation_details':               RedisUsageTier.TIER_RESERVATION,
    'sales_pay_fresh':                   RedisUsageTier.TIER_CACHE,
    'reorder_reminders_run_lock':        RedisUsageTier.TIER_RELIABILITY,
    'onboarding_reminders_run_lock':     RedisUsageTier.TIER_RELIABILITY,
    'reorder_reminders_email_claim':     RedisUsageTier.TIER_RELIABILITY,
    'onboarding_reminders_email_claim':  RedisUsageTier.TIER_RELIABILITY,
    'customer_telegram_link':            RedisUsageTier.TIER_SECURITY,
    'customer_telegram_link_pointer':    RedisUsageTier.TIER_SECURITY,
    'tokens_valid_after':                RedisUsageTier.TIER_SECURITY,
    'telegram_login_hash':               RedisUsageTier.TIER_SECURITY,
    'telegram_login_attempts':           RedisUsageTier.TIER_SECURITY,
    'sign_in_attempts':                  RedisUsageTier.TIER_SECURITY,
    'sign_in_lockout':                   RedisUsageTier.TIER_SECURITY,
    'sign_in_attempts_unknown':          RedisUsageTier.TIER_SECURITY,
    'sign_in_lockout_unknown':           RedisUsageTier.TIER_SECURITY,
    'google_routes_calls':               RedisUsageTier.TIER_CACHE,
    'eta_recompute_scheduled':           RedisUsageTier.TIER_CACHE,
    'eta_recompute_lock':                RedisUsageTier.TIER_RELIABILITY,
    'eta_plan_snapshot':                 RedisUsageTier.TIER_CACHE,
    'route_replan_turn':                 RedisUsageTier.TIER_RELIABILITY,
    'route_replan_parked':               RedisUsageTier.TIER_RELIABILITY,
    'route_replan_parked_left':          RedisUsageTier.TIER_RELIABILITY,
    'dispatch_route_geometry':           RedisUsageTier.TIER_CACHE,
    'indexnow_submit_scheduled':         RedisUsageTier.TIER_CACHE,
    'van_stock_zero_alert':              RedisUsageTier.TIER_RELIABILITY,
    'loyalty_points_expiring_notice':    RedisUsageTier.TIER_RELIABILITY,
}


# ---- Lint / convention --------------------------------------------------
# A ripgrep-based CI check enforces rule (1) above. The intended invocation
# (see docs/audit/05-caching-and-redis.md RED-001 closure notes):
#
#     rg -n --glob '!shared/redis_keyspace.py' \
#        --glob '!docs/**' --glob '!tests/**' \
#        -e 'f"(bot:|rate:|otp:|bs:|inventory_reservation:|reservation_details:|staff_bot:|webhook_nonce:|sales_pay:)' \
#        -e "f'(bot:|rate:|otp:|bs:|inventory_reservation:|reservation_details:|staff_bot:|webhook_nonce:|sales_pay:)"
#
# Any match in a non-excluded path is a violation: the caller should use a
# RedisKeyspace method instead. We exclude tests because test fixtures
# sometimes pre-populate fake-redis with exact production key shapes (pinning
# them via the same module is a future nice-to-have but not required today).
