#!/usr/bin/env python3
"""
Seed staff bot translations into the database.

This script:
1. Collects literal i18n keys used in staff_bot code.
2. Adds dynamic key families used via f-strings.
3. Upserts translations with category='staff_bot' for en/uz/ru.
"""

import re
import sys
from pathlib import Path
from typing import Dict, Optional, Set

# Match existing project seeding scripts.
sys.path.insert(0, '/app')

from business_app import create_app, db  # noqa: E402
from business_app.models.translation import Translation  # noqa: E402
from shared.staff_constants import (  # noqa: E402
    DRIVER_EXPENSE_CATEGORIES,
    DRIVER_EXPENSE_EVENTS,
    DRIVER_EXPENSE_STATUSES,
    FAILED_DELIVERY_REASONS,
    RECONCILIATION_RISK_FLAGS,
    SALES_EVENTS,
    SALES_PAY_DIFFERENCE_CAUSES,
    SALES_PAY_LEDGER_KINDS,
    SALES_PAY_PENALTY_STATUSES,
    SALES_PAY_PERIOD_STATUSES,
    SALES_PAY_PIPELINE_WAITING,
    SALES_PAY_REVERSAL_CAUSES,
    STAFF_BOT_ROLES,
    STOCK_COPY_FAMILIES,
    STOCK_EVENT_KEYS,
    STOCK_TRANSFER_CANCELLED_BY_OFFICE_KEY,
    STOCK_UNKNOWN_LINE_FAMILIES,
)
from shared.enums import (  # noqa: E402
    DeliveryStatus,
    DriverBottleSessionStatus,
    DriverCashSessionStatus,
    OrderStatus,
    PaymentMethod,
)


LANGUAGES = ("en", "uz", "ru")

RU_ALLOWED_LATIN_TOKENS = ("BlueStream", "Payme", "Click", "UZS", "API", "COD")


# Curated high-value strings.
STAFF_TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "staff.menu.title": {
        "en": "Staff Bot - Main Menu",
        "uz": "Xodimlar boti - Asosiy menyu",
        "ru": "Бот сотрудников Aqua Element - Главное меню",
    },
    "staff.menu.share_location": {
        "en": "My location",
        "uz": "Joylashuvim",
        "ru": "Моё местоположение",
    },
    "staff.menu.new_orders": {
        "en": "New Orders",
        "uz": "Yangi buyurtmalar",
        "ru": "Новые заказы",
    },
    "staff.menu.my_outlets": {
        "en": "My outlets",
        "uz": "Mening savdo nuqtalarim",
        "ru": "Мои точки",
    },
    "staff.menu.new_outlet": {
        "en": "New outlet",
        "uz": "Yangi savdo nuqtasi",
        "ru": "Новая точка",
    },
    "staff.menu.redispatch_failed": {
        "en": "Failed deliveries",
        "uz": "Muvaffaqiyatsiz yetkazishlar",
        "ru": "Неудачные доставки",
    },
    "staff.redispatch.title": {
        "en": "Failed deliveries — waiting for a new date",
        "uz": "Muvaffaqiyatsiz yetkazishlar — yangi sana kutilmoqda",
        "ru": "Неудачные доставки — ждут новой даты",
    },
    "staff.redispatch.pick": {
        "en": "Pick a new delivery date for each order below:",
        "uz": "Quyidagi har bir buyurtma uchun yangi yetkazish sanasini tanlang:",
        "ru": "Выберите новую дату доставки для каждого заказа ниже:",
    },
    # The list is capped (F9); this says how many it left out.
    "staff.redispatch.showing": {
        "en": "Showing the {shown} most recent of {total}.",
        "uz": "Jami {total} tadan eng so'nggi {shown} tasi ko'rsatilmoqda.",
        "ru": "Показаны {shown} последних из {total}.",
    },
    "staff.redispatch.driver": {
        "en": "Driver",
        "uz": "Haydovchi",
        "ru": "Водитель",
    },
    "staff.redispatch.failed_at": {
        "en": "Failed at",
        "uz": "Muvaffaqiyatsiz bo'lgan vaqt",
        "ru": "Время неудачи",
    },
    "staff.redispatch.none": {
        "en": "No failed deliveries are waiting for a new date.",
        "uz": "Yangi sanani kutayotgan muvaffaqiyatsiz yetkazishlar yo‘q.",
        "ru": "Нет неудачных доставок, ожидающих новой даты.",
    },
    "staff.redispatch.button": {
        "en": "Pick a new date",
        "uz": "Yangi sana tanlash",
        "ru": "Выбрать новую дату",
    },
    # The failure alert's second button (F7): the whole list, below the alert.
    "staff.redispatch.all_failed": {
        "en": "All failed deliveries",
        "uz": "Barcha muvaffaqiyatsiz yetkazishlar",
        "ru": "Все неудачные доставки",
    },
    # The date step (F12). Today/Tomorrow carry the day, dd.mm, after them.
    "staff.redispatch.today": {
        "en": "Today",
        "uz": "Bugun",
        "ru": "Сегодня",
    },
    "staff.redispatch.tomorrow": {
        "en": "Tomorrow",
        "uz": "Ertaga",
        "ru": "Завтра",
    },
    "staff.redispatch.pick_day": {
        "en": "Pick a day",
        "uz": "Kunni tanlash",
        "ru": "Выбрать день",
    },
    # The short notice Telegram shows while the day grid opens.
    "staff.redispatch.pick_day_prompt": {
        "en": "Pick the new delivery day",
        "uz": "Yangi yetkazish kunini tanlang",
        "ru": "Выберите новый день доставки",
    },
    "staff.redispatch.back": {
        "en": "Back",
        "uz": "Orqaga",
        "ru": "Назад",
    },
    "staff.redispatch.attempts": {
        "en": "Attempts",
        "uz": "Urinishlar",
        "ru": "Попытки",
    },
    # The success reply (F12): the day it landed on ({date}, dd.mm), then one of
    # the next two lines, then the customer line.
    "staff.redispatch.success": {
        "en": "Rescheduled to {date}.",
        "uz": "Yetkazish {date} sanasiga ko'chirildi.",
        "ru": "Доставка перенесена на {date}.",
    },
    # Held until its day's first shift (R25, amended by F12): {date} is dd.mm,
    # {time} the local HH:MM.
    "staff.redispatch.success_held": {
        "en": "Drivers will see it on {date} from {time}.",
        "uz": "Haydovchilar uni {date} kuni soat {time} dan boshlab ko'radi.",
        "ru": "Водители увидят её {date} с {time}.",
    },
    "staff.redispatch.success_in_pool": {
        "en": "Back in today's pool.",
        "uz": "Bugungi havzaga qaytdi.",
        "ru": "Снова в сегодняшнем пуле.",
    },
    # The customer line: the admin modal's three-way rule.
    "staff.redispatch.customer_notified_telegram": {
        "en": "Customer notified in Telegram.",
        "uz": "Mijozga Telegram orqali xabar berildi.",
        "ru": "Клиент уведомлён в Телеграме.",
    },
    "staff.redispatch.customer_notified_email": {
        "en": "Customer notified by email.",
        "uz": "Mijozga elektron pochta orqali xabar berildi.",
        "ru": "Клиент уведомлён по электронной почте.",
    },
    "staff.redispatch.customer_unreachable": {
        "en": "The customer can't be notified automatically. Contact them yourself.",
        "uz": "Mijozga avtomatik xabar berib bo'lmaydi. U bilan o'zingiz bog'laning.",
        "ru": "Клиента нельзя уведомить автоматически. Свяжитесь с ним сами.",
    },
    "staff.menu.new_orders_view": {
        "en": "New Orders (View)",
        "uz": "Yangi buyurtmalar (Korish)",
        "ru": "Новые заказы (просмотр)",
    },
    "staff.menu.active_deliveries": {
        "en": "Orders assigned to me",
        "uz": "Menga biriktirilgan buyurtmalar",
        "ru": "Заказы, назначенные мне",
    },
    "staff.menu.delivery_history": {
        "en": "Delivery History",
        "uz": "Yetkazish tarixi",
        "ru": "История доставок",
    },
    "staff.menu.tryout_tasks": {
        "en": "Try-out Tasks",
        "uz": "Sinov vazifalari",
        "ru": "Задачи по пробным выдачам",
    },
    "staff.menu.create_tryout_now": {
        "en": "Create Try-out Now",
        "uz": "Hozir sinov yaratish",
        "ru": "Создать пробную выдачу",
    },
    "staff.menu.active_tryouts": {
        "en": "Active Try-outs",
        "uz": "Faol sinovlar",
        "ru": "Активные пробные выдачи",
    },
    "staff.menu.my_stats": {
        "en": "My Stats",
        "uz": "Mening statistikam",
        "ru": "Моя статистика",
    },
    "staff.menu.cash_reconciliation": {
        "en": "Cash Reconciliation",
        "uz": "Naqd pul hisobini solishtirish",
        "ru": "Сверка наличных",
    },
    "staff.menu.create_client": {
        "en": "Create Client",
        "uz": "Mijoz yaratish",
        "ru": "Создать клиента",
    },
    "staff.menu.create_order": {
        "en": "Create Order",
        "uz": "Buyurtma yaratish",
        "ru": "Создать заказ",
    },
    "staff.menu.search_client": {
        "en": "Search Client",
        "uz": "Mijoz qidirish",
        "ru": "Поиск клиента",
    },
    "staff.menu.recent_orders": {
        "en": "Recent Orders",
        "uz": "Songgi buyurtmalar",
        "ru": "Последние заказы",
    },
    "staff.menu.profile": {
        "en": "Profile",
        "uz": "Profil",
        "ru": "Профиль",
    },
    "staff.menu.settings": {
        "en": "Settings",
        "uz": "Sozlamalar",
        "ru": "Настройки",
    },
    "staff.menu.help": {
        "en": "Help",
        "uz": "Yordam",
        "ru": "Помощь",
    },
    "staff.menu.tryouts": {
        "en": "Try-outs",
        "uz": "Sinovlar",
        "ru": "Пробные выдачи",
    },
    "staff.menu.cash": {
        "en": "Cash",
        "uz": "Naqd pul",
        "ru": "Наличные",
    },
    "staff.menu.collect_cod_debt": {
        "en": "Collect COD Debt",
        "uz": "Qarzni yigish",
        "ru": "Сбор долга",
    },
    "staff.tryouts.hub_title": {
        "en": "Try-outs",
        "uz": "Sinovlar",
        "ru": "Пробные выдачи",
    },
    "staff.tryouts.create": {
        "en": "Create Try-out",
        "uz": "Sinov yaratish",
        "ru": "Создать пробную выдачу",
    },
    "staff.cash.hub_title": {
        "en": "Cash",
        "uz": "Naqd pul",
        "ru": "Наличные",
    },
    "staff.profile.view_stats": {
        "en": "My Stats",
        "uz": "Mening statistikam",
        "ru": "Моя статистика",
    },
    "staff.profile.view_history": {
        "en": "Delivery History",
        "uz": "Yetkazish tarixi",
        "ru": "История доставок",
    },
    "staff.profile.view_recent_orders": {
        "en": "Recent Orders",
        "uz": "Songgi buyurtmalar",
        "ru": "Последние заказы",
    },
    "staff.operator.pool_title": {
        "en": "Order Pool (View Only)",
        "uz": "Buyurtmalar havzasi (Faqat korish)",
        "ru": "Список заказов (только просмотр)",
    },
    "staff.operator.assigned_to": {
        "en": "Assigned To",
        "uz": "Biriktirilgan",
        "ru": "Назначен",
    },
    "staff.operator.address": {
        "en": "Address",
        "uz": "Manzil",
        "ru": "Адрес",
    },
    "staff.operator.payment_cash": {
        "en": "Cash",
        "uz": "Naqd pul",
        "ru": "Наличные",
    },
    "staff.operator.payment_payme": {
        "en": "Payme",
        "uz": "Payme",
        "ru": "Payme",
    },
    "staff.operator.payment_click": {
        "en": "Click",
        "uz": "Click",
        "ru": "Click",
    },
    "staff.operator.payment_business_account": {
        "en": "Business Account",
        "uz": "Hisob raqami orqali",
        "ru": "Безналичный счёт",
    },
    "staff.operator.cod_restricted": {
        "en": "Cash on delivery is unavailable for this customer until earlier COD debts are settled.",
        "uz": "Avvalgi qarzlari yopilmaguncha bu mijoz uchun yetkazib berishda naqd tolov mavjud emas.",
        "ru": "Оплата наличными при доставке недоступна для этого клиента, пока не будут погашены прежние долги.",
    },
    "staff.operator.payment_unavailable": {
        "en": "This payment method is not available for the selected customer.",
        "uz": "Tanlangan mijoz uchun bu tolov usuli mavjud emas.",
        "ru": "Этот способ оплаты недоступен для выбранного клиента.",
    },
    # A geocoder OUTAGE on a typed address (5xx / transport), not "no such
    # address": the pin step needs no lookup, so it points there.
    "staff.operator.geocoder_down_use_pin": {
        "en": "The address lookup isn't working right now. Send the location pin instead — it doesn't need the lookup.",
        "uz": "Manzil qidirish hozir ishlamayapti. Uning o'rniga joylashuv pinini yuboring — unga qidiruv kerak emas.",
        "ru": "Поиск адреса сейчас не работает. Отправьте геометку — ей поиск не нужен.",
    },
    # The client search list is cut at ten cards; its one trailing message says so (button audit B-35).
    "staff.operator.showing_n_of_total": {
        "en": "Showing {shown} of {total}. Type a longer name or the phone to narrow the search.",
        "uz": "{total} tadan {shown} tasi ko'rsatilmoqda. Qidiruvni toraytirish uchun ismni to'liqroq yoki telefonni yozing.",  # NATIVE-READ
        "ru": "Показано {shown} из {total}. Чтобы сузить поиск, введите имя полнее или телефон.",  # NATIVE-READ
    },
    # Why a client card has no 📦 Create order for: the backend's `phone_order_blocked_reason` (button audit B-36).
    # The call site prefixes ⚠️.
    "staff.operator.phone_order_blocked.entity_subtype_unassigned": {
        "en": "No order can be placed for this client yet: ask an admin to set the customer type.",
        "uz": "Bu mijozga hozircha buyurtma berib bo'lmaydi: adminga mijoz turini belgilashni so'rang.",  # NATIVE-READ
        "ru": "Для этого клиента пока нельзя оформить заказ: попросите администратора указать тип клиента.",  # NATIVE-READ
    },
    # A `phone_order_blocked_reason` this bot has no copy for (a reason added to the backend later).
    "staff.operator.phone_order_blocked_generic": {
        "en": "No order can be placed for this client yet: ask an admin why.",
        "uz": "Bu mijozga hozircha buyurtma berib bo'lmaydi: sababini admindan so'rang.",  # NATIVE-READ
        "ru": "Для этого клиента пока нельзя оформить заказ: уточните причину у администратора.",  # NATIVE-READ
    },
    "staff.back": {"en": "Back", "uz": "Orqaga", "ru": "Назад"},
    "staff.confirm": {"en": "Confirm", "uz": "Tasdiqlash", "ru": "Подтвердить"},
    "staff.cancel": {"en": "Cancel", "uz": "Bekor qilish", "ru": "Отмена"},
    "staff.cancelled": {"en": "Cancelled", "uz": "Bekor qilindi", "ru": "Отменено"},
    "staff.yes": {"en": "Yes", "uz": "Ha", "ru": "Да"},
    "staff.no": {"en": "No", "uz": "Yoq", "ru": "Нет"},
    "staff.page": {"en": "Page", "uz": "Sahifa", "ru": "Страница"},
    "staff.common.not_available": {
        "en": "N/A",
        "uz": "Mavjud emas",
        "ru": "Недоступно",
    },
    # Placeholders for records the API returned without a display name/time.
    # These used to be bare English literals (`or 'Driver'`, `or 'unknown time'`)
    # inside button labels and message bodies.
    "staff.common.unknown_driver": {
        "en": "Driver",
        "uz": "Haydovchi",
        "ru": "Водитель",
    },
    "staff.common.driver_number": {
        "en": "Driver #{driver_id}",
        "uz": "Haydovchi #{driver_id}",
        "ru": "Водитель №{driver_id}",
    },
    "staff.common.unknown_time": {
        "en": "unknown time",
        "uz": "vaqti nomalum",
        "ru": "время неизвестно",
    },
    # One inbox row per pending transfer: who sent it, then every line as declared (`format_transfer_lines`), then
    # the transfer's first eight characters (spec 2026-11-25 §7.1 "Receive").
    "staff.delivery.pending_transfer_lines_line": {
        "en": "📥 {sender} sent you: {lines} [#{ref}]",
        "uz": "📥 {sender} sizga yubordi: {lines} [#{ref}]",  # NATIVE-READ
        "ru": "📥 {sender} передал вам: {lines} [#{ref}]",  # NATIVE-READ
    },
    "staff.tryout.default_label": {
        "en": "Try-out",
        "uz": "Sinov",
        "ru": "Пробная",
    },
    "staff.currency.uzs": {
        "en": "UZS",
        "uz": "som",
        "ru": "сум",
    },
    "staff.unit.minutes": {
        "en": "min",
        "uz": "daq",
        "ru": "мин",
    },
    "staff.error_occurred": {
        "en": "An error occurred. Please try again.",
        "uz": "Xatolik yuz berdi. Qayta urinib koring.",
        "ru": "Произошла ошибка. Попробуйте снова.",
    },
    "staff.session_expired": {
        "en": "Session expired. Please login again.",
        "uz": "Sessiya tugadi. Qayta kiring.",
        "ru": "Сессия истекла. Войдите снова.",
    },
    # The staff role is gone, so "login again" can never work (`staff_bot/utils/auth_refusals.py::SESSION_ENDING_COPY`).
    "staff.no_longer_staff": {
        "en": "You no longer have staff access.",
        "uz": "Sizda endi xodimlar botiga kirish huquqi yo'q.",  # NATIVE-READ
        "ru": "У вас больше нет доступа к боту сотрудников.",  # NATIVE-READ
    },
    # A promotion to admin disconnected this Telegram from the account (`StaffService.set_account_role`); the bot clears
    # the chat as for a removal (`staff_bot/webhook_server.py::staff_access_ended_handler`, reason `promoted`).
    "staff.telegram_disconnected": {
        "en": "Your account is now an admin account, so this chat is disconnected from it. Ask an admin for a new invite link if you still need the staff bot.",
        "uz": "Hisobingiz endi administrator hisobi, shuning uchun bu chat undan uzildi. Xodimlar boti hali ham kerak bo'lsa, administratordan yangi taklif havolasini so'rang.",  # NATIVE-READ
        "ru": "Ваша учётная запись теперь учётная запись администратора, поэтому этот чат от неё отключён. Если бот сотрудников вам всё ещё нужен, попросите у администратора новую ссылку-приглашение.",  # NATIVE-READ
    },
    "staff.unauthorized": {
        "en": "You are not allowed to perform this action.",
        "uz": "Bu amal uchun sizda ruxsat yoq.",
        "ru": "У вас нет прав для этого действия.",
    },
    "staff.select_language": {
        "en": "Select language",
        "uz": "Tilni tanlang",
        "ru": "Выберите язык",
    },
    "staff.language_changed": {
        "en": "Language updated.",
        "uz": "Til yangilandi.",
        "ru": "Язык обновлен.",
    },
    "staff.welcome_intro": {
        "en": "Welcome to Aqua Element Staff Bot!\n\nPlease select your language:",
        "uz": "Aqua Element xodimlar botiga xush kelibsiz!\n\nIltimos, tilni tanlang:",
        "ru": "Добро пожаловать в бот сотрудников Aqua Element!\n\nПожалуйста, выберите язык:",
    },
    "staff.notification.new_order": {
        "en": "New order available!",
        "uz": "Yangi buyurtma mavjud!",
        "ru": "Доступен новый заказ!",
    },
    "staff.notification.order_cancelled": {
        "en": "Order #{number} was cancelled.",
        "uz": "#{number} buyurtma bekor qilindi.",
        "ru": "Заказ #{number} отменен.",
    },
    # Sales module (Task 10): the agent's approval outcome, the operators'
    # "new outlet waiting" ping, and the two deep-link buttons. The
    # `staff.sales.notify.{event}` family is built by f-string in
    # webhook_server.sales_event_handler, so it is also registered in
    # _add_dynamic_keys below (and its twin in staff_bot/i18n.py): a literal
    # regex cannot see it, and /health would otherwise never notice a gap.
    "staff.sales.notify.outlet_approved": {
        "en": "✅ Outlet <b>{outlet_name}</b> has been activated. You can now place orders for it.",
        "uz": "✅ <b>{outlet_name}</b> savdo nuqtasi faollashtirildi. Endi unga buyurtma bera olasiz.",
        "ru": "✅ Торговая точка <b>{outlet_name}</b> активирована. Теперь можно оформлять для неё заказы.",
    },
    "staff.sales.notify.outlet_rejected": {
        "en": "❌ Activation of <b>{outlet_name}</b> was declined: {reason}",
        "uz": "❌ <b>{outlet_name}</b> faollashtirish rad etildi: {reason}",
        "ru": "❌ Активация <b>{outlet_name}</b> отклонена: {reason}",
    },
    "staff.sales.notify.activation_requested": {
        "en": "🆕 New outlet awaiting activation: <b>{outlet_name}</b>",
        "uz": "🆕 Faollashtirishni kutayotgan yangi savdo nuqtasi: <b>{outlet_name}</b>",
        "ru": "🆕 Новая торговая точка ждёт активации: <b>{outlet_name}</b>",
    },
    "staff.sales.notify.open_outlet": {
        "en": "Open outlet",
        "uz": "Savdo nuqtasini ochish",
        "ru": "Открыть точку",
    },
    "staff.sales.notify.open_requests": {
        "en": "Activation requests",
        "uz": "Faollashtirish so'rovlari",
        "ru": "Заявки на активацию",
    },
    # The store's answer to an agent order (phase 2a). Explicit rows rather
    # than SALES_TEXT_TRANSLATIONS suffixes for the same reason as the four
    # above: `_curated_value` consults STAFF_TRANSLATIONS first, and these
    # carry HTML the suffix catalog does not.
    #
    # Ruling 19's carve-out lives here: the webhook passes `outlet_name`,
    # `order_number` and `reason` to BOTH events, and the copy is what decides
    # which of them an agent reads. A confirmation has no reason, so it must
    # not carry `{reason}` -- it would print "None" on the happy path.
    "staff.sales.notify.agent_order_confirmed": {
        "en": "✅ <b>{outlet_name}</b> confirmed order {order_number}.",
        "uz": "✅ <b>{outlet_name}</b> {order_number} buyurtmasini tasdiqladi.",
        "ru": "✅ <b>{outlet_name}</b> подтвердила заказ {order_number}.",
    },
    # A separate SENTENCE for the reason, not a `: {reason}` clause. The
    # customer bot's Decline button posts no reason at all
    # (`respond_agent_order` omits the field), so `AgentOrderConfirmationService
    # .respond` pushes `reason: None` on EVERY real decline and the handler
    # renders `{reason}` as ''. A colon form would therefore end every single
    # one of these messages on a dangling ":" -- the empty case is the normal
    # case here, not the edge.
    "staff.sales.notify.agent_order_declined": {
        "en": "❌ <b>{outlet_name}</b> declined order {order_number}. {reason}",
        "uz": "❌ <b>{outlet_name}</b> {order_number} buyurtmasini rad etdi. {reason}",
        "ru": "❌ <b>{outlet_name}</b> отклонила заказ {order_number}. {reason}",
    },
    # A manager's decision on an agent's second order of the day at one outlet (compensation spec
    # C14, §7.6). Rendered by the webhook's generic branch, so the glyph stays in the row like its
    # two siblings above (§8.5). A reject always carries the manager's reason
    # (`OrderService.require_admin_reason` refuses a blank one), so the colon form never dangles.
    "staff.sales.notify.agent_order_approved": {
        "en": "✅ Order {order_number} for <b>{outlet_name}</b> was approved and is in the delivery queue.",
        "uz": "✅ <b>{outlet_name}</b> uchun {order_number} buyurtmasi tasdiqlandi va yetkazish navbatida.",
        "ru": "✅ Заказ {order_number} для <b>{outlet_name}</b> одобрен и стоит в очереди на доставку.",
    },
    "staff.sales.notify.agent_order_rejected": {
        "en": "❌ Order {order_number} for <b>{outlet_name}</b> was not approved and is cancelled. Reason: {reason}",
        "uz": "❌ <b>{outlet_name}</b> uchun {order_number} buyurtmasi tasdiqlanmadi va bekor qilindi. Sabab: {reason}",
        "ru": "❌ Заказ {order_number} для <b>{outlet_name}</b> не одобрен и отменён. Причина: {reason}",
    },
    # The morning digest's header line (phase 2b), seeded in its FINAL copy so
    # this row has exactly one owner: Task 8 renders it and does not reseed it.
    # It carries `<b>` like its two order siblings, and exactly ONE replacement
    # field — `{date}`, the agent's own local day, already formatted by the bot.
    # No outlet name and no reason: the sections beneath it (due / overdue /
    # unvisited / open visit) are the bot's own keys, built from the backend's
    # structured payload.
    #
    # A second field here would be an English leak nothing else can see:
    # `render_translation` degrades a template with an unfilled field to the
    # humanised English key, in every language. For the same reason, Task 8's
    # dedicated digest branch must land before beat is ever restarted — the
    # generic `sales_event_handler` fills only `outlet_name`/`reason`/
    # `order_number` and would degrade this row too -- the deploy ordering
    # Task 9's runbook states.
    "staff.sales.notify.morning_digest": {
        "en": "📋 <b>Your day — {date}</b>",
        "uz": "📋 <b>Bugungi ishingiz — {date}</b>",
        "ru": "📋 <b>Ваш день — {date}</b>",
    },
    # The two pay pushes' headlines (compensation spec §7.5, §8.2). Words only, `<b>` around
    # the whole headline (§8.5): the pay renderer adds the glyph and every figure line in
    # code. The approval row carries exactly ONE field, the statement's month, already
    # formatted by the bot. Until the dedicated renderers land in `webhook_server`, the
    # generic `sales_event_handler` branch prints these rows and cannot fill `{month}`, so
    # the pay pushes must not reach an agent before those renderers ship.
    "staff.sales.notify.pay_penalty_confirmed": {
        "en": "<b>Penalty confirmed</b>",
        "uz": "<b>Jarima tasdiqlandi</b>",
        "ru": "<b>Штраф подтверждён</b>",
    },
    "staff.sales.notify.pay_statement_approved": {
        "en": "<b>Pay for {month} is approved</b>",
        "uz": "<b>{month} uchun ish haqi tasdiqlandi</b>",
        "ru": "<b>Оплата за {month} утверждена</b>",
    },
    # The rest of the two pay pushes (compensation spec §7.5, §8.2). The shadow headline is a
    # LITERAL key in the approval renderer, never a member of the event family. The labels
    # are bare: the renderer adds the value after ": ", and the glyphs in code (§8.5).
    "staff.sales.notify.pay_statement_approved_shadow": {
        "en": "<b>Trial statement for {month} is approved (not paid)</b>",
        "uz": "<b>{month} uchun sinov hisob-kitobi tasdiqlandi (to'lanmaydi)</b>",
        "ru": "<b>Пробный расчёт за {month} утверждён (не выплачивается)</b>",
    },
    "staff.sales.notify.penalty_type": {"en": "Type", "uz": "Turi", "ru": "Тип"},
    "staff.sales.notify.penalty_date": {"en": "Date", "uz": "Sana", "ru": "Дата"},
    "staff.sales.notify.penalty_amount": {"en": "Amount", "uz": "Summa", "ru": "Сумма"},
    "staff.sales.notify.counts_in": {"en": "Counts in {month}", "uz": "{month} hisobiga kiradi", "ru": "Учитывается в {month}"},
    "staff.sales.notify.late": {"en": "late", "uz": "kechikkan", "ru": "с опозданием"},
    "staff.sales.notify.open_earnings": {"en": "Open my earnings", "uz": "Daromadimni ochish", "ru": "Открыть мой заработок"},
    # Rendered by the BACKEND (NotificationService in-app subject), not the bot;
    # seeded here too because both seeders upsert the same `translations` table
    # by key and backend get_translation reads it regardless of category.
    "staff.notification.subject.outlet_activation_requested": {
        "en": "Outlet activation requested",
        "uz": "Savdo nuqtasini faollashtirish so'rovi",
        "ru": "Заявка на активацию точки",
    },
    # The "Address changed" alert (spec 2026-10-18-admin-order-address-change, D7), sent to the
    # driver holding the stop by `webhook_server.order_address_changed_handler`. `{old}` and
    # `{new}` arrive HTML-escaped; `{old}` is "—" for a legacy order that had no address.
    "staff.notification.order_address_changed": {
        "en": "📍 Order {number}: the delivery address changed.\nWas: {old}\nNow: {new}",
        "uz": "📍 {number}-buyurtma: yetkazib berish manzili o'zgardi.\nOldin: {old}\nEndi: {new}",
        "ru": "📍 Заказ {number}: адрес доставки изменён.\nБыло: {old}\nСтало: {new}",
    },
    # The pin-moved alert: the same driver message when the payload carries `pin_moved_m` (a pin move, by an admin
    # or a customer, so the copy never says who moved it). `{distance}` is whole metres; `{new}` is HTML-escaped.
    # It quotes the alert's own maps button (`staff.delivery.open_maps`, first row of
    # `DeliveryKeyboards.address_changed_actions`) as seeded in each language. uz/ru NATIVE-READ.
    "staff.notification.order_address_pin_moved": {
        "en": (
            "📍 Order {number}: the map pin of this address was moved (~{distance} m). "
            "Tap “Open Maps” for the new point.\n{new}"
        ),
        "uz": (
            "📍 {number}-buyurtma: manzil nuqtasi ko'chirildi (~{distance} m). "
            "Yangi nuqta uchun «Xaritani ochish» tugmasini bosing.\n{new}"
        ),
        "ru": (
            "📍 Заказ {number}: точка адреса перенесена (~{distance} м). "
            "Новая точка — по кнопке «Открыть карты».\n{new}"
        ),
    },
    # The failed-delivery alert (spec 2026-09-25-failed-delivery-awaits-new-date §4.1, F7),
    # sent to operators, admins and managers by `webhook_server._render_delivery_failed_alert`.
    # `{reason}` arrives already translated from the failure-reason family; `{name}` is the
    # driver the delivery failed with. The admin hint quotes the admin UI's own labels (the
    # Orders menu and its "Delivery failed" filter toggle), so it changes when they do.
    "staff.notification.delivery_failed": {
        "en": "Delivery failed: order #{number} needs a new date",
        "uz": "Yetkazib berilmadi: #{number} buyurtmaga yangi sana kerak",
        "ru": "Доставка не удалась: заказу #{number} нужна новая дата",
    },
    "staff.notification.delivery_failed_reason": {
        "en": "Reason: {reason}",
        "uz": "Sabab: {reason}",
        "ru": "Причина: {reason}",
    },
    "staff.notification.delivery_failed_driver": {
        "en": "Driver: {name}",
        "uz": "Haydovchi: {name}",
        "ru": "Водитель: {name}",
    },
    "staff.notification.delivery_failed_attempt": {
        "en": "Attempt: {count}",
        "uz": "Urinish: {count}",
        "ru": "Попытка: {count}",
    },
    "staff.notification.delivery_failed_admin_hint": {
        "en": 'Set a new date in Admin → Orders → "Delivery failed".',
        "uz": 'Yangi sanani belgilang: Admin panel → Buyurtmalar → "Yetkazib berilmadi".',
        "ru": "Назначьте новую дату: Админ-панель → Заказы → «Доставка не удалась».",
    },
    "staff.delivery.next_stop": {
        "en": "Next stop",
        "uz": "Keyingi manzil",
        "ru": "Следующая остановка",
    },
    "staff.delivery.eta_minutes": {
        "en": "ETA: {minutes} min",
        "uz": "Borish vaqti: {minutes} daq",
        "ru": "Прибытие: {minutes} мин",
    },
    "staff.delivery.distance_km": {
        "en": "{km} km away",
        "uz": "{km} km uzoqlikda",
        "ru": "{km} км до точки",
    },
    "staff.delivery.optimize_routes_button": {
        "en": "Optimize routes",
        "uz": "Yo'nalishni qayta hisoblash",
        "ru": "Оптимизировать маршрут",
    },
    "staff.delivery.route_updated_toast": {
        "en": "Route updated",
        "uz": "Yo'nalish yangilandi",
        "ru": "Маршрут обновлён",
    },
    "staff.route.locked_by_dispatch": {
        "uz": "🗺 Marshrutingiz dispetcher tomonidan belgilangan, shuning uchun tartib o'zgarmadi.",
        "ru": "🗺 Ваш маршрут задан диспетчером, поэтому порядок не изменился.",
        "en": "🗺 Your route was set by dispatch, so the order is unchanged.",
    },
    "staff.delivery.share_location_prompt": {
        "en": "Tap the button below to share your current location — one tap is enough, you don't need live location. Share again whenever you accept a new order so the route stays accurate.",
        "uz": "Joriy joylashuvingizni yuborish uchun pastdagi tugmani bosing — bir marta bosish yetarli, jonli joylashuv shart emas. Yangi buyurtmani qabul qilganingizda yo'nalish aniq qolishi uchun qaytadan ulashing.",
        "ru": "Нажмите кнопку ниже, чтобы отправить текущую геопозицию — одного нажатия достаточно, живая геопозиция не нужна. Отправляйте снова после принятия каждого нового заказа, чтобы маршрут оставался актуальным.",
    },
    "staff.delivery.share_location_after_accept": {
        "en": "📍 Order accepted! Share your current location now so we can recalculate the optimal route from where you are.",
        "uz": "📍 Buyurtma qabul qilindi! Eng yaxshi yo'nalishni siz turgan joydan qayta hisoblashimiz uchun joriy joylashuvingizni yuboring.",
        "ru": "📍 Заказ принят! Отправьте текущую геопозицию, чтобы мы пересчитали оптимальный маршрут от вашего нынешнего местоположения.",
    },
    "staff.delivery.share_location_button": {
        "en": "Share location",
        "uz": "Joylashuvni yuborish",
        "ru": "Отправить геопозицию",
    },
    "staff.delivery.location_stale_notice": {
        "en": "Share your live location for better suggestions",
        "uz": "Yaxshiroq taklif uchun jonli joylashuvni yoqing",
        "ru": "Включите трансляцию геопозиции для точных подсказок",
    },
    "staff.delivery.location_too_coarse": {
        "en": "Weak GPS signal — your position is too imprecise to re-sort the route. Step outside and share again.",
        "uz": "GPS signali kuchsiz — joylashuvingiz marshrutni qayta tartiblash uchun juda noaniq. Tashqariga chiqib, qaytadan yuboring.",
        "ru": "Слабый сигнал GPS — ваша позиция слишком неточная для пересборки маршрута. Выйдите на улицу и отправьте снова.",
    },
    # Review fix (route-UX plan 2026-08-11, Task 13): this key is now used
    # ONLY for the §7 diversion offer (compute_insertion_cost's old "fits
    # your route, +detour" suggestion was removed). The old "+{km} km,
    # +{minutes} min" wording read as ADDED detour, but for a diversion
    # offer `minutes` is time SAVED by going here first (and `km` is always
    # 0) -- so it told the driver the opposite of the truth. Interim fix:
    # correct the sign, drop the meaningless km figure. Plan 3 restyles this
    # further using the payload's gain_minutes/committed_order_number.
    "staff.delivery.pool_insertion_offer": {
        "en": "Order #{order_no} is right on your way — going there first saves about {minutes} min. Accept?",
        "uz": "#{order_no} buyurtma yo'lingizda — avval o'sha yerga borsangiz, taxminan {minutes} daqiqa yutasiz. Qabul qilasizmi?",
        "ru": "Заказ #{order_no} совсем рядом — если поехать туда сначала, вы сэкономите около {minutes} мин. Принять?",
    },
    "staff.delivery.suggestion_declined": {
        "en": "Suggestion dismissed",
        "uz": "Taklif rad etildi",
        "ru": "Предложение отклонено",
    },
    # Route-UX Plan 3, Task 10: offer-builder SSOT buttons
    # (staff_bot/utils/offers.py). `staff.delivery.accept` was already
    # referenced by several call sites (webhook_server.py, keyboards/delivery.py,
    # flow_state.py) but never actually seeded here — it silently fell back to
    # the humanised key tail ("Accept"), which happened to read fine but was
    # one accidental key-rename away from breaking. Seeding it for real now
    # that offers.py is the single place that reads it.
    "staff.delivery.accept": {
        "en": "Accept",
        "uz": "Qabul qilish",
        "ru": "Принять",
    },
    "staff.delivery.suggestion_declined_button": {
        "en": "Not now",
        "uz": "Hozir emas",
        "ru": "Не сейчас",
    },
    # ---- Phase 3 route card (plan 2026-08-11-route-ux-phase3-route-card) ----
    "staff.route.suggested_next": {
        "en": "SUGGESTED NEXT",
        "uz": "TAVSIYA ETILGAN KEYINGISI",
        "ru": "РЕКОМЕНДУЕМАЯ СЛЕДУЮЩАЯ",
    },
    "staff.route.current_stop": {
        "en": "CURRENT STOP",
        "uz": "JORIY MANZIL",
        "ru": "ТЕКУЩАЯ ОСТАНОВКА",
    },
    "staff.route.card_header": {
        "en": "Stop {current} of {total}",
        "uz": "{total} tadan {current}-manzil",
        "ru": "Остановка {current} из {total}",
    },
    "staff.route.finish_by": {
        "en": "finish ~{time}",
        "uz": "tugash ~{time}",
        "ru": "финиш ~{time}",
    },
    "staff.route.updated_at": {
        "en": "updated {time}",
        "uz": "yangilandi {time}",
        "ru": "обновлено {time}",
    },
    # D13 (2026-12-13): the all-stops view's per-stop arrival, from the backend's
    # planned_arrival_day/at. A "today" stop shows "~HH:MM" (no key); the legend
    # line under the header says those times are estimates.
    "staff.route.arrival_estimate_note": {
        "en": "~ arrival times are estimates",
        "uz": "~ yetib borish vaqtlari taxminiy",
        "ru": "~ время прибытия примерное",
    },
    "staff.route.arrival_tomorrow": {
        "en": "tomorrow",
        "uz": "ertaga",
        "ru": "завтра",
    },
    "staff.route.arrival_later": {
        "en": "later",
        "uz": "keyinroq",
        "ru": "позже",
    },
    "staff.route.all_stops_header": {
        "en": "All stops · {count} remaining",
        "uz": "Barcha manzillar · {count} ta qoldi",
        "ru": "Все остановки · осталось {count}",
    },
    "staff.route.all_stops_button": {
        "en": "All stops ({count})",
        "uz": "Barcha manzillar ({count})",
        "ru": "Все остановки ({count})",
    },
    "staff.route.start_this_stop": {
        "en": "Start this order",
        "uz": "Shu buyurtmani boshlash",
        "ru": "Начать этот заказ",
    },
    "staff.route.open_stop": {
        "en": "Open stop",
        "uz": "Manzilni ochish",
        "ru": "Открыть остановку",
    },
    "staff.route.navigate_all": {
        "en": "Navigate",
        "uz": "Navigatsiya",
        "ru": "Навигация",
    },
    "staff.route.open_route_card": {
        "en": "Open route card",
        "uz": "Marshrut kartasini ochish",
        "ru": "Открыть карту маршрута",
    },
    "staff.route.all_done": {
        "en": "All stops done for now — no active deliveries.",
        "uz": "Hozircha barcha manzillar yakunlandi — faol yetkazishlar yo'q.",
        "ru": "Все остановки выполнены — активных доставок нет.",
    },
    "staff.route.refresh": {
        "en": "Refresh",
        "uz": "Yangilash",
        "ru": "Обновить",
    },
    # Toast on the 🔄 button. Time-only on purpose: the toast is answered
    # BEFORE the backend fetch (callback ids expire in ~10-15s), so a stop
    # count is not known yet. A moving digit is also language-independent,
    # which matters for a trilingual fleet.
    "staff.route.refreshed_toast": {
        "en": "🔄 Updated {time}",
        "uz": "🔄 Yangilandi {time}",
        "ru": "🔄 Обновлено {time}",
    },
    "staff.route.diversion_offer": {
        "en": "📦 Order #{order_no} is close to you.\nGo here first instead of #{committed_no}? (saves ~{minutes} min)",
        "uz": "📦 #{order_no} buyurtma sizga yaqin.\n#{committed_no} o'rniga avval shu yerga borasizmi? (~{minutes} daqiqa tejaladi)",
        "ru": "📦 Заказ #{order_no} рядом с вами.\nПоехать сюда сначала вместо #{committed_no}? (сэкономит ~{minutes} мин)",
    },
    "staff.route.go_here_first": {
        "en": "Go here first",
        "uz": "Avval shu yerga",
        "ru": "Сначала сюда",
    },
    "staff.route.keep_current": {
        "en": "Keep current order",
        "uz": "Joriy tartibda davom etish",
        "ru": "Оставить текущий порядок",
    },
    "staff.delivery.location_required_notice": {
        "en": "Share your location to get the optimal delivery order",
        "uz": "Eng yaxshi yetkazib berish tartibini olish uchun joylashuvingizni yuboring",
        "ru": "Отправьте свою геопозицию, чтобы получить оптимальный порядок доставок",
    },
    "staff.delivery.share_location_first_toast": {
        "en": "Please share your location first — without it we can't compute the route",
        "uz": "Avval joylashuvingizni yuboring — usiz yo'nalishni hisoblay olmaymiz",
        "ru": "Сначала отправьте свою геопозицию — без неё мы не можем рассчитать маршрут",
    },
    "staff.delivery.location_received": {
        "en": "Location received",
        "uz": "Joylashuv qabul qilindi",
        "ru": "Геопозиция получена",
    },
    # The status-step confirm (spec 2026-12-11-driver-status-step-confirmations): the question under the order brief
    # and the ✅ Yes under ⬅️ Back, one pair per confirmed step (`DeliveryKeyboards.STEP_CONFIRM_STATUSES`).
    "staff.delivery.confirm_step.in_transit": {
        "en": "On your way to this customer?",
        "uz": "Shu mijozga yo'lga chiqdingizmi?",
        "ru": "Выехали к этому клиенту?",
    },
    "staff.delivery.confirm_step.arrived": {
        "en": "Arrived at the customer?",
        "uz": "Mijoz manziliga yetib keldingizmi?",
        "ru": "Прибыли к клиенту?",
    },
    "staff.delivery.confirm_step.delivered": {
        "en": "Delivered this order?",
        "uz": "Buyurtma topshirildimi?",
        "ru": "Заказ доставлен?",
    },
    "staff.delivery.confirm_yes.in_transit": {
        "en": "Yes, on my way",
        "uz": "Ha, yo'ldaman",
        "ru": "Да, в пути",
    },
    "staff.delivery.confirm_yes.arrived": {
        "en": "Yes, I've arrived",
        "uz": "Ha, yetib keldim",
        "ru": "Да, прибыл",
    },
    "staff.delivery.confirm_yes.delivered": {
        "en": "Yes, delivered",
        "uz": "Ha, topshirdim",
        "ru": "Да, доставлен",
    },
    "staff.delivery.location_received_short": {
        "en": "Location received",
        "uz": "Joylashuv qabul qilindi",
        "ru": "Местоположение получено",
    },
    "staff.delivery.location_nudge": {
        "en": "Please update your location — tap «{button}» below.",
        "uz": "Joylashuvingizni yangilang — pastdagi «{button}» tugmasini bosing.",
        "ru": "Обновите местоположение — нажмите «{button}» внизу.",
    },
    "staff.delivery.route_recalculated": {
        "en": "Route has been recalculated based on your current position.",
        "uz": "Yo'nalish joriy joylashuvingiz asosida qayta hisoblandi.",
        "ru": "Маршрут пересчитан на основе вашего текущего положения.",
    },
    "staff.delivery.tap_to_see_optimized": {
        "en": "Tap to see the optimized order:",
        "uz": "Optimallashtirilgan tartibni ko'rish uchun bosing:",
        "ru": "Нажмите, чтобы увидеть оптимизированный порядок:",
    },
    "staff.delivery.location_update_failed": {
        "en": "Couldn't save your location, please try again",
        "uz": "Joylashuvingizni saqlay olmadik, qayta urinib ko'ring",
        "ru": "Не удалось сохранить вашу геопозицию, попробуйте ещё раз",
    },
    "staff.delivery.cash_collected_label": {
        "en": "Collected",
        "uz": "Yigildi",
        "ru": "Собрано",
    },
    "staff.delivery.total_label": {
        "en": "Total",
        "uz": "Jami",
        "ru": "Итого",
    },
    "staff.delivery.no_cash_note": {
        "en": "No cash to collect",
        "uz": "Naqd talab qilinmaydi",
        "ru": "Наличные не требуются",
    },
    "staff.delivery.apartment_label": {
        "en": "Apt.",
        "uz": "Xonadon",
        "ru": "Кв.",
    },
    "staff.delivery.floor_label": {
        "en": "Floor",
        "uz": "Qavat",
        "ru": "Этаж",
    },
    "staff.delivery.cash_outstanding_label": {
        "en": "Outstanding",
        "uz": "Qoldiq qarz",
        "ru": "Остаток долга",
    },
    # Delivery-window rendering (scheduled-delivery-orders task 13). The call
    # site builds this key with an f-string
    # (f'staff.delivery.window.{kind}') — a hand-written dynamic key family
    # blinds the /health required-key check (see
    # Translation._add_dynamic_family_keys's docstring for the same failure
    # mode), so all four `kind` values MUST also be listed literally here.
    "staff.delivery.window.anytime": {
        "en": "Anytime today",
        "uz": "Bugun istalgan vaqtda",
        "ru": "Сегодня в любое время",
    },
    "staff.delivery.window.between": {
        "en": "Between {time}",
        "uz": "{time} oralig'ida",
        "ru": "В интервале {time}",
    },
    "staff.delivery.window.until": {
        "en": "Deliver before {time}",
        "uz": "{time} gacha yetkazing",
        "ru": "Доставить до {time}",
    },
    "staff.delivery.window.after": {
        "en": "Deliver after {time}",
        "uz": "{time} dan keyin yetkazing",
        "ru": "Доставить после {time}",
    },
    "staff.delivery.no_cash_collected": {
        "en": "No cash collected",
        "uz": "Naqd pul olinmadi",
        "ru": "Наличные не получены",
    },
    "staff.delivery.enter_no_cash_reason": {
        "en": "Enter why no cash was collected for this delivery.",
        "uz": "Bu yetkazib berishda nima uchun naqd pul olinmaganini kiriting.",
        "ru": "Укажите, почему наличные не были получены по этой доставке.",
    },
    "staff.delivery.enter_partial_cash_reason": {
        "en": "Enter a note explaining the partial cash collection.",
        "uz": "Qisman olingan naqd pul uchun izoh kiriting.",
        "ru": "Укажите примечание по частичному получению наличных.",
    },
    "staff.delivery.note_required": {
        "en": "A note is required for this cash exception.",
        "uz": "Bu naqd pul istisnosi uchun izoh majburiy.",
        "ru": "Для этого исключения по наличным требуется примечание.",
    },
    "staff.delivery.submit_reconciliation": {
        "en": "Submit Reconciliation",
        "uz": "Yarashtiruvni yuborish",
        "ru": "Отправить сверку",
    },
    "staff.delivery.handoff_expected_cash": {
        "en": "Handoff all expected cash",
        "uz": "Kutilgan naqdning hammasini topshirish",
        "ru": "Сдать всю ожидаемую наличность",
    },
    "staff.delivery.edit_reconciliation_cash": {
        "en": "Enter different amount",
        "uz": "Boshqa summani kiritish",
        "ru": "Ввести другую сумму",
    },
    "staff.delivery.enter_declared_cash": {
        "en": "Enter the counted cash amount only if it differs from expected cash.",
        "uz": "Faqat kutilgan naqd puldan farq qilsa, sanalgan summani kiriting.",
        "ru": "Введите пересчитанную сумму только если она отличается от ожидаемой.",
    },
    "staff.delivery.reconciliation_submitted": {
        "en": "Reconciliation submitted.",
        "uz": "Yarashtiruv yuborildi.",
        "ru": "Сверка отправлена.",
    },
    "staff.delivery.handoff_remaining_cash": {
        "en": "Submit remaining {amount}",
        "uz": "Qolgan {amount} ni topshirish",
        "ru": "Сдать оставшиеся {amount}",
    },
    "staff.delivery.remaining_to_submit": {
        "en": "Remaining to submit",
        "uz": "Topshiriladigan qolgan summa",
        "ru": "Осталось сдать",
    },
    # Cash screen with driver expenses (spec 2026-11-17): the two totals and the title after a hand-in
    # that leaves claims waiting for the office.
    "staff.delivery.expenses_approved_label": {
        "en": "Expenses approved",
        "uz": "Tasdiqlangan xarajatlar",  # NATIVE-READ
        "ru": "Утверждённые расходы",  # NATIVE-READ
    },
    "staff.delivery.expenses_waiting_label": {
        "en": "Waiting for approval",
        "uz": "Tasdiq kutilmoqda",  # NATIVE-READ
        "ru": "Ожидают утверждения",  # NATIVE-READ
    },
    "staff.delivery.handed_in_waiting_title": {
        "en": "Handed in. {waiting} waiting for approval",
        "uz": "Topshirildi. {waiting} tasdiq kutmoqda",  # NATIVE-READ
        "ru": "Сдано. {waiting} ожидает утверждения",  # NATIVE-READ
    },
    "staff.delivery.reconciliation_partial_recorded": {
        "en": "Partial handoff recorded. The session stays open until the remaining cash is submitted.",
        "uz": "Qisman topshirish yozib olindi. Qolgan summa topshirilmaguncha sessiya ochiq qoladi.",
        "ru": "Частичная сдача записана. Сессия остаётся открытой, пока не сдадите остаток.",
    },
    "staff.delivery.expected_cash_label": {
        "en": "Expected cash",
        "uz": "Kutilgan naqd pul",
        "ru": "Ожидаемые наличные",
    },
    "staff.delivery.expected_cash_on_hand_label": {
        "en": "Expected cash on hand",
        "uz": "Qo'lda bo'lishi kerak bo'lgan naqd pul",
        "ru": "Ожидаемая сумма на руках",
    },
    "staff.delivery.declared_cash_label": {
        "en": "Declared cash",
        "uz": "Topshirilgan naqd pul",
        "ru": "Заявленные наличные",
    },
    "staff.delivery.cash_variance_label": {
        "en": "Variance",
        "uz": "Farq",
        "ru": "Расхождение",
    },
    "staff.delivery.session_age_days": {
        "en": "Session age: {days} day(s)",
        "uz": "Sessiya yoshi: {days} kun",
        "ru": "Возраст сессии: {days} дн.",
    },
    "staff.delivery.reconciliation_warning_due": {
        "en": "This cash session has been open too long. Please hand off cash when possible.",
        "uz": "Bu naqd sessiya juda uzoq ochiq turibdi. Imkon bo'lsa naqdni topshiring.",
        "ru": "Эта сессия наличных открыта слишком долго. По возможности сдайте наличные.",
    },
    "staff.command.start": {
        "en": "Start bot and authenticate",
        "uz": "Botni ishga tushirish va kirish",
        "ru": "Запустить бота и войти",
    },
    "staff.command.menu": {
        "en": "Show main menu",
        "uz": "Asosiy menyuni korsatish",
        "ru": "Показать главное меню",
    },
    "staff.command.help": {
        "en": "Show help",
        "uz": "Yordamni korsatish",
        "ru": "Показать помощь",
    },
    "staff.command.language": {
        "en": "Change language",
        "uz": "Tilni ozgartirish",
        "ru": "Сменить язык",
    },
    "staff.error.api.validation": {
        "en": "Please check the entered data and try again.",
        "uz": "Kiritilgan malumotlarni tekshirib, qayta urinib koring.",
        "ru": "Проверьте введенные данные и попробуйте снова.",
    },
    "staff.error.api.auth_failed": {
        "en": "Authentication failed. Please login again.",
        "uz": "Autentifikatsiya amalga oshmadi. Qayta kiring.",
        "ru": "Ошибка авторизации. Войдите снова.",
    },
    "staff.error.api.forbidden": {
        "en": "You do not have permission for this action.",
        "uz": "Bu amal uchun sizda ruxsat yoq.",
        "ru": "У вас нет прав для этого действия.",
    },
    "staff.error.api.account_deactivated": {
        "en": "Your delivery account has been deactivated. Please contact your administrator.",
        "uz": "Yetkazib berish hisobingiz faolsizlantirilgan. Iltimos, administrator bilan bog'laning.",
        "ru": "Ваша учётная запись курьера деактивирована. Пожалуйста, свяжитесь с администратором.",
    },
    "staff.error.api.not_found": {
        "en": "Requested data was not found.",
        "uz": "Sorangan malumot topilmadi.",
        "ru": "Запрошенные данные не найдены.",
    },
    "staff.error.api.conflict": {
        "en": "This action cannot be completed because of a conflict.",
        "uz": "Bu amalni bajarib bolmadi, tizimda ziddiyat bor.",
        "ru": "Не удалось выполнить действие из-за конфликта.",
    },
    # Rendered when the place-scope lock ladder times out (BOTTLE_SCOPE_LOCK_TIMEOUT).
    # Says WHY and says RETRY — a driver at the door needs to know the submission
    # was not recorded and that pressing again shortly will work.
    "staff.error.api.scope_busy": {
        "en": "This address is being updated by an administrator right now. Nothing was saved — please try again in a few seconds.",
        "uz": "Bu manzilni hozir administrator tahrirlayapti. Hech narsa saqlanmadi — bir necha soniyadan keyin qayta urinib koring.",
        "ru": "Этот адрес сейчас редактирует администратор. Ничего не сохранено — повторите попытку через несколько секунд.",
    },
    "staff.error.api.invalid_input": {
        "en": "Invalid input. Please correct it and try again.",
        "uz": "Noto'gri malumot kiritildi. Iltimos, tuzatib qayta urinib koring.",
        "ru": "Некорректный ввод. Исправьте и повторите.",
    },
    # Owner ruling 2026-09-24: an untranslated refusal shows the backend's own
    # sentence (staff_bot/utils/api_errors.py::displayable_backend_reason).
    "staff.error.api.backend_reason": {
        "en": "Couldn't complete this: {reason}",
        "uz": "Bajarib bo'lmadi: {reason}",
        "ru": "Не удалось выполнить: {reason}",
    },
    "staff.error.api.bottle_session_required": {
        "en": "You have no open trip. Open a new trip to continue delivering this order.",
        "uz": "Sizda ochiq reys yo'q. Bu buyurtmani davom ettirish uchun yangi reys oching.",  # NATIVE-READ
        "ru": "У вас нет открытого рейса. Откройте новый рейс, чтобы продолжить доставку этого заказа.",  # NATIVE-READ
    },
    # There is no "add bottles to an open session" in the bot: "Log bottles
    # loaded" OPENS a session and refuses while one is open
    # (staff.delivery.bottle_session_already_open). The one real way out is
    # reloading at the warehouse; a transfer is no remedy, because the
    # transfer picker (list_eligible_co_drivers) excludes every driver who
    # already has an open session.
    # Counted in FREE FULL bottles (spec 2026-11-09 A1, A8): full bottles on the
    # truck minus the stops already on their way. Empties never count.
    "staff.error.api.bottle_session_capacity_exceeded": {
        "en": "You don't have enough free full bottles for this order. Return to the warehouse to reload.",
        "uz": "Bu buyurtma uchun band qilinmagan to'la idishlaringiz yetarli emas. Qayta yuklash uchun omborga qayting.",
        "ru": "Для этого заказа не хватает свободных полных бутылей. Вернитесь на склад и загрузитесь заново.",  # NATIVE-READ
    },
    "staff.error.api.bottle_session_capacity_exceeded_detail": {
        "en": "You have {available} free full bottles; this order needs {required}.",
        "uz": "Sizda {available} ta band qilinmagan to'la idish bor; bu buyurtmaga {required} ta kerak.",
        "ru": "У вас {available} свободных полных бутылей; для этого заказа нужно {required}.",  # NATIVE-READ
    },
    "staff.error.api.bottle_session_capacity_exceeded_unit_detail": {
        "en": "Not enough {product} on your trip: {available} free, {required} needed.",
        "uz": "Reysingizda {product} yetarli emas: joy bor {available} ta, kerak {required} ta.",  # NATIVE-READ
        "ru": "В вашем рейсе недостаточно {product}: свободно {available}, нужно {required}.",  # NATIVE-READ
    },
    # Bottle sessions, co-drivers and transfers (2026-09-24 audit): one sentence
    # per refusal code, mapped in staff_bot/handlers/base.py.
    "staff.error.api.no_open_bottle_session": {
        "en": "You don't have an open trip right now. Open one with Load water.",
        "uz": "Hozir ochiq reysingiz yo'q. Uni «Suv yuklash» orqali oching.",  # NATIVE-READ
        "ru": "Сейчас у вас нет открытого рейса. Откройте его через «Загрузить воду».",  # NATIVE-READ
    },
    "staff.error.api.bottle_session_gone": {
        "en": "That trip no longer exists. Pick another one from the list.",
        "uz": "Bu reys endi mavjud emas. Ro'yxatdan boshqasini tanlang.",  # NATIVE-READ
        "ru": "Этого рейса больше нет. Выберите другой из списка.",  # NATIVE-READ
    },
    "staff.error.api.bottle_session_closed": {
        "en": "That trip has just been closed. Pick another one from the list.",
        "uz": "Bu reys hozirgina yopildi. Ro'yxatdan boshqasini tanlang.",  # NATIVE-READ
        "ru": "Этот рейс только что закрыт. Выберите другой из списка.",  # NATIVE-READ
    },
    "staff.error.api.joined_session_closed": {
        "en": "The trip you joined has been closed by its owner.",
        "uz": "Siz qo'shilgan reysni uning egasi yopdi.",  # NATIVE-READ
        "ru": "Рейс, к которому вы присоединились, закрыл его владелец.",  # NATIVE-READ
    },
    "staff.error.api.open_session_to_invite": {
        "en": "Open your own trip before inviting co-drivers.",
        "uz": "Hamkor haydovchilarni taklif qilishdan oldin o'z reysingizni oching.",  # NATIVE-READ
        "ru": "Откройте свой рейс, прежде чем приглашать напарников.",  # NATIVE-READ
    },
    "staff.error.api.close_own_session_to_join": {
        "en": "Close your own trip before joining another driver's.",
        "uz": "Boshqa haydovchining reysiga qo'shilishdan oldin o'z reysingizni yoping.",  # NATIVE-READ
        "ru": "Закройте свой рейс, прежде чем присоединяться к чужому.",  # NATIVE-READ
    },
    "staff.error.api.invitee_has_session": {
        "en": "This driver has their own open trip, so they can't join yours.",
        "uz": "Bu haydovchining o'z ochiq reysi bor, shuning uchun u sizning reysingizga qo'shila olmaydi.",  # NATIVE-READ
        "ru": "У этого водителя есть свой открытый рейс, поэтому он не может присоединиться к вашему.",  # NATIVE-READ
    },
    "staff.error.api.invitee_in_other_session": {
        "en": "This driver is already on another driver's trip.",
        "uz": "Bu haydovchi allaqachon boshqa haydovchining reysida.",  # NATIVE-READ
        "ru": "Этот водитель уже в рейсе другого водителя.",  # NATIVE-READ
    },
    "staff.error.api.join_request_stale": {
        "en": "This join request is no longer valid.",
        "uz": "Bu qo'shilish so'rovi endi amal qilmaydi.",
        "ru": "Этот запрос на присоединение больше не действителен.",
    },
    "staff.error.api.join_request_already_member": {
        "en": "This driver is already on your trip.",
        "uz": "Bu haydovchi allaqachon sizning reysingizda.",  # NATIVE-READ
        "ru": "Этот водитель уже в вашем рейсе.",  # NATIVE-READ
    },
    "staff.error.api.already_in_session": {
        "en": "You're already on another driver's trip. Leave it before joining a new one.",
        "uz": "Siz allaqachon boshqa haydovchining reysidasiz. Yangisiga qo'shilishdan oldin undan chiqing.",  # NATIVE-READ
        "ru": "Вы уже в рейсе другого водителя. Выйдите из него, прежде чем присоединяться к новому.",  # NATIVE-READ
    },
    "staff.error.api.not_in_session": {
        "en": "You're not on anyone's trip right now.",
        "uz": "Hozir siz hech kimning reysida emassiz.",  # NATIVE-READ
        "ru": "Сейчас вы не состоите ни в чьём рейсе.",  # NATIVE-READ
    },
    # The trip open (spec 2026-11-18 §6.3, §6.14). A co-driver at Load is told whose trip he is on (`{owner}`, the
    # open's `details.owner_name`); a load of all zeros and a product the trip no longer counts are the service's.
    "staff.error.api.membership_already_active_owner_detail": {
        "en": "You are on {owner}'s trip. Leave it first to open your own.",
        "uz": "Siz {owner}ning reysidasiz. O'z reysingizni ochish uchun avval undan chiqing.",  # NATIVE-READ
        "ru": "Вы в рейсе {owner}. Чтобы открыть свой рейс, сначала выйдите из него.",  # NATIVE-READ
    },
    "staff.error.api.bottle_session_empty_load": {
        "en": "Type how many you loaded: at least one number must be above 0.",
        "uz": "Qancha yuklaganingizni kiriting: kamida bitta son 0 dan katta bo'lishi kerak.",  # NATIVE-READ
        "ru": "Введите, сколько вы загрузили: хотя бы одно число должно быть больше 0.",  # NATIVE-READ
    },
    "staff.error.api.bottle_session_vehicle_blocked": {
        "en": "The trip can't be opened on this van right now. Open it without the van, or try again later.",
        "uz": "Hozir bu mashinada reys ochib bo'lmaydi. Reysni mashinasiz oching yoki keyinroq qayta urinib ko'ring.",  # NATIVE-READ
        "ru": "Сейчас нельзя открыть рейс на этой машине. Откройте рейс без машины или попробуйте позже.",  # NATIVE-READ
    },
    "staff.error.api.trip_unit_not_counted": {
        "en": "This product is not counted on the trip. Open the load screen again.",
        "uz": "Bu mahsulot reysda hisobga olinmaydi. Yuklash ekranini qayta oching.",  # NATIVE-READ
        "ru": "Этот товар не учитывается в рейсе. Откройте экран загрузки заново.",  # NATIVE-READ
    },
    # The close (spec 2026-11-18 §6.8): every line on the trip needs its return typed.
    "staff.error.api.bottle_session_return_incomplete": {
        "en": "Type the return for every line, then close again.",
        "uz": "Har bir qator uchun qaytarilgan sonni kiriting, so'ng qayta yoping.",  # NATIVE-READ
        "ru": "Введите возврат по каждой строке, затем закройте снова.",  # NATIVE-READ
    },
    # A co-driver may not leave while his stops on the way (In Transit or Arrived) hold
    # bottles promised from the owner's truck (spec 2026-11-09 A8). The second sentence
    # names how many, from the refusal's `count`.
    "staff.error.api.leave_has_promised_stops": {
        "en": "Deliver the orders you have on the way before leaving this trip.",
        "uz": "Bu reysdan chiqishdan oldin yo'ldagi buyurtmalaringizni yetkazib bering.",  # NATIVE-READ
        "ru": "Прежде чем выйти из этого рейса, доставьте заказы, которые у вас в пути.",  # NATIVE-READ
    },
    "staff.error.api.leave_has_promised_stops_detail": {
        "en": "You have {count} order(s) on the way. Deliver them before leaving this trip.",
        "uz": "Sizda yo'lda {count} ta buyurtma bor. Reysdan chiqishdan oldin ularni yetkazib bering.",  # NATIVE-READ
        "ru": "У вас в пути заказов: {count}. Доставьте их, прежде чем выйти из рейса.",  # NATIVE-READ
    },
    # The owner's close (spec 2026-11-18 §6.18): a co-driver is still on his way to, or at, a customer with an
    # accessory from the van, so the van cannot leave the trip yet.
    "staff.error.api.bottle_session_crew_stock_under_way": {
        "en": "Your co-driver is delivering an order with an item from the van. Close the trip after it is delivered.",
        "uz": "Sherigingiz mashinadagi tovar bilan buyurtma yetkazmoqda. U yetkazilgach, reysni yoping.",  # NATIVE-READ
        "ru": "Ваш напарник доставляет заказ с товаром из машины. Закройте рейс после доставки.",  # NATIVE-READ
    },
    # One stop the refusal waits for (`details.stops`), listed under the sentence above (`DetailLines`).
    "staff.error.api.crew_stock_stop_line": {
        "en": "• Order #{order} — {driver}",
        "uz": "• Buyurtma #{order} — {driver}",  # NATIVE-READ
        "ru": "• Заказ #{order} — {driver}",  # NATIVE-READ
    },
    "staff.error.api.customer_left_address": {
        "en": "This customer is no longer linked to that address. Search for the customer again.",
        "uz": "Bu mijoz endi bu manzilga bog'lanmagan. Mijozni qayta qidiring.",
        "ru": "Этот клиент больше не привязан к этому адресу. Найдите клиента заново.",
    },
    "staff.error.api.entry_already_submitted": {
        "en": "This entry was already submitted with different numbers. Start it again from the beginning.",
        "uz": "Bu yozuv allaqachon boshqa raqamlar bilan yuborilgan. Uni boshidan qayta boshlang.",
        "ru": "Эта запись уже отправлена с другими числами. Начните её заново.",
    },
    "staff.error.api.transfer_exceeds_inventory": {
        "en": "You don't have that many bottles on the truck. Check your trip and enter a smaller number.",
        "uz": "Mashinada buncha idish yo'q. Reysingizni tekshirib, kichikroq son kiriting.",  # NATIVE-READ
        "ru": "В машине нет столько бутылей. Проверьте рейс и введите меньшее число.",  # NATIVE-READ
    },
    "staff.error.api.transfer_exceeds_inventory_detail": {
        "en": "You have {available} bottle(s) on the truck, so you can't transfer {requested}.",
        "uz": "Mashinada {available} ta idish bor, shuning uchun {requested} ta o'tkaza olmaysiz.",
        "ru": "В машине {available} бут., поэтому перевести {requested} нельзя.",
    },
    # The same refusal naming the number that was too high (spec 2026-11-09 T2): the backend's `kind` picks one.
    # A refusal with no kind (an older backend) keeps the sentence above.
    "staff.error.api.transfer_exceeds_full_detail": {
        "en": "You have only {available} full bottles.",
        "uz": "Sizda faqat {available} ta to'la idish bor.",
        "ru": "У вас только {available} полных бутылей.",  # NATIVE-READ
    },
    "staff.error.api.transfer_exceeds_empty_detail": {
        "en": "You have only {available} empty bottles.",
        "uz": "Sizda faqat {available} ta bo'sh idish bor.",
        "ru": "У вас только {available} пустых бутылей.",  # NATIVE-READ
    },
    # A one-way unit line (e.g. 10 L water) that was too high (spec 2026-11-18 §6.7): `kind` is `product`.
    "staff.error.api.transfer_exceeds_unit_detail": {
        "en": "{product}: you have only {available} on your trip.",
        "uz": "{product}: reysingizda faqat {available} ta bor.",  # NATIVE-READ
        "ru": "{product}: в вашем рейсе только {available} шт.",  # NATIVE-READ
    },
    # A transfer of 0 on every line, full, empties and each one-way unit line (spec 2026-11-09 §4.3, 2026-11-18
    # §6.7): chosen, or "Send all" on an empty truck.
    "staff.error.api.transfer_nothing_to_send": {
        "en": "Nothing to transfer. Choose at least one bottle to send.",
        "uz": "O'tkazadigan hech narsa yo'q. Yuborish uchun kamida bitta idishni tanlang.",  # NATIVE-READ
        "ru": "Нечего передавать. Выберите хотя бы одну бутыль для отправки.",  # NATIVE-READ
    },
    "staff.error.api.transfer_not_found": {
        "en": "This transfer no longer exists.",
        "uz": "Bu o'tkazma endi mavjud emas.",
        "ru": "Этого перевода больше нет.",
    },
    "staff.error.api.transfer_not_yours": {
        "en": "This transfer was sent to a different driver.",
        "uz": "Bu o'tkazma boshqa haydovchiga yuborilgan.",
        "ru": "Этот перевод отправлен другому водителю.",
    },
    "staff.error.api.transfer_already_handled": {
        "en": "This transfer has already been handled.",
        "uz": "Bu o'tkazma allaqachon ko'rib chiqilgan.",
        "ru": "Этот перевод уже обработан.",
    },
    # A stale shared-place question button: the case was settled, or a different answer is already stored.
    "staff.error.api.shared_place_answer_refused": {
        "en": "This report is already settled — nothing more is needed.",
        "uz": "Bu hisobot allaqachon hal qilingan — boshqa hech narsa kerak emas.",
        "ru": "Этот отчёт уже закрыт — больше ничего не требуется.",
    },
    "staff.error.api.transfer_receiver_invalid": {
        "en": "This driver can't receive bottles right now.",
        "uz": "Bu haydovchi hozir idish qabul qila olmaydi.",
        "ru": "Этот водитель сейчас не может принять бутыли.",  # NATIVE-READ
    },
    # Referenced at staff_bot/handlers/tryouts.py:138 since the delivery-zone
    # SSOT check landed, but never seeded under the `staff_bot` CATEGORY. It
    # does exist in scripts/seed_tryout_translations.py — under category
    # `api`, which staff_bot's i18n never loads, so the bot could not see it.
    #
    # That single string held `/health` at 503: webhook_server.py:194 fails
    # the WHOLE service on any missing required key, so the container reported
    # docker-unhealthy indefinitely AND the database check living in that same
    # endpoint became unreadable — nobody could tell "missing a label" from
    # "database is gone".
    #
    # Verified 2026-08-13 to be the ONLY uncovered key of 434, counting the
    # union of all three staff_bot seed scripts (this one plus
    # seed_place_group_staff_translations.py and
    # seed_staff_over_returned_translations.py). Do NOT add place/cluster/
    # over-returned keys here: those are owned by the satellite scripts and
    # tests/integration/test_place_i18n_render_e2e.py enforces that boundary.
    "staff.tryout.outside_delivery_area": {
        "en": "That address is outside our delivery area. Please send a different location.",
        "uz": "Bu manzil yetkazib berish hududimizdan tashqarida. Iltimos, boshqa manzil yuboring.",
        "ru": "Этот адрес вне зоны доставки. Пожалуйста, отправьте другое местоположение.",
    },
    # The button under the backend's refusal of a driver's try-out address outside the delivery zone (owner
    # decision 2026-12-14, TRYOUT_ADDRESS_OUTSIDE_ZONE): back to the address step, the products kept.
    "staff.tryout.reenter_address": {
        "en": "Enter another address",
        "uz": "Boshqa manzil kiritish",
        "ru": "Ввести другой адрес",
    },
    "staff.tryout.tasks_title": {
        "en": "Try-out Task Pool",
        "uz": "Sinov vazifalari",
        "ru": "Список задач по пробным выдачам",
    },
    "staff.tryout.no_tasks": {
        "en": "No try-out tasks are available right now.",
        "uz": "Hozircha sinov vazifalari yoq.",
        "ru": "Сейчас нет задач по пробным выдачам.",
    },
    "staff.tryout.active_title": {
        "en": "My Active Try-outs",
        "uz": "Mening faol sinovlarim",
        "ru": "Мои активные пробные выдачи",
    },
    "staff.tryout.no_active": {
        "en": "No active try-outs with outstanding bottles.",
        "uz": "Qaytarilishi kerak bo'lgan idishlari bor faol sinovlar yoq.",
        "ru": "Нет активных пробных выдач с невозвращенной тарой.",
    },
    "staff.tryout.task_type": {
        "en": "Task type",
        "uz": "Vazifa turi",
        "ru": "Тип задачи",
    },
    "staff.tryout.task_status": {
        "en": "Task status",
        "uz": "Vazifa holati",
        "ru": "Статус задачи",
    },
    "staff.tryout.outstanding": {
        "en": "Outstanding bottles",
        "uz": "Qaytishi kerak bo'lgan idishlar",  # NATIVE-READ
        "ru": "Невозвращенная тара",
    },
    "staff.tryout.accept_task": {
        "en": "Accept Task",
        "uz": "Vazifani olish",
        "ru": "Принять задачу",
    },
    "staff.tryout.complete_handoff": {
        "en": "Complete Handoff",
        "uz": "Topshirishni yakunlash",
        "ru": "Завершить передачу",
    },
    "staff.tryout.record_pickup": {
        "en": "Record Pickup",
        "uz": "Qaytarishni kiritish",
        "ru": "Зафиксировать возврат",
    },
    "staff.tryout.view_tryout": {
        "en": "View Try-out",
        "uz": "Sinovni korish",
        "ru": "Открыть пробную выдачу",
    },
    "staff.tryout.open_tasks": {
        "en": "Open Tasks",
        "uz": "Ochiq vazifalar",
        "ru": "Открытые задачи",
    },
    "staff.tryout.task_accepted": {
        "en": "Try-out task accepted.",
        "uz": "Sinov vazifasi olindi.",
        "ru": "Задача по пробной выдаче принята.",
    },
    "staff.tryout.handoff_recorded": {
        "en": "Try-out handoff recorded.",
        "uz": "Sinov topshiruvi qayd etildi.",
        "ru": "Передача пробной выдачи зафиксирована.",
    },
    "staff.tryout.task_not_found": {
        "en": "Try-out task not found.",
        "uz": "Sinov vazifasi topilmadi.",
        "ru": "Задача по пробной выдаче не найдена.",
    },
    "staff.tryout.tryout_not_found": {
        "en": "Try-out not found.",
        "uz": "Sinov topilmadi.",
        "ru": "Пробная выдача не найдена.",
    },
    "staff.tryout.pickup_prompt": {
        "en": "Send returned bottle quantities one per line.",
        "uz": "Qaytgan idishlarni har qatorda yuboring.",  # NATIVE-READ
        "ru": "Отправьте возвращенную тару по одной строке.",
    },
    "staff.tryout.pickup_invalid_format": {
        "en": "Invalid format. Use product_id:units on each line.",
        "uz": "Format notogri. Har qatorda product_id:units korinishida yuboring.",
        "ru": "Неверный формат. Используйте идентификатор товара и количество в каждой строке.",
    },
    "staff.tryout.pickup_recorded": {
        "en": "Bottle pickup recorded.",
        "uz": "Idish qaytarilishi qayd etildi.",  # NATIVE-READ
        "ru": "Возврат тары зафиксирован.",
    },
    "staff.tryout.pickup_select_product": {
        "en": "Choose a product and then tap the returned quantity.",
        "uz": "Mahsulotni tanlang, keyin qaytgan miqdorni bosing.",
        "ru": "Выберите товар, затем нажмите количество возвращенной тары.",
    },
    "staff.tryout.pickup_selected": {
        "en": "selected: {selected}",
        "uz": "tanlandi: {selected}",
        "ru": "выбрано: {selected}",
    },
    "staff.tryout.pickup_not_selected": {
        "en": "not selected yet",
        "uz": "hali tanlanmagan",
        "ru": "пока не выбрано",
    },
    "staff.tryout.pickup_select_quantity": {
        "en": "Select how many bottles were returned for {product}.",
        "uz": "{product} uchun nechta idish qaytganini tanlang.",  # NATIVE-READ
        "ru": "Выберите, сколько бутылей вернули по товару {product}.",
    },
    "staff.tryout.pickup_current_quantity": {
        "en": "Selected now: {quantity} of {outstanding}",
        "uz": "Hozir tanlangan: {quantity} / {outstanding}",
        "ru": "Сейчас выбрано: {quantity} из {outstanding}",
    },
    "staff.tryout.pickup_submit": {
        "en": "Record Selected Bottles",
        "uz": "Tanlangan idishlarni qayd etish",  # NATIVE-READ
        "ru": "Зафиксировать выбранную тару",
    },
    "staff.tryout.pickup_clear_selection": {
        "en": "Clear Selection",
        "uz": "Tanlovni tozalash",
        "ru": "Очистить выбор",
    },
    "staff.tryout.pickup_fill_all": {
        "en": "Fill All Outstanding",
        "uz": "Barchasini to'ldirish",
        "ru": "Заполнить весь остаток",
    },
    "staff.tryout.pickup_clear_product": {
        "en": "Remove This Product",
        "uz": "Bu mahsulotni olib tashlash",
        "ru": "Убрать этот товар",
    },
    "staff.tryout.pickup_nothing_selected": {
        "en": "Select at least one returned quantity first.",
        "uz": "Avval kamida bitta qaytgan miqdorni tanlang.",
        "ru": "Сначала выберите хотя бы одно возвращенное количество.",
    },
    "staff.tryout.pickup_no_outstanding": {
        "en": "There are no outstanding bottles left for this try-out.",
        "uz": "Bu sinov bo'yicha qaytishi kerak bo'lgan idishlar qolmagan.",  # NATIVE-READ
        "ru": "По этой пробной выдаче не осталось невозвращенной тары.",
    },
    "staff.tryout.pickup_use_buttons": {
        "en": "Use the buttons below to record bottle returns.",
        "uz": "Idish qaytarilishini qayd etish uchun pastdagi tugmalardan foydalaning.",  # NATIVE-READ
        "ru": "Используйте кнопки ниже, чтобы зафиксировать возврат тары.",
    },
    "staff.tryout.enter_phone": {
        "en": "Enter the customer's phone number.",
        "uz": "Mijozning telefon raqamini kiriting.",
        "ru": "Введите номер телефона клиента.",
    },
    "staff.tryout.enter_name": {
        "en": "Enter the customer's first name.",
        "uz": "Mijozning ismini kiriting.",
        "ru": "Введите имя клиента.",
    },
    "staff.tryout.enter_address": {
        "en": "Enter the try-out delivery address.",
        "uz": "Sinov topshiriladigan manzilni kiriting.",
        "ru": "Введите адрес пробной выдачи.",
    },
    "staff.tryout.enter_address_or_location": {
        "en": "Enter the try-out delivery address or send your location.",
        "uz": "Sinov topshiriladigan manzilni kiriting yoki joylashuvingizni yuboring.",
        "ru": "Введите адрес пробной выдачи или отправьте геолокацию.",
    },
    "staff.tryout.send_location": {
        "en": "Send Location",
        "uz": "Joylashuvni yuborish",
        "ru": "Отправить геолокацию",
    },
    "staff.tryout.address_received": {
        "en": "Address saved. Now choose the try-out products.",
        "uz": "Manzil saqlandi. Endi sinov mahsulotlarini tanlang.",
        "ru": "Адрес сохранен. Теперь выберите товары для пробной выдачи.",
    },
    "staff.tryout.invalid_address": {
        "en": "Address is too short. Please enter a fuller address.",
        "uz": "Manzil juda qisqa. Iltimos, toliqroq manzil kiriting.",
        "ru": "Адрес слишком короткий. Введите полный адрес.",
    },
    "staff.tryout.location_received": {
        "en": "Location received: {address}",
        "uz": "Joylashuv qabul qilindi: {address}",
        "ru": "Геолокация получена: {address}",
    },
    "staff.tryout.location_geocode_failed": {
        "en": "Location received, but the address could not be resolved. Please type the address manually.",
        "uz": "Joylashuv qabul qilindi, lekin manzil aniqlanmadi. Iltimos, manzilni qo'lda kiriting.",
        "ru": "Геолокация получена, но адрес определить не удалось. Пожалуйста, введите адрес вручную.",
    },
    "staff.tryout.select_products": {
        "en": "Select try-out products.",
        "uz": "Sinov mahsulotlarini tanlang.",
        "ru": "Выберите товары для пробной выдачи.",
    },
    "staff.tryout.select_quantity": {
        "en": "Select quantity for {product}.",
        "uz": "{product} uchun miqdorni tanlang.",
        "ru": "Выберите количество для {product}.",
    },
    "staff.tryout.current_quantity": {
        "en": "Current quantity: {quantity}",
        "uz": "Hozirgi miqdor: {quantity}",
        "ru": "Текущее количество: {quantity}",
    },
    "staff.tryout.selected_products": {
        "en": "Selected products",
        "uz": "Tanlangan mahsulotlar",
        "ru": "Выбранные товары",
    },
    "staff.tryout.done_selecting": {
        "en": "Done Selecting",
        "uz": "Tanlashni yakunlash",
        "ru": "Завершить выбор",
    },
    "staff.tryout.add_more_products": {
        "en": "Add More Products",
        "uz": "Yana mahsulot qoshish",
        "ru": "Добавить еще товары",
    },
    "staff.tryout.no_products_selected": {
        "en": "Select at least one product first.",
        "uz": "Avval kamida bitta mahsulot tanlang.",
        "ru": "Сначала выберите хотя бы один товар.",
    },
    "staff.tryout.confirm_create_title": {
        "en": "Confirm Try-out",
        "uz": "Sinovni tasdiqlash",
        "ru": "Подтвердите пробную выдачу",
    },
    "staff.tryout.product_not_found": {
        "en": "Selected product was not found.",
        "uz": "Tanlangan mahsulot topilmadi.",
        "ru": "Выбранный товар не найден.",
    },
    "staff.tryout.remove_product": {
        "en": "Remove Product",
        "uz": "Mahsulotni olib tashlash",
        "ru": "Убрать товар",
    },
    "staff.tryout.created_success": {
        "en": "Try-out created successfully: {tryout_number}",
        "uz": "Sinov muvaffaqiyatli yaratildi: {tryout_number}",
        "ru": "Пробная выдача создана: {tryout_number}",
    },
    "staff.error.api.rate_limited": {
        "en": "Too many requests. Please wait and try again.",
        "uz": "Juda kop sorov yuborildi. Biroz kutib qayta urinib koring.",
        "ru": "Слишком много запросов. Подождите и попробуйте снова.",
    },
    "staff.error.api.service_unavailable": {
        "en": "Service is temporarily unavailable. Please try later.",
        "uz": "Xizmat vaqtincha mavjud emas. Keyinroq urinib koring.",
        "ru": "Сервис временно недоступен. Попробуйте позже.",
    },
    "staff.error.api.already_taken": {
        "en": "This order has already been taken by another courier.",
        "uz": "Bu buyurtma allaqachon boshqa kuryer tomonidan olingan.",
        "ru": "Этот заказ уже принят другим курьером.",
    },
    "staff.error.api.delivery_not_found": {
        "en": "This delivery no longer exists. Open your deliveries list again.",
        "uz": "Bu yetkazib berish endi mavjud emas. Yetkazib berishlar ro'yxatini qayta oching.",
        "ru": "Этой доставки больше нет. Откройте список доставок заново.",
    },
    # A claim on a delivery that stopped being claimable before the tap landed
    # (STAFF_DELIVERY_NOT_CLAIMABLE): taken by another driver, rescheduled to a
    # later day, failed or cancelled.
    # REPLACES the old "This order is no longer available.": a race lost to
    # another driver arrives with this code too (ALREADY_TAKEN is unreachable).
    "staff.error.api.delivery_not_claimable": {
        "en": "This order can't be accepted any more — another driver may have taken it, or it was moved, failed or cancelled. Refresh the list.",
        "uz": "Bu buyurtmani endi qabul qilib bo'lmaydi — uni boshqa haydovchi olgan bo'lishi yoki u ko'chirilgan, bajarilmagan yoki bekor qilingan bo'lishi mumkin. Ro'yxatni yangilang.",
        "ru": "Этот заказ больше нельзя принять — его мог взять другой водитель, или он перенесён, не выполнен или отменён. Обновите список.",
    },
    "staff.error.api.driver_profile_missing": {
        "en": "Your driver profile isn't set up yet. Ask an administrator to activate it.",
        "uz": "Haydovchi profilingiz hali sozlanmagan. Administratordan uni faollashtirishni so'rang.",
        "ru": "Ваш профиль водителя ещё не настроен. Попросите администратора активировать его.",
    },
    "staff.error.api.order_changed_concurrently": {
        "en": "Someone changed this order at the same moment. Nothing was saved — open it again and retry.",
        "uz": "Kimdir bu buyurtmani aynan shu paytda o'zgartirdi. Hech narsa saqlanmadi — uni qayta ochib, yana urinib ko'ring.",
        "ru": "Кто-то изменил этот заказ в тот же момент. Ничего не сохранено — откройте его заново и повторите.",
    },
    "staff.error.api.order_status_changed": {
        "en": "This order's status was changed by someone else, so this step isn't possible. Nothing was recorded — tell the operator.",
        "uz": "Bu buyurtma holatini boshqa kishi o'zgartirgan, shuning uchun bu qadam mumkin emas. Hech narsa yozilmadi — operatorga xabar bering.",
        "ru": "Статус этого заказа изменил кто-то другой, поэтому этот шаг невозможен. Ничего не записано — сообщите оператору.",
    },
    "staff.error.api.inventory_confirmation_failed": {
        "en": "Stock for this order couldn't be confirmed, so nothing was recorded. Tell the operator.",
        "uz": "Bu buyurtma uchun ombor qoldig'ini tasdiqlab bo'lmadi, shuning uchun hech narsa yozilmadi. Operatorga xabar bering.",
        "ru": "Не удалось подтвердить остатки по этому заказу, поэтому ничего не записано. Сообщите оператору.",
    },
    "staff.error.api.contract_needs_admin": {
        "en": "An administrator must fix this customer's contracts — until then this can't be completed.",
        "uz": "Bu mijozning shartnomalarini administrator to'g'rilashi kerak — shungacha buni yakunlab bo'lmaydi.",
        "ru": "Договоры этого клиента должен исправить администратор — до этого действие нельзя завершить.",
    },
    "staff.error.api.not_redispatchable": {
        "en": "This delivery is no longer waiting for a new date — it already has one. Nothing was changed.",
        "uz": "Bu yetkazish endi yangi sanani kutmayapti — unga allaqachon sana belgilangan. Hech narsa o'zgartirilmadi.",
        "ru": "Эта доставка больше не ждёт новой даты — дата уже назначена. Ничего не изменено.",
    },
    # Zone-refusal plan 2026-12-14 §2.2: an order (phone, visit), a re-dispatch or a confirm whose address is outside
    # the delivery zone or has no pin (ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE). Also the line a failed-delivery card
    # carries when its published `redispatch_block_code` is that code, and the operator's tagged address tap.
    "staff.error.api.order_address_outside_zone": {
        "en": (
            "This address is outside our delivery area (Tashkent). "
            "Pick another address, or change the order's address first."
        ),
        "uz": (
            "Bu manzil yetkazib berish hududimizdan (Toshkent) tashqarida. "
            "Boshqa manzilni tanlang yoki avval buyurtma manzilini o‘zgartiring."
        ),
        "ru": "Этот адрес вне зоны доставки (Ташкент). Выберите другой адрес или сначала измените адрес заказа.",
    },
    "staff.error.api.order_closed_for_redispatch": {
        "en": "This order was cancelled or delivered, so it can't get a new date.",
        "uz": "Bu buyurtma bekor qilingan yoki yetkazib berilgan, shuning uchun unga yangi sana belgilab bo'lmaydi.",
        "ru": "Этот заказ отменён или доставлен, поэтому назначить ему новую дату нельзя.",
    },
    "staff.error.api.past_contract_end": {
        "en": "That date is after the customer's contract ends. Nothing was saved. Open the failed deliveries again and pick an earlier date.",
        "uz": "Bu sana mijoz shartnomasi tugaganidan keyin. Hech narsa saqlanmadi. Muvaffaqiyatsiz yetkazishlarni qayta oching va oldinroq sanani tanlang.",
        "ru": "Эта дата позже окончания договора клиента. Ничего не сохранено. Откройте неудачные доставки заново и выберите более раннюю дату.",
    },
    # ORDER_RESCHEDULE_DATE_IN_PAST / ORDER_RESCHEDULE_BEYOND_HORIZON (F10): the
    # date an operator tapped is no longer bookable. Nothing moved, so each says
    # so and sends them back to pick again.
    "staff.error.api.reschedule_date_in_past": {
        "en": "That date has already passed — the day changed after this card was shown. Nothing was saved. Open the failed deliveries again and pick a date.",
        "uz": "Bu sana allaqachon o'tib ketdi — karta ko'rsatilgandan keyin kun almashdi. Hech narsa saqlanmadi. Muvaffaqiyatsiz yetkazishlarni qayta oching va sana tanlang.",
        "ru": "Эта дата уже прошла — день сменился после того, как карточка была показана. Ничего не сохранено. Откройте неудачные доставки заново и выберите дату.",
    },
    "staff.error.api.reschedule_beyond_horizon": {
        "en": "That date is further ahead than a delivery can be booked. Nothing was saved. Open the failed deliveries again and pick a date.",
        "uz": "Bu sana yetkazib berishni belgilash mumkin bo'lgan muddatdan uzoqroq. Hech narsa saqlanmadi. Muvaffaqiyatsiz yetkazishlarni qayta oching va sana tanlang.",
        "ru": "Эта дата дальше, чем можно назначить доставку. Ничего не сохранено. Откройте неудачные доставки заново и выберите дату.",
    },
    # STAFF_REDISPATCH_DATE_INVALID (F12): the date on a re-dispatch button did not
    # parse. The operator typed nothing and nothing moved, so it sends them back to
    # pick again from a fresh card.
    "staff.error.api.redispatch_date_invalid": {
        "en": "The date on this button couldn't be read, so nothing was saved. Open the failed deliveries again and pick a date.",
        "uz": "Bu tugmadagi sanani o'qib bo'lmadi, shuning uchun hech narsa saqlanmadi. Muvaffaqiyatsiz yetkazishlarni qayta oching va sana tanlang.",
        "ru": "Не удалось прочитать дату на этой кнопке, поэтому ничего не сохранено. Откройте неудачные доставки заново и выберите дату.",
    },
    # STAFF_PREPARING_NOT_CLAIMABLE: 🛠️ on a driver's pool card drawn before the order was moved or taken (B-17).
    "staff.error.api.preparing_not_claimable": {
        "en": "This order is no longer in the pool — another driver may have taken it, or it was moved to another day. Refresh the list.",
        "uz": "Bu buyurtma endi ro'yxatda yo'q — uni boshqa haydovchi olgan yoki boshqa kunga ko'chirilgan bo'lishi mumkin. Ro'yxatni yangilang.",  # NATIVE-READ
        "ru": "Этого заказа больше нет в списке — его мог взять другой водитель, или он перенесён на другой день. Обновите список.",  # NATIVE-READ
    },
    "staff.error.api.not_preparable": {
        "en": "Only confirmed orders can be marked as preparing — this one has already moved on. Refresh the list.",
        "uz": "Faqat tasdiqlangan buyurtmalarni tayyorlanmoqda deb belgilash mumkin — bu buyurtma allaqachon keyingi bosqichga o'tgan. Ro'yxatni yangilang.",
        "ru": "Отметить «готовится» можно только подтверждённый заказ — этот уже на другом этапе. Обновите список.",
    },
    # ORDER_AWAITING_NEW_DATE (F18): mark-preparing on an order whose delivery
    # failed. A driver meets it only on a stale pool card, so it names no menu.
    "staff.error.api.awaiting_new_date": {
        "en": "This order's delivery failed and it is waiting for a new date, so it can't be marked as preparing. Nothing was changed — it can move on once it has a new date.",
        "uz": "Bu buyurtmani yetkazib berish amalga oshmadi va u yangi sanani kutmoqda, shuning uchun uni tayyorlanmoqda deb belgilab bo'lmaydi. Hech narsa o'zgartirilmadi — yangi sana belgilangach, buyurtma davom etadi.",
        "ru": "Доставка этого заказа не состоялась, и он ждёт новую дату, поэтому его нельзя отметить «готовится». Ничего не изменено — заказ продолжится, когда ему назначат новую дату.",
    },
    "staff.error.api.order_not_found": {
        "en": "This order no longer exists. Refresh the list.",
        "uz": "Bu buyurtma endi mavjud emas. Ro'yxatni yangilang.",
        "ru": "Этого заказа больше нет. Обновите список.",
    },
    # R20 (admin-order-reschedule spec): the delivery on the driver's card was
    # rescheduled, reassigned or returned to the pool after the card was drawn.
    # It is shown on the stale-card screen, so it states the fact, not an error.
    "staff.error.api.delivery_not_owned": {
        "en": "This order is no longer assigned to you.",
        "uz": "Bu buyurtma endi sizga biriktirilmagan.",
        "ru": "Этот заказ больше не назначен вам.",
    },
    # R10 (admin-order-address-change spec): an admin changed the order's address
    # after the driver's screen was drawn, and the Arrived, Delivered or Failed
    # step was refused. Shown on the stale-card screen, like the one above.
    "staff.error.api.delivery_address_changed": {
        "en": "The address of this order changed. Reopen it.",
        "uz": "Bu buyurtmaning manzili o'zgardi. Uni qaytadan oching.",
        "ru": "Адрес этого заказа изменился. Откройте его заново.",
    },
    # STAFF_INVALID_STATUS_TRANSITION. The plain sentence is for an older
    # backend that publishes no status; the detail one names the delivery's
    # current status and is shown on the stale-card screen when that status is
    # terminal (an order cancelled under the driver, 2026-09-24).
    "staff.error.api.status_transition_refused": {
        "en": "This delivery's status has changed, so this step is no longer possible. Open the delivery again.",
        "uz": "Bu yetkazib berishning holati o'zgargan, shuning uchun bu qadam endi mumkin emas. Yetkazib berishni qayta oching.",
        "ru": "Статус этой доставки изменился, этот шаг больше недоступен. Откройте доставку заново.",
    },
    "staff.error.api.status_transition_refused_detail": {
        "en": "This delivery is now {current_status}, so it can't be marked {requested_status}. Nothing was recorded.",
        "uz": "Bu yetkazib berish hozir {current_status} holatida, shuning uchun uni {requested_status} deb belgilab bo'lmaydi. Hech narsa yozilmadi.",
        "ru": "Эта доставка сейчас в статусе {current_status}, поэтому её нельзя отметить как {requested_status}. Ничего не записано.",
    },
    "staff.error.api.driver_cod_blocked": {
        "en": "You cannot accept new cash-on-delivery orders until your pending cash reconciliation is resolved. Please complete Cash Reconciliation first.",
        "uz": "Naqd pul yarashtiruvi hal qilinmaguncha siz yangi naqd tolovli buyurtmalarni qabul qila olmaysiz. Iltimos, avval Naqd pul yarashtiruvini bajaring.",
        "ru": "Вы не можете принимать новые заказы с оплатой наличными, пока не завершите сверку наличных. Пожалуйста, сначала выполните Сверку наличных.",
    },
    "staff.error.api.cod_debt_limit_reached": {
        "en": "This customer has reached the maximum number of unpaid cash-on-delivery debts and cannot take on more until earlier debts are settled.",
        "uz": "Bu mijoz to'lanmagan naqd to'lov qarzlarining maksimal soniga yetdi va eski qarzlar to'lanmagunicha yangi qarz olishi mumkin emas.",
        "ru": "Этот клиент достиг максимального количества непогашенных задолженностей по наложенному платежу — новые долги невозможны, пока не погашены прежние.",
    },
    "staff.error.api.business_account_address_not_covered": {
        "en": "Bank Transfer is only for deliveries to an address on the company's contract, and this address is not on it. Choose cash or card, or ask an admin to add the address to the contract.",
        "uz": "Bank o'tkazmasi faqat kompaniya shartnomasidagi manzilga yetkazish uchun. Bu manzil shartnomada yo'q. Naqd yoki kartani tanlang yoki administratordan manzilni shartnomaga qo'shishni so'rang.",
        "ru": "Банковский перевод доступен только для доставки на адрес из договора компании, а этого адреса в договоре нет. Выберите наличные или карту либо попросите администратора добавить адрес в договор.",
    },
    "staff.error.api.cod_debt_limit_place_detail": {
        "en": "Cash on delivery is blocked: the workplace at this address already has {count} unpaid cash debts. Choose a card payment.",
        "uz": "Naqd to'lov bloklangan: bu manzildagi ish joyida allaqachon {count} ta to'lanmagan naqd qarz bor. Karta orqali to'lovni tanlang.",
        "ru": "Оплата наличными заблокирована: у организации по этому адресу уже {count} неоплаченных долгов. Выберите оплату картой.",
    },
    "staff.error.api.cod_debt_limit_amount_detail": {
        "en": "Cash on delivery is blocked: the customer owes {debt_total}, over the {debt_limit} limit. They must pay down the balance, or choose a card payment.",
        "uz": "Naqd to'lov bloklangan: mijozning qarzi {debt_total}, bu {debt_limit} chegarasidan oshadi. Avval qarzni kamaytirishi yoki karta orqali to'lovni tanlashi kerak.",
        "ru": "Оплата наличными заблокирована: долг клиента {debt_total} превышает лимит {debt_limit}. Нужно погасить долг или выбрать оплату картой.",
    },
    "staff.error.api.handoff_amount_not_positive": {
        "en": "Enter an amount greater than 0.",
        "uz": "0 dan katta summa kiriting.",
        "ru": "Введите сумму больше 0.",
    },
    "staff.error.api.nothing_to_reconcile": {
        "en": "You have no cash to hand over right now.",
        "uz": "Hozir topshiradigan naqd pulingiz yo'q.",
        "ru": "Сейчас у вас нет наличных для сдачи.",
    },
    # A typed hand-in above "Hand in now" while an expense claim waits on the trip (spec 2026-11-17).
    "staff.error.api.expenses_waiting_hand_in": {
        "en": "Some of your cash is waiting for an expense decision. Hand in the amount on the button.",
        "uz": "Naqdingizning bir qismi xarajat qarorini kutmoqda. Tugmadagi summani topshiring.",  # NATIVE-READ
        "ru": "Часть ваших наличных ожидает решения по расходу. Сдайте сумму, указанную на кнопке.",  # NATIVE-READ
    },
    # Driver cash expenses (spec 2026-11-17): the claim's refusals the driver can meet.
    "staff.error.api.expense_no_active_trip": {
        "en": "You have no open trip, so there is no trip cash to spend.",
        "uz": "Ochiq reysingiz yo'q, sarflash uchun reys naqdi yo'q.",  # NATIVE-READ
        "ru": "У вас нет открытого рейса, поэтому нет наличных рейса для расхода.",  # NATIVE-READ
    },
    "staff.error.api.expense_above_cash_held": {
        "en": "That's more than the cash you hold. Bigger purchases are paid by the office.",
        "uz": "Bu qo'lingizdagi naqddan ko'p. Kattaroq xaridlarni ofis to'laydi.",  # NATIVE-READ
        "ru": "Это больше, чем наличные у вас. Крупные покупки оплачивает офис.",  # NATIVE-READ
    },
    "staff.error.api.expense_amount_invalid": {
        "en": "Type the amount as a number above 0, for example 150000.",
        "uz": "Summani 0 dan katta son bilan yozing, masalan 150000.",  # NATIVE-READ
        "ru": "Введите сумму числом больше 0, например 150000.",  # NATIVE-READ
    },
    "staff.error.api.expense_note_required": {
        "en": "For “Other”, write what you paid for.",
        "uz": "«Boshqa» uchun nima uchun to'laganingizni yozing.",  # NATIVE-READ
        "ru": "Для «Другое» напишите, за что заплатили.",  # NATIVE-READ
    },
    "staff.error.api.expense_note_too_long": {
        "en": "The note is too long: keep it under 500 characters.",
        "uz": "Izoh juda uzun: 500 belgidan oshmasin.",  # NATIVE-READ
        "ru": "Комментарий слишком длинный: не больше 500 символов.",  # NATIVE-READ
    },
    "staff.error.api.expense_not_withdrawable": {
        "en": "This expense was already decided, so it can't be withdrawn.",
        "uz": "Bu xarajat bo'yicha qaror qabul qilingan, uni qaytarib bo'lmaydi.",  # NATIVE-READ
        "ru": "По этому расходу уже принято решение, его нельзя отозвать.",  # NATIVE-READ
    },
    # Add expense (spec 2026-11-17): the driver's claim conversation. The "Other needs a note" line is
    # `staff.error.api.expense_note_required` above (one copy for the screen and the backend refusal).
    "staff.menu.add_expense": {
        "en": "Add expense",
        "uz": "Xarajat qo'shish",  # NATIVE-READ
        "ru": "Добавить расход",  # NATIVE-READ
    },
    "staff.expense.new_title": {
        "en": "New expense",
        "uz": "Yangi xarajat",  # NATIVE-READ
        "ru": "Новый расход",  # NATIVE-READ
    },
    "staff.expense.cash_held_now": {
        "en": "Cash you hold now: {amount}",
        "uz": "Hozir qo'lingizdagi naqd: {amount}",  # NATIVE-READ
        "ru": "Наличные у вас сейчас: {amount}",  # NATIVE-READ
    },
    "staff.expense.pick_category": {
        "en": "What did you pay for?",
        "uz": "Nima uchun to'ladingiz?",  # NATIVE-READ
        "ru": "За что вы заплатили?",  # NATIVE-READ
    },
    "staff.expense.enter_amount": {
        "en": "Type the amount you paid (so'm):",
        "uz": "To'lagan summangizni yozing (so'm):",  # NATIVE-READ
        "ru": "Введите сумму, которую заплатили (сум):",  # NATIVE-READ
    },
    "staff.expense.above_cash_held": {
        "en": "That's more than the cash you hold ({amount}). Bigger purchases are paid by the office.",
        "uz": "Bu qo'lingizdagi naqddan ({amount}) ko'p. Kattaroq xaridlarni ofis to'laydi.",  # NATIVE-READ
        "ru": "Это больше, чем наличные у вас ({amount}). Крупные покупки оплачивает офис.",  # NATIVE-READ
    },
    "staff.expense.no_trip_cash": {
        "en": "You hold no trip cash to spend right now.",
        "uz": "Hozir sarflash uchun qo'lingizda reys naqdi yo'q.",  # NATIVE-READ
        "ru": "Сейчас у вас нет наличных рейса, которые можно потратить.",  # NATIVE-READ
    },
    "staff.expense.add_note_or_photo": {
        "en": "Add a note or a receipt photo, or send it now.",
        "uz": "Izoh yoki chek rasmini qo'shing yoki hozir yuboring.",  # NATIVE-READ
        "ru": "Добавьте комментарий или фото чека либо отправьте сейчас.",  # NATIVE-READ
    },
    "staff.expense.note_label": {
        "en": "Note",
        "uz": "Izoh",  # NATIVE-READ
        "ru": "Комментарий",  # NATIVE-READ
    },
    "staff.expense.receipt_attached": {
        "en": "Receipt photo attached",
        "uz": "Chek rasmi qo'shildi",  # NATIVE-READ
        "ru": "Фото чека прикреплено",  # NATIVE-READ
    },
    "staff.expense.send": {
        "en": "Send for approval",
        "uz": "Tasdiqlashga yuborish",  # NATIVE-READ
        "ru": "Отправить на утверждение",  # NATIVE-READ
    },
    # The office's decision on a claim, pushed to the driver (`/internal/expense-event`).
    "staff.expense.notify.approved": {
        "en": "✅ Expense approved · {category} · {amount} · Hand in now: {hand_in_now}",
        "uz": "✅ Xarajat tasdiqlandi · {category} · {amount} · Hozir topshiring: {hand_in_now}",  # NATIVE-READ
        "ru": "✅ Расход утверждён · {category} · {amount} · Сдать сейчас: {hand_in_now}",  # NATIVE-READ
    },
    "staff.expense.notify.approved_less": {
        "en": "✅ Approved {approved_amount} of {amount} · hand in the other {difference} with your cash",
        "uz": "✅ {amount} dan {approved_amount} tasdiqlandi · qolgan {difference} ni naqdingiz bilan topshiring",  # NATIVE-READ
        "ru": "✅ Утверждено {approved_amount} из {amount} · остальные {difference} сдайте вместе с наличными",  # NATIVE-READ
    },
    "staff.expense.notify.rejected": {
        "en": "❌ Not approved · {reason} · hand in this {amount} with your cash",
        "uz": "❌ Tasdiqlanmadi · {reason} · bu {amount} ni naqdingiz bilan topshiring",  # NATIVE-READ
        "ru": "❌ Не утверждено · {reason} · сдайте эти {amount} вместе с наличными",  # NATIVE-READ
    },
    "staff.expense.notify.approval_undone": {
        "en": "↩️ Approval undone · {category} {amount} is waiting for a new decision",
        "uz": "↩️ Tasdiq bekor qilindi · {category} {amount} yangi qarorni kutmoqda",  # NATIVE-READ
        "ru": "↩️ Утверждение отменено · {category} {amount} ожидает нового решения",  # NATIVE-READ
    },
    # Van-stock pushes to the driver (`/internal/stock-event`, spec 2026-11-18 §6.13-§6.17, §6.24). uz is the spec's
    # own wording where it gives one ("Ofis (", "To'g'rimi?", "Roziman", "Izoh yozish", "Nechta oldingiz?",
    # "Qayd qilindi. Mashinada: …"). One message per `STOCK_EVENTS` event; its first line, where the event has kinds,
    # from the families below.
    "staff.stock.notify.load_recorded": {
        "en": "{title}\n{lines}\nIs this right?",
        "uz": "{title}\n{lines}\nTo'g'rimi?",  # NATIVE-READ
        "ru": "{title}\n{lines}\nВсё верно?",  # NATIVE-READ
    },
    "staff.stock.notify.count_recorded": {
        "en": "{title}\n{lines}",
        "uz": "{title}\n{lines}",  # NATIVE-READ
        "ru": "{title}\n{lines}",  # NATIVE-READ
    },
    "staff.stock.notify.handover_count": {
        "en": "{title}\n{lines}",
        "uz": "{title}\n{lines}",  # NATIVE-READ
        "ru": "{title}\n{lines}",  # NATIVE-READ
    },
    "staff.stock.notify.handover_result": {
        "en": "🔎 You counted {vehicle}, taking it over from {outgoing}:\n{lines}\nSent to {outgoing} to confirm.",
        "uz": "🔎 Siz {vehicle} ni {outgoing} dan qabul qilib sanadingiz:\n{lines}\n{outgoing} ga tasdiqlash uchun yuborildi.",  # NATIVE-READ
        "ru": "🔎 Вы пересчитали {vehicle}, принимая её от {outgoing}:\n{lines}\nОтправлено {outgoing} на подтверждение.",  # NATIVE-READ
    },
    "staff.stock.notify.case_opened": {
        "en": "⚠️ {kind} · {place}\n{product}: {quantity} · {date}\nPlease write what happened.",
        "uz": "⚠️ {kind} · {place}\n{product}: {quantity} ta · {date}\nNima bo'lganini izoh bilan yozing.",  # NATIVE-READ
        "ru": "⚠️ {kind} · {place}\n{product}: {quantity} шт. · {date}\nНапишите, что произошло.",  # NATIVE-READ
    },
    # A disputed load's one ✍️ request (B22): `{lines}` is one "• product ×n" line per product of the load.
    "staff.stock.notify.case_opened_load": {
        "en": "⚠️ {kind} · {place}\n{lines}\n{date}\nPlease write what happened — one explanation covers the whole load.",
        "uz": "⚠️ {kind} · {place}\n{lines}\n{date}\nNima bo'lganini yozing — bitta izoh butun yuk uchun.",  # NATIVE-READ
        "ru": "⚠️ {kind} · {place}\n{lines}\n{date}\nНапишите, что произошло, — одно объяснение на всю загрузку.",  # NATIVE-READ
    },
    "staff.stock.notify.case_decided": {
        "en": "📋 Decision: {decision}\n{kind} · {place}\n{product}: {quantity}",
        "uz": "📋 Qaror: {decision}\n{kind} · {place}\n{product}: {quantity} ta",  # NATIVE-READ
        "ru": "📋 Решение: {decision}\n{kind} · {place}\n{product}: {quantity} шт.",  # NATIVE-READ
    },
    "staff.stock.notify.transfer_incoming": {
        "en": "{sender} is giving you 🚚 van stock: {products}. How many did you get?",
        "uz": "{sender} sizga 🚚 tovar bermoqda: {products}. Nechta oldingiz?",  # NATIVE-READ
        "ru": "{sender} передаёт вам 🚚 товар: {products}. Сколько вы получили?",  # NATIVE-READ
    },
    "staff.stock.notify.transfer_outcome": {
        "en": "{title}\n{lines}",
        "uz": "{title}\n{lines}",  # NATIVE-READ
        "ru": "{title}\n{lines}",  # NATIVE-READ
    },
    # The receiver's reminder; the sender's is `staff.stock.reminder_to_sender`.
    "staff.stock.notify.transfer_reminder": {
        "en": "⏰ {sender} gave you 🚚 van stock at {time} and it still waits for your count: {products}. How many did you get?",
        "uz": "⏰ {sender} {time} da bergan 🚚 tovarga hali javob bermadingiz: {products}. Nechta oldingiz?",  # NATIVE-READ
        "ru": "⏰ {sender} передал вам 🚚 товар в {time}, а вы ещё не ответили: {products}. Сколько вы получили?",  # NATIVE-READ
    },
    "staff.stock.reminder_to_sender": {
        "en": "⏰ {receiver} has not answered the 🚚 van stock you gave at {time}: {products}. The units stay in transit until then.",
        "uz": "⏰ {receiver} siz {time} da bergan 🚚 tovarga hali javob bermadi: {products}. Javob bergunicha tovar yo'lda turadi.",  # NATIVE-READ
        "ru": "⏰ {receiver} ещё не ответил на 🚚 товар, который вы передали в {time}: {products}. До ответа товар считается в пути.",  # NATIVE-READ
    },
    # `count_closed`: the office closed a count its driver had not answered (spec 2026-12-16 §5.4). The office's
    # reason is its own note and is not sent.
    "staff.stock.count_closed": {
        "en": "The office closed the count of {van}. You no longer need to answer it.",
        "uz": "Ofis {van} sanog'ini yopdi. Endi unga javob berishingiz shart emas.",  # NATIVE-READ
        "ru": "Офис закрыл пересчёт {van}. Отвечать на него больше не нужно.",  # NATIVE-READ
    },
    # 🔄 Hand over's van-stock branch and the receiver's blind count (spec 2026-11-18 §6.17, Task 38). uz is the
    # spec's own wording where it gives one ("Suv", "Olmadim", "Nechta oldingiz?"). Button labels carry no icon (the
    # keyboard adds it). The receiver's texts never name a number sent.
    "staff.stock.give.choice_title": {
        "en": "🔄 What are you handing over?",
        "uz": "🔄 Nimani berasiz?",  # NATIVE-READ
        "ru": "🔄 Что вы передаёте?",  # NATIVE-READ
    },
    "staff.stock.give.water": {
        "en": "Water",
        "uz": "Suv",  # NATIVE-READ
        "ru": "Вода",  # NATIVE-READ
    },
    "staff.stock.give.choose_receiver": {
        "en": "🚚 Who are you giving van stock to? Drivers on another van:",
        "uz": "🚚 Tovarni kimga berasiz? Boshqa mashinadagi haydovchilar:",  # NATIVE-READ
        "ru": "🚚 Кому передаёте товар? Водители на другой машине:",  # NATIVE-READ
    },
    "staff.stock.give.join_hint": {
        "en": "There is only one van now. To hand van stock to another driver, he joins the trip on your van.",
        "uz": "Hozir faqat bitta mashina bor. Tovarni boshqa haydovchiga berish uchun u mashinangizdagi reysga qo'shilsin.",  # NATIVE-READ
        "ru": "Сейчас машина только одна. Чтобы передать товар другому водителю, пусть он присоединится к рейсу на вашей машине.",  # NATIVE-READ
    },
    "staff.stock.give.no_recipients": {
        "en": "No driver is on another van right now.",
        "uz": "Hozir boshqa mashinada haydovchi yo'q.",  # NATIVE-READ
        "ru": "Сейчас на другой машине нет водителей.",  # NATIVE-READ
    },
    "staff.stock.give.nothing_free": {
        "en": "Nothing on your van is free to hand over: every unit is promised to your stops.",
        "uz": "Mashinangizda beradigan bo'sh tovar yo'q: hammasi buyurtmalaringizga ajratilgan.",  # NATIVE-READ
        "ru": "В вашей машине нет свободного товара: всё отложено под ваши заказы.",  # NATIVE-READ
    },
    "staff.stock.give.send_title": {
        "en": "🚚 What are you handing over? ({receiver})",
        "uz": "🚚 Nimani berasiz? ({receiver})",  # NATIVE-READ
        "ru": "🚚 Что вы передаёте? ({receiver})",  # NATIVE-READ
    },
    "staff.stock.give.sent": {
        "en": "🚚 Handed to {receiver}:\n{lines}\nThe units stay in transit until {receiver} counts them.",
        "uz": "🚚 {receiver} ga berildi:\n{lines}\n{receiver} sanab javob berguncha tovar yo'lda turadi.",  # NATIVE-READ
        "ru": "🚚 Передано {receiver}:\n{lines}\nТовар в пути, пока {receiver} не пересчитает его.",  # NATIVE-READ
    },
    "staff.stock.give.cancel_button": {
        "en": "Cancel the handover",
        "uz": "Berishni bekor qilish",  # NATIVE-READ
        "ru": "Отменить передачу",  # NATIVE-READ
    },
    "staff.stock.receive.count_button": {
        "en": "Type what I got",
        "uz": "Nechta olganimni yozaman",  # NATIVE-READ
        "ru": "Ввести, сколько получил",  # NATIVE-READ
    },
    "staff.stock.receive.reject_button": {
        "en": "I didn't get it",
        "uz": "Olmadim",  # NATIVE-READ
        "ru": "Не получил",  # NATIVE-READ
    },
    "staff.stock.receive.prompt": {
        "en": "{product}: how many did you get? Type a number (0 is fine).",
        "uz": "{product}: nechta oldingiz? Son yozing (0 ham bo'ladi).",  # NATIVE-READ
        "ru": "{product}: сколько вы получили? Введите число (можно 0).",  # NATIVE-READ
    },
    "staff.stock.receive.reject_confirm": {
        "en": "Didn't get it? The units go back to {sender}'s van and the office is told.",
        "uz": "Olmadingizmi? Tovar {sender} mashinasiga qaytadi va ofisga xabar beriladi.",  # NATIVE-READ
        "ru": "Не получили? Товар вернётся в машину {sender}, офис получит уведомление.",  # NATIVE-READ
    },
    "staff.stock.receive.reject_yes": {
        "en": "Yes, I didn't get it",
        "uz": "Ha, olmadim",  # NATIVE-READ
        "ru": "Да, не получил",  # NATIVE-READ
    },
    # The inbox (📥): a van-stock transfer's row and its two buttons, named by its sender (B-26), never by a number.
    "staff.stock.inbox_row": {
        "en": "📥 {sender} is giving you 🚚 van stock: {products}",
        "uz": "📥 {sender} sizga 🚚 tovar bermoqda: {products}",  # NATIVE-READ
        "ru": "📥 {sender} передаёт вам 🚚 товар: {products}",  # NATIVE-READ
    },
    "staff.stock.inbox.count_button": {
        "en": "{sender}: type what I got",
        "uz": "{sender}: nechta olganimni yozaman",  # NATIVE-READ
        "ru": "{sender}: ввести, сколько получил",  # NATIVE-READ
    },
    "staff.stock.inbox.reject_button": {
        "en": "{sender}: I didn't get it",
        "uz": "{sender}: olmadim",  # NATIVE-READ
        "ru": "{sender}: не получил",  # NATIVE-READ
    },
    # The inbox's 📤 section (B13): the driver's own van-stock transfers still waiting for the receiver's count, with
    # the numbers he sent, each with ↩️ named by its receiver (the receipt's Cancel, `stock_transfer_cancel_<id>`).
    "staff.stock.inbox.outgoing_title": {
        "en": "📤 Sent by you, waiting for the count:",
        "uz": "📤 Siz yuborgan, sanoq kutilmoqda:",  # NATIVE-READ
        "ru": "📤 Вы отправили, ждут пересчёта:",  # NATIVE-READ
    },
    "staff.stock.inbox.outgoing_row": {
        "en": "📤 To {receiver}: {lines}",
        "uz": "📤 Qabul qiluvchi: {receiver} — {lines}",  # NATIVE-READ
        "ru": "📤 Получатель: {receiver} — {lines}",  # NATIVE-READ
    },
    "staff.stock.inbox.cancel_button": {
        "en": "{receiver}: take it back",
        "uz": "{receiver}: qaytarib olaman",  # NATIVE-READ
        "ru": "{receiver}: забрать обратно",  # NATIVE-READ
    },
    # Why a van-stock transfer is refused (`StockTransferBlock`, the family `staff.stock.transfer_block`): the Give's
    # Send and the receiver's count, each saying what the driver can do (STOCK_TRANSFER_BLOCKED `details.block_code`).
    "staff.stock.transfer_block.not_accountable": {
        "en": "Only the driver who answers for the van can hand its stock over. Open the 🚚 screen to see who answers for it.",
        "uz": "Mashinadagi tovarni faqat unga javobgar haydovchi bera oladi. Kim javobgarligini 🚚 oynasida ko'ring.",  # NATIVE-READ
        "ru": "Передать товар из машины может только ответственный за неё водитель. Кто отвечает — смотрите на экране 🚚.",  # NATIVE-READ
    },
    "staff.stock.transfer_block.receiver_no_vehicle": {
        "en": 'The receiving driver is not on a van right now, so the stock has nowhere to land. He opens a trip on his van first, or answers "I didn\'t get it".',
        "uz": 'Qabul qiluvchi haydovchi hozir mashinada emas, tovar tushadigan joy yo\'q. U avval mashinasida reys ochsin yoki "Olmadim" deb javob bersin.',  # NATIVE-READ
        "ru": "Принимающий водитель сейчас не на машине, товару некуда попасть. Пусть сначала откроет рейс на своей машине или ответит «Не получил».",  # NATIVE-READ
    },
    "staff.stock.transfer_block.same_vehicle": {
        "en": "You are both on the same van, so there is nothing to hand over: the stock is already on it.",
        "uz": "Ikkalangiz bitta mashinadasiz, berishning hojati yo'q: tovar allaqachon shu mashinada.",  # NATIVE-READ
        "ru": "Вы оба на одной машине, передавать нечего: товар уже в ней.",  # NATIVE-READ
    },
    "staff.stock.transfer_block.open_case": {
        "en": "A van has an open stock case. Write your explanation on the 🚚 screen; transfers wait until the office decides it.",
        "uz": "Mashinada ochiq holat bor. 🚚 oynasida izohingizni yozing; ofis qaror qilgunicha o'tkazmalar kutadi.",  # NATIVE-READ
        "ru": "По машине открыто расхождение. Напишите объяснение на экране 🚚; передачи ждут решения офиса.",  # NATIVE-READ
    },
    "staff.stock.transfer_block.recount_pending": {
        "en": "A van's disputed count waits for the office's recount. Try again after the office recounts it.",
        "uz": "Mashinaning e'tirozli sanog'i ofis qayta sanashini kutmoqda. Ofis qayta sanagach, yana urinib ko'ring.",  # NATIVE-READ
        "ru": "Оспоренный пересчёт машины ждёт повторного пересчёта офисом. Попробуйте снова после него.",  # NATIVE-READ
    },
    "staff.stock.transfer_block.promised_to_stops": {
        "en": "That is more than is free on your van: some units are promised to your stops on the way. Check the free figures on the 🚚 screen.",
        "uz": "Bu mashinangizdagi bo'sh tovardan ko'p: bir qismi yo'ldagi buyurtmalaringizga ajratilgan. Bo'sh sonini 🚚 oynasida ko'ring.",  # NATIVE-READ
        "ru": "Это больше, чем свободно в машине: часть отложена под ваши заказы в пути. Свободное количество — на экране 🚚.",  # NATIVE-READ
    },
    # The van-stock Give's slip above a line's cap (the published `free`): the prompt under it names the cap again.
    "staff.stock.give.over_free": {
        "en": "At most {max} can be handed over.",
        "uz": "Ko'pi bilan {max} ta berish mumkin.",  # NATIVE-READ
        "ru": "Можно передать не больше {max}.",  # NATIVE-READ
    },
    # A load's first line, per `StockLoadKind`.
    "staff.stock.load_kind.load": {
        "en": "📦 The office ({actor}) loaded onto {vehicle}:",
        "uz": "📦 Ofis ({actor}) {vehicle} ga yukladi:",  # NATIVE-READ
        "ru": "📦 Офис ({actor}) загрузил в {vehicle}:",  # NATIVE-READ
    },
    "staff.stock.load_kind.return": {
        "en": "📤 The office ({actor}) took off {vehicle}:",
        "uz": "📤 Ofis ({actor}) {vehicle} dan oldi:",  # NATIVE-READ
        "ru": "📤 Офис ({actor}) снял с {vehicle}:",  # NATIVE-READ
    },
    "staff.stock.load_kind.correction": {
        "en": "🛠 The office ({actor}) corrected the record and added to {vehicle}:",
        "uz": "🛠 Ofis ({actor}) tuzatish bilan {vehicle} ga qo'shdi:",  # NATIVE-READ
        "ru": "🛠 Офис ({actor}) исправил запись и добавил в {vehicle}:",  # NATIVE-READ
    },
    # A load kind this bot has no sentence for (a newer backend): a neutral line with the same placeholders.
    "staff.stock.load_kind.unknown": {
        "en": "🚚 {actor} recorded stock on {vehicle}",
        "uz": "🚚 {actor} {vehicle} uchun tovar yozdi",  # NATIVE-READ
        "ru": "🚚 {actor} записал товар на {vehicle}",  # NATIVE-READ
    },
    # A count's first line, per `StockCountKind` (the handover count is the incoming driver's, never the office's).
    "staff.stock.count_kind.office": {
        "en": "🔎 The office ({counter}) counted {vehicle} at {time}:",
        "uz": "🔎 Ofis ({counter}) {time} da {vehicle} ni sanadi:",  # NATIVE-READ
        "ru": "🔎 Офис ({counter}) пересчитал {vehicle} в {time}:",  # NATIVE-READ
    },
    "staff.stock.count_kind.recount": {
        "en": "🔎 The office ({counter}) recounted {vehicle} at {time}:",
        "uz": "🔎 Ofis ({counter}) {time} da {vehicle} ni qayta sanadi:",  # NATIVE-READ
        "ru": "🔎 Офис ({counter}) повторно пересчитал {vehicle} в {time}:",  # NATIVE-READ
    },
    "staff.stock.count_kind.handover": {
        "en": "🔎 {incoming} counted {vehicle} when taking it over:",
        "uz": "🔎 {incoming} {vehicle} ni qabul qilishda sanadi:",  # NATIVE-READ
        "ru": "🔎 {incoming} пересчитал {vehicle} при приёме:",  # NATIVE-READ
    },
    # A count kind this bot has no sentence for (a newer backend): a neutral line with the same placeholders.
    "staff.stock.count_kind.unknown": {
        "en": "🔢 {counter} counted {vehicle} ({time})",
        "uz": "🔢 {counter} {vehicle}ni sanadi ({time})",  # NATIVE-READ
        "ru": "🔢 {counter} пересчитал {vehicle} ({time})",  # NATIVE-READ
    },
    # A count line whose record differs ("(qaydda 3)", spec §6.15); a matching line prints the counted figure only.
    "staff.stock.line.counted_expected": {
        "en": "• {product}: {counted} (on record {expected})",
        "uz": "• {product}: {counted} (qaydda {expected})",  # NATIVE-READ
        "ru": "• {product}: {counted} (по записи {expected})",  # NATIVE-READ
    },
    "staff.stock.line.sent_counted": {
        "en": "• {product}: sent {sent}, counted {counted}",
        "uz": "• {product}: berildi {sent}, sanaldi {counted}",  # NATIVE-READ
        "ru": "• {product}: передано {sent}, пересчитано {counted}",  # NATIVE-READ
    },
    "staff.stock.line.sent": {
        "en": "• {product}: sent {sent}",
        "uz": "• {product}: berildi {sent}",  # NATIVE-READ
        "ru": "• {product}: передано {sent}",  # NATIVE-READ
    },
    "staff.stock.warehouse": {
        "en": "Warehouse",
        "uz": "Ombor",  # NATIVE-READ
        "ru": "Склад",  # NATIVE-READ
    },
    # A case's kind, per `StockCaseKind`.
    "staff.stock.case_kind.van_short": {
        "en": "Van count short",
        "uz": "Mashinada kam chiqdi",  # NATIVE-READ
        "ru": "Недостача в машине",  # NATIVE-READ
    },
    "staff.stock.case_kind.van_over": {
        "en": "Van count over",
        "uz": "Mashinada ortiqcha chiqdi",  # NATIVE-READ
        "ru": "Излишек в машине",  # NATIVE-READ
    },
    "staff.stock.case_kind.load_disputed": {
        "en": "Load disputed",
        "uz": "Yuklama bo'yicha e'tiroz",  # NATIVE-READ
        "ru": "Спор по загрузке",  # NATIVE-READ
    },
    "staff.stock.case_kind.delivered_unrecorded": {
        "en": "Delivered without a recorded unit",
        "uz": "Qayd qilinmagan tovar yetkazildi",  # NATIVE-READ
        "ru": "Доставлено без записи в машине",  # NATIVE-READ
    },
    "staff.stock.case_kind.transfer_short": {
        "en": "Transfer short",
        "uz": "O'tkazmada kam chiqdi",  # NATIVE-READ
        "ru": "Недостача при передаче",  # NATIVE-READ
    },
    "staff.stock.case_kind.transfer_over": {
        "en": "Transfer over",
        "uz": "O'tkazmada ortiqcha chiqdi",  # NATIVE-READ
        "ru": "Излишек при передаче",  # NATIVE-READ
    },
    "staff.stock.case_kind.warehouse_short": {
        "en": "Warehouse count short",
        "uz": "Omborda kam chiqdi",  # NATIVE-READ
        "ru": "Недостача на складе",  # NATIVE-READ
    },
    "staff.stock.case_kind.warehouse_over": {
        "en": "Warehouse count over",
        "uz": "Omborda ortiqcha chiqdi",  # NATIVE-READ
        "ru": "Излишек на складе",  # NATIVE-READ
    },
    # A case's decision, per `StockCaseDecision`.
    "staff.stock.case_decision.found": {
        "en": "Found",
        "uz": "Topildi",  # NATIVE-READ
        "ru": "Найдено",  # NATIVE-READ
    },
    "staff.stock.case_decision.counting_error": {
        "en": "Counting error",
        "uz": "Sanashda xato",  # NATIVE-READ
        "ru": "Ошибка пересчёта",  # NATIVE-READ
    },
    "staff.stock.case_decision.charge": {
        "en": "Charged to the driver",
        "uz": "Haydovchiga hisoblandi",  # NATIVE-READ
        "ru": "Начислено водителю",  # NATIVE-READ
    },
    "staff.stock.case_decision.write_off": {
        "en": "Written off",
        "uz": "Hisobdan chiqarildi",  # NATIVE-READ
        "ru": "Списано",  # NATIVE-READ
    },
    "staff.stock.case_decision.load_not_recorded": {
        "en": "The load was not recorded",
        "uz": "Yuklama qayd qilinmagan edi",  # NATIVE-READ
        "ru": "Загрузка не была записана",  # NATIVE-READ
    },
    "staff.stock.case_decision.not_company_stock": {
        "en": "Not company stock",
        "uz": "Kompaniya tovari emas",  # NATIVE-READ
        "ru": "Не товар компании",  # NATIVE-READ
    },
    "staff.stock.case_decision.recorded_right": {
        "en": "Recorded right",
        "uz": "To'g'ri qayd qilingan",  # NATIVE-READ
        "ru": "Записано верно",  # NATIVE-READ
    },
    "staff.stock.case_decision.corrected": {
        "en": "Corrected",
        "uz": "Tuzatildi",  # NATIVE-READ
        "ru": "Исправлено",  # NATIVE-READ
    },
    "staff.stock.case_decision.back_to_sender": {
        "en": "Back to the sending van",
        "uz": "Bergan mashinaga qaytarildi",  # NATIVE-READ
        "ru": "Возвращено в машину отправителя",  # NATIVE-READ
    },
    "staff.stock.case_decision.receiver_has_them": {
        "en": "The receiving van has them",
        "uz": "Olgan mashinada bor",  # NATIVE-READ
        "ru": "Они в машине получателя",  # NATIVE-READ
    },
    "staff.stock.case_decision.superseded": {
        "en": "Closed by the recount",
        "uz": "Qayta sanash bilan yopildi",  # NATIVE-READ
        "ru": "Закрыто пересчётом",  # NATIVE-READ
    },
    # A write-off's reason, per `StockWriteOffReason` ("charged" is seeded for the family; a Charge's message
    # already names it).
    "staff.stock.write_off_reason.damaged": {
        "en": "damaged",
        "uz": "shikastlangan",  # NATIVE-READ
        "ru": "повреждено",  # NATIVE-READ
    },
    "staff.stock.write_off_reason.lost": {
        "en": "lost",
        "uz": "yo'qolgan",  # NATIVE-READ
        "ru": "утеряно",  # NATIVE-READ
    },
    "staff.stock.write_off_reason.theft_reported": {
        "en": "theft reported",
        "uz": "o'g'irlik haqida xabar berilgan",  # NATIVE-READ
        "ru": "заявлено о краже",  # NATIVE-READ
    },
    "staff.stock.write_off_reason.entry_error": {
        "en": "entry error",
        "uz": "kiritishda xato",  # NATIVE-READ
        "ru": "ошибка ввода",  # NATIVE-READ
    },
    "staff.stock.write_off_reason.charged": {
        "en": "charged to the driver",
        "uz": "haydovchiga hisoblangan",  # NATIVE-READ
        "ru": "начислено водителю",  # NATIVE-READ
    },
    "staff.stock.case.reason_line": {
        "en": "Reason: {reason}",
        "uz": "Sabab: {reason}",  # NATIVE-READ
        "ru": "Причина: {reason}",  # NATIVE-READ
    },
    # A record for the accountant, never a deduction (spec §6.16).
    "staff.stock.case.charge_line": {
        "en": "Recorded charge: {amount}",
        "uz": "Hisoblangan summa: {amount}",  # NATIVE-READ
        "ru": "Начисленная сумма: {amount}",  # NATIVE-READ
    },
    # A transfer's ending, per `StockTransferStatus` (`pending` is the fallback first line of an unknown status).
    "staff.stock.transfer_status.pending": {
        "en": "🚚 {sender} → {receiver}: the transfer is waiting for an answer:",
        "uz": "🚚 {sender} → {receiver}: o'tkazma javob kutmoqda:",  # NATIVE-READ
        "ru": "🚚 {sender} → {receiver}: передача ждёт ответа:",  # NATIVE-READ
    },
    "staff.stock.transfer_status.received": {
        "en": "✅ {receiver} received the 🚚 van stock from {sender} ({from_van} → {to_van}):",
        "uz": "✅ {receiver} {sender} bergan 🚚 tovarni qabul qildi ({from_van} → {to_van}):",  # NATIVE-READ
        "ru": "✅ {receiver} принял 🚚 товар от {sender} ({from_van} → {to_van}):",  # NATIVE-READ
    },
    "staff.stock.transfer_status.different": {
        "en": "⚠️ {receiver} counted a different number of the 🚚 van stock from {sender} ({from_van} → {to_van}). The office will check the difference:",
        "uz": "⚠️ {receiver} {sender} bergan 🚚 tovarni boshqa son bilan qabul qildi ({from_van} → {to_van}). Farqni ofis tekshiradi:",  # NATIVE-READ
        "ru": "⚠️ {receiver} насчитал другое количество 🚚 товара от {sender} ({from_van} → {to_van}). Разницу проверит офис:",  # NATIVE-READ
    },
    "staff.stock.transfer_status.rejected": {
        "en": "❌ {receiver} did not receive the 🚚 van stock from {sender}. It is back on {from_van}:",
        "uz": "❌ {receiver} {sender} bergan 🚚 tovarni olmadi. Tovar {from_van} ga qaytdi:",  # NATIVE-READ
        "ru": "❌ {receiver} не получил 🚚 товар от {sender}. Он вернулся в {from_van}:",  # NATIVE-READ
    },
    "staff.stock.transfer_status.cancelled": {
        "en": "↩️ {sender} cancelled the 🚚 van stock transfer to {receiver}. It is back on {from_van}:",
        "uz": "↩️ {sender} {receiver} ga 🚚 tovar berishni bekor qildi. Tovar {from_van} ga qaytdi:",  # NATIVE-READ
        "ru": "↩️ {sender} отменил передачу 🚚 товара для {receiver}. Он вернулся в {from_van}:",  # NATIVE-READ
    },
    # `cancelled` when the office did it (`_outcome`'s `cancelled_by_office`): both drivers read it.
    "staff.stock.transfer_status.cancelled_by_office": {
        "en": "↩️ The office cancelled the 🚚 van stock transfer from {sender} to {receiver}. It is back on {from_van}:",
        "uz": "↩️ Ofis {sender} dan {receiver} ga 🚚 tovar o'tkazmasini bekor qildi. Tovar {from_van} ga qaytdi:",  # NATIVE-READ
        "ru": "↩️ Офис отменил передачу 🚚 товара от {sender} для {receiver}. Он вернулся в {from_van}:",  # NATIVE-READ
    },
    # A transfer status this bot has no sentence for (a newer backend): a neutral line with the same placeholders.
    "staff.stock.transfer_status.unknown": {
        "en": "🚚 Transfer {sender} → {receiver}: status updated",
        "uz": "🚚 O'tkazma {sender} → {receiver}: holati yangilandi",  # NATIVE-READ
        "ru": "🚚 Передача {sender} → {receiver}: статус обновлён",  # NATIVE-READ
    },
    # The answer buttons and what each answer replies.
    "staff.stock.answer.correct": {
        "en": "✅ Correct",
        "uz": "✅ To'g'ri",  # NATIVE-READ
        "ru": "✅ Верно",  # NATIVE-READ
    },
    "staff.stock.answer.not_correct": {
        "en": "❌ Not correct",
        "uz": "❌ Noto'g'ri",  # NATIVE-READ
        "ru": "❌ Неверно",  # NATIVE-READ
    },
    "staff.stock.answer.agree": {
        "en": "✅ I agree",
        "uz": "✅ Roziman",  # NATIVE-READ
        "ru": "✅ Согласен",  # NATIVE-READ
    },
    "staff.stock.answer.disagree": {
        "en": "❌ I disagree",
        "uz": "❌ Rozi emasman",  # NATIVE-READ
        "ru": "❌ Не согласен",  # NATIVE-READ
    },
    "staff.stock.answer.load_correct": {
        "en": "Recorded. On the van: {on_board}",
        "uz": "Qayd qilindi. Mashinada: {on_board}",  # NATIVE-READ
        "ru": "Записано. В машине: {on_board}",  # NATIVE-READ
    },
    "staff.stock.answer.load_correct_empty": {
        "en": "Recorded. Nothing is on the van now.",
        "uz": "Qayd qilindi. Mashinada hozir tovar yo'q.",  # NATIVE-READ
        "ru": "Записано. В машине сейчас нет товара.",  # NATIVE-READ
    },
    "staff.stock.answer.load_not_correct": {
        "en": "Recorded: not correct. The office will check it.",
        "uz": "Qayd qilindi: noto'g'ri. Ofis tekshiradi.",  # NATIVE-READ
        "ru": "Записано: неверно. Офис проверит.",  # NATIVE-READ
    },
    "staff.stock.answer.count_agreed": {
        "en": "Recorded: you agree.",
        "uz": "Qayd qilindi: rozisiz.",  # NATIVE-READ
        "ru": "Записано: вы согласны.",  # NATIVE-READ
    },
    "staff.stock.answer.count_disagreed": {
        "en": "Recorded: you disagree.",
        "uz": "Qayd qilindi: rozi emassiz.",  # NATIVE-READ
        "ru": "Записано: вы не согласны.",  # NATIVE-READ
    },
    # The ✍️ explanation of a case that names the driver.
    "staff.stock.case.explain_button": {
        "en": "✍️ Write an explanation",
        "uz": "✍️ Izoh yozish",  # NATIVE-READ
        "ru": "✍️ Написать объяснение",  # NATIVE-READ
    },
    "staff.stock.case.explain_prompt": {
        "en": "✍️ Write what happened, in one message.",
        "uz": "✍️ Nima bo'lganini bitta xabarda yozing.",  # NATIVE-READ
        "ru": "✍️ Напишите одним сообщением, что произошло.",  # NATIVE-READ
    },
    "staff.stock.case.explained": {
        "en": "Your explanation is recorded.",
        "uz": "Izohingiz qayd qilindi.",  # NATIVE-READ
        "ru": "Ваше объяснение записано.",  # NATIVE-READ
    },
    # The driver's 🚚 van-stock screen (spec 2026-11-18 §6.24): the Cash hub's row and the STOCK_NOT_ON_BOARD remedy.
    # uz is the spec's own wording where it gives one (the title, the line, "Oxirgi sanash", the case line,
    # "Kutilayotganlar", the three no-van reasons and the short sentence of §6.14).
    "staff.menu.van_stock": {
        "en": "Van stock",
        "uz": "Mashinadagi tovar",
        "ru": "Товар в машине",  # NATIVE-READ
    },
    "staff.stock.screen.title_mine": {
        "en": "🚚 {vehicle} — you answer for it",
        "uz": "🚚 {vehicle} — javobgar: siz",
        "ru": "🚚 {vehicle} — отвечаете вы",  # NATIVE-READ
    },
    "staff.stock.screen.title_other": {
        "en": "🚚 {vehicle} — {owner} answers for it",
        "uz": "🚚 {vehicle} — {owner} javobgar",
        "ru": "🚚 {vehicle} — отвечает {owner}",  # NATIVE-READ
    },
    # One accessory on the van; the `_promised` form while stops under way are promised some of it.
    "staff.stock.screen.line": {
        "en": "{product}: {on_board} · free {free}",
        "uz": "{product}: {on_board} · bo'sh {free}",
        "ru": "{product}: {on_board} · свободно {free}",  # NATIVE-READ
    },
    "staff.stock.screen.line_promised": {
        "en": "{product}: {on_board} · for orders {promised} · free {free}",
        "uz": "{product}: {on_board} · buyurtmalarga {promised} · bo'sh {free}",
        "ru": "{product}: {on_board} · на заказы {promised} · свободно {free}",  # NATIVE-READ
    },
    "staff.stock.screen.empty": {
        "en": "No items are on the van.",
        "uz": "Mashinada tovar yo'q.",  # NATIVE-READ
        "ru": "В машине нет товара.",  # NATIVE-READ
    },
    # The van's last office or handover count, and whether every product matched the record.
    "staff.stock.screen.last_count_matched": {
        "en": "Last count: {time} ✅",
        "uz": "Oxirgi sanash: {time} ✅",
        "ru": "Последний пересчёт: {time} ✅",  # NATIVE-READ
    },
    "staff.stock.screen.last_count_differs": {
        "en": "Last count: {time} ⚠️ it differed from the record",
        "uz": "Oxirgi sanash: {time} ⚠️ qayddan farq qildi",  # NATIVE-READ
        "ru": "Последний пересчёт: {time} ⚠️ не совпал с записью",  # NATIVE-READ
    },
    # The van-stock transfers waiting for the driver's count; opens the transfers inbox.
    "staff.stock.screen.incoming": {
        "en": "Waiting ({n})",
        "uz": "Kutilayotganlar ({n})",
        "ru": "Ожидают ({n})",  # NATIVE-READ
    },
    # The driver's own van-stock transfers still waiting for their receiver (B13); opens the same inbox.
    "staff.stock.screen.outgoing": {
        "en": "Sent ({n})",
        "uz": "Yuborilgan ({n})",  # NATIVE-READ
        "ru": "Отправлено ({n})",  # NATIVE-READ
    },
    # A case waiting for the driver's explanation, per `StockCaseKind` (`STOCK_SCREEN_CASE_KEYS`).
    "staff.stock.screen.case.van_short": {
        "en": "⚠️ {date} count: {product} −{quantity} — explanation needed",
        "uz": "⚠️ {date} sanash: {product} −{quantity} — izoh kerak",
        "ru": "⚠️ Пересчёт {date}: {product} −{quantity} — нужно объяснение",  # NATIVE-READ
    },
    "staff.stock.screen.case.van_over": {
        "en": "⚠️ {date} count: {product} +{quantity} — explanation needed",
        "uz": "⚠️ {date} sanash: {product} +{quantity} — izoh kerak",  # NATIVE-READ
        "ru": "⚠️ Пересчёт {date}: {product} +{quantity} — нужно объяснение",  # NATIVE-READ
    },
    "staff.stock.screen.case.load_disputed": {
        "en": "⚠️ {date} load: {product} {quantity} — explanation needed",
        "uz": "⚠️ {date} yuklama: {product} {quantity} ta — izoh kerak",  # NATIVE-READ
        "ru": "⚠️ Загрузка {date}: {product} {quantity} шт. — нужно объяснение",  # NATIVE-READ
    },
    "staff.stock.screen.case.delivered_unrecorded": {
        "en": "⚠️ {date} delivered without a record: {product} {quantity} — explanation needed",
        "uz": "⚠️ {date} qaydsiz yetkazildi: {product} {quantity} ta — izoh kerak",  # NATIVE-READ
        "ru": "⚠️ Доставка без записи {date}: {product} {quantity} шт. — нужно объяснение",  # NATIVE-READ
    },
    "staff.stock.screen.case.transfer_short": {
        "en": "⚠️ {date} transfer: {product} −{quantity} — explanation needed",
        "uz": "⚠️ {date} o'tkazma: {product} −{quantity} — izoh kerak",  # NATIVE-READ
        "ru": "⚠️ Передача {date}: {product} −{quantity} — нужно объяснение",  # NATIVE-READ
    },
    "staff.stock.screen.case.transfer_over": {
        "en": "⚠️ {date} transfer: {product} +{quantity} — explanation needed",
        "uz": "⚠️ {date} o'tkazma: {product} +{quantity} — izoh kerak",  # NATIVE-READ
        "ru": "⚠️ Передача {date}: {product} +{quantity} — нужно объяснение",  # NATIVE-READ
    },
    "staff.stock.screen.case.warehouse_short": {
        "en": "⚠️ {date} warehouse count: {product} −{quantity} — explanation needed",
        "uz": "⚠️ {date} ombor sanashi: {product} −{quantity} — izoh kerak",  # NATIVE-READ
        "ru": "⚠️ Пересчёт склада {date}: {product} −{quantity} — нужно объяснение",  # NATIVE-READ
    },
    "staff.stock.screen.case.warehouse_over": {
        "en": "⚠️ {date} warehouse count: {product} +{quantity} — explanation needed",
        "uz": "⚠️ {date} ombor sanashi: {product} +{quantity} — izoh kerak",  # NATIVE-READ
        "ru": "⚠️ Пересчёт склада {date}: {product} +{quantity} — нужно объяснение",  # NATIVE-READ
    },
    # A case kind this bot has no wording for (a newer backend): a neutral line with the same placeholders.
    "staff.stock.screen.case.unknown": {
        "en": "⚠️ {date}: {product} ×{quantity} — needs an explanation",
        "uz": "⚠️ {date}: {product} ×{quantity} — izoh kerak",  # NATIVE-READ
        "ru": "⚠️ {date}: {product} ×{quantity} — нужно объяснение",  # NATIVE-READ
    },
    # A disputed load's one brief (B22): `{lines}` is every product of the load, "product ×n" comma-separated.
    "staff.stock.screen.case_load_disputed_lines": {
        "en": "⚠️ {date} load: {lines} — explanation needed",
        "uz": "⚠️ {date} yuk: {lines} — izoh kerak",  # NATIVE-READ
        "ru": "⚠️ {date} загрузка: {lines} — нужно объяснение",  # NATIVE-READ
    },
    # Why the driver delivers from no van, per `StockNoVanReason` (`STOCK_NO_VAN_REASON_KEYS`): the 🚚 screen's
    # text and the STOCK_NOT_ON_BOARD refusal's alike.
    "staff.stock.no_van.no_trip": {
        "en": "You are not on an open trip. Open a trip on a van, or join the trip on one.",
        "uz": "Siz ochiq reysda emassiz. Reysni mashinada oching yoki undagi reysga qo'shiling.",
        "ru": "Вы не в открытом рейсе. Откройте рейс на машине или присоединитесь к рейсу на ней.",  # NATIVE-READ
    },
    "staff.stock.no_van.trip_no_vehicle": {
        "en": "This trip was opened without a van, so no items can be delivered from it.",
        "uz": "Bu reys mashinasiz ochilgan, undan tovar yetkazilmaydi.",
        "ru": "Этот рейс открыт без машины, с него товар не доставить.",  # NATIVE-READ
    },
    "staff.stock.no_van.trip_reopened": {
        "en": "You are on an old trip that was reopened. Close it, then open a trip on a van.",
        "uz": "Siz qayta ochilgan eski reysdasiz. Uni yoping, keyin reysni mashinada oching.",
        "ru": "Вы в старом рейсе, который открыли заново. Закройте его, затем откройте рейс на машине.",  # NATIVE-READ
    },
    # STOCK_NOT_ON_BOARD when the van is short: one `.line` per product it lacks (`details.lines`).
    "staff.stock.not_on_board.short": {
        "en": "{lines} Ask the office to record the load.",
        "uz": "{lines} Ofisdan yuklamani qayd qilishni so'rang.",
        "ru": "{lines} Попросите офис записать загрузку.",  # NATIVE-READ
    },
    "staff.stock.not_on_board.line": {
        "en": "This order needs {needed} × {product}; {on_board} recorded on the van.",
        "uz": "Bu buyurtmaga {needed} ta {product} kerak, mashinada qayd qilingani {on_board} ta.",
        "ru": "Для этого заказа нужно {product}: {needed} шт., в машине записано {on_board} шт.",  # NATIVE-READ
    },
    "staff.expense.sent": {
        "en": "Sent for approval: {category} · {amount}",
        "uz": "Tasdiqlashga yuborildi: {category} · {amount}",  # NATIVE-READ
        "ru": "Отправлено на утверждение: {category} · {amount}",  # NATIVE-READ
    },
    "staff.expense.sent_explainer": {
        "en": "It comes off your cash once a manager approves it.",
        "uz": "Menejer tasdiqlagach, naqdingizdan ayriladi.",  # NATIVE-READ
        "ru": "Сумма спишется с ваших наличных после утверждения менеджером.",  # NATIVE-READ
    },
    "staff.expense.hand_in_now_waiting": {
        "en": "Hand in now: {amount} ({waiting} waiting)",
        "uz": "Hozir topshiring: {amount} ({waiting} kutilmoqda)",  # NATIVE-READ
        "ru": "Сдать сейчас: {amount} ({waiting} ожидает)",  # NATIVE-READ
    },
    "staff.menu.my_expenses": {
        "en": "My expenses",
        "uz": "Mening xarajatlarim",  # NATIVE-READ
        "ru": "Мои расходы",  # NATIVE-READ
    },
    "staff.expense.my_expenses": {
        "en": "My expenses",
        "uz": "Mening xarajatlarim",  # NATIVE-READ
        "ru": "Мои расходы",  # NATIVE-READ
    },
    "staff.expense.waiting_header": {
        "en": "Waiting for approval",
        "uz": "Tasdiq kutilmoqda",  # NATIVE-READ
        "ru": "Ожидают утверждения",  # NATIVE-READ
    },
    "staff.expense.decided_header": {
        "en": "Decided",
        "uz": "Ko'rib chiqilgan",  # NATIVE-READ
        "ru": "Рассмотренные",  # NATIVE-READ
    },
    "staff.expense.none": {
        "en": "No expenses yet.",
        "uz": "Hozircha xarajatlar yo'q.",  # NATIVE-READ
        "ru": "Расходов пока нет.",  # NATIVE-READ
    },
    "staff.expense.withdraw": {
        "en": "Withdraw",
        "uz": "Qaytarib olish",  # NATIVE-READ
        "ru": "Отозвать",  # NATIVE-READ
    },
    "staff.expense.withdraw_confirm": {
        "en": "Withdraw this expense? {category} · {amount}",
        "uz": "Bu xarajatni qaytarib olasizmi? {category} · {amount}",  # NATIVE-READ
        "ru": "Отозвать этот расход? {category} · {amount}",  # NATIVE-READ
    },
    "staff.expense.withdrawn": {
        "en": "Expense withdrawn. Hand in now: {amount}",
        "uz": "Xarajat qaytarib olindi. Hozir topshiring: {amount}",  # NATIVE-READ
        "ru": "Расход отозван. Сдать сейчас: {amount}",  # NATIVE-READ
    },
    "staff.error.api.customer_not_found": {
        "en": "This customer account no longer exists.",
        "uz": "Bu mijoz hisobi endi mavjud emas.",
        "ru": "Этого клиента больше нет в системе.",
    },
    "staff.error.api.search_too_short": {
        "en": "Type at least 2 characters to search.",
        "uz": "Qidirish uchun kamida 2 ta belgi kiriting.",
        "ru": "Для поиска введите минимум 2 символа.",
    },
    "staff.error.api.address_not_customers": {
        "en": "That address doesn't belong to this customer. Pick the address again.",
        "uz": "Bu manzil ushbu mijozga tegishli emas. Manzilni qayta tanlang.",
        "ru": "Этот адрес не принадлежит клиенту. Выберите адрес заново.",
    },
    "staff.error.api.product_unavailable": {
        "en": "One of the products is no longer available. Pick the products again.",
        "uz": "Mahsulotlardan biri endi mavjud emas. Mahsulotlarni qayta tanlang.",
        "ru": "Один из товаров больше недоступен. Выберите товары заново.",
    },
    "staff.error.api.address_required": {
        "en": "Pick a delivery address for this order first.",
        "uz": "Avval bu buyurtma uchun yetkazib berish manzilini tanlang.",
        "ru": "Сначала выберите адрес доставки для этого заказа.",
    },
    "staff.error.api.account_inactive": {
        "en": "Your staff account is not active. Ask an administrator to activate it.",
        "uz": "Xodim hisobingiz faol emas. Administratordan uni faollashtirishni so'rang.",
        "ru": "Ваша учётная запись сотрудника неактивна. Попросите администратора её активировать.",
    },
    "staff.error.api.telegram_already_linked": {
        "en": "This Telegram account is already linked to another staff member. Ask an administrator.",
        "uz": "Bu Telegram hisobi allaqachon boshqa xodimga bog'langan. Administratorga murojaat qiling.",
        "ru": "Этот Telegram-аккаунт уже привязан к другому сотруднику. Обратитесь к администратору.",
    },
    # Task 11: sales agents and driver try-outs.
    "staff.error.api.outlet_not_found": {
        "en": "This outlet no longer exists.",
        "uz": "Bu savdo nuqtasi endi mavjud emas.",
        "ru": "Этой торговой точки больше нет.",
    },
    "staff.error.api.outlet_not_assigned": {
        "en": "This outlet is assigned to another agent.",
        "uz": "Bu savdo nuqtasi boshqa agentga biriktirilgan.",
        "ru": "Эта торговая точка закреплена за другим агентом.",
    },
    "staff.error.api.visit_not_found": {
        "en": "This visit no longer exists.",
        "uz": "Bu tashrif endi mavjud emas.",
        "ru": "Этого визита больше нет.",
    },
    "staff.error.api.visit_not_owned": {
        "en": "This visit belongs to another agent.",
        "uz": "Bu tashrif boshqa agentga tegishli.",
        "ru": "Этот визит принадлежит другому агенту.",
    },
    "staff.error.api.agent_payment_method": {
        "en": "Agents can take cash or business-account orders only.",
        "uz": "Agentlar faqat naqd yoki biznes hisob orqali buyurtma qabul qila oladi.",
        "ru": "Агент может принимать только заказы за наличные или через бизнес-счёт.",
    },
    # The basket rule (spec 2026-11-18 §6.1): staff may read the reason the customer never sees.
    "staff.error.api.payment_method_not_offered_for_items": {
        "en": "This basket has an item that is paid in cash only. Choose cash, or change the basket.",
        "uz": "Savatda faqat naqd pulga sotiladigan tovar bor. Naqdni tanlang yoki savatni o'zgartiring.",  # NATIVE-READ
        "ru": "В корзине есть товар, который оплачивается только наличными. Выберите наличные или измените корзину.",  # NATIVE-READ
    },
    "staff.error.api.stats_period_invalid": {
        "en": "That period isn't available. Pick today, this week or this month.",
        "uz": "Bu davr mavjud emas. Bugun, shu hafta yoki shu oyni tanlang.",
        "ru": "Этот период недоступен. Выберите сегодня, эту неделю или этот месяц.",
    },
    "staff.error.api.order_min_amount": {
        "en": "The order total is below the minimum. Add more products.",
        "uz": "Buyurtma summasi eng kam miqdordan past. Yana mahsulot qo'shing.",
        "ru": "Сумма заказа ниже минимальной. Добавьте товары.",
    },
    "staff.error.api.order_min_amount_detail": {
        "en": "The order total must be at least {min_amount}. Add more products.",
        "uz": "Buyurtma summasi kamida {min_amount} bo'lishi kerak. Yana mahsulot qo'shing.",
        "ru": "Сумма заказа должна быть не меньше {min_amount}. Добавьте товары.",
    },
    "staff.error.api.stock_unavailable": {
        "en": "Some products are out of stock right now. Change the basket and try again.",
        "uz": "Ba'zi mahsulotlar hozir omborda yo'q. Savatni o'zgartirib, qayta urinib ko'ring.",
        "ru": "Некоторых товаров сейчас нет в наличии. Измените корзину и повторите.",
    },
    "staff.error.api.stock_answer_stale": {
        "en": "This is already closed, so nothing was changed.",
        "uz": "Bu allaqachon yopilgan, shuning uchun hech narsa o'zgarmadi.",  # NATIVE-READ
        "ru": "Это уже закрыто, поэтому ничего не изменилось.",  # NATIVE-READ
    },
    # Van-to-van transfers (spec 2026-11-18 §6.17).
    "staff.error.api.stock_transfer_blocked": {
        "en": "This transfer can't be made right now. Open the 🚚 screen and check your van.",
        "uz": "Bu o'tkazmani hozir qilib bo'lmaydi. 🚚 oynasini ochib, mashinangizni tekshiring.",  # NATIVE-READ
        "ru": "Эту передачу сейчас сделать нельзя. Откройте экран 🚚 и проверьте свою машину.",  # NATIVE-READ
    },
    "staff.error.api.stock_transfer_not_found": {
        "en": "This transfer is not yours or no longer exists.",
        "uz": "Bu o'tkazma sizniki emas yoki endi mavjud emas.",  # NATIVE-READ
        "ru": "Эта передача не ваша или больше не существует.",  # NATIVE-READ
    },
    "staff.error.api.stock_not_on_board": {
        "en": "This order can't be marked delivered: its items are not recorded on the van you deliver from.",
        "uz": "Bu buyurtmani yetkazildi deb belgilab bo'lmaydi: uning tovarlari siz yetkazayotgan mashinada qayd qilinmagan.",  # NATIVE-READ
        "ru": "Этот заказ нельзя отметить доставленным: его товары не записаны на машину, с которой вы доставляете.",  # NATIVE-READ
    },
    "staff.error.api.tryout_task_not_found": {
        "en": "This try-out task no longer exists. Refresh the list.",
        "uz": "Bu sinov topshirig'i endi mavjud emas. Ro'yxatni yangilang.",
        "ru": "Этой задачи пробника больше нет. Обновите список.",
    },
    "staff.error.api.tryout_not_found": {
        "en": "This try-out no longer exists.",
        "uz": "Bu sinov endi mavjud emas.",
        "ru": "Этого пробника больше нет.",
    },
    "staff.error.api.tryout_task_taken": {
        "en": "Another driver has already taken this task.",
        "uz": "Bu topshiriqni boshqa haydovchi allaqachon olgan.",
        "ru": "Эту задачу уже взял другой водитель.",
    },
    "staff.error.api.tryout_task_completed": {
        "en": "This task has already been completed.",
        "uz": "Bu topshiriq allaqachon bajarilgan.",
        "ru": "Эта задача уже выполнена.",
    },
    "staff.error.api.tryout_task_cancelled": {
        "en": "These bottles were moved to the customer's balance. Collect them with the customer's order.",
        "uz": "Bu idishlar mijoz balansiga o'tkazildi. Ularni mijozning buyurtmasi bilan birga oling.",
        "ru": "Эти бутыли переведены на баланс клиента. Заберите их вместе с заказом клиента.",
    },
    "staff.error.api.tryout_pickup_exceeds": {
        "en": "That's more bottles than this customer still has from the try-out. Check the number.",
        "uz": "Bu mijozda sinovdan qolgan idishlardan ko'proq son kiritildi. Sonni tekshiring.",
        "ru": "Это больше тары, чем осталось у клиента от пробника. Проверьте число.",
    },
    "staff.error.api.tryout_phone_invalid": {
        "en": "A try-out needs an Uzbek mobile number for the contact. Fix the phone and try again.",
        "uz": "Sinov uchun kontakt telefoni O'zbekiston mobil raqami bo'lishi kerak. Telefonni to'g'rilab, qayta urinib ko'ring.",
        "ru": "Для пробника нужен узбекский мобильный номер контакта. Исправьте телефон и повторите.",
    },
    "staff.error.api.tryout_product_unavailable": {
        "en": "One of the products can't be used for try-outs any more. Pick the products again.",
        "uz": "Mahsulotlardan biri endi sinov uchun ishlatilmaydi. Mahsulotlarni qayta tanlang.",
        "ru": "Один из товаров больше нельзя использовать для пробника. Выберите товары заново.",
    },
    "staff.sales.error.order_min_qty_detail": {
        "en": "{product}: the minimum order is {minimum} (you entered {quantity}).",
        "uz": "{product}: eng kam buyurtma {minimum} ta (siz {quantity} ta kiritdingiz).",
        "ru": "{product}: минимальный заказ {minimum} шт. (вы ввели {quantity}).",
    },
    "staff.sales.error.order_qty_detail": {
        "en": "{product}: at most {maximum} per line (you entered {quantity}).",
        "uz": "{product}: bitta qatorda ko'pi bilan {maximum} ta (siz {quantity} ta kiritdingiz).",
        "ru": "{product}: не больше {maximum} шт. в строке (вы ввели {quantity}).",
    },
    "staff.sales.error.stock_qty_detail": {
        "en": "Enter a number from 0 to {maximum}.",
        "uz": "0 dan {maximum} gacha son kiriting.",
        "ru": "Введите число от 0 до {maximum}.",
    },
    "staff.error.api.invalid_invite": {
        "en": "Invite link is invalid or expired.",
        "uz": "Taklif havolasi yaroqsiz yoki muddati tugagan.",
        "ru": "Ссылка-приглашение неверна или просрочена.",
    },
    "staff.error.api.unexpected": {
        "en": "Unexpected server response. Please try again.",
        "uz": "Kutilmagan server javobi. Qayta urinib koring.",
        "ru": "Неожиданный ответ сервера. Попробуйте снова.",
    },
    # Rendered ONLY for a TRANSPORT_AMBIGUOUS bottle collection / fine failure —
    # the request may already have reached the backend and been committed, and
    # the response was what got lost. Redoing the flow by hand mints a NEW
    # intent token, which the server-side dedup fence cannot collapse, so the
    # driver must check before repeating. Deliberately does NOT say "try again":
    # the generic transport copy (`service_unavailable`, "please try later") is
    # the one instruction that turns a possible duplicate into a certain one.
    # Kept under 200 characters — BaseHandler._notify_user answers a callback
    # query with show_alert, and Telegram rejects longer alert text.
    "staff.error.api.maybe_recorded": {
        "en": "Connection lost after sending. This may ALREADY be recorded — check the customer's bottle statement before entering it again.",
        "uz": "Yuborilgandan keyin aloqa uzildi. Bu ALLAQACHON yozilgan bo'lishi mumkin — qayta kiritishdan oldin mijozning idish hisobini tekshiring.",
        "ru": "Связь пропала после отправки. Возможно, это УЖЕ записано — проверьте отчёт по таре клиента, прежде чем вводить снова.",
    },

    # --- Bottle tracking translations ---
    "staff.menu.bottle_collection": {
        "en": "Collect empties",
        "uz": "Bo'sh idish yig'ish",  # NATIVE-READ
        "ru": "Сбор пустых бутылей",  # NATIVE-READ
    },
    # The statement lists one line per distinct PLACE (the address group when one
    # exists, else the address), and its header total is the signed sum over
    # `cluster_scopes` — one row per place, so a shared workplace is counted ONCE
    # no matter how many members own an address there. "Total bottles" read as a
    # per-customer figure and invited the driver to add the body lines up
    # differently.
    "staff.delivery.bottle_statement_title": {
        "en": "Bottles by place",
        "uz": "Joylar bo'yicha idish hisoboti",
        "ru": "Тара по местам",
    },
    "staff.delivery.total_bottles": {
        "en": "Bottles across places",
        "uz": "Barcha joylar bo'yicha jami",
        "ru": "Всего по всем местам",
    },
    "staff.delivery.active_fines": {
        "en": "Active fines",
        "uz": "Faol jarimalar",
        "ru": "Активные штрафы",
    },
    # ZERO only. The over-returned (negative) case has its own copy
    # (staff.delivery.place_over_returned / …_over_returned_hint) — this string
    # used to cover zero, negative AND lookup misses, so a driver could not tell
    # "nothing out here" from "three too many came back".
    "staff.delivery.no_bottle_balance": {
        "en": "No bottles are currently out.",
        "uz": "Hozircha chiqarilgan idish yo'q.",
        "ru": "Сейчас тары на руках нет.",
    },
    "staff.delivery.bottle_collection_search_prompt": {
        "en": "Enter a customer name or phone number to find their bottle balance.",
        "uz": "Mijoz ismi yoki telefon raqamini kiriting.",
        "ru": "Введите имя клиента или номер телефона для поиска баланса тары.",
    },
    # The search is a plain customer lookup (`only_with_open_cod=False`) whose
    # results resolve to PLACES, so "customers with bottles" was wrong twice
    # over: it does not filter on bottles, and a match may be any member of a
    # shared place.
    "staff.delivery.no_customer_bottle_results": {
        "en": "No customers found for \"{query}\".",
        "uz": "\"{query}\" bo'yicha mijoz topilmadi.",
        "ru": "Клиенты по запросу «{query}» не найдены.",
    },
    "staff.delivery.view_bottle_balance": {
        "en": "View Bottle Balance",
        "uz": "Idish balansini korish",
        "ru": "Баланс тары",
    },
    "staff.delivery.bottle_address_selected": {
        "en": "Address selected. Choose an action:",
        "uz": "Manzil tanlandi. Amalni tanlang:",
        "ru": "Адрес выбран. Выберите действие:",
    },
    "staff.delivery.collect_bottles": {
        "en": "Collect Bottles",
        "uz": "Idish yigish",
        "ru": "Собрать тару",
    },
    "staff.delivery.issue_bottle_fine": {
        "en": "Issue Fine",
        "uz": "Jarima berish",
        "ru": "Выписать штраф",
    },
    "staff.delivery.enter_bottle_collection_qty": {
        "en": "Tap the number of bottles you collected:",
        "uz": "Yigilgan idishlar sonini tanlang:",
        "ru": "Выберите количество собранной тары:",
    },
    "staff.delivery.enter_bottle_collection_note": {
        "en": "Add a note for this collection, or tap Save without note:",
        "uz": "Izoh kiriting yoki «Izohsiz saqlash»ni bosing:",
        "ru": "Добавьте примечание или нажмите «Сохранить без примечания»:",
    },
    "staff.delivery.collect_all": {
        "en": "All",
        "uz": "Hammasi",
        "ru": "Все",
    },
    "staff.delivery.save_without_note": {
        "en": "Save without note",
        "uz": "Izohsiz saqlash",
        "ru": "Сохранить без примечания",
    },
    "staff.delivery.bottle_search_results_title": {
        "en": "Found {count} customer(s). Tap one to see the bottles at their places:",
        "uz": "{count} ta mijoz topildi. Joylaridagi idishlarni korish uchun bosing:",
        "ru": "Найдено клиентов: {count}. Нажмите, чтобы увидеть тару по их местам:",
    },
    # A slip where 0 is refused: the fine quantity (a fine is for one bottle or more), and a Load or Send number on
    # the trip picker (a line loaded or handed over is 1 or more; a line with none is left untyped).
    "staff.delivery.invalid_bottle_count": {
        "en": "Please enter a valid positive number.",
        "uz": "Iltimos, musbat son kiriting.",
        "ru": "Пожалуйста, введите положительное число.",
    },
    # A slip at a count step where 0 is a real answer: Return (each trip line), the receiver's count, the empties
    # back at a door. Not Load or the Send numbers: 0 is refused there (`staff.delivery.invalid_bottle_count`).
    "staff.delivery.invalid_count_zero_ok": {
        "en": "Send a whole number, 0 or more.",
        "uz": "Butun son yuboring: 0 yoki undan ko'p.",  # NATIVE-READ
        "ru": "Отправьте целое число: 0 или больше.",  # NATIVE-READ
    },
    # `{remaining}` is the PLACE's remainder, not this account's — at a shared
    # workplace it still counts a coworker's empties. Phrased to mirror its
    # over-returned sibling (staff.delivery.bottle_collection_recorded_over_returned),
    # which handles the negative arm.
    "staff.delivery.bottle_collection_recorded": {
        "en": "Collected {quantity} bottle(s). This place now holds {remaining}.",
        "uz": "{quantity} ta idish yigib olindi. Endi bu joyda {remaining} ta idish bor.",
        "ru": "Собрано {quantity} ед. тары. Теперь в этом месте {remaining}.",
    },
    "staff.delivery.enter_fine_bottle_qty": {
        "en": "How many bottles to fine for?",
        "uz": "Necha idish uchun jarima?",
        "ru": "За сколько единиц тары штраф?",
    },
    "staff.delivery.enter_fine_amount": {
        "en": "Enter the fine amount (in UZS):",
        "uz": "Jarima miqdorini kiriting (UZS):",
        "ru": "Введите сумму штрафа (в UZS):",
    },
    "staff.delivery.enter_fine_note": {
        "en": "Add a note for this fine:",
        "uz": "Jarima uchun izoh kiriting:",
        "ru": "Добавьте примечание для штрафа:",
    },
    "staff.delivery.invalid_amount": {
        "en": "Please enter a valid amount.",
        "uz": "Iltimos, togri miqdor kiriting.",
        "ru": "Пожалуйста, введите корректную сумму.",
    },
    "staff.delivery.bottle_fine_created": {
        "en": "Fine created: {quantity} bottle(s), amount {amount}.",
        "uz": "Jarima yaratildi: {quantity} ta idish, miqdori {amount}.",
        "ru": "Штраф создан: {quantity} ед. тары, сумма {amount}.",
    },
    # Bottle return during delivery.
    # NOTE: `staff.delivery.bottles_return*ed*_prompt` used to be curated here and
    # had ZERO readers — the handler calls `staff.delivery.bottles_return_prompt`
    # (no "ed"). It was a curated typo that only ever produced a dead row.
    "staff.delivery.bottles_all_returned": {
        "en": "All {count} bottles returned",
        "uz": "Barcha {count} ta idish qaytarildi",
        "ru": "Все {count} ед. тары возвращены",
    },
    "staff.delivery.bottles_enter_count": {
        "en": "Enter count",
        "uz": "Sonini kiriting",
        "ru": "Ввести количество",
    },
    "staff.delivery.bottles_none_returned": {
        "en": "No bottles returned",
        "uz": "Idish qaytarilmadi",
        "ru": "Тара не возвращена",
    },
    "staff.delivery.bottles_zero_returned": {
        "en": "0 bottles returned",
        "uz": "0 ta idish qaytarildi",
        "ru": "Возвращено 0 бутылок",
    },
    "staff.delivery.enter_bottle_count": {
        "en": "Enter the number of bottles returned:",
        "uz": "Qaytarilgan idishlar sonini kiriting:",
        "ru": "Введите количество возвращённой тары:",
    },
    # Warehouse accountability flows
    "staff.menu.log_bottles_loaded": {
        "en": "Load water",
        "uz": "Suv yuklash",  # NATIVE-READ
        "ru": "Загрузить воду",  # NATIVE-READ
    },
    "staff.menu.return_to_warehouse": {
        "en": "Return to Warehouse",
        "uz": "Omborga qaytarish",
        "ru": "Возврат на склад",
    },
    "staff.menu.my_bottle_accountability": {
        "en": "My trip",
        "uz": "Mening reysim",  # NATIVE-READ
        "ru": "Мой рейс",  # NATIVE-READ
    },
    "staff.delivery.enter_bottles_loaded_qty": {
        "en": "Enter the number of bottles (18.9 L) you loaded from the warehouse:",
        "uz": "Ombordan nechta (18,9 l) idish yuklab olganingizni kiriting:",
        "ru": "Введите количество бутылей (18,9 л), загруженных со склада:",  # NATIVE-READ
    },
    "staff.delivery.enter_bottles_returned_qty": {
        "en": "Enter the number of bottles (18.9 L) you returned to the warehouse:",
        "uz": "Omborga nechta (18,9 l) idish qaytarganingizni kiriting:",
        "ru": "Введите количество бутылей (18,9 л), возвращённых на склад:",  # NATIVE-READ
    },
    "staff.delivery.bottle_accountability_no_data": {
        "en": "No trip yet.",
        "uz": "Hozircha reys yo'q.",  # NATIVE-READ
        "ru": "Рейсов пока нет.",  # NATIVE-READ
    },
    # Bottle session menu buttons
    "staff.menu.transfer_bottles_to_driver": {
        "en": "Hand over to another driver",
        "uz": "Boshqa haydovchiga berish",  # NATIVE-READ
        "ru": "Передать другому водителю",  # NATIVE-READ
    },
    "staff.menu.incoming_transfers": {
        "en": "Incoming transfers",
        "uz": "Kiruvchi o'tkazmalar",
        "ru": "Входящие передачи",
    },
    # My trip's 📥 row while transfers wait (B-7); it is hidden at 0.
    "staff.menu.incoming_transfers_count": {
        "en": "Incoming transfers ({n})",
        "uz": "Kiruvchi o'tkazmalar ({n})",  # NATIVE-READ
        "ru": "Входящие передачи ({n})",  # NATIVE-READ
    },
    # My trip's 📤 row while van-stock transfers the driver sent wait for their receiver (B13); hidden at 0.
    "staff.menu.outgoing_transfers_count": {
        "en": "📤 Sent, waiting ({n})",
        "uz": "📤 Yuborilgan, kutilmoqda ({n})",  # NATIVE-READ
        "ru": "📤 Отправлено, ждёт ({n})",  # NATIVE-READ
    },
    # Bottle session state messages
    # Load refused on the driver's own open trip: this header with the 18.9 L loaded figure, the trip's one-way unit
    # lines right under it, then the instruction below as the last paragraph. Without unit lines the screen reads
    # exactly as the single message it was before.
    "staff.delivery.bottle_session_already_open": {
        "en": "🚫 <b>Cannot start a new load.</b>\n\nYou already have an active session started at <b>{started}</b> with <b>{loaded}</b> (18.9 L) bottles loaded.",
        "uz": "🚫 <b>Yangi yuklash boshlash mumkin emas.</b>\n\nSizda allaqachon <b>{started}</b> da boshlangan va <b>{loaded}</b> ta (18,9 l) idish yuklangan faol sessiya mavjud.",  # NATIVE-READ
        "ru": "🚫 <b>Нельзя начать новую загрузку.</b>\n\nУ вас уже есть активная сессия, начатая в <b>{started}</b> с <b>{loaded}</b> (18,9 л) бутылками.",  # NATIVE-READ
    },
    # The already-open refusal for the new bot (Task 14): a new key, because the old key carries the 18.9 L load
    # through `{loaded}` and the HEAD bot keeps using it until the cleanup.
    "staff.trip.already_open_header": {
        "en": "🚫 Can't start a new load. You have a trip opened at {started}:",
        "uz": "🚫 Yangi yuklash mumkin emas. Sizda {started} da ochilgan reys bor:",  # NATIVE-READ
        "ru": "🚫 Нельзя начать новую загрузку. У вас есть рейс, открытый в {started}:",  # NATIVE-READ
    },
    # The trip picker (spec 2026-11-25 §7.1): one message, a button per line with its number, a typed number per
    # tapped line. The button texts get their icons in code (💧 a water line, ♻️ the empties, ✅, ❌, ⬅️).
    "staff.trip.load_title": {
        "en": "📦 What did you load from the warehouse?\nTap a product and type its number.",
        "uz": "📦 Ombordan nima yukladingiz?\nMahsulotni bosing va sonini yozing.",  # NATIVE-READ
        "ru": "📦 Что вы загрузили на складе?\nНажмите на товар и введите количество.",  # NATIVE-READ
    },
    "staff.trip.load_prompt": {
        "en": "{product}: how many did you load? Type a number.",
        "uz": "{product}: nechta yukladingiz? Son yozing.",  # NATIVE-READ
        "ru": "{product}: сколько загрузили? Введите число.",  # NATIVE-READ
    },
    # Above the load picker the bot has just redrawn after `TRIP_UNIT_NOT_COUNTED` (a product unticked since the load
    # screen was read), and above the close picker redrawn after `TRIP_UNIT_NOT_COUNTED` / `TRIP_LINE_NOT_ASKED` (a
    # typed line no longer on the trip, or no longer asked at close). The generic
    # `staff.error.api.trip_unit_not_counted` says to reopen the load screen; here the fresh picker under it already
    # is the up-to-date list.
    "staff.trip.unit_not_counted_redrawn": {
        "en": "This product is no longer counted on the trip. The list below is up to date.",
        "uz": "Bu mahsulot endi reysda hisobga olinmaydi. Quyidagi ro'yxat yangilangan.",  # NATIVE-READ
        "ru": "Этот товар больше не учитывается в рейсе. Список ниже обновлён.",  # NATIVE-READ
    },
    # The returnable line where a screen asks for full bottles only (Send, the receiver's count, a transfer's lines).
    "staff.trip.line_full": {
        "en": "{product} (full)",
        "uz": "{product} (to'la)",  # NATIVE-READ
        "ru": "{product} (полные)",  # NATIVE-READ
    },
    # The returnable line at Close: one number, full and empty bottles counted together (spec 2026-11-25 §16.1, V7).
    "staff.trip.line_full_and_empty": {
        "en": "{product} (full + empty)",
        "uz": "{product} (to'la + bo'sh)",  # NATIVE-READ
        "ru": "{product} (полные + пустые)",  # NATIVE-READ
    },
    # The returnable product's empties, named by the product they belong to and drawn right under its full bottles
    # (Send, the receiver's count, a transfer's lines; spec 2026-11-25 §16.2 R2). Staged-only key, reworded freely.
    "staff.trip.empties_label": {
        "en": "{product} (empties)",
        "uz": "{product} (bo'sh idish)",  # NATIVE-READ
        "ru": "{product} (пустые бутыли)",  # NATIVE-READ
    },
    # After a line's number on the receiver's count: what the sender sent.
    "staff.trip.sent_suffix": {
        "en": "(sent {n})",
        "uz": "(yuborilgan {n})",  # NATIVE-READ
        "ru": "(отправлено {n})",  # NATIVE-READ
    },
    "staff.trip.picker_confirm": {
        "en": "Confirm",
        "uz": "Tasdiqlash",  # NATIVE-READ
        "ru": "Подтвердить",  # NATIVE-READ
    },
    "staff.trip.picker_send": {
        "en": "Send",
        "uz": "Yuborish",  # NATIVE-READ
        "ru": "Отправить",  # NATIVE-READ
    },
    "staff.trip.picker_cancel": {
        "en": "Cancel",
        "uz": "Bekor qilish",  # NATIVE-READ
        "ru": "Отмена",  # NATIVE-READ
    },
    # A number typed while the picker shows its buttons (no line tapped): the picker stays, every number kept.
    "staff.trip.tap_a_line_first": {
        "en": "Tap a product first, then type its number.",
        "uz": "Avval mahsulotni bosing, keyin sonini yozing.",  # NATIVE-READ
        "ru": "Сначала нажмите на товар, затем введите количество.",  # NATIVE-READ
    },
    # A tap on an earlier message of a picker that is still open (it was drawn anew below): the toast points down.
    "staff.trip.use_latest_message": {
        "en": "Use the buttons on the latest message.",
        "uz": "Eng oxirgi xabardagi tugmalardan foydalaning.",  # NATIVE-READ
        "ru": "Используйте кнопки в последнем сообщении.",  # NATIVE-READ
    },
    # A driver edited an earlier message while a trip picker is open: the edit changes no number (Close has moved on
    # to the next line by then). Only the fix of a slip just refused for the line still asked is read. The current
    # prompt is repeated under it while a line is asked.
    "staff.trip.edit_not_read": {
        "en": "Edited messages aren't read. To change a number, tap its product in the list.",
        "uz": "Tahrirlangan xabar hisobga olinmaydi. Sonni o'zgartirish uchun ro'yxatdan mahsulotni bosing.",  # NATIVE-READ
        "ru": "Исправленное сообщение не учитывается. Чтобы изменить число, нажмите на товар в списке.",  # NATIVE-READ
    },
    # Under a line's typing prompt: back to the buttons, every number kept.
    "staff.trip.picker_back": {
        "en": "Back to the list",
        "uz": "Ro'yxatga qaytish",  # NATIVE-READ
        "ru": "Назад к списку",  # NATIVE-READ
    },
    # One line of a trip's amounts (the trip just opened, the already-open and co-driver refusals at Load).
    "staff.trip.line_amount": {
        "en": "💧 {product}: {n}",
        "uz": "💧 {product}: {n}",  # NATIVE-READ
        "ru": "💧 {product}: {n}",  # NATIVE-READ
    },
    # The returnable product's empties as an amount line; {product} is the product's `staff.trip.empties_label`
    # ("19 litrlik suv (bo'sh idish)"), so the line names whose empties they are, like the picker (spec §16.2 R2).
    "staff.trip.empties_amount": {
        "en": "♻️ {product}: {n}",
        "uz": "♻️ {product}: {n}",  # NATIVE-READ
        "ru": "♻️ {product}: {n}",  # NATIVE-READ
    },
    # The trip screen ("Mening reysim", and above the close picker), spec 2026-11-25 §16.7: one block per trip line by
    # one template, the empties inside the returnable line's block. The code indents each figure line under its title.
    "staff.trip.screen_header": {
        "en": "🚚 Trip #{ref} [{status}]",
        "uz": "🚚 Reys #{ref} [{status}]",  # NATIVE-READ
        "ru": "🚚 Рейс #{ref} [{status}]",  # NATIVE-READ
    },
    "staff.trip.line_title": {
        "en": "💧 {product}",
        "uz": "💧 {product}",  # NATIVE-READ
        "ru": "💧 {product}",  # NATIVE-READ
    },
    "staff.trip.line_loaded_delivered": {
        "en": "Loaded {loaded} · Delivered {delivered}",
        "uz": "Yuklangan {loaded} · Yetkazilgan {delivered}",  # NATIVE-READ
        "ru": "Загружено {loaded} · Доставлено {delivered}",  # NATIVE-READ
    },
    # Left out of a line, and after the empties, when both are 0.
    "staff.trip.line_sent_received": {
        "en": "Sent {sent} · Received {received}",
        "uz": "Berilgan {sent} · Olingan {received}",  # NATIVE-READ
        "ru": "Передано {sent} · Получено {received}",  # NATIVE-READ
    },
    "staff.trip.line_on_board_free": {
        "en": "On board {on_board} · free {free}",
        "uz": "Mashinada {on_board} · joy bor {free}",  # NATIVE-READ
        "ru": "В машине {on_board} · свободно {free}",  # NATIVE-READ
    },
    # The returnable line's empties, a figure line of its block (spec 2026-11-25 §16.7); the code adds
    # " · " + `line_sent_received` when either empties transfer is not 0.
    # After the empties' figures on the same line, when one is not 0: lower case, as the line's other labels.
    "staff.trip.empties_sent_received": {
        "en": "sent {sent} · received {received}",
        "uz": "berilgan {sent} · olingan {received}",  # NATIVE-READ
        "ru": "передано {sent} · получено {received}",  # NATIVE-READ
    },
    "staff.trip.line_empties": {
        "en": "♻️ Empties: collected {collected} · on board {on_board}",
        "uz": "♻️ Bo'sh idish: yig'ilgan {collected} · mashinada {on_board}",  # NATIVE-READ
        "ru": "♻️ Пустые бутыли: собрано {collected} · в машине {on_board}",  # NATIVE-READ
    },
    # A closed one-way line's return; {mark} is ✅ at a 0 discrepancy, ⚠️ otherwise.
    "staff.trip.line_returned": {
        "en": "Returned {returned} · Discrepancy {d} {mark}",
        "uz": "Qaytarildi {returned} · Farq {d} {mark}",  # NATIVE-READ
        "ru": "Возвращено {returned} · Расхождение {d} {mark}",  # NATIVE-READ
    },
    # The closed returnable line's return: full and empty bottles together (spec 2026-11-25 §16.1).
    "staff.trip.line_returned_full_and_empty": {
        "en": "Returned (full + empty) {returned} · Discrepancy {d} {mark}",
        "uz": "Qaytarildi (to'la + bo'sh) {returned} · Farq {d} {mark}",  # NATIVE-READ
        "ru": "Возвращено (полные + пустые) {returned} · Расхождение {d} {mark}",  # NATIVE-READ
    },
    # Close: the trip screen, this question, the close picker (every line starts at "—").
    "staff.trip.close_title": {
        "en": "🏢 What did you return to the warehouse?",
        "uz": "🏢 Omborga nima qaytardingiz?",  # NATIVE-READ
        "ru": "🏢 Что вы вернули на склад?",  # NATIVE-READ
    },
    "staff.trip.close_prompt": {
        "en": "{product}: how many did you return? Type a number (0 is fine).",
        "uz": "{product}: nechta qaytardingiz? Son yozing (0 ham bo'ladi).",  # NATIVE-READ
        "ru": "{product}: сколько вернули? Введите число (можно 0).",  # NATIVE-READ
    },
    # The returnable line's close prompt: one number, full and empty bottles together (spec 2026-11-25 §16.7).
    "staff.trip.close_prompt_returnable": {
        "en": "{product}: count full and empty bottles together. How many did you return?",
        "uz": "{product}: to'la va bo'sh idishlarni birga sanang. Nechta qaytardingiz?",  # NATIVE-READ
        "ru": "{product}: посчитайте полные и пустые бутыли вместе. Сколько вернули?",  # NATIVE-READ
    },
    # ✅ on the close picker while a line has no number yet.
    "staff.trip.close_every_line": {
        "en": "Type a number on every line.",
        "uz": "Har bir qatorga son yozing.",  # NATIVE-READ
        "ru": "Введите число в каждой строке.",  # NATIVE-READ
    },
    # The answer to a close: the header, then one line per trip line (the returnable one full and empty together).
    "staff.trip.closed_header": {
        "en": "✅ Trip closed (#{ref})",
        "uz": "✅ Reys yopildi (#{ref})",  # NATIVE-READ
        "ru": "✅ Рейс закрыт (#{ref})",  # NATIVE-READ
    },
    "staff.trip.closed_line": {
        "en": "💧 {product}: returned {returned} · discrepancy {d} {mark}",
        "uz": "💧 {product}: qaytarildi {returned} · farq {d} {mark}",  # NATIVE-READ
        "ru": "💧 {product}: возвращено {returned} · расхождение {d} {mark}",  # NATIVE-READ
    },
    "staff.trip.closed_line_returnable": {
        "en": "💧 {product}: returned {returned} (full + empty) · discrepancy {d} {mark}",
        "uz": "💧 {product}: qaytarildi {returned} (to'la + bo'sh) · farq {d} {mark}",  # NATIVE-READ
        "ru": "💧 {product}: возвращено {returned} (полные + пустые) · расхождение {d} {mark}",  # NATIVE-READ
    },
    # Send → Choose amounts: the send picker over the lines with something to hand over, each capped at what the
    # backend says can go ({max}, the line's `transferable`); {receiver} is the colleague picked.
    "staff.trip.send_title": {
        "en": "📦 What are you handing over? ({receiver})",
        "uz": "📦 Nimani berasiz? ({receiver})",  # NATIVE-READ
        "ru": "📦 Что вы передаёте? ({receiver})",  # NATIVE-READ
    },
    "staff.trip.send_prompt": {
        "en": "{product}: how many are you handing over? Type a number (up to {max}).",
        "uz": "{product}: nechta berasiz? Son yozing (ko'pi bilan {max}).",  # NATIVE-READ
        "ru": "{product}: сколько передаёте? Введите число (не больше {max}).",  # NATIVE-READ
    },
    # The receiver's "Enter other numbers": the count picker over the lines the sender asked about, each pre-filled
    # with the sent number ({n} in the prompt, `sent_suffix` on the button).
    "staff.trip.count_title": {
        "en": "✏️ How many did you receive?",
        "uz": "✏️ Nechta oldingiz?",  # NATIVE-READ
        "ru": "✏️ Сколько вы получили?",  # NATIVE-READ
    },
    "staff.trip.count_prompt": {
        "en": "{product}: how many did you receive? Type a number (sent {n}, 0 is fine).",
        "uz": "{product}: nechta oldingiz? Son yozing (yuborilgan {n}, 0 ham bo'ladi).",  # NATIVE-READ
        "ru": "{product}: сколько вы получили? Введите число (отправлено {n}, можно 0).",  # NATIVE-READ
    },
    # A Hand over tapped on an old My trip message after the trip closed, or by a driver without a trip of his own
    # (audit S1): today's "Nothing to close" was the Return answer.
    "staff.trip.hand_over_no_trip": {
        "en": "You have no open trip to hand over from.",
        "uz": "Sizda berish uchun ochiq reys yo'q.",  # NATIVE-READ
        "ru": "У вас нет открытого рейса для передачи.",  # NATIVE-READ
    },
    # The van at Load (spec 2026-11-18 §6.18, accessories Task 37): the van line in the load picker's title (a chosen
    # van is drawn as "🚐 {vehicle}" with no words), its buttons, the van list, and the handover count of the van's
    # accessories asked after ✅ before the trip opens. The bot draws what the load screen publishes (`van_line`).
    "staff.trip.van_line_busy": {
        "en": "🚐 {vehicle} — on {owner}'s trip",
        "uz": "🚐 {vehicle} — {owner} reysida",  # NATIVE-READ
        "ru": "🚐 {vehicle} — в рейсе {owner}",  # NATIVE-READ
    },
    "staff.trip.van_line_without": {
        "en": "🚐 Without a van",
        "uz": "🚐 Mashinasiz",  # NATIVE-READ
        "ru": "🚐 Без машины",  # NATIVE-READ
    },
    "staff.trip.van_choose_title": {
        "en": "🚐 Which van are you working in today?",
        "uz": "🚐 Bugun qaysi mashinada ishlaysiz?",  # NATIVE-READ
        "ru": "🚐 На какой машине вы сегодня работаете?",  # NATIVE-READ
    },
    "staff.trip.van_change": {
        "en": "Another / without a van",
        "uz": "Boshqa / mashinasiz",  # NATIVE-READ
        "ru": "Другая / без машины",  # NATIVE-READ
    },
    "staff.trip.van_join": {
        "en": "Join {owner}'s trip",
        "uz": "{owner} reysiga qo'shilish",  # NATIVE-READ
        "ru": "Присоединиться к рейсу {owner}",  # NATIVE-READ
    },
    # Worded so that a rider does not pick it by mistake (spec §6.18): it opens his own trip without a van.
    "staff.trip.van_not_in": {
        "en": "I'm not in this van",
        "uz": "Men bu mashinada emasman",  # NATIVE-READ
        "ru": "Я не в этой машине",  # NATIVE-READ
    },
    "staff.trip.van_without": {
        "en": "Without a van",
        "uz": "Mashinasiz",  # NATIVE-READ
        "ru": "Без машины",  # NATIVE-READ
    },
    "staff.trip.handover_count_title": {
        "en": "🚐 {vehicle} — last accountable: {driver}\nCount the goods in the van:",
        "uz": "🚐 {vehicle} — oxirgi javobgar: {driver}\nMashinadagi tovarni sanang:",  # NATIVE-READ
        "ru": "🚐 {vehicle} — последний ответственный: {driver}\nПосчитайте товар в машине:",  # NATIVE-READ
    },
    # Blind: no expected figure is ever shown.
    "staff.trip.stock_count_prompt": {
        "en": "{product}: how many are in the van? Type a number (0 is fine).",
        "uz": "{product}: mashinada nechta? Son yozing (0 ham bo'ladi).",  # NATIVE-READ
        "ru": "{product}: сколько в машине? Введите число (можно 0).",  # NATIVE-READ
    },
    # The water-receive screen, while the load screen says he may open a trip and a van has none (`van_free_to_open`).
    "staff.trip.receive_open_on_van_first": {
        "en": "If you work in a van today, open your trip on the van first (0 is fine).",
        "uz": "Bugun mashinada ishlasangiz, avval reysni mashinada oching (0 ham bo'ladi).",  # NATIVE-READ
        "ru": "Если сегодня работаете на машине, сначала откройте рейс на машине (можно и с 0).",  # NATIVE-READ
    },
    # Why the trip cannot open on the van (`VehicleOpenBlock`, the family `staff.trip.van_block`): a van row's
    # `block_code` tapped in the van list, and the open's BOTTLE_SESSION_VEHICLE_BLOCKED `details.block_code`.
    "staff.trip.van_block.vehicle_busy": {
        "en": "Another driver's trip is open on this van. Join it, or open your trip without the van.",
        "uz": "Bu mashinada boshqa haydovchining reysi ochiq. Unga qo'shiling yoki reysni mashinasiz oching.",  # NATIVE-READ
        "ru": "На этой машине открыт рейс другого водителя. Присоединитесь к нему или откройте рейс без машины.",  # NATIVE-READ
    },
    "staff.trip.van_block.vehicle_inactive": {
        "en": "This van is not in use. Choose another, or open your trip without a van.",
        "uz": "Bu mashina ishlatilmayapti. Boshqasini tanlang yoki reysni mashinasiz oching.",  # NATIVE-READ
        "ru": "Эта машина не используется. Выберите другую или откройте рейс без машины.",  # NATIVE-READ
    },
    "staff.trip.van_block.stop_under_way": {
        "en": "An order with goods from this van is still on the way. Try again once it is delivered, or open your "
        "trip without the van.",
        "uz": "Bu mashinadagi tovar bilan buyurtma hali yo'lda. U yetkazilgach qayta urinib ko'ring yoki reysni "
        "mashinasiz oching.",  # NATIVE-READ
        "ru": "Заказ с товаром из этой машины ещё в пути. Попробуйте снова после доставки или откройте рейс без "
        "машины.",  # NATIVE-READ
    },
    "staff.trip.van_block.transfer_pending": {
        "en": "A transfer of this van's goods is still waiting for an answer. Try again later, or open your trip "
        "without the van.",
        "uz": "Bu mashina tovarining o'tkazmasi hali javob kutmoqda. Keyinroq urinib ko'ring yoki reysni mashinasiz "
        "oching.",  # NATIVE-READ
        "ru": "Передача товара этой машины ещё ждёт ответа. Попробуйте позже или откройте рейс без машины.",  # NATIVE-READ
    },
    "staff.trip.van_block.recount_pending": {
        "en": "The office has not recounted this van's goods yet. Try again later, or open your trip without the van.",
        "uz": "Ofis bu mashinadagi tovarni hali qayta sanamagan. Keyinroq urinib ko'ring yoki reysni mashinasiz "
        "oching.",  # NATIVE-READ
        "ru": "Офис ещё не пересчитал товар этой машины. Попробуйте позже или откройте рейс без машины.",  # NATIVE-READ
    },
    "staff.trip.van_block.handover_count_changed": {
        "en": "What is on record in this van has changed. Check the list and confirm again.",
        "uz": "Mashinadagi tovar o'zgardi. Ro'yxatni tekshirib, qayta tasdiqlang.",  # NATIVE-READ
        "ru": "Товар в машине изменился. Проверьте список и подтвердите снова.",  # NATIVE-READ
    },
    "staff.delivery.bottle_session_already_open_close_first": {
        "en": "Return to the warehouse and close your trip first.",
        "uz": "Avval omborga qayting va reysni yoping.",  # NATIVE-READ
        "ru": "Сначала вернитесь на склад и закройте рейс.",  # NATIVE-READ
    },
    "staff.delivery.bottle_session_already_open_short": {
        "en": "🚫 You already have an open trip. Close it before loading again.",
        "uz": "🚫 Sizda allaqachon ochiq reys bor. Yangi suv yuklashdan oldin uni yoping.",  # NATIVE-READ
        "ru": "🚫 У вас уже есть открытый рейс. Закройте его перед новой загрузкой.",  # NATIVE-READ
    },
    # The trip just opened (spec 2026-11-18 §6.3): a header with the trip's ref, the 18.9 L number, then one line per
    # product the trip counts, every number as the open's answer carries it.
    "staff.delivery.bottle_session_opened_header": {
        "en": "✅ Trip opened (#{ref})",
        "uz": "✅ Reys ochildi (#{ref})",  # NATIVE-READ
        "ru": "✅ Рейс открыт (#{ref})",  # NATIVE-READ
    },
    "staff.delivery.session_bottles_line": {
        "en": "💧 18.9 L full bottles: {n}",
        "uz": "💧 18,9 L to'la idish: {n}",  # NATIVE-READ
        "ru": "💧 Полных бутылей 18,9 л: {n}",  # NATIVE-READ
    },
    "staff.delivery.session_unit_line": {
        "en": "🧴 {product}: {n}",
        "uz": "🧴 {product}: {n}",  # NATIVE-READ
        "ru": "🧴 {product}: {n}",  # NATIVE-READ
    },
    "staff.delivery.enter_unit_loaded_qty": {
        "en": "Enter how many {product} you loaded from the warehouse:",
        "uz": "Ombordan nechta {product} yuklab olganingizni kiriting:",  # NATIVE-READ
        "ru": "Введите, сколько «{product}» вы загрузили со склада:",  # NATIVE-READ
    },
    "staff.delivery.no_active_bottle_session": {
        "en": "ℹ️ You have no active trip. Nothing to close.",
        "uz": "ℹ️ Sizda faol reys yo'q. Yopish uchun hech narsa yo'q.",  # NATIVE-READ
        "ru": "ℹ️ У вас нет активного рейса. Нечего закрывать.",  # NATIVE-READ
    },
    "staff.delivery.bottle_session_closed": {
        "en": "✅ <b>Trip closed.</b>\n\n🏢 Returned to WH: <b>{count}</b>\n{disc_line}\nRef: <code>{ref}</code>",
        "uz": "✅ <b>Reys yopildi.</b>\n\n🏢 Omborga qaytarildi: <b>{count}</b>\n{disc_line}\nRaqam: <code>{ref}</code>",  # NATIVE-READ
        "ru": "✅ <b>Рейс закрыт.</b>\n\n🏢 Возвращено на склад: <b>{count}</b>\n{disc_line}\nНомер: <code>{ref}</code>",  # NATIVE-READ
    },
    "staff.delivery.discrepancy_zero": {
        "en": "✅ Discrepancy: <b>0</b>  🎯",
        "uz": "✅ Farq: <b>0</b>  🎯",
        "ru": "✅ Расхождение: <b>0</b>  🎯",
    },
    "staff.delivery.discrepancy_nonzero": {
        "en": "⚠️ Discrepancy: <b>{discrepancy}</b> (18.9 L) bottles unaccounted",
        "uz": "⚠️ Farq: <b>{discrepancy}</b> ta (18,9 l) idish hisoblanmagan",
        "ru": "⚠️ Расхождение: <b>{discrepancy}</b> (18,9 л) бутылей не учтено",  # NATIVE-READ
    },
    # The close (spec 2026-11-18 §6.8): one return number per line on the trip, then one line per product on the
    # reply, the number being what the backend published as that line's discrepancy.
    "staff.delivery.enter_unit_returned_qty": {
        "en": "Enter how many {product} you returned to the warehouse:",
        "uz": "Omborga nechta {product} qaytarganingizni kiriting:",  # NATIVE-READ
        "ru": "Введите, сколько «{product}» вы вернули на склад:",  # NATIVE-READ
    },
    "staff.delivery.discrepancy_unit_zero": {
        "en": "✅ {product}: discrepancy 0",
        "uz": "✅ {product}: farq 0",  # NATIVE-READ
        "ru": "✅ {product}: расхождение 0",  # NATIVE-READ
    },
    "staff.delivery.discrepancy_unit_line": {
        "en": "⚠️ {product}: {discrepancy} unaccounted",
        "uz": "⚠️ {product}: {discrepancy} ta hisoblanmagan",  # NATIVE-READ
        "ru": "⚠️ {product}: не учтено {discrepancy}",  # NATIVE-READ
    },
    # Bottle transfer messages
    "staff.delivery.no_bottles_to_transfer": {
        "en": "🚫 You have no bottles available to transfer.",
        "uz": "🚫 O'tkazish uchun idishlaringiz yo'q.",
        "ru": "🚫 У вас нет бутылей для передачи.",  # NATIVE-READ
    },
    "staff.delivery.no_active_drivers": {
        "en": "No other active drivers found.",
        "uz": "Boshqa faol haydovchilar topilmadi.",
        "ru": "Других активных водителей не найдено.",
    },
    # The sender's screens (spec 2026-11-09 §4.4, 2026-11-25 §7.1): pick a colleague, then send everything or choose
    # the numbers on the send picker, one per line with something to hand over (each water line, the empties). They
    # are the backend's transferable numbers; the backend caps each one.
    "staff.delivery.select_transfer_receiver": {
        "en": "Select the driver to hand over to.\n\n🚚 has a trip · 🤝 co-driver · 👤 no trip yet",
        "uz": "Berish uchun haydovchini tanlang.\n\n🚚 reysi bor · 🤝 hamkor haydovchi · 👤 hali reysi yo'q",  # NATIVE-READ
        "ru": "Выберите водителя, которому передать.\n\n🚚 есть рейс · 🤝 напарник · 👤 рейса пока нет",  # NATIVE-READ
    },
    "staff.delivery.transfer_send_prompt": {
        "en": "📦 What are you handing over?",
        "uz": "📦 Nimani topshirasiz?",
        "ru": "📦 Что вы передаёте?",
    },
    "staff.delivery.transfer_send_all_button": {
        "en": "Send all ({lines})",
        "uz": "Hammasini yuborish ({lines})",  # NATIVE-READ
        "ru": "Отправить всё ({lines})",  # NATIVE-READ
    },
    # The one renderer of a transfer's lines (`format_transfer_lines`), joined with " · ": every water line by its
    # product (`transfer_line_product`); the returnable product's full bottles and its nested empties each by the
    # product too (`staff.trip.line_full`, `staff.trip.empties_label`, spec 2026-11-25 §16.2). A push queued before the
    # deploy names its empties by their own word, and a full line with no product name by the full-bottles fragment.
    "staff.delivery.transfer_line_full": {
        "en": "18.9 L full {n}",
        "uz": "18,9 L to'la {n}",  # NATIVE-READ
        "ru": "18,9 л полных {n}",  # NATIVE-READ
    },
    "staff.delivery.transfer_line_empty": {
        "en": "empties {n}",
        "uz": "bo'sh idish {n}",  # NATIVE-READ
        "ru": "пустые бутыли {n}",  # NATIVE-READ
    },
    "staff.delivery.transfer_line_product": {
        "en": "{product} {n}",
        "uz": "{product} {n}",  # NATIVE-READ
        "ru": "{product} {n}",  # NATIVE-READ
    },
    "staff.delivery.transfer_choose_amounts_button": {
        "en": "Choose amounts",
        "uz": "Sonini tanlash",
        "ru": "Указать количество",
    },
    # The old bot's typed counts, one prompt per kind. The bot now asks on the send picker (`staff.trip.send_*`); these
    # stay seeded for the old bot in the restart window, until the cleanup.
    "staff.delivery.enter_transfer_full_qty": {
        "en": "How many full bottles? (max {max})",
        "uz": "Nechta to'la idish? (ko'pi bilan {max})",
        "ru": "Сколько полных бутылей? (макс. {max})",  # NATIVE-READ
    },
    "staff.delivery.enter_transfer_empty_qty": {
        "en": "How many empty bottles? (max {max})",
        "uz": "Nechta bo'sh idish? (ko'pi bilan {max})",
        "ru": "Сколько пустых бутылей? (макс. {max})",  # NATIVE-READ
    },
    # One prompt per one-way unit line (e.g. 10 L water), after the empties; `{max}` is the line's `transferable`.
    "staff.delivery.enter_transfer_unit_qty": {
        "en": "How many {product}? (max {max})",
        "uz": "Nechta {product}? (ko'pi bilan {max})",  # NATIVE-READ
        "ru": "Сколько «{product}»? (макс. {max})",  # NATIVE-READ
    },
    # The receipt: `{lines}` is every line the backend recorded, from `format_transfer_lines`.
    "staff.delivery.bottle_transfer_sent_lines": {
        "en": "✅ <b>Transfer initiated!</b>\n\n📦 <b>{lines}</b>\nThe receiving driver will get a notification to confirm.\nRef: <code>{ref}</code>",
        "uz": "✅ <b>O'tkazish boshlandi!</b>\n\n📦 <b>{lines}</b>\nQabul qiluvchi haydovchi tasdiqlash uchun bildirishnoma oladi.\nRaqam: <code>{ref}</code>",  # NATIVE-READ
        "ru": "✅ <b>Передача инициирована!</b>\n\n📦 <b>{lines}</b>\nПринимающий водитель получит уведомление для подтверждения.\nНомер: <code>{ref}</code>",  # NATIVE-READ
    },
    "staff.delivery.no_pending_transfers": {
        "en": "No pending transfers waiting for your confirmation.",
        "uz": "Tasdiqlashingizni kutayotgan o'tkazmalar yo'q.",
        "ru": "Нет ожидающих подтверждения передач.",
    },
    "staff.delivery.pending_transfers_title": {
        "en": "📥 <b>Pending Incoming Transfers:</b>",
        "uz": "📥 <b>Kutilayotgan kiruvchi o'tkazmalar:</b>",
        "ru": "📥 <b>Ожидающие входящие передачи:</b>",
    },
    # The old bot's "Enter other numbers": one number per line of the transfer, full first, then empties, then each
    # one-way unit line; `{n}` is what the sender declared on that line. The bot now asks on the count picker
    # (`staff.trip.count_*`); these stay seeded for the old bot in the restart window, until the cleanup.
    "staff.delivery.enter_received_full_qty": {
        "en": "✏️ How many full bottles did you receive? (sent: {n})",
        "uz": "✏️ Nechta to'la idish oldingiz? (yuborilgan: {n})",  # NATIVE-READ
        "ru": "✏️ Сколько полных бутылей вы получили? (отправлено: {n})",  # NATIVE-READ
    },
    "staff.delivery.enter_received_empty_qty": {
        "en": "✏️ How many empty bottles did you receive? (sent: {n})",
        "uz": "✏️ Nechta bo'sh idish oldingiz? (yuborilgan: {n})",  # NATIVE-READ
        "ru": "✏️ Сколько пустых бутылей вы получили? (отправлено: {n})",  # NATIVE-READ
    },
    "staff.delivery.enter_received_unit_qty": {
        "en": "✏️ How many {product} did you receive? (sent: {n})",
        "uz": "✏️ Nechta {product} oldingiz? (yuborilgan: {n})",  # NATIVE-READ
        "ru": "✏️ Сколько «{product}» вы получили? (отправлено: {n})",  # NATIVE-READ
    },
    "staff.delivery.transfer_confirm_failed": {
        "en": "Failed to confirm transfer. Please try again.",
        "uz": "O'tkazmani tasdiqlash muvaffaqiyatsiz. Qayta urinib ko'ring.",
        "ru": "Не удалось подтвердить передачу. Попробуйте ещё раз.",
    },
    # The receiver's count, answered: `{lines}`, `{declared}` and `{counted}` are every line of the transfer from
    # `format_transfer_lines` (as counted, as declared).
    "staff.delivery.transfer_confirmed_lines": {
        "en": "✅ <b>Transfer confirmed!</b>\n\n📥 <b>{lines}</b> added to your trip.",
        "uz": "✅ <b>O'tkazma tasdiqlandi!</b>\n\n📥 <b>{lines}</b> reysingizga qo'shildi.",  # NATIVE-READ
        "ru": "✅ <b>Передача подтверждена!</b>\n\n📥 <b>{lines}</b> добавлено в ваш рейс.",  # NATIVE-READ
    },
    # The receiver's disputed count (spec 2026-11-09 §4.4): it says an admin was notified only when the backend's
    # `admins_alerted` says one was; the twin below asks the driver to tell one instead.
    "staff.delivery.transfer_disputed_lines": {
        "en": "⚠️ <b>Your count differs from the sender's.</b>\n\nSender declared <b>{declared}</b>; you received <b>{counted}</b>.\nAdmin has been notified. Your trip has been credited with your count pending resolution.",
        "uz": "⚠️ <b>Sizning soningiz jo'natuvchinikidan farq qiladi.</b>\n\nJo'natuvchi ko'rsatdi: <b>{declared}</b>; siz oldingiz: <b>{counted}</b>.\nAdmin xabardor qilindi. Reysingizga hal bo'lgunga qadar siz sanagan son yozildi.",  # NATIVE-READ
        "ru": "⚠️ <b>Ваш подсчёт расходится с отправителем.</b>\n\nОтправитель указал: <b>{declared}</b>; вы получили: <b>{counted}</b>.\nАдмин уведомлён. В ваш рейс записан ваш подсчёт до разрешения.",  # NATIVE-READ
    },
    "staff.delivery.transfer_disputed_lines_no_admin": {
        "en": "⚠️ <b>Your count differs from the sender's.</b>\n\nSender declared <b>{declared}</b>; you received <b>{counted}</b>.\nPlease tell an admin so they can settle it. Your trip has been credited with your count pending resolution.",
        "uz": "⚠️ <b>Sizning soningiz jo'natuvchinikidan farq qiladi.</b>\n\nJo'natuvchi ko'rsatdi: <b>{declared}</b>; siz oldingiz: <b>{counted}</b>.\nIltimos, hal qilishlari uchun adminga xabar bering. Reysingizga hal bo'lgunga qadar siz sanagan son yozildi.",  # NATIVE-READ
        "ru": "⚠️ <b>Ваш подсчёт расходится с отправителем.</b>\n\nОтправитель указал: <b>{declared}</b>; вы получили: <b>{counted}</b>.\nПожалуйста, сообщите администратору, чтобы он решил вопрос. В ваш рейс записан ваш подсчёт до разрешения.",  # NATIVE-READ
    },
    # Session display labels (used in _format_session)
    "staff.delivery.session_ref_label": {
        "en": "Trip",
        "uz": "Reys",  # NATIVE-READ
        "ru": "Рейс",  # NATIVE-READ
    },
    "staff.delivery.session_started_label": {
        "en": "Started",
        "uz": "Boshlangan",
        "ru": "Начата",
    },
    "staff.delivery.bottles_loaded_label": {
        "en": "Loaded",
        "uz": "Yuklangan",
        "ru": "Загружено",
    },
    "staff.delivery.bottles_delivered_label": {
        "en": "Delivered",
        "uz": "Yetkazilgan",
        "ru": "Доставлено",
    },
    "staff.delivery.bottles_collected_label": {
        "en": "Collected",
        "uz": "Yig'ilgan",
        "ru": "Собрано",
    },
    "staff.delivery.bottles_transferred_out_split": {
        "en": "Transferred out: {full} full + {empty} empty",
        "uz": "Chiqib ketgan: {full} ta to'la + {empty} ta bo'sh",
        "ru": "Передано: {full} полных + {empty} пустых",
    },
    "staff.delivery.bottles_transferred_in_split": {
        "en": "Transferred in: {full} full + {empty} empty",
        "uz": "Kirib kelgan: {full} ta to'la + {empty} ta bo'sh",
        "ru": "Получено: {full} полных + {empty} пустых",
    },
    "staff.delivery.bottles_on_truck_label": {
        "en": "On truck now",
        "uz": "Hozir mashinada",
        "ru": "На машине сейчас",
    },
    "staff.delivery.bottles_returned_wh_label": {
        "en": "Returned to WH",
        "uz": "Omborga qaytarildi",
        "ru": "Возвращено на склад",
    },
    "staff.delivery.discrepancy_label": {
        "en": "Discrepancy",
        "uz": "Farq",
        "ru": "Расхождение",
    },

    # --- Co-driver session membership ---
    "staff.bottles.session_required_to_accept": {
        "en": "You need a trip to take this order. Open your own or join a colleague's.",
        "uz": "Buyurtmani olish uchun reys kerak. O'z reysingizni oching yoki hamkasbingiz reysiga qo'shiling.",  # NATIVE-READ
        "ru": "Чтобы взять заказ, нужен рейс. Откройте свой или присоединитесь к рейсу коллеги.",  # NATIVE-READ
    },
    # The accept refused for want of a trip where no colleague's trip is open to join (B-18): only ▶️ Open trip.
    "staff.bottles.session_required_to_accept_open": {
        "en": "You need a trip to take this order. Open one first.",
        "uz": "Buyurtmani olish uchun reys kerak. Avval reys oching.",  # NATIVE-READ
        "ru": "Чтобы взять заказ, нужен рейс. Сначала откройте рейс.",  # NATIVE-READ
    },
    # B-15: a new-order push another driver took first, edited in place; it keeps which order it was. The call site
    # prefixes ❌.
    "staff.delivery.already_taken_order": {
        "en": "Order #{order_number} is already taken.",
        "uz": "#{order_number} buyurtma allaqachon olingan.",  # NATIVE-READ
        "ru": "Заказ #{order_number} уже принят.",  # NATIVE-READ
    },
    # The new-order push and the pool row of a driver with no trip (button audit B-14, B-16): why there is no Accept,
    # above the ▶️ Open trip / 🤝 Join row. The call site prefixes ⚠️.
    "staff.delivery.push_needs_trip": {
        "en": "Open or join a trip to accept this order.",
        "uz": "Bu buyurtmani qabul qilish uchun reys oching yoki reysga qo'shiling.",  # NATIVE-READ
        "ru": "Чтобы принять этот заказ, откройте рейс или присоединитесь к рейсу.",  # NATIVE-READ
    },
    # The same line where 🤝 Join is not drawn (nothing open to join, B-18): only ▶️ Open trip is offered.
    "staff.delivery.push_needs_trip_open": {
        "en": "Open a trip to accept this order.",
        "uz": "Bu buyurtmani qabul qilish uchun reys oching.",  # NATIVE-READ
        "ru": "Чтобы принять этот заказ, откройте рейс.",  # NATIVE-READ
    },
    # The 📦 New orders header above the one ▶️ Open trip / 🤝 Join row: of the pool's orders, not "this order".
    "staff.delivery.pool_needs_trip": {
        "en": "Open or join a trip to take orders.",
        "uz": "Buyurtma olish uchun reys oching yoki reysga qo'shiling.",  # NATIVE-READ
        "ru": "Чтобы брать заказы, откройте рейс или присоединитесь к рейсу.",  # NATIVE-READ
    },
    "staff.delivery.pool_needs_trip_open": {
        "en": "Open a trip to take orders.",
        "uz": "Buyurtma olish uchun reys oching.",  # NATIVE-READ
        "ru": "Чтобы брать заказы, откройте рейс.",  # NATIVE-READ
    },
    "staff.bottles.start_session": {
        "en": "▶️ Open trip",
        "uz": "▶️ Reys ochish",  # NATIVE-READ
        "ru": "▶️ Открыть рейс",  # NATIVE-READ
    },
    "staff.bottles.join_session": {
        "en": "🤝 Join a trip",
        "uz": "🤝 Reysga qo'shilish",  # NATIVE-READ
        "ru": "🤝 Присоединиться к рейсу",  # NATIVE-READ
    },
    "staff.bottles.leave_session": {
        "en": "🚪 Leave trip",
        "uz": "🚪 Reysdan chiqish",  # NATIVE-READ
        "ru": "🚪 Покинуть рейс",  # NATIVE-READ
    },
    "staff.bottles.no_open_sessions": {
        "en": "ℹ️ No open trips available to join right now.",
        "uz": "ℹ️ Hozirda qo'shilish uchun ochiq reyslar yo'q.",  # NATIVE-READ
        "ru": "ℹ️ Сейчас нет открытых рейсов для присоединения.",  # NATIVE-READ
    },
    "staff.bottles.choose_session_to_join": {
        "en": "Choose a trip to join:",
        "uz": "Qo'shilish uchun reysni tanlang:",  # NATIVE-READ
        "ru": "Выберите рейс для присоединения:",  # NATIVE-READ
    },
    "staff.bottles.session_owner": {
        "en": "Trip owner",
        "uz": "Reys egasi",  # NATIVE-READ
        "ru": "Владелец рейса",  # NATIVE-READ
    },
    # The truck in the backend's numbers (spec 2026-11-09 U1), on the session, return and join screens.
    "staff.bottles.full_on_truck": {
        "en": "Full on truck: {n}",
        "uz": "Mashinadagi to'la idishlar: {n}",
        "ru": "Полных в машине: {n}",
    },
    "staff.bottles.empties_on_truck": {
        "en": "Empties on truck: {n}",
        "uz": "Mashinadagi bo'sh idishlar: {n}",
        "ru": "Пустых в машине: {n}",
    },
    "staff.bottles.free_full_bottles": {
        "en": "Free full bottles: {n}",
        "uz": "Band qilinmagan to'la idishlar: {n}",
        "ru": "Свободных полных бутылей: {n}",  # NATIVE-READ
    },
    # One line per one-way unit on the trip beside the truck's bottles: what is on board and what is still free.
    "staff.bottles.unit_on_truck": {
        "en": "💧 {product}: {n} · free {free}",
        "uz": "💧 {product}: {n} · joy bor {free}",  # NATIVE-READ
        "ru": "💧 {product}: {n} · свободно {free}",  # NATIVE-READ
    },
    "staff.bottles.join_session_confirm_title": {
        "en": "Ask to join this trip?",
        "uz": "Ushbu reysga qo'shilishni so'raysizmi?",  # NATIVE-READ
        "ru": "Попросить присоединиться к рейсу?",  # NATIVE-READ
    },
    "staff.bottles.join_session_confirm_note": {
        "en": "The owner will be asked to approve. Once approved, orders you accept count against this trip's bottles.",
        "uz": "Reys egasidan tasdiq so'raladi. Tasdiqlangach, siz qabul qilgan buyurtmalar ushbu reys idishlariga hisoblanadi.",  # NATIVE-READ
        "ru": "Владелец рейса должен будет одобрить запрос. После одобрения принятые вами заказы будут учитываться за счёт бутылей этого рейса.",  # NATIVE-READ
    },
    "staff.bottles.confirm_join": {
        "en": "Send request",
        "uz": "So'rov yuborish",
        "ru": "Отправить запрос",
    },
    "staff.bottles.join_request_sent": {
        "en": "📨 Request sent to <b>{name}</b>. You'll get a message when they answer.",
        "uz": "📨 So'rov <b>{name}</b>ga yuborildi. U javob berganda sizga xabar keladi.",
        "ru": "📨 Запрос отправлен: <b>{name}</b>. Вы получите сообщение, когда он ответит.",
    },
    "staff.bottles.join_request_approved_owner": {
        "en": "✅ <b>{name}</b> is now on your trip.",
        "uz": "✅ <b>{name}</b> endi sizning reysingizda.",  # NATIVE-READ
        "ru": "✅ <b>{name}</b> теперь в вашем рейсе.",  # NATIVE-READ
    },
    "staff.bottles.join_request_declined_owner": {
        "en": "You declined <b>{name}</b>'s request.",
        "uz": "Siz <b>{name}</b>ning so'rovini rad etdingiz.",
        "ru": "Вы отклонили запрос: <b>{name}</b>.",
    },
    # The receiver's push: who sent what, every line as declared (`format_transfer_lines`), under the inbox's
    # three buttons (spec 2026-11-18 §6.7).
    "staff.bottles.notify.transfer_received_lines": {
        "en": "📥 {sender} sent you: {lines}",
        "uz": "📥 {sender} sizga yubordi: {lines}",  # NATIVE-READ
        "ru": "📥 {sender} передал вам: {lines}",  # NATIVE-READ
    },
    "staff.bottles.notify.join_requested": {
        "en": "🤝 <b>{name}</b> wants to join your trip. Orders they accept will count against your truck.",
        "uz": "🤝 <b>{name}</b> reysingizga qo'shilmoqchi. U qabul qilgan buyurtmalar sizning mashinangizga hisoblanadi.",  # NATIVE-READ
        "ru": "🤝 <b>{name}</b> хочет присоединиться к вашему рейсу. Принятые им заказы будут учитываться на вашей машине.",  # NATIVE-READ
    },
    "staff.bottles.notify.join_declined": {
        "en": "❌ <b>{name}</b> declined your request to join their trip.",
        "uz": "❌ <b>{name}</b> reysiga qo'shilish so'rovingizni rad etdi.",  # NATIVE-READ
        "ru": "❌ <b>{name}</b> отклонил ваш запрос на присоединение к рейсу.",  # NATIVE-READ
    },
    # The sender's message once the receiver has counted a transfer (spec 2026-11-09 T4, T5), rendered by
    # staff_bot/webhook_server.py::_render_bottle_event. The trip line is appended only when the backend reports the
    # trip really closed; the disputed sentence says an admin will check only when an admin was really alerted, and
    # its twin below asks the driver to tell one instead.
    "staff.bottles.notify.transfer_confirmed": {
        "en": "{receiver} confirmed {full} full + {empty} empty.",
        "uz": "{receiver} {full} ta to'la + {empty} ta bo'sh idishni tasdiqladi.",
        "ru": "{receiver} подтвердил(а): {full} полных + {empty} пустых.",
    },
    "staff.bottles.notify.trip_auto_closed": {
        "en": "Your trip was closed: nothing is left on your truck.",
        "uz": "Reysingiz yopildi: mashinangizda hech narsa qolmadi.",  # NATIVE-READ
        "ru": "Ваш рейс закрыт: в машине ничего не осталось.",  # NATIVE-READ
    },
    "staff.bottles.notify.transfer_disputed": {
        "en": "{receiver} counted {cfull} full + {cempty} empty; you sent {dfull} full + {dempty} empty. An admin will check it.",
        "uz": "{receiver} {cfull} ta to'la + {cempty} ta bo'sh idish sanadi; siz {dfull} ta to'la + {dempty} ta bo'sh yubordingiz. Admin buni tekshiradi.",
        "ru": "{receiver} насчитал(а) {cfull} полных + {cempty} пустых; вы отправили {dfull} полных + {dempty} пустых. Администратор это проверит.",
    },
    "staff.bottles.notify.transfer_disputed_no_admin": {
        "en": "{receiver} counted {cfull} full + {cempty} empty; you sent {dfull} full + {dempty} empty. Please tell an admin so they can settle it.",
        "uz": "{receiver} {cfull} ta to'la + {cempty} ta bo'sh idish sanadi; siz {dfull} ta to'la + {dempty} ta bo'sh yubordingiz. Iltimos, hal qilishlari uchun adminga xabar bering.",
        "ru": "{receiver} насчитал(а) {cfull} полных + {cempty} пустых; вы отправили {dfull} полных + {dempty} пустых. Пожалуйста, сообщите администратору, чтобы он решил вопрос.",
    },
    # The same three answers from a backend that publishes the transfer's `lines` (every push since the 10 L
    # trip): `{lines}`, `{counted}` and `{declared}` come from `format_transfer_lines`. The four above stay for a
    # push queued before that deploy.
    "staff.bottles.notify.transfer_confirmed_lines": {
        "en": "{receiver} confirmed {lines}.",
        "uz": "{receiver} tasdiqladi: {lines}.",  # NATIVE-READ
        "ru": "{receiver} подтвердил(а): {lines}.",  # NATIVE-READ
    },
    "staff.bottles.notify.transfer_disputed_lines": {
        "en": "{receiver} counted {counted}; you sent {declared}. An admin will check it.",
        "uz": "{receiver} sanadi: {counted}; siz yubordingiz: {declared}. Admin buni tekshiradi.",  # NATIVE-READ
        "ru": "{receiver} насчитал(а): {counted}; вы отправили: {declared}. Администратор это проверит.",  # NATIVE-READ
    },
    "staff.bottles.notify.transfer_disputed_lines_no_admin": {
        "en": "{receiver} counted {counted}; you sent {declared}. Please tell an admin so they can settle it.",
        "uz": "{receiver} sanadi: {counted}; siz yubordingiz: {declared}. Iltimos, hal qilishlari uchun adminga xabar bering.",  # NATIVE-READ
        "ru": "{receiver} насчитал(а): {counted}; вы отправили: {declared}. Пожалуйста, сообщите администратору, чтобы он решил вопрос.",  # NATIVE-READ
    },
    # The sender's push when the receiver rejects (spec 2026-11-18 §6.14, word for word): `{ref}` is the
    # transfer's first eight characters, `{lines}` every line as declared. The second line follows only when the
    # backend reports the sender's trip had closed before the reject.
    "staff.bottles.notify.transfer_rejected": {
        "en": "❌ {receiver} rejected transfer #{ref}. {lines} are back on your trip.",
        "uz": "❌ {receiver} #{ref} o'tkazmangizni rad etdi. {lines} reysingizga qaytdi.",  # NATIVE-READ
        "ru": "❌ {receiver} отклонил передачу #{ref}. {lines} вернулись в ваш рейс.",  # NATIVE-READ
    },
    # The same push when the office did it (`cancelled_by_office`): the receiver never answered.
    "staff.bottles.notify.transfer_cancelled_by_office": {
        "en": "❌ The office cancelled transfer #{ref} to {receiver}. {lines} are back on your trip.",
        "uz": "❌ Ofis {receiver} ga #{ref} o'tkazmangizni bekor qildi. {lines} reysingizga qaytdi.",  # NATIVE-READ
        "ru": "❌ Офис отменил передачу #{ref} для {receiver}. {lines} вернулись в ваш рейс.",  # NATIVE-READ
    },
    "staff.bottles.notify.transfer_rejected_trip_closed": {
        "en": "Your trip was already closed; its difference was recalculated.",
        "uz": "Reys yopilgan edi, farq qayta hisoblandi.",  # NATIVE-READ
        "ru": "Рейс был закрыт, расхождение пересчитано.",  # NATIVE-READ
    },
    # What the office did without the driver (spec 2026-12-16 §5.4): the receiver of a transfer it cancelled, and the
    # co-driver it took off a trip. The office's reason is its own note and is not sent.
    "staff.bottles.notify.transfer_withdrawn": {
        "en": "The office cancelled transfer #{ref} from {sender}. You don't need to count it.",
        "uz": "Ofis {sender} yuborgan #{ref} o'tkazmani bekor qildi. Uni sanashingiz shart emas.",  # NATIVE-READ
        "ru": "Офис отменил передачу #{ref} от {sender}. Пересчитывать её не нужно.",  # NATIVE-READ
    },
    "staff.bottles.notify.member_removed": {
        "en": "The office took you off {owner}'s trip. Your own stops did not change.",
        "uz": "Ofis sizni {owner} reysidan chiqardi. O'zingizning buyurtmalaringiz o'zgarmadi.",  # NATIVE-READ
        "ru": "Офис снял вас с рейса водителя {owner}. Ваши собственные заказы не изменились.",  # NATIVE-READ
    },
    "staff.bottles.join_request_approve": {
        "en": "Approve",
        "uz": "Tasdiqlash",
        "ru": "Одобрить",
    },
    "staff.bottles.join_request_decline": {
        "en": "Decline",
        "uz": "Rad etish",
        "ru": "Отклонить",
    },
    "staff.bottles.joined_session": {
        "en": "Joined {name}'s trip!",
        "uz": "{name} reysiga qo'shildingiz!",  # NATIVE-READ
        "ru": "Вы присоединились к рейсу {name}!",  # NATIVE-READ
    },
    "staff.bottles.joined_session_info": {
        "en": "You can now accept orders. Bottles will be deducted from the shared trip.",
        "uz": "Endi buyurtmalarni qabul qilishingiz mumkin. Idishlar umumiy reysdan hisoblanadi.",  # NATIVE-READ
        "ru": "Теперь вы можете принимать заказы. Бутыли будут списываться из общего рейса.",  # NATIVE-READ
    },
    "staff.bottles.left_session": {  # the call site draws the ✅
        "en": "You have left the trip.",
        "uz": "Siz reysdan chiqdingiz.",  # NATIVE-READ
        "ru": "Вы покинули рейс.",  # NATIVE-READ
    },
    "staff.bottles.current_membership_title": {
        "en": "Active co-driver trip",
        "uz": "Faol hamkor reysi",  # NATIVE-READ
        "ru": "Активный совместный рейс",  # NATIVE-READ
    },
    "staff.bottles.session_closed_membership_revoked": {
        "en": "ℹ️ The trip you joined has been closed. Open or join a new trip when needed.",
        "uz": "ℹ️ Siz qo'shilgan reys yopildi. Kerak bo'lganda yangi reys oching yoki qo'shiling.",  # NATIVE-READ
        "ru": "ℹ️ Рейс, к которому вы присоединились, закрыт. При необходимости откройте новый рейс или присоединитесь к нему.",  # NATIVE-READ
    },
    "staff.bottles.no_active_membership": {
        "en": "ℹ️ You are not currently on any colleague's trip.",
        "uz": "ℹ️ Hozirda hech qanday hamkasb reysiga qo'shilmagansiz.",  # NATIVE-READ
        "ru": "ℹ️ Сейчас вы не присоединены ни к чьему рейсу.",  # NATIVE-READ
    },
    "staff.bottles.session_not_found": {
        "en": "❌ Trip not found. It may have been closed.",
        "uz": "❌ Reys topilmadi. U yopilgan bo'lishi mumkin.",  # NATIVE-READ
        "ru": "❌ Рейс не найден. Возможно, он уже закрыт.",  # NATIVE-READ
    },
    "staff.bottles.membership_status_active": {
        "en": "Active",
        "uz": "Faol",
        "ru": "Активен",
    },
    "staff.bottles.membership_status_left": {
        "en": "Left",
        "uz": "Chiqib ketdi",
        "ru": "Покинул",
    },
    "staff.bottles.membership_status_revoked": {
        "en": "Revoked",
        "uz": "Bekor qilindi",
        "ru": "Отозван",
    },
    "staff.bottles.invite_codriver": {
        "en": "👥 Invite Co-driver",
        "uz": "👥 Hamkorni taklif qilish",
        "ru": "👥 Пригласить напарника",
    },
    "staff.bottles.no_drivers_to_invite": {
        "en": "ℹ️ No available drivers to invite. All drivers either have their own trip or are already on one.",
        "uz": "ℹ️ Taklif qilish uchun mavjud haydovchi yo'q. Barcha haydovchilarning o'z reysi bor yoki ular allaqachon reysda.",  # NATIVE-READ
        "ru": "ℹ️ Нет доступных водителей для приглашения. У всех водителей либо свой рейс, либо они уже в рейсе.",  # NATIVE-READ
    },
    "staff.bottles.choose_driver_to_invite": {
        "en": "👥 Choose a driver to invite to your trip:",
        "uz": "👥 Reysingizga taklif qilish uchun haydovchini tanlang:",  # NATIVE-READ
        "ru": "👥 Выберите водителя для приглашения в ваш рейс:",  # NATIVE-READ
    },
    "staff.bottles.invite_codriver_confirm": {
        "en": "Invite this driver to join your trip as a co-driver?",
        "uz": "Bu haydovchini reysingizga hamkor sifatida taklif qilasizmi?",  # NATIVE-READ
        "ru": "Пригласить этого водителя в ваш рейс как напарника?",  # NATIVE-READ
    },
    "staff.bottles.invite_codriver_confirm_note": {
        "en": "ℹ️ They will be able to deliver orders and collect bottles on your trip.",
        "uz": "ℹ️ Ular sizning reysingiz doirasida buyurtmalarni yetkazib berish va idish yig'ish imkoniyatiga ega bo'ladi.",  # NATIVE-READ
        "ru": "ℹ️ Они смогут доставлять заказы и собирать бутыли в рамках вашего рейса.",  # NATIVE-READ
    },
    "staff.bottles.confirm_invite": {
        "en": "✅ Confirm Invite",
        "uz": "✅ Taklif qilishni tasdiqlash",
        "ru": "✅ Подтвердить приглашение",
    },
    "staff.bottles.codriver_invited": {
        "en": "✅ <b>{name}</b> has been added to your trip as a co-driver.",
        "uz": "✅ <b>{name}</b> reysingizga hamkor sifatida qo'shildi.",  # NATIVE-READ
        "ru": "✅ <b>{name}</b> добавлен в ваш рейс как напарник.",  # NATIVE-READ
    },
    "staff.bottles.no_open_session_to_invite": {
        "en": "❌ You must have an open trip to invite a co-driver.",
        "uz": "❌ Hamkorni taklif qilish uchun ochiq reysingiz bo'lishi kerak.",  # NATIVE-READ
        "ru": "❌ Для приглашения напарника нужен открытый рейс.",  # NATIVE-READ
    },
    "staff.delivery.cod_prepaid_reserved": {
        "en": "COD prepaid reserved",
        "uz": "Naqd to'lov uchun band qilingan oldindan to'lov",
        "ru": "Зарезервированная предоплата за наложенный платёж",
    },
    "staff.delivery.cash_to_collect_now": {
        "en": "Cash to collect",
        "uz": "Naqd olish kerak",
        "ru": "Получить наличными",
    },
    "staff.delivery.prior_debt": {
        "en": "Previous debt",
        "uz": "Oldingi qarz",
        "ru": "Предыдущий долг",
    },
    "staff.delivery.paid_label": {
        "en": "Paid",
        "uz": "To'langan",
        "ru": "Оплачено",
    },
    "staff.delivery.paid_from_balance": {
        "en": "{amount} from balance",
        "uz": "{amount} balansdan",
        "ru": "{amount} с баланса",
    },
    "staff.delivery.cod_prepaid_deduction": {
        "en": "COD prepaid deduction",
        "uz": "Naqd to'lovdan oldindan to'lov ushlanmasi",
        "ru": "Вычет предоплаты из наложенного платежа",
    },
    "staff.delivery.no_cash_due_after_cod": {
        "en": "No cash due after COD prepaid deduction",
        "uz": "Oldindan to'lov ushlangandan keyin naqd pul talab qilinmaydi",
        "ru": "Наличные не требуются после вычета предоплаты",
    },
    # The receiver's three answers to a pending transfer (spec 2026-11-18 §6.7): Confirm names every line as
    # declared (`format_transfer_lines`), then a count of his own, then Reject.
    "staff.delivery.transfer_confirm_lines_button": {
        "en": "Confirm {lines}",
        "uz": "Tasdiqlash: {lines}",  # NATIVE-READ
        "ru": "Подтвердить: {lines}",  # NATIVE-READ
    },
    # The spec's words (§6.7 mock); the keyboard puts the ✏️ in front, so the value carries none.
    "staff.delivery.transfer_custom_count_button": {
        "en": "Enter other numbers",
        "uz": "Boshqa son kiritish",  # NATIVE-READ
        "ru": "Ввести другие числа",  # NATIVE-READ
    },
    # Reject and its one confirmation (spec 2026-11-18 §6.14, word for word). It cannot be undone, so it asks
    # once; Back leaves the transfer pending. `{sender}` is the sender's name.
    "staff.delivery.transfer_reject_button": {
        "en": "❌ Reject",
        "uz": "❌ Rad etish",  # NATIVE-READ
        "ru": "❌ Отклонить",  # NATIVE-READ
    },
    # Every inbox button names the transfer it answers, so with several waiting the receiver counts or rejects the
    # right one (B-26). The keyboard puts ✏️ / ❌ in front, so the values carry none. `{ref}` is the transfer's first
    # eight characters, as on its inbox row. The two keys above stay for a push without a ref and for the old bot.
    "staff.delivery.transfer_row_custom": {
        "en": "Other numbers · {sender} #{ref}",
        "uz": "Boshqa son · {sender} #{ref}",  # NATIVE-READ
        "ru": "Другие числа · {sender} #{ref}",  # NATIVE-READ
    },
    # The count button of a push queued before the backend published `transfer_ref`: the sender alone names it.
    "staff.delivery.transfer_row_custom_no_ref": {
        "en": "Other numbers · {sender}",
        "uz": "Boshqa son · {sender}",  # NATIVE-READ
        "ru": "Другие числа · {sender}",  # NATIVE-READ
    },
    "staff.delivery.transfer_row_reject": {
        "en": "Reject · {sender}",
        "uz": "Rad etish · {sender}",  # NATIVE-READ
        "ru": "Отклонить · {sender}",  # NATIVE-READ
    },
    # Past the inbox's five rows of buttons: how many more transfers wait (B-26).
    "staff.delivery.transfers_more": {
        "en": "+{n}",
        "uz": "+{n}",  # NATIVE-READ
        "ru": "+{n}",  # NATIVE-READ
    },
    # The inbox text's last line when the rows past one Telegram message were cut from the end: how many (O3).
    "staff.delivery.inbox_more": {
        "en": "+{count} more",
        "uz": "yana {count} ta",  # NATIVE-READ
        "ru": "ещё {count}",  # NATIVE-READ
    },
    "staff.delivery.transfer_reject_confirm": {
        "en": "Reject? What was sent goes back to {sender}'s trip.",
        "uz": "Rad etasizmi? Yuborilganlar {sender} reysiga qaytadi.",  # NATIVE-READ
        "ru": "Отклонить? Отправленное вернётся в рейс {sender}.",  # NATIVE-READ
    },
    "staff.delivery.transfer_reject_yes": {
        "en": "Yes, reject",
        "uz": "Ha, rad etaman",  # NATIVE-READ
        "ru": "Да, отклонить",  # NATIVE-READ
    },
    "staff.delivery.transfer_reject_back": {
        "en": "Back",
        "uz": "Orqaga",  # NATIVE-READ
        "ru": "Назад",  # NATIVE-READ
    },
    "staff.delivery.transfer_rejected_reply": {
        "en": "❌ Rejected. {sender} has been told.",
        "uz": "❌ Rad etildi. {sender} xabardor qilindi.",  # NATIVE-READ
        "ru": "❌ Отклонено. {sender} получил уведомление.",  # NATIVE-READ
    },
    "staff.tryout.pickup_all_label": {
        "en": "All ({label})",
        "uz": "Hammasi ({label})",
        "ru": "Все ({label})",
    },
    "staff.delivery.active_cod_debts": {
        "en": "Active COD (Cash on Delivery) debts",
        "uz": "Faol naqd to'lov qarzlari",
        "ru": "Активные долги по наложенным платежам",
    },
    # `{balance}` is the PLACE's pool (`customer_bottle_balance`, clamped at 0),
    # so at a shared workplace it includes a coworker's empties and the driver may
    # legitimately be handed more than THIS customer ever received. "Customer
    # currently holds" made that read like an accusation; anchor it on the door.
    "staff.delivery.bottles_return_prompt": {
        "en": "How many bottles (18.9 L) did the customer return? At this address: {balance}",
        "uz": "Mijoz nechta idish (18,9 l) qaytardi? Ushbu manzilda: {balance} ta",
        "ru": "Сколько бутылок (18,9 л) вернул клиент? По этому адресу: {balance}",
    },
    # Same prompt when some of the place's empties are try-out bottles.
    "staff.delivery.bottles_return_prompt_tryout": {
        "en": "How many bottles (18.9 L) did the customer return? At this address: {balance}, of which {tryout} are try-out bottles",
        "uz": "Mijoz nechta idish (18,9 l) qaytardi? Ushbu manzilda: {balance} ta, shundan {tryout} tasi sinov idishlari",
        "ru": "Сколько бутылок (18,9 л) вернул клиент? По этому адресу: {balance}, из них {tryout} — пробные",
    },
    # TRUE ZERO only — the over-returned arm has its own key
    # (staff.delivery.bottles_return_prompt_over_returned), because there the
    # record exists and is negative.
    "staff.delivery.bottles_return_prompt_no_balance": {
        "en": "How many bottles (18.9 L) did the customer return? No empties are on record at this address yet.",
        "uz": "Mijoz nechta idish (18,9 l) qaytardi? Ushbu manzilda hozircha qayd etilgan bo'sh idish yo'q.",
        "ru": "Сколько бутылок (18,9 л) вернул клиент? По этому адресу пока нет учтённой тары.",
    },
    "staff.delivery.cash_already_collected": {
        "en": "Paid in full — no cash to collect",
        "uz": "To'liq to'langan — naqd olinmaydi",
        "ru": "Оплачено полностью — наличные не нужны",
    },
    "staff.delivery.cash_partially_collected": {
        "en": "Cash partially collected",
        "uz": "Naqd pul qisman yig'ib olingan",
        "ru": "Наличные получены частично",
    },
    "staff.delivery.cod_collection_amount_exceeds_outstanding": {
        "en": "Amount exceeds outstanding ({amount}). Please enter a smaller value.",
        "uz": "Summa qoldiqdan ({amount}) ortiq. Iltimos, kichikroq qiymat kiriting.",
        "ru": "Сумма превышает остаток ({amount}). Введите меньшее значение.",
    },
    "staff.delivery.cod_collection_amount_prompt": {
        "en": "Enter the amount you collected (UZS):",
        "uz": "Yig'ib olgan summani kiriting (UZS):",
        "ru": "Введите полученную сумму (UZS):",
    },
    "staff.delivery.cod_collection_note_prompt": {
        "en": "Add a note for this collection of {amount} (or send /skip to record without a note):",
        "uz": "Ushbu {amount} yig'imi uchun izoh qo'shing (izohsiz qayd qilish uchun /skip yuboring):",
        "ru": "Добавьте примечание для сбора {amount} (или отправьте /skip, чтобы записать без примечания):",
    },
    "staff.delivery.cod_collection_overpayment_confirm": {
        "en": "You entered {amount}, but the customer's outstanding COD debt is only {outstanding}. The surplus {overpayment} will be recorded as customer prepayment and auto-applied to future COD orders. Confirm?",
        "uz": "Siz {amount} kiritdingiz, ammo mijozning naqd to'lov qarzi atigi {outstanding}. Ortiqcha {overpayment} mijozning oldindan to'lovi sifatida qayd qilinadi va keyingi naqd to'lov buyurtmalariga avtomatik qo'llaniladi. Tasdiqlaysizmi?",
        "ru": "Вы ввели {amount}, но задолженность клиента по наложенному платежу — всего {outstanding}. Излишек {overpayment} будет записан как предоплата клиента и автоматически применён к будущим заказам с наложенным платежом. Подтверждаете?",
    },
    "staff.delivery.cod_collection_recorded": {
        "en": "Collection recorded successfully.",
        "uz": "Yig'im muvaffaqiyatli qayd qilindi.",
        "ru": "Сбор успешно записан.",
    },
    "staff.delivery.cod_debtors_hint": {
        "en": "Select a customer to view their statement:",
        "uz": "Hisobotni ko'rish uchun mijozni tanlang:",
        "ru": "Выберите клиента, чтобы открыть отчёт:",
    },
    "staff.delivery.cod_debtors_title": {
        "en": "Customers with outstanding COD (Cash on Delivery) debt",
        "uz": "To'lanmagan naqd to'lov qarzi bor mijozlar",
        "ru": "Клиенты с непогашенным долгом по наложенному платежу",
    },
    "staff.delivery.cod_statement_title": {
        "en": "COD (Cash on Delivery) statement",
        "uz": "Naqd to'lovlar hisoboti",
        "ru": "Отчёт по наложенным платежам",
    },
    "staff.delivery.collect_custom_cod": {
        "en": "Collect custom amount",
        "uz": "Boshqa summa yig'ish",
        "ru": "Получить другую сумму",
    },
    "staff.delivery.collect_full_cod": {
        "en": "Collect full COD (Cash on Delivery)",
        "uz": "To'liq naqd to'lov qarzini yig'ish",
        "ru": "Получить долг полностью",
    },
    "staff.delivery.collection_notes_required": {
        "en": "A note is required for this collection. Please send the note text.",
        "uz": "Ushbu yig'im uchun izoh talab qilinadi. Iltimos, izoh matnini yuboring.",
        "ru": "Для этого сбора требуется примечание. Отправьте текст примечания.",
    },
    "staff.delivery.invalid_cash_amount": {
        "en": "Invalid cash amount. Please enter a positive number.",
        "uz": "Noto'g'ri naqd summa. Iltimos, musbat son kiriting.",
        "ru": "Некорректная сумма. Введите положительное число.",
    },
    "staff.delivery.no_cod_debt": {
        "en": "No outstanding COD (Cash on Delivery) debt.",
        "uz": "To'lanmagan naqd to'lov qarzi yo'q.",
        "ru": "Нет непогашенного долга по наложенным платежам.",
    },
    "staff.delivery.no_cod_debtors": {
        "en": "No customers with outstanding COD (Cash on Delivery) debt right now.",
        "uz": "Hozircha to'lanmagan naqd to'lov qarzi bor mijozlar yo'q.",
        "ru": "Сейчас нет клиентов с непогашенным долгом по наложенному платежу.",
    },
    "staff.delivery.risk_flags": {
        "en": "Risk flags",
        "uz": "Xavf belgilari",
        "ru": "Признаки риска",
    },
    "staff.delivery.total_outstanding": {
        "en": "Total outstanding",
        "uz": "Jami qoldiq",
        "ru": "Общий остаток",
    },
    "staff.order.unknown": {
        "en": "Unknown order",
        "uz": "Noma'lum buyurtma",
        "ru": "Неизвестный заказ",
    },
    # The operator's and the sales agent's order screens (spec 2026-11-18 §6.24): the payment menu came back empty
    # and the backend says the basket took methods off (`basket_restricted`). It cannot say whether cash was also
    # removed by another rule, so the copy never says "choose cash"; it says the basket is what to change.
    "staff.order.no_rails_basket": {
        "en": "None of this customer's payment methods can be used for the items in this basket. "
        "Remove them or change the basket, and the order can go on.",
        "uz": "Bu savatdagi tovarlar uchun mijozning hech bir to'lov usulidan foydalanib bo'lmaydi. "  # NATIVE-READ
        "Ularni olib tashlang yoki savatni o'zgartiring, shunda buyurtmani davom ettirish mumkin.",
        "ru": "Для товаров в этой корзине не подходит ни один способ оплаты этого клиента. "  # NATIVE-READ
        "Уберите их или измените корзину, и заказ можно будет продолжить.",
    },
    # An accessory the catalogue publishes as not in stock (spec 2026-11-18 §6.20), on the operator's product list
    # and the agent's basket line; the call site prefixes ❌. The customer bot's own word for it.
    "staff.order.out_of_stock": {
        "en": "Out of stock",
        "uz": "Tugagan",  # NATIVE-READ
        "ru": "Нет в наличии",  # NATIVE-READ
    },
    "staff.account_deactivated": {
        "en": "Your delivery account has been deactivated. Please contact your administrator.",
        "uz": "Yetkazib berish hisobingiz faolsizlantirilgan. Iltimos, administrator bilan bog'laning.",
        "ru": "Ваша учётная запись курьера деактивирована. Пожалуйста, свяжитесь с администратором.",
    },
    # Price-change lines (staff_bot/utils/price_lines.py): the dated coming price on the operator's product list,
    # the kept-price split on the cart and confirm screens. Prices, quantities and dates are placeholders the server
    # fills; no digit is typed in the copy.
    "staff.price_change.upcoming_line": {
        "en": "From {date}: {price}",
        "uz": "{date} dan boshlab: {price}",  # NATIVE-READ
        "ru": "С {date}: {price}",  # NATIVE-READ
    },
    "staff.price_change.courtesy_split": {
        "en": "{courtesy_qty} × {courtesy_price} (old price kept) + {regular_qty} × {regular_price}",
        "uz": "{courtesy_qty} × {courtesy_price} (eski narx saqlangan) + {regular_qty} × {regular_price}",  # NATIVE-READ
        "ru": "{courtesy_qty} × {courtesy_price} (старая цена сохранена) + {regular_qty} × {regular_price}",  # NATIVE-READ
    },
    "staff.price_change.courtesy_only": {
        "en": "{courtesy_qty} × {courtesy_price} (old price kept)",
        "uz": "{courtesy_qty} × {courtesy_price} (eski narx saqlangan)",  # NATIVE-READ
        "ru": "{courtesy_qty} × {courtesy_price} (старая цена сохранена)",  # NATIVE-READ
    },
    "staff.price_change.status_available": {
        "en": "Old price kept for this customer until {date}:",
        "uz": "Bu mijoz uchun eski narx {date} gacha saqlanadi:",  # NATIVE-READ
        "ru": "Для этого клиента старая цена сохраняется до {date}:",  # NATIVE-READ
    },
    "staff.price_change.status_cap_line": {
        "en": "{product}: up to {cap}",
        "uz": "{product}: {cap} tagacha",  # NATIVE-READ
        "ru": "{product}: до {cap} шт.",  # NATIVE-READ
    },
    "staff.price_change.status_used": {
        "en": "Old price already used on order {order_number}",
        "uz": "Eski narx {order_number} buyurtmasida ishlatilgan",  # NATIVE-READ
        "ru": "Старая цена уже использована в заказе {order_number}",  # NATIVE-READ
    },
    "staff.price_change.price_changed_note": {
        "en": "⚠️ The total changed after this screen was drawn (a price update). Read the new total to the customer and confirm again.",
        "uz": "⚠️ Bu oyna chizilgandan keyin summa o'zgardi (narx yangilandi). Yangi summani mijozga ayting va qayta tasdiqlang.",  # NATIVE-READ
        "ru": "⚠️ Сумма изменилась после того, как экран был показан (обновление цены). Назовите клиенту новую сумму и подтвердите ещё раз.",  # NATIVE-READ
    },
}


# The driver-expense category labels, keyed by category code (`DRIVER_EXPENSE_CATEGORIES`). The Slack posts read the
# English rows; the bot's screens read all three.
DRIVER_EXPENSE_CATEGORY_TRANSLATIONS = {
    "fuel": {"en": "Fuel", "uz": "Yoqilg'i", "ru": "Топливо"},  # NATIVE-READ
    "new_bottles": {"en": "New bottles", "uz": "Yangi idishlar", "ru": "Новые бутыли"},  # NATIVE-READ
    "caps": {"en": "Caps", "uz": "Qopqoqlar", "ru": "Крышки"},  # NATIVE-READ
    "labels": {"en": "Labels", "uz": "Yorliqlar", "ru": "Этикетки"},  # NATIVE-READ
    "other_supplies": {"en": "Other supplies", "uz": "Boshqa materiallar", "ru": "Прочие материалы"},  # NATIVE-READ
    "vehicle": {"en": "Car repair", "uz": "Mashina ta'miri", "ru": "Ремонт машины"},  # NATIVE-READ
    "parking_wash": {"en": "Parking/wash", "uz": "Avtoturargoh/yuvish", "ru": "Парковка/мойка"},  # NATIVE-READ
    "other": {"en": "Other", "uz": "Boshqa", "ru": "Другое"},  # NATIVE-READ
}

# The driver-expense status labels, keyed by status code (`DRIVER_EXPENSE_STATUSES`), for the My expenses list.
DRIVER_EXPENSE_STATUS_TRANSLATIONS = {
    "pending": {"en": "Waiting", "uz": "Kutilmoqda", "ru": "Ожидает"},  # NATIVE-READ
    "approved": {"en": "Approved", "uz": "Tasdiqlandi", "ru": "Утверждён"},  # NATIVE-READ
    "rejected": {"en": "Not approved", "uz": "Tasdiqlanmadi", "ru": "Не утверждён"},  # NATIVE-READ
    "withdrawn": {"en": "Withdrawn", "uz": "Qaytarib olingan", "ru": "Отозван"},  # NATIVE-READ
}

ROLE_TRANSLATIONS = {
    "delivery_driver": {"en": "Delivery Driver", "uz": "Kuryer", "ru": "Курьер"},
    "operator": {"en": "Operator", "uz": "Operator", "ru": "Оператор"},
    "sales_agent": {"en": "Sales Agent", "uz": "Savdo agenti", "ru": "Торговый агент"},
}

# MUST cover every `shared.enums.DeliveryStatus` value, not just the ones a
# driver can move a delivery INTO. `keyboards/delivery.py::active_delivery_actions`
# labels a button for every successor in `DELIVERY_STATUS_TRANSITIONS`, while
# `formatters.py::format_delivery_status` falls through to
# `staff.delivery.status.{status}` for anything outside its own map — including
# the CANCELLED a refusal names when an order was cancelled under the driver, a
# status no driver button offers since F4.
# Both are fed straight from the enum, so a narrower catalog here prints the
# humanised English key tail on a driver's screen. `_add_dynamic_keys` derives
# from the enum for exactly this reason; keep the two in step.
DELIVERY_STATUS_TRANSLATIONS = {
    "scheduled": {"en": "Scheduled", "uz": "Rejalashtirilgan", "ru": "Запланирован"},
    "pending": {"en": "Pending", "uz": "Kutilmoqda", "ru": "В ожидании"},
    "assigned": {"en": "Assigned", "uz": "Biriktirilgan", "ru": "Назначен"},
    "picked_up": {"en": "Picked Up", "uz": "Olib ketildi", "ru": "Забран"},
    "in_transit": {"en": "In Transit", "uz": "Yolda", "ru": "В пути"},
    "arrived": {"en": "Arrived", "uz": "Yetib keldi", "ru": "Прибыл"},
    "delivered": {"en": "Delivered", "uz": "Yetkazildi", "ru": "Доставлен"},
    "failed": {"en": "Failed", "uz": "Muvaffaqiyatsiz", "ru": "Неудачно"},
    "cancelled": {"en": "Cancelled", "uz": "Bekor qilingan", "ru": "Отменен"},
    "returned": {"en": "Returned", "uz": "Qaytarilgan", "ru": "Возвращен"},
    "rescheduled": {"en": "Rescheduled", "uz": "Ko'chirildi", "ru": "Перенесён"},
}

# Driver cash-reconciliation session status — `shared.enums.DriverCashSessionStatus`.
# `status_update.py::_format_session_summary` used to print the raw enum value
# ("open", "force_closed") onto the money screen in every language.
CASH_SESSION_STATUS_TRANSLATIONS = {
    "open": {"en": "Open", "uz": "Ochiq", "ru": "Открыта"},
    "partial": {"en": "Partially submitted", "uz": "Qisman topshirilgan", "ru": "Частично сдано"},
    "submitted": {"en": "Submitted", "uz": "Topshirilgan", "ru": "Сдано"},
    "verified": {"en": "Verified", "uz": "Tasdiqlangan", "ru": "Проверено"},
    "mismatch": {"en": "Mismatch", "uz": "Nomuvofiqlik", "ru": "Расхождение"},
    "overdue": {"en": "Overdue", "uz": "Muddati o'tgan", "ru": "Просрочено"},
    "resolved": {"en": "Resolved", "uz": "Hal qilingan", "ru": "Урегулировано"},
    "force_closed": {"en": "Force closed", "uz": "Majburan yopilgan", "ru": "Закрыта принудительно"},
}

# Bottle-accountability session status — `shared.enums.DriverBottleSessionStatus`.
# `bottle_collection.py::_format_session` used to render `[{status.upper()}]`.
# The trip screen's [status] (spec 2026-11-25 §7.1): ru agrees with "рейс" (masculine), "[Открыт]".
BOTTLE_SESSION_STATUS_TRANSLATIONS = {
    "open": {"en": "Open", "uz": "Ochiq", "ru": "Открыт"},  # NATIVE-READ
    "closed": {"en": "Closed", "uz": "Yopiq", "ru": "Закрыт"},  # NATIVE-READ
    "force_closed": {"en": "Force closed", "uz": "Majburan yopilgan", "ru": "Закрыт принудительно"},  # NATIVE-READ
    "cancelled": {"en": "Cancelled", "uz": "Bekor qilingan", "ru": "Отменён"},  # NATIVE-READ
}

# Reconciliation risk flags — emitted as snake_case identifiers by
# `DriverReconciliationService._build_risk_flags` and previously joined straight
# into the driver's cash screen ("Признаки риска: cash_on_hand_warning").
RISK_FLAG_TRANSLATIONS = {
    "cash_on_hand_escalation": {
        "en": "Cash on hand above escalation limit",
        "uz": "Qo'ldagi naqd pul eskalatsiya chegarasidan yuqori",
        "ru": "Наличные на руках выше порога эскалации",
    },
    "cash_on_hand_warning": {
        "en": "Cash on hand above warning limit",
        "uz": "Qo'ldagi naqd pul ogohlantirish chegarasidan yuqori",
        "ru": "Наличные на руках выше порога предупреждения",
    },
    "repeated_mismatch_pattern": {
        "en": "Repeated mismatches recently",
        "uz": "So'nggi paytda takroriy nomuvofiqliklar",
        "ru": "Повторяющиеся расхождения за последнее время",
    },
    "submission_overdue": {
        "en": "Cash submission overdue",
        "uz": "Naqd pulni topshirish muddati o'tgan",
        "ru": "Сдача наличных просрочена",
    },
    "reconciliation_warning_due": {
        "en": "Reconciliation due soon",
        "uz": "Hisob-kitob muddati yaqinlashdi",
        "ru": "Скоро срок сверки",
    },
}

FAILED_REASON_TRANSLATIONS = {
    "customer_unavailable": {
        "en": "Customer unavailable",
        "uz": "Mijoz javob bermadi",
        "ru": "Клиент недоступен",
    },
    "customer_refused": {
        "en": "Customer refused",
        "uz": "Mijoz rad etdi",
        "ru": "Клиент отказался",
    },
    "wrong_address": {
        "en": "Wrong address",
        "uz": "Noto'gri manzil",
        "ru": "Неправильный адрес",
    },
    "product_damaged": {
        "en": "Product damaged",
        "uz": "Mahsulot shikastlangan",
        "ru": "Товар поврежден",
    },
    "other": {
        "en": "Other",
        "uz": "Boshqa",
        "ru": "Другое",
    },
}

PAYMENT_TRANSLATIONS = {
    "cash": {"en": "Cash", "uz": "Naqd", "ru": "Наличные"},
    "card": {"en": "Card", "uz": "Karta", "ru": "Карта"},
    "payme": {"en": "Payme", "uz": "Payme", "ru": "Payme"},
    "click": {"en": "Click", "uz": "Click", "ru": "Click"},
    "loyalty_points": {
        "en": "AquaCoins",
        "uz": "AquaCoins",
        "ru": "AquaCoins",
    },
    "business_account": {
        "en": "Business Account",
        "uz": "Biznes hisobi",
        "ru": "Бизнес-счет",
    },
}

ORDER_STATUS_TRANSLATIONS = {
    "pending": {"en": "Pending", "uz": "Kutilmoqda", "ru": "В ожидании"},
    "confirmed": {"en": "Confirmed", "uz": "Tasdiqlangan", "ru": "Подтвержден"},
    "preparing": {"en": "Preparing", "uz": "Tayyorlanmoqda", "ru": "Готовится"},
    "out_for_delivery": {"en": "Out for Delivery", "uz": "Yetkazishda", "ru": "На доставке"},
    "delivered": {"en": "Delivered", "uz": "Yetkazildi", "ru": "Доставлен"},
    "cancelled": {"en": "Cancelled", "uz": "Bekor qilingan", "ru": "Отменен"},
    "returned": {"en": "Returned", "uz": "Qaytarilgan", "ru": "Возвращен"},
}

EXTRA_TRANSLATIONS = {
    "staff.addresses": {"en": "Addresses", "uz": "Manzillar", "ru": "Адреса"},
    "staff.orders": {"en": "Orders", "uz": "Buyurtmalar", "ru": "Заказы"},
    "staff.items": {"en": "items", "uz": "mahsulot", "ru": "позиций"},
    "staff.auth_cancelled": {"en": "Authentication cancelled.", "uz": "Autentifikatsiya bekor qilindi.", "ru": "Авторизация отменена."},
    "staff.bottle_flow_cancelled": {
        "en": "Trip operation cancelled. You are still signed in.",
        "uz": "Reys amali bekor qilindi. Siz tizimdasiz.",  # NATIVE-READ
        "ru": "Операция с рейсом отменена. Вы остаётесь в системе.",  # NATIVE-READ
    },
    "staff.flow_timed_out": {
        "en": "This step timed out, so I closed it. Nothing was saved — start again when you are ready.",
        "uz": "Bu bosqich vaqti tugadi va yopildi. Hech narsa saqlanmadi — tayyor bo'lganingizda qaytadan boshlang.",
        "ru": "Время шага истекло, он закрыт. Ничего не сохранено — начните заново, когда будете готовы.",
    },
    "staff.login_failed": {
        "en": "Login failed: {error}",
        "uz": "Kirish muvaffaqiyatsiz: {error}",
        "ru": "Вход не выполнен: {error}",
    },
    "staff.login_success": {
        "en": "Welcome, {name}! Role: {role}",
        "uz": "Xush kelibsiz, {name}! Rol: {role}",
        "ru": "Добро пожаловать, {name}! Роль: {role}",
    },
    "staff.not_staff": {
        "en": "Your account does not have staff bot access.",
        "uz": "Hisobingizda staff botga kirish huquqi yoq.",
        "ru": "У вашей учетной записи нет доступа к боту сотрудников.",
    },
    "staff.welcome_back": {
        "en": "Welcome back, {name}!",
        "uz": "Qaytganingiz bilan, xush kelibsiz, {name}!",
        "ru": "С возвращением, {name}!",
    },
    "staff.help.text": {
        "en": "Use the menu below to manage deliveries and operator tasks.",
        "uz": "Yetkazish va operator amallarini boshqarish uchun menyudan foydalaning.",
        "ru": "Используйте меню ниже для управления доставками и задачами оператора.",
    },
    "staff.help.delivery": {
        "en": "Delivery: take orders, update statuses, and share location when needed.",
        "uz": "Kuryer: buyurtmalarni qabul qiling, holatni yangilang va kerak bolganda lokatsiyani ulashing.",
        "ru": "Курьер: принимайте заказы, обновляйте статусы и при необходимости отправляйте геолокацию.",
    },
    "staff.help.operator": {
        "en": "Operator: create clients, manage addresses, and place phone orders.",
        "uz": "Operator: mijoz yarating, manzillarni boshqaring va telefon buyurtmalarini yarating.",
        "ru": "Оператор: создавайте клиентов, управляйте адресами и оформляйте заказы по телефону.",
    },
    "staff.help.sales_agent": {
        "en": "🏪 <b>Sales agent</b>\n• My outlets — your stores, prospects and their cards\n• New outlet — register a store you found in the field\n• Request activation once the contact phone and pin are in place; an operator or admin approves it",
        "uz": "🏪 <b>Savdo agenti</b>\n• Mening savdo nuqtalarim — do'konlaringiz, nomzodlar va ularning kartalari\n• Yangi savdo nuqtasi — Yangi do'koninni ro'yxatga oling\n• Telefon va joylashuv kiritilgach faollashtirishni so'rang; operator yoki admin tasdiqlaydi",
        "ru": "🏪 <b>Торговый агент</b>\n• Мои точки — ваши магазины, кандидаты и их карточки\n• Новая точка — зарегистрируйте магазин, найденный на маршруте\n• Запросите активацию, когда указаны телефон и геометка; оператор или админ подтвердит",
    },
    "staff.profile.title": {"en": "Profile", "uz": "Profil", "ru": "Профиль"},
    "staff.profile.name": {"en": "Name", "uz": "Ism", "ru": "Имя"},
    "staff.profile.phone": {"en": "Phone", "uz": "Telefon", "ru": "Телефон"},
    "staff.profile.roles": {"en": "Roles", "uz": "Rollar", "ru": "Роли"},
    "staff.profile.language": {"en": "Language", "uz": "Til", "ru": "Язык"},
    "staff.stats.title": {"en": "My Stats", "uz": "Mening statistikam", "ru": "Моя статистика"},
    "staff.stats.total": {"en": "Total deliveries", "uz": "Jami yetkazishlar", "ru": "Всего доставок"},
    "staff.stats.completed": {"en": "Completed", "uz": "Bajarilgan", "ru": "Завершено"},
    "staff.stats.failed": {"en": "Failed", "uz": "Muvaffaqiyatsiz", "ru": "Неудачно"},
    "staff.stats.avg_time": {"en": "Average time", "uz": "Ortacha vaqt", "ru": "Среднее время"},
    "staff.stats.rating": {"en": "Rating", "uz": "Reyting", "ru": "Рейтинг"},
    "staff.stats.cash": {"en": "Cash collected", "uz": "Yigilgan naqd", "ru": "Собранные наличные"},
    "staff.stats.period.day": {"en": "Day", "uz": "Kun", "ru": "День"},
    "staff.stats.period.week": {"en": "Week", "uz": "Hafta", "ru": "Неделя"},
    "staff.stats.period.month": {"en": "Month", "uz": "Oy", "ru": "Месяц"},
    # ---------------------------------------------------------------- #
    # Backend-emitted staff Telegram notifications (B-1).               #
    # business_app composes these in the driver's preferred_language    #
    # via business_app.utils.translations.get_translation, then sends   #
    # them through NotificationService.send_staff_telegram_message.     #
    # ---------------------------------------------------------------- #
    "staff.notification.reconciliation_reminder_due": {
        "en": "🔔 Reminder: cash reconciliation for {date} is pending. Expected on-hand cash: {expected_cash} UZS.",
        "uz": "🔔 Eslatma: {date} sanasidagi naqd hisobotini topshirish kutilmoqda. Kutilayotgan naqd: {expected_cash} soʻm.",
        "ru": "🔔 Напоминание: сверка наличных за {date} ещё не сдана. Ожидаемый остаток: {expected_cash} сум.",
    },
    "staff.notification.reconciliation_reminder_overdue": {
        "en": "⚠️ Cash session warning: the session started {date} has been open too long. Expected on-hand cash: {expected_cash} UZS.",
        "uz": "⚠️ Naqd sessiya ogohlantirishi: {date} boshlangan sessiya juda uzoq ochiq turibdi. Kutilayotgan naqd: {expected_cash} soʻm.",
        "ru": "⚠️ Предупреждение по наличным: сессия от {date} открыта слишком долго. Ожидаемый остаток: {expected_cash} сум.",
    },
    "staff.notification.reconciliation_reminder_overdue_expenses_waiting": {
        "en": "⚠️ Cash session warning: the session started {date} has been open too long. Expected on-hand cash: {expected_cash} UZS. Hand in now: {hand_in_now} UZS · {waiting} UZS waiting for approval.",
        # NATIVE-READ
        "uz": "⚠️ Naqd sessiya ogohlantirishi: {date} boshlangan sessiya juda uzoq ochiq turibdi. Kutilayotgan naqd: {expected_cash} soʻm. Hozir topshiring: {hand_in_now} soʻm · {waiting} soʻm tasdiq kutmoqda.",
        # NATIVE-READ
        "ru": "⚠️ Предупреждение по наличным: сессия от {date} открыта слишком долго. Ожидаемый остаток: {expected_cash} сум. Сдать сейчас: {hand_in_now} сум · {waiting} сум ожидает утверждения.",
    },
    "staff.notification.manager_exception_summary": {
        "en": "There are {count} driver cash sessions with a mismatch or open too long, requiring review.",
        "uz": "{count} ta haydovchi naqd sessiyasida farq bor yoki ular juda uzoq ochiq turibdi, ko'rib chiqish kerak.",
        "ru": "Есть {count} сессий наличных курьеров с расхождением или открытых слишком долго, нужна проверка.",
    },
    "staff.notification.subject.driver_cash_reconciliation": {
        "en": "Driver cash reconciliation",
        "uz": "Haydovchi naqd hisoboti",
        "ru": "Сверка наличных курьера",
    },
    "staff.notification.subject.driver_cash_exceptions": {
        "en": "Driver cash exceptions",
        "uz": "Haydovchi naqd istisnolari",
        "ru": "Расхождения наличных курьеров",
    },
    "staff.notification.bottle_session_reopened": {
        "en": "🔓 Your trip #{session_id} was reopened by the office because order #{order_id} was edited after delivery.",
        "uz": "🔓 #{session_id} reysingiz admin tomonidan qayta ochildi (buyurtma #{order_id} yetkazilgandan keyin tahrirlandi).",  # NATIVE-READ
        "ru": "🔓 Ваш рейс #{session_id} был переоткрыт администратором (заказ #{order_id} изменён после доставки).",  # NATIVE-READ
    },
}

DELIVERY_TEXT_TRANSLATIONS = {
    "accept": {"en": "Accept", "uz": "Qabul qilish", "ru": "Принять"},
    "accepted_success": {"en": "Order accepted successfully.", "uz": "Buyurtma muvaffaqiyatli qabul qilindi.", "ru": "Заказ успешно принят."},
    "active_count": {"en": "{count} active deliveries", "uz": "{count} ta faol yetkazish", "ru": "{count} активных доставок"},
    "active_title": {"en": "Active Deliveries", "uz": "Faol yetkazishlar", "ru": "Активные доставки"},
    "already_taken": {"en": "This order is already taken.", "uz": "Bu buyurtma allaqachon olingan.", "ru": "Этот заказ уже принят."},
    "cash_collection": {"en": "Confirm collected cash: {amount}", "uz": "Qabul qilingan naqdni tasdiqlang: {amount}", "ru": "Подтвердите собранные наличные: {amount}"},
    "cash_recorded": {"en": "Cash recorded: {amount}", "uz": "Naqd qayd etildi: {amount}", "ru": "Наличные зафиксированы: {amount}"},
    "confirm_accept": {"en": "Do you want to accept this order?", "uz": "Bu buyurtmani qabul qilasizmi?", "ru": "Принять этот заказ?"},
    "confirm_cash": {"en": "Confirm cash {amount}", "uz": "{amount} naqdni tasdiqlash", "ru": "Подтвердить наличные {amount}"},
    "confirm_status": {"en": "Confirm status update to: {status}?", "uz": "Holatni quyidagiga ozgartirishni tasdiqlaysizmi: {status}?", "ru": "Подтвердить изменение статуса на: {status}?"},
    "current_status": {"en": "Current status", "uz": "Joriy holat", "ru": "Текущий статус"},
    "delivered_success": {"en": "Delivery marked as delivered.", "uz": "Yetkazish bajarildi deb belgilandi.", "ru": "Доставка отмечена как выполненная."},
    "edit_cash": {"en": "Edit cash amount", "uz": "Naqd summasini ozgartirish", "ru": "Изменить сумму наличных"},
    "enter_cash_amount": {"en": "Enter collected cash amount:", "uz": "Qabul qilingan naqd summasini kiriting:", "ru": "Введите сумму собранных наличных:"},
    "fail_reason_label": {"en": "Reason", "uz": "Sabab", "ru": "Причина"},
    "history_title": {"en": "Delivery History", "uz": "Yetkazish tarixi", "ru": "История доставок"},
    "invalid_amount": {"en": "Invalid amount. Please enter a valid number.", "uz": "Noto'gri summa. Iltimos, togri son kiriting.", "ru": "Некорректная сумма. Введите правильное число."},
    "items": {"en": "Items", "uz": "Mahsulotlar", "ru": "Позиции"},
    "manage": {"en": "Manage", "uz": "Boshqarish", "ru": "Управлять"},
    "mark_preparing": {"en": "Mark as Preparing", "uz": "Tayyorlanmoqda deb belgilash", "ru": "Отметить как готовится"},
    "marked_failed": {"en": "Delivery marked as failed.", "uz": "Yetkazish muvaffaqiyatsiz deb belgilandi.", "ru": "Доставка отмечена как неудачная."},
    "marked_preparing": {"en": "Order marked as preparing.", "uz": "Buyurtma tayyorlanmoqda deb belgilandi.", "ru": "Заказ отмечен как готовится."},
    "navigate": {"en": "Navigate", "uz": "Yonaltirish", "ru": "Навигация"},
    "navigate_text": {"en": "Open route in map", "uz": "Marshrutni xaritada ochish", "ru": "Открыть маршрут на карте"},
    "no_active": {"en": "No active deliveries.", "uz": "Faol yetkazishlar yoq.", "ru": "Нет активных доставок."},
    "no_address": {"en": "Address coordinates are not available.", "uz": "Manzil koordinatalari mavjud emas.", "ru": "Координаты адреса недоступны."},
    "no_history": {"en": "No delivery history yet.", "uz": "Hozircha yetkazish tarixi yoq.", "ru": "История доставок пока пуста."},
    "not_found": {"en": "Delivery not found.", "uz": "Yetkazish topilmadi.", "ru": "Доставка не найдена."},
    "open_maps": {"en": "Open Maps", "uz": "Xaritani ochish", "ru": "Открыть карты"},
    "order_not_found": {"en": "Order not found.", "uz": "Buyurtma topilmadi.", "ru": "Заказ не найден."},
    "pool_count": {"en": "{count} orders available", "uz": "{count} ta buyurtma mavjud", "ru": "Доступно заказов: {count}"},
    "pool_empty": {"en": "No available orders in the pool.", "uz": "Havzada mavjud buyurtmalar yoq.", "ru": "В списке нет доступных заказов."},
    "pool_title": {"en": "Order Pool", "uz": "Buyurtmalar havzasi", "ru": "Список заказов"},
    "select_fail_reason": {"en": "Select failure reason:", "uz": "Muvaffaqiyatsizlik sababini tanlang:", "ru": "Выберите причину неудачи:"},
    "share_location_prompt": {"en": "Please share your current location.", "uz": "Iltimos, joriy lokatsiyangizni yuboring.", "ru": "Пожалуйста, отправьте вашу текущую геолокацию."},
    "status_updated": {"en": "Status updated to: {status}", "uz": "Holat yangilandi: {status}", "ru": "Статус обновлен: {status}"},
    "view_details": {"en": "View details", "uz": "Batafsil korish", "ru": "Посмотреть детали"},
}

OPERATOR_TEXT_TRANSLATIONS = {
    "add_address": {"en": "Add Address", "uz": "Manzil qoshish", "ru": "Добавить адрес"},
    "add_more_or_done": {"en": "Add more products or finish selection.", "uz": "Yana mahsulot qoshing yoki yakunlang.", "ru": "Добавьте еще товары или завершите выбор."},
    # The possible-duplicate screen of the operator's add-address flow (manage_address.py; glyphs are in code).
    "address_duplicate_create_anyway": {"en": "Create anyway", "uz": "Baribir yaratish", "ru": "Всё равно создать"},
    "address_duplicate_prompt": {"en": "This customer already has an address close to this pin:", "uz": "Mijozning shu nuqtaga yaqin manzili bor:", "ru": "У клиента уже есть адрес рядом с этой точкой:"},
    "address_duplicate_use": {"en": "Use this address", "uz": "Shu manzilni tanlash", "ru": "Выбрать этот адрес"},
    # The tag on a saved address the delivery zone refuses, in the order's address picker (zone-refusal plan §2.2).
    "address_outside_zone_tag": {"en": "outside delivery area", "uz": "hududdan tashqarida", "ru": "вне зоны доставки"},
    "address_not_found": {"en": "That address could not be found on the map. Check the spelling or attach a pin with the button below.", "uz": "Bu manzil xaritada topilmadi. Imloni tekshiring yoki quyidagi tugma orqali joylashuvni yuboring.", "ru": "Этот адрес не найден на карте. Проверьте написание или отправьте геометку кнопкой ниже."},
    "address_saved": {"en": "Address saved successfully.", "uz": "Manzil muvaffaqiyatli saqlandi.", "ru": "Адрес успешно сохранен."},
    "addresses_title": {"en": "Client Addresses", "uz": "Mijoz manzillari", "ru": "Адреса клиента"},
    "cart": {"en": "Cart", "uz": "Savat", "ru": "Корзина"},
    "cart_empty": {"en": "Cart is empty.", "uz": "Savat bosh.", "ru": "Корзина пуста."},
    "confirm_address": {"en": "Confirm Address", "uz": "Manzilni tasdiqlash", "ru": "Подтвердить адрес"},
    "confirm_create_user": {"en": "Confirm Client Creation", "uz": "Mijoz yaratishni tasdiqlang", "ru": "Подтвердите создание клиента"},
    "confirm_order": {"en": "Confirm Order", "uz": "Buyurtmani tasdiqlash", "ru": "Подтвердить заказ"},
    "confirm_order_prompt": {"en": "Confirm order creation?", "uz": "Buyurtma yaratishni tasdiqlaysizmi?", "ru": "Подтвердить создание заказа?"},
    "create_order_for": {"en": "Create Order for Client", "uz": "Mijoz uchun buyurtma yaratish", "ru": "Создать заказ для клиента"},
    "create_user": {"en": "Create Client", "uz": "Mijoz yaratish", "ru": "Создать клиента"},
    "done_selecting": {"en": "Done selecting", "uz": "Tanlash yakunlandi", "ru": "Выбор завершен"},
    "enter_address_label": {"en": "Enter address label (e.g., Home, Office):", "uz": "Manzil nomini kiriting (masalan, Uy, Ofis):", "ru": "Введите название адреса (например, Дом, Офис):"},
    "enter_delivery_notes": {"en": "Enter delivery notes or type '-' to skip:", "uz": "Yetkazish izohini kiriting yoki '-' deb yozib otkazing:", "ru": "Введите примечание к доставке или '-' для пропуска:"},
    "enter_district": {"en": "Enter district or type '-' to skip:", "uz": "Tuman nomini kiriting yoki '-' deb yozib otkazing:", "ru": "Введите район или '-' для пропуска:"},
    "enter_first_name": {"en": "Enter first name:", "uz": "Ismni kiriting:", "ru": "Введите имя:"},
    "enter_full_address": {"en": "Enter full address, or attach a pin with the button below:", "uz": "Tolik manzilni kiriting yoki quyidagi tugma orqali joylashuvni yuboring:", "ru": "Введите полный адрес или отправьте геометку кнопкой ниже:"},
    "enter_last_name": {"en": "Enter last name or '-' to skip:", "uz": "Familiyani kiriting yoki '-' deb yozib otkazing:", "ru": "Введите фамилию или '-' для пропуска:"},
    "enter_notes": {"en": "Enter order notes or skip:", "uz": "Buyurtma izohini kiriting yoki otkazing:", "ru": "Введите примечание к заказу или пропустите:"},
    "enter_phone": {"en": "Enter phone number:", "uz": "Telefon raqamini kiriting:", "ru": "Введите телефон:"},
    "invalid_address": {"en": "Address is too short.", "uz": "Manzil juda qisqa.", "ru": "Адрес слишком короткий."},
    "invalid_label": {"en": "Invalid label. Try again.", "uz": "Noto'gri nom. Qayta urinib koring.", "ru": "Некорректная метка. Повторите."},
    "invalid_name": {"en": "Invalid name format.", "uz": "Ism formati noto'gri.", "ru": "Некорректный формат имени."},
    "invalid_phone": {"en": "Invalid phone number format.", "uz": "Telefon raqami formati noto'gri.", "ru": "Некорректный формат телефона."},
    "location_needs_address": {"en": "Pin saved, but the address could not be read from it. Type the full address now.", "uz": "Joylashuv saqlandi, lekin manzil aniqlanmadi. Endi tolik manzilni kiriting.", "ru": "Геометка сохранена, но адрес по ней не определен. Введите полный адрес."},
    "location_received": {"en": "Pin received: {address}", "uz": "Joylashuv qabul qilindi: {address}", "ru": "Геометка получена: {address}"},
    "manage_addresses": {"en": "Manage Addresses", "uz": "Manzillarni boshqarish", "ru": "Управлять адресами"},
    "no_addresses": {"en": "No addresses found for this client.", "uz": "Bu mijoz uchun manzillar topilmadi.", "ru": "У этого клиента нет адресов."},
    "no_items_selected": {"en": "No items selected yet.", "uz": "Hali mahsulot tanlanmagan.", "ru": "Товары еще не выбраны."},
    "no_products": {"en": "No products available.", "uz": "Mahsulotlar mavjud emas.", "ru": "Товары недоступны."},
    "no_recent_orders": {"en": "No recent orders yet.", "uz": "Hozircha songgi buyurtmalar yoq.", "ru": "Пока нет последних заказов."},
    "no_results": {"en": "No clients found for '{query}'.", "uz": "'{query}' boyicha mijoz topilmadi.", "ru": "По запросу '{query}' клиенты не найдены."},
    "order_created": {"en": "Order #{order_number} created successfully.", "uz": "#{order_number} buyurtma muvaffaqiyatli yaratildi.", "ru": "Заказ #{order_number} успешно создан."},
    "order_enter_phone": {"en": "Enter client phone number to create order:", "uz": "Buyurtma yaratish uchun mijoz telefonini kiriting:", "ru": "Введите телефон клиента для создания заказа:"},
    "outside_delivery_area": {"en": "That address is outside our delivery area. Enter an address inside Tashkent or attach a pin.", "uz": "Bu manzil yetkazib berish hududimizdan tashqarida. Toshkent ichidagi manzilni kiriting yoki joylashuvni yuboring.", "ru": "Этот адрес вне зоны доставки. Введите адрес в пределах Ташкента или отправьте геометку."},
    "recent_orders_title": {"en": "Recent Operator Orders", "uz": "Operatorning songgi buyurtmalari", "ru": "Последние заказы оператора"},
    "search_again": {"en": "Search again", "uz": "Yana qidirish", "ru": "Искать снова"},
    "search_prompt": {"en": "Enter phone or name to search client:", "uz": "Mijozni qidirish uchun telefon yoki ism kiriting:", "ru": "Введите телефон или имя для поиска клиента:"},
    "search_results": {"en": "Found clients: {count}", "uz": "Topilgan mijozlar: {count}", "ru": "Найдено клиентов: {count}"},
    "search_too_short": {"en": "Search query is too short.", "uz": "Qidiruv sorovi juda qisqa.", "ru": "Слишком короткий поисковый запрос."},
    "select_address": {"en": "Select delivery address:", "uz": "Yetkazish manzilini tanlang:", "ru": "Выберите адрес доставки:"},
    "select_client_language": {"en": "Select client language:", "uz": "Mijoz tilini tanlang:", "ru": "Выберите язык клиента:"},
    "select_payment": {"en": "Select payment method:", "uz": "Tolov usulini tanlang:", "ru": "Выберите способ оплаты:"},
    "select_products": {"en": "Select products:", "uz": "Mahsulotlarni tanlang:", "ru": "Выберите товары:"},
    "select_quantity": {"en": "Select quantity:", "uz": "Miqdorni tanlang:", "ru": "Выберите количество:"},
    "share_location": {"en": "Send Location", "uz": "Joylashuvni yuborish", "ru": "Отправить геолокацию"},
    "skip_notes": {"en": "Skip notes", "uz": "Izohsiz davom etish", "ru": "Пропустить примечание"},
    "subtotal": {"en": "Subtotal", "uz": "Oraliq jami", "ru": "Промежуточный итог"},
    "user_already_exists": {"en": "A client with this phone already exists.", "uz": "Bu telefon bilan mijoz allaqachon mavjud.", "ru": "Клиент с таким телефоном уже существует."},
    "user_created": {"en": "Client created successfully.", "uz": "Mijoz muvaffaqiyatli yaratildi.", "ru": "Клиент успешно создан."},
    "user_exists": {"en": "Client already exists.", "uz": "Mijoz allaqachon mavjud.", "ru": "Клиент уже существует."},
}

# Suffix-keyed, seeded under the `staff.sales.` prefix (see
# `_add_curated_keys` / `_auto_family_translation`). The explicit
# `staff.sales.notify.*` rows live in STAFF_TRANSLATIONS and keep winning,
# because `_curated_value` consults that map before the families.
SALES_TEXT_TRANSLATIONS = {
    "error.duplicate": {"en": "A similar outlet or customer already exists nearby.", "uz": "Yaqin atrofda shunga o'xshash savdo nuqtasi yoki mijoz allaqachon bor.", "ru": "Похожая торговая точка или клиент уже есть поблизости."},
    "error.pin_required": {"en": "A location pin is required.", "uz": "Joylashuv belgisi kerak.", "ru": "Нужна геометка."},
    "error.phone_required": {"en": "A contact phone is required.", "uz": "Aloqa telefoni kerak.", "ru": "Нужен контактный телефон."},
    # D31: a number at either phone step (the walk-in, the card's 📞) that is not an Uzbek
    # mobile, and SALES_CONTACT_PHONE_INVALID. Says which number is wanted: a 71 … office line is
    # a valid number, so the operator flows' "Invalid phone number format." left nothing to act on.
    "error.mobile_required": {"en": "That is not an Uzbek mobile number. Send a mobile number, e.g. 90 123 45 67 — office landlines (71 …) are not accepted.", "uz": "Bu O'zbekiston mobil raqami emas. Mobil raqam yuboring, masalan 90 123 45 67 — ofisning shahar raqamlari (71 …) qabul qilinmaydi.", "ru": "Это не мобильный номер Узбекистана. Отправьте мобильный номер, напр. 90 123 45 67 — городские номера (71 …) не принимаются."},
    "error.stage_invalid": {"en": "This action is not possible at the outlet's current stage.", "uz": "Bu amal savdo nuqtasining hozirgi bosqichida mumkin emas.", "ru": "Действие невозможно на текущем этапе точки."},
    "error.approval_failed": {"en": "Activation failed at one step. Try again or ask an admin.", "uz": "Faollashtirish bir bosqichda to'xtadi. Qayta urinib ko'ring yoki adminga murojaat qiling.", "ru": "Активация прервалась на одном из шагов. Повторите или обратитесь к администратору."},
    "error.phone_taken": {"en": "This phone already belongs to another customer.", "uz": "Bu telefon boshqa mijozga tegishli.", "ru": "Этот телефон уже принадлежит другому клиенту."},
    "error.attach_no_account": {"en": "No existing customer account matches this outlet's contact phone.", "uz": "Bu nuqtaning aloqa telefoni bo'yicha mavjud mijoz hisobi topilmadi.", "ru": "По контактному телефону точки не найден существующий аккаунт клиента."},
    # SALES_OUTLET_SELF_APPROVAL (compensation spec §4.12, §7.4): Approve or Attach tapped by
    # the operator who registered the outlet as an agent. Only a stale card can send it: the
    # queue draws neither door for them.
    "error.approval_self": {"en": "You added this outlet yourself, so another operator has to approve it.", "uz": "Bu savdo nuqtasini o'zingiz qo'shgansiz, uni boshqa operator tasdiqlashi kerak.", "ru": "Эту точку добавили вы сами, поэтому её должен одобрить другой оператор."},
    "error.district_invalid": {"en": "Unknown district.", "uz": "Noma'lum tuman.", "ru": "Неизвестный район."},
    "hub.title": {"en": "My outlets", "uz": "Mening savdo nuqtalarim", "ru": "Мои точки"},
    # Names the due list first, because that row is the agent's day (L95: the
    # hint used to describe Prospects only, under a keyboard whose first and
    # primary button is the due list).
    "hub.hint": {"en": "Start with the due list — that is today's work. Prospects are outlets not yet activated. Tap any outlet to open its card.", "uz": "Bugungi va kechikkan ro'yxatidan boshlang — bu bugungi ish. Nomzodlar — hali faollashtirilmagan nuqtalar. Kartani ochish uchun istalgan nuqtani bosing.", "ru": "Начните со списка «На сегодня и просроченные» — это и есть работа на день. Кандидаты — ещё не активированные точки. Нажмите на любую точку, чтобы открыть карточку."},
    "hub.prospects": {"en": "Prospects", "uz": "Nomzodlar", "ru": "Кандидаты"},
    "hub.all": {"en": "All outlets", "uz": "Barcha nuqtalar", "ru": "Все точки"},
    "hub.nearby": {"en": "Nearby", "uz": "Yaqin atrofda", "ru": "Рядом"},
    "list.title_prospects": {"en": "Prospects", "uz": "Nomzodlar", "ru": "Кандидаты"},
    "list.title_all": {"en": "All my outlets", "uz": "Barcha savdo nuqtalarim", "ru": "Все мои точки"},
    "list.empty": {"en": "Nothing here yet.", "uz": "Hozircha hech narsa yo'q.", "ru": "Пока пусто."},
    "list.next": {"en": "Next", "uz": "Keyingi", "ru": "Далее"},
    "list.prev": {"en": "Back", "uz": "Oldingi", "ru": "Назад"},
    "card.stage": {"en": "Stage", "uz": "Bosqich", "ru": "Этап"},
    "card.class": {"en": "Class", "uz": "Toifa", "ru": "Класс"},
    "card.contact": {"en": "Contact", "uz": "Aloqa", "ru": "Контакт"},
    "card.address": {"en": "Address", "uz": "Manzil", "ru": "Адрес"},
    "card.receivable": {"en": "Owes", "uz": "Qarzdorlik", "ru": "Долг"},
    "card.bottles": {"en": "Bottles at outlet", "uz": "Nuqtadagi idishlar", "ru": "Бутылей на точке"},
    # D25: the two labels that name the SCOPE of the figure beside them, drawn
    # only when the account owns more than one outlet, plus the account line
    # itself. The glyphs live in `format_outlet_card` with every other card
    # glyph -- a row that carried one too would double it on the agent's screen.
    "card.account": {"en": "{account} · {count} branches", "uz": "{account} · {count} ta filial", "ru": "{account} · филиалов: {count}"},
    "card.receivable_account": {"en": "Owes (account)", "uz": "Qarzdorlik (hisob bo'yicha)", "ru": "Долг (по аккаунту)"},
    "card.bottles_branch": {"en": "Bottles at this branch", "uz": "Shu filialdagi idishlar", "ru": "Бутылей в этом филиале"},
    "card.notes": {"en": "Notes", "uz": "Izohlar", "ru": "Заметки"},
    "card.last_orders": {"en": "Last orders", "uz": "So'nggi buyurtmalar", "ru": "Последние заказы"},
    "card.request_activation": {"en": "Request activation", "uz": "Faollashtirishni so'rash", "ru": "Запросить активацию"},
    "card.navigate": {"en": "Navigate", "uz": "Yo'l ko'rsatish", "ru": "Маршрут"},
    "card.back_to_hub": {"en": "My outlets", "uz": "Mening nuqtalarim", "ru": "Мои точки"},
    "card.activation_requested": {"en": "Activation requested. An operator or admin will review it.", "uz": "Faollashtirish so'raldi. Operator yoki admin ko'rib chiqadi.", "ru": "Активация запрошена. Оператор или админ рассмотрит заявку."},
    # D31: the card's 📞 button and the one-question screen behind it. Bare
    # words: `SalesKeyboards.outlet_card` draws the 📞 and `SetPhoneHandler` the
    # ✅, so a glyph seeded here would show twice.
    "card.add_phone": {"en": "Add phone", "uz": "Telefon qo'shish", "ru": "Добавить телефон"},
    "card.change_phone": {"en": "Change phone", "uz": "Telefonni o'zgartirish", "ru": "Изменить телефон"},
    "phone.enter": {"en": "Send the contact's mobile number, e.g. 90 123 45 67:", "uz": "Aloqa uchun mobil raqamni yuboring, masalan 90 123 45 67:", "ru": "Отправьте мобильный номер контакта, напр. 90 123 45 67:"},
    "phone.saved": {"en": "Phone saved.", "uz": "Telefon saqlandi.", "ru": "Телефон сохранён."},
    # The prompt's ❌ tapped once the screen has ended: after a save, the timeout or a restart.
    # True in all three, where "Nothing was saved" is false under "✅ Phone saved.".
    "phone.closed": {"en": "This screen is closed. Open the outlet card again if you need it.", "uz": "Bu oyna yopilgan. Kerak bo'lsa, nuqta kartasini qayta oching.", "ru": "Этот экран закрыт. При необходимости откройте карточку точки снова."},
    # Stages and types mirror `business_app/models/sales.py` — see the loops in
    # `_add_dynamic_keys`, which is what puts these in front of /health.
    "stage.prospect": {"en": "Prospect", "uz": "Nomzod", "ru": "Кандидат"},
    "stage.trial": {"en": "Trial", "uz": "Sinov", "ru": "Пробный"},
    "stage.activation_requested": {"en": "Awaiting activation", "uz": "Faollashtirish kutilmoqda", "ru": "Ожидает активации"},
    "stage.active": {"en": "Active", "uz": "Faol", "ru": "Активна"},
    "stage.at_risk": {"en": "At risk", "uz": "Xavf ostida", "ru": "Под риском"},
    "stage.dormant": {"en": "Dormant", "uz": "Uxlab yotgan", "ru": "Спящая"},
    "stage.lost": {"en": "Lost", "uz": "Yo'qotilgan", "ru": "Потеряна"},
    "type.grocery_store": {"en": "Grocery store", "uz": "Oziq-ovqat do'koni", "ru": "Продуктовый магазин"},
    "type.workplace": {"en": "Workplace", "uz": "Ish joyi", "ru": "Офис"},
    "type.individual": {"en": "Individual", "uz": "Jismoniy shaxs", "ru": "Частное лицо"},
    # Field onboarding ("New outlet"), step by step.
    "new.choose_type": {"en": "What kind of outlet is this?", "uz": "Bu qanday savdo nuqtasi?", "ru": "Какой это тип точки?"},
    "new.enter_name": {"en": "Enter the outlet name (as on the sign):", "uz": "Savdo nuqtasi nomini kiriting (peshlavhadagidek):", "ru": "Введите название точки (как на вывеске):"},
    "new.enter_contact_name": {"en": "Contact person's name (or skip):", "uz": "Aloqa uchun shaxs ismi (yoki o'tkazib yuboring):", "ru": "Имя контактного лица (или пропустите):"},
    "new.enter_contact_phone": {"en": "Contact's mobile phone, e.g. 90 123 45 67 (required — the customer account will be opened on this number):", "uz": "Aloqa uchun mobil telefon, masalan 90 123 45 67 (majburiy — mijoz hisobi shu raqamga ochiladi):", "ru": "Мобильный телефон контакта, напр. 90 123 45 67 (обязательно — на этот номер будет открыт аккаунт клиента):"},
    "new.share_pin": {"en": "Share the outlet location: tap the button while standing at the door, or type the address.", "uz": "Savdo nuqtasi joylashuvini yuboring: eshik oldida turib tugmani bosing yoki manzilni yozing.", "ru": "Отправьте геолокацию точки: нажмите кнопку у входа или введите адрес."},
    "new.share_pin_button": {"en": "📍 Share outlet location", "uz": "📍 Nuqta joylashuvini yuborish", "ru": "📍 Отправить геолокацию точки"},
    "new.pin_received": {"en": "Location saved: {address}", "uz": "Joylashuv saqlandi: {address}", "ru": "Геолокация сохранена: {address}"},
    "new.choose_class": {"en": "Estimated class (A = high volume, C = low) — or skip:", "uz": "Taxminiy toifa (A = yuqori hajm, C = past) — yoki o'tkazing:", "ru": "Предполагаемый класс (A — большой объём, C — малый) — или пропустите:"},
    "new.enter_notes": {"en": "Notes for the next visit (or skip):", "uz": "Keyingi tashrif uchun izohlar (yoki o'tkazing):", "ru": "Заметки для следующего визита (или пропустите):"},
    "new.skip": {"en": "Skip", "uz": "O'tkazib yuborish", "ru": "Пропустить"},
    "new.summary_title": {"en": "New outlet", "uz": "Yangi savdo nuqtasi", "ru": "Новая точка"},
    "new.confirm_hint": {"en": "Save this outlet?", "uz": "Bu nuqtani saqlaymizmi?", "ru": "Сохранить точку?"},
    "new.duplicates_title": {"en": "Similar records found nearby", "uz": "Yaqin atrofda o'xshash yozuvlar topildi", "ru": "Поблизости найдены похожие записи"},
    "new.link_existing": {"en": "Link", "uz": "Bog'lash", "ru": "Привязать"},
    "new.open_existing": {"en": "Open", "uz": "Ochish", "ru": "Открыть"},
    "new.create_anyway": {"en": "Create anyway", "uz": "Baribir yaratish", "ru": "Всё равно создать"},
    "new.created": {"en": "Outlet saved", "uz": "Savdo nuqtasi saqlandi", "ru": "Точка сохранена"},
    # D25 rule 4. Not in the `new.` family: this row belongs to the duplicate
    # screen's vocabulary about ACCOUNTS, not to a step of the walk-in. The 🏢
    # glyph is drawn by `duplicate_choice`, beside the 🔗 and 📍 of the other
    # two row shapes.
    "new_outlet.sibling": {"en": "Branch of {account}", "uz": "{account} filiali", "ru": "Филиал: {account}"},
    # The operator's approval queue. `approvals.reason.*` is also a dynamic
    # family — `SalesKeyboards.approval_actions` builds the key from
    # `REJECT_REASONS`, and the twin loop in
    # `staff_bot/i18n.py::_add_dynamic_family_keys` is what puts it in front of
    # /health. A fifth reason needs a row here as well as an entry there.
    "approvals.button": {"en": "Activation requests", "uz": "Faollashtirish so'rovlari", "ru": "Заявки на активацию"},
    "approvals.title": {"en": "Outlets awaiting activation", "uz": "Faollashtirishni kutayotgan nuqtalar", "ru": "Точки, ожидающие активации"},
    "approvals.empty": {"en": "No requests right now.", "uz": "Hozircha so'rovlar yo'q.", "ru": "Заявок пока нет."},
    "approvals.approve": {"en": "Approve", "uz": "Tasdiqlash", "ru": "Одобрить"},
    "approvals.reject": {"en": "Reject", "uz": "Rad etish", "ru": "Отклонить"},
    "approvals.approved": {"en": "Outlet activated. The agent has been notified.", "uz": "Nuqta faollashtirildi. Agentga xabar berildi.", "ru": "Точка активирована. Агент уведомлён."},
    "approvals.rejected": {"en": "Request rejected. The agent has been notified.", "uz": "So'rov rad etildi. Agentga xabar berildi.", "ru": "Заявка отклонена. Агент уведомлён."},
    "approvals.reason.duplicate": {"en": "Duplicate", "uz": "Takroriy", "ru": "Дубликат"},
    "approvals.reason.incomplete": {"en": "Incomplete", "uz": "To'liq emas", "ru": "Неполные данные"},
    "approvals.reason.not_customer": {"en": "Not a customer", "uz": "Mijoz emas", "ru": "Не клиент"},
    "approvals.reason.other": {"en": "Other", "uz": "Boshqa", "ru": "Другое"},
    "approvals.back": {"en": "Back to requests", "uz": "So'rovlarga qaytish", "ru": "К заявкам"},
    # D25 rule 3. `approvals.attached` carries no placeholder on purpose: the
    # approve route answers with a plain `serialize_outlet`, which publishes no
    # account name, and a sentence that named the account would have to be fed
    # from a second fetch the operator does not need.
    "approvals.candidate": {"en": "Phone belongs to {account} (outlets: {count})", "uz": "Telefon {account} hisobiga tegishli ({count} ta nuqta)", "ru": "Телефон принадлежит аккаунту {account} (точек: {count})"},
    "approvals.attach": {"en": "Attach to existing account", "uz": "Mavjud hisobga biriktirish", "ru": "Привязать к существующему аккаунту"},
    "approvals.attached": {"en": "Outlet attached to the existing account as a branch. The agent has been notified.", "uz": "Nuqta mavjud hisobga filial sifatida biriktirildi. Agentga xabar berildi.", "ru": "Точка привязана к существующему аккаунту как филиал. Агент уведомлён."},
    # The queue card's line when the row's `can_approve` is false (compensation spec §7.4).
    "approvals.own_outlet": {"en": "You added this outlet, so another operator approves it.", "uz": "Bu nuqtani siz qo'shgansiz, uni boshqa operator tasdiqlaydi.", "ru": "Эту точку добавили вы, её одобрит другой оператор."},
    # ---- phase 2a: the due list, the card's visit lines and the visit loop ----
    # Only `card.overdue`, `list.overdue_suffix`, `visit.checkin_ok`,
    # `visit.checkin_far`, `visit.order_created` and `visit.closed`
    # interpolate (plan ruling 19); every other row here is a bare LABEL and
    # the handler composes the product name, the count and the quantity around
    # it -- e.g. the shelf line reads "• Pure Water 19L — On shelf: 3", built
    # by `VisitHandler`, not by a template. That is deliberate: the bot's
    # renderer drops a kwarg a template has no field for WITHOUT raising, so a
    # placeholder added on one side and not the other is a silently blank
    # screen. A `{placeholder}` present in one language only is a KeyError on
    # that agent's phone alone, which is why
    # `tests/unit/test_staff_translation_catalog_complete.py` compares the
    # sets across all three.
    "hub.due": {"en": "Due today & overdue", "uz": "Bugungi va kechikkan", "ru": "На сегодня и просроченные"},
    "list.title_due": {"en": "Due today & overdue", "uz": "Bugungi va kechikkan", "ru": "На сегодня и просроченные"},
    "list.overdue_suffix": {"en": "+{days}d", "uz": "+{days} kun", "ru": "+{days} дн."},
    "card.next_due": {"en": "Next visit due", "uz": "Keyingi tashrif", "ru": "Следующий визит"},
    "card.overdue": {"en": "overdue by {days} d", "uz": "{days} kun kechikdi", "ru": "просрочено на {days} дн."},
    "card.rate": {"en": "Consumption", "uz": "Sarfi", "ru": "Расход"},
    "card.suggested": {"en": "Suggested order", "uz": "Tavsiya etilgan buyurtma", "ru": "Рекомендуемый заказ"},
    "card.last_visit": {"en": "Last visit", "uz": "So'nggi tashrif", "ru": "Последний визит"},
    "card.start_visit": {"en": "Start visit", "uz": "Tashrifni boshlash", "ru": "Начать визит"},
    "card.resume_visit": {"en": "Resume visit", "uz": "Tashrifni davom ettirish", "ru": "Продолжить визит"},
    "visit.started": {"en": "Visit started.", "uz": "Tashrif boshlandi.", "ru": "Визит начат."},
    "visit.resume_or_abandon": {"en": "You already have an open visit. Resume it or abandon it.", "uz": "Sizda ochiq tashrif bor. Uni davom ettiring yoki bekor qiling.", "ru": "У вас уже есть открытый визит. Продолжите или отмените его."},
    "visit.checkin_prompt": {"en": "Share your location at the outlet's door, or skip.", "uz": "Savdo nuqtasi eshigi oldida joylashuvingizni yuboring yoki o'tkazib yuboring.", "ru": "Отправьте геолокацию у входа в точку или пропустите."},
    "visit.checkin_button": {"en": "📍 I'm at the outlet", "uz": "📍 Men nuqtadaman", "ru": "📍 Я на точке"},
    "visit.checkin_skip": {"en": "Skip check-in", "uz": "Belgilashni o'tkazish", "ru": "Пропустить отметку"},
    # No leading glyph on these two: `VisitHandler.receive_checkin` prefixes
    # its own `mark` (`✅` / `⚠️`, chosen from `in_radius`), so a glyph seeded
    # here as well would double it on the agent's screen.
    "visit.checkin_ok": {"en": "At the outlet ({distance} m)", "uz": "Nuqtada ({distance} m)", "ru": "На точке ({distance} м)"},
    "visit.checkin_far": {"en": "{distance} m from the pin — recorded", "uz": "Belgidan {distance} m uzoqda — qayd etildi", "ru": "{distance} м от метки — записано"},
    "visit.checkin_skipped": {"en": "Check-in skipped.", "uz": "Belgilash o'tkazib yuborildi.", "ru": "Отметка пропущена."},
    # Owner rule Q9 (controller ruling T2-R3): the backend answered `in_radius` null for a pin
    # the agent DID send, because the outlet itself has no pin, so the visit is recorded but
    # not counted as verified. Words only: the renderer adds the warning glyph (§8.5).
    # uz/ru: pending a native-speaker check.
    "visit.checkin_no_location": {"en": "Your location was recorded, but this outlet has no map pin, so the distance could not be measured and this visit will not count as verified.", "uz": "Joylashuvingiz qayd etildi, lekin bu savdo nuqtasining xaritada belgisi yo'q, shuning uchun masofa o'lchanmadi va bu tashrif tasdiqlangan hisoblanmaydi.", "ru": "Ваша геопозиция записана, но у этой точки нет метки на карте, поэтому расстояние не измерено и этот визит не будет засчитан как подтверждённый."},
    "visit.stock_title": {"en": "Stock check", "uz": "Qoldiqni tekshirish", "ru": "Проверка остатков"},
    "visit.stock_hint": {"en": "Tap a product and set what is on the shelf.", "uz": "Mahsulotni bosing va javondagi miqdorni belgilang.", "ru": "Нажмите на товар и укажите остаток на полке."},
    "visit.stock_row": {"en": "On shelf", "uz": "Javonda", "ru": "На полке"},
    # The shelf screen's two dead ends (review #01/#49/#23). An empty
    # catalogue is the state of every install until an admin ticks
    # `products.in_sales_stock_check`, and it is not an error: the visit
    # continues to the order step with an empty count. A FAILED fetch is not
    # the same thing and gets the API error plus a retry, never the empty POST.
    "visit.stock_no_products": {"en": "No products are set for the stock check. Continue to the order.", "uz": "Qoldiq tekshiruvi uchun mahsulot belgilanmagan. Buyurtmaga o'ting.", "ru": "Для проверки остатков не выбрано ни одного товара. Перейдите к заказу."},
    "visit.stock_retry": {"en": "Try again", "uz": "Qayta urinish", "ru": "Повторить"},
    "visit.stock_qty_prompt": {"en": "How many are on the shelf?", "uz": "Javonda nechta bor?", "ru": "Сколько на полке?"},
    "visit.stock_empties_prompt": {"en": "How many empties are waiting?", "uz": "Nechta bo'sh idish tayyor?", "ru": "Сколько пустой тары готово?"},
    "visit.sold_out": {"en": "Sold out", "uz": "Tugagan", "ru": "Закончился"},
    "visit.low": {"en": "Running low", "uz": "Kam qoldi", "ru": "Заканчивается"},
    "visit.stock_done": {"en": "Done", "uz": "Tayyor", "ru": "Готово"},
    "visit.stock_back": {"en": "Back to products", "uz": "Mahsulotlarga qaytish", "ru": "К товарам"},
    "visit.order_title": {"en": "Order", "uz": "Buyurtma", "ru": "Заказ"},
    "visit.order_suggested_line": {"en": "Suggested", "uz": "Tavsiya", "ru": "Рекомендуем"},
    "visit.order_last_line": {"en": "Last order", "uz": "So'nggi buyurtma", "ru": "Прошлый заказ"},
    "visit.order_none_line": {"en": "No suggestion — the shelf is full.", "uz": "Tavsiya yo'q — javon to'la.", "ru": "Рекомендации нет — полка полная."},
    "visit.order_suggested": {"en": "Order suggested", "uz": "Tavsiyani buyurtma qilish", "ru": "Заказать рекомендуемое"},
    "visit.order_edit": {"en": "Edit quantities", "uz": "Miqdorlarni o'zgartirish", "ru": "Изменить количество"},
    "visit.order_last": {"en": "Same as last order", "uz": "So'nggi buyurtmadek", "ru": "Как в прошлый раз"},
    "visit.no_order": {"en": "No order", "uz": "Buyurtmasiz", "ru": "Без заказа"},
    "visit.no_order_reason_prompt": {"en": "Why is there no order?", "uz": "Nega buyurtma yo'q?", "ru": "Почему нет заказа?"},
    "visit.order_edit_title": {"en": "Tap a line to change its quantity.", "uz": "Miqdorni o'zgartirish uchun qatorni bosing.", "ru": "Нажмите на строку, чтобы изменить количество."},
    "visit.order_done": {"en": "Continue", "uz": "Davom etish", "ru": "Продолжить"},
    # Composed onto the basket line by `open_order_line` when the product
    # carries a real floor: "• Pure Water 19L × 20 · min 2". A BARE label
    # (ruling 19) -- the number is the backend's published
    # `min_order_quantity`, printed beside it, never interpolated into it.
    "visit.order_min": {"en": "min", "uz": "kamida", "ru": "мин."},
    "visit.payment_prompt": {"en": "How will the outlet pay?", "uz": "Savdo nuqtasi qanday to'laydi?", "ru": "Как точка будет платить?"},
    # The rails screen's dead end (L105). Deliberately NOT
    # `error.outlet_not_active`: an outlet can be fully active and still be
    # offered no rail -- its COD headroom is used up, or its business account
    # is not billable -- and "activate it first" then sends the agent to an
    # operator with the wrong question. The basket is untouched and the screen
    # does not move (controller ruling 24), so this says what is blocked, not
    # what to redo.
    "visit.no_rails": {"en": "This outlet has no usable payment method right now. Ask an operator to check its account.", "uz": "Bu nuqtada hozir ishlatib bo'ladigan to'lov usuli yo'q. Hisobni tekshirishni operatordan so'rang.", "ru": "У этой точки сейчас нет доступного способа оплаты. Попросите оператора проверить её счёт."},
    "visit.day_prompt": {"en": "When should we deliver?", "uz": "Qachon yetkazamiz?", "ru": "Когда доставить?"},
    "visit.day_tomorrow": {"en": "Tomorrow", "uz": "Ertaga", "ru": "Завтра"},
    "visit.day_today": {"en": "Today", "uz": "Bugun", "ru": "Сегодня"},
    "visit.day_pick": {"en": "Pick a date", "uz": "Sanani tanlash", "ru": "Выбрать дату"},
    "visit.day_pick_prompt": {"en": "Send the delivery date as YYYY-MM-DD.", "uz": "Yetkazish sanasini YYYY-MM-DD ko'rinishida yuboring.", "ru": "Отправьте дату доставки в формате ГГГГ-ММ-ДД."},
    "visit.day_invalid": {"en": "That date is not usable. Send it as YYYY-MM-DD.", "uz": "Bu sana yaramaydi. YYYY-MM-DD ko'rinishida yuboring.", "ru": "Такая дата не подходит. Отправьте в формате ГГГГ-ММ-ДД."},
    # L106: the 🕘 line of the order receipt and the confirm card. The glyph is
    # the HANDLER's -- seeding one here would double it, the same trap
    # `visit.checkin_ok` documents -- and both ends interpolate so the window
    # can be written in either order per language.
    "visit.window_line": {"en": "Delivery window {start}–{end}", "uz": "Yetkazish oralig'i {start}–{end}", "ru": "Окно доставки {start}–{end}"},
    "visit.notes_prompt": {"en": "Notes for the driver (or skip):", "uz": "Haydovchi uchun izoh (yoki o'tkazing):", "ru": "Заметка для водителя (или пропустите):"},
    "visit.confirm_title": {"en": "Check the order before sending it.", "uz": "Yuborishdan oldin buyurtmani tekshiring.", "ru": "Проверьте заказ перед отправкой."},
    "visit.confirm": {"en": "Place order", "uz": "Buyurtma berish", "ru": "Оформить заказ"},
    "visit.back": {"en": "Back", "uz": "Orqaga", "ru": "Назад"},
    "visit.order_created": {"en": "Order {order_number} created.", "uz": "{order_number} buyurtmasi yaratildi.", "ru": "Заказ {order_number} создан."},
    "visit.order_pending_confirmation": {"en": "Waiting for the store to confirm it in their bot.", "uz": "Do'kon o'z botida tasdiqlashini kutmoqdamiz.", "ru": "Ждём подтверждения от магазина в его боте."},
    "visit.order_confirmed": {"en": "Confirmed — it is in the delivery queue.", "uz": "Tasdiqlandi — yetkazish navbatida.", "ru": "Подтверждён — в очереди на доставку."},
    "visit.order_auto_confirmed": {"en": "Confirmed automatically — it is in the delivery queue.", "uz": "Avtomatik tasdiqlandi — yetkazish navbatida.", "ru": "Подтверждён автоматически — в очереди на доставку."},
    # The same-day hold's receipt line (compensation spec §7.6, C14). It promises a message
    # only for a manager's decision: a cancellation by any other path sends none.
    "visit.order_awaiting_staff_approval": {"en": "This outlet already has an order from today, so a manager has to approve this one before it goes to delivery. You will get a message when a manager approves or rejects it.", "uz": "Bu savdo nuqtasida bugun allaqachon buyurtma bor, shuning uchun bu buyurtma yetkazishga ketishidan oldin uni menejer tasdiqlashi kerak. Menejer uni tasdiqlasa yoki rad etsa, sizga xabar keladi.", "ru": "У этой точки уже есть заказ за сегодня, поэтому этот заказ должен одобрить менеджер, прежде чем он уйдёт в доставку. Когда менеджер одобрит или отклонит его, вам придёт сообщение."},
    "visit.close_outcome_prompt": {"en": "How did the visit end?", "uz": "Tashrif qanday yakunlandi?", "ru": "Чем закончился визит?"},
    "visit.close_notes_prompt": {"en": "Notes for the next visit (or skip):", "uz": "Keyingi tashrif uchun izoh (yoki o'tkazing):", "ru": "Заметка для следующего визита (или пропустите):"},
    "visit.next_visit_prompt": {"en": "When is the next visit?", "uz": "Keyingi tashrif qachon?", "ru": "Когда следующий визит?"},
    "visit.closed": {"en": "Visit closed. Next visit: {next_due}", "uz": "Tashrif yakunlandi. Keyingi tashrif: {next_due}", "ru": "Визит завершён. Следующий визит: {next_due}"},
    # Plan ruling 30: a `POST /visits/<id>/order` that never came back. POSTs
    # are not auto-retried, so the bot cannot know whether the store was just
    # billed -- and saying "failed" would be a guess in the direction that
    # produces a duplicate order. The only honest sentence is "open it and
    # look", with the Resume button beside it.
    "visit.order_maybe_landed": {"en": "The order may have been placed — open the visit to check.", "uz": "Buyurtma yuborilgan bo'lishi mumkin — tekshirish uchun tashrifni oching.", "ru": "Заказ мог быть оформлен — откройте визит и проверьте."},
    # The visit conversation's OWN timeout copy. The shared `staff.flow_timed_out`
    # says the flow was closed and "nothing was saved", which is false here: a
    # timeout does not touch the visit, the server keeps it open, the check-in
    # and the counts are already recorded, and Resume walks back into it.
    "visit.timeout": {"en": "This step timed out. The visit is still open — resume it when you are ready.", "uz": "Bu bosqich vaqti tugadi. Tashrif hali ochiq — tayyor bo'lganingizda davom ettiring.", "ru": "Время этого шага истекло. Визит всё ещё открыт — продолжите, когда будете готовы."},
    "visit.abandoned": {"en": "Visit abandoned.", "uz": "Tashrif bekor qilindi.", "ru": "Визит отменён."},
    "visit.abandon": {"en": "Abandon visit", "uz": "Tashrifni bekor qilish", "ru": "Отменить визит"},
    "visit.resume": {"en": "Resume visit", "uz": "Davom ettirish", "ru": "Продолжить визит"},
    # The four picker families. `SalesKeyboards` builds these keys with
    # f-strings from VISIT_OUTCOMES / NO_ORDER_REASONS / PAY_METHODS /
    # NEXT_VISIT_CHOICES, so they are ALSO registered in `_add_dynamic_keys`
    # below and in its twin `staff_bot/i18n.py::_add_dynamic_family_keys` —
    # the rows here are what gives them a value, the loops are what makes a
    # gap visible to /health.
    "visit.outcome.order_placed": {"en": "Order placed", "uz": "Buyurtma berildi", "ru": "Заказ оформлен"},
    "visit.outcome.no_order": {"en": "No order", "uz": "Buyurtmasiz", "ru": "Без заказа"},
    "visit.outcome.closed": {"en": "Outlet closed", "uz": "Nuqta yopiq edi", "ru": "Точка была закрыта"},
    "visit.outcome.owner_absent": {"en": "Owner absent", "uz": "Egasi yo'q edi", "ru": "Владельца не было"},
    "visit.outcome.refused": {"en": "Refused", "uz": "Rad etdi", "ru": "Отказ"},
    "visit.reason.sufficient_stock": {"en": "Enough stock", "uz": "Qoldiq yetarli", "ru": "Хватает остатка"},
    "visit.reason.cash_issue": {"en": "No money now", "uz": "Hozir puli yo'q", "ru": "Сейчас нет денег"},
    "visit.reason.price": {"en": "Price", "uz": "Narx", "ru": "Цена"},
    "visit.reason.competitor": {"en": "Competitor", "uz": "Raqobatchi", "ru": "Конкурент"},
    "visit.reason.other": {"en": "Other", "uz": "Boshqa", "ru": "Другое"},
    "visit.pay.cash": {"en": "Cash", "uz": "Naqd pul", "ru": "Наличные"},
    "visit.pay.business_account": {"en": "Business account", "uz": "Hisob raqam", "ru": "Расчётный счёт"},
    "visit.next.3": {"en": "In 3 days", "uz": "3 kundan keyin", "ru": "Через 3 дня"},
    "visit.next.7": {"en": "In 7 days", "uz": "7 kundan keyin", "ru": "Через 7 дней"},
    "visit.next.14": {"en": "In 14 days", "uz": "14 kundan keyin", "ru": "Через 14 дней"},
    "visit.next.30": {"en": "In 30 days", "uz": "30 kundan keyin", "ru": "Через 30 дней"},
    "visit.next.none": {"en": "No date", "uz": "Sanasiz", "ru": "Без даты"},
    # Photo, available at every step (D17). The kind family is drawn by
    # `SalesKeyboards.photo_kind` with an f-string, so it is ALSO registered
    # in `_add_dynamic_keys` below and in its twin in `staff_bot/i18n.py`.
    "visit.photo_kind_prompt": {"en": "What is on this photo?", "uz": "Suratda nima tasvirlangan?", "ru": "Что на этом фото?"},
    "visit.photo_kind.storefront": {"en": "Storefront", "uz": "Do'kon peshtoqi", "ru": "Витрина"},
    "visit.photo_kind.shelf": {"en": "Shelf", "uz": "Javon", "ru": "Полка"},
    "visit.photo_kind.other": {"en": "Other", "uz": "Boshqa", "ru": "Другое"},
    "visit.photo_saved": {"en": "Photo saved.", "uz": "Surat saqlandi.", "ru": "Фото сохранено."},
    # The backend's verdict, never the bot's: a SHA-256 match against this
    # agent's earlier photos. Bare, because the duplicate is still stored.
    "visit.photo_duplicate": {"en": "You have already sent this photo.", "uz": "Bu suratni allaqachon yuborgansiz.", "ru": "Вы уже отправляли это фото."},
    "visit.photo_failed": {"en": "The photo could not be saved. Send it again.", "uz": "Suratni saqlab bo'lmadi. Qaytadan yuboring.", "ru": "Фото не удалось сохранить. Отправьте ещё раз."},
    "visit.photo_forwarded": {"en": "Forwarded photos are not accepted — take the photo here.", "uz": "Uzatilgan suratlar qabul qilinmaydi — suratni shu yerda oling.", "ru": "Пересланные фото не принимаются — сделайте снимок здесь."},
    # The check-in twin of the row above (compensation spec §7.4, review gaming F5). The one
    # §8.5 exception: it names the 📎 button the agent must press.
    "visit.checkin_forwarded": {"en": "Please send your current location with the 📎 → Location button, not a forwarded one.", "uz": "Iltimos, joriy joylashuvingizni 📎 → Joylashuv tugmasi orqali yuboring, uzatilganini emas.", "ru": "Пожалуйста, отправьте текущую геопозицию через 📎 → Геопозиция, а не пересланную."},
    # D26: the one-time prompt after check-in at a shop or an office, and the way past it.
    "visit.photo_request": {"en": "Take a photo of the shop — the storefront or the shelf.", "uz": "Do'konni suratga oling — peshtoq yoki javonni.", "ru": "Сфотографируйте магазин — витрину или полку."},
    "visit.photo_skip": {"en": "Skip photo", "uz": "Suratni o'tkazish", "ru": "Пропустить фото"},
    # The morning digest's section labels. Plain text: the handler wraps them
    # in <b> and escapes them, so the HTML lives in exactly one place.
    "notify.digest_due_today": {"en": "Due today", "uz": "Bugunga rejalashtirilgan", "ru": "На сегодня"},
    "notify.digest_overdue": {"en": "Overdue", "uz": "Kechikkan", "ru": "Просроченные"},
    "notify.digest_unvisited": {"en": "Not visited for a while", "uz": "Ancha vaqtdan beri tashrif buyurilmagan", "ru": "Давно без визита"},
    "notify.digest_open_visit": {"en": "You have a visit still open", "uz": "Sizda ochiq tashrif bor", "ru": "У вас есть незакрытый визит"},
    # The AGE of an unvisited row. Overdue rows reuse
    # `list.overdue_suffix` -- "how late" already has one expression, drawn
    # on the due list -- and these are two different facts.
    "notify.digest_days": {"en": "{days} d", "uz": "{days} kun", "ru": "{days} дн."},
    # `days: null` -- a shop NOBODY has ever walked into. Its own word, not a
    # zero: the backend refuses to invent an age from `created_at`, and
    # "0 d" under a 21-day heading would read as "visited today", the exact
    # opposite of what the row means.
    "notify.digest_never": {"en": "never visited", "uz": "hech qachon tashrif bo'lmagan", "ru": "ни одного визита"},
    # `more_count` -- how many due rows the BACKEND cut (Task 3 caps each due
    # section at ten, because an uncapped digest is a `send_message` that
    # raises and three retries that deliver nothing). The figure is rendered,
    # never computed here.
    "notify.digest_more": {"en": "+{count} more", "uz": "yana {count} ta", "ru": "ещё {count}"},
    # The approval push's button (compensation spec §7.5): that month's Statement, as a new
    # message under the push. Bare: the renderer adds the 📄 (§8.5).
    "notify.open_statement": {"en": "Open statement", "uz": "Hisob-kitobni ochish", "ru": "Открыть расчётный лист"},
    "error.visit_open": {"en": "You already have an open visit.", "uz": "Sizda allaqachon ochiq tashrif bor.", "ru": "У вас уже есть открытый визит."},
    "error.visit_not_open": {"en": "This visit is already closed.", "uz": "Bu tashrif allaqachon yopilgan.", "ru": "Этот визит уже закрыт."},
    "error.visit_step": {"en": "That step is already done. The visit reopens at its current step.", "uz": "Bu bosqich allaqachon bajarilgan. Tashrif joriy bosqichdan ochiladi.", "ru": "Этот шаг уже пройден. Визит откроется на текущем шаге."},
    "error.stock_qty": {"en": "That quantity is not usable.", "uz": "Bu miqdor yaramaydi.", "ru": "Такое количество не подходит."},
    # M14: an admin un-ticking `products.in_sales_stock_check` mid-visit makes
    # the backend refuse a product the agent is standing in front of. That is
    # not a bad number, and telling them the QUANTITY is unusable sends them
    # to re-type a count that was never the problem. Placeholder-free for the
    # same reason as `error.order_min_qty` -- a 400 carries no body to the
    # staff client -- but it names the real cause and the real remedy.
    "error.stock_product": {"en": "That product is no longer on the stock-check list. Reload the products and count again.", "uz": "Bu mahsulot endi qoldiq tekshiruvi ro'yxatida yo'q. Mahsulotlarni qayta yuklang va yana sanang.", "ru": "Этот товар больше не входит в список проверки остатков. Перезагрузите товары и пересчитайте."},
    "error.outlet_not_active": {"en": "This outlet cannot take orders yet — activate it first.", "uz": "Bu nuqta hali buyurtma qabul qila olmaydi — avval faollashtiring.", "ru": "Эта точка пока не может принимать заказы — сначала активируйте её."},
    "error.order_exists": {"en": "This visit already has an order.", "uz": "Bu tashrifda buyurtma allaqachon bor.", "ru": "В этом визите заказ уже есть."},
    "error.outcome_required": {"en": "Pick how the visit ended.", "uz": "Tashrif qanday yakunlanganini tanlang.", "ru": "Выберите, чем закончился визит."},
    # SALES_ORDER_MIN_QTY. Deliberately GENERIC and placeholder-free: the
    # staff client keeps an error body on `data` for 409s only, so on this 400
    # the bot has the CODE and nothing else -- no product name, no numbers. The
    # screen it lands back on is the basket, where the floor is printed per
    # line (`visit.order_min`), which is where the agent can act on it.
    "error.order_min_qty": {"en": "One line is below this product's minimum order quantity. Raise it and try again.", "uz": "Bir qator ushbu mahsulotning eng kam buyurtma miqdoridan past. Miqdorni oshiring va qayta urinib ko'ring.", "ru": "Одна из строк ниже минимального количества заказа для этого товара. Увеличьте количество и повторите."},
    # M30's ceiling (SALES_STOCK_QTY_MAX), the exact mirror of
    # `error.order_min_qty` and generic for the same reason: on a 400 the bot
    # holds the CODE and nothing else -- no product name, no numbers. The
    # screen it lands back on is the basket, where the line can be lowered.
    "error.order_qty": {"en": "One line is above the maximum quantity allowed. Lower it and try again.", "uz": "Bir qator ruxsat etilgan eng ko'p miqdordan yuqori. Miqdorni kamaytiring va qayta urinib ko'ring.", "ru": "Одна из строк превышает максимально допустимое количество. Уменьшите его и повторите."},
    # SALES_PHOTO_INVALID. Placeholder-free like its neighbours (a 400 leaves
    # the staff client the CODE and nothing else) and it names the remedy,
    # because the cause is almost always a file picked from the gallery.
    "error.photo_invalid": {"en": "That file is not a usable photo. Send a picture taken with the camera.", "uz": "Bu fayl yaroqli surat emas. Kamerada olingan rasmni yuboring.", "ru": "Этот файл не подходит как фото. Отправьте снимок с камеры."},
    # ---- phase 2b: Nearby ----
    # `nearby.distance` is the only row here that interpolates; everything
    # else is a whole sentence or a bare label, and the glyphs (🧭 / 📍) are
    # the handler's — seeding one here would double it, the trap
    # `visit.checkin_ok` documents. The ru unit is Cyrillic `м`: a Latin `m`
    # is exactly the one-letter transliteration a human reader skims past,
    # and it is the seed's own Latin gate that catches it.
    "nearby.title": {"en": "Nearby outlets", "uz": "Yaqin atrofdagi nuqtalar", "ru": "Точки рядом"},
    "nearby.pin_prompt": {"en": "Share your location and I'll list the outlets nearest to you.", "uz": "Joylashuvingizni yuboring — sizga eng yaqin nuqtalarni ko'rsataman.", "ru": "Отправьте геолокацию — покажу ближайшие к вам точки."},
    "nearby.pin_button": {"en": "📍 Share my location", "uz": "📍 Joylashuvimni yuborish", "ru": "📍 Отправить мою геолокацию"},
    "nearby.found": {"en": "Location received.", "uz": "Joylashuv qabul qilindi.", "ru": "Геолокация получена."},
    "nearby.distance": {"en": "{distance} m", "uz": "{distance} m", "ru": "{distance} м"},
    "nearby.again": {"en": "New pin", "uz": "Yangi joylashuv", "ru": "Новая геометка"},
    # ---- phase 2b: try-out from the field ----
    # Every row is a BARE label except `tryout.created` (ruling 19) -- the
    # handler composes the product name and the quantity around them, so a
    # placeholder added here would be dropped silently by `render_translation`.
    "tryout.button": {"en": "Try-out", "uz": "Sinov uchun berish", "ru": "Пробная выдача"},
    "tryout.choose_products": {"en": "Which products go out on try-out?", "uz": "Qaysi mahsulotlar sinov uchun beriladi?", "ru": "Какие товары выдать на пробу?"},
    "tryout.quantity_prompt": {"en": "How many?", "uz": "Nechta?", "ru": "Сколько штук?"},
    "tryout.done": {"en": "Continue", "uz": "Davom etish", "ru": "Продолжить"},
    "tryout.notes_prompt": {"en": "Notes for the driver (or skip):", "uz": "Haydovchi uchun izoh (yoki o'tkazing):", "ru": "Заметка для водителя (или пропустите):"},
    "tryout.confirm_title": {"en": "Check the try-out before creating it.", "uz": "Yaratishdan oldin sinov berishni tekshiring.", "ru": "Проверьте пробную выдачу перед созданием."},
    "tryout.confirm": {"en": "Create try-out", "uz": "Sinov berishni yaratish", "ru": "Создать пробную выдачу"},
    "tryout.created": {"en": "Try-out {tryout_number} created.", "uz": "{tryout_number} sinov berish yaratildi.", "ru": "Пробная выдача {tryout_number} создана."},
    "tryout.handoff_queued": {"en": "The hand-off task is in the driver pool.", "uz": "Yetkazish topshirig'i haydovchilar navbatida.", "ru": "Задача на передачу — в очереди водителей."},
    "tryout.no_products": {"en": "No products are available for a try-out.", "uz": "Sinov uchun mahsulot yo'q.", "ru": "Нет товаров, доступных для пробной выдачи."},
    "tryout.no_phone": {"en": "This outlet has no contact phone. Add one on the outlet card, then create the try-out.", "uz": "Bu nuqtada aloqa telefoni yo'q. Uni nuqta kartasida qo'shing, so'ng sinov berishni yarating.", "ru": "У этой точки нет контактного телефона. Добавьте его в карточке точки, затем создайте пробную выдачу."},
    "tryout.open_outlet": {"en": "Open outlet", "uz": "Nuqtani ochish", "ru": "Открыть точку"},
    # SALES_TRYOUT_ITEMS_INVALID. Placeholder-free for the same reason
    # `error.order_min_qty` is: the staff client keeps an error body on `data`
    # for 409s only, so on this 400 the bot holds the CODE and nothing else.
    # The screen it lands back on is the basket, which is where a quantity can
    # be changed.
    "error.tryout_items": {"en": "Pick at least one product that can go out on try-out.", "uz": "Sinov uchun berish mumkin bo'lgan kamida bitta mahsulotni tanlang.", "ru": "Выберите хотя бы один товар, доступный для пробной выдачи."},
    # The sales agent's screens (button audit B-40…B-43). Icons are drawn by the call sites (⏯, ⚠️).
    # B-40: the activation queue draws its first rows only, and says how many there are.
    "approvals.showing_n_of_total": {
        "en": "Showing the first {shown} of {total} requests. The rest appear as these are handled.",
        "uz": "{total} ta so'rovdan birinchi {shown} tasi ko'rsatilmoqda. Qolganlari bular ko'rib chiqilgach chiqadi.",  # NATIVE-READ
        "ru": "Показаны первые {shown} из {total} заявок. Остальные появятся, когда эти будут разобраны.",  # NATIVE-READ
    },
    # B-41: no 🧪 because the outlet has no contact phone, and the card has no 📞 to add one.
    "card.tryout_no_phone_locked": {
        "en": "No try-out here: the outlet has no contact phone, and it can't be added from the bot. Ask the office to add one.",
        "uz": "Bu yerga sinov berib bo'lmaydi: nuqtada aloqa telefoni yo'q, uni botdan qo'shib bo'lmaydi. Ofisdan qo'shib berishni so'rang.",  # NATIVE-READ
        "ru": "Пробная выдача здесь недоступна: у точки нет контактного телефона, а добавить его из бота нельзя. Попросите офис добавить его.",  # NATIVE-READ
    },
    # P5 / B-41: SALES_TRYOUT_STAGE_INVALID, a try-out tapped on a card drawn before the outlet moved on.
    "error.tryout_stage": {
        "en": "A try-out can't be left at this outlet at its current stage.",
        "uz": "Bu nuqtaga hozirgi bosqichida sinov berib bo'lmaydi.",  # NATIVE-READ
        "ru": "На текущем этапе точки пробная выдача невозможна.",  # NATIVE-READ
    },
    # SALES_TRYOUT_OUTSIDE_ZONE (owner decision 2026-12-14: a try-out only inside the delivery zone): the shop's pin,
    # or the geocoder's reading of a pinless shop's address, is outside.
    "error.tryout_outside_zone": {
        "en": "A try-out can't be left at this outlet: its location is outside our delivery area.",
        "uz": "Bu nuqtaga sinov berib bo'lmaydi: uning joylashuvi yetkazib berish hududimizdan tashqarida.",
        "ru": "Оставить пробную выдачу в этой точке нельзя: она находится вне зоны доставки.",
    },
    # B-42: ▶️ Start visit on a card while the agent's open visit is at another outlet.
    "resume_visit_at": {
        "en": "Resume visit at {outlet}",
        "uz": "{outlet} tashrifini davom ettirish",  # NATIVE-READ
        "ru": "Продолжить визит: {outlet}",  # NATIVE-READ
    },
    # B-43: why the visit's order step offers only ⏭ No order (`order_blocked_reason`).
    "order_blocked.not_active": {
        "en": "No order can be placed here yet: the outlet is not activated.",
        "uz": "Bu yerda hozircha buyurtma berib bo'lmaydi: nuqta faollashtirilmagan.",  # NATIVE-READ
        "ru": "Здесь пока нельзя оформить заказ: точка не активирована.",  # NATIVE-READ
    },
    # Zone-refusal plan 2026-12-14 §4.6: the outlet's address is outside the delivery zone.
    "order_blocked.outside_delivery_zone": {
        "en": (
            "This shop's address is outside our delivery area: an order can't be placed. "
            "Ask a manager to fix the shop's address."
        ),
        "uz": (
            "Bu do‘kon manzili yetkazib berish hududimizdan tashqarida: buyurtma berib bo‘lmaydi. "
            "Menejerdan do‘kon manzilini to‘g‘rilashni so‘rang."
        ),
        "ru": (
            "Адрес этого магазина вне зоны доставки: заказ оформить нельзя. "
            "Попросите менеджера исправить адрес магазина."
        ),
    },
    "order_blocked.no_payment_method": {
        "en": "No order can be placed here right now: the outlet has no usable payment method. Ask an operator to check its account.",
        "uz": "Bu yerda hozir buyurtma berib bo'lmaydi: nuqtada ishlatib bo'ladigan to'lov usuli yo'q. Hisobni tekshirishni operatordan so'rang.",  # NATIVE-READ
        "ru": "Здесь сейчас нельзя оформить заказ: у точки нет доступного способа оплаты. Попросите оператора проверить её счёт.",  # NATIVE-READ
    },
    # ---- phase 3: "My stats" ----
    # Every row is a BARE label: the handler composes the figure, the "%" and
    # the currency around it, so a placeholder here would be dropped silently
    # by `render_translation`. The BUTTON is deliberately not called "My
    # stats": `staff.profile.view_stats` (the driver's row, three lines above
    # it on the same keyboard) already is, word for word in uz and ru, and a
    # staff member who drives AND sells would read the same button twice.
    # Copy fixed by R26; the 📊 glyph is added by the keyboard, house-style.
    "stats.button": {"en": "Sales stats", "uz": "Savdo statistikasi", "ru": "Статистика продаж"},
    "stats.title": {"en": "My sales stats", "uz": "Savdo statistikam", "ru": "Моя статистика продаж"},
    # "not computable for this window" -- printed where the service answered
    # NULL, never where it answered 0.
    "stats.na": {"en": "—", "uz": "—", "ru": "—"},
    "stats.period_today": {"en": "Today", "uz": "Bugun", "ru": "Сегодня"},
    "stats.period_week": {"en": "Week", "uz": "Hafta", "ru": "Неделя"},
    "stats.period_month": {"en": "Month", "uz": "Oy", "ru": "Месяц"},
    "stats.section_visits": {"en": "Visits", "uz": "Tashriflar", "ru": "Визиты"},
    "stats.section_outlets": {"en": "Outlets", "uz": "Savdo nuqtalari", "ru": "Точки"},
    "stats.section_orders": {"en": "Orders", "uz": "Buyurtmalar", "ru": "Заказы"},
    "stats.section_discipline": {"en": "Discipline", "uz": "Intizom", "ru": "Дисциплина"},
    "stats.metric_planned_visits": {"en": "Planned", "uz": "Rejalashtirilgan", "ru": "Запланировано"},
    "stats.metric_completed_visits": {"en": "Completed", "uz": "Yakunlangan", "ru": "Завершено"},
    "stats.metric_plan_vs_fact_pct": {"en": "Plan vs fact", "uz": "Reja va fakt", "ru": "План и факт"},
    "stats.metric_unplanned_visits": {"en": "Unplanned", "uz": "Rejadan tashqari", "ru": "Вне плана"},
    "stats.metric_visits_per_day": {"en": "Visits per day", "uz": "Kuniga tashrif", "ru": "Визитов в день"},
    "stats.metric_strike_rate_pct": {"en": "Visits with an order", "uz": "Buyurtmali tashriflar", "ru": "Визиты с заказом"},
    "stats.metric_assigned_outlets": {"en": "Assigned", "uz": "Biriktirilgan", "ru": "Закреплено"},
    "stats.metric_active_outlets": {"en": "Active", "uz": "Faol", "ru": "Активные"},
    "stats.metric_active_share_pct": {"en": "Active share", "uz": "Faollar ulushi", "ru": "Доля активных"},
    "stats.metric_new_outlets_registered": {"en": "New registered", "uz": "Yangi qo'shilgan", "ru": "Новых добавлено"},
    "stats.metric_new_outlets_activated": {"en": "New activated", "uz": "Yangi faollashgan", "ru": "Новых активировано"},
    "stats.metric_orders_placed": {"en": "Placed", "uz": "Berilgan", "ru": "Оформлено"},
    "stats.metric_orders_delivered_paid": {"en": "Placed orders delivered and paid", "uz": "Joylashtirilgan buyurtmalardan yetkazilgan va to'langanlari", "ru": "Размещённые заказы: доставлены и оплачены"},
    "stats.metric_bottles_delivered_paid": {"en": "Bottles delivered", "uz": "Yetkazilgan idishlar", "ru": "Бутылей доставлено"},
    "stats.metric_revenue_delivered_paid": {"en": "Revenue", "uz": "Tushum", "ru": "Выручка"},
    "stats.metric_agent_orders_cancelled": {"en": "Cancelled", "uz": "Bekor qilingan", "ru": "Отменено"},
    "stats.metric_suggested_vs_accepted_pct": {"en": "Suggested accepted", "uz": "Tavsiyadan qabul qilingan", "ru": "Принято из рекомендованного"},
    "stats.metric_out_of_range_checkins": {"en": "Check-ins out of range", "uz": "Radiusdan tashqari belgilanishlar", "ru": "Отметки вне радиуса"},
    "stats.metric_skipped_checkins": {"en": "Check-ins skipped", "uz": "O'tkazib yuborilgan belgilanishlar", "ru": "Пропущенные отметки"},
    "stats.metric_avg_visit_minutes": {"en": "Average visit, minutes", "uz": "O'rtacha tashrif, daqiqa", "ru": "Средний визит, минут"},
    # ---- compensation: "My earnings" (spec §7.2, §8.2) ----
    # Words only (§8.5): every emoji, "×", "→", "≈", "·" and money sign on these screens is
    # the handler's. A row interpolates exactly the fields its renderer passes, pinned by
    # `test_earnings_placeholder_contract`: `render_translation` shows the humanised ENGLISH
    # key for a row whose fields the caller did not fill, in every language.
    "earnings.button": {"en": "My earnings", "uz": "Daromadim", "ru": "Мой заработок"},
    "earnings.title": {"en": "My earnings", "uz": "Daromadim", "ru": "Мой заработок"},
    "earnings.estimate_note": {"en": "Estimate as of {time}. The final amount is set after the month-end review.", "uz": "{time} holatiga taxminiy hisob. Yakuniy summa oy yakunidagi tekshiruvdan keyin belgilanadi.", "ru": "Предварительный расчёт на {time}. Итоговая сумма — после проверки в конце месяца."},
    "earnings.not_started": {"en": "Pay tracking has not started yet.", "uz": "Ish haqi hisobi hali boshlanmagan.", "ru": "Расчёт оплаты ещё не начат."},
    "earnings.not_configured": {"en": "Your pay terms are not set up yet. Please ask an administrator.", "uz": "Ish haqi shartlaringiz hali kiritilmagan. Administratorga murojaat qiling.", "ru": "Условия оплаты ещё не заданы. Обратитесь к администратору."},
    "earnings.shadow_note": {"en": "Trial month: these numbers are shown for review; pay is made the old way.", "uz": "Sinov oyi: raqamlar tanishish uchun ko'rsatiladi, ish haqi avvalgidek to'lanadi.", "ru": "Пробный месяц: цифры показаны для ознакомления, оплата — по-старому."},
    "earnings.base": {"en": "Base", "uz": "Asosiy maosh", "ru": "Оклад"},
    "earnings.days_worked": {"en": "{worked} of {working} working days", "uz": "{working} ish kunidan {worked} kun", "ru": "{worked} из {working} рабочих дней"},
    "earnings.commission": {"en": "Commission", "uz": "Komissiya", "ru": "Комиссия"},
    "earnings.orders_count": {"en": "{count} orders", "uz": "{count} ta buyurtma", "ru": "заказов: {count}"},
    # D-BANDS (v5): the per-product tier rows of the summary and the approval push
    # (`format_pay_tiers`), the late rows' units, and the lines screen's tier-change label.
    "earnings.units": {"en": "{count} units", "uz": "{count} dona", "ru": "{count} шт."},
    "earnings.tier_percent": {"en": "{value}% of {net}", "uz": "{net} dan {value}%", "ru": "{value}% от {net}"},
    "earnings.tier_scaled": {"en": "counted {amount}, less money received", "uz": "hisobga olingani {amount}, kamroq pul olingan", "ru": "учтено {amount}, получено меньше денег"},
    "earnings.per_unit": {"en": "{amount} per unit", "uz": "donasiga {amount}", "ru": "{amount} за шт."},
    "earnings.next_tier": {"en": "next tier from unit {from_unit} ({rate}): {count} more units", "uz": "keyingi pog'ona {from_unit}-donadan ({rate}): yana {count} dona", "ru": "следующая ступень с {from_unit}-й шт. ({rate}): ещё {count} шт."},
    "earnings.tier_shift": {"en": "Tier change", "uz": "Pog'ona o'zgarishi", "ru": "Смена ступени"},
    "earnings.visits_of": {"en": "{done} of {due} visits", "uz": "{due} tadan {done} ta tashrif", "ru": "{done} из {due} визитов"},
    "earnings.gate_not_applied": {"en": "fewer than {min_due} visits due, no reduction", "uz": "rejadagi tashriflar {min_due} tadan kam, kamaytirilmaydi", "ru": "визитов по плану меньше {min_due}, без снижения"},
    "earnings.gate_not_applied_yet": {"en": "fewer than {min_due} visits due so far; settled at month end", "uz": "hozircha rejadagi tashriflar {min_due} tadan kam; oy oxirida aniqlanadi", "ru": "пока визитов по плану меньше {min_due}; итог — в конце месяца"},
    "earnings.commission_after_gate": {"en": "Commission after discipline", "uz": "Intizom hisobga olingan komissiya", "ru": "Комиссия с учётом дисциплины"},
    "earnings.late": {"en": "Corrections from earlier months", "uz": "Oldingi oylar bo'yicha tuzatishlar", "ru": "Корректировки за прошлые месяцы"},
    "earnings.new_outlets": {"en": "New outlets", "uz": "Yangi savdo nuqtalari", "ru": "Новые точки"},
    "earnings.adjustments": {"en": "Adjustments", "uz": "Tuzatishlar", "ru": "Корректировки"},
    "earnings.penalties": {"en": "Penalties", "uz": "Jarimalar", "ru": "Штрафы"},
    "earnings.variable": {"en": "Variable pay", "uz": "O'zgaruvchan qism", "ru": "Переменная часть"},
    "earnings.carry_in": {"en": "Shortfall from {month}", "uz": "{month} dan o'tgan kamomad", "ru": "Недостача за {month}"},
    "earnings.owed_in": {"en": "Owed from {month}", "uz": "{month} dan qolgan qarz", "ru": "Долг за {month}"},
    "earnings.carry_note": {"en": "Shortfall of {amount} will be deducted next month.", "uz": "{amount} kamomad keyingi oyda ushlab qolinadi.", "ru": "Недостача {amount} будет удержана в следующем месяце."},
    "earnings.owed_note": {"en": "Owed: {amount}. It will be deducted from your later earnings.", "uz": "Qarz: {amount}. U keyingi daromadingizdan ushlab qolinadi.", "ru": "Долг: {amount}. Он будет удержан из вашего следующего заработка."},
    "earnings.owed_netted_note": {"en": "Owed: {amount}. Being deducted in {month}.", "uz": "Qarz: {amount}. {month} hisob-kitobidan ushlab qolinmoqda.", "ru": "Долг: {amount}. Удерживается в расчёте за {month}."},
    "earnings.total": {"en": "Total", "uz": "Jami", "ru": "Итого"},
    "earnings.pipeline_summary": {"en": "{count} orders are waiting for approval, delivery or payment", "uz": "{count} ta buyurtma tasdiqlash, yetkazish yoki to'lovni kutmoqda", "ru": "Заказов в ожидании одобрения, доставки или оплаты: {count}"},
    "earnings.pipeline_title": {"en": "Not counted yet", "uz": "Hali hisoblanmagan", "ru": "Ещё не начислено"},
    "earnings.pipeline_note": {"en": "Commission is counted once an order is both delivered and paid. Amounts are estimates.", "uz": "Komissiya buyurtma yetkazilib, to'langanidan keyin hisoblanadi. Summalar taxminiy.", "ru": "Комиссия начисляется, когда заказ доставлен и оплачен. Суммы предварительные."},
    "earnings.lines_title": {"en": "Credited orders", "uz": "Hisoblangan buyurtmalar", "ru": "Начисленные заказы"},
    # S2's empty page, chosen by its own `available` and `status`: a readable month with nothing
    # credited, and a closed month (I-14: under review, no rows until approved).
    "earnings.lines_none": {"en": "No credited orders or new-outlet bonuses in {month}.", "uz": "{month} oyida hisoblangan buyurtmalar yoki yangi nuqta bonuslari yo'q.", "ru": "В {month} нет начисленных заказов и бонусов за новые точки."},
    "earnings.lines_under_review": {"en": "{month} is under review — its orders appear after approval.", "uz": "{month} tekshirilmoqda — buyurtmalar tasdiqlangandan keyin ko'rinadi.", "ru": "{month} на проверке — заказы появятся после утверждения."},
    "earnings.last_statement": {"en": "Last statement", "uz": "Oxirgi hisob-kitob", "ru": "Последний расчёт"},
    "earnings.paid_on": {"en": "paid on {date}", "uz": "{date} da to'langan", "ru": "выплачено {date}"},
    "earnings.statement": {"en": "Statement", "uz": "Hisob-kitob varaqasi", "ru": "Расчётный лист"},
    # The Statement screen (S4) and Past statements (S3).
    "earnings.statement_title": {"en": "Statement — {month}", "uz": "Hisob-kitob varaqasi — {month}", "ru": "Расчётный лист — {month}"},
    "earnings.past_statements": {"en": "Past statements", "uz": "Oldingi hisob-kitoblar", "ru": "Прошлые расчётные листы"},
    "earnings.past_empty": {"en": "No approved statements yet.", "uz": "Hozircha tasdiqlangan hisob-kitob yo'q.", "ru": "Утверждённых расчётных листов пока нет."},
    # S4's refusal (SALES_PAY_STATEMENT_NOT_AVAILABLE, `API_ERROR_CODE_KEY_MAP`): a stale statement button.
    "earnings.statement_unavailable": {"en": "This statement is not available yet — it appears after the month is approved.", "uz": "Bu hisob-kitob hali mavjud emas — oy tasdiqlangandan keyin paydo bo'ladi.", "ru": "Этот расчётный лист пока недоступен — он появится после утверждения месяца."},
    "earnings.refresh": {"en": "Refresh", "uz": "Yangilash", "ru": "Обновить"},
    "earnings.for_month": {"en": "for {month}", "uz": "{month} uchun", "ru": "за {month}"},
    "earnings.reason": {"en": "Reason", "uz": "Sabab", "ru": "Причина"},
    "earnings.page": {"en": "Page {page}", "uz": "{page}-sahifa", "ru": "Страница {page}"},
    "earnings.more": {"en": "+{count} more", "uz": "yana {count} ta", "ru": "ещё {count}"},
    "earnings.empty": {"en": "Nothing here yet.", "uz": "Hozircha hech narsa yo'q.", "ru": "Пока ничего нет."},
    # Final-review I2/M5: a trial-month line or estimate the backend publishes as not counted.
    "earnings.not_counted_shadow": {"en": "trial month, not counted", "uz": "sinov oyi, hisoblanmaydi", "ru": "пробный месяц, не учитывается"},
    # The five §8.4 families, one row per member of the shared tuple each is built from
    # (`_add_dynamic_keys` above registers them).
    "earnings.status.open": {"en": "Open", "uz": "Ochiq", "ru": "Открыт"},
    "earnings.status.closed": {"en": "Under review", "uz": "Tekshirilmoqda", "ru": "На проверке"},
    "earnings.status.approved": {"en": "Approved", "uz": "Tasdiqlangan", "ru": "Утверждён"},
    "earnings.status.paid": {"en": "Paid", "uz": "To'langan", "ru": "Выплачен"},
    "earnings.kind.commission_credit": {"en": "Commission", "uz": "Komissiya", "ru": "Комиссия"},
    "earnings.kind.commission_reversal": {"en": "Reversal", "uz": "Bekor qilingan komissiya", "ru": "Сторно"},
    "earnings.kind.commission_difference": {"en": "Commission change", "uz": "Komissiya o'zgarishi", "ru": "Изменение комиссии"},
    "earnings.kind.new_outlet_bonus": {"en": "New outlet bonus", "uz": "Yangi nuqta bonusi", "ru": "Бонус за новую точку"},
    "earnings.cause.not_delivered": {"en": "order no longer delivered", "uz": "buyurtma endi yetkazilgan emas", "ru": "заказ больше не доставлен"},
    "earnings.cause.nothing_received": {"en": "no payment left on the order", "uz": "buyurtmada to'lov qolmadi", "ru": "по заказу не осталось оплаты"},
    "earnings.cause.received_reduced": {"en": "less money received", "uz": "kamroq pul olindi", "ru": "получено меньше денег"},
    "earnings.cause.received_restored": {"en": "money received again", "uz": "pul qayta olindi", "ru": "деньги снова получены"},
    "earnings.cause.units_reduced": {"en": "fewer units on the order", "uz": "buyurtmada kamroq dona", "ru": "в заказе меньше единиц"},
    "earnings.cause.units_restored": {"en": "units back on the order", "uz": "donalar buyurtmaga qaytdi", "ru": "единицы снова в заказе"},
    "earnings.waiting.approval": {"en": "waiting for manager approval", "uz": "menejer tasdig'ini kutmoqda", "ru": "ждёт одобрения менеджера"},
    "earnings.waiting.delivery": {"en": "waiting for delivery", "uz": "yetkazilishi kutilmoqda", "ru": "ждёт доставки"},
    "earnings.waiting.payment": {"en": "waiting for payment", "uz": "to'lov kutilmoqda", "ru": "ждёт оплаты"},
    "earnings.penalty_status.proposed": {"en": "Proposed", "uz": "Taklif qilingan", "ru": "Предложен"},
    "earnings.penalty_status.confirmed": {"en": "Confirmed", "uz": "Tasdiqlangan", "ru": "Подтверждён"},
    "earnings.penalty_status.rejected": {"en": "Rejected", "uz": "Rad etilgan", "ru": "Отклонён"},
    "earnings.penalty_status.cancelled": {"en": "Cancelled", "uz": "Bekor qilingan", "ru": "Отменён"},
}


TOKEN_TRANSLATIONS = {
    "uz": {
        "address": "manzil",
        "active": "faol",
        "add": "qoshish",
        "again": "yana",
        "already": "allaqachon",
        "api": "API",
        "assigned": "biriktirilgan",
        "auth": "auth",
        "available": "mavjud",
        "back": "orqaga",
        "cancel": "bekor",
        "cash": "naqd",
        "changed": "ozgardi",
        "client": "mijoz",
        "collection": "yigim",
        "confirm": "tasdiq",
        "count": "soni",
        "created": "yaratildi",
        "current": "joriy",
        "delivery": "yetkazish",
        "details": "batafsil",
        "enter": "kiriting",
        "error": "xatolik",
        "failed": "muvaffaqiyatsiz",
        "history": "tarix",
        "invalid": "noto'gri",
        "items": "mahsulotlar",
        "language": "til",
        "login": "kirish",
        "menu": "menyu",
        "my": "mening",
        "new": "yangi",
        "no": "yoq",
        "not": "emas",
        "notification": "bildirishnoma",
        "operator": "operator",
        "order": "buyurtma",
        "payment": "tolov",
        "phone": "telefon",
        "pool": "havza",
        "profile": "profil",
        "prompt": "sorov",
        "results": "natijalar",
        "search": "qidiruv",
        "select": "tanlash",
        "session": "sessiya",
        "settings": "sozlamalar",
        "share": "ulashish",
        "stats": "statistika",
        "status": "holat",
        "success": "muvaffaqiyat",
        "title": "sarlavha",
        "too": "juda",
        "updated": "yangilandi",
        "user": "foydalanuvchi",
        "welcome": "xush kelibsiz",
    },
    "ru": {
        "address": "адрес",
        "active": "активный",
        "add": "добавить",
        "again": "снова",
        "already": "уже",
        "api": "API",
        "assigned": "назначен",
        "auth": "авторизация",
        "available": "доступен",
        "back": "назад",
        "cancel": "отмена",
        "cash": "наличные",
        "changed": "изменен",
        "client": "клиент",
        "collection": "сбор",
        "confirm": "подтвердить",
        "count": "количество",
        "created": "создано",
        "current": "текущий",
        "delivery": "доставка",
        "details": "детали",
        "enter": "введите",
        "error": "ошибка",
        "failed": "неудачно",
        "history": "история",
        "invalid": "некорректно",
        "items": "товары",
        "language": "язык",
        "login": "вход",
        "menu": "меню",
        "my": "мой",
        "new": "новый",
        "no": "нет",
        "not": "не",
        "notification": "уведомление",
        "operator": "оператор",
        "order": "заказ",
        "payment": "оплата",
        "phone": "телефон",
        "pool": "список",
        "profile": "профиль",
        "prompt": "запрос",
        "results": "результаты",
        "search": "поиск",
        "select": "выберите",
        "session": "сессия",
        "settings": "настройки",
        "share": "отправить",
        "stats": "статистика",
        "status": "статус",
        "success": "успешно",
        "title": "заголовок",
        "too": "слишком",
        "updated": "обновлен",
        "user": "пользователь",
        "welcome": "добро пожаловать",
    },
}


def _extract_literal_keys(repo_root: Path) -> Set[str]:
    """Collect literal keys from i18n.get('...') calls in staff bot files."""
    pattern = re.compile(r"""i18n\.get\(\s*(['"])([^'"]+)\1\s*[,)]""")
    keys: Set[str] = set()

    staff_root = repo_root / "staff_bot"
    for path in staff_root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for _, match in pattern.findall(text):
            if match.startswith("staff."):
                keys.add(match)
    return keys


def _add_dynamic_keys(keys: Set[str]) -> None:
    """Add f-string based key families that static regex cannot enumerate."""
    # Role labels
    for role in STAFF_BOT_ROLES:
        keys.add(f"staff.role.{role}")

    # Sales events — the family webhook_server.sales_event_handler builds with
    # f'staff.sales.notify.{event}', from the SAME tuple that decides which
    # events the bot accepts (shared/staff_constants.py::SALES_EVENTS).
    for event in SALES_EVENTS:
        keys.add(f"staff.sales.notify.{event}")

    # Driver-expense decision pushes — the family webhook_server.expense_event_handler builds by f-string,
    # from the shared tuple (twin of staff_bot/i18n.py::_add_dynamic_family_keys).
    for event in DRIVER_EXPENSE_EVENTS:
        keys.add(f"staff.expense.notify.{event}")

    # Van-stock pushes — the families `staff_bot/handlers/delivery/van_stock.py` builds by f-string, from the shared
    # tuple and the one family mapping (twin of staff_bot/i18n.py::_add_dynamic_family_keys).
    keys.update(STOCK_EVENT_KEYS.values())
    for prefix, enum_cls in STOCK_COPY_FAMILIES.items():
        for member in enum_cls:
            keys.add(f"{prefix}.{member.value}")
    keys.update(f"{prefix}.unknown" for prefix in STOCK_UNKNOWN_LINE_FAMILIES)
    keys.add(STOCK_TRANSFER_CANCELLED_BY_OFFICE_KEY)

    # The outlet card families — the twin of
    # `staff_bot/i18n.py::_add_dynamic_family_keys`. The stage/type tuples
    # mirror `business_app/models/sales.py::OUTLET_STAGES / OUTLET_TYPES`;
    # keep the two sides in step, exactly as the delivery statuses above.
    for stage in ("prospect", "trial", "activation_requested", "active", "at_risk", "dormant", "lost"):
        keys.add(f"staff.sales.stage.{stage}")

    for outlet_type in ("grocery_store", "workplace", "individual"):
        keys.add(f"staff.sales.type.{outlet_type}")

    for scope in ("due", "prospects", "all"):
        keys.add(f"staff.sales.list.title_{scope}")

    # The visit conversation's four picker families. These tuples are a COPY
    # of `staff_bot/keyboards/sales.py`'s VISIT_OUTCOMES / NO_ORDER_REASONS /
    # PAY_METHODS / NEXT_VISIT_CHOICES, because this script must keep running
    # inside the business_app container, which has no `staff_bot/` tree to
    # import from (see `_add_curated_keys`). The copy is pinned by
    # `tests/unit/test_sales_visit_bot_plumbing.py::
    # test_the_seed_scripts_hand_written_tuples_match_the_keyboard_constants`,
    # so a value added there and forgotten here fails a test instead of
    # shipping a key tail to an agent.
    for outcome in ("order_placed", "no_order", "closed", "owner_absent", "refused"):
        keys.add(f"staff.sales.visit.outcome.{outcome}")

    for reason in ("sufficient_stock", "cash_issue", "price", "competitor", "other"):
        keys.add(f"staff.sales.visit.reason.{reason}")

    for method in ("cash", "business_account"):
        keys.add(f"staff.sales.visit.pay.{method}")

    for choice in ("3", "7", "14", "30", "none"):
        keys.add(f"staff.sales.visit.next.{choice}")

    for kind in ("storefront", "shelf", "other"):
        keys.add(f"staff.sales.visit.photo_kind.{kind}")

    for period in ("today", "week", "month"):
        keys.add(f"staff.sales.stats.period_{period}")

    # My earnings (compensation spec §8.4): the twin of `staff_bot/i18n.py::
    # _add_dynamic_family_keys`. Unlike the visit tuples above these are importable here,
    # because they live in `shared/`, so both registries loop the same tuples.
    for status in SALES_PAY_PERIOD_STATUSES:
        keys.add(f"staff.sales.earnings.status.{status}")

    for kind in SALES_PAY_LEDGER_KINDS:
        keys.add(f"staff.sales.earnings.kind.{kind}")

    for waiting in SALES_PAY_PIPELINE_WAITING:
        keys.add(f"staff.sales.earnings.waiting.{waiting}")

    for status in SALES_PAY_PENALTY_STATUSES:
        keys.add(f"staff.sales.earnings.penalty_status.{status}")

    for cause in SALES_PAY_REVERSAL_CAUSES + SALES_PAY_DIFFERENCE_CAUSES:
        keys.add(f"staff.sales.earnings.cause.{cause}")

    # Delivery statuses — derived from the ENUM, never a hand-written tuple.
    # A hardcoded six-status list here (and the twin in
    # staff_bot/i18n.py::_add_dynamic_family_keys) is what hid
    # `staff.delivery.status.cancelled` from both the seeder and /health while
    # every active-delivery card rendered it as the English word "Cancelled".
    for status in DeliveryStatus:
        keys.add(f"staff.delivery.status.{status.value}")

    # Backend-supplied statuses the bot displays verbatim.
    for status in DriverCashSessionStatus:
        keys.add(f"staff.delivery.cash_session_status.{status.value}")

    for status in DriverBottleSessionStatus:
        keys.add(f"staff.delivery.bottle_session_status.{status.value}")

    for flag in RECONCILIATION_RISK_FLAGS:
        keys.add(f"staff.delivery.risk_flag.{flag}")

    # Failure reasons
    for reason in FAILED_DELIVERY_REASONS:
        keys.add(f"staff.delivery.reason.{reason}")

    # Payment labels
    for payment in PaymentMethod:
        keys.add(f"staff.delivery.payment.{payment.value}")
        keys.add(f"staff.operator.payment_{payment.value}")

    # Order status labels (operator order-pool details)
    for status in OrderStatus:
        keys.add(f"staff.order.status.{status.value}")

    # Driver-expense category labels, from the shared tuple the claim table's CHECK uses
    for category in DRIVER_EXPENSE_CATEGORIES:
        keys.add(f"staff.expense.category.{category}")

    for status in DRIVER_EXPENSE_STATUSES:
        keys.add(f"staff.expense.status.{status}")


def _add_curated_keys(keys: Set[str]) -> None:
    """
    Add all curated key catalogs.

    This makes seeding deterministic even when staff_bot source files are not
    available in the current runtime (e.g. business_app container).
    """
    keys.update(STAFF_TRANSLATIONS.keys())
    keys.update(EXTRA_TRANSLATIONS.keys())

    for suffix in DELIVERY_TEXT_TRANSLATIONS.keys():
        keys.add(f"staff.delivery.{suffix}")

    for suffix in OPERATOR_TEXT_TRANSLATIONS.keys():
        keys.add(f"staff.operator.{suffix}")

    for suffix in SALES_TEXT_TRANSLATIONS.keys():
        keys.add(f"staff.sales.{suffix}")


def _auto_family_translation(key: str, language: str) -> Optional[str]:
    """Resolve known dynamic key families."""
    extra = EXTRA_TRANSLATIONS.get(key, {})
    if language in extra:
        return extra[language]
    if "en" in extra:
        return extra["en"]

    if key.startswith("staff.delivery."):
        suffix = key.split("staff.delivery.", 1)[1]
        if suffix in DELIVERY_TEXT_TRANSLATIONS:
            scoped = DELIVERY_TEXT_TRANSLATIONS[suffix]
            if language in scoped:
                return scoped[language]
            if "en" in scoped:
                return scoped["en"]

    if key.startswith("staff.operator."):
        suffix = key.split("staff.operator.", 1)[1]
        if suffix in OPERATOR_TEXT_TRANSLATIONS:
            scoped = OPERATOR_TEXT_TRANSLATIONS[suffix]
            if language in scoped:
                return scoped[language]
            if "en" in scoped:
                return scoped["en"]

    if key.startswith("staff.sales."):
        suffix = key.split("staff.sales.", 1)[1]
        if suffix in SALES_TEXT_TRANSLATIONS:
            scoped = SALES_TEXT_TRANSLATIONS[suffix]
            if language in scoped:
                return scoped[language]
            if "en" in scoped:
                return scoped["en"]

    if key.startswith("staff.role."):
        role = key.rsplit(".", 1)[-1]
        return ROLE_TRANSLATIONS.get(role, {}).get(language)

    if key.startswith("staff.delivery.status."):
        status = key.rsplit(".", 1)[-1]
        return DELIVERY_STATUS_TRANSLATIONS.get(status, {}).get(language)

    if key.startswith("staff.delivery.cash_session_status."):
        status = key.rsplit(".", 1)[-1]
        return CASH_SESSION_STATUS_TRANSLATIONS.get(status, {}).get(language)

    if key.startswith("staff.delivery.bottle_session_status."):
        status = key.rsplit(".", 1)[-1]
        return BOTTLE_SESSION_STATUS_TRANSLATIONS.get(status, {}).get(language)

    if key.startswith("staff.delivery.risk_flag."):
        flag = key.rsplit(".", 1)[-1]
        return RISK_FLAG_TRANSLATIONS.get(flag, {}).get(language)

    if key.startswith("staff.delivery.reason."):
        reason = key.rsplit(".", 1)[-1]
        return FAILED_REASON_TRANSLATIONS.get(reason, {}).get(language)

    if key.startswith("staff.delivery.payment."):
        payment = key.rsplit(".", 1)[-1]
        return PAYMENT_TRANSLATIONS.get(payment, {}).get(language)

    if key.startswith("staff.operator.payment_"):
        payment = key.split("staff.operator.payment_", 1)[1]
        return PAYMENT_TRANSLATIONS.get(payment, {}).get(language)

    if key.startswith("staff.order.status."):
        status = key.rsplit(".", 1)[-1]
        return ORDER_STATUS_TRANSLATIONS.get(status, {}).get(language)

    if key.startswith("staff.expense.category."):
        category = key.rsplit(".", 1)[-1]
        return DRIVER_EXPENSE_CATEGORY_TRANSLATIONS.get(category, {}).get(language)

    if key.startswith("staff.expense.status."):
        status = key.rsplit(".", 1)[-1]
        return DRIVER_EXPENSE_STATUS_TRANSLATIONS.get(status, {}).get(language)

    return None


def _humanize_key(key: str, language: str) -> str:
    """Convert key tail into a readable fallback phrase with light localization."""
    tail = key.split("staff.", 1)[-1] if key.startswith("staff.") else key
    tokens = [token for token in re.split(r"[._]", tail) if token]

    if language in TOKEN_TRANSLATIONS:
        translated_tokens = [TOKEN_TRANSLATIONS[language].get(token, token) for token in tokens]
    else:
        translated_tokens = tokens

    phrase = " ".join(translated_tokens).strip()
    if not phrase:
        return key
    return phrase[0].upper() + phrase[1:]


def _curated_value(key: str, language: str) -> Optional[str]:
    """Resolve from the curated map / dynamic families ONLY.

    Returns None for a key this script has no opinion about — the caller must
    then decide between "invent a humanised placeholder" (fine for a row that
    does not exist yet) and "leave the existing row alone" (mandatory: another
    seed owns it).
    """
    curated = STAFF_TRANSLATIONS.get(key, {})
    if language in curated:
        return curated[language]
    if "en" in curated:
        return curated["en"]

    dynamic_value = _auto_family_translation(key, language)
    if dynamic_value:
        return dynamic_value

    return None


def _resolve_value(key: str, language: str) -> str:
    """Resolve translation value from curated map, dynamic families, or fallback."""
    value = _curated_value(key, language)
    if value:
        return value

    # Fallback for uncatalogued keys.
    return _humanize_key(key, language)


def _validate_russian_translations(keys: Set[str]) -> None:
    """
    Ensure generated RU translations are readable Cyrillic text.
    Allows placeholders and known Latin brand tokens only.
    """
    invalid: list[tuple[str, str]] = []

    for key in sorted(keys):
        value = _resolve_value(key, "ru")
        # HTML is markup, not copy. `<b>` used to contribute two Latin letters to
        # every value that carried it, which is why the notify rows that ship HTML
        # were kept outside every caller of this validator — a gap, not a licence.
        # Placeholders are already stripped below for the same reason.
        countable = re.sub(r"<[^>]+>", "", value)
        normalized = re.sub(r"\{[^{}]+\}", "", countable)
        for token in RU_ALLOWED_LATIN_TOKENS:
            normalized = re.sub(re.escape(token), "", normalized, flags=re.IGNORECASE)

        if re.search(r"[A-Za-z]", normalized):
            invalid.append((key, value))

    if invalid:
        preview = "\n".join(f"  - {key}: {value}" for key, value in invalid[:15])
        raise ValueError(
            "Russian translation quality check failed: Latin transliteration detected.\n"
            f"{preview}\n"
            f"Total invalid RU values: {len(invalid)}"
        )


def collect_keys(repo_root: Path) -> Set[str]:
    """Every `staff.*` key this script is responsible for."""
    keys = _extract_literal_keys(repo_root)
    _add_dynamic_keys(keys)
    _add_curated_keys(keys)
    return keys


def seed_translations(keys: Set[str]) -> Dict[str, int]:
    """Upsert `keys` x LANGUAGES into category='staff_bot'. Requires an app context.

    ABSENT-ONLY for uncurated keys. ``_extract_literal_keys`` scans
    ``staff_bot/**/*.py``, so it picks up keys that a *different*, curated seed
    owns (e.g. the eight place-group strings in
    scripts/seed_place_group_staff_translations.py). For those,
    ``_curated_value`` returns None and the only value this script could write
    is ``_humanize_key`` guesswork — which would silently replace
    "Bottles at this place across all members: {union}" with "Fine place union
    hint", dropping the placeholder in all three languages while staff_bot's
    /health stays green because the row still exists. So: humanise only when
    CREATING a row that does not exist yet; never overwrite one. Behaviour for
    curated keys is unchanged.
    """
    created = 0
    updated = 0
    skipped = 0

    for key in sorted(keys):
        for lang in LANGUAGES:
            existing = Translation.query.filter_by(key=key, language=lang).first()
            curated = _curated_value(key, lang)

            if existing is not None:
                if curated is None:
                    skipped += 1
                    continue
                existing.value = curated
                existing.category = "staff_bot"
                existing.is_active = True
                updated += 1
            else:
                db.session.add(
                    Translation(
                        key=key,
                        language=lang,
                        value=curated if curated else _humanize_key(key, lang),
                        category="staff_bot",
                        is_active=True,
                    )
                )
                created += 1

    db.session.commit()
    return {"keys": len(keys), "created": created, "updated": updated, "skipped": skipped}


def _repo_root() -> Path:
    """Where to look for ``staff_bot/`` — tolerant of being piped over stdin.

    ``scripts/`` is NOT volume-mounted, so the ONLY documented way to run this is
        docker compose exec -T business_app python - < scripts/seed_staff_translations.py
    and under ``python -`` there is no ``__file__`` at all: reading it raised
    ``NameError`` before a single row was written, which made the sole documented
    deploy path a no-op.

    The fallback is safe rather than lucky. ``Path.cwd()`` is the container's
    WORKDIR ``/app``, which has no ``staff_bot/`` tree; ``_extract_literal_keys``
    rglobs a non-existent directory, which yields nothing instead of raising, so
    the key set degrades to ``_add_curated_keys`` alone. That degradation is the
    documented, pinned behaviour — see
    ``tests/unit/test_staff_translation_seed_script_regressions.py::test_seed_script_adds_curated_keys``
    ("prevents partial seeding when staff_bot source directory is unavailable in
    the runtime container"). Run from a checkout instead and ``__file__`` is
    defined, so the full source scan still happens.
    """
    if "__file__" in globals():
        return Path(__file__).resolve().parents[1]
    return Path.cwd()


# Keys the driver's trip copy no longer reads (Task 14, B32): the load and warehouse-return recorded screens went
# with the per-product picker. Their rows are removed from every language so the table does not keep dead copy.
RETIRED_KEYS = (
    "staff.delivery.bottles_loaded_recorded",
    "staff.delivery.bottles_returned_wh_recorded",
    # Driver messages the backend no longer sends (owner, 2026-12-11): assigned, reassigned, unassigned,
    # rescheduled, and the sounded route-change alert. The route card refreshes silently instead.
    "staff.notification.order_assigned",
    "staff.notification.order_reassigned_from",
    "staff.notification.order_unassigned",
    "staff.notification.order_rescheduled",
    "staff.route.head_changed_alert",
)


def _delete_retired_keys() -> int:
    """Delete the ``translations`` rows of ``RETIRED_KEYS`` (every language); print each key and its row count.

    Needs an app context. Returns the number of rows removed.
    """
    total = 0
    for key in RETIRED_KEYS:
        removed = Translation.query.filter_by(key=key).delete(synchronize_session=False)
        print(f"Retired staff translation removed: {key} rows={removed}")
        total += removed
    db.session.commit()
    return total


def main() -> int:
    app = create_app()
    repo_root = _repo_root()

    with app.app_context():
        keys = collect_keys(repo_root)
        # _validate_russian_translations(keys)

        stats = seed_translations(keys)
        _delete_retired_keys()

        print(
            f"Staff translations seeded: keys={stats['keys']}, "
            f"created={stats['created']}, updated={stats['updated']}, "
            f"skipped_uncurated={stats['skipped']}"
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
