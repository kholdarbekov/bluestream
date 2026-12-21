"""Seed the admin-UI `bottle_tracking` i18next namespace (category='ui_bottle_tracking').

The admin UI serves the `bottle_tracking` namespace from category 'ui_bottle_tracking', its rows
stored as `ui_bottle_tracking.<key>` and served under the bare key (see AdminUiTranslationService).
These are the keys used by the admin BottleTracking page. English values here
MUST match the inline t(key, { defaultValue: '...' }) fallback strings in
admin_ui/src/pages/BottleTracking.js (including the `event_<event_type>` keys
generated dynamically via t(`event_${val}`, { defaultValue: ... })).

Run inside the business_app container (scripts/ is not mounted, so pipe it in):
    docker compose exec -T business_app python - < scripts/seed_ui_bottle_tracking_translations.py
Then restart business_app so the translations API serves them:
    docker compose restart business_app

Note: raw status enum badges (fine status, driver-session status, transfer
status, co-driver membership status — rendered via `(val || '').toUpperCase()`)
are intentionally left untranslated, matching the existing convention already
used elsewhere in the admin UI (e.g. Subscriptions.js renders its status Tag
as the raw `{v}` value). Only the explicit English-phrase label maps
(EVENT_TYPE_LABELS) and the Select filter option labels are translated.
"""

from business_app import create_app
from business_app.services.admin_ui_translation_service import AdminUiTranslationService

UI_BOTTLE_TRACKING_NAMESPACE = "bottle_tracking"
UI_BOTTLE_TRACKING_CATEGORY = AdminUiTranslationService.category_for(UI_BOTTLE_TRACKING_NAMESPACE)

UI_BOTTLE_TRACKING_TRANSLATIONS = {
    "en": {
        "trip_col_loaded": "Loaded",
        "trip_col_delivered": "Delivered",
        "trip_col_on_board": "On board",
        "trip_col_empties": "Empties",
        "trip_col_returned": "Returned",
        "trip_col_returned_tooltip": "full + empty",
        "trip_col_discrepancy": "Diff",
        "detail_loaded": "Loaded",
        "detail_delivered": "Delivered",
        "detail_sent": "Sent",
        "detail_received": "Received",
        "detail_on_board": "On board",
        "detail_free": "Free",
        "detail_empties_label": "Empties",
        "detail_empties": "collected {{collected}} · on board {{on_board}}",
        "detail_returned_full_and_empty": "Returned (full + empty)",
        "detail_returned": "Returned",
        "detail_discrepancy": "Diff",
        "force_close_returnable_returned_label": "{{product}} returned (full + empty)",
        "force_close_line_returned_label": "{{product}} returned",
        "transfer_status_rejected": "Rejected",
        "rejected_at": "Rejected at",
        "force_close_loaded_lines": "{{product}} {{n}}",
        "unit_sent": "Sent",
        "unit_received": "Received",
        "resolved_unit_label": "Resolved {{product}}",
        "resolve_receiver_co_driving": "This driver is on {{owner}}'s trip right now. Resolve this transfer after that trip ends.",
        "transfer_units": "Units",
        "transfer_products": "Products",
        "resolve_line_summary": "{{product}}: declared {{declared}}, counted {{confirmed}}",
        "transfer_unit_summary": "{{product}}: declared {{declared}}, counted {{confirmed}}, resolved {{resolved}}",
        "transfer_line_full": "{{product}} (full)",
        "transfer_line_empty": "{{product}} (empties)",
        "line_full": "Full bottles",
        "line_empty": "Empties",
        "total_bottles_out": "Total Bottles Out",
        # A balances row is a PLACE, not a person: `customers_with_balance` was
        # renamed with its call site (BottleTracking.js:97). Counting customers
        # double-counted every coworker at a shared workplace.
        "places_with_balance": "Places with Balance",
        "active_fines": "Active Fines",
        "total_fine_amount": "Total Fine Amount",
        "customer": "Customer",
        # The write modals pick a PLACE, never a member — there is no coworker
        # selection anywhere, so the customer/address pair of pickers is gone and
        # `select_customer_*` / `select_address_required` went with it.
        "select_place_required": "Select a place",
        "search_place_placeholder": "Search by phone, name, or address",
        "type_at_least_2_chars": "Type at least 2 characters",
        "searching": "Searching…",
        "no_matches": "No matches",
        "address": "Address",
        "no_addresses": "No addresses",
        "balance_adjusted": "Balance adjusted",
        "adjust_failed": "Failed to adjust balance",
        "initial_balance_set": "Initial balance set",
        "initial_balance_failed": "Failed to set initial balance",
        "fine_created": "Fine created",
        "fine_create_failed": "Failed to create fine",
        "fine_updated_msg": "Fine updated",
        "fine_update_failed": "Failed to update fine",
        "reconciled_corrected": "Reconciled — balance corrected by {{diff}}",
        "balance_consistent": "Balance is consistent",
        "reconcile_failed": "Reconciliation failed",
        "session_force_closed": "Trip force-closed",
        "force_close_failed": "Failed to force-close trip",
        "transfer_resolved": "Transfer dispute resolved",
        "resolve_failed": "Failed to resolve dispute",
        # Balances-table columns. The first column is the PLACE (BottleTracking.js:578)
        # and `shared_place_tag` badges the rows where the pool is shared between
        # accounts — without it an admin reads three coincident rows as three
        # independent balances. Both render as raw identifiers when unseeded:
        # admin_ui/src/i18n.js:71-76 returns the bare key outside development, so
        # the JSX defaultValue does NOT rescue them.
        "place": "Place",
        "shared_place_tag": "shared place",
        "balance": "Balance",
        "last_delivery": "Last Delivery",
        "last_return": "Last Return",
        "actions": "Actions",
        "ledger_button": "Ledger",
        "adjust_button": "Adjust",
        "reconcile_button": "Reconcile",
        "date": "Date",
        "event": "Event",
        "quantity": "Quantity",
        "balance_after": "Balance After",
        "actor": "Actor",
        "notes": "Notes",
        "fine_amount": "Fine Amount",
        "status": "Status",
        "issued_by": "Issued By",
        "issued_at": "Issued At",
        "mark_paid": "Mark Paid",
        "waive": "Waive",
        "qty": "Qty",
        "tab_balances": "Balances",
        # The balances filter matches ANY member of a place, so "Search customer"
        # under-described it: typing a coworker's phone surfaces the shared place.
        "search_customer_balance_placeholder": "Search by any member (name or phone)…",
        "min_balance_placeholder": "Min balance",
        "set_initial_balance": "Set Initial Balance",
        "adjust_balance": "Adjust Balance",
        "tab_ledger": "Ledger",
        "event_type_placeholder": "Event type",
        "tab_fines": "Fines",
        "status_placeholder": "Status",
        "fine_status_pending": "Pending",
        "fine_status_invoiced": "Invoiced",
        "fine_status_paid": "Paid",
        "fine_status_waived": "Waived",
        "create_fine": "Create Fine",
        "tab_sessions": "Driver trips",
        "session_status_open": "Open",
        "session_status_closed": "Closed",
        "session_status_force_closed": "Force Closed",
        "session_status_cancelled": "Cancelled",
        "discrepancies_only": "Discrepancies only",
        "driver": "Driver",
        "started": "Started",
        "closed": "Closed",
        "detail": "Detail",
        "force_close": "Force Close",
        "tab_transfers": "Transfers",
        "transfer_status_pending": "Pending",
        "transfer_status_confirmed": "Confirmed",
        "transfer_status_disputed": "Disputed",
        "transfer_status_resolved": "Resolved",
        "sender": "Sender",
        "receiver": "Receiver",
        "sent_at": "Sent At",
        "resolve": "Resolve",
        "page_title": "Bottle Tracking",
        "refresh": "Refresh",
        "ledger_driver": "Driver: {{name}}",
        "adjust_driver_label": "Driver (optional)",
        "adjust_driver_help": "+N counts as delivered from this driver's trip, −N as empties collected",
        "adjust_driver_none": "No driver — balance only",
        "adjust_driver_trip": "trip",
        "adjust_driver_co_driver": "co-driver",
        "adjust_balance_title": "Adjust Bottle Balance",
        "adjustment_label": "Adjustment (positive = add bottles to customer, negative = remove)",
        "set_initial_balance_title": "Set Initial Bottle Balance",
        "bottle_quantity_label": "Bottle Quantity",
        "create_fine_title": "Create Bottle Fine",
        "bottles_to_fine_label": "Bottles to Fine For",
        # The ledger drawer is keyed by the PLACE now, and it holds no user in
        # scope, so `address_ledger_title`/`user_id_label` went with their call
        # sites. `address_id_label` stays: it labels the member address the place
        # was resolved from (BottleTracking.js:1304).
        "place_ledger_title": "Place Bottle Ledger",
        "address_id_label": "Address ID",
        "session_detail_title": "Trip Detail",
        # bottles_transferred_out / _in count full bottles only since the full/empties split.
        "force_close_reason_label": "Force Close Reason",
        "co_drivers_heading": "Co-Drivers ({{count}})",
        "joined": "Joined",
        "left": "Left",
        "bound_orders_heading": "Bound Orders ({{count}})",
        "order_number": "Order #",
        "items": "Items",
        "total": "Total",
        "accepted_by": "Accepted By",
        "added_at": "Added At",
        "force_close_title": "Force close trip",
        "driver_prefix": "Driver:",
        "loaded_prefix": "| Loaded:",
        "reason_label": "Reason (required)",
        "reason_required_msg": "Please enter a reason",
        "reason_placeholder": "Why is this trip being force-closed?",
        "resolve_dispute_title": "Resolve Transfer Dispute",
        "resolution_notes_label": "Resolution Notes (required)",
        "resolution_notes_required_msg": "Please explain the resolution",
        "event_delivery": "Delivery",
        "event_return_on_delivery": "Return (Delivery)",
        "event_standalone_collection": "Standalone Collection",
        "event_admin_adjustment": "Admin Adjustment",
        "event_fine_issued": "Fine Issued",
        "event_fine_reversed": "Fine Reversed",
        "event_fine_paid": "Fine Paid",
        "event_initial_balance": "Initial Balance",
        "event_tryout_transfer": "Try-out transfer",
        # The office's two actions (spec 2026-12-16 §5.4): Cancel transfer, Take off this trip.
        "cancel_transfer": "Cancel transfer",
        "cancel_transfer_text": "The bottles go back to {{name}}'s trip. Both drivers get a message.",
        "transfer_cancelled": "Transfer cancelled",
        "office_cancelled": "Cancelled by the office",
        "office_cancelled_by": "Cancelled by the office: {{name}}. {{reason}}",
        "transfer_not_pending": "This transfer is no longer waiting. The list is up to date now.",
        "take_off_trip": "Take off this trip",
        "take_off_trip_text": "{{name}} stops riding on this trip. The trip stays open.",
        "taken_off_trip": "Taken off the trip",
        "take_off_has_stops": "{{n}} stops of this driver are on the way. Finish them or give them to another driver first.",
        "take_off_not_member": "This driver is no longer on this trip",
    },
    "uz": {
        "trip_col_loaded": "Yuklangan",  # NATIVE-READ
        "trip_col_delivered": "Yetkazilgan",  # NATIVE-READ
        "trip_col_on_board": "Mashinada",  # NATIVE-READ
        "trip_col_empties": "Bo'sh idish",  # NATIVE-READ
        "trip_col_returned": "Qaytarildi",  # NATIVE-READ
        "trip_col_returned_tooltip": "to'la + bo'sh",  # NATIVE-READ
        "trip_col_discrepancy": "Farq",  # NATIVE-READ
        "detail_loaded": "Yuklangan",  # NATIVE-READ
        "detail_delivered": "Yetkazilgan",  # NATIVE-READ
        "detail_sent": "Yuborilgan",  # NATIVE-READ
        "detail_received": "Qabul qilingan",  # NATIVE-READ
        "detail_on_board": "Mashinada",  # NATIVE-READ
        "detail_free": "Joy bor",  # NATIVE-READ
        "detail_empties_label": "Bo'sh idish",  # NATIVE-READ
        "detail_empties": "yig'ilgan {{collected}} · mashinada {{on_board}}",  # NATIVE-READ
        "detail_returned_full_and_empty": "Qaytarildi (to'la + bo'sh)",  # NATIVE-READ
        "detail_returned": "Qaytarildi",  # NATIVE-READ
        "detail_discrepancy": "Farq",  # NATIVE-READ
        "force_close_returnable_returned_label": "{{product}} qaytarildi (to'la + bo'sh idish)",  # NATIVE-READ
        "force_close_line_returned_label": "{{product}} qaytarildi",  # NATIVE-READ
        "transfer_status_rejected": "Rad etilgan",  # NATIVE-READ
        "rejected_at": "Rad etilgan vaqt",  # NATIVE-READ
        "force_close_loaded_lines": "{{product}} {{n}}",  # NATIVE-READ
        "unit_sent": "Yuborilgan",  # NATIVE-READ
        "unit_received": "Qabul qilingan",  # NATIVE-READ
        "resolved_unit_label": "Hal qilingan {{product}}",  # NATIVE-READ
        "resolve_receiver_co_driving": "Bu haydovchi hozir {{owner}} reysida. Bu o'tkazmani o'sha reys tugagach hal qiling.",  # NATIVE-READ
        "transfer_units": "Birliklar",  # NATIVE-READ
        "transfer_products": "Mahsulotlar",  # NATIVE-READ
        "resolve_line_summary": "{{product}}: e'lon qilingan {{declared}}, sanalgan {{confirmed}}",  # NATIVE-READ
        "transfer_unit_summary": "{{product}}: e'lon qilingan {{declared}}, sanalgan {{confirmed}}, hal qilingan {{resolved}}",  # NATIVE-READ
        "transfer_line_full": "{{product}} (to'la)",  # NATIVE-READ
        "transfer_line_empty": "{{product}} (bo'sh idish)",  # NATIVE-READ
        "line_full": "To'la butilkalar",  # NATIVE-READ
        "line_empty": "Bo'sh idish",  # NATIVE-READ
        "total_bottles_out": "Jami chiqarilgan butilkalar",
        "places_with_balance": "Balansga ega joylar",
        "active_fines": "Faol jarimalar",
        "total_fine_amount": "Jami jarima summasi",
        "customer": "Mijoz",
        "select_place_required": "Joyni tanlang",
        "search_place_placeholder": "Telefon, ism yoki manzil bo'yicha qidirish",
        "type_at_least_2_chars": "Kamida 2 ta belgi kiriting",
        "searching": "Qidirilmoqda…",
        "no_matches": "Mos kelmadi",
        "address": "Manzil",
        "no_addresses": "Manzillar yo'q",
        "balance_adjusted": "Balans o'zgartirildi",
        "adjust_failed": "Balansni o'zgartirib bo'lmadi",
        "initial_balance_set": "Boshlang'ich balans o'rnatildi",
        "initial_balance_failed": "Boshlang'ich balansni o'rnatib bo'lmadi",
        "fine_created": "Jarima yaratildi",
        "fine_create_failed": "Jarima yaratib bo'lmadi",
        "fine_updated_msg": "Jarima yangilandi",
        "fine_update_failed": "Jarimani yangilab bo'lmadi",
        "reconciled_corrected": "Solishtirildi — balans {{diff}} ga tuzatildi",
        "balance_consistent": "Balans mos keladi",
        "reconcile_failed": "Solishtirish amalga oshmadi",
        "session_force_closed": "Reys majburan yopildi",  # NATIVE-READ
        "force_close_failed": "Reysni majburan yopib bo'lmadi",  # NATIVE-READ
        "transfer_resolved": "O'tkazma bo'yicha nizo hal qilindi",
        "resolve_failed": "Nizoni hal qilib bo'lmadi",
        "place": "Joy",
        "shared_place_tag": "umumiy joy",
        "balance": "Balans",
        "last_delivery": "Oxirgi yetkazib berish",
        "last_return": "Oxirgi qaytarish",
        "actions": "Amallar",
        "ledger_button": "Reestr",
        "adjust_button": "O'zgartirish",
        "reconcile_button": "Solishtirish",
        "date": "Sana",
        "event": "Hodisa",
        "quantity": "Miqdor",
        "balance_after": "Keyingi balans",
        "actor": "Bajaruvchi",
        "notes": "Izoh",
        "fine_amount": "Jarima summasi",
        "status": "Holati",
        "issued_by": "Kim tomonidan",
        "issued_at": "Berilgan sana",
        "mark_paid": "To'landi deb belgilash",
        "waive": "Bekor qilish",
        "qty": "Soni",
        "tab_balances": "Balanslar",
        "search_customer_balance_placeholder": "Istalgan a'zo bo'yicha qidirish (ism yoki telefon)…",
        "min_balance_placeholder": "Min balans",
        "set_initial_balance": "Boshlang'ich balansni o'rnatish",
        "adjust_balance": "Balansni o'zgartirish",
        "tab_ledger": "Reestr",
        "event_type_placeholder": "Hodisa turi",
        "tab_fines": "Jarimalar",
        "status_placeholder": "Holati",
        "fine_status_pending": "Kutilmoqda",
        "fine_status_invoiced": "Hisob-faktura chiqarilgan",
        "fine_status_paid": "To'langan",
        "fine_status_waived": "Bekor qilingan",
        "create_fine": "Jarima yaratish",
        "tab_sessions": "Haydovchi reyslari",  # NATIVE-READ
        "session_status_open": "Ochiq",
        "session_status_closed": "Yopiq",
        "session_status_force_closed": "Majburan yopilgan",
        "session_status_cancelled": "Bekor qilingan",
        "discrepancies_only": "Faqat nomuvofiqliklar",
        "driver": "Haydovchi",
        "started": "Boshlangan",
        "closed": "Yopilgan",
        "detail": "Batafsil",
        "force_close": "Majburan yopish",
        "tab_transfers": "O'tkazmalar",  # NATIVE-READ
        "transfer_status_pending": "Kutilmoqda",
        "transfer_status_confirmed": "Tasdiqlangan",
        "transfer_status_disputed": "Bahsli",
        "transfer_status_resolved": "Hal qilingan",
        "sender": "Yuboruvchi",
        "receiver": "Qabul qiluvchi",
        "sent_at": "Yuborilgan sana",
        "resolve": "Hal qilish",
        "page_title": "Butilkalarni kuzatish",
        "refresh": "Yangilash",
        "ledger_driver": "Haydovchi: {{name}}",
        "adjust_driver_label": "Haydovchi (ixtiyoriy)",
        "adjust_driver_help": "+N shu haydovchi reysidan yetkazilgan, −N yig'ilgan bo'sh idishlar sifatida hisoblanadi",
        "adjust_driver_none": "Haydovchisiz — faqat balans",
        "adjust_driver_trip": "reys",
        "adjust_driver_co_driver": "hamhaydovchi",
        "adjust_balance_title": "Butilka balansini o'zgartirish",
        "adjustment_label": "Tuzatish (musbat = mijozga butilka qo'shish, manfiy = ayirish)",
        "set_initial_balance_title": "Boshlang'ich butilka balansini o'rnatish",
        "bottle_quantity_label": "Butilkalar soni",
        "create_fine_title": "Butilka jarimasini yaratish",
        "bottles_to_fine_label": "Jarima uchun butilkalar soni",
        "place_ledger_title": "Joy butilka reestri",
        "address_id_label": "Manzil ID",
        "session_detail_title": "Reys tafsilotlari",  # NATIVE-READ
        "force_close_reason_label": "Majburan yopish sababi",
        "co_drivers_heading": "Yordamchi haydovchilar ({{count}})",
        "joined": "Qo'shilgan",
        "left": "Chiqqan",
        "bound_orders_heading": "Bog'langan buyurtmalar ({{count}})",
        "order_number": "Buyurtma №",
        "items": "Mahsulotlar",
        "total": "Jami",
        "accepted_by": "Qabul qildi",
        "added_at": "Qo'shilgan sana",
        "force_close_title": "Reysni majburan yopish",  # NATIVE-READ
        "driver_prefix": "Haydovchi:",
        "loaded_prefix": "| Yuklangan:",
        "reason_label": "Sabab (majburiy)",
        "reason_required_msg": "Sababni kiriting",
        "reason_placeholder": "Nima uchun bu reys majburan yopilmoqda?",  # NATIVE-READ
        "resolve_dispute_title": "O'tkazma bo'yicha nizoni hal qilish",
        "resolution_notes_label": "Hal qilish izohi (majburiy)",
        "resolution_notes_required_msg": "Hal qilish sababini tushuntiring",
        "event_delivery": "Yetkazib berish",
        "event_return_on_delivery": "Qaytarish (yetkazib berishda)",
        "event_standalone_collection": "Alohida yig'ib olish",
        "event_admin_adjustment": "Administrator tuzatishi",
        "event_fine_issued": "Jarima berildi",
        "event_fine_reversed": "Jarima bekor qilindi",
        "event_fine_paid": "Jarima to'landi",
        "event_initial_balance": "Boshlang'ich balans",
        "event_tryout_transfer": "Sinov o'tkazmasi",
        "cancel_transfer": "O'tkazmani bekor qilish",  # NATIVE-READ
        "cancel_transfer_text": "Idishlar {{name}} reysiga qaytadi. Ikkala haydovchiga xabar boradi.",  # NATIVE-READ
        "transfer_cancelled": "O'tkazma bekor qilindi",  # NATIVE-READ
        "office_cancelled": "Ofis bekor qilgan",  # NATIVE-READ
        "office_cancelled_by": "Ofis bekor qildi: {{name}}. {{reason}}",  # NATIVE-READ
        "transfer_not_pending": "Bu o'tkazma endi kutilmayapti. Ro'yxat yangilandi.",  # NATIVE-READ
        "take_off_trip": "Reysdan chiqarish",  # NATIVE-READ
        "take_off_trip_text": "{{name}} bu reysdan chiqadi. Reys ochiq qoladi.",  # NATIVE-READ
        "taken_off_trip": "Reysdan chiqarildi",  # NATIVE-READ
        "take_off_has_stops": "Bu haydovchining {{n}} ta buyurtmasi yo'lda. Avval ularni yakunlang yoki boshqa haydovchiga bering.",  # NATIVE-READ
        "take_off_not_member": "Bu haydovchi endi bu reysda emas",  # NATIVE-READ
    },
    "ru": {
        "trip_col_loaded": "Загружено",  # NATIVE-READ
        "trip_col_delivered": "Доставлено",  # NATIVE-READ
        "trip_col_on_board": "В машине",  # NATIVE-READ
        "trip_col_empties": "Пустые",  # NATIVE-READ
        "trip_col_returned": "Возвращено",  # NATIVE-READ
        "trip_col_returned_tooltip": "полные + пустые",  # NATIVE-READ
        "trip_col_discrepancy": "Расхождение",  # NATIVE-READ
        "detail_loaded": "Загружено",  # NATIVE-READ
        "detail_delivered": "Доставлено",  # NATIVE-READ
        "detail_sent": "Отправлено",  # NATIVE-READ
        "detail_received": "Получено",  # NATIVE-READ
        "detail_on_board": "В машине",  # NATIVE-READ
        "detail_free": "Свободно",  # NATIVE-READ
        "detail_empties_label": "Пустые бутыли",  # NATIVE-READ
        "detail_empties": "собрано {{collected}} · в машине {{on_board}}",  # NATIVE-READ
        "detail_returned_full_and_empty": "Возвращено (полные + пустые)",  # NATIVE-READ
        "detail_returned": "Возвращено",  # NATIVE-READ
        "detail_discrepancy": "Расхождение",  # NATIVE-READ
        "force_close_returnable_returned_label": "{{product}} возвращено (полные + пустые бутыли)",  # NATIVE-READ
        "force_close_line_returned_label": "{{product}} возвращено",  # NATIVE-READ
        "transfer_status_rejected": "Отклонена",  # NATIVE-READ
        "rejected_at": "Отклонена в",  # NATIVE-READ
        "force_close_loaded_lines": "{{product}} {{n}}",  # NATIVE-READ
        "unit_sent": "Отправлено",  # NATIVE-READ
        "unit_received": "Получено",  # NATIVE-READ
        "resolved_unit_label": "Разрешено {{product}}",  # NATIVE-READ
        "resolve_receiver_co_driving": "Этот водитель сейчас в рейсе {{owner}}. Разрешите эту передачу после окончания того рейса.",  # NATIVE-READ
        "transfer_units": "Единицы",  # NATIVE-READ
        "transfer_products": "Товары",  # NATIVE-READ
        "resolve_line_summary": "{{product}}: заявлено {{declared}}, подсчитано {{confirmed}}",  # NATIVE-READ
        "transfer_unit_summary": "{{product}}: заявлено {{declared}}, подсчитано {{confirmed}}, разрешено {{resolved}}",  # NATIVE-READ
        "transfer_line_full": "{{product}} (полные)",  # NATIVE-READ
        "transfer_line_empty": "{{product}} (пустые бутыли)",  # NATIVE-READ
        "line_full": "Полные бутыли",  # NATIVE-READ
        "line_empty": "Пустые бутыли",  # NATIVE-READ
        "total_bottles_out": "Всего бутылок на руках",
        "places_with_balance": "Места с балансом",
        "active_fines": "Активные штрафы",
        "total_fine_amount": "Общая сумма штрафов",
        "customer": "Клиент",
        "select_place_required": "Выберите место",
        "search_place_placeholder": "Поиск по телефону, имени или адресу",
        "type_at_least_2_chars": "Введите минимум 2 символа",
        "searching": "Поиск…",
        "no_matches": "Совпадений нет",
        "address": "Адрес",
        "no_addresses": "Адресов нет",
        "balance_adjusted": "Баланс скорректирован",
        "adjust_failed": "Не удалось скорректировать баланс",
        "initial_balance_set": "Начальный баланс установлен",
        "initial_balance_failed": "Не удалось установить начальный баланс",
        "fine_created": "Штраф создан",
        "fine_create_failed": "Не удалось создать штраф",
        "fine_updated_msg": "Штраф обновлён",
        "fine_update_failed": "Не удалось обновить штраф",
        "reconciled_corrected": "Сверено — баланс скорректирован на {{diff}}",
        "balance_consistent": "Баланс сходится",
        "reconcile_failed": "Сверка не удалась",
        "session_force_closed": "Рейс принудительно закрыт",  # NATIVE-READ
        "force_close_failed": "Не удалось принудительно закрыть рейс",  # NATIVE-READ
        "transfer_resolved": "Спор по передаче разрешён",
        "resolve_failed": "Не удалось разрешить спор",
        "place": "Место",
        "shared_place_tag": "общее место",
        "balance": "Баланс",
        "last_delivery": "Последняя доставка",
        "last_return": "Последний возврат",
        "actions": "Действия",
        "ledger_button": "Журнал",
        "adjust_button": "Скорректировать",
        "reconcile_button": "Сверить",
        "date": "Дата",
        "event": "Событие",
        "quantity": "Количество",
        "balance_after": "Баланс после",
        "actor": "Исполнитель",
        "notes": "Заметки",
        "fine_amount": "Сумма штрафа",
        "status": "Статус",
        "issued_by": "Кем выдан",
        "issued_at": "Дата выдачи",
        "mark_paid": "Отметить оплаченным",
        "waive": "Списать",
        "qty": "Кол-во",
        "tab_balances": "Балансы",
        "search_customer_balance_placeholder": "Поиск по любому участнику (имя или телефон)…",
        "min_balance_placeholder": "Мин. баланс",
        "set_initial_balance": "Установить начальный баланс",
        "adjust_balance": "Скорректировать баланс",
        "tab_ledger": "Журнал",
        "event_type_placeholder": "Тип события",
        "tab_fines": "Штрафы",
        "status_placeholder": "Статус",
        "fine_status_pending": "Ожидает",
        "fine_status_invoiced": "Выставлен счёт",
        "fine_status_paid": "Оплачен",
        "fine_status_waived": "Списан",
        "create_fine": "Создать штраф",
        "tab_sessions": "Рейсы водителей",  # NATIVE-READ
        "session_status_open": "Открыт",  # NATIVE-READ
        "session_status_closed": "Закрыт",  # NATIVE-READ
        "session_status_force_closed": "Закрыт принудительно",  # NATIVE-READ
        "session_status_cancelled": "Отменён",  # NATIVE-READ
        "discrepancies_only": "Только расхождения",
        "driver": "Водитель",
        "started": "Начат",  # NATIVE-READ
        "closed": "Закрыт",  # NATIVE-READ
        "detail": "Подробнее",
        "force_close": "Принудительно закрыть",
        "tab_transfers": "Передачи",  # NATIVE-READ
        "transfer_status_pending": "Ожидает",
        "transfer_status_confirmed": "Подтверждена",
        "transfer_status_disputed": "Спорная",
        "transfer_status_resolved": "Разрешена",
        "sender": "Отправитель",
        "receiver": "Получатель",
        "sent_at": "Дата отправки",
        "resolve": "Разрешить",
        "page_title": "Отслеживание бутылок",
        "refresh": "Обновить",
        "ledger_driver": "Водитель: {{name}}",
        "adjust_driver_label": "Водитель (необязательно)",
        "adjust_driver_help": "+N засчитывается как доставленные в рейсе этого водителя, −N как собранная пустая тара",
        "adjust_driver_none": "Без водителя — только баланс",
        "adjust_driver_trip": "рейс",
        "adjust_driver_co_driver": "второй водитель",
        "adjust_balance_title": "Корректировка баланса бутылок",
        "adjustment_label": "Корректировка (положительное = добавить бутылки клиенту, отрицательное = списать)",
        "set_initial_balance_title": "Установить начальный баланс бутылок",
        "bottle_quantity_label": "Количество бутылок",
        "create_fine_title": "Создать штраф за бутылки",
        "bottles_to_fine_label": "Количество бутылок для штрафа",
        "place_ledger_title": "Журнал бутылок по месту",
        "address_id_label": "ID адреса",
        "session_detail_title": "Детали рейса",  # NATIVE-READ
        "force_close_reason_label": "Причина принудительного закрытия",
        "co_drivers_heading": "Со-водители ({{count}})",
        "joined": "Присоединился",
        "left": "Покинул",
        "bound_orders_heading": "Привязанные заказы ({{count}})",
        "order_number": "Заказ №",
        "items": "Позиции",
        "total": "Итого",
        "accepted_by": "Принял",
        "added_at": "Дата добавления",
        "force_close_title": "Принудительное закрытие рейса",  # NATIVE-READ
        "driver_prefix": "Водитель:",
        "loaded_prefix": "| Загружено:",
        "reason_label": "Причина (обязательно)",
        "reason_required_msg": "Введите причину",
        "reason_placeholder": "Почему этот рейс принудительно закрывается?",  # NATIVE-READ
        "resolve_dispute_title": "Разрешить спор по передаче",
        "resolution_notes_label": "Комментарий к разрешению (обязательно)",
        "resolution_notes_required_msg": "Поясните решение",
        "event_delivery": "Доставка",
        "event_return_on_delivery": "Возврат (при доставке)",
        "event_standalone_collection": "Отдельный сбор",
        "event_admin_adjustment": "Корректировка администратором",
        "event_fine_issued": "Штраф выписан",
        "event_fine_reversed": "Штраф отменён",
        "event_fine_paid": "Штраф оплачен",
        "event_initial_balance": "Начальный баланс",
        "event_tryout_transfer": "Перенос пробной выдачи",
        "cancel_transfer": "Отменить передачу",  # NATIVE-READ
        "cancel_transfer_text": "Бутыли вернутся в рейс водителя {{name}}. Оба водителя получат сообщение.",  # NATIVE-READ
        "transfer_cancelled": "Передача отменена",  # NATIVE-READ
        "office_cancelled": "Отменено офисом",  # NATIVE-READ
        "office_cancelled_by": "Отменил офис: {{name}}. {{reason}}",  # NATIVE-READ
        "transfer_not_pending": "Эта передача больше не ожидает ответа. Список обновлён.",  # NATIVE-READ
        "take_off_trip": "Снять с рейса",  # NATIVE-READ
        "take_off_trip_text": "{{name}} больше не едет в этом рейсе. Рейс остаётся открытым.",  # NATIVE-READ
        "taken_off_trip": "Снят с рейса",  # NATIVE-READ
        "take_off_has_stops": "У этого водителя в пути заказов: {{n}}. Сначала завершите их или передайте другому водителю.",  # NATIVE-READ
        "take_off_not_member": "Этого водителя уже нет в этом рейсе",  # NATIVE-READ
    },
}


def seed_ui_bottle_tracking_translations(user_id: int | None = None) -> None:
    """Upsert the ui_bottle_tracking admin-UI translations (idempotent)."""
    AdminUiTranslationService.seed_namespace(
        UI_BOTTLE_TRACKING_NAMESPACE, UI_BOTTLE_TRACKING_TRANSLATIONS, user_id=user_id
    )


def main() -> None:
    app = create_app()
    with app.app_context():
        seed_ui_bottle_tracking_translations()
        total = len(UI_BOTTLE_TRACKING_TRANSLATIONS["en"])
        print(f"Seeded {total} ui_bottle_tracking translation rows (x3 languages).")


if __name__ == "__main__":
    main()
