# Settings page: what the owner needs to decide

**Decided 2026-12-14: the owner accepted every recommendation.** Each decision in section 2 now ends with its status, checked against the code on 2026-12-14:

- **Done**: built as recommended.
- **Kept as is**: the recommendation was to keep today's behaviour, so nothing changed.
- **Partly**: part of it was built; the entry says what is left and why.

Questions that came up while building are in section 2b, each with a recommendation. The pre-deploy checks in section 1 are still yours to do. The behaviour changes you will see after the deploy are listed in `docs/settings_page_deploy_runbook.md` §0b.

Source: the 121 questions raised while building the Settings page (kept out of the repo), each checked against the current uncommitted code on 2026-12-14. "Qn" means the n-th question in that file, counted from the top (1 to 121).

Classification: **64 still open** (8 of them are only pre-deploy `.env` checks, and the rest are grouped into decisions), **27 resolved by the code**, and **30 duplicates** (an earlier copy, or one a later review pass replaced).

Update 2026-12-14 (completeness batch): 10 more questions came from the batch builders and the completeness review (they have no Q number; each entry names its batch). They add **7 decisions** (5, 22, 24, 28, 29, 33, 37) and extend 6, 19 and 41, so there are now **41 decisions**. Decision 19 (old sign-ins) no longer needs code: the value is now on the Settings page. The other items this batch closed are at the end of section 3.

With no rows saved on the Settings page, every value keeps today's behaviour, except where a decision marked **Done** changed it (runbook §0b).

Note on prod values: the repo's `.env.production` is an April 2026 template, not the Pi's real file. The values quoted from it below show what *might* be set on the Pi. Only the Pi's own `.env` gives the real answer.

---

## 1) Pre-deploy checks (look at the Pi's `.env` before deploying)

1. **Delivery range, `DELIVERY_RADIUS_KM`: removed (owner decision 2026-12-14).** The delivery zone (`TASHKENT_POLYGON`) is now the only delivery-zone rule, also when an order's delivery is created, so the range needs no checking. A leftover line on the Pi's `.env` does nothing and may be deleted (check 11). One read-only check remains: an address saved before the zone guard can lie outside the zone, and its next delivery is now refused; deploy runbook §1e counts the ones open orders or live subscriptions still use. (Q51, Q29)
2. **General request limit, `RATE_LIMIT_REQUESTS`.** It must be a valid limit written like `1000/hour`; a bare number is not valid. The repo template says **100/hour**. The support-inbox page alone makes about 990 requests an hour, and admins in one office share one internet address, so 100/hour would lock admins out. **Action:** confirm the value is valid and at least 1000/hour. See Decision 4. (Q92, Q82)

   After this deploy the limit is exact (Decision 2). It is counted in Redis, per route and per internet address, and is shared by every server process; before, each process kept its own count. The auto-refreshing admin pages and the payment callbacks no longer count against it (Decisions 1 and 4). Both bots call the server directly from one address each, so all customer-bot users share one count per route, and so do all staff-bot users. Production's busiest hour in the last 7 days had about 945 requests across all routes together, so no single route is near 1000/hour today.
3. **Password minimum, `PASSWORD_MIN_LENGTH`.** The repo template says 10 and the example file says 8 (8 when unset). The page keeps whatever the Pi has. Decision 11 keeps 8. **Action:** make sure the Pi says 8 or has no line. If it says 10, change it to 8, or save 8 on Settings > Security after deploy. (Q97, Q76)
4. **Delivery fee, `DEFAULT_DELIVERY_FEE`.** Dev is 0 (free delivery); the repo template and `production.env.example` say 5000. The Pi's value is kept. **Action:** confirm it is the fee you charge. If prod is 0, `production.env.example` should be changed to 0 (it still says 5000). (Q22)
5. **Company identity values.** All of these keep today's value, so this is only a check that they are correct:
   - `COMPANY_NAME`: the template says "BlueStream Water Delivery", the brand is "Aqua Element".
   - `COMPANY_PHONE`: the template holds the placeholder +998901234567.
   - `COMPANY_TELEGRAM_BOT_URL`: this is now the only bot link, and it builds the Payme "back to the bot" link and the @handle on /contact. If it is set, it must point at the same bot as `TELEGRAM_BOT_USERNAME`.
   - `STAFF_BOT_USERNAME`: it has no env line, and the default is `blue_stream_group_staff_bot`. It must be the real staff bot, because staff invite links use it.
   - `MAIL_SUPPORT_EMAIL`: `/llms.txt` now prints it (Decision 34). It must be `support@aqua-element.uz`; the repo templates hold a placeholder.
   - `COMPANY_WIKIDATA_ID`: `/llms.txt` now prints it and leaves the Wikidata line out when it is empty (Decision 34). It must be `Q139719296`.

   Wrong values can be fixed on Settings > Company after deploy. (Q1, Q2, Q3, Q18)
6. **Search-site verification codes, `GOOGLE_SITE_VERIFICATION` / `YANDEX_SITE_VERIFICATION`.** The page accepts only the bare code. Dev holds the prefixed form (`google-site-verification=…`), so the meta tag prints the prefix and "Reset to default" is refused. **Action:** enter the bare codes, or clear them if both sites are verified by DNS. (Q6, Q16)
7. **Email sender, `BREVO_SENDER_EMAIL`.** It must not be set to an empty value: `MAIL_DEFAULT_SENDER` no longer acts as a backup. If the line is missing, `noreply@aqua-element.uz` is used. (Q9)
8. **`LOYALTY_POINTS_RATIO`** has been removed. Only if the Pi sets it to 100 does the cart's rough "points you'll earn" estimate (used only when no loyalty program exists) change from 100 to 250. This is harmless when a program exists. (Q53, Q65)
9. **`REORDER_REMINDER_GAP_DAYS` / `REORDER_REMINDER_SNOOZE_DAYS`** should be 30 or less. See Decision 32. (Q70)
10. **Marking-codes page row.** Not needed for this deploy: Decision 12 keeps the split. Check it only when the two waits are unified later. The read-only query is `SELECT tc_utilisation_enabled, tc_utilisation_delay_seconds FROM marking_code_task_config`, and the row should still read true / 120. (Q43, Q39)
11. **Optional cleanup, any time.** These Pi `.env` lines now do nothing and can be deleted: `JWT_ACCESS_TOKEN_EXPIRES`, `JWT_REFRESH_TOKEN_EXPIRES`, `ROUTE_CARD_REPOST_GAP_MESSAGES`, `FREE_DELIVERY_THRESHOLD`, `LOYALTY_POINTS_RATIO`, `SUBSCRIPTION_BILLING_DAY`, `SUBSCRIPTION_TRIAL_DAYS`, `SUBSCRIPTION_FAILED_PAYMENT_MAX_ATTEMPTS`, `MAIL_DEFAULT_SENDER`, `PAYMENT_TIMEOUT_MINUTES`, `EMERGENCY_DELIVERY_FEE`, `STAFF_MAX_ACTIVE_DELIVERIES`, `DELIVERY_RADIUS_KM`, `COMPANY_ADDRESS` (first copy its text into the address parts, Decision 39; deploy runbook §1b). If `COMPANY_LOGO_URL` points at the old `logo_aqua_element.svg`, clear it on Settings and the site logo is used. (Q78, Q103, Q12)
12. **Payment callback addresses, `CLICK_CALLBACK_ALLOWLIST` / `PAYME_WEBHOOK_IPS`.** No repo template sets them, so the Pi most likely has neither, which means no address check on Click or Payme callbacks today (the signature check still runs). Nothing breaks at deploy: an empty list keeps working until someone saves it. On the live server the page now refuses to save an empty list, or to Reset a saved list back to an empty `.env` value (Decision 5). **Action:** after deploy, enter Click's and Payme's published callback addresses on Settings > Payments > Callbacks ("Click callback addresses", "Payme callback addresses"). (2026-12-14 payments batch)
13. **Order limit vs staff basket limit, `MAX_ORDER_ITEMS` / `BASKET_ITEMS_MAX`.** The page now refuses a basket limit below the order limit (Decision 17). If the Pi sets `MAX_ORDER_ITEMS` above `BASKET_ITEMS_MAX` (both default to 50), nothing breaks at deploy, but every later save of either key is refused until the basket limit is raised. **Action:** make sure `BASKET_ITEMS_MAX` is at least `MAX_ORDER_ITEMS`. (2026-12-14 orders batch)
14. **Bots' retry count, `BUSINESS_API_MAX_RETRIES`.** Both bots now read it as "retries after the first try" (Decision 40f). With 3, the staff bot makes 4 calls instead of its old 3; the customer bot is unchanged. Retries happen only after a connection error or timeout, and only on calls that are safe to repeat. **Action:** none if 4 tries is fine (see 2b, question 5). Otherwise set it to 2, which also takes one retry away from the customer bot. (2026-12-14 company/web/system batch)

---

## 2) Decisions (most important first; all decided 2026-12-14)

Each entry: what is going on, what is kept now, the alternative, and the recommendation.

### Money, customers, security

1. **Payment-provider messages can be refused for good.** Payme and Click confirm payments by sending messages to the server. If one internet address sends more than 60 a minute, the extra messages get a "429" answer, and the code's own note says the providers treat a 429 as final and stop retrying. A payment could then go unrecorded. *Kept:* 60 a minute per address, answered with 429. *Alternative:* answer with "503, try again later" (as the per-provider limit already does), or raise or drop the per-address limit. *Recommendation:* switch to 503 with a retry time. It is a small change and removes the risk of losing a payment confirmation. (Q91)

   **Status:** Done. Both webhook limits (per address and per provider) now answer 503 with a retry time. The per-address count is kept in Redis, and a Redis failure lets the message through. The webhook is also exempt from the general limit, whose 429 would otherwise reach Click and Payme.

2. **Website request limits are counted per server process, not shared.** A misspelled setting name means the general limits (and those on uploads, Telegram login, unsubscribe and the coverage check) are counted inside each server process instead of in Redis. With 2 processes a visitor gets up to double the limit, and every restart resets the count. *Kept:* the current behaviour (looser than written). *Alternative:* fix the name so the limits are shared and exact. *Recommendation:* fix it, but together with Decision 4 and pre-deploy check 2, because exact limits will reach admins sooner. (Q83)

   **Status:** Done. The name is now `RATELIMIT_STORAGE_URI`, so the general limits are counted in Redis and are shared and exact. A Redis outage lets requests through instead of failing them. Done together with Decision 4 and pre-deploy check 2.

3. **SMS-code limits are shared by every bot customer.** The customer bot sends all customers' "send me a code" and "check my code" requests from one address. So 3 SMS codes a minute and 30 code checks an hour apply to *all* bot customers together, not to each one. At a busy moment, real customers are told to wait. *Kept:* counted per address. *Alternative:* count per customer account, as the Telegram-link step already does. *Recommendation:* count per account. (Q90)

   **Status:** Done. "Send me a code" (3 a minute) and "check my code" (30 an hour) now count per account.

4. **Admin pages run into the general request limit.** At today's refresh speeds the support inbox alone makes about 990 requests an hour, and the general limit in production is 1000/hour per address, shared by every admin in the office. The page already stops anyone setting faster refreshes. *Kept:* admin pages count against the general limit. *Alternative:* exempt the auto-refreshing admin pages, or give them their own higher limit. *Recommendation:* exempt them (they already require an admin login). This becomes more urgent if Decision 2 is fixed. (Q121)

   **Status:** Done. The 15 auto-refreshing admin reads no longer count against the general limit (support inbox, dispatch, dashboard, menu counters and similar). They still need an admin login. List pages that reload every 30 s still count, about 120 requests an hour per open tab (2b, question 6).

5. **Payment callback address lists can be emptied on the page.** `CLICK_CALLBACK_ALLOWLIST` and `PAYME_WEBHOOK_IPS` (Settings > Payments, "Click/Payme callback addresses") list the provider addresses allowed to send payment callbacks. An empty list means "no address check", and one save can make it empty. The values are validated and carry a warning, and the signature check stays either way. *Kept:* editable, empty allowed. *Alternative:* refuse an empty list in production, or keep both in `.env` like the other security switches. *Recommendation:* refuse an empty list in production. It blocks only a mistake and keeps the lists editable when a provider adds an address. (2026-12-14 completeness review)

   **Status:** Done. In production only, the page refuses to save an empty list and refuses a Reset to an empty one. A list that is empty today keeps working until someone saves it (pre-deploy check 12).

6. **The "emergency order" feature is broken and unused.** Its web address saves the order and then crashes with an error. Its fee (`EMERGENCY_DELIVERY_FEE`) is never charged. Its "within 2 hours" promise disagrees with the delivery estimate. No bot, website or admin screen uses it. *Kept:* as is, with its three settings on the page. *Alternative:* (a) remove the feature and its three settings, or (b) build it properly (charge the fee, create the delivery, one "2 hours" rule that also drives the admin priority flag). *Recommendation:* (a) remove it. Build it later only if you actually want an express service. (Q34; also Q20, Q21, Q24)

   The emergency order's 30-second auto-assign delay was left as a fixed number: it goes with the route if (a) is chosen.

   **Status:** Done (a). Removed: the route, its three settings, its rate-limit setting, the fee and the never-queued notification task. The database columns stay, so old orders still display.

7. **Lowering the order limits can silently stop a subscription.** If "maximum products per order" or "maximum quantity per product" is set below what an active subscription holds, the page shows a warning but saves. That subscription's daily order then fails every day until someone edits it, and the customer is not told. (The page already refuses a subscription limit above the order limit.) *Kept:* warn and save. *Alternative:* refuse the save while a subscription would break, or turn the failure into a message to the customer. *Recommendation:* refuse the save and list the affected subscriptions. (Q36; Q30 is the rule already built)

   **Status:** Done. A save that lowers either limit below what an active or paused subscription holds is refused (paused ones bill again when resumed; 2b, question 1). The message names up to 20 subscriptions and then says "and N more". Raising a limit, or a Reset that raises it, is never refused.

8. **Stock hold vs auto-confirm timing.** A new order holds its bottles for 30 minutes, and orders are auto-confirmed after 15 minutes plus the check interval. If someone sets the hold shorter than that, bottles can show as free before the order is confirmed. *Kept:* no cross-check (today's values are safe). *Alternative:* the page refuses a hold shorter than the auto-confirm wait plus the check interval. *Recommendation:* add the rule. It only blocks a mistake. (Q35, Q32)

   **Status:** Done. The hold must be at least 60 × (auto-confirm wait + check interval) seconds. Today's values pass: 1800 s against 1500 s. The auto-confirm wait now goes up to 1410 minutes, so every value the field offers can be saved.

9. **How long payment logs are kept.** The weekly cleanup deletes payment transaction log rows (each charge, refund and gateway reply) after 365 days. The page allows 90 days or more, with a warning. *Kept:* 365 days. *Alternative:* keep them longer. *Recommendation:* ask your accountant how long finance and tax records must be kept. Accounting records are usually kept for several years, so lean towards a longer period (for example 5 years) if the Pi's disk allows. (Q117, Q111)

   **Status:** Done. The default is now 1825 days (5 years), as the recommendation suggested; the lowest allowed is still 90.

10. **Login lockout for customers.** Production locks an account after **3** wrong passwords for **1 hour**. The `.env` lines saying 5 tries / 30 minutes are ignored in production. *Kept:* 3 tries / 1 hour. *Alternative:* a softer setting such as 5 tries / 30 minutes. *Recommendation:* 5 / 30 minutes. It cuts locked-out customers, and it can be changed on the page with no restart. (Q77)

    **Status:** Done. Production now locks after 5 wrong passwords, for 30 minutes. Dev, staging and test are unchanged.

11. **Minimum password length.** Every real check uses one value: the Pi's `PASSWORD_MIN_LENGTH`, or 8 if it is not set. The production config said 10 but nothing read it. *Kept:* whatever the Pi has today (pre-deploy check 3). *Alternative:* set 10 on the page. *Recommendation:* keep 8 for customers. Longer minimums mostly add friction for a water-delivery account. (Q97, Q76)

    **Status:** Kept as is. Every check uses 8, or the Pi's value if it has one. The unused 10 in the production config had already been removed (pre-deploy check 3).

12. **Tax Committee waits: one number or two?** Before a fiscal receipt goes to Click, marking codes must be on record as used. At payment time the on/off switch and the wait still come from `.env` (on, 120 s). The same-named fields on the Marking codes page drive only the background pool task. A separate 45 s wait applies when codes are marked used at checkout. *Kept:* the split exactly as today. *Alternative:* make the Marking codes page the only source for both (after pre-deploy check 10). *Recommendation:* keep the split for this deploy and unify it later as its own small change. A wrong delay here changes when receipts go out. (Q43, Q42; Q39 replaced)

    **Status:** Kept as is. The split stays for this deploy. Unifying it is a later, separate change.

13. **The "rate your delivery" message never sends.** A coding error means the request fails silently, so customers have never received it. *Kept:* no fix. *Alternative:* fix it so the message goes out 60 minutes after delivery, or remove the task. *Recommendation:* remove it, unless you want delivery ratings. If you do, fix it as a separate feature with its own message wording. (Q44)

    **Status:** Done. The task and its call were removed. A message queued at the moment of the deploy would be dropped with one "unregistered task" log line. It was never sent either way.

14. **"Your AquaCoins expire soon" repeats every day.** The task messages every customer with coins expiring within the window *every day* until they expire (up to 7 notices with a 7-day window). The "days left" it quotes is the window, not the real number. It reaches customers only if a matching message template exists. *Kept:* unchanged. *Alternative:* one notice per batch of coins, quoting the real days left. *Recommendation:* one notice with the real days. (Q68)

    **Status:** Done. One notice per batch of coins (one customer's coins that expire on the same day), quoting the coins of that batch still unspent and the real days left; a batch already spent in full gets no notice (2b, question 4). As before, it goes out only if the "points_expiring_soon" message template exists.

15. **Loyalty guide shows 0 bonus when no program is set.** If no loyalty program is active (or its referral/birthday field is empty), the public guide says 0 AquaCoins, but the customer is actually paid 50 (referral) / 25 (birthday). *Kept:* 0. *Alternative:* show 50 / 25. *Recommendation:* show 50 / 25, what is really paid. This only matters if the default program is ever switched off. (Q69; Q54, Q62 replaced)

    **Status:** Done. With no program, or an empty field, the guide and `loyalty.json` show 50 / 25 (25 for the referred friend). These are the amounts actually paid, worked out by the same rule the grants use.

16. **Driver cap on admin reassign.** Drivers may take any number of deliveries themselves, but an admin reassign is refused once the driver holds 3 (or that driver's own limit). *Kept:* the cap applies only to admin reassign. *Alternative:* remove it, the same as for self-claim. *Recommendation:* remove it so both paths follow one rule. Keep it only if you want admins stopped from overloading a driver. (Q72)

    **Status:** Done. The cap is gone. Nothing else used the per-driver limit, so three more things were removed: the "Default delivery limit for a new driver" setting, the driver form's limit field and the assign dialog's "count/limit". The database column stays, unused.

17. **Basket limit for staff payment menus.** The staff-bot basket limit (`BASKET_ITEMS_MAX`, 50) is its own value, separate from the order limit (10). *Kept:* separate. *Alternative:* merge it into the order limit. *Recommendation:* keep it separate, but add a rule that it can never be set below the order limit, so a basket the order would accept is never refused. (Q75)

    **Status:** Done. Kept separate. The basket limit can never be set below the order limit (pre-deploy check 13).

18. **Strict bottle-session check.** `BOTTLE_SESSION_ENFORCEMENT_STRICT` is off everywhere and has only ever warned. It was meant to be switched on "in PR 2". *Kept:* off, on the page with a warning. *Alternative:* switch it on, or delete the flag and make warn-only permanent. *Recommendation:* keep it off now. If strict checking is not planned soon, delete the flag. (Q73)

    **Status:** Kept as is. Off, on the page with its warning. If strict checking is not planned, delete the flag later.

19. **Old sign-ins still listed: set it on the page.** Sign-in records live at least 30 days, while a production login lasts 7 days, so "Your sessions" lists logins up to 30 days old that can no longer be used. This is now the setting "Keep a sign-in's session at least" (`SESSION_RECORD_MIN_LIFETIME_DAYS`, Settings > Security > Sessions), default 30, lowest 7. No code change is needed. A record still lives until its own login expires, so a lower value never cuts a live login short. *Kept:* 30 days. *Recommendation:* set 7 on the page after deploy, the production login lifetime. Also confirm the 7-day floor: it protects older records that have no recorded login end. (Q96, Q86; system batch question 2)

    **Status:** Done. The default is now 7, so nothing needs setting on the page after the deploy. The 7-day floor stays, and a record still lives until its own login ends.

20. **Bot fallback language.** When a text has no translation in the customer's language, both bots show English. *Kept:* English. *Alternative:* Uzbek. *Recommendation:* keep English. Every text has an English version, while an Uzbek fallback would show nothing when the missing translation *is* the Uzbek one. Fix missing translations instead. (Q100)

    **Status:** Kept as is. English.

21. **Company tax number (TIN) on the page.** It is editable, with a 9-digit check and a warning, and only full admins can save. A wrong value makes every Click receipt and every Tax Committee check fail. *Kept:* editable. *Alternative:* remove it from the page (`.env` only). *Recommendation:* keep it editable. It is not secret, saving is admin-only, and an Undo is available. (Q7)

    **Status:** Kept as is. Editable, by admins only.

22. **Values an outside system fixes are editable.** The SMS sender name `ESKIZ_FROM` (it must be the name Eskiz approved), the customer bot link `COMPANY_TELEGRAM_BOT_URL` and `STAFF_BOT_USERNAME` are on the page with warnings. A wrong value breaks every SMS code, or sends customers or staff invites to another bot. Similar values (the SMS templates, the `/start` link prefixes) are kept off the page. *Kept:* editable, admin only, with warnings. *Alternative:* `.env` only. *Recommendation:* keep them editable, for the same reason as the tax number (Decision 21): they change only when you change provider or bot, and Reset undoes a mistake. (2026-12-14 completeness review)

    **Status:** Kept as is. Editable, by admins only, with warnings.

23. **Marking long-silent customers inactive.** Accounts with no sign-in for 365 days are set inactive by a weekly job, and the number is now editable with a warning. *Kept:* 365 days. *Alternative:* a different period, or stop doing it. *Recommendation:* confirm 365 if the rule is still wanted. (Q87)

    **Status:** Kept as is. 365 days.

### Smaller business choices

24. **Product-review settings for a route that crashes.** `REVIEW_AUTO_APPROVE_THRESHOLD` (publish without moderation after 3 approved reviews) and `REVIEW_MAX_PHOTOS` (5) are now on Settings > Engagement > Product reviews. But no bot, website or admin screen posts reviews, and `POST /api/v1/products/<id>/reviews` already saves the review and then answers 500 (the serializer reads `pros`/`cons`, which reviews do not have; this was so before the Settings work). *Kept:* both settings, route unchanged. *Alternative:* (a) fix the serializer and keep the settings, or (b) take both settings off the page and record them as "no client posts reviews". *Recommendation:* (b), unless you plan product reviews soon. If (b), the words "product reviews" also come out of the Engagement group description. (engagement batch F1)

    **Status:** Done (b). Both settings and the Product reviews section are off the page, and the review code uses its old fixed values again (3 and 5). "Product reviews" is out of the Engagement description. The review route still answers 500, as before.

25. **Payment "timeout" no longer cancels anything.** Customers may pay until delivery, so `PAYMENT_TIMEOUT_MINUTES` (60) only stamps an expiry time shown on the admin payment page, while the "reconcile after 10 minutes < timeout" rule is still enforced. Separately, the website's "waiting for payment" page gives up after 2 minutes, unrelated to this value. *Kept:* both as they are. *Alternative:* remove the timeout setting and its rule, and link the waiting page to it. *Recommendation:* remove the setting (it promises something it no longer does) and leave the waiting page as it is. (Q37, Q116)

    **Status:** Done. The setting and its rule are removed. The reconcile delay now saves on its own (1 to 1440 minutes). Payment links no longer stamp an expiry, and the admin payment API no longer shows one. The waiting page and the database column are unchanged.

26. **Click server wait time.** A code comment says 10 s, but 30 s is what really runs. *Kept:* 30 s. *Alternative:* 10 s. *Recommendation:* keep 30 s. The Pi's connection is better served by patience than by failed calls. (Q38)

    **Status:** Kept as is (30 s). The code comment no longer says 10 s; it names the setting.

27. **Prices in cached product lists.** The featured and popular product lists are cached for 10 and 30 minutes. A scheduled price change already clears them at once, but other product edits (such as a discount price) can appear there up to 30 minutes late, against your "public prices always live" rule. *Kept:* current cache times. *Alternative:* clear these lists whenever a product is saved, or turn the cache off. *Recommendation:* clear them on product save. (Q110)

    **Status:** Done. Both cached lists are cleared at once by every admin product write (form save, delete, bulk actions, stock edit, inventory adjust) and by the scheduled price switch. Two cases still wait for the cache to expire: stock moved by orders or marking codes (stock, not price), and product names edited on the Translations page.

28. **Sales agents' working week.** `WORKING_WEEKDAYS` ("Sales agents' working days", Settings > Sales and staff) is now a setting; the default is all 7 days, as before. Two questions: (a) the page shows the days as numbers 0-6 (0 = Monday), because settings choices have no labels yet. Weekday names in uz/ru/en need labelled choices in the settings API and page. (b) A holiday already saved on a weekday you remove blocks saving that month's holidays until it is unticked (the warning says so). *Kept:* numbers; the holiday rule unchanged. *Alternatives:* (a) add weekday names; (b) let the holidays save keep an already-saved holiday on a non-working day and refuse only new ones (a business-rule change). *Recommendation:* do both only if you plan to change the week; with 7 working days neither case arises. (engagement batch F5, F2)

    **Status:** Kept as is. Numbers 0-6; the holiday rule is unchanged.

29. **One "Dashboard period" for the dashboard and the analytics defaults.** `ADMIN_DASHBOARD_DEFAULT_DAYS` (30) now also sets the range the payment, review, route and loyalty analytics and "Generate report" use when no dates are sent. Its label is now "Dashboard period". The Analytics page itself still opens on its own fixed 30 days. *Kept:* one value; the Analytics page fixed. *Alternatives:* (a) a separate analytics default setting; (b) make the Analytics page open on the saved period (its period picker offers fixed choices only, so other values need a custom range). *Recommendation:* keep one value and leave the Analytics page as it is. (system batch questions 1 and F1)

    **Status:** Kept as is. One value, and the Analytics page as it is.

30. **Where the friend-referral share lives.** The referred friend gets half of the referrer's bonus, now the Settings value `LOYALTY_REFEREE_BONUS_PERCENT` (50, same result as before). *Kept:* a Settings value. *Alternative:* a field on the Loyalty programs page (a database change). *Recommendation:* keep the Settings value. (Q63; Q55 duplicate)

    **Status:** Kept as is. A Settings value.

31. **Bot says "Last 12 months" whatever the window.** The tier window (365 days) is editable, and the website and the downgrade message follow it, but the customer bot's loyalty screen label is fixed text. *Kept:* fixed label, with a warning on the setting. *Alternative:* the label follows the saved window. *Recommendation:* make it follow, but only worth doing if you plan to change the window. (Q71; Q56, Q64 duplicates)

    **Status:** Done. The server publishes the window. The bot's label and the downgrade message use the same wording rows: "Last 12 months" for 365 days, otherwise "Last N days". The new rows must be seeded before the restart (runbook §4). See 2b, question 2.

32. **Reorder reminder gaps over 30 days.** The page refuses more than 30 days (the anti-duplicate guard lives 31 days), but a bigger value already in `.env` is still obeyed. *Kept:* as is. *Alternative:* the daily run also caps it. *Recommendation:* no code change. Just make sure the Pi's values are 30 or less (pre-deploy check 9). (Q70)

    **Status:** Kept as is. No code change (pre-deploy check 9).

33. **"Your usual" suggestion counts.** Three settings now drive the quick-reorder suggestions: how many days of history they read (`REORDER_SUGGESTION_HISTORY_DAYS`, 90, which the customer bot's "Your usual" button now follows), how many are listed (`REORDER_SUGGESTION_DEFAULT_COUNT`, 5) and the most a caller may ask for (`REORDER_SUGGESTION_MAX_COUNT`, 10). The bot always asks for 1, so the two counts change nothing anyone sees today. *Kept:* all three. *Alternative:* drop the two counts and keep only the history days. *Recommendation:* drop the two counts (nothing uses them; add them back with a website or partner app). (delivery/orders/web batch F2)

    **Status:** Done. The two count settings are gone. The counts are fixed code values again: 5 listed, at most 10. The history setting stays.

### Website, AI-assistant and search wording

34. **`/llms.txt` (the AI-assistant summary page).** It has the support email and Wikidata id written into it, and it links Google/Yandex map *searches* instead of your business listings. Every other page reads these from settings. *Kept:* llms.txt unchanged, so editing those settings does not change it. *Alternative:* llms.txt follows the settings and uses the listing links once they are filled in. *Recommendation:* follow the settings. First make sure the Pi has `MAIL_SUPPORT_EMAIL=support@aqua-element.uz` and `COMPANY_WIKIDATA_ID=Q139719296`, because dev has a placeholder email. (Q19, Q5; Q4, Q13, Q15 duplicates)

    **Status:** Done. `/llms.txt` reads the support email and the Wikidata id from the settings, and leaves the Wikidata line out when the id is empty. Once the Google and Yandex business-listing URLs are filled in, it links them; until then it keeps the map searches. See pre-deploy check 5.

35. **Brand links in the data feeds.** Web pages list every brand profile link, while `products.json` / `loyalty.json` list only Wikidata, Google, Yandex and Wikipedia. *Kept:* different lists. *Alternative:* the feeds publish the full list. *Recommendation:* publish the full list. (Q14; Q11 duplicate)

    **Status:** Done. One brand-link list feeds the web pages, `products.json`, `loyalty.json` and the contact page.

36. **Kept off the page on purpose. Confirm, or ask for any of them:**
    - the public delivery statement and coverage wording (reviewed copy). If you want it editable, it belongs on the Translations page with a wording check.
    - which channels may place orders themselves and get the tier discount (web and Telegram; your rule).
    - the Lapsed-customers report windows (30 days / 72 h), which are tied to page wording.
    - the 500-bottles-per-session typo guard.

    *Recommendation:* keep all four off. (Q17, Q33, Q59, Q74)

    **Status:** Kept as is. All four stay off.

37. **Website page sizes in two places.** The browser-driven lists (orders and others) are under System > Website; the server-rendered ones added now (shop 12, blog 9, account page 5 recent orders / 3 active subscriptions) are under Company > Website lists. *Kept:* two sections. *Alternative:* move the four Company keys into System > Website (kept out of the data sent to the browser). *Recommendation:* move them, so admins find every website list size in one place. Cosmetic. (delivery/orders/web batch F3)

    **Status:** Done. The four list sizes moved to System > Website and are still not sent to the browser.

38. **Map centre vs delivery-range centre.** The new map-centre setting only moves where maps open. The delivery range is still measured from the fixed Tashkent centre. *Kept:* fixed. *Recommendation:* keep it fixed. (Q48)

    **Status:** Kept as is. Fixed. Since 2026-12-14 there is no delivery range (pre-deploy check 1): the fixed centre is only where the distance stored on each delivery is measured from.

39. **Company address written twice.** The one-line email-footer address and the structured address parts are separate settings. *Kept:* separate. *Alternative:* build the email line from the parts. *Recommendation:* build it from the parts (one place to edit). This is cosmetic. (Q8)

    **Status:** Done. The one-line address setting is removed. The email footer is built from the address parts (street, city, postal code, country). With today's defaults it reads "Tashkent, Uzbekistan", as before. See pre-deploy check 11 and runbook §1b.

### Technical tidy-ups (recommend: accept all)

40. **Small alignments, low impact:**
    - (a) Driver navigation links use yandex.ru, yandex.com and yandex.uz in different places. *Recommendation:* use yandex.uz everywhere. (Q50)
    - (b) Admin product photos are limited to 5 MB, while the server accepts 10 MB. *Recommendation:* raise it to 10 MB. (Q120, Q109)
    - (c) Server health warning levels (80% / 90%) differ from the monitoring alerts (disk 85%, memory 90%). *Recommendation:* align them to 85 / 90. (Q118, Q113)
    - (d) Emails fall back to English for unsupported languages, while everything else falls back to Uzbek. *Recommendation:* follow the default language (Uzbek). (Q107; Q99 duplicate)
    - (e) Bot log level is a separate setting from the server's. *Recommendation:* keep it separate. (Q115, Q108, Q119)
    - (f) The two bots count "retries" differently (4 calls vs 3). *Recommendation:* both mean "retries after the first try". (Q98)
    - (g) The customer bot's token-refresh lock is 10 s, while the staff bot uses 30 s (10 s caused double refreshes there). *Recommendation:* use 30 s in both. (Q101)
    - (h) The staff bot sends 100% of performance traces to Sentry, while the customer bot sends 5% / 1%. *Recommendation:* lower the staff bot to match, which saves Pi resources and Sentry quota. (Q102)
    - (i) The staff-invite API still lets a caller choose the link lifetime (the admin UI never does). *Recommendation:* use the Settings value only. (Q95)

    **Status:** Partly. Seven items done, one kept, one partly:
    - (a) Done: yandex.uz everywhere.
    - (b) Done: the photo picker uses the server's own upload limit (10 MB in production). The separate 5 MB setting is removed.
    - (c) Done: warning at 85%, critical at 90%.
    - (d) Partly: in emails, an unsupported language code now falls back to the default language (Uzbek). A customer with no stored language still gets English, because every channel, Telegram included, treats "no language" as English. Changing that is 2b, question 3.
    - (e) Kept as is: separate.
    - (f) Done: both bots count retries after the first try (pre-deploy check 14). The staff bot's own Telegram retry setting was renamed to match: `STAFF_BOT_TELEGRAM_MAX_RETRIES`, default 1, which is still 2 tries.
    - (g) Done: one 30 s lock for both bots.
    - (h) Done: 5% of traces and 1% of profiles.
    - (i) Done: the API ignores any link lifetime sent in the request and always uses the setting.

41. **Approve deleting unused code (nothing live changes):**
    - the old `order_validators.py` and its tests, whose limits contradict the live rules
    - the never-charged zone fee table (0 / 3000 / 5000) on `/delivery/zones`
    - the unused `/orders/delivery-slots` endpoint and its fixed "20 per slot" (it disagrees with each slot's own limit, default 50)
    - the unenforced min/max/fee figures in the payment-method list
    - the unused stricter password checks
    - the never-queued tasks `process_payment_webhook` and `send_emergency_notification`
    - the dormant analytics-cleanup and churn-prediction tasks
    - the per-file-type size map that sits above the real upload limit
    - `LoyaltyService.get_action_points` and `ReviewService.update_review` (with its 24-hour edit window): no production caller, only unit tests (engagement batch F7)
    - the never-read `ProductService.default_per_page` / `cache_ttl`, and the unused `BulkActionRequestSchema` / `AssignDeliveryRequest` serializers

    Also fix the failed-receipt retry time shown to admins (it shows 5 min, while the real retry is 60 s). *Recommendation:* approve all. (Q31, Q45, Q52, Q40, Q85, Q93, Q112, Q94, Q41; Q80 duplicate)

    **Status:** Done. Every item is deleted, and grep finds no reader left. Also deleted: `PaymentLinkSchema` and `Payment.is_expired()`, unused once Decision 25 removed the link expiry. The failed-receipt retry time now shows the real 60 s, and it is cleared once the last retry has failed. One small gap remains: a failed manual retry through the admin API still shows a 60 s retry that never comes. It is display only, and no admin screen shows it.

## 2b) Follow-up questions from the build (2026-12-14)

These came up while the decisions were built. Nothing changes until you answer; each has a recommendation.

1. **Paused subscriptions and lower order limits (Decision 7).** Only *active* subscriptions block lowering the order limits, as decided. A *paused* subscription above the new limit saves fine, and then fails every day after it is resumed. *Recommendation:* also count paused subscriptions; the refusal message stays the same.

   **Status:** Done (owner approved the recommendation). Paused subscriptions now block a lowered limit the same way active ones do; cancelled and expired ones never do. The refusal now begins "Active or paused subscriptions hold …", and the two settings' help text (English, Uzbek, Russian) says "active or paused". Re-run `scripts/seed_ui_settings_translations.py` on deploy so the Uzbek and Russian help text updates.
2. **Tier window in months (Decision 31).** Only 365 days reads as "Last 12 months"; 90 or 180 days read "Last 90 days" / "Last 180 days". *Recommendation:* keep it. It only matters if you change the window, and then it is a one-line change that the bot and the downgrade message both follow.
3. **Customers with no stored language (Decision 40d).** They still get English in email, Telegram and in-app messages, because every channel treats "no language" as English. *Recommendation:* leave it. Changing it affects every channel, so it should be its own decision, taken only if such customers turn out to be common.
4. **"AquaCoins expire soon" counts coins already spent (an old issue).** The notice adds up each batch's original coins, not what is left, so spent coins are still announced as expiring. Also, on the first run after deploy, a customer with several batches inside the window gets one notice per batch at once. *Recommendation:* count only the coins still left and skip batches with none; accept the one-time first-run burst.

   **Status:** Done (owner approved the recommendation). The notice counts only the coins of each batch still unspent (as the balance and the expiry sweep count them), a batch spent in full gets no notice, and each batch is still told once. The one-time first-run burst is accepted.
5. **Staff bot makes 4 tries instead of 3 (Decision 40f, pre-deploy check 14).** A slow call can now take about 4 × 30 s instead of 3 × 30 s. *Recommendation:* accept it. The alternative, `BUSINESS_API_MAX_RETRIES=2`, takes a retry away from the customer bot.
6. **Admin list pages and the general limit (Decision 4).** The admin WebSocket is never served, so every open admin tab reloads its list page every 30 s, all the time. That is about 120 requests an hour per tab, counted per route. It stays under 1000/hour until roughly 8 admins in one office keep the same list open. *Recommendation:* leave the roughly 17 list routes counted for now; exempt them only if the office grows that large.

---

## 3) Resolved / duplicate log

Resolved by the code (27):
- Q9 MAIL_DEFAULT_SENDER merged into BREVO_SENDER_EMAIL; it mattered only if that is blank (pre-deploy check 7).
- Q10 COMPANY_WEBSITE / ADMIN_UI_BASE_URL excluded as domain infrastructure (docs/settings_exclusions.md).
- Q12 Logo URL behaviour kept; the old SVG still exists. Optional clear (pre-deploy check 11).
- Q23 Dead `OrderValidator.validate_order_data` deleted from validators.py.
- Q25 CASH_EDIT_WINDOW_HOURS registered once (payments), min 1.
- Q26 SUBSCRIPTION_BILLING_DAY / TRIAL_DAYS / FAILED_PAYMENT_MAX_ATTEMPTS deleted; no reader is left.
- Q27 CHECKOUT_WINDOWS: times editable, no new names. The legacy third copy is folded into Decision 41.
- Q28 Horizon and lead-day changes affect only new bookings; a warning is on the setting.
- Q30 Rule "subscription products ≤ order products" built (`_subscription_fits_an_order`). Its follow-up is Decision 7.
- Q46 ROUTE_EXACT_SOLVER_MAX_STOPS stays `.env`-only and excluded until benchmarked.
- Q47 Dead 12 h fallback removed; 48 h (what always ran) stays.
- Q49 Delivery polygon editable with a warning; the current polygon is the default.
- Q53 LOYALTY_POINTS_RATIO deleted; it affects only no-program fallbacks (pre-deploy check 8).
- Q57 Reorder gap/snooze ≥31 and per-episode outside 1–2 refused on save.
- Q58 Address-form ladder ordering rules enforced on save; current values pass.
- Q60 Reminder/nudge on-off switches: Settings writes already need a full admin (`super_admin_required`).
- Q61 ADMIN_UI_BASE_URL excluded as domain infrastructure (same as Q10).
- Q66 ADDRESS_REMINDER_MODE added, default on (today's behaviour).
- Q67 Nudge touches limited to the two the bot can show; a third would be a new feature.
- Q78 JWT lifetimes come from the config classes; dead example lines removed (Pi lines: pre-deploy check 11).
- Q79 REFRESH_TOKEN_LIFETIME_DAYS deleted; bots cache until the token's own expiry.
- Q81 ALLOWED_EXTENSIONS per environment; the page offers only safe types; the admin picker reads the setting.
- Q84 Rate limits: only counts are settings; windows stay in code.
- Q103 ROUTE_CARD_REPOST_GAP_MESSAGES deleted (Pi line inert; pre-deploy check 11).
- Q105 Staff-bot transport env fallbacks excluded; behaviour kept.
- Q106 Cross-group rules built: sign-up idle limit ≥ reminder ladder end, phone flow ≥ code life.
- Q114 DISPLAY_TIMEZONE and its hard-coded copies recorded and excluded.

Resolved in the 2026-12-14 completeness batch (no Q number):
- The demand-forecast notice to admins said "30 days" and divided by 30 whatever `DEMAND_FORECAST_DAYS` was. It now follows that setting (a bug fix; 30 with no rows, so the text is unchanged).
- The customer bot's flood-limit switches (`TELEGRAM_RATE_LIMIT_ENABLED`, `TELEGRAM_RATE_LIMIT_FAIL_MODE`) were taken off the page and stay in `.env`, like the backend's `RATELIMIT_ENABLED`.
- The Loyalty programs "Create Program" form now starts from the program's own column defaults (served by the API) instead of a third copy of the numbers.
- New settings, each with today's value as default: first auto-assign delay (`AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS`, 300 s, must stay below the pool sweep's wait), forecast history (`FORECAST_HISTORY_DAYS`, 90), slow-query log threshold (`SLOW_QUERY_THRESHOLD_SECONDS`, 1 s), sign-in record lifetime (`SESSION_RECORD_MIN_LIFETIME_DAYS`, 30; now 7 by Decision 19), sales agents' working days (`WORKING_WEEKDAYS`), the review settings (since taken off the page, Decision 24), the "Your usual" settings (the two counts since taken off, Decision 33) and four website list sizes (since moved to System > Website, Decision 37).
- Unused code deleted: the engagement-points table in `get_action_points`, the business-hours helpers, and `QueryProfiler`.
- Kept as fixed numbers until you decided: the emergency order's 30 s auto-assign delay (Decision 6) and the "20 per slot" rule on the unused `/orders/delivery-slots` (Decision 41). Both were deleted with their features on 2026-12-14 (`docs/settings_exclusions.md` §3).

Duplicates (30):
- Q4 → Q19 (llms.txt; the review pass reversed the plan and kept llms.txt literal)
- Q11 → Q14
- Q13 → Q5
- Q15 → Q19
- Q16 → Q6
- Q20 → Q34 (emergency fee)
- Q21 → Q34 (emergency promise)
- Q24 → Q34 ("2-hour rule")
- Q29 → Q51
- Q32 → Q35
- Q39 → Q43 (payment time still reads `.env`, so the row check is only needed if you unify)
- Q54 → Q69
- Q55 → Q63
- Q56 → Q71
- Q62 → Q69 (plan to show 50/25 reversed; 0 kept)
- Q64 → Q71
- Q65 → Q53
- Q76 → Q97
- Q80 → Q94
- Q82 → Q92
- Q86 → Q96
- Q88 → Q78
- Q89 → Q79
- Q99 → Q107
- Q104 → Q66
- Q108 → Q115
- Q109 → Q120
- Q111 → Q117
- Q113 → Q118
- Q119 → Q115
