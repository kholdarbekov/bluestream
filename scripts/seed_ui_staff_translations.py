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
        # What a role save answered (the Roles tab of StaffManagement.js, the operator form) and the role names it
        # lists. The names are read as `t('staff:' + role)` with no fallback, like `sales_agent`.
        "roles_updated": "Roles updated",
        "roles_partly_updated": "Saved, but these roles stay: {{roles}}. They cannot be taken away here.",
        "roles_not_changed_kept": "Nothing changed. These roles cannot be taken away here: {{roles}}",
        "roles_not_changed": "Nothing changed",
        "select_role": "Choose at least one role",
        "delivery_driver": "Driver",
        "operator": "Operator",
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
        "roles_updated": "Rollar yangilandi",  # NATIVE-READ
        "roles_partly_updated": "Saqlandi, lekin bu rollar qoladi: {{roles}}. Ularni bu yerda olib bo'lmaydi.",  # NATIVE-READ
        "roles_not_changed_kept": "Hech narsa o'zgarmadi. Bu rollarni bu yerda olib bo'lmaydi: {{roles}}",  # NATIVE-READ
        "roles_not_changed": "Hech narsa o'zgarmadi",  # NATIVE-READ
        "select_role": "Kamida bitta rol tanlang",  # NATIVE-READ
        "delivery_driver": "Haydovchi",  # NATIVE-READ
        "operator": "Operator",  # NATIVE-READ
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
        "roles_updated": "Роли обновлены",  # NATIVE-READ
        "roles_partly_updated": "Сохранено, но эти роли остаются: {{roles}}. Здесь их убрать нельзя.",  # NATIVE-READ
        "roles_not_changed_kept": "Ничего не изменилось. Эти роли здесь убрать нельзя: {{roles}}",  # NATIVE-READ
        "roles_not_changed": "Ничего не изменилось",  # NATIVE-READ
        "select_role": "Выберите хотя бы одну роль",  # NATIVE-READ
        "delivery_driver": "Водитель",  # NATIVE-READ
        "operator": "Оператор",  # NATIVE-READ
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
