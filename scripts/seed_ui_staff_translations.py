"""Seed the admin-UI `staff` i18next namespace (category='ui_staff').

The admin UI serves the `staff` namespace from category 'ui_staff', its rows
stored as `ui_staff.<key>` and served under the bare key (see AdminUiTranslationService). These are the
keys added for the cash-reconciliation session-detail modal. English values here
MUST match the inline t(key, 'fallback') strings in
admin_ui/src/pages/DeliveryReports.js exactly.

`scope` / `attribution` belong to the Phase-2c place-group work but live here,
not in scripts/seed_place_group_ui_translations.py: DeliveryReports.js reads
them through the `staff:` namespace (`t('staff:scope', …)`), which is served
from category 'ui_staff'. Seeding them as dotted `ui.*` rows would leave both
column headers permanently English.

`sales_agent` (the Phase-1 sales-agent role label) belongs here for the same
reason: StaffManagement.js reads every role as `t('staff:' + role)`.

Run inside the business_app container (scripts/ is not mounted, so pipe it in):
    docker compose exec -T business_app python - < scripts/seed_ui_staff_translations.py
"""

from business_app import create_app
from business_app.services.admin_ui_translation_service import AdminUiTranslationService

UI_STAFF_NAMESPACE = "staff"
UI_STAFF_CATEGORY = AdminUiTranslationService.category_for(UI_STAFF_NAMESPACE)

UI_STAFF_TRANSLATIONS = {
    "en": {
        "customer_phone": "Phone",
        "allocated": "Allocated",
        "result": "Result",
        "fully_paid": "✓ Fully paid",
        "partially_paid": "◐ Partially paid",
        "reversed": "Reversed",
        # Phase 2c: place/cluster money attribution in the session-detail modal.
        "scope": "Scope",
        "attribution": "Paid by → settles",
        # Phase-1 sales-agent role: StaffManagement renders every staff role as
        # `t('staff:' + role)` with NO inline default, so without this row the
        # roles column and the invite-role Select show the literal
        # "staff:sales_agent".
        "sales_agent": "Sales agent",
        # Cash reconciliation: gross collected vs what the driver must hand in (expected_cash_on_hand).
        "cash_gross_collected": "Collected (gross)",
        "cash_to_hand_in": "To hand in",
        # Driver cash expenses on the cash-reconciliation screens (DeliveryReports, StaffManagement).
        "driver_expenses_column": "Expenses",
        "driver_expenses_waiting": "Waiting for approval",
        "driver_expenses_section": "Expenses on this trip",
        "driver_expenses_none": "No expenses on this trip",
        "driver_expenses_block_pending": "Decide the driver's waiting expenses first",
        # B21 (decision batch 2026-12-02): the staff pages' own words (Operators, DeliveryPersons, StaffManagement,
        # DeliveryReports, AssignDeliveryModal). They used to read another page's row through the `common` union;
        # English = the call-site fallback, or the text the page showed when the call has none.
        "actions": "Actions",
        "active": "Active",
        "approve": "Approve",
        "assign": "Assign",
        "copy_link": "Copy link",
        "customer": "Customer",
        "details": "Details",
        "email": "Email",
        "first_name": "First Name",
        "force_close": "Force Close",
        "inactive": "Inactive",
        "invite": "Invite",
        "invite_link": "Invite link",
        "joined": "Joined",
        "last_name": "Last Name",
        "link_copied": "Link copied",
        "name": "Name",
        "notes": "Notes",
        "order_number": "Order",
        "overdue": "Overdue",
        "phone": "Phone",
        "reason": "Reason",
        "reject": "Reject",
        "resolve": "Resolve",
        "resolve_session": "Resolve session",
        "search_customer": "Select user with COD debt",
        "search_placeholder": "Search...",
        "share_invite_description": "Share this link with the new staff member so they can join.",
        "status": "Status",
        "total": "Total",
        "total_orders": "Total orders",
        "type": "Type",
        # OfficeReasonModal.js: the reason box of the office's actions, on the Van stock and Bottle tracking pages.
        "office_reason_short": "Write at least 3 characters",
        "office_reason_back": "Back",
        # The Deactivate warning on the driver, operator, sales agent and Users pages (HoldingsWarning.js,
        # confirmDeactivate.js), one `holding_<code>` per BLOCK_CODES of staff_departure/holdings.py, and the
        # LAST_ADMIN refusal (staffRefusals.js).
        "deactivate_title": "Deactivate {{name}}?",
        "deactivate": "Deactivate",
        "deactivate_body": "They lose staff access now. Anything listed below stays in their name until the office settles it.",
        "holdings_title": "Still in their name",
        "holdings_unavailable": "Could not check what they still hold",
        "holding_stops_in_progress": "Stops under way: {{n}}",
        "holding_claims_pending": "Expense claims to decide: {{n}}",
        "holding_cash_in_hand": "Cash not settled: {{amount}}",
        "holding_cash_unchecked": "Cash hand-ins to check: {{n}}",
        "holding_bottle_transfer_open": "Unfinished bottle transfers: {{n}}",
        "holding_trip_open": "Open bottle trips: {{n}}",
        "holding_stock_transfer_pending": "Unfinished van-stock transfers: {{n}}",
        "holding_van_stock_held": "Goods are still on a van they answer for",
        "holding_recount_pending": "Van recounts to do: {{n}}",
        "holding_stock_case_open": "Open stock cases: {{n}}",
        "holding_customer_type_linked": "The account is linked to other customer accounts",
        "cash_nothing_to_hand_in": "Cash session still open, nothing left to hand in",
        "cash_handed_in_over": "Handed in {{amount}} more than owed",
        "error_last_admin": "This is the only active admin. Make someone else an admin first.",
        # The refusals that send the admin to Return to staff or Remove from staff, and one `return_refusal_<reason>` per
        # reason of STAFF_RETURN_REFUSED (staffRefusals.js).
        "error_staff_former": "{{name}} is former staff. Use Return to staff on the Former staff tab.",
        "error_role_needs_removal": "A role cannot be taken away here ({{roles}}). Use Remove from staff.",
        "return_refusal_admin_only": "Only an admin can do this for this person.",
        "return_refusal_self": "You cannot do this for yourself.",
        "return_refusal_not_former_staff": "This person is not former staff. Refresh the page.",
        "return_refusal_account_banned": "The account is banned. Unban it on the Users page first.",
        "return_refusal_pay_month_approved": "They cannot be a sales agent again: pay is already approved for {{months}}.",
        # What a role save answered (the Roles tab of StaffManagement.js, the operator form) and the role names it
        # lists. The names are read as `t('staff:' + role)` with no fallback, like `sales_agent`.
        "roles_updated": "Roles updated",
        "roles_partly_updated": "Saved, but these roles stay: {{roles}}. They cannot be taken away here.",
        "roles_not_changed": "Nothing changed",
        "select_role": "Choose at least one role",
        "delivery_driver": "Driver",
        "operator": "Operator",
        # BottleTracking.js: the tag over the trips and transfers when a link (`?driver=`) opened one driver's.
        "only_this_driver": "Only this driver",
        # Remove from staff: StaffDepartureDialog.js, RemoveFromStaffButton.js, departureLinks.js and staffRefusals.js. One
        # `settle_<code>` and `note_<code>` per code of staff_departure/holdings.py (`pay_owed` has two, by the sign of
        # its amount) and one `remove_refusal_<code>` per REMOVAL_REFUSALS of staff_departure/service.py.
        "remove_from_staff": "Remove from staff",
        "remove_title": "Remove {{name}} from staff",
        "role_manager": "Manager",
        "role_admin": "Admin",
        "remove_blocks_title": "Settle these first",
        "remove_settles_title": "Happens automatically",
        "remove_notes_title": "Also open, does not block",
        "remove_refresh": "Refresh",
        "remove_load_failed": "Could not load what they hold",
        "link_dispatch": "Open dispatch",
        "link_expenses": "Open expenses",
        "link_cash": "Open cash",
        "link_bottles": "Open bottles",
        "link_van_stock": "Open van stock",
        "link_account": "Open the account",
        "settle_stops_assigned": "Stops not picked up, back to the pool: {{n}}",
        "settle_tryout_tasks": "Try-out tasks, opened to all drivers: {{n}}",
        "settle_co_trip": "They leave a colleague's trip",
        "settle_cash_session_empty": "The empty cash session is closed",
        "settle_open_visit": "The open shop visit is ended",
        "settle_outlets": "Shops to hand over: {{n}}",
        "settle_employment": "Sales pay ends on the last working day",
        "settle_profiles": "Work profiles are switched off and kept",
        "note_pay_owed_to_them": "Pay we owe them: {{amount}}",
        "note_pay_owed_by_them": "They owe us: {{amount}}",
        "note_penalties_undecided": "Penalties to decide: {{n}}",
        "note_agent_orders_waiting": "Orders waiting for approval: {{n}}",
        "note_stock_answers_waiting": "Van counts and loads waiting for their answer: {{n}}",
        "after_individual": "Afterwards: an ordinary customer (individual).",
        "after_entity": "Afterwards: an ordinary customer (company).",
        "after_keeps": "Their logins end now. Orders, AquaCoins and history stay.",
        "after_legal_data": "This account has company details ({{details}}). The next edit of an individual customer clears them. A copy stays in the removal record.",
        "after_reactivated": "The account is inactive now and becomes active, so they can order.",
        "after_banned": "The account is banned and stays banned.",
        "last_working_day": "Last working day",
        "last_working_day_kept": "Their employment already ended on {{date}}.",
        "last_working_day_future": "Their start date ({{date}}) is cleared, so no day is paid.",
        "outlets_to": "Give their shops to",
        "outlets_to_nobody": "No agent",
        "outlets_to_required": "Choose an agent, or No agent",
        "stop_reminders": "Don't send customer reminders",
        "removed": "{{name}} is no longer staff",
        "removed_shops_left": "Shops left without an agent: {{n}}",
        "removed_shops_link": "Show these shops",
        "remove_refusal_not_staff": "This person is not staff.",
        "remove_refusal_self": "You cannot remove yourself.",
        "remove_refusal_last_admin": "This is the only active admin.",
        "remove_refusal_admin_only": "Only an admin can remove this person.",
        "remove_blocked": "Something new is in their name. The list is updated.",
        "remove_busy": "Their work is changing right now. Nothing was changed. Try again in a moment.",
        "remove_error_day": "This day cannot be used. The month may already be approved. Choose another day.",
        "remove_error_agent": "This agent cannot take the shops. Choose another one.",
        "remove_error_self_pay": "This changes your own pay. Another manager or an admin must do it.",
        # The Former staff tab and Return to staff: FormerStaffTab.js, StaffReturnDialog.js and staffRefusals.js.
        "former_staff": "Former staff",
        "former_search": "Search by name or phone",
        "former_empty": "No former staff",
        "former_roles": "Roles held",
        "former_left": "Left",
        "former_left_by": "by {{name}}",
        "former_open_items": "Still open",
        "former_link_customer": "Customer page",
        "former_link_trips": "Trips",
        "former_link_visits": "Visits",
        "former_link_shops": "Shops without an agent",
        "former_link_pay": "Pay",
        "former": "Former",
        "former_option": "{{name}} (former)",
        "return_to_staff": "Return to staff",
        "return_title": "Return {{name}} to staff",
        "return_pick_roles": "What will they do?",
        "return_role_required": "Choose at least one role",
        "return_body": "Their logins end and they sign in again. Their old shops do not come back by themselves.",
        "return_admin_telegram": "An admin who worked in the staff bot has to connect Telegram again.",
        "return_phone_required": "Add a phone number to the account first.",
        "returned": "{{name}} is staff again",
    },
    "uz": {
        "customer_phone": "Telefon",
        "allocated": "Taqsimlangan",
        "result": "Natija",
        "fully_paid": "✓ To'liq to'langan",
        "partially_paid": "◐ Qisman to'langan",
        "reversed": "Bekor qilingan",
        "scope": "Qamrov",
        "attribution": "To'lovchi → yopiladi",
        "sales_agent": "Savdo agenti",
        "cash_gross_collected": "Yig'ilgan (umumiy)",
        "cash_to_hand_in": "Topshirilishi kerak",
        "driver_expenses_column": "Xarajatlar",  # NATIVE-READ
        "driver_expenses_waiting": "Tasdiq kutilmoqda",  # NATIVE-READ
        "driver_expenses_section": "Ushbu reysdagi xarajatlar",  # NATIVE-READ
        "driver_expenses_none": "Bu reysda xarajatlar yo'q",  # NATIVE-READ
        "driver_expenses_block_pending": "Avval haydovchining kutilayotgan xarajatlari bo'yicha qaror qiling",  # NATIVE-READ
        "actions": "Amallar",
        "active": "Faol",
        "approve": "Tasdiqlash",
        "assign": "Biriktirish",
        "copy_link": "Havolani nusxalash",
        "customer": "Mijoz",
        "details": "Tafsilotlar",  # NATIVE-READ
        "email": "Email",
        "first_name": "Ism",  # NATIVE-READ
        "force_close": "Majburan yopish",
        "inactive": "Nofaol",
        "invite": "Taklif",
        "invite_link": "Taklif havolasi",
        "joined": "Qo'shilgan",
        "last_name": "Familiya",  # NATIVE-READ
        "link_copied": "Havola nusxalandi",
        "name": "Ism",  # NATIVE-READ
        "notes": "Izoh",
        "order_number": "Buyurtma",  # NATIVE-READ
        "overdue": "Muddati o'tgan",
        "phone": "Telefon",
        "reason": "Sabab",
        "reject": "Rad etish",
        "resolve": "Hal qilish",
        "resolve_session": "Sessiyani hal qilish",  # NATIVE-READ
        "search_customer": "COD qarzi bor foydalanuvchini tanlang",  # NATIVE-READ
        "search_placeholder": "Qidirish...",  # NATIVE-READ
        "share_invite_description": "Qo'shilishi uchun ushbu havolani yangi xodimga yuboring.",  # NATIVE-READ
        "status": "Holati",
        "total": "Jami",
        "total_orders": "Jami buyurtmalar",  # NATIVE-READ
        "type": "Turi",
        "office_reason_short": "Kamida 3 ta belgi yozing",  # NATIVE-READ
        "office_reason_back": "Orqaga",  # NATIVE-READ
        "deactivate_title": "{{name}} faolsizlantirilsinmi?",  # NATIVE-READ
        "deactivate": "Faolsizlantirish",  # NATIVE-READ
        "deactivate_body": "Xodim sifatidagi kirish hozir yopiladi. Quyidagilar ofis hal qilmaguncha uning nomida qoladi.",  # NATIVE-READ
        "holdings_title": "Hali uning nomida",  # NATIVE-READ
        "holdings_unavailable": "Uning nomida nima borligini tekshirib bo'lmadi",  # NATIVE-READ
        "holding_stops_in_progress": "Yo'ldagi yetkazishlar: {{n}}",  # NATIVE-READ
        "holding_claims_pending": "Qaror kutayotgan xarajatlar: {{n}}",  # NATIVE-READ
        "holding_cash_in_hand": "Hisob-kitob qilinmagan naqd pul: {{amount}}",  # NATIVE-READ
        "holding_cash_unchecked": "Tekshirilmagan naqd topshiruvlar: {{n}}",  # NATIVE-READ
        "holding_bottle_transfer_open": "Yakunlanmagan idish o'tkazmalari: {{n}}",  # NATIVE-READ
        "holding_trip_open": "Ochiq idish reyslari: {{n}}",  # NATIVE-READ
        "holding_stock_transfer_pending": "Yakunlanmagan mashina tovari o'tkazmalari: {{n}}",  # NATIVE-READ
        "holding_van_stock_held": "U javobgar mashinada hali tovar bor",  # NATIVE-READ
        "holding_recount_pending": "Qayta sanash kutilmoqda: {{n}}",  # NATIVE-READ
        "holding_stock_case_open": "Ochiq tovar ishlari: {{n}}",  # NATIVE-READ
        "holding_customer_type_linked": "Akkaunt boshqa mijoz akkauntlariga bog'langan",  # NATIVE-READ
        "cash_nothing_to_hand_in": "Naqd sessiya hali ochiq, topshiriladigan pul qolmagan",  # NATIVE-READ
        "cash_handed_in_over": "Keragidan {{amount}} ko'p topshirilgan",  # NATIVE-READ
        "error_last_admin": "Bu yagona faol admin. Avval boshqa odamni admin qiling.",  # NATIVE-READ
        "error_staff_former": '{{name}} sobiq xodim. "Sobiq xodimlar" bo\'limida "Xodimlikka qaytarish"ni bosing.',  # NATIVE-READ
        "error_role_needs_removal": 'Bu yerda rolni olib tashlab bo\'lmaydi ({{roles}}). "Xodimlikdan chiqarish"ni bosing.',  # NATIVE-READ
        "return_refusal_admin_only": "Bu odam uchun buni faqat admin qila oladi.",  # NATIVE-READ
        "return_refusal_self": "Buni o'zingiz uchun qila olmaysiz.",  # NATIVE-READ
        "return_refusal_not_former_staff": "Bu odam sobiq xodim emas. Sahifani yangilang.",  # NATIVE-READ
        "return_refusal_account_banned": 'Akkaunt bloklangan. Avval "Foydalanuvchilar" sahifasida blokdan chiqaring.',  # NATIVE-READ
        "return_refusal_pay_month_approved": "U qayta savdo agenti bo'la olmaydi: {{months}} uchun ish haqi tasdiqlangan.",  # NATIVE-READ
        "roles_updated": "Rollar yangilandi",  # NATIVE-READ
        "roles_partly_updated": "Saqlandi, lekin bu rollar qoladi: {{roles}}. Ularni bu yerda olib bo'lmaydi.",  # NATIVE-READ
        "roles_not_changed": "Hech narsa o'zgarmadi",  # NATIVE-READ
        "select_role": "Kamida bitta rol tanlang",  # NATIVE-READ
        "delivery_driver": "Haydovchi",  # NATIVE-READ
        "operator": "Operator",  # NATIVE-READ
        "only_this_driver": "Faqat shu haydovchi",  # NATIVE-READ
        "remove_from_staff": "Xodimlikdan chiqarish",  # NATIVE-READ
        "remove_title": "{{name}}ni xodimlikdan chiqarish",  # NATIVE-READ
        "role_manager": "Menejer",  # NATIVE-READ
        "role_admin": "Admin",  # NATIVE-READ
        "remove_blocks_title": "Avval bularni hal qiling",  # NATIVE-READ
        "remove_settles_title": "Avtomatik bajariladi",  # NATIVE-READ
        "remove_notes_title": "Bu ham ochiq, lekin to'sqinlik qilmaydi",  # NATIVE-READ
        "remove_refresh": "Yangilash",  # NATIVE-READ
        "remove_load_failed": "Uning nomidagi narsalarni yuklab bo'lmadi",  # NATIVE-READ
        "link_dispatch": "Dispetcherni ochish",  # NATIVE-READ
        "link_expenses": "Xarajatlarni ochish",  # NATIVE-READ
        "link_cash": "Naqd pulni ochish",  # NATIVE-READ
        "link_bottles": "Idishlarni ochish",  # NATIVE-READ
        "link_van_stock": "Mashina tovarini ochish",  # NATIVE-READ
        "link_account": "Akkauntni ochish",  # NATIVE-READ
        "settle_stops_assigned": "Olinmagan yetkazishlar umumiy ro'yxatga qaytadi: {{n}}",  # NATIVE-READ
        "settle_tryout_tasks": "Sinov topshiriqlari barcha haydovchilarga ochiladi: {{n}}",  # NATIVE-READ
        "settle_co_trip": "U hamkasbining reysidan chiqariladi",  # NATIVE-READ
        "settle_cash_session_empty": "Bo'sh kassa sessiyasi yopiladi",  # NATIVE-READ
        "settle_open_visit": "Ochiq tashrif yakunlanadi",  # NATIVE-READ
        "settle_outlets": "Topshiriladigan savdo nuqtalari: {{n}}",  # NATIVE-READ
        "settle_employment": "Savdo ish haqi oxirgi ish kunida tugaydi",  # NATIVE-READ
        "settle_profiles": "Ish profillari o'chiriladi, lekin saqlanadi",  # NATIVE-READ
        "note_pay_owed_to_them": "Unga to'lanadigan ish haqi: {{amount}}",  # NATIVE-READ
        "note_pay_owed_by_them": "Uning qarzi: {{amount}}",  # NATIVE-READ
        "note_penalties_undecided": "Qaror kutayotgan jarimalar: {{n}}",  # NATIVE-READ
        "note_agent_orders_waiting": "Tasdiq kutayotgan buyurtmalar: {{n}}",  # NATIVE-READ
        "note_stock_answers_waiting": "Uning javobini kutayotgan sanash va yuklashlar: {{n}}",  # NATIVE-READ
        "after_individual": "Keyin: oddiy mijoz (jismoniy shaxs).",  # NATIVE-READ
        "after_entity": "Keyin: oddiy mijoz (tashkilot).",  # NATIVE-READ
        "after_keeps": "Kirishlari hozir yopiladi. Buyurtmalar, AquaCoins va tarix saqlanadi.",  # NATIVE-READ
        "after_legal_data": "Akkauntda tashkilot ma'lumotlari bor ({{details}}). Jismoniy shaxs keyingi safar tahrirlanganda ular o'chadi. Nusxasi chiqarish yozuvida qoladi.",  # NATIVE-READ
        "after_reactivated": "Akkaunt hozir nofaol, buyurtma bera olishi uchun faollashadi.",  # NATIVE-READ
        "after_banned": "Akkaunt bloklangan va bloklanganicha qoladi.",  # NATIVE-READ
        "last_working_day": "Oxirgi ish kuni",  # NATIVE-READ
        "last_working_day_kept": "Uning ishi {{date}} kuni tugagan.",  # NATIVE-READ
        "last_working_day_future": "Ish boshlash sanasi ({{date}}) o'chiriladi, hech bir kun uchun haq to'lanmaydi.",  # NATIVE-READ
        "outlets_to": "Savdo nuqtalarini kimga berish",  # NATIVE-READ
        "outlets_to_nobody": "Agentsiz",  # NATIVE-READ
        "outlets_to_required": 'Agentni yoki "Agentsiz"ni tanlang',  # NATIVE-READ
        "stop_reminders": "Mijoz eslatmalari yuborilmasin",  # NATIVE-READ
        "removed": "{{name}} endi xodim emas",  # NATIVE-READ
        "removed_shops_left": "Agentsiz qolgan savdo nuqtalari: {{n}}",  # NATIVE-READ
        "removed_shops_link": "Savdo nuqtalarini ko'rsatish",  # NATIVE-READ
        "remove_refusal_not_staff": "Bu odam xodim emas.",  # NATIVE-READ
        "remove_refusal_self": "O'zingizni chiqara olmaysiz.",  # NATIVE-READ
        "remove_refusal_last_admin": "Bu yagona faol admin.",  # NATIVE-READ
        "remove_refusal_admin_only": "Bu odamni faqat admin chiqara oladi.",  # NATIVE-READ
        "remove_blocked": "Uning nomida yangi narsa paydo bo'ldi. Ro'yxat yangilandi.",  # NATIVE-READ
        "remove_busy": "Uning ishi hozir o'zgaryapti. Hech narsa o'zgarmadi. Birozdan keyin qayta urinib ko'ring.",  # NATIVE-READ
        "remove_error_day": "Bu kunni tanlab bo'lmaydi. Oy allaqachon tasdiqlangan bo'lishi mumkin. Boshqa kunni tanlang.",  # NATIVE-READ
        "remove_error_agent": "Bu agent savdo nuqtalarini ola olmaydi. Boshqasini tanlang.",  # NATIVE-READ
        "remove_error_self_pay": "Bu sizning ish haqingizga ta'sir qiladi. Buni boshqa menejer yoki admin qilishi kerak.",  # NATIVE-READ
        "former_staff": "Sobiq xodimlar",  # NATIVE-READ
        "former_search": "Ism yoki telefon bo'yicha qidirish",  # NATIVE-READ
        "former_empty": "Sobiq xodimlar yo'q",  # NATIVE-READ
        "former_roles": "Avvalgi rollari",  # NATIVE-READ
        "former_left": "Ketgan",  # NATIVE-READ
        "former_left_by": "chiqargan: {{name}}",  # NATIVE-READ
        "former_open_items": "Hali ochiq",  # NATIVE-READ
        "former_link_customer": "Mijoz sahifasi",  # NATIVE-READ
        "former_link_trips": "Reyslar",  # NATIVE-READ
        "former_link_visits": "Tashriflar",  # NATIVE-READ
        "former_link_shops": "Agentsiz savdo nuqtalari",  # NATIVE-READ
        "former_link_pay": "Ish haqi",  # NATIVE-READ
        "former": "Sobiq",  # NATIVE-READ
        "former_option": "{{name}} (sobiq)",  # NATIVE-READ
        "return_to_staff": "Xodimlikka qaytarish",  # NATIVE-READ
        "return_title": "{{name}}ni xodimlikka qaytarish",  # NATIVE-READ
        "return_pick_roles": "U nima ish qiladi?",  # NATIVE-READ
        "return_role_required": "Kamida bitta rol tanlang",  # NATIVE-READ
        "return_body": "Kirishlari yopiladi va u qaytadan kiradi. Avvalgi savdo nuqtalari o'zi qaytmaydi.",  # NATIVE-READ
        "return_admin_telegram": "Xodimlar botida ishlagan admin Telegramni qayta ulashi kerak.",  # NATIVE-READ
        "return_phone_required": "Avval akkauntga telefon raqamini qo'shing.",  # NATIVE-READ
        "returned": "{{name}} yana xodim",  # NATIVE-READ
    },
    "ru": {
        "customer_phone": "Телефон",
        "allocated": "Распределено",
        "result": "Результат",
        "fully_paid": "✓ Полностью оплачено",
        "partially_paid": "◐ Частично оплачено",
        "reversed": "Отменено",
        "scope": "Область",
        "attribution": "Платит → погашает",
        "sales_agent": "Торговый агент",
        "cash_gross_collected": "Собрано (всего)",
        "cash_to_hand_in": "К сдаче",
        "driver_expenses_column": "Расходы",  # NATIVE-READ
        "driver_expenses_waiting": "Ожидают утверждения",  # NATIVE-READ
        "driver_expenses_section": "Расходы за этот рейс",  # NATIVE-READ
        "driver_expenses_none": "Расходов за этот рейс нет",  # NATIVE-READ
        "driver_expenses_block_pending": "Сначала примите решение по ожидающим расходам водителя",  # NATIVE-READ
        "actions": "Действия",
        "active": "Активен",
        "approve": "Одобрить",
        "assign": "Назначить",
        "copy_link": "Скопировать ссылку",
        "customer": "Клиент",
        "details": "Подробности",  # NATIVE-READ
        "email": "Email",
        "first_name": "Имя",  # NATIVE-READ
        "force_close": "Принудительно закрыть",
        "inactive": "Неактивен",
        "invite": "Пригласить",
        "invite_link": "Ссылка-приглашение",
        "joined": "Присоединился",
        "last_name": "Фамилия",  # NATIVE-READ
        "link_copied": "Ссылка скопирована",
        "name": "Имя",  # NATIVE-READ
        "notes": "Заметки",
        "order_number": "Заказ",  # NATIVE-READ
        "overdue": "Просроченные",
        "phone": "Телефон",
        "reason": "Причина",
        "reject": "Отклонить",
        "resolve": "Разрешить",
        "resolve_session": "Урегулировать сессию",  # NATIVE-READ
        "search_customer": "Выберите пользователя с долгом COD",  # NATIVE-READ
        "search_placeholder": "Поиск...",  # NATIVE-READ
        "share_invite_description": "Отправьте эту ссылку новому сотруднику, чтобы он мог присоединиться.",  # NATIVE-READ
        "status": "Статус",
        "total": "Итого",
        "total_orders": "Всего заказов",  # NATIVE-READ
        "type": "Тип",
        "office_reason_short": "Напишите не меньше 3 символов",  # NATIVE-READ
        "office_reason_back": "Назад",  # NATIVE-READ
        "deactivate_title": "Отключить {{name}}?",  # NATIVE-READ
        "deactivate": "Отключить",  # NATIVE-READ
        "deactivate_body": "Доступ сотрудника закроется сейчас. Всё, что ниже, остаётся на нём, пока офис это не закроет.",  # NATIVE-READ
        "holdings_title": "Ещё числится за ним",  # NATIVE-READ
        "holdings_unavailable": "Не удалось проверить, что за ним числится",  # NATIVE-READ
        "holding_stops_in_progress": "Доставки в пути: {{n}}",  # NATIVE-READ
        "holding_claims_pending": "Расходы, ждущие решения: {{n}}",  # NATIVE-READ
        "holding_cash_in_hand": "Нерассчитанные наличные: {{amount}}",  # NATIVE-READ
        "holding_cash_unchecked": "Непроверенные сдачи наличных: {{n}}",  # NATIVE-READ
        "holding_bottle_transfer_open": "Незавершённые передачи бутылей: {{n}}",  # NATIVE-READ
        "holding_trip_open": "Открытые рейсы с бутылями: {{n}}",  # NATIVE-READ
        "holding_stock_transfer_pending": "Незавершённые передачи товара в машинах: {{n}}",  # NATIVE-READ
        "holding_van_stock_held": "В машине, за которую он отвечает, ещё есть товар",  # NATIVE-READ
        "holding_recount_pending": "Ожидают пересчёта: {{n}}",  # NATIVE-READ
        "holding_stock_case_open": "Открытые дела по товару: {{n}}",  # NATIVE-READ
        "holding_customer_type_linked": "Аккаунт связан с другими аккаунтами клиентов",  # NATIVE-READ
        "cash_nothing_to_hand_in": "Сессия наличных ещё открыта, сдавать больше нечего",  # NATIVE-READ
        "cash_handed_in_over": "Сдано на {{amount}} больше, чем нужно",  # NATIVE-READ
        "error_last_admin": "Это единственный активный админ. Сначала назначьте другого.",  # NATIVE-READ
        "error_staff_former": "{{name}} — бывший сотрудник. Нажмите «Вернуть в персонал» на вкладке «Бывшие сотрудники».",  # NATIVE-READ
        "error_role_needs_removal": "Здесь роль снять нельзя ({{roles}}). Нажмите «Убрать из персонала».",  # NATIVE-READ
        "return_refusal_admin_only": "Для этого человека это может сделать только админ.",  # NATIVE-READ
        "return_refusal_self": "Для себя это сделать нельзя.",  # NATIVE-READ
        "return_refusal_not_former_staff": "Этот человек не бывший сотрудник. Обновите страницу.",  # NATIVE-READ
        "return_refusal_account_banned": "Аккаунт заблокирован. Сначала разблокируйте его на странице пользователей.",  # NATIVE-READ
        "return_refusal_pay_month_approved": "Он не может снова стать агентом: оплата за {{months}} уже утверждена.",  # NATIVE-READ
        "roles_updated": "Роли обновлены",  # NATIVE-READ
        "roles_partly_updated": "Сохранено, но эти роли остаются: {{roles}}. Здесь их убрать нельзя.",  # NATIVE-READ
        "roles_not_changed": "Ничего не изменилось",  # NATIVE-READ
        "select_role": "Выберите хотя бы одну роль",  # NATIVE-READ
        "delivery_driver": "Водитель",  # NATIVE-READ
        "operator": "Оператор",  # NATIVE-READ
        "only_this_driver": "Только этот водитель",  # NATIVE-READ
        "remove_from_staff": "Убрать из персонала",  # NATIVE-READ
        "remove_title": "Убрать {{name}} из персонала",  # NATIVE-READ
        "role_manager": "Менеджер",  # NATIVE-READ
        "role_admin": "Админ",  # NATIVE-READ
        "remove_blocks_title": "Сначала закройте это",  # NATIVE-READ
        "remove_settles_title": "Произойдёт автоматически",  # NATIVE-READ
        "remove_notes_title": "Тоже не закрыто, но не мешает",  # NATIVE-READ
        "remove_refresh": "Обновить",  # NATIVE-READ
        "remove_load_failed": "Не удалось загрузить, что за ним числится",  # NATIVE-READ
        "link_dispatch": "Открыть диспетчерскую",  # NATIVE-READ
        "link_expenses": "Открыть расходы",  # NATIVE-READ
        "link_cash": "Открыть наличные",  # NATIVE-READ
        "link_bottles": "Открыть бутыли",  # NATIVE-READ
        "link_van_stock": "Открыть товар в машинах",  # NATIVE-READ
        "link_account": "Открыть аккаунт",  # NATIVE-READ
        "settle_stops_assigned": "Незабранные доставки вернутся в общий пул: {{n}}",  # NATIVE-READ
        "settle_tryout_tasks": "Задания по пробам откроются всем водителям: {{n}}",  # NATIVE-READ
        "settle_co_trip": "Он будет снят с рейса коллеги",  # NATIVE-READ
        "settle_cash_session_empty": "Пустая кассовая смена закроется",  # NATIVE-READ
        "settle_open_visit": "Открытый визит завершится",  # NATIVE-READ
        "settle_outlets": "Торговые точки для передачи: {{n}}",  # NATIVE-READ
        "settle_employment": "Оплата агента закончится в последний рабочий день",  # NATIVE-READ
        "settle_profiles": "Рабочие профили отключатся, но сохранятся",  # NATIVE-READ
        "note_pay_owed_to_them": "Мы должны ему по оплате: {{amount}}",  # NATIVE-READ
        "note_pay_owed_by_them": "Он должен нам: {{amount}}",  # NATIVE-READ
        "note_penalties_undecided": "Штрафы, ждущие решения: {{n}}",  # NATIVE-READ
        "note_agent_orders_waiting": "Заказы, ждущие одобрения: {{n}}",  # NATIVE-READ
        "note_stock_answers_waiting": "Пересчёты и загрузки, ждущие его ответа: {{n}}",  # NATIVE-READ
        "after_individual": "Потом: обычный клиент (физлицо).",  # NATIVE-READ
        "after_entity": "Потом: обычный клиент (организация).",  # NATIVE-READ
        "after_keeps": "Его входы закроются сейчас. Заказы, AquaCoins и история останутся.",  # NATIVE-READ
        "after_legal_data": "В аккаунте есть данные организации ({{details}}). При следующем изменении физлица они сотрутся. Копия останется в записи об уходе.",  # NATIVE-READ
        "after_reactivated": "Аккаунт сейчас неактивен и станет активным, чтобы он мог заказывать.",  # NATIVE-READ
        "after_banned": "Аккаунт заблокирован и останется заблокированным.",  # NATIVE-READ
        "last_working_day": "Последний рабочий день",  # NATIVE-READ
        "last_working_day_kept": "Его работа уже закончилась {{date}}.",  # NATIVE-READ
        "last_working_day_future": "Дата начала ({{date}}) будет убрана, ни один день не оплачивается.",  # NATIVE-READ
        "outlets_to": "Кому передать его точки",  # NATIVE-READ
        "outlets_to_nobody": "Без агента",  # NATIVE-READ
        "outlets_to_required": "Выберите агента или «Без агента»",  # NATIVE-READ
        "stop_reminders": "Не отправлять напоминания клиента",  # NATIVE-READ
        "removed": "{{name}} больше не сотрудник",  # NATIVE-READ
        "removed_shops_left": "Точек без агента: {{n}}",  # NATIVE-READ
        "removed_shops_link": "Показать эти точки",  # NATIVE-READ
        "remove_refusal_not_staff": "Этот человек не сотрудник.",  # NATIVE-READ
        "remove_refusal_self": "Нельзя убрать самого себя.",  # NATIVE-READ
        "remove_refusal_last_admin": "Это единственный активный админ.",  # NATIVE-READ
        "remove_refusal_admin_only": "Убрать этого человека может только админ.",  # NATIVE-READ
        "remove_blocked": "За ним появилось что-то новое. Список обновлён.",  # NATIVE-READ
        "remove_busy": "Его данные сейчас меняются. Ничего не изменено. Попробуйте через минуту.",  # NATIVE-READ
        "remove_error_day": "Этот день выбрать нельзя. Возможно, месяц уже утверждён. Выберите другой.",  # NATIVE-READ
        "remove_error_agent": "Этот агент не может взять точки. Выберите другого.",  # NATIVE-READ
        "remove_error_self_pay": "Это меняет вашу собственную оплату. Это должен сделать другой менеджер или админ.",  # NATIVE-READ
        "former_staff": "Бывшие сотрудники",  # NATIVE-READ
        "former_search": "Поиск по имени или телефону",  # NATIVE-READ
        "former_empty": "Бывших сотрудников нет",  # NATIVE-READ
        "former_roles": "Прежние роли",  # NATIVE-READ
        "former_left": "Ушёл",  # NATIVE-READ
        "former_left_by": "убрал: {{name}}",  # NATIVE-READ
        "former_open_items": "Ещё не закрыто",  # NATIVE-READ
        "former_link_customer": "Страница клиента",  # NATIVE-READ
        "former_link_trips": "Рейсы",  # NATIVE-READ
        "former_link_visits": "Визиты",  # NATIVE-READ
        "former_link_shops": "Точки без агента",  # NATIVE-READ
        "former_link_pay": "Оплата",  # NATIVE-READ
        "former": "Бывший",  # NATIVE-READ
        "former_option": "{{name}} (бывший)",  # NATIVE-READ
        "return_to_staff": "Вернуть в персонал",  # NATIVE-READ
        "return_title": "Вернуть {{name}} в персонал",  # NATIVE-READ
        "return_pick_roles": "Кем он будет работать?",  # NATIVE-READ
        "return_role_required": "Выберите хотя бы одну роль",  # NATIVE-READ
        "return_body": "Его входы закроются, он войдёт заново. Прежние точки сами не вернутся.",  # NATIVE-READ
        "return_admin_telegram": "Админу, который работал в боте персонала, нужно заново подключить Telegram.",  # NATIVE-READ
        "return_phone_required": "Сначала добавьте в аккаунт номер телефона.",  # NATIVE-READ
        "returned": "{{name}} снова сотрудник",  # NATIVE-READ
    },
}


def seed_ui_staff_translations(user_id: int | None = None) -> None:
    """Upsert the ui_staff admin-UI translations (idempotent)."""
    AdminUiTranslationService.seed_namespace(UI_STAFF_NAMESPACE, UI_STAFF_TRANSLATIONS, user_id=user_id)


def main() -> None:
    app = create_app()
    with app.app_context():
        seed_ui_staff_translations()
        total = sum(len(v) for v in UI_STAFF_TRANSLATIONS.values())
        print(f"Seeded {total} ui_staff translation rows.")


if __name__ == "__main__":
    main()
