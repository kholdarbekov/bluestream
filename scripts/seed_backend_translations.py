#!/usr/bin/env python3
"""
Seed Backend Translation Keys

This script populates the database with core translation keys for:
- API response messages (auth, orders, products, payments, etc.)
- Common error messages
- Validation messages
- Success messages

Based on the I18N Implementation Plan Phase 2
"""

import re
import sys
import os

# Add parent directory to path
sys.path.insert(0, '/app')

from business_app import create_app, db
from business_app.models.translation import Translation

# Translation key structure: {category}.{subcategory}.{identifier}
# Categories: api.*, error.*, success.*, validation.*

BACKEND_TRANSLATIONS = {
    # ============================================================================
    # API - Authentication (api.auth.*)
    # ============================================================================
    'api.auth.registration_successful': {
        'en': 'Registration successful',
        'uz': 'Ro\'yxatdan o\'tish muvaffaqiyatli',
        'ru': 'Регистрация успешна'
    },
    'api.auth.login_successful': {
        'en': 'Login successful',
        'uz': 'Kirish muvaffaqiyatli',
        'ru': 'Вход выполнен успешно'
    },
    'api.auth.logout_successful': {
        'en': 'Logout successful',
        'uz': 'Chiqish muvaffaqiyatli',
        'ru': 'Выход выполнен успешно'
    },
    'api.auth.invalid_credentials': {
        'en': 'Invalid email or password',
        'uz': "Noto‘g‘ri email yoki parol",
        'ru': 'Неверный email или пароль'
    },
    'api.auth.account_locked': {
        'en': 'Account has been locked due to too many failed login attempts',
        'uz': "Hisob ko‘p marta noto‘g‘ri kirishlar tufayli bloklangan",
        'ru': 'Аккаунт заблокирован из-за множества неудачных попыток входа'
    },
    'api.auth.email_already_exists': {
        'en': 'Email already registered',
        'uz': "Email allaqachon ro‘yxatdan o‘tgan",
        'ru': 'Email уже зарегистрирован'
    },
    'api.auth.token_expired': {
        'en': 'Session expired, please login again',
        'uz': 'Sessiya tugadi, qaytadan kiring',
        'ru': 'Сессия истекла, пожалуйста, войдите снова'
    },
    'api.auth.token_invalid': {
        'en': 'Invalid authentication token',
        'uz': 'Noto\'g\'ri autentifikatsiya tokeni',
        'ru': 'Недействительный токен аутентификации'
    },
    'api.auth.unauthorized': {
        'en': 'Authentication required',
        'uz': 'Autentifikatsiya talab qilinadi',
        'ru': 'Требуется аутентификация'
    },
    'api.auth.phone_verified': {
        'en': 'Phone number verified successfully',
        'uz': 'Telefon raqami muvaffaqiyatli tasdiqlandi',
        'ru': 'Номер телефона успешно подтвержден'
    },
    'api.auth.otp_sent': {
        'en': 'Verification code sent',
        'uz': 'Tasdiqlash kodi yuborildi',
        'ru': 'Код подтверждения отправлен'
    },
    'api.auth.otp_resent': {
        'en': 'Verification code resent',
        'uz': 'Tasdiqlash kodi qayta yuborildi',
        'ru': 'Код подтверждения отправлен повторно'
    },
    'api.auth.otp_invalid': {
        'en': 'Invalid verification code',
        'uz': 'Noto\'g\'ri tasdiqlash kodi',
        'ru': 'Неверный код подтверждения'
    },
    'api.auth.otp_expired': {
        'en': 'Verification code has expired. Please request a new one.',
        'uz': 'Tasdiqlash kodi muddati tugagan. Iltimos, yangisini so\'rang.',
        'ru': 'Срок действия кода подтверждения истёк. Пожалуйста, запросите новый.'
    },
    # POST /auth/send-otp's 429 RESEND_COOLDOWN: the code this number holds is still valid (owner 2026-11-14, a new
    # code only once it expires). data.resend_available_in carries the seconds; the website page words it itself.
    'api.auth.otp_resend_wait': {
        'en': 'The code we already sent to this number still works — enter it. A new one can be sent once it expires.',
        'uz': 'Bu raqamga yuborgan kodimiz hali amal qiladi — uni kiriting. Muddati tugagach, yangisini yuborish mumkin.',
        'ru': 'Код, который мы уже отправили на этот номер, ещё действует — введите его. '
              'Новый можно получить, когда истечёт его срок.',
    },
    'api.auth.email_required_for_registration': {
        'en': 'Email is required for email registration. Use phone registration endpoints for phone-only signup.',
        'uz': 'Email orqali ro\'yxatdan o\'tish uchun email majburiy. Faqat telefon bilan ro\'yxatdan o\'tish uchun phone ro\'yxat endpointlaridan foydalaning.',
        'ru': 'Для регистрации по email требуется email. Для регистрации только по телефону используйте phone endpoint-ы.'
    },
    'api.auth.token_refreshed_successfully': {
        'en': 'Token refreshed successfully',
        'uz': 'Token muvaffaqiyatli yangilandi',
        'ru': 'Токен успешно обновлен'
    },
    'api.auth.address_not_found': {
        'en': 'Address not found',
        'uz': 'Manzil topilmadi',
        'ru': 'Адрес не найден'
    },
    'api.auth.address_updated_successfully': {
        'en': 'Address updated successfully',
        'uz': 'Manzil muvaffaqiyatli yangilandi',
        'ru': 'Адрес успешно обновлен'
    },
    'api.auth.phone_available': {
        'en': 'Phone number is available',
        'uz': 'Telefon raqami bo\'sh',
        'ru': 'Номер телефона доступен'
    },
    'api.auth.phone_already_registered': {
        'en': 'Phone number already registered',
        'uz': "Telefon raqami allaqachon ro‘yxatdan o‘tgan",
        'ru': 'Номер телефона уже зарегистрирован'
    },
    'api.auth.telegram_user_not_found': {
        'en': 'Telegram user not found',
        'uz': 'Telegram foydalanuvchisi topilmadi',
        'ru': 'Пользователь Telegram не найден'
    },
    'api.auth.phone_account_not_found': {
        'en': 'No account found with this phone',
        'uz': 'Bu telefon raqami bilan akkaunt topilmadi',
        'ru': 'Аккаунт с этим номером телефона не найден'
    },
    'api.auth.phone_already_linked_to_telegram': {
        'en': 'This phone is already linked to another Telegram account',
        'uz': 'Bu telefon raqami boshqa Telegram akkauntiga allaqachon bog\'langan',
        'ru': 'Этот номер телефона уже привязан к другому Telegram-аккаунту'
    },
    'api.auth.phone_account_inactive': {
        'en': 'The account with this phone is not active',
        'uz': 'Bu telefon raqami bilan akkaunt faol emas',
        'ru': 'Аккаунт с этим номером телефона не активен'
    },
    'api.auth.otp_sent_success': {
        'en': 'OTP sent successfully',
        'uz': 'OTP muvaffaqiyatli yuborildi',
        'ru': 'OTP успешно отправлен'
    },
    'api.auth.otp_send_failed': {
        'en': 'Failed to send OTP',
        'uz': 'OTP yuborib bo‘lmadi',
        'ru': 'Не удалось отправить OTP'
    },
    'api.auth.pending_link_not_found': {
        'en': 'No pending link request found. Please start again.',
        'uz': 'Kutilayotgan bog\'lash so\'rovi topilmadi. Iltimos, qaytadan boshlang.',
        'ru': 'Ожидающий запрос на привязку не найден. Пожалуйста, начните заново.'
    },
    'api.auth.link_otp_invalid': {
        'en': 'Invalid OTP. Please try again.',
        'uz': 'Noto\'g\'ri OTP. Iltimos, qayta urinib ko\'ring.',
        'ru': 'Неверный OTP. Пожалуйста, попробуйте снова.'
    },
    'api.auth.web_account_not_found': {
        'en': 'Web account not found',
        'uz': 'Veb akkaunt topilmadi',
        'ru': 'Веб-аккаунт не найден'
    },
    'api.auth.accounts_linking_failed': {
        'en': 'Failed to link accounts',
        'uz': 'Akkauntlarni bog\'lab bo\'lmadi',
        'ru': 'Не удалось связать аккаунты'
    },
    'api.auth.accounts_linked_successfully': {
        'en': 'Accounts linked successfully!',
        'uz': 'Akkauntlar muvaffaqiyatli bog\'landi!',
        'ru': 'Аккаунты успешно связаны!'
    },
    'api.auth.link_with_existing_description': {
        'en': 'Link Telegram with existing account',
        'uz': 'Telegramni mavjud akkaunt bilan bog\'lash',
        'ru': 'Связать Telegram с существующим аккаунтом'
    },
    'api.auth.telegram_auth_instruction_open': {
        'en': 'Open Telegram using this link: {link}',
        'uz': 'Telegramni ushbu havola orqali oching: {link}',
        'ru': 'Откройте Telegram по этой ссылке: {link}'
    },
    'api.auth.telegram_auth_instruction_manual': {
        'en': 'Or open @{bot_username} and send: /start auth_{auth_code}',
        'uz': 'Yoki @{bot_username} ni ochib quyidagini yuboring: /start auth_{auth_code}',
        'ru': 'Или откройте @{bot_username} и отправьте: /start auth_{auth_code}'
    },
    'api.auth.telegram_auth_instruction_auto_link': {
        'en': 'Your accounts will be linked automatically.',
        'uz': 'Akkauntlaringiz avtomatik ravishda bog\'lanadi.',
        'ru': 'Ваши аккаунты будут связаны автоматически.'
    },
    'api.auth.web_auth_instruction_open': {
        'en': 'Open the web app using this link: {link}',
        'uz': 'Veb ilovani ushbu havola orqali oching: {link}',
        'ru': 'Откройте веб-приложение по этой ссылке: {link}'
    },
    'api.auth.web_auth_instruction_auto_login': {
        'en': 'You will be logged in automatically.',
        'uz': 'Siz avtomatik tizimga kirasiz.',
        'ru': 'Вы будете автоматически авторизованы.'
    },
    'api.auth.web_auth_instruction_expiry': {
        'en': 'This link expires in {minutes} minutes for security.',
        'uz': 'Xavfsizlik uchun ushbu havola {minutes} daqiqada tugaydi.',
        'ru': 'По соображениям безопасности эта ссылка истекает через {minutes} минут.'
    },
    'api.auth.error.auth_code_failed': {
        'en': 'Failed to generate authentication code',
        'uz': 'Autentifikatsiya kodini yaratib bo\'lmadi',
        'ru': 'Не удалось создать код аутентификации'
    },
    'api.auth.error.web_token_failed': {
        'en': 'Failed to generate web authentication token',
        'uz': 'Veb autentifikatsiya tokenini yaratib bo\'lmadi',
        'ru': 'Не удалось создать токен веб-аутентификации'
    },
    'address_added_successfully': {
        'en': 'Address added successfully',
        'uz': 'Manzil muvaffaqiyatli qo\'shildi',
        'ru': 'Адрес успешно добавлен'
    },
    'profile_updated_successfully': {
        'en': 'Profile updated successfully',
        'uz': 'Profil muvaffaqiyatli yangilandi',
        'ru': 'Профиль успешно обновлен'
    },
    'use_change_phone_endpoint': {
        'en': 'To update your phone number, use the /change-phone endpoint.',
        'uz': 'Telefon raqamingizni yangilash uchun /change-phone endpointidan foydalaning.',
        'ru': 'Чтобы обновить номер телефона, используйте endpoint /change-phone.'
    },
    'user_not_found': {
        'en': 'User not found',
        'uz': 'Foydalanuvchi topilmadi',
        'ru': 'Пользователь не найден'
    },

    # ============================================================================
    # SMS Templates (sms.*)
    # ============================================================================
    # SMS is OTP-only, and the sendable texts live in
    # business_app/services/notification_service.py::OTP_SMS_TEMPLATES — NOT
    # here. That is deliberate: these rows are admin-editable, and Eskiz
    # rejects any text it has not moderated, so a well-meaning edit here would
    # break OTP delivery entirely. These rows are kept only so the strings are
    # visible/translatable in the admin console; they must stay byte-identical
    # to the moderated originals.
    'sms.verification.otp': {
        'en': 'Code to verify your phone number on the Aqua Element platform: {otp_code}',
        'uz': 'Aqua Element platformasida telefon raqamingizni tasdiqlash uchun kod: {otp_code}',
        'ru': 'Kod dlya podtverjdeniya vashego nomera telefona na platforme Aqua Element: {otp_code}'
    },

    # ============================================================================
    # API - Orders (api.orders.*)
    # ============================================================================
    'api.orders.created': {
        'en': 'Order created successfully',
        'uz': 'Buyurtma muvaffaqiyatli yaratildi',
        'ru': 'Заказ успешно создан'
    },
    'api.orders.updated': {
        'en': 'Order updated successfully',
        'uz': 'Buyurtma muvaffaqiyatli yangilandi',
        'ru': 'Заказ успешно обновлен'
    },
    'api.orders.cancelled': {
        'en': 'Order cancelled successfully',
        'uz': 'Buyurtma muvaffaqiyatli bekor qilindi',
        'ru': 'Заказ успешно отменен'
    },
    'api.orders.not_found': {
        'en': 'Order not found',
        'uz': 'Buyurtma topilmadi',
        'ru': 'Заказ не найден'
    },
    'api.orders.cannot_cancel': {
        'en': 'Order cannot be cancelled at this stage',
        'uz': 'Bu bosqichda buyurtmani bekor qilib bo\'lmaydi',
        'ru': 'Заказ не может быть отменен на этом этапе'
    },
    # Customer self-cancel refusals, web wording (F5/F16 of
    # docs/superpowers/specs/2026-09-25-failed-delivery-awaits-new-date-design.md).
    # POST /orders/<id>/cancel renders api.orders.cancel_refused.<reason_code> and
    # fills {bot_url} from COMPANY_TELEGRAM_BOT_URL. The customer bot shows its own
    # telegram.orders.cancel_refused.* copy, picked by the same reason_code. Never a
    # phone number: customers are sent to the bot chat.
    # WITH_DRIVER: the driver has picked the order up (F5, amended 2026-10-21; owner-approved wording).
    'api.orders.cancel_refused.with_driver': {
        'en': 'The driver has already picked up your order and it\'s on its way, so it can\'t be '
              'cancelled here. If you need to change it, message us in our Telegram bot: {bot_url}',
        'uz': 'Haydovchi buyurtmangizni allaqachon olib ketdi, u yo\'lda, shuning uchun uni bu yerda '
              'bekor qilib bo\'lmaydi. Uni o\'zgartirish kerak bo\'lsa, Telegram botimizga yozing: {bot_url}',
        'ru': 'Водитель уже забрал ваш заказ, он в пути, поэтому отменить его здесь нельзя. '
              'Если нужно что-то изменить, напишите нам в Telegram-бот: {bot_url}'
    },
    # Never says a driver has the order: the delivery failed and a new date is being chosen.
    'api.orders.cancel_refused.awaiting_new_date': {
        'en': 'Your delivery didn\'t go through and we\'re choosing a new date, so the order '
              'can\'t be cancelled here. If you need to change it, message us in our Telegram bot: {bot_url}',
        'uz': 'Yetkazib berish amalga oshmadi, biz yangi sanani belgilayapmiz, shuning uchun '
              'buyurtmani bu yerda bekor qilib bo\'lmaydi. Uni o\'zgartirish kerak bo\'lsa, '
              'Telegram botimizga yozing: {bot_url}',
        'ru': 'Доставка не состоялась, и мы подбираем новую дату, поэтому отменить заказ здесь '
              'нельзя. Если нужно его изменить, напишите нам в Telegram-бот: {bot_url}'
    },
    'api.orders.cancel_refused.paid': {
        'en': 'This order is already paid, so it can\'t be cancelled here. '
              'Message us in our Telegram bot: {bot_url}',
        'uz': 'Bu buyurtma allaqachon to\'langan, shuning uchun uni bu yerda bekor qilib '
              'bo\'lmaydi. Telegram botimizga yozing: {bot_url}',
        'ru': 'Этот заказ уже оплачен, поэтому отменить его здесь нельзя. '
              'Напишите нам в Telegram-бот: {bot_url}'
    },
    # PAID, on a Bank Transfer order: the company's contract covers it, no money has arrived (owner, 2026-12-22).
    # uz/ru: NATIVE-READ.
    'api.orders.cancel_refused.on_contract': {
        'en': 'This order is covered by your company\'s contract, so it can\'t be cancelled here. '
              'Message us in our Telegram bot: {bot_url}',
        'uz': 'Bu buyurtma kompaniyangiz shartnomasi bo\'yicha rasmiylashtirilgan, shuning uchun uni bu yerda '
              'bekor qilib bo\'lmaydi. Telegram botimizga yozing: {bot_url}',
        'ru': 'Этот заказ оформлен по договору вашей компании, поэтому отменить его здесь нельзя. '
              'Напишите нам в Telegram-бот: {bot_url}'
    },
    'api.orders.cancel_refused.not_cancellable': {
        'en': 'This order can no longer be cancelled. If you have a question about it, '
              'message us in our Telegram bot: {bot_url}',
        'uz': 'Bu buyurtmani endi bekor qilib bo\'lmaydi. Savolingiz bo\'lsa, '
              'Telegram botimizga yozing: {bot_url}',
        'ru': 'Этот заказ больше нельзя отменить. Если у вас есть вопрос, '
              'напишите нам в Telegram-бот: {bot_url}'
    },
    'api.orders.tax_committee_unavailable': {
        'en': 'Tax authority system (Asl belgisi) is temporarily unavailable. Please try again or choose cash payment.',
        'uz': '«Asl belgisi» tizimi hozirda mavjud emas. Iltimos, qayta urinib ko\'ring yoki naqd to\'lovni tanlang.',
        'ru': 'Система «Asl belgisi» временно недоступна. Попробуйте снова или выберите оплату наличными.'
    },
    'api.orders.retrieved': {
        'en': 'Order retrieved successfully',
        'uz': 'Buyurtma muvaffaqiyatli olindi',
        'ru': 'Заказ успешно получен'
    },
    'api.orders.list_retrieved': {
        'en': 'Orders retrieved successfully',
        'uz': 'Buyurtmalar muvaffaqiyatli olindi',
        'ru': 'Заказы успешно получены'
    },
    'api.orders.statuses_retrieved': {
        'en': 'Order statuses retrieved successfully',
        'uz': 'Buyurtma holatlari muvaffaqiyatli olindi',
        'ru': 'Статусы заказов успешно получены'
    },
    'api.orders.error.invalid_request_data': {
        'en': 'Invalid order request data',
        'uz': 'Buyurtma so\'rovi ma\'lumotlari noto\'g\'ri',
        'ru': 'Некорректные данные запроса заказа'
    },
    # ---- Admin order edit (ORDER_EDITED notification) ----
    'api.orders.edited.subject': {
        'en': 'Your order was updated',
        'uz': 'Buyurtmangiz yangilandi',
        'ru': 'Ваш заказ обновлён'
    },
    'api.orders.edited.body': {
        'en': 'Order {order_number} was updated by our team. New total: {order_total} so\'m.',
        'uz': 'Buyurtma {order_number} bizning jamoamiz tomonidan yangilandi. Yangi jami: {order_total} so\'m.',
        'ru': 'Заказ {order_number} был обновлён нашей командой. Новая сумма: {order_total} сум.'
    },
    'api.orders.edited.body_with_reason': {
        'en': 'Order {order_number} was updated. Reason: {reason}. New total: {order_total} UZS.',
        'uz': 'Buyurtma {order_number} yangilandi. Sabab: {reason}. Yangi jami: {order_total} so\'m.',
        'ru': 'Заказ {order_number} был обновлён. Причина: {reason}. Новая сумма: {order_total} сум.'
    },
    # The edit's own sentences (owner rule 4, plan 2026-12-03-b4-rework Task 18), assembled by
    # NotificationService.send_order_edited_notification: what was added, the extra, what the balance covered.
    'api.orders.edited.added_line': {
        'en': '{quantity} × {product}',
        'uz': '{quantity} × {product}',  # NATIVE-READ
        'ru': '{quantity} × {product}',  # NATIVE-READ
    },
    'api.orders.edited.added': {
        'en': 'We added {lines} to order #{order_number}.',
        'uz': '#{order_number} buyurtmangizga {lines} qo\'shdik.',  # NATIVE-READ
        'ru': 'Мы добавили {lines} в заказ #{order_number}.',  # NATIVE-READ
    },
    'api.orders.edited.extra_on_delivery': {
        'en': 'The extra {extra} so\'m is paid on delivery.',
        'uz': 'Qo\'shimcha {extra} so\'m yetkazib berishda to\'lanadi.',  # NATIVE-READ
        'ru': 'Доплата {extra} сум оплачивается при доставке.',  # NATIVE-READ
    },
    'api.orders.edited.extra_due': {
        'en': 'The extra {extra} so\'m is still to pay.',
        'uz': 'Qo\'shimcha {extra} so\'m hali to\'lanishi kerak.',  # NATIVE-READ
        'ru': 'Доплата {extra} сум ещё к оплате.',  # NATIVE-READ
    },
    'api.orders.edited.total_left_on_delivery': {
        'en': 'In total {to_pay} so\'m is left to pay on delivery.',
        'uz': 'Jami {to_pay} so\'m yetkazib berishda to\'lanadi.',  # NATIVE-READ
        'ru': 'Всего при доставке к оплате {to_pay} сум.',  # NATIVE-READ
    },
    'api.orders.edited.total_left_due': {
        'en': 'In total {to_pay} so\'m is still to pay.',
        'uz': 'Jami yana {to_pay} so\'m to\'lanishi kerak.',  # NATIVE-READ
        'ru': 'Всего к оплате осталось {to_pay} сум.',  # NATIVE-READ
    },
    'api.orders.edited.covered_all': {
        'en': 'We covered it from your balance; your balance is now {balance} so\'m.',
        'uz': 'Uni balansingizdan qopladik; balansingizda endi {balance} so\'m.',  # NATIVE-READ
        'ru': 'Мы оплатили её с вашего баланса; на балансе теперь {balance} сум.',  # NATIVE-READ
    },
    'api.orders.edited.covered_amount': {
        'en': 'We covered {covered} so\'m from your balance; your balance is now {balance} so\'m.',
        'uz': 'Balansingizdan {covered} so\'m qopladik; balansingizda endi {balance} so\'m.',  # NATIVE-READ
        'ru': 'Мы оплатили {covered} сум с вашего баланса; на балансе теперь {balance} сум.',  # NATIVE-READ
    },
    'api.orders.edited.covered_part_on_delivery': {
        'en': 'We covered {covered} so\'m from your balance; your balance is now {balance} so\'m, '
              'and {to_pay} so\'m is left to pay on delivery.',
        'uz': 'Balansingizdan {covered} so\'m qopladik; balansingizda endi {balance} so\'m, '  # NATIVE-READ
              'yetkazib berishda {to_pay} so\'m to\'lanadi.',
        'ru': 'Мы оплатили {covered} сум с вашего баланса; на балансе теперь {balance} сум, '  # NATIVE-READ
              'а {to_pay} сум оплачивается при доставке.',
    },
    'api.orders.edited.covered_part_due': {
        'en': 'We covered {covered} so\'m from your balance; your balance is now {balance} so\'m, '
              'and {to_pay} so\'m is still to pay.',
        'uz': 'Balansingizdan {covered} so\'m qopladik; balansingizda endi {balance} so\'m, '  # NATIVE-READ
              'yana {to_pay} so\'m to\'lanishi kerak.',
        'ru': 'Мы оплатили {covered} сум с вашего баланса; на балансе теперь {balance} сум, '  # NATIVE-READ
              'к оплате осталось {to_pay} сум.',
    },
    'api.orders.edit_window_expired': {
        'en': 'Order edit window has expired',
        'uz': 'Buyurtmani tahrirlash muddati tugagan',
        'ru': 'Срок редактирования заказа истёк'
    },
    'api.orders.card_paid_decrease_creates_prepayment': {
        'en': 'Card-paid order decrease: card will NOT be refunded; the reduced amount becomes customer prepayment credit (usable on future cash orders only)',
        'uz': 'Karta bilan to\'langan buyurtmani kamaytirish: karta qaytarilmaydi; kamaytirilgan miqdor mijozning oldindan to\'lov kreditiga aylanadi (faqat keyingi naqd buyurtmalar uchun)',
        'ru': 'Уменьшение заказа, оплаченного картой: возврат на карту НЕ производится; сумма становится предоплатой клиента (можно использовать только на будущих заказах с наличной оплатой)'
    },
    'api.orders.card_paid_increase_requires_cash': {
        'en': 'Card-paid order increase: the additional amount must be collected in CASH via Personal Card Payment (card will not be re-charged)',
        'uz': 'Karta bilan to\'langan buyurtmani oshirish: qo\'shimcha miqdor NAQD pulda yig\'ilishi kerak (karta qayta yechilmaydi)',
        'ru': 'Увеличение заказа, оплаченного картой: дополнительная сумма должна быть собрана НАЛИЧНЫМИ (карта повторно не списывается)'
    },
    'api.orders.marking_codes_preserved': {
        'en': 'Marking codes will be preserved; the value of the removed quantity goes to customer prepayment',
        'uz': 'Markirovka kodlari saqlanib qoladi; olib tashlangan miqdorning qiymati mijozning oldindan to\'lov hisobiga o\'tadi',
        'ru': 'Маркировочные коды сохраняются; стоимость убранного количества зачисляется в предоплату клиента'
    },
    'api.orders.confirmed': {
        'en': 'Order confirmed',
        'uz': 'Buyurtma tasdiqlandi',
        'ru': 'Заказ подтвержден'
    },
    'api.orders.delivered': {
        'en': 'Order delivered',
        'uz': 'Buyurtma yetkazildi',
        'ru': 'Заказ доставлен'
    },
    'api.orders.error.business_account_entity_only': {
        'en': 'Business Account payment is only available for entity customers.',
        'uz': 'Business Account to\'lov usuli faqat yuridik mijozlar uchun mavjud.',
        'ru': 'Способ оплаты Business Account доступен только для юридических клиентов.'
    },
    'api.orders.error.business_account_contract_required': {
        'en': 'Business Account payment requires an active corporate contract that covers at least one order item.',
        'uz': 'Business Account to\'lovi uchun buyurtmadagi kamida bitta mahsulotni qamrab oluvchi faol korporativ shartnoma kerak.',
        'ru': 'Для оплаты через Business Account нужен активный корпоративный договор, покрывающий хотя бы одну позицию заказа.'
    },
    'api.orders.error.business_account_all_items_must_be_contract_backed': {
        'en': 'Every order item must be covered by an active corporate contract for Business Account payment.',
        'uz': 'Business Account to\'lovi uchun buyurtmadagi barcha mahsulotlar faol korporativ shartnoma bilan qamrab olinishi kerak.',
        'ru': 'Для оплаты через Business Account все позиции заказа должны быть покрыты активным корпоративным договором.'
    },
    'api.orders.error.business_account_contract_line_invalid': {
        'en': 'One or more contract-backed order lines are invalid for Business Account payment.',
        'uz': 'Business Account to\'lovi uchun shartnomaga bog\'langan ayrim buyurtma satrlari yaroqsiz.',
        'ru': 'Одна или несколько контрактных позиций заказа недействительны для оплаты через Business Account.'
    },
    'api.orders.error.business_account_insufficient_prepayment': {
        'en': 'Corporate prepayment balance is insufficient for one or more order items.',
        'uz': 'Bir yoki bir nechta buyurtma mahsuloti uchun korporativ oldindan to\'lov qoldig\'i yetarli emas.',
        'ru': 'Корпоративного предоплаченного остатка недостаточно для одной или нескольких позиций заказа.'
    },
    'api.orders.error.business_account_grocery_disallowed': {
        'en': 'Business Account payment is not available for grocery store accounts.',
        'uz': 'Business Account to\'lov usuli oziq-ovqat do\'kon hisoblari uchun mavjud emas.',
        'ru': 'Способ оплаты Business Account недоступен для счетов продуктовых магазинов.'
    },
    'api.orders.error.business_account_workplace_only': {
        'en': 'Business Account payment is only available for workplace accounts.',
        'uz': 'Business Account to\'lov usuli faqat ish joyi hisoblari uchun mavjud.',
        'ru': 'Способ оплаты Business Account доступен только для счетов рабочих мест.'
    },
    # Contract ↔ address binding (spec 2026-12-07): a contract prices and pays only at the addresses it covers.
    'api.orders.error.business_account_address_not_covered': {
        'en': "Bank Transfer is available for deliveries to your company's contract address.",
        'uz': "Bank o'tkazmasi kompaniyangiz shartnomasidagi manzilga yetkazib berishda mavjud.",
        'ru': 'Банковский перевод доступен для доставки по адресу из договора вашей компании.',
    },
    'api.corporate.error.contract_address_overlap': {
        'en': 'This address is already covered by contract {contract_number} for an overlapping period.',
        'uz': "Bu manzil kesishuvchi davr uchun {contract_number} shartnomasiga allaqachon kiritilgan.",
        'ru': 'Этот адрес уже покрыт договором {contract_number} на пересекающийся период.',
    },
    'api.corporate.error.contract_address_foreign': {
        'en': "A contract can only cover its own customer's addresses.",
        'uz': "Shartnoma faqat o'z mijozining manzillarini qamrab oladi.",
        'ru': 'Договор может покрывать только адреса своего клиента.',
    },
    'api.corporate.error.contract_addresses_required': {
        'en': 'Choose the addresses this contract covers.',
        'uz': 'Shartnoma qamrab oladigan manzillarni tanlang.',
        'ru': 'Выберите адреса, которые покрывает договор.',
    },
    # Never says that the OTHER account is a staff account: its reader may be a customer.
    # Shown only at the sign-up phone-link step, where the bot has taken the keyboard down and a customer with no
    # phone has no main menu: it points to the chat (free text there reaches the Support Inbox), never to a button.
    'api.auth.error.merge_staff_account': {
        'en': "These two accounts can't be joined. Write to us right here in this chat and we'll help.",
        'uz': "Bu ikki hisobni birlashtirib bo'lmaydi. Shu chatga bizga yozing, yordam beramiz.",
        'ru': 'Эти два аккаунта нельзя объединить. Напишите нам прямо в этот чат, и мы поможем.',
    },
    'api.orders.error.ambiguous_contract_pricing': {
        'en': 'Ambiguous contract pricing for product {product_id}. Multiple active contracts match: {contract_numbers}',
        'uz': '{product_id} mahsulot uchun shartnoma narxi noaniq. Bir nechta faol shartnoma mos keldi: {contract_numbers}',
        'ru': 'Неоднозначная контрактная цена для товара {product_id}. Подходят несколько активных договоров: {contract_numbers}'
    },
    # The basket rule's refusal (spec 2026-11-18 §6.27 row 1, verbatim): perk-toned, never names a reason.
    'api.orders.error.payment_method_not_offered_for_items': {
        'en': 'Please choose another payment method for this order.',
        'uz': 'Bu buyurtma uchun boshqa to\'lov usulini tanlang.',  # NATIVE-READ
        'ru': 'Для этого заказа выберите другой способ оплаты.',  # NATIVE-READ
    },
    'api.orders.error.repeat_legacy_order_unsupported': {
        'en': 'This order can\'t be repeated. Please place a new order.',
        'uz': 'Bu buyurtmani takrorlab bo\'lmaydi. Iltimos, yangi buyurtma bering.',
        'ru': 'Этот заказ нельзя повторить. Пожалуйста, оформите новый заказ.'
    },

    # ============================================================================
    # API - Products (api.products.*)
    # ============================================================================
    'api.products.retrieved': {
        'en': 'Products retrieved successfully',
        'uz': 'Mahsulotlar muvaffaqiyatli olindi',
        'ru': 'Продукты успешно получены'
    },
    'api.products.not_found': {
        'en': 'Product not found',
        'uz': 'Mahsulot topilmadi',
        'ru': 'Продукт не найден'
    },
    'api.products.out_of_stock': {
        'en': 'Product is out of stock',
        'uz': 'Mahsulot tugagan',
        'ru': 'Товар закончился'
    },
    'api.products.added_to_cart': {
        'en': 'Product added to cart',
        'uz': 'Mahsulot savatchaga qo\'shildi',
        'ru': 'Товар добавлен в корзину'
    },

    # ============================================================================
    # API - Cart (api.cart.*)
    # ============================================================================
    'api.cart.cleared': {
        'en': 'Cart cleared successfully',
        'uz': 'Savat muvaffaqiyatli tozalandi',
        'ru': 'Корзина успешно очищена'
    },
    'api.cart.synchronized': {
        'en': 'Cart synchronized successfully',
        'uz': 'Savat muvaffaqiyatli sinxronlashtirildi',
        'ru': 'Корзина успешно синхронизирована'
    },
    'api.cart.error.items_must_be_list': {
        'en': 'Cart items must be a list',
        'uz': 'Savat elementlari ro\'yxat bo\'lishi kerak',
        'ru': 'Элементы корзины должны быть списком'
    },
    'api.products.insufficient_stock': {
        'en': 'Insufficient stock available',
        'uz': 'Yetarli miqdorda mahsulot yo\'q',
        'ru': 'Недостаточно товара на складе'
    },

    # ============================================================================
    # API - Payments (api.payments.*)
    # ============================================================================
    'api.payments.initiated': {
        'en': 'Payment initiated',
        'uz': 'To\'lov boshlandi',
        'ru': 'Платеж инициирован'
    },
    'api.payments.completed': {
        'en': 'Payment completed successfully',
        'uz': 'To\'lov muvaffaqiyatli yakunlandi',
        'ru': 'Платеж успешно завершен'
    },
    'api.payments.failed': {
        'en': 'Payment failed',
        'uz': 'To\'lov bajarilmadi',
        'ru': 'Платеж не выполнен'
    },
    'api.payments.refunded': {
        'en': 'Payment refunded',
        'uz': 'To\'lov qaytarildi',
        'ru': 'Платеж возвращен'
    },
    'api.payments.pending': {
        'en': 'Payment is pending',
        'uz': 'To\'lov kutilmoqda',
        'ru': 'Платеж ожидается'
    },
    'api.payments.retrieved': {
        'en': 'Payments retrieved successfully',
        'uz': 'To\'lovlar muvaffaqiyatli olindi',
        'ru': 'Платежи успешно получены'
    },
    'api.payments.card_saved': {
        'en': 'Card saved successfully',
        'uz': 'Karta muvaffaqiyatli saqlandi',
        'ru': 'Карта успешно сохранена'
    },
    'api.payments.card_deleted': {
        'en': 'Card deleted successfully',
        'uz': 'Karta muvaffaqiyatli o\'chirildi',
        'ru': 'Карта успешно удалена'
    },
    'api.payments.verification_initiated': {
        'en': 'Payment verification initiated',
        'uz': 'To\'lovni tekshirish boshlandi',
        'ru': 'Проверка платежа запущена'
    },
    # DELETED with B4a: 'api.payments.refund_requested' and
    # 'api.payments.refund_reason_customer_request' had exactly one reader each —
    # the POST /payments/refund handler, which now REFUSES instead of submitting
    # a refund. A card/Click payment is never returned (the fiscal receipt cannot
    # be undone); the customer cancels the ORDER and the money settles as prepaid
    # balance. The refusal speaks the shared 'api.payments.error.lifecycle.*'
    # vocabulary below.
    'api.payments.error.payment_not_found': {
        'en': 'Payment not found',
        'uz': 'To\'lov topilmadi',
        'ru': 'Платеж не найден'
    },
    'api.payments.error.already_paid': {
        'en': 'This order is already paid',
        'uz': "Bu buyurtma allaqachon to‘langan",
        'ru': 'Этот заказ уже оплачен'
    },
    'api.payments.error.subscription_not_found': {
        'en': 'Subscription not found',
        'uz': 'Obuna topilmadi',
        'ru': 'Подписка не найдена'
    },
    'api.payments.error.invalid_context': {
        'en': 'Unknown payment method context.',
        'uz': 'To\'lov usuli konteksti noma\'lum.',
        'ru': 'Неизвестный контекст способа оплаты.'
    },
    'api.payments.error.get_methods_failed': {
        'en': 'Failed to get payment methods',
        'uz': 'To\'lov usullarini olishda xatolik',
        'ru': 'Не удалось получить способы оплаты'
    },
    'api.payments.error.subscription_create_failed': {
        'en': 'Failed to create subscription payment',
        'uz': 'Obuna to\'lovini yaratib bo\'lmadi',
        'ru': 'Не удалось создать платеж подписки'
    },
    'api.payments.error.get_status_failed': {
        'en': 'Failed to get payment status',
        'uz': 'To\'lov holatini olishda xatolik',
        'ru': 'Не удалось получить статус платежа'
    },
    # ---------------------------------------------------------------- #
    # POST /api/v1/payments/<id>/cancel REFUSES, always (blocker B2).
    #
    # A payment is never cancelled on its own; its life ends where its ORDER
    # resolves (docs/click_payment_policy_rework_plan.md, Phase 4D). The
    # refusal message is assembled as REASON + " " + ADVICE:
    #
    #   reason_*  -- one true statement about THIS payment. The fiscal-receipt
    #                sentence appears ONLY for a COMPLETED card/Click payment,
    #                because saying it about a cash payment is simply false.
    #   advice_*  -- what the customer can actually DO, which is a property of
    #                the ORDER, not the payment. Never advises cancelling an
    #                order that OrderService.cancel_order would refuse.
    #
    # Full sentences joined by a space, never an inline placeholder, so the
    # composition survives translation word order.
    #
    # Replaces 'api.payments.error.only_pending_cancellable' (deleted: its copy
    # promised that pending payments ARE cancellable, and none are) and
    # 'api.payments.error.cancel_failed' / 'api.payments.cancelled' (deleted:
    # zero readers once the endpoint stopped attempting a cancel).
    'api.payments.error.lifecycle.reason_pending': {
        'en': 'A payment cannot be cancelled or refunded on its own.',
        'uz': 'To\'lovni alohida bekor qilib yoki qaytarib bo\'lmaydi.',
        'ru': 'Платеж нельзя отменить или вернуть отдельно.'
    },
    'api.payments.error.lifecycle.reason_online_fiscalized': {
        'en': 'This payment has already gone through. A card or Click payment is never '
              'cancelled or refunded here, because the fiscal receipt filed for it cannot '
              'be undone.',
        'uz': 'Bu to\'lov allaqachon amalga oshirilgan. Karta yoki Click orqali to\'lov hech '
              'qachon bekor qilinmaydi va qaytarilmaydi, chunki u uchun rasmiylashtirilgan '
              'fiskal chekni bekor qilib bo\'lmaydi.',
        'ru': 'Этот платеж уже прошел. Платеж картой или через Click здесь никогда не '
              'отменяется и не возвращается, так как оформленный по нему фискальный чек '
              'нельзя аннулировать.'
    },
    'api.payments.error.lifecycle.reason_already_settled': {
        'en': 'This payment has already been paid, so it cannot be cancelled or refunded.',
        'uz': 'Bu to\'lov allaqachon to\'langan, shuning uchun uni bekor qilib yoki qaytarib bo\'lmaydi.',
        'ru': 'Этот платеж уже оплачен, поэтому отменить или вернуть его нельзя.'
    },
    'api.payments.error.lifecycle.reason_in_progress': {
        'en': 'This payment is already being processed, so it can no longer be cancelled or refunded.',
        'uz': 'Bu to\'lov allaqachon amalga oshirilmoqda, shuning uchun uni endi bekor qilib '
              'yoki qaytarib bo\'lmaydi.',
        'ru': 'Этот платеж уже обрабатывается, поэтому отменить или вернуть его больше нельзя.'
    },
    'api.payments.error.lifecycle.reason_already_ended': {
        'en': 'This payment has already ended, so there is nothing to cancel or return.',
        'uz': 'Bu to\'lov allaqachon yakunlandi, shuning uchun bekor qiladigan yoki qaytariladigan narsa yo\'q.',
        'ru': 'Этот платеж уже завершен, отменять или возвращать нечего.'
    },
    # Step 4 (plan 2026-10-27 Task 21): a subscription order is skipped, not cancelled, so the advice names
    # the order's own button for either ("Cancel" or "Skip this delivery"), not "cancel".
    'api.payments.error.lifecycle.advice_cancel_order': {
        'en': 'If you no longer need this order, open it to cancel or skip it - anything already '
              'paid stays on your account as prepaid balance.',
        'uz': 'Agar bu buyurtma sizga kerak bo\'lmasa, uni ochib bekor qiling yoki o\'tkazib yuboring - '  # NATIVE-READ
              'to\'langan summa hisobingizda oldindan to\'lov sifatida saqlanadi.',
        'ru': 'Если этот заказ больше не нужен, откройте его, чтобы отменить или пропустить, - уже '  # NATIVE-READ
              'оплаченная сумма останется на вашем счете как предоплата.'
    },
    'api.payments.error.lifecycle.advice_order_delivered': {
        'en': 'This order has already been delivered, so it can no longer be cancelled either.',
        'uz': 'Bu buyurtma allaqachon yetkazib berilgan, shuning uchun uni ham endi bekor qilib '
              'bo\'lmaydi.',
        'ru': 'Этот заказ уже доставлен, поэтому его тоже больше нельзя отменить.'
    },
    'api.payments.error.lifecycle.advice_order_not_cancellable': {
        'en': 'This order can no longer be cancelled either.',
        'uz': 'Bu buyurtmani ham endi bekor qilib bo\'lmaydi.',
        'ru': 'Этот заказ тоже больше нельзя отменить.'
    },
    'api.payments.error.lifecycle.advice_order_already_cancelled': {
        'en': 'This order is already cancelled - anything paid on it stays on your account as '
              'prepaid balance.',
        'uz': "Bu buyurtma allaqachon bekor qilingan - u bo‘yicha to‘langan summa hisobingizda oldindan to‘lov sifatida saqlanadi.",
        'ru': 'Этот заказ уже отменен - оплаченная по нему сумма останется на вашем счете как '
              'предоплата.'
    },
    # The rail-flip refusal of the retired POST /payments/create when the
    # marking-code pool could not cover the order. Moved here from the
    # now-deleted scripts/seed_marking_codes_pool_short_translations.py, so
    # scripts/audit_translation_keys.py (which maps the 'api' prefix to this
    # file) sees it. Its route and its bot half went in step 4 (plan 2026-10-27
    # Task 21); the row stays by that task's pre-flight ruling and is on the
    # deploy runbook's next-release list
    # (docs/operations/2026-10-27-subscriptions-step3-step4-deploy.md §15).
    'api.payments.marking_codes_unavailable': {
        'en': '{product} cannot be paid for by card right now. Please pay with cash on delivery.',
        'uz': '{product} hozir karta bilan to\'lab bo\'lmaydi. Iltimos, yetkazib berishda naqd '
              'pul bilan to\'lang.',
        'ru': '{product} сейчас нельзя оплатить картой. Пожалуйста, оплатите наличными при '
              'доставке.'
    },
    # ---------------------------------------------------------------- #
    # B4b -- the customer-facing half of "a cancelled card/Click order settles
    # as prepaid credit" (B4a).
    #
    # That credit is spendable on CASH/COD orders ONLY: CashCollectionService
    # refuses every other rail (nine `payment_method != PaymentMethod.CASH`
    # early-returns, plus the `Payment.payment_method == PaymentMethod.CASH`
    # filter in `auto_reserve_against_pending_payments`). The owner accepted
    # that constraint on 2026-08-24 and ruled that the COPY must stop promising
    # an auto-apply that will not happen, and that the balance must be visible
    # to single-account customers.
    #
    # The CART screen (telegram_bot/handlers/products.py::show_cart) renders
    # this block BEFORE a rail is chosen, so it cannot be gated the way the
    # confirmation screen (handlers/orders.py:1427) and the post-order brief
    # (`_build_cod_prepayment_brief`) already are -- both sit behind
    # `payment_method == 'cash'`. It therefore has to be true for BOTH rails,
    # which means naming the condition out loud, in all three languages. The
    # uz/ru copy was the sharpest lie: "Keyingi buyurtmaga avtomatik
    # qo'llaniladi" / "Будет зачтено в следующий заказ" -- "applied to your
    # next ORDER", no rail qualifier at all, one tap from the Click button.
    #
    # Moved here from scripts/seed_prepayment_translations.py (which keeps the
    # ui.* half). One key, one home: a second copy there means the next reseed
    # silently reverts this wording. Seeding from HERE also derives the
    # category from the key prefix, so 'telegram.*' lands under 'telegram' --
    # the ONLY category telegram_bot/i18n.py:67 loads.
    'telegram.payments.prepaid_cash_only': {
        'en': 'This balance can only be used for cash on delivery. Card and Click payments '
              'are charged in full and the balance stays on your account.',
        'uz': 'Bu qoldiqdan faqat yetkazib berishda naqd to\'lashda foydalanish mumkin. Karta '
              'va Click orqali to\'lovlar to\'liq summada yechiladi, qoldiq esa hisobingizda '
              'saqlanib qoladi.',
        'ru': 'Этот остаток можно использовать только при оплате наличными при доставке. '
              'Оплата картой и через Click списывается полностью, а остаток остается на вашем '
              'счете.'
    },
    # The label lost its "COD " prefix: after B4a the money can just as easily
    # come from a cancelled CARD order, so calling the balance itself "COD" is
    # wrong at its source. Where it can be SPENT is the note above's job.
    'telegram.cart.cod_prepaid_balance': {
        'en': '💳 Prepaid balance: {available_balance} so\'m',
        'uz': '💳 Oldindan to\'langan qoldiq: {available_balance} so\'m',
        'ru': '💳 Предоплаченный остаток: {available_balance} сум'
    },
    'telegram.orders.cod_prepaid_balance': {
        'en': '💳 Prepaid balance: {available_balance} so\'m',
        'uz': '💳 Oldindan to\'langan qoldiq: {available_balance} so\'m',
        'ru': '💳 Предоплаченный остаток: {available_balance} сум'
    },
    'telegram.cart.cod_prepaid_auto_applied_next': {
        'en': '🔁 Applied automatically if you choose cash on delivery: {potential_applied} so\'m',
        'uz': '🔁 Yetkazib berishda naqd to\'lashni tanlasangiz, avtomatik hisobga olinadi: '
              '{potential_applied} so\'m',
        'ru': '🔁 Будет зачтено автоматически, если выбрать оплату наличными при доставке: '
              '{potential_applied} сум'
    },
    'telegram.cart.cod_estimated_payable': {
        'en': '🧾 Then you pay on delivery: {payable_after} so\'m',
        'uz': '🧾 Shunda yetkazib berishda to\'laysiz: {payable_after} so\'m',
        'ru': '🧾 Тогда при доставке вы платите: {payable_after} сум'
    },
    'api.payments.error.get_cards_failed': {
        'en': 'Failed to get saved cards',
        'uz': 'Saqlangan kartalarni olishda xatolik',
        'ru': 'Не удалось получить сохраненные карты'
    },
    'api.payments.error.save_card_failed': {
        'en': 'Failed to save card',
        'uz': 'Kartani saqlab bo\'lmadi',
        'ru': 'Не удалось сохранить карту'
    },
    'api.payments.error.delete_card_failed': {
        'en': 'Failed to delete card',
        'uz': 'Kartani o\'chirib bo\'lmadi',
        'ru': 'Не удалось удалить карту'
    },
    'api.payments.error.get_stats_failed': {
        'en': 'Failed to get payment statistics',
        'uz': 'To\'lov statistikasini olishda xatolik',
        'ru': 'Не удалось получить статистику платежей'
    },
    'api.payments.error.verify_failed': {
        'en': 'Failed to verify payment',
        'uz': 'To\'lovni tekshirib bo\'lmadi',
        'ru': 'Не удалось проверить платеж'
    },
    # DELETED with B4a: 'api.payments.error.only_completed_refundable' promised
    # that COMPLETED payments ARE refundable — the exact opposite of the rule —
    # and 'api.payments.error.refund_failed' described a failure of a request
    # that is no longer made. Both had zero readers once the route began
    # refusing.
    'api.payments.error.get_rates_failed': {
        'en': 'Failed to get exchange rates',
        'uz': 'Valyuta kurslarini olishda xatolik',
        'ru': 'Не удалось получить валютные курсы'
    },
    'api.payments.error.create_card_token_failed': {
        'en': 'Failed to create card token',
        'uz': 'Karta tokenini yaratib bo\'lmadi',
        'ru': 'Не удалось создать токен карты'
    },
    'api.payments.error.send_verification_failed': {
        'en': 'Failed to send verification code',
        'uz': 'Tasdiqlash kodini yuborib bo\'lmadi',
        'ru': 'Не удалось отправить код подтверждения'
    },
    'api.payments.error.resend_verification_failed': {
        'en': 'Failed to resend verification code',
        'uz': 'Tasdiqlash kodini qayta yuborib bo\'lmadi',
        'ru': 'Не удалось повторно отправить код подтверждения'
    },
    'api.payments.error.verify_card_failed': {
        'en': 'Failed to verify card',
        'uz': 'Kartani tasdiqlab bo\'lmadi',
        'ru': 'Не удалось подтвердить карту'
    },

    # ============================================================================
    # API - Addresses (api.addresses.*)
    # ============================================================================
    'api.addresses.success.created': {
        'en': 'Address created successfully',
        'uz': 'Manzil muvaffaqiyatli yaratildi',
        'ru': 'Адрес успешно создан'
    },
    'api.addresses.success.updated': {
        'en': 'Address updated successfully',
        'uz': 'Manzil muvaffaqiyatli yangilandi',
        'ru': 'Адрес успешно обновлен'
    },
    'api.addresses.success.deleted': {
        'en': 'Address deleted successfully',
        'uz': 'Manzil muvaffaqiyatli o\'chirildi',
        'ru': 'Адрес успешно удален'
    },
    'api.addresses.success.default_updated': {
        'en': 'Default address updated',
        'uz': 'Asosiy manzil yangilandi',
        'ru': 'Адрес по умолчанию обновлен'
    },
    'api.addresses.error.not_found': {
        'en': 'Address not found',
        'uz': 'Manzil topilmadi',
        'ru': 'Адрес не найден'
    },
    'api.addresses.not_found': {
        'en': 'Address not found',
        'uz': 'Manzil topilmadi',
        'ru': 'Адрес не найден'
    },
    'api.addresses.error.full_address_or_coordinates_required': {
        'en': 'Either full_address or coordinates (latitude/longitude) are required',
        'uz': 'full_address yoki koordinatalar (latitude/longitude) talab qilinadi',
        'ru': 'Требуется либо full_address, либо координаты (latitude/longitude)'
    },
    'api.addresses.error.cannot_delete_only_address': {
        'en': 'Cannot delete your only address',
        'uz': 'Yagona manzilingizni o\'chirib bo\'lmaydi',
        'ru': 'Нельзя удалить единственный адрес'
    },
    'api.addresses.error.on_contract': {
        'en': "This address is on your company's contract, so it can't be changed or removed here. "
              "Write to us in Support and we'll update it.",
        'uz': "Bu manzil kompaniyangiz shartnomasida, shuning uchun uni bu yerda o'zgartirib yoki o'chirib "
              "bo'lmaydi. Yordam bo'limida bizga yozing, biz yangilaymiz.",
        'ru': 'Этот адрес указан в договоре вашей компании, поэтому здесь его нельзя изменить или удалить. '
              'Напишите нам в Поддержку, и мы его обновим.',
    },
    'api.addresses.error.address_string_required': {
        'en': 'Address string is required',
        'uz': 'Manzil matni majburiy',
        'ru': 'Требуется строка адреса'
    },
    'api.addresses.error.geocode_not_found': {
        'en': 'Could not geocode the address. Please try with more specific details.',
        'uz': 'Manzil geokod qilinmadi. Iltimos, aniqroq ma\'lumot kiriting.',
        'ru': 'Не удалось геокодировать адрес. Пожалуйста, укажите более точные данные.'
    },
    'api.addresses.error.geocoding_service_unavailable': {
        'en': 'Geocoding service temporarily unavailable',
        'uz': 'Geokodlash xizmati vaqtincha mavjud emas',
        'ru': 'Сервис геокодирования временно недоступен'
    },
    'api.addresses.error.coordinates_required': {
        'en': 'Both latitude and longitude are required',
        'uz': 'Latitude va longitude ikkalasi ham talab qilinadi',
        'ru': 'Требуются и latitude, и longitude'
    },
    'api.addresses.error.coordinates_outside_supported_area': {
        'en': 'Coordinates are outside the supported delivery area (Tashkent)',
        'uz': "Koordinatalar qo‘llab-quvvatlanadigan yetkazib berish hududidan tashqarida (Toshkent)",
        'ru': 'Координаты находятся вне поддерживаемой зоны доставки (Ташкент)'
    },
    'api.addresses.error.in_use_by_subscription': {
        'en': 'This address is currently used by an active subscription and cannot be deleted.',
        'uz': "Bu manzil hozir faol obuna tomonidan ishlatilmoqda va o‘chirib bo‘lmaydi.",
        'ru': 'Этот адрес используется активной подпиской и не может быть удалён.'
    },
    'api.addresses.error.in_place_group': {
        'en': 'This address belongs to a shared place and cannot be deleted. Remove it from the place first.',
        'uz': "Bu manzil umumiy joyga tegishli va o‘chirib bo‘lmaydi. Avval uni joydan chiqaring.",
        'ru': 'Этот адрес принадлежит общему месту и не может быть удалён. Сначала удалите его из места.'
    },
    'api.addresses.region.tashkent_city': {
        'en': 'Tashkent City',
        'uz': 'Toshkent shahri',
        'ru': 'Город Ташкент'
    },
    'api.addresses.city.tashkent': {
        'en': 'Tashkent',
        'uz': 'Toshkent',
        'ru': 'Ташкент'
    },
    'api.addresses.country.uzbekistan': {
        'en': 'Uzbekistan',
        'uz': 'O\'zbekiston',
        'ru': 'Узбекистан'
    },

    # ============================================================================
    # API - Delivery (api.delivery.*)
    # ============================================================================
    'api.delivery.assigned': {
        'en': 'Delivery assigned to driver',
        'uz': 'Yetkazib berish haydovchiga tayinlandi',
        'ru': 'Доставка назначена водителю'
    },
    'api.delivery.in_transit': {
        'en': 'Order is in transit',
        'uz': 'Buyurtma yo\'lda',
        'ru': 'Заказ в пути'
    },
    'api.delivery.arrived': {
        'en': 'Order has arrived',
        'uz': 'Buyurtma yetib keldi',
        'ru': 'Заказ прибыл'
    },
    'api.delivery.completed': {
        'en': 'Delivery completed',
        'uz': 'Yetkazib berish yakunlandi',
        'ru': 'Доставка завершена'
    },
    'api.delivery.address_updated': {
        'en': 'Delivery address updated',
        'uz': 'Yetkazib berish manzili yangilandi',
        'ru': 'Адрес доставки обновлен'
    },
    'api.delivery.tracking_retrieved': {
        'en': 'Delivery tracking information retrieved successfully',
        'uz': 'Yetkazib berishni kuzatish ma\'lumotlari muvaffaqiyatli olindi',
        'ru': 'Информация об отслеживании доставки успешно получена'
    },
    'api.delivery.list_retrieved': {
        'en': 'Deliveries retrieved successfully',
        'uz': 'Yetkazib berishlar muvaffaqiyatli olindi',
        'ru': 'Доставки успешно получены'
    },
    'api.delivery.fee_calculated': {
        'en': 'Delivery fee calculated successfully',
        'uz': 'Yetkazib berish narxi muvaffaqiyatli hisoblandi',
        'ru': 'Стоимость доставки успешно рассчитана'
    },
    'api.delivery.location_updated_successfully': {
        'en': 'Location updated successfully',
        'uz': 'Joylashuv muvaffaqiyatli yangilandi',
        'ru': 'Местоположение успешно обновлено'
    },
    'api.delivery.started_successfully': {
        'en': 'Delivery started successfully',
        'uz': 'Yetkazib berish muvaffaqiyatli boshlandi',
        'ru': 'Доставка успешно начата'
    },
    'api.delivery.arrived_marked_successfully': {
        'en': 'Marked as arrived successfully',
        'uz': 'Muvaffaqiyatli yetib kelgan deb belgilandi',
        'ru': 'Успешно отмечено как прибытие'
    },
    'notification.delivery_status.in_transit': {
        'en': 'In Transit',
        'uz': 'Yo\'lda',
        'ru': 'В пути'
    },
    'notification.delivery_status.arrived': {
        'en': 'Arrived',
        'uz': 'Yetib keldi',
        'ru': 'Прибыл'
    },
    'notification.delivery_status.rescheduled': {
        'en': 'Rescheduled',
        'uz': 'Ko\'chirildi',
        'ru': 'Перенесён'
    },
    'staff.notification.cash_session_reopened': {
        'en': 'Your cash session #{session_id} was reopened by admin because the collected cash for order #{order_id} was corrected. Please re-submit when ready.',
        'uz': 'Kassa sessiyangiz #{session_id} administrator tomonidan qayta ochildi: #{order_id} buyurtma bo\'yicha yig\'ilgan summa tuzatildi. Iltimos, qayta yuboring.',
        'ru': 'Ваша кассовая сессия #{session_id} переоткрыта администратором: собранная сумма по заказу #{order_id} скорректирована. Пожалуйста, отправьте повторно.',
    },
    'api.delivery.completion_processing': {
        'en': 'Delivery completion is being processed',
        'uz': 'Yetkazib berishni yakunlash jarayoni davom etmoqda',
        'ru': 'Завершение доставки обрабатывается'
    },
    'api.delivery.issue_reported_successfully': {
        'en': 'Issue reported successfully. Our team will assist you shortly.',
        'uz': 'Muammo muvaffaqiyatli yuborildi. Jamoamiz tez orada yordam beradi.',
        'ru': 'Проблема успешно отправлена. Наша команда скоро свяжется с вами.'
    },
    'api.delivery.route_optimization_requested': {
        'en': 'Route optimization requested. You will be notified when complete.',
        'uz': 'Marshrut optimallashtirish so\'rovi yuborildi. Tugagach sizga xabar beriladi.',
        'ru': 'Запрос на оптимизацию маршрута отправлен. Вы получите уведомление после завершения.'
    },
    'api.delivery.photo_uploaded_successfully': {
        'en': 'Photo uploaded successfully',
        'uz': 'Rasm muvaffaqiyatli yuklandi',
        'ru': 'Фото успешно загружено'
    },
    'api.delivery.error.tracking_number_required': {
        'en': 'Tracking number is required',
        'uz': 'Kuzatuv raqami majburiy',
        'ru': 'Требуется номер отслеживания'
    },
    'api.delivery.error.not_found': {
        'en': 'Delivery not found',
        'uz': 'Yetkazib berish topilmadi',
        'ru': 'Доставка не найдена'
    },
    'api.delivery.error.not_trackable': {
        'en': 'Delivery is not currently trackable',
        'uz': 'Yetkazib berishni hozircha kuzatib bo\'lmaydi',
        'ru': 'Доставка сейчас недоступна для отслеживания'
    },
    'api.delivery.error.get_live_tracking_failed': {
        'en': 'Failed to get live tracking',
        'uz': 'Jonli kuzatuvni olishda xatolik',
        'ru': 'Не удалось получить данные live-отслеживания'
    },
    'api.delivery.error.date_required': {
        'en': 'date parameter is required',
        'uz': 'date parametri majburiy',
        'ru': 'Требуется параметр date'
    },
    'api.delivery.error.invalid_weekday': {
        'en': 'weekday must be 0 (Monday) to 6 (Sunday), or "any"',
        'uz': 'weekday 0 (dushanba) dan 6 (yakshanba) gacha yoki "any" bo\'lishi kerak',
        'ru': 'weekday должен быть от 0 (понедельник) до 6 (воскресенье) или "any"'
    },
    'api.delivery.error.invalid_date_format': {
        'en': 'Invalid date format. Use YYYY-MM-DD',
        'uz': 'Sana formati noto\'g\'ri. YYYY-MM-DD formatidan foydalaning',
        'ru': 'Неверный формат даты. Используйте YYYY-MM-DD'
    },
    'api.delivery.error.cannot_book_past_dates': {
        'en': 'Cannot book delivery for past dates',
        'uz': 'O\'tgan sanalar uchun yetkazib berishni bron qilib bo\'lmaydi',
        'ru': 'Нельзя бронировать доставку на прошедшие даты'
    },
    'api.delivery.error.get_time_slots_failed': {
        'en': 'Failed to get time slots',
        'uz': 'Vaqt oralig\'larini olishda xatolik',
        'ru': 'Не удалось получить временные интервалы'
    },
    'api.delivery.error.address_id_required': {
        'en': 'Address ID is required',
        'uz': 'Manzil ID majburiy',
        'ru': 'Требуется ID адреса'
    },
    'api.delivery.error.address_not_found': {
        'en': 'Address not found',
        'uz': 'Manzil topilmadi',
        'ru': 'Адрес не найден'
    },
    'api.delivery.error.get_zones_failed': {
        'en': 'Failed to get delivery zones',
        'uz': 'Yetkazib berish zonalarini olishda xatolik',
        'ru': 'Не удалось получить зоны доставки'
    },
    'api.delivery.error.estimate_validation_failed': {
        'en': 'Invalid delivery estimate request data',
        'uz': 'Yetkazib berish baholash so\'rovi ma\'lumotlari noto\'g\'ri',
        'ru': 'Некорректные данные запроса оценки доставки'
    },
    'api.delivery.error.estimate_failed': {
        'en': 'Failed to estimate delivery',
        'uz': 'Yetkazib berishni baholashda xatolik',
        'ru': 'Не удалось рассчитать доставку'
    },
    'api.delivery.error.driver_role_required': {
        'en': 'Access denied. Driver role required.',
        'uz': 'Kirish rad etildi. Haydovchi roli talab qilinadi.',
        'ru': 'Доступ запрещен. Требуется роль водителя.'
    },
    'api.delivery.error.get_assignments_failed': {
        'en': 'Failed to get assignments',
        'uz': 'Topshiriqlarni olishda xatolik',
        'ru': 'Не удалось получить назначения'
    },
    'api.delivery.error.invalid_coordinates': {
        'en': 'Invalid coordinates',
        'uz': 'Koordinatalar noto\'g\'ri',
        'ru': 'Неверные координаты'
    },
    'api.delivery.error.update_location_failed': {
        'en': 'Failed to update location',
        'uz': 'Joylashuvni yangilashda xatolik',
        'ru': 'Не удалось обновить местоположение'
    },
    'api.delivery.error.not_found_or_not_assigned': {
        'en': 'Delivery not found or not assigned to you',
        'uz': 'Yetkazib berish topilmadi yoki sizga biriktirilmagan',
        'ru': 'Доставка не найдена или не назначена вам'
    },
    'api.delivery.error.cannot_start_at_stage': {
        'en': 'Delivery cannot be started at this stage',
        'uz': 'Bu bosqichda yetkazib berishni boshlab bo\'lmaydi',
        'ru': 'Доставку нельзя начать на этом этапе'
    },
    'api.delivery.error.start_failed': {
        'en': 'Failed to start delivery',
        'uz': 'Yetkazib berishni boshlashda xatolik',
        'ru': 'Не удалось начать доставку'
    },
    'api.delivery.error.must_be_in_transit_to_arrive': {
        'en': 'Delivery must be in transit to mark as arrived',
        'uz': 'Yetib kelgan deb belgilash uchun yetkazib berish yo\'lda bo\'lishi kerak',
        'ru': 'Доставка должна быть в пути, чтобы отметить прибытие'
    },
    'api.delivery.error.mark_arrived_failed': {
        'en': 'Failed to mark as arrived',
        'uz': 'Yetib kelgan deb belgilashda xatolik',
        'ru': 'Не удалось отметить прибытие'
    },
    'api.delivery.error.must_be_arrived_before_completion': {
        'en': 'Delivery must be marked as arrived before completion',
        'uz': 'Yakunlashdan oldin yetkazib berish yetib kelgan deb belgilanishi kerak',
        'ru': 'Перед завершением доставку нужно отметить как прибывшую'
    },
    'api.delivery.error.complete_failed': {
        'en': 'Failed to complete delivery',
        'uz': 'Yetkazib berishni yakunlashda xatolik',
        'ru': 'Не удалось завершить доставку'
    },
    'api.delivery.error.invalid_issue_type': {
        'en': 'Invalid issue type',
        'uz': 'Muammo turi noto\'g\'ri',
        'ru': 'Недопустимый тип проблемы'
    },
    'api.delivery.error.report_issue_failed': {
        'en': 'Failed to report issue',
        'uz': 'Muammoni yuborishda xatolik',
        'ru': 'Не удалось сообщить о проблеме'
    },
    'api.delivery.error.route_optimization_failed': {
        'en': 'Failed to request route optimization',
        'uz': 'Marshrut optimallashtirish so\'rovini yuborishda xatolik',
        'ru': 'Не удалось отправить запрос на оптимизацию маршрута'
    },
    'api.delivery.error.no_photo_provided': {
        'en': 'No photo file provided',
        'uz': 'Rasm fayli taqdim etilmagan',
        'ru': 'Файл фото не предоставлен'
    },
    'api.delivery.error.no_file_selected': {
        'en': 'No file selected',
        'uz': 'Fayl tanlanmagan',
        'ru': 'Файл не выбран'
    },
    'api.delivery.error.invalid_photo_type': {
        'en': 'Invalid file type for delivery photos. Only JPG, PNG allowed. Got: {file_ext}',
        'uz': 'Yetkazib berish rasmi uchun fayl turi noto\'g\'ri. Faqat JPG, PNG ruxsat etiladi. Olingan: {file_ext}',
        'ru': 'Недопустимый тип файла для фото доставки. Разрешены только JPG, PNG. Получено: {file_ext}'
    },
    'api.delivery.error.photo_too_large': {
        'en': 'File too large for delivery photo. Maximum: 5MB, Got: {size_mb}MB',
        'uz': 'Yetkazib berish rasmi uchun fayl juda katta. Maksimum: 5MB, olingan: {size_mb}MB',
        'ru': 'Файл слишком большой для фото доставки. Максимум: 5MB, получено: {size_mb}MB'
    },
    'api.delivery.error.file_validation_failed': {
        'en': 'File validation failed',
        'uz': 'Fayl tekshiruvi muvaffaqiyatsiz tugadi',
        'ru': 'Проверка файла не пройдена'
    },
    'api.delivery.error.upload_no_result': {
        'en': 'Upload failed - no result returned',
        'uz': 'Yuklash muvaffaqiyatsiz - natija qaytmadi',
        'ru': 'Загрузка не удалась - результат не возвращен'
    },
    'api.delivery.error.upload_failed': {
        'en': 'Failed to upload photo',
        'uz': 'Rasmni yuklashda xatolik',
        'ru': 'Не удалось загрузить фото'
    },

    # ============================================================================
    # API - Subscriptions (api.subscriptions.*)
    # ============================================================================
    'api.subscriptions.created': {
        'en': 'Subscription created successfully',
        'uz': 'Obuna muvaffaqiyatli yaratildi',
        'ru': 'Подписка успешно создана'
    },
    'api.subscriptions.updated': {
        'en': 'Subscription updated successfully',
        'uz': 'Obuna muvaffaqiyatli yangilandi',
        'ru': 'Подписка успешно обновлена'
    },
    'api.subscriptions.cancelled': {
        'en': 'Subscription cancelled',
        'uz': 'Obuna bekor qilindi',
        'ru': 'Подписка отменена'
    },
    'api.subscriptions.paused': {
        'en': 'Subscription paused',
        'uz': 'Obuna to\'xtatildi',
        'ru': 'Подписка приостановлена'
    },
    'api.subscriptions.resumed': {
        'en': 'Subscription resumed',
        'uz': 'Obuna davom ettirildi',
        'ru': 'Подписка возобновлена'
    },
    'api.subscriptions.preview_calculated': {
        'en': 'Subscription preview calculated',
        'uz': 'Obuna oldindan ko\'rish hisoblandi',
        'ru': 'Предпросмотр подписки рассчитан'
    },
    'api.subscriptions.next_delivery_skipped': {
        'en': 'Next delivery skipped',
        'uz': 'Keyingi yetkazib berish o\'tkazib yuborildi',
        'ru': 'Следующая доставка пропущена'
    },
    'api.subscriptions.payment_method_updated': {
        'en': 'Subscription payment method updated',
        'uz': 'Obuna to\'lov usuli yangilandi',
        'ru': 'Способ оплаты подписки обновлен'
    },
    'api.subscriptions.default_reason_customer_request': {
        'en': 'Customer request',
        'uz': 'Mijoz so\'rovi',
        'ru': 'Запрос клиента'
    },
    'api.subscriptions.manual_resume_required': {
        'en': 'Manual resume required',
        'uz': 'Qo\'lda davom ettirish talab etiladi',
        'ru': 'Требуется ручное возобновление'
    },
    'api.subscriptions.error.not_found': {
        'en': 'Subscription not found',
        'uz': 'Obuna topilmadi',
        'ru': 'Подписка не найдена'
    },
    'api.subscriptions.error.validation_failed': {
        'en': 'Invalid subscription request data',
        'uz': 'Obuna so\'rovi ma\'lumotlari noto\'g\'ri',
        'ru': 'Некорректные данные запроса подписки'
    },
    'api.subscriptions.error.invalid_status_value': {
        'en': 'Invalid subscription status value',
        'uz': 'Obuna holati qiymati noto\'g\'ri',
        'ru': 'Недопустимое значение статуса подписки'
    },
    'api.subscriptions.error.invalid_frequency_value': {
        'en': 'Invalid subscription frequency value',
        'uz': 'Obuna chastotasi qiymati noto\'g\'ri',
        'ru': 'Недопустимое значение частоты подписки'
    },
    'api.subscriptions.error.invalid_delivery_address': {
        'en': 'Invalid delivery address',
        'uz': 'Yetkazib berish manzili noto\'g\'ri',
        'ru': 'Некорректный адрес доставки'
    },
    'api.subscriptions.error.invalid_or_inactive_time_slot': {
        'en': 'Invalid or inactive delivery time slot',
        'uz': 'Yetkazib berish vaqt oralig\'i noto\'g\'ri yoki faol emas',
        'ru': 'Некорректный или неактивный интервал доставки'
    },
    'api.subscriptions.error.invalid_payment_method': {
        'en': 'Invalid payment method',
        'uz': 'Noto\'g\'ri to\'lov usuli',
        'ru': 'Некорректный способ оплаты'
    },
    'api.subscriptions.error.already_cancelled': {
        'en': 'Subscription is already cancelled',
        'uz': 'Obuna allaqachon bekor qilingan',
        'ru': 'Подписка уже отменена'
    },
    'api.subscriptions.error.cannot_update_cancelled': {
        'en': 'Cannot update cancelled subscription',
        'uz': 'Bekor qilingan obunani yangilab bo\'lmaydi',
        'ru': 'Нельзя обновить отмененную подписку'
    },
    'api.subscriptions.error.cannot_modify_cancelled': {
        'en': 'Cannot modify cancelled subscription',
        'uz': 'Bekor qilingan obunani o\'zgartirib bo\'lmaydi',
        'ru': 'Нельзя изменять отмененную подписку'
    },
    'api.subscriptions.error.cannot_change_payment_cancelled': {
        'en': 'Cannot change payment method for cancelled subscription',
        'uz': 'Bekor qilingan obuna uchun to\'lov usulini o\'zgartirib bo\'lmaydi',
        'ru': 'Нельзя изменить способ оплаты для отмененной подписки'
    },
    'api.subscriptions.error.cannot_remove_last_item': {
        'en': 'Cannot remove the last subscription item',
        'uz': 'Obunadagi oxirgi elementni olib tashlab bo\'lmaydi',
        'ru': 'Нельзя удалить последний элемент подписки'
    },
    'api.subscriptions.error.only_active_pause': {
        'en': 'Only active subscriptions can be paused',
        'uz': 'Faqat faol obunalarni to\'xtatish mumkin',
        'ru': 'Приостановить можно только активные подписки'
    },
    'api.subscriptions.error.only_paused_resume': {
        'en': 'Only paused subscriptions can be resumed',
        'uz': 'Faqat to\'xtatilgan obunalarni davom ettirish mumkin',
        'ru': 'Возобновить можно только приостановленные подписки'
    },
    'api.subscriptions.error.only_active_skip': {
        'en': 'Only active subscriptions can skip delivery',
        'uz': 'Faqat faol obunalar yetkazib berishni o\'tkazib yuborishi mumkin',
        'ru': 'Только активные подписки могут пропускать доставку'
    },
    'api.subscriptions.error.product_not_found': {
        'en': 'Product not found',
        'uz': 'Mahsulot topilmadi',
        'ru': 'Товар не найден'
    },
    'api.subscriptions.error.product_already_exists': {
        'en': 'Product already exists in subscription',
        'uz': 'Mahsulot obunada allaqachon mavjud',
        'ru': 'Товар уже есть в подписке'
    },
    'api.subscriptions.error.below_min_order_quantity': {
        'en': '{product}: at least {minimum} per delivery (you chose {quantity})',
        'uz': '{product}: har bir yetkazishda kamida {minimum} ta (siz {quantity} ta tanladingiz)',
        'ru': '{product}: не менее {minimum} шт. за доставку (вы выбрали {quantity})'
    },
    # W6, subscriptions are water only (spec 2026-11-18 §6.27 row 2, verbatim): perk-toned, never names a reason.
    'api.subscriptions.error.product_not_subscribable': {
        'en': 'Auto-delivery is for water. Add this item to a regular order.',
        'uz': 'Avto-yetkazib berish suv uchun. Bu mahsulotni oddiy buyurtmaga qo\'shing.',  # NATIVE-READ
        'ru': 'Автодоставка — для воды. Этот товар добавьте в обычный заказ.',  # NATIVE-READ
    },
    'api.subscriptions.error.get_failed': {
        'en': 'Failed to retrieve subscriptions',
        'uz': 'Obunalarni olishda xatolik',
        'ru': 'Не удалось получить подписки'
    },
    'api.subscriptions.error.create_failed': {
        'en': 'Failed to create subscription',
        'uz': 'Obuna yaratishda xatolik',
        'ru': 'Не удалось создать подписку'
    },
    'api.subscriptions.error.update_failed': {
        'en': 'Failed to update subscription',
        'uz': 'Obunani yangilashda xatolik',
        'ru': 'Не удалось обновить подписку'
    },
    'api.subscriptions.error.pause_failed': {
        'en': 'Failed to pause subscription',
        'uz': 'Obunani to\'xtatishda xatolik',
        'ru': 'Не удалось приостановить подписку'
    },
    'api.subscriptions.error.resume_failed': {
        'en': 'Failed to resume subscription',
        'uz': 'Obunani davom ettirishda xatolik',
        'ru': 'Не удалось возобновить подписку'
    },
    'api.subscriptions.error.cancel_failed': {
        'en': 'Failed to cancel subscription',
        'uz': 'Obunani bekor qilishda xatolik',
        'ru': 'Не удалось отменить подписку'
    },
    'api.subscriptions.error.get_items_failed': {
        'en': 'Failed to retrieve subscription items',
        'uz': 'Obuna elementlarini olishda xatolik',
        'ru': 'Не удалось получить элементы подписки'
    },
    'api.subscriptions.error.get_billing_history_failed': {
        'en': 'Failed to retrieve billing history',
        'uz': 'Hisob-kitob tarixini olishda xatolik',
        'ru': 'Не удалось получить историю списаний'
    },
    'api.subscriptions.error.preview_failed': {
        'en': 'Failed to calculate subscription preview',
        'uz': 'Obuna oldindan ko\'rishini hisoblashda xatolik',
        'ru': 'Не удалось рассчитать предпросмотр подписки'
    },
    'api.subscriptions.error.get_statistics_failed': {
        'en': 'Failed to retrieve subscription statistics',
        'uz': 'Obuna statistikasini olishda xatolik',
        'ru': 'Не удалось получить статистику подписок'
    },
    'api.subscriptions.error.skip_failed': {
        'en': 'Failed to skip next delivery',
        'uz': 'Keyingi yetkazib berishni o\'tkazib yuborishda xatolik',
        'ru': 'Не удалось пропустить следующую доставку'
    },
    'api.subscriptions.error.change_payment_failed': {
        'en': 'Failed to change subscription payment method',
        'uz': 'Obuna to\'lov usulini o\'zgartirishda xatolik',
        'ru': 'Не удалось изменить способ оплаты подписки'
    },
    'api.subscriptions.log.updated_fields': {
        'en': 'Updated fields: {fields}',
        'uz': 'Yangilangan maydonlar: {fields}',
        'ru': 'Обновленные поля: {fields}'
    },
    'api.subscriptions.log.reason': {
        'en': 'Reason: {reason}',
        'uz': 'Sabab: {reason}',
        'ru': 'Причина: {reason}'
    },
    'api.subscriptions.log.resumed': {
        'en': 'Subscription resumed',
        'uz': 'Obuna davom ettirildi',
        'ru': 'Подписка возобновлена'
    },
    'api.subscriptions.log.cancelled_with_reason': {
        'en': 'Reason: {reason}',
        'uz': 'Sabab: {reason}',
        'ru': 'Причина: {reason}'
    },
    'api.subscriptions.log.delivery_skipped': {
        'en': 'Skipped delivery scheduled for {date}. Reason: {reason}',
        'uz': '{date} ga rejalashtirilgan yetkazib berish o\'tkazib yuborildi. Sabab: {reason}',
        'ru': 'Доставка, запланированная на {date}, пропущена. Причина: {reason}'
    },
    'api.subscriptions.log.payment_method_changed': {
        'en': 'Payment method changed from {old_method} to {new_method}',
        'uz': 'To\'lov usuli {old_method} dan {new_method} ga o\'zgartirildi',
        'ru': 'Способ оплаты изменен с {old_method} на {new_method}'
    },
    # Written by the subscription engine (spec 2026-10-23 §2.7, §2.8, §4.3), in the customer's language:
    # the bot's "view logs" shows them as they are. The skip reasons are also Task 3's notice labels.
    'api.subscriptions.log.order_created': {
        'en': 'Order {order_number} created for delivery on {date}',
        'uz': '{date} kuni yetkazib berish uchun {order_number} buyurtmasi yaratildi',
        'ru': 'Создан заказ {order_number} с доставкой {date}'
    },
    'api.subscriptions.log.paid_order_kept': {
        'en': 'Paid order {order_number} for {date} stays and will be delivered',
        'uz': '{date} kungi to\'langan {order_number} buyurtmasi saqlanadi va yetkazib beriladi',
        'ru': 'Оплаченный заказ {order_number} на {date} сохранён и будет доставлен'
    },
    'api.subscriptions.log.contract_order_kept': {
        'en': 'Contract order {order_number} for {date} stays and will be delivered',
        'uz': '{date} kungi shartnoma bo\'yicha {order_number} buyurtmasi saqlanadi va yetkazib beriladi',
        'ru': 'Заказ по договору {order_number} на {date} сохранён и будет доставлен'
    },
    'api.subscriptions.skip_reason.date_passed': {
        'en': 'the delivery date had already passed',
        'uz': 'yetkazib berish sanasi o\'tib ketgan edi',
        'ru': 'дата доставки уже прошла'
    },
    'api.subscriptions.skip_reason.out_of_stock': {
        'en': 'a product was out of stock',
        'uz': 'mahsulot omborda qolmagan edi',
        'ru': 'товара не было в наличии'
    },
    'api.subscriptions.skip_reason.below_minimum': {
        'en': 'the order was below the minimum order amount',
        'uz': 'buyurtma minimal buyurtma summasidan kam edi',
        'ru': 'сумма заказа была ниже минимальной'
    },
    'api.subscriptions.skip_reason.customer_barred': {
        'en': 'your account cannot place orders right now',
        'uz': 'hisobingiz hozircha buyurtma bera olmaydi',
        'ru': 'с вашего аккаунта сейчас нельзя оформлять заказы'
    },
    'api.subscriptions.skip_reason.address_not_covered': {
        'en': "bank transfer works at your company's contract addresses, and this address isn't on the contract",
        'uz': "bank o'tkazmasi kompaniyangiz shartnomasidagi manzillarda ishlaydi, bu manzil esa shartnomada yo'q",
        'ru': 'банковский перевод работает по адресам из договора вашей компании, а этого адреса в договоре нет',
    },
    'api.subscriptions.skip_reason.cod_debt_limit': {
        'en': 'pay-on-delivery is on hold until your open deliveries are settled',
        'uz': 'yetkazib berishda to\'lash ochiq yetkazib berishlar to\'languncha to\'xtatilgan',  # NATIVE-READ
        'ru': 'оплата при доставке приостановлена до погашения открытых доставок'  # NATIVE-READ
    },

    # ============================================================================
    # API - Loyalty (api.loyalty.*)
    # ============================================================================
    # Published by GET /api/v1/loyalty/tiers alongside each tier's rate, and
    # rendered by /my-loyalty. No literal percentage: the rate is per-tier and
    # comes from LoyaltyTierConfig. Rule: the tier discount is a perk of orders
    # the customer places THEMSELVES in the Telegram bot or on the website and
    # pays on delivery (cash or card transfer to the driver). Framed as our
    # thank-you, never as a rejection.
    'api.loyalty.tier_discount_condition': {
        'en': 'Our thank-you for ordering in our Telegram bot or on our website: your tier discount comes off every order you place there yourself and pay on delivery in cash.',
        'uz': "Telegram botimiz yoki saytimiz orqali buyurtma berganingiz uchun minnatdorchiligimiz: u yerda o‘zingiz beradigan va yetkazib berishda naqd to‘laydigan har bir buyurtmangizga daraja chegirmangiz avtomatik qo‘llaniladi.",
        'ru': 'Наша благодарность за заказы в Telegram-боте и на сайте: скидка вашего уровня автоматически применяется к каждому заказу, который вы оформляете там сами и оплачиваете при доставке наличными.'
    },
    'api.loyalty.points_earned': {
        'en': 'AquaCoins earned',
        'uz': 'AquaCoins hisobingizga qo‘shildi',
        'ru': 'AquaCoins начислены'
    },
    'api.loyalty.points_redeemed': {
        'en': 'AquaCoins redeemed successfully',
        'uz': 'AquaCoins muvaffaqiyatli ishlatildi',
        'ru': 'AquaCoins успешно списаны'
    },
    'api.loyalty.insufficient_points': {
        'en': 'Not enough AquaCoins',
        'uz': 'AquaCoins yetarli emas',
        'ru': 'Недостаточно AquaCoins'
    },
    'api.loyalty.reward_redeemed_successfully': {
        'en': 'Reward redeemed successfully',
        'uz': 'Mukofot muvaffaqiyatli olindi',
        'ru': 'Награда успешно получена'
    },
    'api.loyalty.points_awarded_successfully': {
        'en': 'AquaCoins awarded successfully',
        'uz': 'AquaCoins muvaffaqiyatli hisobga qo\'shildi',
        'ru': 'AquaCoins успешно начислены'
    },
    'api.loyalty.points_gifted_successfully': {
        'en': 'AquaCoins gifted successfully',
        'uz': 'AquaCoins muvaffaqiyatli sovg\'a qilindi',
        'ru': 'AquaCoins успешно подарены'
    },
    'api.loyalty.error.validation_failed': {
        'en': 'Invalid loyalty request data',
        'uz': 'Sodiqlik so\'rovi ma\'lumotlari noto\'g\'ri',
        'ru': 'Некорректные данные запроса лояльности'
    },
    'api.loyalty.error.reward_not_found': {
        'en': 'Reward not found',
        'uz': 'Mukofot topilmadi',
        'ru': 'Награда не найдена'
    },
    'api.loyalty.error.recipient_not_found': {
        'en': 'Recipient not found',
        'uz': 'Qabul qiluvchi topilmadi',
        'ru': 'Получатель не найден'
    },
    'api.loyalty.error.invalid_transaction_type': {
        'en': 'Invalid transaction type',
        'uz': 'Tranzaksiya turi noto\'g\'ri',
        'ru': 'Недопустимый тип транзакции'
    },
    'api.loyalty.error.invalid_status_value': {
        'en': 'Invalid status value',
        'uz': 'Holat qiymati noto\'g\'ri',
        'ru': 'Недопустимое значение статуса'
    },
    'api.loyalty.error.invalid_action_type': {
        'en': 'Invalid action type',
        'uz': 'Harakat turi noto\'g\'ri',
        'ru': 'Недопустимый тип действия'
    },
    'api.loyalty.error.invalid_start_date_format': {
        'en': 'Invalid start_date format',
        'uz': 'start_date formati noto\'g\'ri',
        'ru': 'Неверный формат start_date'
    },
    'api.loyalty.error.invalid_end_date_format': {
        'en': 'Invalid end_date format',
        'uz': 'end_date formati noto\'g\'ri',
        'ru': 'Неверный формат end_date'
    },
    'api.loyalty.error.insufficient_points': {
        'en': 'Insufficient AquaCoins balance',
        'uz': 'AquaCoins balansi yetarli emas',
        'ru': 'Недостаточно AquaCoins на балансе'
    },
    'api.loyalty.error.redemption_limit_reached': {
        'en': 'You have reached the redemption limit for this reward',
        'uz': 'Ushbu mukofot uchun ishlatish limitiga yetdingiz',
        'ru': 'Вы достигли лимита активации для этой награды'
    },
    'api.loyalty.error.reward_auto_applied': {
        'en': 'This reward is automatically applied by the system and cannot be manually redeemed',
        'uz': 'Bu mukofot tizim tomonidan avtomatik qo\'llanadi va qo\'lda ishlatib bo\'lmaydi',
        'ru': 'Эта награда применяется системой автоматически и не может быть активирована вручную'
    },
    'api.loyalty.error.reward_no_longer_available': {
        'en': 'Reward is no longer available',
        'uz': 'Mukofot endi mavjud emas',
        'ru': 'Награда больше недоступна'
    },
    'api.loyalty.error.points_amount_must_be_positive': {
        'en': 'AquaCoins amount must be positive',
        'uz': 'AquaCoins miqdori musbat bo\'lishi kerak',
        'ru': 'Количество AquaCoins должно быть положительным'
    },
    'api.loyalty.error.cannot_gift_to_self': {
        'en': 'Cannot gift AquaCoins to yourself',
        'uz': 'O\'zingizga AquaCoins sovg\'a qilib bo\'lmaydi',
        'ru': 'Нельзя подарить AquaCoins самому себе'
    },
    'api.loyalty.error.get_membership_tiers_failed': {
        'en': 'Failed to get membership tiers',
        'uz': 'A\'zolik darajalarini olishda xatolik',
        'ru': 'Не удалось получить уровни членства'
    },
    'api.loyalty.error.get_points_failed': {
        'en': 'Failed to retrieve AquaCoins information',
        'uz': 'AquaCoins ma\'lumotlarini olishda xatolik',
        'ru': 'Не удалось получить информацию об AquaCoins'
    },
    'api.loyalty.error.get_account_failed': {
        'en': 'Failed to get loyalty account',
        'uz': 'Sodiqlik hisobini olishda xatolik',
        'ru': 'Не удалось получить аккаунт лояльности'
    },
    'api.loyalty.error.get_history_failed': {
        'en': 'Failed to get loyalty history',
        'uz': 'Sodiqlik tarixini olishda xatolik',
        'ru': 'Не удалось получить историю лояльности'
    },
    'api.loyalty.error.get_profile_failed': {
        'en': 'Failed to get loyalty profile',
        'uz': 'Sodiqlik profilini olishda xatolik',
        'ru': 'Не удалось получить профиль лояльности'
    },
    'api.loyalty.error.get_points_history_failed': {
        'en': 'Failed to get AquaCoins history',
        'uz': 'AquaCoins tarixini olishda xatolik',
        'ru': 'Не удалось получить историю AquaCoins'
    },
    'api.loyalty.error.get_rewards_failed': {
        'en': 'Failed to get rewards',
        'uz': 'Mukofotlarni olishda xatolik',
        'ru': 'Не удалось получить награды'
    },
    'api.loyalty.error.get_reward_details_failed': {
        'en': 'Failed to get reward details',
        'uz': 'Mukofot tafsilotlarini olishda xatolik',
        'ru': 'Не удалось получить детали награды'
    },
    'api.loyalty.error.redeem_reward_failed': {
        'en': 'Failed to redeem reward',
        'uz': 'Mukofotni ishlatishda xatolik',
        'ru': 'Не удалось активировать награду'
    },
    'api.loyalty.error.get_redemption_history_failed': {
        'en': 'Failed to get redemption history',
        'uz': 'Ishlatish tarixini olishda xatolik',
        'ru': 'Не удалось получить историю активаций'
    },
    'api.loyalty.error.get_programs_failed': {
        'en': 'Failed to get loyalty programs',
        'uz': 'Sodiqlik dasturlarini olishda xatolik',
        'ru': 'Не удалось получить программы лояльности'
    },
    'api.loyalty.error.earn_points_failed': {
        'en': 'Failed to award AquaCoins',
        'uz': 'AquaCoins hisobga qo‘shishda xatolik',
        'ru': 'Не удалось начислить AquaCoins'
    },
    'api.loyalty.error.get_referral_info_failed': {
        'en': 'Failed to get referral info',
        'uz': 'Taklif ma\'lumotlarini olishda xatolik',
        'ru': 'Не удалось получить информацию о рефералах'
    },
    'api.loyalty.error.get_statistics_failed': {
        'en': 'Failed to get loyalty statistics',
        'uz': 'Sodiqlik statistikasini olishda xatolik',
        'ru': 'Не удалось получить статистику лояльности'
    },
    'api.loyalty.error.get_challenges_failed': {
        'en': 'Failed to get loyalty challenges',
        'uz': 'Sodiqlik vazifalarini olishda xatolik',
        'ru': 'Не удалось получить задания лояльности'
    },
    'api.loyalty.error.get_tier_benefits_failed': {
        'en': 'Failed to get tier benefits',
        'uz': 'Daraja imtiyozlarini olishda xatolik',
        'ru': 'Не удалось получить преимущества уровня'
    },
    'api.loyalty.error.gift_points_failed': {
        'en': 'Failed to gift AquaCoins',
        'uz': 'AquaCoins sovg\'a qilishda xatolik',
        'ru': 'Не удалось подарить AquaCoins'
    },
    'api.loyalty.error.not_eligible': {
        'en': 'The loyalty program is not available for your account.',
        'uz': 'Sodiqlik dasturi hisobingiz uchun mavjud emas.',
        'ru': 'Программа лояльности недоступна для вашего аккаунта.'
    },
    'api.loyalty.tier_impact_confirmation': {
        'en': '{count} members hold this tier\'s badge and no longer meet its requirements under this change. '
              'They keep their current benefits. Confirm to proceed.',
        'uz': "Ushbu daraja nishoniga ega {count} a'zo ushbu o'zgarishdan so'ng uning shartlariga javob bermaydi. "
              "Ularning joriy imtiyozlari saqlanib qoladi. Davom etish uchun tasdiqlang.",
        'ru': '{count} участников имеют бейдж этого уровня и больше не соответствуют его условиям после '
              'этого изменения. Их текущие привилегии сохраняются. Подтвердите, чтобы продолжить.'
    },

    # ============================================================================
    # API - Admin/Notifications Success Messages
    # ============================================================================
    'api.admin.success.blog_post_deleted': {
        'en': 'Blog post deleted successfully',
        'uz': 'Blog posti muvaffaqiyatli o\'chirildi',
        'ru': 'Пост блога успешно удален'
    },
    'api.admin.success.campaign_deactivated': {
        'en': 'Campaign deactivated successfully',
        'uz': 'Kampaniya muvaffaqiyatli o\'chirildi',
        'ru': 'Кампания успешно деактивирована'
    },
    'api.admin.success.campaign_deleted': {
        'en': 'Campaign deleted successfully',
        'uz': 'Kampaniya muvaffaqiyatli o\'chirildi',
        'ru': 'Кампания успешно удалена'
    },
    'api.admin.success.category_deleted': {
        'en': 'Category deleted successfully',
        'uz': 'Kategoriya muvaffaqiyatli o\'chirildi',
        'ru': 'Категория успешно удалена'
    },
    'api.admin.success.category_order_updated': {
        'en': 'Category order updated successfully',
        'uz': 'Kategoriya tartibi muvaffaqiyatli yangilandi',
        'ru': 'Порядок категорий успешно обновлен'
    },
    'api.admin.success.delivery_route_deleted': {
        'en': 'Delivery route deleted successfully',
        'uz': 'Yetkazib berish marshruti muvaffaqiyatli o\'chirildi',
        'ru': 'Маршрут доставки успешно удален'
    },
    'api.admin.success.loyalty_program_deleted': {
        'en': 'Loyalty program deleted successfully',
        'uz': 'Sodiqlik dasturi muvaffaqiyatli o\'chirildi',
        'ru': 'Программа лояльности успешно удалена'
    },
    'api.admin.success.loyalty_reward_deactivated': {
        'en': 'Loyalty reward deactivated successfully',
        'uz': 'Sodiqlik mukofoti muvaffaqiyatli o\'chirildi',
        'ru': 'Награда лояльности успешно деактивирована'
    },
    'api.admin.success.loyalty_reward_deleted': {
        'en': 'Loyalty reward deleted successfully',
        'uz': 'Sodiqlik mukofoti muvaffaqiyatli o\'chirildi',
        'ru': 'Награда лояльности успешно удалена'
    },
    'api.admin.success.price_rule_deleted': {
        'en': 'Price rule deleted successfully',
        'uz': 'Narx qoidasi muvaffaqiyatli o\'chirildi',
        'ru': 'Правило ценообразования успешно удалено'
    },
    'api.admin.success.review_deleted': {
        'en': 'Review deleted successfully',
        'uz': 'Sharh muvaffaqiyatli o\'chirildi',
        'ru': 'Отзыв успешно удален'
    },
    'api.admin.success.template_deactivated': {
        'en': 'Template deactivated successfully',
        'uz': 'Shablon muvaffaqiyatli o\'chirildi',
        'ru': 'Шаблон успешно деактивирован'
    },
    'api.admin.success.time_slot_deleted': {
        'en': 'Time slot deleted successfully',
        'uz': 'Vaqt oralig\'i muvaffaqiyatli o\'chirildi',
        'ru': 'Временной слот успешно удален'
    },
    'api.admin.success.time_slot_updated': {
        'en': 'Time slot updated successfully',
        'uz': 'Vaqt oralig\'i muvaffaqiyatli yangilandi',
        'ru': 'Временной слот успешно обновлен'
    },
    'api.admin.success.translation_deleted': {
        'en': 'Translation deleted successfully',
        'uz': 'Tarjima muvaffaqiyatli o\'chirildi',
        'ru': 'Перевод успешно удален'
    },
    'api.admin.success.translation_updated': {
        'en': 'Translation updated successfully',
        'uz': 'Tarjima muvaffaqiyatli yangilandi',
        'ru': 'Перевод успешно обновлен'
    },
    'ui.common.cancel': {
        'en': 'Cancel',
        'uz': 'Bekor qilish',
        'ru': 'Отмена'
    },
    # `close` and `error_occurred` are the two shared words the admin UI needed
    # that had no dotted row yet. They belong here, in the shared `ui` category,
    # NOT as bare keys in a feature's ui_* seed: `translations` is unique on
    # (key, language) only, so a bare generic word is a single row two seeds
    # fight over. (`ui.close` exists in some databases but is seeded by nothing;
    # this is the managed row.)
    'ui.common.close': {
        'en': 'Close',
        'uz': 'Yopish',
        'ru': 'Закрыть'
    },
    'ui.common.error_occurred': {
        'en': 'An error occurred',
        'uz': 'Xatolik yuz berdi',
        'ru': 'Произошла ошибка'
    },
    'ui.common.edit': {
        'en': 'Edit',
        'uz': 'Tahrirlash',
        'ru': 'Редактировать'
    },
    'ui.common.remove': {
        'en': 'Remove',
        'uz': 'Olib tashlash',
        'ru': 'Удалить'
    },
    'ui.common.save': {
        'en': 'Save',
        'uz': 'Saqlash',
        'ru': 'Сохранить'
    },
    'ui.common.status': {
        'en': 'Status',
        'uz': 'Holat',
        'ru': 'Статус'
    },
    'ui.nav.corporate_contracts': {
        'en': 'Corporate Contracts',
        'uz': 'Korporativ shartnomalar',
        'ru': 'Корпоративные договоры'
    },
    'ui.nav.loyalty': {
        'en': 'Loyalty',
        'uz': 'Sodiqlik dasturi',
        'ru': 'Лояльность'
    },
    'ui.nav.loyalty_members': {
        'en': 'Members',
        'uz': 'A\'zolar',
        'ru': 'Участники'
    },
    'ui.nav.loyalty_programs': {
        'en': 'Programs',
        'uz': 'Dasturlar',
        'ru': 'Программы'
    },
    'ui.nav.loyalty_rewards': {
        'en': 'Rewards',
        'uz': 'Mukofotlar',
        'ru': 'Награды'
    },
    'ui.nav.outlets': {
        'en': 'Outlets',
        'uz': 'Savdo nuqtalari',
        'ru': 'Торговые точки'
    },
    'ui.nav.sales_agents': {
        'en': 'Sales Agents',
        'uz': 'Savdo agentlari',
        'ru': 'Торговые агенты'
    },
    'ui.nav.sales_compensation': {
        'en': 'Compensation',
        'uz': 'Ish haqi',
        'ru': 'Оплата труда'
    },
    'ui.nav.sales': {
        'en': 'Sales',
        'uz': 'Savdo',
        'ru': 'Продажи'
    },
    'ui.nav.visits': {
        'en': 'Visits',
        'uz': 'Tashriflar',
        'ru': 'Визиты'
    },
    'ui.nav.sales_penalty_proposals': {
        'en': 'Penalty proposals',
        'uz': 'Jarima takliflari',
        'ru': 'Предложения штрафов'
    },
    'ui.nav.sales_order_approvals': {
        'en': 'Order approvals',
        'uz': 'Buyurtmalarni tasdiqlash',
        'ru': 'Одобрение заказов'
    },
    'ui.analytics.avg_redemption_value': {
        'en': 'Average Redemption Value',
        'uz': 'O\'rtacha yechib olish qiymati',
        'ru': 'Средняя стоимость списания'
    },
    'ui.analytics.loyalty': {
        'en': 'Loyalty',
        'uz': 'Sodiqlik dasturi',
        'ru': 'Лояльность'
    },
    'ui.analytics.loyalty_points_earned': {
        'en': 'AquaCoins Earned',
        'uz': 'Hisoblangan AquaCoinlar',
        'ru': 'Начисленные AquaCoins'
    },
    'ui.analytics.loyalty_points_redeemed': {
        'en': 'AquaCoins Redeemed',
        'uz': 'Ishlatilgan AquaCoins',
        'ru': 'Использованные AquaCoins'
    },
    'ui.analytics.loyalty_points_trend': {
        'en': 'AquaCoins Trend',
        'uz': 'AquaCoins dinamikasi',
        'ru': 'Динамика AquaCoins'
    },
    'ui.analytics.members': {
        'en': 'Members',
        'uz': 'A\'zolar',
        'ru': 'Участники'
    },
    'ui.analytics.points': {
        'en': 'AquaCoins',
        'uz': 'AquaCoinlar',
        'ru': 'AquaCoins'
    },
    'ui.analytics.points_in_circulation': {
        'en': 'AquaCoins In Circulation',
        'uz': 'Muomaladagi AquaCoinlar',
        'ru': 'AquaCoins в обороте'
    },
    'ui.analytics.program': {
        'en': 'Program',
        'uz': 'Dastur',
        'ru': 'Программа'
    },
    'ui.analytics.program_breakdown': {
        'en': 'Program Breakdown',
        'uz': 'Dasturlar kesimidagi ko\'rsatkichlar',
        'ru': 'Разбивка по программам'
    },
    'ui.analytics.redemptions': {
        'en': 'Redemptions',
        'uz': 'Yechib olishlar',
        'ru': 'Списания'
    },
    'ui.analytics.rewards': {
        'en': 'Rewards',
        'uz': 'Mukofotlar',
        'ru': 'Награды'
    },
    'ui.analytics.tier_distribution': {
        'en': 'Tier Distribution',
        'uz': 'Darajalar taqsimoti',
        'ru': 'Распределение по уровням'
    },
    'ui.analytics.top_rewards': {
        'en': 'Top Rewards',
        'uz': 'Eng ommabop mukofotlar',
        'ru': 'Популярные награды'
    },
    'ui.analytics.total_loyalty_members': {
        'en': 'Total Loyalty Members',
        'uz': 'Jami sodiqlik a\'zolari',
        'ru': 'Всего участников программы'
    },
    'ui.analytics.total_redemptions': {
        'en': 'Total Redemptions',
        'uz': 'Jami yechib olishlar',
        'ru': 'Всего списаний'
    },
    'ui.analytics.customer_type': {
        'en': 'Customer Type',
        'uz': 'Mijoz turi',
        'ru': 'Тип клиента'
    },
    'ui.analytics.days_threshold': {
        'en': 'Days Threshold',
        'uz': 'Kunlar chegarasi',
        'ru': 'Порог в днях'
    },
    'ui.analytics.inactive_customers': {
        'en': 'Inactive Customers',
        'uz': 'Faol bo\'lmagan mijozlar',
        'ru': 'Неактивные клиенты'
    },
    'ui.analytics.inactive_customers_list': {
        'en': 'Inactive Customers List',
        'uz': 'Faol bo\'lmagan mijozlar ro\'yxati',
        'ru': 'Список неактивных клиентов'
    },
    'ui.analytics.inactive_total': {
        'en': 'Total Inactive',
        'uz': 'Jami faol bo\'lmaganlar',
        'ru': 'Всего неактивных'
    },
    'ui.analytics.include_never_ordered': {
        'en': 'Include Never-Ordered',
        'uz': 'Hech qachon buyurtma qilmaganlarni qo\'shish',
        'ru': 'Включая никогда не заказывавших'
    },
    'ui.analytics.last_order': {
        'en': 'Last Order',
        'uz': 'Oxirgi buyurtma',
        'ru': 'Последний заказ'
    },
    'ui.analytics.name': {
        'en': 'Name',
        'uz': 'Ismi',
        'ru': 'Имя'
    },
    'ui.analytics.never': {
        'en': 'Never',
        'uz': 'Hech qachon',
        'ru': 'Никогда'
    },
    'ui.analytics.phone': {
        'en': 'Phone',
        'uz': 'Telefon',
        'ru': 'Телефон'
    },
    'ui.analytics.region': {
        'en': 'Region',
        'uz': 'Hudud',
        'ru': 'Регион'
    },
    'ui.analytics.total_orders': {
        'en': 'Total Orders',
        'uz': 'Jami buyurtmalar',
        'ru': 'Всего заказов'
    },
    'ui.analytics.total_spent': {
        'en': 'Total Spent',
        'uz': 'Jami sarflangan',
        'ru': 'Всего потрачено'
    },
    'ui.analytics.type_all': {
        'en': 'All',
        'uz': 'Hammasi',
        'ru': 'Все'
    },
    'ui.analytics.type_grocery': {
        'en': 'Grocery',
        'uz': 'Do\'kon',
        'ru': 'Магазин'
    },
    'ui.analytics.type_individual': {
        'en': 'Individual',
        'uz': 'Jismoniy shaxs',
        'ru': 'Физическое лицо'
    },
    'ui.analytics.type_workplace': {
        'en': 'Workplace',
        'uz': 'Ish joyi',
        'ru': 'Рабочее место'
    },
    'ui.loyalty.actions': {
        'en': 'Actions',
        'uz': 'Amallar',
        'ru': 'Действия'
    },
    'ui.loyalty.active': {
        'en': 'Active',
        'uz': 'Faol',
        'ru': 'Активно'
    },
    'ui.loyalty.active_members': {
        'en': 'Active Members',
        'uz': 'Faol a\'zolar',
        'ru': 'Активные участники'
    },
    'ui.loyalty.active_programs': {
        'en': 'Active Programs',
        'uz': 'Faol dasturlar',
        'ru': 'Активные программы'
    },
    'ui.loyalty.active_rewards': {
        'en': 'Active Rewards',
        'uz': 'Faol mukofotlar',
        'ru': 'Активные награды'
    },
    'ui.loyalty.avg_points_per_member': {
        'en': 'Average AquaCoins per Member',
        'uz': 'Bir a\'zoga o\'rtacha AquaCoins',
        'ru': 'Среднее число AquaCoins на участника'
    },
    'ui.loyalty.birthday_bonus': {
        'en': 'Birthday Bonus',
        'uz': 'Tug\'ilgan kun bonusi',
        'ru': 'Бонус ко дню рождения'
    },
    'ui.loyalty.cancel': {
        'en': 'Cancel',
        'uz': 'Bekor qilish',
        'ru': 'Отмена'
    },
    'ui.loyalty.create': {
        'en': 'Create',
        'uz': 'Yaratish',
        'ru': 'Создать'
    },
    'ui.loyalty.create_program': {
        'en': 'Create Program',
        'uz': 'Dastur yaratish',
        'ru': 'Создать программу'
    },
    'ui.loyalty.create_reward': {
        'en': 'Create Reward',
        'uz': 'Mukofot yaratish',
        'ru': 'Создать награду'
    },
    'ui.loyalty.create_success': {
        'en': 'Program created successfully',
        'uz': 'Dastur muvaffaqiyatli yaratildi',
        'ru': 'Программа успешно создана'
    },
    'ui.loyalty.create_tier': {
        'en': 'Create Tier',
        'uz': 'Daraja yaratish',
        'ru': 'Создать уровень'
    },
    'ui.loyalty.created': {
        'en': 'Created',
        'uz': 'Yaratilgan',
        'ru': 'Создано'
    },
    'ui.loyalty.current_points': {
        'en': 'Current AquaCoins',
        'uz': 'Joriy AquaCoins',
        'ru': 'Текущие AquaCoins'
    },
    'ui.loyalty.customer': {
        'en': 'Customer',
        'uz': 'Mijoz',
        'ru': 'Клиент'
    },
    'ui.loyalty.default_program': {
        'en': 'Default Program',
        'uz': 'Asosiy dastur',
        'ru': 'Программа по умолчанию'
    },
    'ui.loyalty.default_program_warning': {
        'en': 'Only one loyalty program should be marked as default.',
        'uz': 'Faqat bitta sodiqlik dasturi asosiy sifatida belgilanishi kerak.',
        'ru': 'Только одна программа лояльности должна быть отмечена как основная.'
    },
    # The delete confirmations name what they delete as an i18next var (owner-decisions batch O5).
    'ui.loyalty.delete_confirm_message': {
        'en': 'Are you sure you want to delete the loyalty program {{name}}?',
        'uz': "{{name}} sodiqlik dasturini o'chirishni tasdiqlaysizmi?",  # NATIVE-READ
        'ru': 'Вы уверены, что хотите удалить программу лояльности {{name}}?',  # NATIVE-READ
    },
    'ui.loyalty.delete_confirm_title': {
        'en': 'Delete Program',
        'uz': 'Dasturni o\'chirish',
        'ru': 'Удалить программу'
    },
    'ui.loyalty.delete_success': {
        'en': 'Program deleted successfully',
        'uz': 'Dastur muvaffaqiyatli o\'chirildi',
        'ru': 'Программа успешно удалена'
    },
    'ui.loyalty.delete_tier_confirm_message': {
        'en': 'Are you sure you want to delete the tier {{name}}?',
        'uz': "{{name}} darajasini o'chirishni tasdiqlaysizmi?",  # NATIVE-READ
        'ru': 'Вы уверены, что хотите удалить уровень {{name}}?',  # NATIVE-READ
    },
    'ui.loyalty.delete_tier_confirm_title': {
        'en': 'Delete Tier',
        'uz': 'Darajani o\'chirish',
        'ru': 'Удалить уровень'
    },
    'ui.loyalty.description': {
        'en': 'Description',
        'uz': 'Tavsif',
        'ru': 'Описание'
    },
    'ui.loyalty.discount': {
        'en': 'Discount',
        'uz': 'Chegirma',
        'ru': 'Скидка'
    },
    'ui.loyalty.discount_help': {
        'en': 'Taken off cash-on-delivery orders customers place themselves in the Telegram bot or on the website. Not applied to orders entered by staff (admin, call centre, sales agents) or to subscription orders.',
        'uz': "Mijozlar Telegram bot yoki sayt orqali o'zlari beradigan, yetkazib berishda to'lanadigan buyurtmalarga qo'llaniladi. Xodimlar (admin, call-markaz, savdo agentlari) kiritgan buyurtmalarga va obuna buyurtmalariga qo'llanilmaydi.",
        'ru': 'Применяется к заказам с оплатой при доставке, которые клиенты оформляют сами в Telegram-боте или на сайте. Не применяется к заказам, введённым сотрудниками (админ, колл-центр, торговые агенты), и к заказам по подписке.'
    },
    'ui.loyalty.discount_type': {
        'en': 'Discount Type',
        'uz': 'Chegirma turi',
        'ru': 'Тип скидки'
    },
    'ui.loyalty.discount_value': {
        'en': 'Discount Value',
        'uz': 'Chegirma qiymati',
        'ru': 'Размер скидки'
    },
    'ui.loyalty.display_order': {
        'en': 'Display Order',
        'uz': 'Ko\'rsatish tartibi',
        'ru': 'Порядок отображения'
    },
    'ui.loyalty.edit_program': {
        'en': 'Edit Program',
        'uz': 'Dasturni tahrirlash',
        'ru': 'Редактировать программу'
    },
    'ui.loyalty.edit_reward': {
        'en': 'Edit Reward',
        'uz': 'Mukofotni tahrirlash',
        'ru': 'Редактировать награду'
    },
    'ui.loyalty.edit_tier': {
        'en': 'Edit Tier',
        'uz': 'Darajani tahrirlash',
        'ru': 'Редактировать уровень'
    },
    'ui.loyalty.export_data': {
        'en': 'Export Programs',
        'uz': 'Dasturlarni eksport qilish',
        'ru': 'Экспорт программ'
    },
    'ui.loyalty.export_members': {
        'en': 'Export Members',
        'uz': 'A\'zolarni eksport qilish',
        'ru': 'Экспорт участников'
    },
    'ui.loyalty.export_rewards': {
        'en': 'Export Rewards',
        'uz': 'Mukofotlarni eksport qilish',
        'ru': 'Экспорт наград'
    },
    'ui.loyalty.featured': {
        'en': 'Featured',
        'uz': 'Ajratilgan',
        'ru': 'Рекомендуемое'
    },
    'ui.loyalty.featured_rewards': {
        'en': 'Featured Rewards',
        'uz': 'Ajratilgan mukofotlar',
        'ru': 'Рекомендуемые награды'
    },
    'ui.loyalty.filter_by_status': {
        'en': 'Filter by status',
        'uz': 'Holat bo\'yicha filtrlash',
        'ru': 'Фильтр по статусу'
    },
    'ui.loyalty.form_description': {
        'en': 'Description',
        'uz': 'Tavsif',
        'ru': 'Описание'
    },
    'ui.loyalty.error.reward_product_not_eligible': {
        'en': 'A free-product reward cannot give away an accessory. Choose a water product.',
        'uz': 'Bepul mahsulot mukofoti aksessuar bera olmaydi. Suv mahsulotini tanlang.',  # NATIVE-READ
        'ru': 'Награда «бесплатный товар» не может выдавать аксессуар. Выберите товар-воду.',  # NATIVE-READ
    },
    'ui.loyalty.free_product': {
        'en': 'Free Product',
        'uz': 'Bepul mahsulot',
        'ru': 'Бесплатный товар'
    },
    'ui.loyalty.free_product_id': {
        'en': 'Free Product',
        'uz': 'Bepul mahsulot',
        'ru': 'Бесплатный товар'
    },
    'ui.loyalty.free_product_quantity': {
        'en': 'Quantity',
        'uz': 'Miqdori',
        'ru': 'Количество'
    },
    'ui.loyalty.image_url': {
        'en': 'Image URL',
        'uz': 'Rasm URL manzili',
        'ru': 'URL изображения'
    },
    'ui.loyalty.last_activity': {
        'en': 'Last Activity',
        'uz': 'Oxirgi faollik',
        'ru': 'Последняя активность'
    },
    'ui.loyalty.max_points': {
        'en': 'Maximum AquaCoins',
        'uz': 'Maksimal AquaCoins',
        'ru': 'Максимум AquaCoins'
    },
    'ui.loyalty.max_redemptions': {
        'en': 'Maximum Redemptions',
        'uz': 'Maksimal yechib olishlar',
        'ru': 'Максимум списаний'
    },
    'ui.loyalty.max_uses_per_user': {
        'en': 'Max Uses per User',
        'uz': 'Bir foydalanuvchi uchun maksimal ishlatish',
        'ru': 'Максимум использований на пользователя'
    },
    'ui.loyalty.member_details': {
        'en': 'Member Details',
        'uz': 'A\'zo tafsilotlari',
        'ru': 'Детали участника'
    },
    'ui.loyalty.member_not_found': {
        'en': 'Member not found',
        'uz': 'A\'zo topilmadi',
        'ru': 'Участник не найден'
    },
    'ui.loyalty.member_since': {
        'en': 'Member Since',
        'uz': 'A\'zolikka qo\'shilgan sana',
        'ru': 'Участник с'
    },
    'ui.loyalty.min_order_value': {
        'en': 'Minimum Order Value',
        'uz': 'Minimal buyurtma summasi',
        'ru': 'Минимальная сумма заказа'
    },
    'ui.loyalty.min_points': {
        'en': 'Minimum AquaCoins',
        'uz': 'Minimal AquaCoins',
        'ru': 'Минимум AquaCoins'
    },
    'ui.loyalty.min_redemption_points': {
        'en': 'Minimum Redemption AquaCoins',
        'uz': 'Minimal yechib olish AquaCoins',
        'ru': 'Минимум AquaCoins для списания'
    },
    'ui.loyalty.multiplier': {
        'en': 'Multiplier',
        'uz': 'Ko\'paytirgich',
        'ru': 'Множитель'
    },
    'ui.loyalty.no_members': {
        'en': 'No loyalty members found',
        'uz': 'Sodiqlik a\'zolari topilmadi',
        'ru': 'Участники программы не найдены'
    },
    'ui.loyalty.no_programs': {
        'en': 'No loyalty programs found',
        'uz': 'Sodiqlik dasturlari topilmadi',
        'ru': 'Программы лояльности не найдены'
    },
    'ui.loyalty.no_recent_activity': {
        'en': 'No recent transactions',
        'uz': 'So\'nggi tranzaksiyalar yo\'q',
        'ru': 'Недавних транзакций нет'
    },
    'ui.loyalty.no_recent_redemptions': {
        'en': 'No recent redemptions',
        'uz': 'So\'nggi yechib olishlar yo\'q',
        'ru': 'Недавних списаний нет'
    },
    'ui.loyalty.no_rewards': {
        'en': 'No rewards found',
        'uz': 'Mukofotlar topilmadi',
        'ru': 'Награды не найдены'
    },
    'ui.loyalty.no_tiers': {
        'en': 'No tiers configured',
        'uz': 'Darajalar sozlanmagan',
        'ru': 'Уровни не настроены'
    },
    'ui.loyalty.points_cost': {
        'en': 'AquaCoins Cost',
        'uz': 'AquaCoins qiymati',
        'ru': 'Стоимость в AquaCoins'
    },
    'ui.loyalty.points_distributed': {
        'en': 'AquaCoins In Circulation',
        'uz': 'Muomaladagi AquaCoinlar',
        'ru': 'AquaCoins в обороте'
    },
    'ui.loyalty.points_expiry_days': {
        'en': 'AquaCoins Expiry Days',
        'uz': 'AquaCoinlar amal qilish muddati',
        'ru': 'Срок действия AquaCoins в днях'
    },
    'ui.loyalty.points_range': {
        'en': 'AquaCoins Range',
        'uz': 'AquaCoins oralig\'i',
        'ru': 'Диапазон AquaCoins'
    },
    'ui.loyalty.program': {
        'en': 'Program',
        'uz': 'Dastur',
        'ru': 'Программа'
    },
    'ui.loyalty.program_name': {
        'en': 'Program Name',
        'uz': 'Dastur nomi',
        'ru': 'Название программы'
    },
    'ui.loyalty.recent_activity': {
        'en': 'Recent Transactions',
        'uz': 'So\'nggi tranzaksiyalar',
        'ru': 'Недавние транзакции'
    },
    'ui.loyalty.transactions': {
        'en': 'Transactions',
        'uz': 'Tranzaksiyalar',
        'ru': 'Транзакции'
    },
    'ui.loyalty.recent_redemptions': {
        'en': 'Recent Redemptions',
        'uz': 'So\'nggi yechib olishlar',
        'ru': 'Недавние списания'
    },
    'ui.loyalty.redemptions': {
        'en': 'Redemptions',
        'uz': 'Yechib olishlar',
        'ru': 'Списания'
    },
    'ui.loyalty.referral_bonus': {
        'en': 'Referral Bonus',
        'uz': 'Referal bonusi',
        'ru': 'Реферальный бонус'
    },
    'ui.loyalty.reward_create_success': {
        'en': 'Reward created successfully',
        'uz': 'Mukofot muvaffaqiyatli yaratildi',
        'ru': 'Награда успешно создана'
    },
    'ui.loyalty.reward_delete_confirm_message': {
        'en': 'Are you sure you want to delete the reward {{name}}?',
        'uz': "{{name}} mukofotini o'chirishni tasdiqlaysizmi?",  # NATIVE-READ
        'ru': 'Вы уверены, что хотите удалить награду {{name}}?',  # NATIVE-READ
    },
    'ui.loyalty.reward_delete_confirm_title': {
        'en': 'Delete Reward',
        'uz': 'Mukofotni o\'chirish',
        'ru': 'Удалить награду'
    },
    'ui.loyalty.reward_delete_success': {
        'en': 'Reward deleted successfully',
        'uz': 'Mukofot muvaffaqiyatli o\'chirildi',
        'ru': 'Награда успешно удалена'
    },
    'ui.loyalty.reward_details': {
        'en': 'Reward Details',
        'uz': 'Mukofot tafsilotlari',
        'ru': 'Детали награды'
    },
    'ui.loyalty.reward_name': {
        'en': 'Reward Name',
        'uz': 'Mukofot nomi',
        'ru': 'Название награды'
    },
    'ui.loyalty.reward_update_success': {
        'en': 'Reward updated successfully',
        'uz': 'Mukofot muvaffaqiyatli yangilandi',
        'ru': 'Награда успешно обновлена'
    },
    'ui.loyalty.search_members': {
        'en': 'Search members',
        'uz': 'A\'zolarni qidirish',
        'ru': 'Поиск участников'
    },
    'ui.loyalty.search_programs': {
        'en': 'Search programs',
        'uz': 'Dasturlarni qidirish',
        'ru': 'Поиск программ'
    },
    'ui.loyalty.search_rewards': {
        'en': 'Search rewards',
        'uz': 'Mukofotlarni qidirish',
        'ru': 'Поиск наград'
    },
    'ui.loyalty.signup_bonus': {
        'en': 'Signup Bonus',
        'uz': 'Ro\'yxatdan o\'tish bonusi',
        'ru': 'Бонус за регистрацию'
    },
    'ui.loyalty.sort_order': {
        'en': 'Sort Order',
        'uz': 'Saralash tartibi',
        'ru': 'Порядок сортировки'
    },
    'ui.loyalty.status': {
        'en': 'Status',
        'uz': 'Holat',
        'ru': 'Статус'
    },
    'ui.loyalty.tab_programs': {
        'en': 'Programs',
        'uz': 'Dasturlar',
        'ru': 'Программы'
    },
    'ui.loyalty.tab_tiers': {
        'en': 'Tiers',
        'uz': 'Darajalar',
        'ru': 'Уровни'
    },
    'ui.loyalty.terms': {
        'en': 'Terms & Conditions',
        'uz': 'Shartlar va qoidalar',
        'ru': 'Условия и правила'
    },
    'ui.loyalty.tier': {
        'en': 'Tier',
        'uz': 'Daraja',
        'ru': 'Уровень'
    },
    'ui.loyalty.tier_color': {
        'en': 'Tier Color',
        'uz': 'Daraja rangi',
        'ru': 'Цвет уровня'
    },
    'ui.loyalty.tier_create_success': {
        'en': 'Tier created successfully',
        'uz': 'Daraja muvaffaqiyatli yaratildi',
        'ru': 'Уровень успешно создан'
    },
    'ui.loyalty.tier_delete_success': {
        'en': 'Tier deleted successfully',
        'uz': 'Daraja muvaffaqiyatli o\'chirildi',
        'ru': 'Уровень успешно удалён'
    },
    'ui.loyalty.tier_icon': {
        'en': 'Tier Icon',
        'uz': 'Daraja belgisi',
        'ru': 'Иконка уровня'
    },
    'ui.loyalty.tier_name': {
        'en': 'Tier Name',
        'uz': 'Daraja nomi',
        'ru': 'Название уровня'
    },
    'ui.loyalty.tier_update_success': {
        'en': 'Tier updated successfully',
        'uz': 'Daraja muvaffaqiyatli yangilandi',
        'ru': 'Уровень успешно обновлён'
    },
    'ui.loyalty.tiers': {
        'en': 'Tiers',
        'uz': 'Darajalar',
        'ru': 'Уровни'
    },
    'ui.loyalty.total_earned': {
        'en': 'Total Earned',
        'uz': 'Jami yig\'ilgan',
        'ru': 'Всего начислено'
    },
    'ui.loyalty.total_members': {
        'en': 'Total Members',
        'uz': 'Jami a\'zolar',
        'ru': 'Всего участников'
    },
    'ui.loyalty.total_programs': {
        'en': 'Total Programs',
        'uz': 'Jami dasturlar',
        'ru': 'Всего программ'
    },
    'ui.loyalty.total_rewards': {
        'en': 'Total Rewards',
        'uz': 'Jami mukofotlar',
        'ru': 'Всего наград'
    },
    'ui.loyalty.type': {
        'en': 'Type',
        'uz': 'Turi',
        'ru': 'Тип'
    },
    'ui.loyalty.update': {
        'en': 'Update',
        'uz': 'Yangilash',
        'ru': 'Обновить'
    },
    'ui.loyalty.update_program': {
        'en': 'Update Program',
        'uz': 'Dasturni yangilash',
        'ru': 'Обновить программу'
    },
    'ui.loyalty.update_success': {
        'en': 'Program updated successfully',
        'uz': 'Dastur muvaffaqiyatli yangilandi',
        'ru': 'Программа успешно обновлена'
    },
    'ui.loyalty.uzs_per_point': {
        'en': 'UZS per AquaCoin',
        'uz': 'Bir AquaCoin uchun UZS',
        'ru': 'UZS за AquaCoin'
    },
    'ui.loyalty.valid_from': {
        'en': 'Valid From',
        'uz': 'Amal boshlanishi',
        'ru': 'Действует с'
    },
    'ui.loyalty.valid_until': {
        'en': 'Valid Until',
        'uz': 'Amal qilish muddati',
        'ru': 'Действует до'
    },
    'ui.orders.payment_business_account': {
        'en': 'Business Account',
        'uz': 'Hisob raqami orqali',
        'ru': 'Безналичный счёт'
    },
    'ui.orders.order_create_validation_title': {
        'en': 'Could not create order',
        'uz': 'Buyurtmani yaratib bo\'lmadi',
        'ru': 'Не удалось создать заказ'
    },
    'ui.orders.origin': {
        'en': 'Origin',
        'uz': 'Manba',
        'ru': 'Источник'
    },
    'ui.orders.from_subscription': {
        'en': 'Subscription',
        'uz': 'Obuna',
        'ru': 'Подписка'
    },
    'ui.orders.one_off': {
        'en': 'One-off',
        'uz': 'Bir martalik',
        'ru': 'Разовый'
    },
    'ui.corporate.account': {
        'en': 'Account Number',
        'uz': 'Hisob raqami',
        'ru': 'Номер счёта'
    },
    'ui.corporate.active_contracts': {
        'en': 'Active Contracts',
        'uz': 'Faol shartnomalar',
        'ru': 'Активные договоры'
    },
    'ui.corporate.add_price_override': {
        'en': 'Add Price Override',
        'uz': 'Maxsus narx qo\'shish',
        'ru': 'Добавить особую цену'
    },
    'ui.corporate.amount': {
        'en': 'Amount',
        'uz': 'Summa',
        'ru': 'Сумма'
    },
    'ui.corporate.allows_debt': {
        'en': 'Allow contract debt',
        'uz': 'Shartnoma qarziga ruxsat berish',
        'ru': 'Разрешить долг по договору'
    },
    'ui.corporate.available': {
        'en': 'Available',
        'uz': 'Mavjud',
        'ru': 'Доступно'
    },
    'ui.corporate.balance': {
        'en': 'Balance',
        'uz': 'Balans',
        'ru': 'Баланс'
    },
    'ui.corporate.bank': {
        'en': 'Bank',
        'uz': 'Bank',
        'ru': 'Банк'
    },
    'ui.corporate.bank_details': {
        'en': 'Bank Details',
        'uz': 'Bank ma\'lumotlari',
        'ru': 'Банковские реквизиты'
    },
    'ui.corporate.consumed': {
        'en': 'Consumed',
        'uz': 'Sarflangan',
        'ru': 'Списано'
    },
    'ui.corporate.contract_create_failed': {
        'en': 'Failed to create contract',
        'uz': 'Shartnomani yaratib bo\'lmadi',
        'ru': 'Не удалось создать договор'
    },
    'ui.corporate.contract_created': {
        'en': 'Corporate contract created',
        'uz': 'Korporativ shartnoma yaratildi',
        'ru': 'Корпоративный договор создан'
    },
    'ui.corporate.contract_details': {
        'en': 'Contract Details',
        'uz': 'Shartnoma tafsilotlari',
        'ru': 'Детали договора'
    },
    'ui.corporate.contract_name': {
        'en': 'Contract Name',
        'uz': 'Shartnoma nomi',
        'ru': 'Название договора'
    },
    'ui.corporate.contract_name_required': {
        'en': 'Contract name is required',
        'uz': 'Shartnoma nomi majburiy',
        'ru': 'Название договора обязательно'
    },
    'ui.corporate.contract_number': {
        'en': 'Contract Number',
        'uz': 'Shartnoma raqami',
        'ru': 'Номер договора'
    },
    'ui.corporate.contract_number_required': {
        'en': 'Contract number is required',
        'uz': 'Shartnoma raqami majburiy',
        'ru': 'Номер договора обязателен'
    },
    'ui.corporate.contract_update_failed': {
        'en': 'Failed to update contract',
        'uz': 'Shartnomani yangilab bo\'lmadi',
        'ru': 'Не удалось обновить договор'
    },
    'ui.corporate.contract_updated': {
        'en': 'Corporate contract updated',
        'uz': 'Korporativ shartnoma yangilandi',
        'ru': 'Корпоративный договор обновлён'
    },
    'ui.corporate.contracts': {
        'en': 'Corporate Contracts',
        'uz': 'Korporativ shartnomalar',
        'ru': 'Корпоративные договоры'
    },
    'ui.corporate.contracts_with_debt': {
        'en': 'Contracts With Debt',
        'uz': 'Qarzdor shartnomalar',
        'ru': 'Договоры с задолженностью'
    },
    'ui.corporate.currency': {
        'en': 'Currency',
        'uz': 'Valyuta',
        'ru': 'Валюта'
    },
    'ui.corporate.customer': {
        'en': 'Customer',
        'uz': 'Mijoz',
        'ru': 'Клиент'
    },
    'ui.corporate.customer_required': {
        'en': 'Customer is required',
        'uz': 'Mijozni tanlash majburiy',
        'ru': 'Клиент обязателен'
    },
    'ui.corporate.debt': {
        'en': 'Debt',
        'uz': 'Qarz',
        'ru': 'Долг'
    },
    'ui.corporate.debt_allowed': {
        'en': 'Debt allowed',
        'uz': 'Qarzga ruxsat berilgan',
        'ru': 'Долг разрешён'
    },
    'ui.corporate.debt_disallowed': {
        'en': 'No debt',
        'uz': 'Qarzga ruxsat yo\'q',
        'ru': 'Без долга'
    },
    'ui.corporate.debt_policy': {
        'en': 'Debt Policy',
        'uz': 'Qarz siyosati',
        'ru': 'Политика долга'
    },
    'ui.corporate.edit_contract': {
        'en': 'Edit Contract',
        'uz': 'Shartnomani tahrirlash',
        'ru': 'Редактировать договор'
    },
    'ui.corporate.end_date': {
        'en': 'End Date',
        'uz': 'Tugash sanasi',
        'ru': 'Дата окончания'
    },
    'ui.corporate.error.bank_price_cash_only': {
        'en': 'This product is sold for cash only, so it cannot have a bank-transfer price. Leave that price empty; a cash price can be set.',
        'uz': 'Bu mahsulot faqat naqd pulga sotiladi, shuning uchun unga bank o\'tkazmasi narxini qo\'yib bo\'lmaydi. Bu narxni bo\'sh qoldiring; naqd narxni belgilash mumkin.',  # NATIVE-READ
        'ru': 'Этот товар продаётся только за наличные, поэтому для него нельзя задать цену банковского перевода. Оставьте эту цену пустой; цену за наличные задать можно.',  # NATIVE-READ
    },
    'ui.corporate.event_date': {
        'en': 'Created',
        'uz': 'Yaratilgan',
        'ru': 'Создано'
    },
    'ui.corporate.event_type': {
        'en': 'Event',
        'uz': 'Hodisa',
        'ru': 'Событие'
    },
    'ui.corporate.inn': {
        'en': 'INN',
        'uz': 'STIR',
        'ru': 'ИНН'
    },
    'ui.corporate.is_active': {
        'en': 'Contract is active',
        'uz': 'Shartnoma faol',
        'ru': 'Договор активен'
    },
    'ui.corporate.last_topup': {
        'en': 'Last Topup',
        'uz': 'Oxirgi to\'ldirish',
        'ru': 'Последнее пополнение'
    },
    'ui.corporate.ledger': {
        'en': 'Ledger',
        'uz': 'Harakatlar jurnali',
        'ru': 'Журнал операций'
    },
    'ui.corporate.manage_prices': {
        'en': 'Manage Prices',
        'uz': 'Narxlarni boshqarish',
        'ru': 'Управление ценами'
    },
    'ui.corporate.mfo': {
        'en': 'MFO',
        'uz': 'MFO',
        'ru': 'МФО'
    },
    'ui.corporate.new_contract': {
        'en': 'New Contract',
        'uz': 'Yangi shartnoma',
        'ru': 'Новый договор'
    },
    'ui.corporate.no_balance_products': {
        'en': 'No prepayment-eligible products configured yet.',
        'uz': 'Oldindan to\'lovga mos mahsulotlar hali sozlanmagan.',
        'ru': 'Товары, доступные для предоплаты, пока не настроены.'
    },
    'ui.corporate.no_ledger_entries': {
        'en': 'No ledger entries yet.',
        'uz': 'Harakatlar hali yo\'q.',
        'ru': 'Записей в журнале пока нет.'
    },
    'ui.corporate.no_overlap_conflicts': {
        'en': 'No overlapping active contract coverage found for the current selection.',
        'uz': 'Joriy tanlov uchun faol shartnomalar kesishuvi topilmadi.',
        'ru': 'Для текущего выбора пересечений активных договоров не найдено.'
    },
    'ui.corporate.no_price_overrides': {
        'en': 'No contract-specific price overrides yet.',
        'uz': 'Shartnomaga xos narxlar hali kiritilmagan.',
        'ru': 'Индивидуальные цены по договору пока не настроены.'
    },
    'ui.corporate.notes': {
        'en': 'Notes',
        'uz': 'Izohlar',
        'ru': 'Примечания'
    },
    'ui.corporate.open_ended': {
        'en': 'Open ended',
        'uz': 'Ochiq muddatli',
        'ru': 'Без даты окончания'
    },
    'ui.corporate.overlap_conflicts_found': {
        'en': 'Overlap conflicts found',
        'uz': 'Kesishuvlar topildi',
        'ru': 'Найдены пересечения'
    },
    'ui.corporate.overlap_preview_failed': {
        'en': 'Failed to preview overlaps',
        'uz': 'Kesishuvlarni oldindan ko\'rib bo\'lmadi',
        'ru': 'Не удалось показать пересечения'
    },
    'ui.corporate.period': {
        'en': 'Period',
        'uz': 'Davr',
        'ru': 'Период'
    },
    'ui.corporate.phone': {
        'en': 'Phone',
        'uz': 'Telefon',
        'ru': 'Телефон'
    },
    'ui.corporate.prepaid': {
        'en': 'Prepaid',
        'uz': 'Oldindan to\'langan',
        'ru': 'Предоплачено'
    },
    'ui.corporate.prepayment_eligible': {
        'en': 'Prepayment eligible',
        'uz': 'Oldindan to\'lovga mos',
        'ru': 'Доступно для предоплаты'
    },
    'ui.corporate.prepayment_scope': {
        'en': 'Prepayment Scope',
        'uz': 'Oldindan to\'lov qamrovi',
        'ru': 'Покрытие предоплаты'
    },
    'ui.corporate.preview_overlaps': {
        'en': 'Preview Overlaps',
        'uz': 'Kesishuvlarni tekshirish',
        'ru': 'Проверить пересечения'
    },
    'ui.corporate.price_override': {
        'en': 'Price Override',
        'uz': 'Maxsus narx',
        'ru': 'Особая цена'
    },
    'ui.corporate.price_overrides': {
        'en': 'Price Overrides',
        'uz': 'Maxsus narxlar',
        'ru': 'Особые цены'
    },
    'ui.corporate.prices_update_failed': {
        'en': 'Failed to update prices',
        'uz': 'Narxlarni yangilab bo\'lmadi',
        'ru': 'Не удалось обновить цены'
    },
    'ui.corporate.prices_updated': {
        'en': 'Contract prices updated',
        'uz': 'Shartnoma narxlari yangilandi',
        'ru': 'Цены по договору обновлены'
    },
    'ui.corporate.product': {
        'en': 'Product',
        'uz': 'Mahsulot',
        'ru': 'Товар'
    },
    'ui.corporate.product_required': {
        'en': 'Product is required',
        'uz': 'Mahsulotni tanlash majburiy',
        'ru': 'Товар обязателен'
    },
    'ui.corporate.products_in_debt': {
        'en': 'Products In Debt',
        'uz': 'Qarzdagi mahsulotlar',
        'ru': 'Товары в долге'
    },
    'ui.corporate.products_reserved': {
        'en': 'Reserved Products',
        'uz': 'Rezervdagi mahsulotlar',
        'ru': 'Зарезервированные товары'
    },
    'ui.corporate.reference': {
        'en': 'Transfer Reference',
        'uz': 'To\'lov havolasi',
        'ru': 'Референс перевода'
    },
    'ui.corporate.reserved': {
        'en': 'Reserved',
        'uz': 'Rezerv qilingan',
        'ru': 'Зарезервировано'
    },
    'ui.corporate.search_contracts': {
        'en': 'Search by contract, customer, phone',
        'uz': 'Shartnoma, mijoz yoki telefon bo\'yicha qidirish',
        'ru': 'Поиск по договору, клиенту или телефону'
    },
    'ui.corporate.select_contract_hint': {
        'en': 'Select a contract to view pricing, balances, and ledger entries.',
        'uz': 'Narxlar, balans va jurnal yozuvlarini ko\'rish uchun shartnomani tanlang.',
        'ru': 'Выберите договор, чтобы посмотреть цены, баланс и записи журнала.'
    },
    'ui.corporate.select_customer': {
        'en': 'Select customer',
        'uz': 'Mijozni tanlang',
        'ru': 'Выберите клиента'
    },
    'ui.corporate.select_product': {
        'en': 'Select product',
        'uz': 'Mahsulotni tanlang',
        'ru': 'Выберите товар'
    },
    'ui.corporate.start_date': {
        'en': 'Start Date',
        'uz': 'Boshlanish sanasi',
        'ru': 'Дата начала'
    },
    'ui.corporate.status': {
        'en': 'Status',
        'uz': 'Holat',
        'ru': 'Статус'
    },
    'ui.corporate.topup': {
        'en': 'Top Up',
        'uz': 'To\'ldirish',
        'ru': 'Пополнить'
    },
    'ui.corporate.topup_failed': {
        'en': 'Failed to apply topup',
        'uz': 'To\'ldirishni qo\'llab bo\'lmadi',
        'ru': 'Не удалось применить пополнение'
    },
    'ui.corporate.topup_success': {
        'en': 'Prepayment topup applied',
        'uz': 'Oldindan to\'lov to\'ldirildi',
        'ru': 'Предоплата пополнена'
    },
    'ui.corporate.total_contracts': {
        'en': 'Total Contracts',
        'uz': 'Jami shartnomalar',
        'ru': 'Всего договоров'
    },
    'ui.corporate.tracked_products': {
        'en': 'Tracked Products',
        'uz': 'Hisobga olinadigan mahsulotlar',
        'ru': 'Отслеживаемые товары'
    },
    'ui.corporate.unit_price': {
        'en': 'Unit Price',
        'uz': 'Birlik narxi',
        'ru': 'Цена за единицу'
    },
    'ui.corporate.business_account_price': {
        'en': 'Bank transfer price',
        'uz': "Bank o'tkazmasi narxi",
        'ru': 'Цена (перечисление)'
    },
    'ui.corporate.cash_price': {
        'en': 'Cash price',
        'uz': 'Naqd pul narxi',
        'ru': 'Цена (наличные)'
    },
    'ui.corporate.catalogue_price': {
        'en': 'Catalogue',
        'uz': 'Katalog',
        'ru': 'Каталог'
    },
    'ui.orders.payment_method_total_change': {
        'en': 'Total',
        'uz': 'Jami',
        'ru': 'Итого'
    },
    'ui.corporate.unit_price_required': {
        'en': 'Unit price is required',
        'uz': 'Birlik narxi majburiy',
        'ru': 'Цена за единицу обязательна'
    },
    'ui.corporate.units': {
        'en': 'Units',
        'uz': 'Dona',
        'ru': 'Единицы'
    },
    'ui.corporate.units_required': {
        'en': 'Units are required',
        'uz': 'Dona soni majburiy',
        'ru': 'Количество обязательно'
    },
    'ui.corporate.unknown_customer': {
        'en': 'Unknown',
        'uz': 'Noma\'lum',
        'ru': 'Неизвестно'
    },
    'ui.users.user_type': {
        'en': 'User Type',
        'uz': 'Foydalanuvchi turi',
        'ru': 'Тип пользователя'
    },
    'ui.users.select_user_type': {
        'en': 'Select user type',
        'uz': 'Foydalanuvchi turini tanlang',
        'ru': 'Выберите тип пользователя'
    },
    'ui.users.user_type_entity': {
        'en': 'Entity',
        'uz': 'Yuridik shaxs',
        'ru': 'Юридическое лицо'
    },
    'ui.users.user_type_individual': {
        'en': 'Individual',
        'uz': 'Jismoniy shaxs',
        'ru': 'Физическое лицо'
    },
    'ui.users.user_type_staff': {
        'en': 'Staff',
        'uz': 'Xodim',
        'ru': 'Сотрудник'
    },
    'ui.users.company_name': {
        'en': 'Company Name',
        'uz': 'Kompaniya nomi',
        'ru': 'Название компании'
    },
    'ui.users.company_name_required': {
        'en': 'Company name is required for entity users',
        'uz': 'Yuridik shaxs foydalanuvchilari uchun kompaniya nomi majburiy',
        'ru': 'Для юридических лиц название компании обязательно'
    },
    'ui.users.enter_company_name_optional': {
        'en': 'Enter company name (optional)',
        'uz': 'Kompaniya nomini kiriting (ixtiyoriy)',
        'ru': 'Введите название компании (необязательно)'
    },
    'ui.users.tax_id': {
        'en': 'Tax ID',
        'uz': 'STIR',
        'ru': 'ИНН'
    },
    'ui.users.invalid_tax_id': {
        'en': 'Use 5-20 uppercase letters, digits, or dashes',
        'uz': '5-20 ta katta harf, raqam yoki chiziqchadan foydalaning',
        'ru': 'Используйте 5-20 заглавных букв, цифр или дефисов'
    },
    'ui.users.enter_tax_id_optional': {
        'en': 'Enter tax ID (optional)',
        'uz': 'STIRni kiriting (ixtiyoriy)',
        'ru': 'Введите ИНН (необязательно)'
    },
    'ui.users.entity_client': {
        'en': 'Entity client',
        'uz': 'Yuridik mijoz',
        'ru': 'Юридический клиент'
    },
    'ui.users.entity_client_note': {
        'en': 'Users created with user type "Entity" become selectable in the Corporate Contracts screen.',
        'uz': '"Yuridik shaxs" turi bilan yaratilgan foydalanuvchilar Corporate Contracts sahifasida tanlanadi.',
        'ru': 'Пользователи с типом "Юридическое лицо" становятся доступными для выбора на экране Corporate Contracts.'
    },
    'ui.users.entity_subtype': {
        'en': 'Entity Subtype',
        'uz': 'Yuridik shaxs kichik turi',
        'ru': 'Подтип юр. лица'
    },
    'ui.users.select_entity_subtype': {
        'en': 'Select subtype',
        'uz': 'Kichik turini tanlang',
        'ru': 'Выберите подтип'
    },
    'ui.users.entity_subtype_workplace': {
        'en': 'Workplace',
        'uz': 'Ish joyi',
        'ru': 'Рабочее место'
    },
    'ui.users.entity_subtype_grocery_store': {
        'en': 'Grocery Store',
        'uz': 'Oziq-ovqat do\'koni',
        'ru': 'Продуктовый магазин'
    },
    'ui.users.entity_subtype_required': {
        'en': 'Entity subtype is required for new entity users',
        'uz': 'Yangi yuridik foydalanuvchilar uchun kichik tur majburiy',
        'ru': 'Для новых юридических пользователей подтип обязателен'
    },
    'ui.users.entity_subtype_unassigned': {
        'en': 'Subtype unassigned',
        'uz': 'Kichik tur tayinlanmagan',
        'ru': 'Подтип не назначен'
    },
    'ui.users.entity_subtype_unassigned_note': {
        'en': 'This customer cannot place orders until you assign a subtype.',
        'uz': 'Bu mijoz kichik turi tayinlanmaguncha buyurtma bera olmaydi.',
        'ru': 'Этот клиент не может оформлять заказы, пока не назначен подтип.'
    },
    'ui.users.entity_subtype_workplace_hint': {
        'en': 'Workplaces prepay via Business Account; debt is tracked per product in bottle units.',
        'uz': 'Ish joylari Business Account orqali oldindan to\'laydi; qarz har bir mahsulot uchun shisha sonida hisoblanadi.',
        'ru': 'Рабочие места предоплачивают через Business Account; долг учитывается по каждому товару в бутылках.'
    },
    'ui.users.entity_subtype_grocery_hint': {
        'en': 'Grocery stores pay cash/card on or after delivery; debt is tracked in money. Business Account is unavailable.',
        'uz': 'Oziq-ovqat do\'konlari yetkazib berishda yoki keyinroq naqd/karta bilan to\'laydi; qarz pul birligida hisoblanadi. Business Account mavjud emas.',
        'ru': 'Продуктовые магазины платят наличными/картой при доставке или позже; долг учитывается в деньгах. Business Account недоступен.'
    },
    'ui.corporate.tracking_mode': {
        'en': 'Tracking Mode',
        'uz': 'Hisoblash rejimi',
        'ru': 'Режим учёта'
    },
    'ui.corporate.tracking_mode_units': {
        'en': 'Units (Workplace)',
        'uz': 'Shisha soni (Ish joyi)',
        'ru': 'В бутылках (Рабочее место)'
    },
    'ui.corporate.tracking_mode_amount': {
        'en': 'Money (Grocery Store)',
        'uz': 'Pul (Oziq-ovqat do\'koni)',
        'ru': 'Деньги (Продуктовый магазин)'
    },
    # Contract ↔ address binding (spec 2026-12-07 §6): the Contracts page and its "choose addresses" window.
    'ui.corporate.addresses.title': {
        'en': 'Addresses this contract covers',
        'uz': 'Shartnoma qamrab oladigan manzillar',
        'ru': 'Адреса, которые покрывает договор',
    },
    'ui.corporate.addresses.label': {'en': 'Addresses', 'uz': 'Manzillar', 'ru': 'Адреса'},
    'ui.corporate.addresses.count': {
        'en': '{{count}} addresses', 'uz': '{{count}} ta manzil', 'ru': 'Адресов: {{count}}',
    },
    'ui.corporate.addresses.unbound': {
        'en': 'None: applies to no delivery',
        'uz': "Yo'q: hech bir yetkazib berishga qo'llanilmaydi",
        'ru': 'Нет: не применяется ни к одной доставке',
    },
    'ui.corporate.addresses.choose': {'en': 'Choose addresses', 'uz': 'Manzillarni tanlash', 'ru': 'Выбрать адреса'},
    'ui.corporate.addresses.hint': {
        'en': 'The contract prices and pays only for deliveries to the addresses ticked here. '
              'Orders already placed keep the contract they were placed under.',
        'uz': "Shartnoma narxi va to'lovi faqat shu yerda belgilangan manzillarga yetkazib berishga qo'llanadi. "
              "Allaqachon berilgan buyurtmalar o'z shartnomasida qoladi.",
        'ru': 'Цены и оплата по договору действуют только для доставок по отмеченным здесь адресам. '
              'Уже оформленные заказы остаются на своём договоре.',
    },
    'ui.corporate.addresses.hint_create': {
        'en': 'The contract prices and pays only for deliveries to these addresses.',
        'uz': "Shartnoma narxi va to'lovi faqat shu manzillarga yetkazib berishga qo'llanadi.",
        'ru': 'Цены и оплата по договору действуют только для доставок по этим адресам.',
    },
    'ui.corporate.addresses.required': {
        'en': 'Choose at least one address',
        'uz': 'Kamida bitta manzilni tanlang',
        'ru': 'Выберите хотя бы один адрес',
    },
    'ui.corporate.addresses.none': {
        'en': 'This customer has no saved address yet.',
        'uz': "Bu mijozda hali saqlangan manzil yo'q.",
        'ru': 'У этого клиента пока нет сохранённых адресов.',
    },
    'ui.corporate.addresses.open_orders': {
        'en': '{{count}} open orders', 'uz': '{{count}} ta ochiq buyurtma', 'ru': 'Открытых заказов: {{count}}',
    },
    'ui.corporate.addresses.subscriptions_off_contract': {
        'en': 'Bank Transfer subscriptions at an address the contract does not cover: their next delivery will be skipped',
        'uz': "Shartnoma qamrab olmagan manzildagi bank o'tkazmasi obunalari: keyingi yetkazib berish o'tkazib yuboriladi",
        'ru': 'Подписки с оплатой банковским переводом по адресу вне договора: их следующая доставка будет пропущена',
    },
    'ui.corporate.addresses.subscription_line': {
        'en': 'Subscription #{{id}}', 'uz': 'Obuna #{{id}}', 'ru': 'Подписка #{{id}}',
    },
    'ui.corporate.addresses.saved': {
        'en': 'Contract addresses saved',
        'uz': 'Shartnoma manzillari saqlandi',
        'ru': 'Адреса договора сохранены',
    },
    'ui.corporate.addresses.error_overlap': {
        'en': 'Another contract already covers this address for an overlapping period.',
        'uz': "Bu manzil kesishuvchi davr uchun boshqa shartnomaga allaqachon kiritilgan.",
        'ru': 'Этот адрес уже покрыт другим договором на пересекающийся период.',
    },
    'ui.corporate.addresses.error_foreign': {
        'en': "A contract can only cover its own customer's addresses.",
        'uz': "Shartnoma faqat o'z mijozining manzillarini qamrab oladi.",
        'ru': 'Договор может покрывать только адреса своего клиента.',
    },
    'ui.corporate.addresses.banner': {
        'en': '{{count}} contracts cover no address, so they apply to no delivery',
        'uz': "{{count}} ta shartnoma hech bir manzilni qamrab olmaydi, shuning uchun hech bir yetkazib berishga qo'llanilmaydi",
        'ru': 'Договоров без адресов: {{count}}. Они не применяются ни к одной доставке',
    },
    'ui.corporate.outstanding_amount': {
        'en': 'Outstanding (debt)',
        'uz': 'Qoldiq qarz',
        'ru': 'Текущий долг'
    },
    'ui.corporate.lifetime_charged': {
        'en': 'Lifetime Charged',
        'uz': 'Jami hisoblangan',
        'ru': 'Всего начислено'
    },
    'ui.corporate.lifetime_collected': {
        'en': 'Lifetime Collected',
        'uz': 'Jami yig\'ilgan',
        'ru': 'Всего собрано'
    },
    'ui.corporate.last_charged': {
        'en': 'Last Charged',
        'uz': 'Oxirgi hisoblash',
        'ru': 'Последнее начисление'
    },
    'ui.corporate.last_collected': {
        'en': 'Last Collected',
        'uz': 'Oxirgi yig\'ilish',
        'ru': 'Последнее поступление'
    },
    'ui.users.edit_user': {
        'en': 'Edit User',
        'uz': 'Foydalanuvchini tahrirlash',
        'ru': 'Редактировать пользователя'
    },
    'ui.users.user_updated_success': {
        'en': 'User updated successfully',
        'uz': 'Foydalanuvchi muvaffaqiyatli yangilandi',
        'ru': 'Пользователь успешно обновлён'
    },
    'ui.users.user_update_failed': {
        'en': 'Failed to update user',
        'uz': 'Foydalanuvchini yangilab bo\'lmadi',
        'ru': 'Не удалось обновить пользователя'
    },
    'ui.users.admin_created_user_note': {
        'en': 'Users created here are for phone orders only. They cannot login to the customer portal.',
        'uz': 'Bu yerda yaratilgan foydalanuvchilar faqat telefon buyurtmalari uchun. Ular mijoz portaliga kira olmaydi.',
        'ru': 'Пользователи, созданные здесь, предназначены только для телефонных заказов. Они не могут войти в клиентский портал.'
    },
    'api.notifications.success.deleted': {
        'en': 'Notification deleted successfully',
        'uz': 'Bildirishnoma muvaffaqiyatli o\'chirildi',
        'ru': 'Уведомление успешно удалено'
    },
    'api.notifications.success.marked_read': {
        'en': 'Notification marked as read',
        'uz': 'Bildirishnoma o\'qilgan deb belgilandi',
        'ru': 'Уведомление отмечено как прочитанное'
    },
    'api.notifications.success.push_registered': {
        'en': 'Push token registered successfully',
        'uz': 'Push token muvaffaqiyatli ro\'yxatdan o\'tkazildi',
        'ru': 'Push-токен успешно зарегистрирован'
    },
    'api.notifications.success.push_unregistered': {
        'en': 'Push token unregistered successfully',
        'uz': 'Push token muvaffaqiyatli o\'chirildi',
        'ru': 'Push-токен успешно удален'
    },
    'api.notifications.success.user_notification_settings_updated': {
        'en': 'User notification settings updated successfully',
        'uz': 'Foydalanuvchi bildirishnoma sozlamalari muvaffaqiyatli yangilandi',
        'ru': 'Настройки уведомлений пользователя успешно обновлены'
    },
    'api.notifications.validation.delivery_telegram_toggle_boolean': {
        'en': 'delivery_telegram_status_updates_enabled must be a boolean',
        'uz': 'delivery_telegram_status_updates_enabled mantiqiy qiymat (boolean) bo\'lishi kerak',
        'ru': 'delivery_telegram_status_updates_enabled должен быть булевым значением'
    },
    'api.notifications.validation.reason_required': {
        'en': 'Reason is required',
        'uz': 'Sabab ko\'rsatish majburiy',
        'ru': 'Необходимо указать причину'
    },
    'api.notifications.validation.setting_field_required': {
        'en': 'Send at least one setting to change',
        'uz': 'Kamida bitta o\'zgartiriladigan sozlamani yuboring',
        'ru': 'Укажите хотя бы одну настройку для изменения'
    },

    # ============================================================================
    # Validation Errors (error.validation.*)
    # ============================================================================
    'error.validation.required_field': {
        'en': 'This field is required',
        'uz': "Bu maydon to‘ldirilishi shart",
        'ru': 'Это поле обязательно для заполнения'
    },
    'error.validation.invalid_email': {
        'en': 'Invalid email format',
        'uz': "Noto‘g‘ri email formati",
        'ru': 'Неверный формат email'
    },
    'error.validation.invalid_phone': {
        'en': 'Invalid phone number format',
        'uz': "Noto‘g‘ri telefon raqami formati",
        'ru': 'Неверный формат номера телефона'
    },
    'error.validation.password_too_short': {
        'en': 'Password must be at least 8 characters',
        'uz': "Parol kamida 8 ta belgidan iborat bo‘lishi kerak",
        'ru': 'Пароль должен содержать не менее 8 символов'
    },
    'error.validation.passwords_dont_match': {
        'en': 'Passwords do not match',
        'uz': 'Parollar mos kelmaydi',
        'ru': 'Пароли не совпадают'
    },
    'error.validation.invalid_date': {
        'en': 'Invalid date format',
        'uz': "Noto‘g‘ri sana formati",
        'ru': 'Неверный формат даты'
    },
    'error.validation.min_value': {
        'en': 'Value must be at least {min}',
        'uz': 'Qiymat kamida {min} bo\'lishi kerak',
        'ru': 'Значение должно быть не менее {min}'
    },
    'error.validation.max_value': {
        'en': 'Value must not exceed {max}',
        'uz': 'Qiymat {max} dan oshmasligi kerak',
        'ru': 'Значение не должно превышать {max}'
    },
    'error.validation.card_number_required': {
        'en': 'Card number is required',
        'uz': 'Karta raqami majburiy',
        'ru': 'Номер карты обязателен'
    },
    'error.validation.cardholder_name_required': {
        'en': 'Cardholder name is required',
        'uz': 'Karta egasi ismi majburiy',
        'ru': 'Имя держателя карты обязательно'
    },
    'error.validation.invalid_card_expiry': {
        'en': 'Invalid card expiry date',
        'uz': "Karta amal qilish muddati noto‘g‘ri",
        'ru': 'Неверный срок действия карты'
    },
    'error.validation.invalid_boolean': {
        'en': 'Invalid boolean value',
        'uz': "Boolean qiymati noto‘g‘ri",
        'ru': 'Недопустимое булево значение'
    },
    'error.validation.invalid_expiry_format_mm_yy': {
        'en': 'Invalid expiry format. Use MM/YY.',
        'uz': 'Amal qilish muddati formati noto\'g\'ri. MM/YY dan foydalaning.',
        'ru': 'Неверный формат срока действия. Используйте MM/YY.'
    },
    'error.validation.invalid_expiry_format_mm_yy_or_mmyy': {
        'en': 'Invalid expiry format. Use MM/YY or MMYY.',
        'uz': 'Amal qilish muddati formati noto\'g\'ri. MM/YY yoki MMYY dan foydalaning.',
        'ru': 'Неверный формат срока действия. Используйте MM/YY или MMYY.'
    },
    'error.validation.card_token_required': {
        'en': 'Card token is required',
        'uz': 'Karta tokeni majburiy',
        'ru': 'Требуется токен карты'
    },
    'error.validation.order_id_required': {
        'en': 'Order ID is required',
        'uz': 'Buyurtma ID majburiy',
        'ru': 'Требуется ID заказа'
    },
    'error.validation.verification_code_required': {
        'en': 'Verification code is required',
        'uz': 'Tasdiqlash kodi majburiy',
        'ru': 'Код подтверждения обязателен'
    },

    # ============================================================================
    # General Errors (error.*)
    # ============================================================================
    'error.not_found': {
        'en': 'Resource not found',
        'uz': 'Resurs topilmadi',
        'ru': 'Ресурс не найден'
    },
    'error.unauthorized': {
        'en': 'Unauthorized access',
        'uz': 'Ruxsatsiz kirish',
        'ru': 'Несанкционированный доступ'
    },
    'error.forbidden': {
        'en': 'Access forbidden',
        'uz': 'Kirish taqiqlangan',
        'ru': 'Доступ запрещен'
    },
    'error.server_error': {
        'en': 'Internal server error',
        'uz': 'Ichki server xatosi',
        'ru': 'Внутренняя ошибка сервера'
    },
    'error.network_error': {
        'en': 'Network error, please try again',
        'uz': 'Tarmoq xatosi, qaytadan urinib ko\'ring',
        'ru': 'Ошибка сети, попробуйте снова'
    },
    'error.configuration.email_not_configured': {
        'en': 'Email service is not configured.',
        'uz': 'Email xizmati sozlanmagan.',
        'ru': 'Email-сервис не настроен.'
    },
    'error.validation.no_telegram_id': {
        'en': 'User has no Telegram account linked.',
        'uz': 'Foydalanuvchining Telegram profili ulanmagan.',
        'ru': 'У пользователя нет привязанного аккаунта Telegram.'
    },
    'error.tryout.convert_outlet_needs_approval': {
        'en': "This try-out was left at a shop or office that has not been approved, so it cannot be converted to a customer. If the outlet is still active, approve it first.",
        'uz': "Bu sinov tasdiqlanmagan do‘kon yoki ofisda qoldirilgan, shuning uchun uni mijozga aylantirib bo‘lmaydi. Agar savdo nuqtasi hali faol bo‘lsa, avval uni tasdiqlang.",
        'ru': 'Этот пробник оставлен в магазине или офисе, который не одобрен, поэтому его нельзя конвертировать в клиента. Если точка ещё активна, сначала одобрите её.'
    },

    # ============================================================================
    # Success Messages (success.*)
    # ============================================================================
    'success.saved': {
        'en': 'Saved successfully',
        'uz': 'Muvaffaqiyatli saqlandi',
        'ru': 'Успешно сохранено'
    },
    'success.updated': {
        'en': 'Updated successfully',
        'uz': 'Muvaffaqiyatli yangilandi',
        'ru': 'Успешно обновлено'
    },
    'success.deleted': {
        'en': 'Deleted successfully',
        'uz': 'Muvaffaqiyatli o\'chirildi',
        'ru': 'Успешно удалено'
    },
    'success.sent': {
        'en': 'Sent successfully',
        'uz': 'Muvaffaqiyatli yuborildi',
        'ru': 'Успешно отправлено'
    },

    # ============================================================================
    # Common UI (common.*)
    # ============================================================================
    'common.yes': {
        'en': 'Yes',
        'uz': 'Ha',
        'ru': 'Да'
    },
    'common.no': {
        'en': 'No',
        'uz': 'Yo\'q',
        'ru': 'Нет'
    },
    'common.cancel': {
        'en': 'Cancel',
        'uz': 'Bekor qilish',
        'ru': 'Отмена'
    },
    'common.confirm': {
        'en': 'Confirm',
        'uz': 'Tasdiqlash',
        'ru': 'Подтвердить'
    },
    'common.save': {
        'en': 'Save',
        'uz': 'Saqlash',
        'ru': 'Сохранить'
    },
    'common.delete': {
        'en': 'Delete',
        'uz': 'O\'chirish',
        'ru': 'Удалить'
    },
    'common.edit': {
        'en': 'Edit',
        'uz': 'Tahrirlash',
        'ru': 'Редактировать'
    },
    'common.back': {
        'en': 'Back',
        'uz': 'Orqaga',
        'ru': 'Назад'
    },
    'common.next': {
        'en': 'Next',
        'uz': 'Keyingi',
        'ru': 'Далее'
    },
    'common.loading': {
        'en': 'Loading...',
        'uz': 'Yuklanmoqda...',
        'ru': 'Загрузка...'
    },
    'common.please_wait': {
        'en': 'Please wait',
        'uz': 'Iltimos, kuting',
        'ru': 'Пожалуйста, подождите'
    },

    # ============================================================================
    # Cart and Checkout (cart.*, checkout.*)
    # ============================================================================
    'Delivery fee will be calculated at checkout': {
        'en': 'Delivery fee will be calculated at checkout',
        'uz': 'Yetkazib berish narxi to\'lov sahifasida hisoblanadi',
        'ru': 'Стоимость доставки будет рассчитана при оформлении заказа'
    },
    'Select address': {
        'en': 'Select address',
        'uz': 'Manzilni tanlang',
        'ru': 'Выберите адрес'
    },
    'Calculating...': {
        'en': 'Calculating...',
        'uz': 'Hisoblanmoqda...',
        'ru': 'Расчёт...'
    },

    # ============================================================================
    # Payme Card Verification (checkout.payme.*)
    # ============================================================================
    'Card Verification': {
        'en': 'Card Verification',
        'uz': 'Kartani tasdiqlash',
        'ru': 'Подтверждение карты'
    },
    'We sent a verification code to': {
        'en': 'We sent a verification code to',
        'uz': 'Tasdiqlash kodini yubordik',
        'ru': 'Мы отправили код подтверждения на'
    },
    'Enter verification code': {
        'en': 'Enter verification code',
        'uz': 'Tasdiqlash kodini kiriting',
        'ru': 'Введите код подтверждения'
    },
    'Code expires in': {
        'en': 'Code expires in',
        'uz': 'Kod amal qilish muddati',
        'ru': 'Срок действия кода'
    },
    'Code expired.': {
        'en': 'Code expired.',
        'uz': 'Kod muddati tugadi.',
        'ru': 'Срок действия кода истек.'
    },
    'Request new code': {
        'en': 'Request new code',
        'uz': 'Yangi kod so\'rash',
        'ru': 'Запросить новый код'
    },
    'Resend code': {
        'en': 'Resend code',
        'uz': 'Kodni qayta yuborish',
        'ru': 'Отправить код повторно'
    },
    'Sending...': {
        'en': 'Sending...',
        'uz': 'Yuborilmoqda...',
        'ru': 'Отправка...'
    },
    'Verify': {
        'en': 'Verify',
        'uz': 'Tasdiqlash',
        'ru': 'Подтвердить'
    },
    'Verifying...': {
        'en': 'Verifying...',
        'uz': 'Tasdiqlanmoqda...',
        'ru': 'Проверка...'
    },
    'attempts remaining': {
        'en': 'attempts remaining',
        'uz': 'urinishlar qoldi',
        'ru': 'попыток осталось'
    },
    'New code sent': {
        'en': 'New code sent',
        'uz': 'Yangi kod yuborildi',
        'ru': 'Новый код отправлен'
    },
    'Failed to resend code': {
        'en': 'Failed to resend code',
        'uz': 'Kodni qayta yuborishda xatolik',
        'ru': 'Не удалось отправить код повторно'
    },
    'Please enter the verification code': {
        'en': 'Please enter the verification code',
        'uz': 'Iltimos, tasdiqlash kodini kiriting',
        'ru': 'Пожалуйста, введите код подтверждения'
    },
    'Too many failed attempts. Please request a new code.': {
        'en': 'Too many failed attempts. Please request a new code.',
        'uz': 'Juda ko\'p noto\'g\'ri urinishlar. Iltimos, yangi kod so\'rang.',
        'ru': 'Слишком много неудачных попыток. Пожалуйста, запросите новый код.'
    },
    'Invalid verification code': {
        'en': 'Invalid verification code',
        'uz': 'Noto\'g\'ri tasdiqlash kodi',
        'ru': 'Неверный код подтверждения'
    },
    'Verification failed. Please try again.': {
        'en': 'Verification failed. Please try again.',
        'uz': 'Tasdiqlash muvaffaqiyatsiz. Iltimos, qaytadan urinib ko\'ring.',
        'ru': 'Проверка не удалась. Пожалуйста, попробуйте снова.'
    },
    'Processing payment...': {
        'en': 'Processing payment...',
        'uz': 'To\'lov amalga oshirilmoqda...',
        'ru': 'Обработка платежа...'
    },
    'Please do not close this window': {
        'en': 'Please do not close this window',
        'uz': 'Iltimos, bu oynani yopmang',
        'ru': 'Пожалуйста, не закрывайте это окно'
    },
    'Payment failed. Please try again.': {
        'en': 'Payment failed. Please try again.',
        'uz': 'To\'lov muvaffaqiyatsiz. Iltimos, qaytadan urinib ko\'ring.',
        'ru': 'Платеж не удался. Пожалуйста, попробуйте снова.'
    },
    'Invalid card number': {
        'en': 'Invalid card number',
        'uz': 'Noto\'g\'ri karta raqami',
        'ru': 'Неверный номер карты'
    },
    'Invalid expiry date': {
        'en': 'Invalid expiry date',
        'uz': 'Noto\'g\'ri amal qilish muddati',
        'ru': 'Неверный срок действия'
    },
    'Cardholder name required': {
        'en': 'Cardholder name required',
        'uz': 'Karta egasining ismi talab qilinadi',
        'ru': 'Требуется имя владельца карты'
    },
    'Failed to process card': {
        'en': 'Failed to process card',
        'uz': 'Kartani qayta ishlashda xatolik',
        'ru': 'Не удалось обработать карту'
    },
    'Failed to create order': {
        'en': 'Failed to create order',
        'uz': 'Buyurtma yaratishda xatolik',
        'ru': 'Не удалось создать заказ'
    },
    'Failed to place order': {
        'en': 'Failed to place order',
        'uz': 'Buyurtma berishda xatolik',
        'ru': 'Не удалось оформить заказ'
    },

    # ============================================================================
    # Telegram Address Flow (telegram.address.*)
    # ============================================================================
    'telegram.address.location_prompt_enhanced': {
        'en': '📍 *Add New Address*\n\nPlease share your location for accurate delivery, or enter your address manually.\n\nSharing location is recommended for precise delivery.',
        'uz': '📍 *Yangi manzil qo\'shish*\n\nAniq yetkazib berish uchun joylashuvingizni ulashing yoki manzilni qo\'lda kiriting.\n\nAniq yetkazib berish uchun joylashuvni ulashish tavsiya etiladi.',
        'ru': '📍 *Добавить новый адрес*\n\nПоделитесь своим местоположением для точной доставки или введите адрес вручную.\n\nРекомендуется поделиться местоположением для точной доставки.'
    },
    'telegram.address.share_location_button': {
        'en': '📍 Share Location',
        'uz': '📍 Joylashuvni ulashish',
        'ru': '📍 Поделиться местоположением'
    },
    'telegram.address.enter_manually_button': {
        'en': '✏️ Enter Manually',
        'uz': '✏️ Qo\'lda kiritish',
        'ru': '✏️ Ввести вручную'
    },
    'telegram.address.select_region': {
        'en': 'Please select your region:',
        'uz': 'Iltimos, viloyatingizni tanlang:',
        'ru': 'Пожалуйста, выберите ваш регион:'
    },
    'telegram.address.select_district': {
        'en': 'Please select your district:',
        'uz': 'Iltimos, tumaningizni tanlang:',
        'ru': 'Пожалуйста, выберите ваш район:'
    },
    'telegram.address.enter_street': {
        'en': 'Please enter your street name, or skip if you don\'t want to specify:',
        'uz': 'Iltimos, ko\'changiz nomini kiriting yoki o\'tkazib yuboring:',
        'ru': 'Пожалуйста, введите название улицы или пропустите:'
    },
    'telegram.address.enter_building': {
        'en': 'Please enter your building/house number, or skip:',
        'uz': 'Iltimos, bino/uy raqamini kiriting yoki o\'tkazib yuboring:',
        'ru': 'Пожалуйста, введите номер дома или пропустите:'
    },
    'telegram.address.enter_apartment': {
        'en': 'Please enter your apartment number, or skip:',
        'uz': 'Iltimos, kvartira raqamini kiriting yoki o\'tkazib yuboring:',
        'ru': 'Пожалуйста, введите номер квартиры или пропустите:'
    },
    'telegram.address.enter_floor': {
        'en': 'Please enter your floor number, or skip:',
        'uz': 'Iltimos, qavat raqamini kiriting yoki o\'tkazib yuboring:',
        'ru': 'Пожалуйста, введите номер этажа или пропустите:'
    },
    'telegram.address.enter_entrance': {
        'en': 'Please enter your entrance/podyezd number, or skip:',
        'uz': 'Iltimos, kirish/podyezd raqamini kiriting yoki o\'tkazib yuboring:',
        'ru': 'Пожалуйста, введите номер подъезда или пропустите:'
    },
    'telegram.address.enter_delivery_instructions': {
        'en': 'Any special delivery instructions?\n(e.g. entrance/podyezd number, gate or intercom code, call before arriving)\n\nOr skip if none:',
        'uz': 'Yetkazib berish bo\'yicha maxsus ko\'rsatmalar bormi?\n(masalan, kirish/podyezd raqami, darvoza yoki domofon kodi, kelishdan oldin qo\'ng\'iroq qiling)\n\nYoki o\'tkazib yuboring:',
        'ru': 'Есть особые инструкции по доставке?\n(например, номер подъезда, код ворот или домофона, позвонить перед приездом)\n\nИли пропустите:'
    },
    'telegram.address.field_too_long': {
        'en': 'That\'s a bit long — please keep it under {max_length} characters and try again, or skip:',
        'uz': 'Bu juda uzun — iltimos, {max_length} belgidan oshmasin, qayta kiriting yoki o\'tkazib yuboring:',
        'ru': 'Слишком длинно — пожалуйста, не более {max_length} символов. Попробуйте снова или пропустите:'
    },
    'telegram.address.skip_field': {
        'en': '⏭️ Skip',
        'uz': '⏭️ O\'tkazib yuborish',
        'ru': '⏭️ Пропустить'
    },
    'telegram.address.skip_instructions': {
        'en': '⏭️ Skip (No special instructions)',
        'uz': '⏭️ O\'tkazib yuborish (maxsus ko\'rsatmalar yo\'q)',
        'ru': '⏭️ Пропустить (без особых инструкций)'
    },
    'telegram.address.geocode_found': {
        'en': '📍 *Location Found*\n\nIs this location correct?',
        'uz': '📍 *Joylashuv topildi*\n\nBu joylashuv to\'g\'rimi?',
        'ru': '📍 *Местоположение найдено*\n\nЭто местоположение правильное?'
    },
    'telegram.address.geocode_failed': {
        'en': '⚠️ Could not find exact location. Using approximate district center.',
        'uz': '⚠️ Aniq joylashuvni topib bo\'lmadi. Taxminiy tuman markazi ishlatilmoqda.',
        'ru': '⚠️ Не удалось найти точное местоположение. Используется приблизительный центр района.'
    },
    'telegram.address.location_correct': {
        'en': '✅ Yes, Correct',
        'uz': '✅ Ha, to\'g\'ri',
        'ru': '✅ Да, верно'
    },
    'telegram.address.location_wrong': {
        'en': '❌ No, Re-enter',
        'uz': '❌ Yo\'q, qayta kiriting',
        'ru': '❌ Нет, ввести заново'
    },
    'telegram.address.edit_details': {
        'en': '✏️ Edit Details',
        'uz': '✏️ Ma\'lumotlarni tahrirlash',
        'ru': '✏️ Редактировать данные'
    },
    'telegram.address.title_prompt': {
        'en': 'Great! Now give this address a name.\n\nYou can choose from the suggestions below or type your own:',
        'uz': 'Ajoyib! Endi bu manzilga nom bering.\n\nQuyidagi variantlardan tanlashingiz yoki o\'zingiz yozishingiz mumkin:',
        'ru': 'Отлично! Теперь дайте этому адресу название.\n\nВы можете выбрать из предложенных вариантов или ввести свое:'
    },
    'telegram.address.saved_successfully': {
        'en': '✅ Address saved successfully!',
        'uz': '✅ Manzil muvaffaqiyatli saqlandi!',
        'ru': '✅ Адрес успешно сохранен!'
    },
    'telegram.address.save_failed': {
        'en': '❌ Failed to save address. Please try again.',
        'uz': '❌ Manzilni saqlashda xatolik. Iltimos, qaytadan urinib ko\'ring.',
        'ru': '❌ Не удалось сохранить адрес. Пожалуйста, попробуйте снова.'
    },
    # The alert on a button of an address form that is no longer open (`bot.py::_address_form_expired`). The form
    # has no timeout (spec 2026-12-08 §5): Cancel, another screen or the quiet close after the reminders ended it,
    # and a closed pin-branch form keeps its address, so the copy says neither "timed out" nor "nothing was saved".
    'telegram.address.form_closed': {
        'en': '📍 This address form is closed. Open My Addresses any time to add or check your address.',
        'uz': '📍 Bu manzil formasi yopildi. Manzilingizni qo\'shish yoki tekshirish uchun istalgan vaqtda "Manzillarim" bo\'limini oching.',
        'ru': '📍 Эта форма адреса закрыта. Чтобы добавить или проверить адрес, откройте раздел «Мои адреса» в любое время.'
    },
    # The first line of a reminder for an idle address form (`address_reminders.send_address_reminder`), sent with
    # a Cancel button; the step's own prompt follows it.
    'telegram.address.reminder_unfinished': {
        'en': '📍 Your new address isn\'t saved yet. Continue from where you stopped:',
        'uz': '📍 Yangi manzilingiz hali saqlanmadi. To\'xtagan joyingizdan davom eting:',
        'ru': '📍 Ваш новый адрес ещё не сохранён. Продолжите с того места, где остановились:'
    },
    # ------------------------------------------------------------------
    # Sign-up / address / cart reminders (spec 2026-12-10 §8; contract C-14), built by telegram_bot/nudge_copy.py
    # and NudgeKeyboards. Perk tone, never "call us". Pinned by tests/telegram_bot/test_nudge_copy_is_seeded.py.
    # ------------------------------------------------------------------
    'telegram.nudge.language_line': {
        'en': "Choose your language to start ordering water.",
        'uz': "Suv buyurtma qilishni boshlash uchun tilni tanlang.",
        'ru': "Выберите язык, чтобы начать заказывать воду."
    },
    'telegram.nudge.phone.progress': {
        'en': "✅ Language · ⬜ Phone · then you can order.",
        'uz': "✅ Til · ⬜ Telefon · keyin buyurtma berishingiz mumkin.",
        'ru': "✅ Язык · ⬜ Телефон · и можно заказывать."
    },
    'telegram.nudge.phone.body': {
        'en': "Only your phone number is left: tap 📱 Share my number below.",
        'uz': "Faqat telefon raqamingiz qoldi: pastdagi 📱 tugmasini bosib raqamingizni ulashing.",
        'ru': "Остался только номер телефона: нажмите 📱 «Поделиться номером» ниже."
    },
    'telegram.nudge.phone.resend_code': {
        'en': "Send your number again and we'll text a fresh code.",
        'uz': "Raqamingizni qayta yuboring, biz yangi kodni SMS orqali yuboramiz.",
        'ru': "Отправьте номер ещё раз, и мы пришлём новый код по SMS."
    },
    'telegram.registration.phone_why': {
        'en': "The driver uses it to reach you about deliveries; we never send ad SMS.",
        'uz': "Haydovchi yetkazib berish haqida siz bilan bog'lanishi uchun kerak; reklama SMS yubormaymiz.",
        'ru': "Он нужен водителю, чтобы связаться с вами по доставке; рекламные SMS мы не отправляем."
    },
    'telegram.nudge.welcome_coins': {
        'en': "Your welcome AquaCoins are already waiting: {coins}.",
        'uz': "Xush kelibsiz AquaCoin'laringiz sizni kutmoqda: {coins}.",
        'ru': "Ваши приветственные AquaCoin уже ждут: {coins}."
    },
    'telegram.registration.phone_invalid_help': {
        'en': "Please send the number as +998 90 123 45 67, or just tap 📱 Share my number below. The driver uses it to reach you about deliveries. Don't see the button? Tap the ⌨️ icon next to the message box. Stuck? Tap Need help.",
        'uz': "Raqamni +998 90 123 45 67 ko'rinishida yuboring yoki pastdagi 📱 «Raqamni ulashish» tugmasini bosing. Haydovchi yetkazib berish haqida siz bilan bog'lanishi uchun kerak. Tugma ko'rinmayaptimi? Xabar yozish maydoni yonidagi ⌨️ belgisini bosing. Qiynalyapsizmi? «Yordam kerak» tugmasini bosing.",
        'ru': "Отправьте номер в формате +998 90 123 45 67 или просто нажмите 📱 «Поделиться номером» ниже. Он нужен водителю, чтобы связаться с вами по доставке. Не видите кнопку? Нажмите значок ⌨️ рядом с полем ввода. Не получается? Нажмите «Нужна помощь»."
    },
    'telegram.registration.phone_placeholder': {
        'en': "Tap 📱 below or type +998…",
        'uz': "Pastdagi 📱 ni bosing yoki +998… yozing",
        'ru': "Нажмите 📱 ниже или введите +998…"
    },
    'telegram.nudge.address.body': {
        'en': "✅ Phone · ⬜ Delivery address · ⬜ Order. Send a location pin, or type the address and a landmark (mo'ljal) — it takes a minute.",
        'uz': "✅ Telefon · ⬜ Yetkazib berish manzili · ⬜ Buyurtma. Lokatsiya yuboring yoki manzil va mo'ljalni yozing — bir daqiqa vaqt oladi.",
        'ru': "✅ Телефон · ⬜ Адрес доставки · ⬜ Заказ. Отправьте геопозицию или напишите адрес и ориентир (mo'ljal) — это займёт минуту."
    },
    'telegram.nudge.cart.body': {
        'en': "Your order is almost ready:",
        'uz': "Buyurtmangiz deyarli tayyor:",
        'ru': "Ваш заказ почти готов:"
    },
    'telegram.nudge.cart.item': {
        'en': "{name} × {quantity}",
        'uz': "{name} × {quantity}",
        'ru': "{name} × {quantity}"
    },
    'telegram.nudge.cart.estimate': {
        'en': "about {amount}",
        'uz': "taxminan {amount}",
        'ru': "около {amount}"
    },
    'telegram.nudge.cart.left': {
        'en': "Left: {steps}",
        'uz': "Qoldi: {steps}",
        'ru': "Осталось: {steps}"
    },
    'telegram.nudge.remaining.address': {
        'en': "⬜ address",
        'uz': "⬜ manzil",
        'ru': "⬜ адрес"
    },
    'telegram.nudge.remaining.payment': {
        'en': "⬜ payment",
        'uz': "⬜ to'lov",
        'ru': "⬜ оплата"
    },
    'telegram.nudge.remaining.confirm': {
        'en': "⬜ confirm",
        'uz': "⬜ tasdiqlash",
        'ru': "⬜ подтверждение"
    },
    'telegram.nudge.last.signup': {
        'en': "We'll stop reminding you now — your account stays ready whenever you are.",
        'uz': "Endi eslatmaymiz — hisobingiz o'zingiz xohlagan paytda tayyor turadi.",
        'ru': "Больше напоминать не будем — ваш аккаунт будет готов, когда вам удобно."
    },
    'telegram.nudge.last.address': {
        'en': "We'll stop reminding you about this now.",
        'uz': "Bu haqda endi eslatmaymiz.",
        'ru': "Больше не будем напоминать об этом."
    },
    'telegram.nudge.last.cart': {
        'en': "We won't remind you about this cart again; it stays saved.",
        'uz': "Bu savat haqida boshqa eslatmaymiz; u saqlanib turadi.",
        'ru': "Об этой корзине больше напоминать не будем; она остаётся сохранённой."
    },
    'telegram.nudge.btn.continue_signup': {
        'en': "Continue sign-up",
        'uz': "Ro'yxatdan o'tishni davom ettirish",
        'ru': "Продолжить регистрацию"
    },
    'telegram.nudge.btn.add_address': {
        'en': "Add my address",
        'uz': "Manzilimni qo'shish",
        'ru': "Добавить мой адрес"
    },
    'telegram.nudge.btn.continue_order': {
        'en': "Continue order",
        'uz': "Buyurtmani davom ettirish",
        'ru': "Продолжить заказ"
    },
    'telegram.nudge.btn.need_help': {
        'en': "Need help",
        'uz': "Yordam kerak",
        'ru': "Нужна помощь"
    },
    'telegram.nudge.btn.stop': {
        'en': "Stop reminders",
        'uz': "Eslatmalarni to'xtatish",
        'ru': "Не напоминать"
    },
    'telegram.nudge.why.prompt': {
        'en': "What stopped you?",
        'uz': "Sizni nima to'xtatdi?",
        'ru': "Что вас остановило?"
    },
    'telegram.nudge.why.btn.price': {
        'en': "💰 Price",
        'uz': "💰 Narx",
        'ru': "💰 Цена"
    },
    'telegram.nudge.why.btn.delivery_time': {
        'en': "🕒 Delivery time",
        'uz': "🕒 Yetkazib berish vaqti",
        'ru': "🕒 Время доставки"
    },
    'telegram.nudge.why.btn.payment': {
        'en': "💳 Payment",
        'uz': "💳 To'lov",
        'ru': "💳 Оплата"
    },
    'telegram.nudge.why.btn.phone_or_location': {
        'en': "📱 Phone or location",
        'uz': "📱 Telefon yoki joylashuv",
        'ru': "📱 Телефон или геопозиция"
    },
    'telegram.nudge.why.btn.just_looking': {
        'en': "👀 Just looking",
        'uz': "👀 Shunchaki ko'ryapman",
        'ru': "👀 Просто смотрю"
    },
    'telegram.nudge.why.btn.later': {
        'en': "⏰ Later",
        'uz': "⏰ Keyinroq",
        'ru': "⏰ Позже"
    },
    'telegram.nudge.why.reply.price': {
        'en': "Here are today's prices:",
        'uz': "Bugungi narxlar:",
        'ru': "Вот сегодняшние цены:"
    },
    'telegram.nudge.why.reply.delivery_time': {
        'en': "We deliver on {day}, {windows}.",
        'uz': "Yetkazib berish kunlari: {day}, {windows}.",
        'ru': "Доставляем: {day}, {windows}."
    },
    'telegram.nudge.why.reply.payment': {
        'en': "You can pay with: {methods}.",
        'uz': "To'lov usullari: {methods}.",
        'ru': "Оплатить можно так: {methods}."
    },
    'telegram.nudge.why.reply.phone_or_location': {
        'en': "No problem — type the address and a landmark instead, or write to us here and we'll help.",
        'uz': "Muammo yo'q — buning o'rniga manzil va mo'ljalni yozing yoki shu yerga yozing, yordam beramiz.",
        'ru': "Не проблема — напишите адрес и ориентир текстом или напишите нам прямо здесь, мы поможем."
    },
    'telegram.nudge.why.reply.just_looking': {
        'en': "Sure — your cart stays saved whenever you're ready.",
        'uz': "Albatta — tayyor bo'lganingizda savatingiz saqlanib turadi.",
        'ru': "Конечно — корзина сохранится, пока вы не будете готовы."
    },
    'telegram.nudge.why.reply.later': {
        'en': "Got it — we'll remind you later.",
        'uz': "Tushundim — keyinroq eslatamiz.",
        'ru': "Понятно — напомним позже."
    },
    'telegram.nudge.help.prompt': {
        'en': "Write your question here — we'll answer in this chat.",
        'uz': "Savolingizni shu yerga yozing — shu chatda javob beramiz.",
        'ru': "Напишите вопрос здесь — мы ответим в этом чате."
    },
    # Filled by nudge_copy.stopped_text from the menu labels (as telegram.reorder_reminder.stop_ok): the real path
    # back. A customer without the menu yet (sign-up) gets telegram.nudge.stopped_signup, which names no path.
    'telegram.nudge.stopped': {
        'en': "🔕 Done — no more reminders from us. You can turn them back on any time in {profile_label} → {notifications_label}.",
        'uz': "🔕 Tayyor — endi sizga eslatmalar yuborilmaydi. Ularni istalgan vaqtda «{profile_label}» → «{notifications_label}» boʻlimida qayta yoqishingiz mumkin.",
        'ru': "🔕 Готово — напоминания больше не придут. Включить их снова можно в любое время в разделе «{profile_label}» → «{notifications_label}»."
    },
    'telegram.nudge.stopped_signup': {
        'en': "🔕 Done — no more reminders from us.",
        'uz': "🔕 Tayyor — endi sizga eslatmalar yuborilmaydi.",
        'ru': "🔕 Готово — напоминания больше не придут."
    },
    'telegram.nudge.all_set': {
        'en': "You're all set.",
        'uz': "Hammasi tayyor.",
        'ru': "Всё готово."
    },

    # ------------------------------------------------------------------
    # Conversation-timeout copy for the four flows wired to
    # `BotApplication._flow_timeout` (telegram_bot/bot.py), and the alert on a
    # sign-up button whose conversation is gone. Rendered with
    # `i18n.get(key, language)` and NO values, so none of these may carry a
    # {placeholder}: the shared rendering rule treats an unfilled template as
    # broken copy and would replace the whole message with "Flow timed out".
    # Pinned by tests/telegram_bot/test_flow_timeout_copy_is_seeded.py.
    # ------------------------------------------------------------------
    # The alert on a sign-up button whose conversation is gone
    # (`_signup_step_expired`). Sign-up itself never times out in the
    # customer's face (its ladder closes it quietly), so this says only that
    # the question closed, and names /start, which picks sign-up up again: a
    # half-registered customer has no menu left on screen.
    'telegram.registration.flow_timed_out': {
        'en': 'This question has closed. Send /start and we\'ll pick up your sign-up where you stopped.',
        'uz': 'Bu savol yopildi. /start yuboring — ro\'yxatdan o\'tishni to\'xtagan joyingizdan davom ettiramiz.',
        'ru': 'Этот вопрос закрыт. Отправьте /start — и мы продолжим регистрацию с того места, где вы остановились.'
    },
    'telegram.phone.verification_flow_timed_out': {
        'en': '⌛ Phone confirmation timed out and was closed. Your number was not added — you can start again from My Profile any time.',
        'uz': '⌛ Telefon raqamini tasdiqlash vaqti tugadi va yopildi. Raqamingiz qo\'shilmadi — istalgan vaqtda "Profilim" bo\'limidan qaytadan boshlashingiz mumkin.',
        'ru': '⌛ Время подтверждения номера истекло, форма закрыта. Номер не добавлен — вы можете начать заново в разделе «Мой профиль» в любой момент.'
    },
    # Shared by all three subscription-shaped flows (create subscription, add
    # item, update item quantity) — the customer's way back is the same screen.
    'telegram.subscription.flow_timed_out': {
        'en': '⌛ The auto-delivery form timed out and was closed. Nothing was changed — you can start again from Auto-Delivery any time.',
        'uz': '⌛ Avto-yetkazib berishni sozlash vaqti tugadi va yopildi. Hech narsa o\'zgartirilmadi — istalgan vaqtda "Avto-yetkazib berish" bo\'limidan qaytadan boshlashingiz mumkin.',
        'ru': '⌛ Время настройки автодоставки истекло, форма закрыта. Ничего не изменено — вы можете начать заново в разделе «Автодоставка» в любой момент.'
    },

    # ============================================================================
    # Admin UI - Users Page (ui.users.*)
    # ============================================================================
    'ui.users.reg_method_phone': {
        'en': 'Phone',
        'uz': 'Telefon',
        'ru': 'Телефон'
    },
    'ui.users.reg_method_email': {
        'en': 'Email',
        'uz': 'Email',
        'ru': 'Email'
    },
    'ui.users.reg_method_telegram': {
        'en': 'Telegram',
        'uz': 'Telegram',
        'ru': 'Telegram'
    },
    'ui.users.filter_by_registration': {
        'en': 'Registration',
        'uz': 'Ro\'yxatdan o\'tish',
        'ru': 'Регистрация'
    },
    'ui.users.registration_method': {
        'en': 'Registration Method',
        'uz': 'Ro\'yxatdan o\'tish usuli',
        'ru': 'Способ регистрации'
    },
    'ui.users.notification_settings': {
        'en': 'Notification Settings',
        'uz': 'Bildirishnoma sozlamalari',
        'ru': 'Настройки уведомлений'
    },
    'ui.users.cod_debt_check_exempt': {
        'en': 'Exempt from COD debt limit',
        'uz': 'COD qarz cheklovidan ozod',
        'ru': 'Освобожден от лимита долгов по наложенному платежу'
    },
    'ui.users.cod_debt_check_exempt_tooltip': {
        'en': 'When enabled, this user can always order with cash on delivery regardless of outstanding COD debts. Use sparingly — bypasses financial safeguards. Every toggle is audited.',
        'uz': 'Yoqilganda, bu foydalanuvchi to\'lanmagan COD qarzlardan qat\'i nazar har doim yetkazib berishda naqd pul bilan buyurtma bera oladi. Ehtiyot bo\'lib foydalaning — moliyaviy himoyani chetlab o\'tadi. Har bir o\'zgartirish auditga yoziladi.',
        'ru': 'Если включено, этот пользователь всегда может оформить заказ с оплатой при доставке независимо от непогашенных долгов. Используйте осторожно — обходит финансовые ограничения. Каждое изменение фиксируется в аудите.'
    },
    'ui.users.cod_debt_check_exempt_extra': {
        'en': 'Reserved for trusted customers (close partners, relatives).',
        'uz': 'Ishonchli mijozlar uchun (yaqin hamkorlar, qarindoshlar).',
        'ru': 'Только для доверенных клиентов (близкие партнёры, родственники).'
    },
    'ui.users.delivery_telegram_updates_setting': {
        'en': 'Telegram delivery updates (in transit, arrived)',
        'uz': 'Telegram orqali yetkazib berish yangilanishlari (yo\'lda, yetib bordi)',
        'ru': 'Обновления доставки в Telegram (в пути, прибыл)'
    },
    'ui.users.delivery_telegram_updates_setting_help': {
        'en': 'Controls Telegram notifications for delivery status changes.',
        'uz': 'Yetkazib berish holati o\'zgarganda Telegram bildirishnomalarini boshqaradi.',
        'ru': 'Управляет Telegram-уведомлениями об изменениях статуса доставки.'
    },
    'ui.users.notification_status_enabled': {
        'en': 'Enabled',
        'uz': 'Yoqilgan',
        'ru': 'Включено'
    },
    'ui.users.notification_status_disabled': {
        'en': 'Disabled',
        'uz': 'O\'chirilgan',
        'ru': 'Отключено'
    },
    'ui.users.notification_source_explicit': {
        'en': 'Explicit',
        'uz': 'Aniq sozlangan',
        'ru': 'Явно задано'
    },
    'ui.users.notification_source_default': {
        'en': 'Default',
        'uz': 'Standart',
        'ru': 'По умолчанию'
    },
    'ui.users.telegram_connected': {
        'en': 'Telegram connected',
        'uz': 'Telegram ulangan',
        'ru': 'Telegram подключен'
    },
    'ui.users.telegram_not_connected': {
        'en': 'Telegram not connected',
        'uz': 'Telegram ulanmagan',
        'ru': 'Telegram не подключен'
    },
    'ui.users.bot_active': {
        'en': 'Bot active',
        'uz': 'Bot faol',
        'ru': 'Бот активен'
    },
    'ui.users.bot_inactive': {
        'en': 'Bot inactive',
        'uz': 'Bot nofaol',
        'ru': 'Бот неактивен'
    },
    'ui.users.notification_change_reason_title': {
        'en': 'Confirm Notification Setting Change',
        'uz': 'Bildirishnoma sozlamasini o\'zgartirishni tasdiqlang',
        'ru': 'Подтвердите изменение настройки уведомлений'
    },
    'ui.users.notification_change_reason_prompt_enable': {
        'en': 'Please provide a reason for enabling Telegram delivery updates.',
        'uz': 'Telegram yetkazib berish yangilanishlarini yoqish sababini kiriting.',
        'ru': 'Укажите причину включения Telegram-уведомлений о доставке.'
    },
    'ui.users.notification_change_reason_prompt_disable': {
        'en': 'Please provide a reason for disabling Telegram delivery updates.',
        'uz': 'Telegram yetkazib berish yangilanishlarini o\'chirish sababini kiriting.',
        'ru': 'Укажите причину отключения Telegram-уведомлений о доставке.'
    },
    'ui.users.notification_change_reason_placeholder': {
        'en': 'Enter reason',
        'uz': 'Sababni kiriting',
        'ru': 'Введите причину'
    },
    'ui.users.notification_change_reason_required': {
        'en': 'Reason is required',
        'uz': 'Sabab ko\'rsatish majburiy',
        'ru': 'Необходимо указать причину'
    },
    'ui.users.notification_settings_updated': {
        'en': 'Notification settings updated',
        'uz': 'Bildirishnoma sozlamalari yangilandi',
        'ru': 'Настройки уведомлений обновлены'
    },
    'ui.users.notification_settings_update_failed': {
        'en': 'Failed to update notification settings',
        'uz': 'Bildirishnoma sozlamalarini yangilab bo\'lmadi',
        'ru': 'Не удалось обновить настройки уведомлений'
    },
    'ui.users.notification_settings_load_failed': {
        'en': 'Failed to load notification settings',
        'uz': 'Bildirishnoma sozlamalarini yuklab bo\'lmadi',
        'ru': 'Не удалось загрузить настройки уведомлений'
    },

    # ============================================================================
    # Telegram Payment Buttons (telegram.payment.*)
    # ============================================================================
    'telegram.payment.success_message': {
        'en': '✅ Payment successful!\n\nOrder No: #{order_number}\nAmount: {amount} {currency}\n\nThank you for your purchase!',
        'uz': '✅ To\'lov muvaffaqiyatli amalga oshirildi!\n\nBuyurtma raqami: #{order_number}\nSumma: {amount} {currency}\n\nXaridingiz uchun rahmat!',
        'ru': '✅ Оплата прошла успешно!\n\nНомер заказа: #{order_number}\nСумма: {amount} {currency}\n\nСпасибо за покупку!'
    },
    'telegram.payment.pay_now': {
        'en': '💳 Pay Now',
        'uz': '💳 Hozir to\'lash',
        'ru': '💳 Оплатить'
    },
    'telegram.payment.cancel': {
        'en': 'Cancel Payment',
        'uz': 'To\'lovni bekor qilish',
        'ru': 'Отменить платеж'
    },
    'telegram.payment.retry': {
        'en': 'Retry Payment',
        'uz': 'To\'lovni qaytadan amalga oshirish',
        'ru': 'Повторить платеж'
    },
    'telegram.payment.switch_method': {
        'en': 'Choose Different Method',
        'uz': 'Boshqa usulni tanlash',
        'ru': 'Выбрать другой способ'
    },
    'telegram.payment.view_order': {
        'en': 'View Order',
        'uz': 'Buyurtmani ko\'rish',
        'ru': 'Посмотреть заказ'
    },
    'telegram.payment.back_to_menu': {
        'en': 'Back to Menu',
        'uz': 'Menyuga qaytish',
        'ru': 'Вернуться в меню'
    },
    'telegram.payment.pay_message': {
        'en': 'Order #{order_number}\nAmount: {amount} so\'m\n\nPlease pay using the button below:',
        'uz': 'Buyurtma №{order_number}\nMiqdor: {amount} so\'m\n\nIltimos, quyidagi tugma orqali to\'lovni amalga oshiring:',  # NATIVE-READ
        'ru': 'Заказ №{order_number}\nСумма: {amount} сум\n\nПожалуйста, оплатите с помощью кнопки ниже:'  # NATIVE-READ
    },
    'telegram.payment.pay_btn': {
        'en': '💳 Pay',
        'uz': '💳 To\'lash',
        'ru': '💳 Оплатить'
    },
    'telegram.payment.create_link_failed_with_error': {
        'en': 'Failed to create payment link: {error}',
        'uz': 'To\'lov havolasini yaratib bo\'lmadi: {error}',
        'ru': 'Не удалось создать ссылку для оплаты: {error}'
    },
    'telegram.payment.invalid_link_received': {
        'en': 'Invalid payment link received.',
        'uz': 'Noto\'g\'ri to\'lov havolasi olindi.',
        'ru': 'Получена некорректная ссылка для оплаты.'
    },
    'telegram.payment.failed_message': {
        'en': 'Failed to create payment. Please try again.',
        'uz': 'To\'lovni yaratib bo\'lmadi. Iltimos, qayta urinib ko\'ring.',
        'ru': 'Не удалось создать оплату. Пожалуйста, попробуйте снова.'
    },
    # Shown on frontend/payment_cancelled.html when the order's published Pay
    # (`customer_actions.pay`) is not allowed. Deliberately NOT "payment
    # failed": nothing failed, and the order may well have been settled in cash
    # at the door. Dotless English-literal key, so `_category_for` files it
    # under 'general' — the category the Jinja `|t` filter reads.
    'This order can no longer be paid online. If anything is still owed on it, our team will settle it with you.': {
        'en': 'This order can no longer be paid online. If anything is still owed on it, '
              'our team will settle it with you.',
        'uz': 'Bu buyurtmani endi onlayn to\'lab bo\'lmaydi. Agar u bo\'yicha qarz qolgan '
              'bo\'lsa, jamoamiz siz bilan bog\'lanib hal qiladi.',
        'ru': 'Этот заказ больше нельзя оплатить онлайн. Если по нему остался долг, '
              'наша команда свяжется с вами и решит вопрос.'
    },
    'telegram.payment.cancelled_message': {
        'en': 'You cancelled the payment. Your order is still pending.\n\nWould you like to try again?',
        'uz': 'Siz to\'lovni bekor qildingiz. Buyurtmangiz hali ham kutilmoqda.\n\nYana urinib ko\'rishni xohlaysizmi?',
        'ru': 'Вы отменили оплату. Ваш заказ все еще ожидает.\n\nХотите попробовать снова?'
    },

    # ============================================================================
    # Telegram Common Buttons (telegram.*)
    # ============================================================================
    'telegram.cancel': {
        'en': '❌ Cancel',
        'uz': '❌ Bekor qilish',
        'ru': '❌ Отмена'
    },
    'telegram.done': {
        'en': '✅ Done',
        'uz': '✅ Tayyor',
        'ru': '✅ Готово'
    },
    'telegram.edit': {
        'en': '✏️ Edit',
        'uz': '✏️ Tahrirlash',
        'ru': '✏️ Редактировать'
    },
    'telegram.delete': {
        'en': '🗑️ Delete',
        'uz': '🗑️ O\'chirish',
        'ru': '🗑️ Удалить'
    },

    # ============================================================================
    # Telegram Pagination (telegram.pagination.*)
    # ============================================================================
    'telegram.pagination.previous': {
        'en': '⬅️ Previous',
        'uz': '⬅️ Oldingi',
        'ru': '⬅️ Назад'
    },
    'telegram.pagination.next': {
        'en': 'Next ➡️',
        'uz': 'Keyingi ➡️',
        'ru': 'Далее ➡️'
    },
    'telegram.loyalty.history_page_info': {
        'en': 'Page {page} of {pages}',
        'uz': 'Sahifa {page}/{pages}',
        'ru': 'Страница {page} из {pages}'
    },

    # ============================================================================
    # Telegram Cart Buttons (telegram.cart.*)
    # ============================================================================
    'telegram.cart.continue_shopping': {
        'en': '🛍️ Continue Shopping',
        'uz': '🛍️ Xarid qilishda davom etish',
        'ru': '🛍️ Продолжить покупки'
    },
    'telegram.cart.clear': {
        'en': '🗑️ Clear Cart',
        'uz': '🗑️ Savatni tozalash',
        'ru': '🗑️ Очистить корзину'
    },

    # ============================================================================
    # Telegram Order Buttons (telegram.order.*)
    # ============================================================================
    'telegram.order.confirm': {
        'en': '✅ Confirm',
        'uz': '✅ Tasdiqlash',
        'ru': '✅ Подтвердить'
    },
    'telegram.order.edit': {
        'en': '✏️ Edit',
        'uz': '✏️ Tahrirlash',
        'ru': '✏️ Изменить'
    },
    'telegram.order.track': {
        'en': '📍 Track Order',
        'uz': '📍 Buyurtmani kuzatish',
        'ru': '📍 Отследить заказ'
    },
    'telegram.order.number': {
        'en': 'Order #{0}',
        'uz': 'Buyurtma #{0}',
        'ru': 'Заказ #{0}'
    },
    'telegram.order.total': {
        'en': 'Total: {0} so\'m',
        'uz': 'Jami: {0} so\'m',  # NATIVE-READ
        'ru': 'Итого: {0} сум'  # NATIVE-READ
    },

    # ============================================================================
    # Telegram Orders Flow Texts (telegram.orders.*)
    # ============================================================================
    'telegram.orders.no_orders': {
        'en': 'You have no orders yet.',
        'uz': 'Sizda hali buyurtmalar yo\'q.',
        'ru': 'У вас пока нет заказов.'
    },
    'telegram.orders.your_orders': {
        'en': 'Your orders ({count})',
        'uz': 'Buyurtmalaringiz ({count})',
        'ru': 'Ваши заказы ({count})'
    },
    'telegram.orders.items_header': {
        'en': 'Items',
        'uz': 'Mahsulotlar',
        'ru': 'Товары'
    },
    'telegram.orders.delivery_info': {
        'en': 'Delivery info',
        'uz': 'Yetkazib berish ma\'lumotlari',
        'ru': 'Информация о доставке'
    },
    'telegram.orders.cancel_confirm': {
        'en': 'Are you sure you want to cancel this order?',
        'uz': 'Ushbu buyurtmani bekor qilmoqchimisiz?',
        'ru': 'Вы уверены, что хотите отменить этот заказ?'
    },
    # The customer's own cancel, refused (F5/F16 of
    # docs/superpowers/specs/2026-09-25-failed-delivery-awaits-new-date-design.md): one
    # variant per `reason_code` of POST /orders/<id>/cancel. The bot shows these instead
    # of the backend's web wording (api.orders.cancel_refused.*). They point to this
    # chat, whose free text lands in the admin Support Inbox, and never to a phone.
    # WITH_DRIVER: the driver has picked the order up (F5, amended 2026-10-21; owner-approved wording).
    'telegram.orders.cancel_refused.with_driver': {
        'en': 'The driver has already picked up your order and it\'s on its way. '
              'If you need to change it, write to us here in the chat.',
        'uz': 'Haydovchi buyurtmangizni allaqachon olib ketdi, u yo\'lda. Uni o\'zgartirish kerak bo\'lsa, '
              'shu chatda bizga yozing.',
        'ru': 'Водитель уже забрал ваш заказ, он в пути. Если нужно что-то изменить, '
              'напишите нам здесь, в этом чате.'
    },
    # Never says a driver has the order: the delivery failed and a new date is being chosen.
    'telegram.orders.cancel_refused.awaiting_new_date': {
        'en': 'Your delivery didn\'t go through and we\'re choosing a new date. '
              'If you need to change the order, write to us here in the chat.',
        'uz': 'Yetkazib berish amalga oshmadi, biz yangi sanani belgilayapmiz. '
              'Buyurtmani o\'zgartirish kerak bo\'lsa, shu chatda bizga yozing.',
        'ru': 'Доставка не состоялась, и мы подбираем новую дату. '
              'Если нужно изменить заказ, напишите нам здесь, в этом чате.'
    },
    'telegram.orders.cancel_refused.paid': {
        'en': 'This order is already paid, so it can\'t be cancelled here. '
              'Write to us here in the chat.',
        'uz': 'Bu buyurtma allaqachon to\'langan, shuning uchun uni bu yerda bekor qilib '
              'bo\'lmaydi. Shu chatda bizga yozing.',
        'ru': 'Этот заказ уже оплачен, поэтому отменить его здесь нельзя. '
              'Напишите нам здесь, в этом чате.'
    },
    # PAID, on a Bank Transfer order (owner, 2026-12-22). uz/ru: NATIVE-READ.
    'telegram.orders.cancel_refused.on_contract': {
        'en': 'This order is covered by your company\'s contract, so it can\'t be cancelled here. '
              'Write to us here in the chat.',
        'uz': 'Bu buyurtma kompaniyangiz shartnomasi bo\'yicha rasmiylashtirilgan, shuning uchun uni bu yerda '
              'bekor qilib bo\'lmaydi. Shu chatda bizga yozing.',
        'ru': 'Этот заказ оформлен по договору вашей компании, поэтому отменить его здесь нельзя. '
              'Напишите нам здесь, в этом чате.'
    },
    # NOT_CANCELLABLE: next step added 2026-10-22 (owner-approved wording).
    'telegram.orders.cancel_refused.not_cancellable': {
        'en': 'This order can no longer be cancelled. '
              'If you have a question about it, write to us here in the chat.',
        'uz': 'Bu buyurtmani endi bekor qilib bo\'lmaydi. Savolingiz bo\'lsa, shu chatda bizga yozing.',
        'ru': 'Этот заказ больше нельзя отменить. '
              'Если у вас есть вопрос, напишите нам здесь, в этом чате.'
    },
    'telegram.orders.tracking_title': {
        'en': 'Order Tracking',
        'uz': 'Buyurtmani kuzatish',
        'ru': 'Отслеживание заказа'
    },
    'telegram.orders.timeline': {
        'en': 'Timeline',
        'uz': 'Jarayon',
        'ru': 'Хронология'
    },
    'telegram.orders.current_status': {
        'en': 'Current',
        'uz': 'Joriy',
        'ru': 'Текущий'
    },
    'telegram.orders.status_created': {
        'en': 'Order Placed',
        'uz': 'Buyurtma qabul qilindi',
        'ru': 'Заказ создан'
    },
    'telegram.orders.status_pending': {
        'en': 'Pending Confirmation',
        'uz': 'Tasdiqlanish kutilmoqda',
        'ru': 'Ожидает подтверждения'
    },
    'telegram.orders.status_confirmed': {
        'en': 'Order Confirmed',
        'uz': 'Buyurtma tasdiqlandi',
        'ru': 'Заказ подтвержден'
    },
    'telegram.orders.status_preparing': {
        'en': 'Being Prepared',
        'uz': 'Tayyorlanmoqda',
        'ru': 'Готовится'
    },
    'telegram.orders.status_out_for_delivery': {
        'en': 'Out for Delivery',
        'uz': 'Yetkazib berish yo\'lida',
        'ru': 'Передан в доставку'
    },
    'telegram.orders.status_delivered': {
        'en': 'Delivered',
        'uz': 'Yetkazib berildi',
        'ru': 'Доставлено'
    },
    'telegram.orders.status_cancelled': {
        'en': 'Cancelled',
        'uz': 'Bekor qilindi',
        'ru': 'Отменен'
    },
    'telegram.orders.status_returned': {
        'en': 'Returned',
        'uz': 'Qaytarildi',
        'ru': 'Возвращен'
    },
    # Not an order status: the backend's `display_status` while a failed delivery waits
    # for a new date (F15). Named on the order detail line and as the Track screen's
    # current step. Keep it worded like the web pages' label for the same state.
    'telegram.orders.status_awaiting_new_date': {
        'en': 'Awaiting a new delivery date',
        'uz': 'Yangi yetkazib berish sanasi kutilmoqda',
        'ru': 'Ожидает новой даты доставки'
    },
    # The heading of the order detail screen's status line ("📊 Status: ✅ …").
    'telegram.orders.detail_status_label': {
        'en': 'Status',
        'uz': 'Holati',
        'ru': 'Статус'
    },
    # The storefront's label for the backend's `display_status` while a failed delivery
    # waits for a new date (F15). Rendered by frontend/macros/order_status.html and
    # carried in PAGE_DATA `i18n.status_labels` on the orders page and the order modal.
    # English source text as the key: the Jinja `|t` filter looks it up verbatim.
    # Worded like the customer bot's `telegram.orders.status_awaiting_new_date`.
    'Awaiting a new delivery date': {
        'en': 'Awaiting a new delivery date',
        'uz': 'Yangi yetkazib berish sanasi kutilmoqda',
        'ru': 'Ожидает новой даты доставки'
    },
    'telegram.orders.driver': {
        'en': 'Driver',
        'uz': 'Kuryer',
        'ru': 'Курьер'
    },
    'telegram.orders.no_address_prompt': {
        'en': 'Please add a delivery address to continue.',
        'uz': 'Davom etish uchun yetkazib berish manzilini qo\'shing.',
        'ru': 'Пожалуйста, добавьте адрес доставки для продолжения.'
    },
    'telegram.orders.select_address': {
        'en': 'Select delivery address:',
        'uz': 'Yetkazib berish manzilini tanlang:',
        'ru': 'Выберите адрес доставки:'
    },
    'telegram.orders.select_payment': {
        'en': 'Select payment method:',
        'uz': 'To\'lov usulini tanlang:',
        'ru': 'Выберите способ оплаты:'
    },
    # The one-tap add-on row under Confirm (spec 2026-11-18 §6.10, §6.27, verbatim): `{name}` and `{price}` are the
    # estimate's `add_on.name` and live `add_on.unit_price` (formatted with the currency word); the toasts after ➕ / ✕.
    'telegram.orders.add_on_button': {
        'en': '➕ Add {name} · {price}',
        'uz': '➕ {name} qo\'shish · {price}',  # NATIVE-READ
        'ru': '➕ Добавить {name} · {price}',  # NATIVE-READ
    },
    'telegram.orders.add_on_added': {
        'en': '✓ Added',
        'uz': '✓ Qo\'shildi',  # NATIVE-READ
        'ru': '✓ Добавлено',  # NATIVE-READ
    },
    'telegram.orders.add_on_hidden': {
        'en': 'Okay 👌',
        'uz': 'Yaxshi 👌',  # NATIVE-READ
        'ru': 'Хорошо 👌',  # NATIVE-READ
    },
    # The basket changed after the way to pay was chosen (spec 2026-11-18 §6.27, verbatim): the picker is drawn again.
    'telegram.orders.choose_payment_again': {
        'en': 'Please choose the payment method again.',
        'uz': 'To\'lov usulini qayta tanlang.',  # NATIVE-READ
        'ru': 'Выберите способ оплаты ещё раз.',  # NATIVE-READ
    },
    # No way to pay for this basket (spec 2026-11-18 §6.27, verbatim); `{edit_label}` is `telegram.order.edit`.
    'telegram.orders.no_payment_method_for_order': {
        'en': 'You can change the cart with {edit_label}.',
        'uz': 'Savatni {edit_label} tugmasi bilan o\'zgartirishingiz mumkin.',  # NATIVE-READ
        'ru': 'Корзину можно изменить кнопкой {edit_label}.',  # NATIVE-READ
    },
    'telegram.orders.missing_info': {
        'en': 'Missing order information. Please try again.',
        'uz': 'Buyurtma ma\'lumotlari yetishmayapti. Iltimos, qayta urinib ko\'ring.',
        'ru': 'Недостаточно данных для заказа. Пожалуйста, попробуйте снова.'
    },
    'telegram.orders.cart_empty': {
        'en': 'Your cart is empty.',
        'uz': 'Savatingiz bo\'sh.',
        'ru': 'Ваша корзина пуста.'
    },
    'telegram.orders.placed_success': {
        'en': '✅ Order placed successfully!',
        'uz': '✅ Buyurtma muvaffaqiyatli joylashtirildi!',
        'ru': '✅ Заказ успешно оформлен!'
    },
    # Rendered by `confirm_order` ONLY when Telegram refused both the edit and
    # the replacement of the checkout bubble AFTER the order was created. The
    # callback alert is then the last surface the customer has, so it must say
    # the order stands — an unseeded key humanises to English here, i.e. an
    # invitation to order twice. Keep every language under 200 characters:
    # Telegram rejects a longer answerCallbackQuery outright.
    'telegram.orders.order_placed_screen_not_updated': {
        'en': '✅ Your order was placed. We could not refresh this screen — please do not order again. You will find it under «My Orders».',
        'uz': '✅ Buyurtmangiz qabul qilindi. Bu ekranni yangilay olmadik — iltimos, qayta buyurtma bermang. Uni «Buyurtmalarim» bo\'limidan topasiz.',
        'ru': '✅ Ваш заказ оформлен. Не удалось обновить этот экран — пожалуйста, не оформляйте его повторно. Он есть в разделе «Мои заказы».'
    },
    'telegram.orders.preparing_payment_message': {
        'en': (
            '⏳ Your order #{order_number} has been received!\n\n'
            'We are registering your items with the tax authority (Asl belgisi) — '
            'this is a mandatory step that takes exactly 1 minute.\n\n'
            'Please wait. Your payment link will arrive automatically. Do not close this chat.'
        ),
        'uz': (
            '⏳ #{order_number}-sonli buyurtmangiz qabul qilindi!\n\n'
            'Mahsulotlaringizni soliq tizimida (Asl belgisi) ro\'yxatdan o\'tkazmoqdamiz — '
            'bu majburiy jarayon, atigi 1 daqiqa davom etadi.\n\n'
            'Iltimos, kuting. To\'lov havolasi avtomatik yuboriladi. Chatni yopmang.'
        ),
        'ru': (
            '⏳ Ваш заказ №{order_number} принят!\n\n'
            'Мы регистрируем ваши товары в системе Asl belgisi — '
            'это обязательный процесс, который занимает ровно 1 минуту.\n\n'
            'Пожалуйста, подождите. Ссылка для оплаты придёт автоматически. Не закрывайте чат.'
        ),
    },
    'telegram.orders.payment_link_ready_notice': {
        'en': '✅ Order #{order_number} is ready — payment link sent below.',
        'uz': '✅ #{order_number}-sonli buyurtma tayyor — to\'lov havolasi quyida yuborildi.',
        'ru': '✅ Заказ №{order_number} готов — ссылка для оплаты отправлена ниже.',
    },
    # Rendered by `confirm_order` when `POST /orders` SUCCEEDED but the PSP
    # could not mint a payment link. The order exists; only the link is
    # missing. Saying just "payment failed" here reads as "nothing happened"
    # and the customer's next move is to order the same basket again — so this
    # copy leads with the order being placed and names it, and the screen it
    # sits on carries Retry payment (which re-pays THIS order) and My Orders.
    'telegram.orders.payment_link_failed_message': {
        'en': (
            '✅ Your order #{order_number} has been placed — it is safe.\n\n'
            '⚠️ We could not create the payment link just now. Please do not order again.\n\n'
            'Tap «Retry Payment» to get a new link for this same order, or find it under «My Orders».'
        ),
        'uz': (
            '✅ #{order_number}-sonli buyurtmangiz qabul qilindi — u saqlanib turibdi.\n\n'
            '⚠️ Hozir to\'lov havolasini yaratib bo\'lmadi. Iltimos, qayta buyurtma bermang.\n\n'
            'Shu buyurtma uchun yangi havola olish uchun «To\'lovni qaytadan amalga oshirish» tugmasini bosing '
            'yoki uni «Buyurtmalarim» bo\'limidan toping.'
        ),
        'ru': (
            '✅ Ваш заказ №{order_number} оформлен — он сохранён.\n\n'
            '⚠️ Сейчас не удалось создать ссылку для оплаты. Пожалуйста, не оформляйте заказ повторно.\n\n'
            'Нажмите «Повторить платеж», чтобы получить новую ссылку для этого же заказа, '
            'или найдите его в разделе «Мои заказы».'
        ),
    },
    'telegram.orders.asl_belgisi_error_message': {
        'en': (
            '⚠️ The Asl belgisi (tax authority) system is temporarily unavailable.\n\n'
            'We could not prepare your payment link. What would you like to do?'
        ),
        'uz': (
            '⚠️ Hozirda «Asl belgisi» tizimida texnik nosozlik mavjud.\n\n'
            'To\'lov havolasini yaratib bo\'lmayapti. Nima qilmoqchisiz?'
        ),
        'ru': (
            '⚠️ Система «Asl belgisi» временно недоступна.\n\n'
            'Не удаётся создать ссылку для оплаты. Выберите действие:'
        ),
    },
    'telegram.orders.asl_belgisi_switch_cash': {
        'en': '💵 Pay with cash',
        'uz': '💵 Naqd pul bilan to\'lash',
        'ru': '💵 Оплатить наличными',
    },
    'telegram.orders.asl_belgisi_retry': {
        'en': '🔄 Try again',
        'uz': '🔄 Qayta urinish',
        'ru': '🔄 Попробовать снова',
    },
    'telegram.orders.cash_note': {
        'en': 'Please have the exact amount ready for the driver.',
        'uz': 'Iltimos, kuryer uchun aniq summani tayyorlab qo\'ying.',
        'ru': 'Пожалуйста, подготовьте точную сумму для курьера.'
    },
    'telegram.orders.confirmation_title': {
        'en': 'Order Confirmation',
        'uz': 'Buyurtmani tasdiqlash',
        'ru': 'Подтверждение заказа'
    },
    'telegram.orders.payment_info': {
        'en': 'Payment method',
        'uz': 'To\'lov usuli',
        'ru': 'Способ оплаты'
    },
    'telegram.orders.delivery_fee': {
        'en': 'Delivery fee: {amount} so\'m',
        'uz': 'Yetkazib berish narxi: {amount} so\'m',  # NATIVE-READ
        'ru': 'Стоимость доставки: {amount} сум'  # NATIVE-READ
    },
    'telegram.orders.grand_total': {
        'en': 'Grand total: {amount} so\'m',
        'uz': 'Umumiy summa: {amount} so\'m',  # NATIVE-READ
        'ru': 'Итого к оплате: {amount} сум'  # NATIVE-READ
    },

    # Checkout quote block. Every figure is the server's; the RATE is always a
    # parameter, never literal copy — see docs/superpowers/specs/
    # 2026-08-27-loyalty-tier-cod-discount-design.md §2.
    'telegram.orders.estimate_discount_line': {
        'en': 'Discount: −{amount} so\'m',
        'uz': 'Chegirma: −{amount} so\'m',  # NATIVE-READ
        'ru': 'Скидка: −{amount} сум'  # NATIVE-READ
    },
    'telegram.orders.estimate_reward_line': {
        'en': 'Reward: −{amount} so\'m',
        'uz': 'Mukofot: −{amount} so\'m',  # NATIVE-READ
        'ru': 'Награда: −{amount} сум'  # NATIVE-READ
    },
    'telegram.orders.estimate_tier_line': {
        'en': '{tier_name} bot discount −{percentage}% 🏷 — −{amount} so\'m',
        'uz': '{tier_name} bot chegirmasi −{percentage}% 🏷 — −{amount} so\'m',  # NATIVE-READ
        'ru': 'Скидка {tier_name} в боте −{percentage}% 🏷 — −{amount} сум'  # NATIVE-READ
    },
    # Order-details / order-placed screens (MessageBuilder.build_order_summary).
    # The order payload carries tier_discount but not tier_name or
    # tier_discount_percentage (see business_app/serializers/order_serializers.py),
    # so — unlike estimate_tier_line above — this line needs only the amount.
    'telegram.orders.order_tier_discount_line': {
        'en': '🏷 Tier discount (bot & website perk) — −{amount} so\'m',
        'uz': '🏷 Daraja chegirmasi (bot va sayt bonusi) — −{amount} so\'m',  # NATIVE-READ
        'ru': '🏷 Скидка уровня (бонус бота и сайта) — −{amount} сум'  # NATIVE-READ
    },
    'telegram.orders.detail_paid_line': {
        'en': '✅ Paid: {amount} so\'m',
        'uz': '✅ To\'langan: {amount} so\'m',  # NATIVE-READ
        'ru': '✅ Оплачено: {amount} сум'  # NATIVE-READ
    },
    'telegram.orders.detail_to_pay_line': {
        'en': '💵 To pay: {amount} so\'m',
        'uz': '💵 To\'lash kerak: {amount} so\'m',  # NATIVE-READ
        'ru': '💵 К оплате: {amount} сум'  # NATIVE-READ
    },
    # A Bank Transfer order, in place of the two lines above: no money has arrived (owner, 2026-12-22).
    'telegram.orders.detail_contract_line': {
        'en': '🏦 Bank transfer, under your company\'s contract',
        'uz': '🏦 Bank o\'tkazmasi, kompaniyangiz shartnomasi bo\'yicha',  # NATIVE-READ
        'ru': '🏦 Банковский перевод по договору вашей компании'  # NATIVE-READ
    },
    # `{icon}` is presentation, chosen by the rail (💰 cash / 💳 card /
    # 🏦 bank transfer) — never the rail's NAME. The name is already stated
    # two lines above (telegram.orders.payment_info), so repeating it here in
    # a parenthetical read as redundant on the confirmation screen; the owner's
    # screenshot review asked for the icon alone to tie the two lines together.
    # The confirm screen's prepaid balance (owner 2026-10-23): a deduction under the discounts,
    # and what is left of the balance after the order. Same term as telegram.orders.cod_prepaid_balance.
    'telegram.orders.estimate_prepaid_line': {
        'en': 'Prepaid balance — −{amount} so\'m',
        'uz': 'Oldindan to\'langan qoldiq — −{amount} so\'m',  # NATIVE-READ
        'ru': 'Предоплаченный остаток — −{amount} сум'  # NATIVE-READ
    },
    'telegram.orders.estimate_prepaid_balance_after': {
        'en': '💳 Prepaid balance after this order: {amount} so\'m',
        'uz': '💳 Ushbu buyurtmadan so\'ng oldindan to\'langan qoldiq: {amount} so\'m',  # NATIVE-READ
        'ru': '💳 Предоплаченный остаток после этого заказа: {amount} сум'  # NATIVE-READ
    },
    'telegram.orders.estimate_payable': {
        'en': '{icon} To pay: {amount} so\'m',
        'uz': '{icon} To\'lash: {amount} so\'m',  # NATIVE-READ
        'ru': '{icon} К оплате: {amount} сум'  # NATIVE-READ
    },
    # The payment-method PICKER's neutral total (owner screenshot review): the
    # basket's plain, undiscounted total, shown before any rail is chosen —
    # never the discounted `estimate_payable` figure.
    'telegram.orders.estimate_neutral_total': {
        'en': 'Total: {amount} so\'m',
        'uz': 'Jami: {amount} so\'m',  # NATIVE-READ
        'ru': 'Итого: {amount} сум'  # NATIVE-READ
    },
    # UNUSED as of the owner's screenshot review: the card confirm screen no
    # longer renders this pitch (it read as confusing after the rail was
    # already chosen). The motivator now lives on the picker's cash BUTTON
    # instead. Row left in place — seeding is a deploy step, not a code
    # change, and this key stays harmless if some future screen wants it.
    'telegram.orders.estimate_cod_savings': {
        'en': '💵 Pay cash on delivery and save {amount} so\'m',
        'uz': '💵 Yetkazib berishda naqd to\'lasangiz {amount} so\'m tejaysiz',  # NATIVE-READ
        'ru': '💵 Оплатите наличными при доставке и сэкономьте {amount} сум'  # NATIVE-READ
    },

    # Web checkout summary. These are English SOURCE strings: the `| t` filter in
    # checkout.html looks the key up verbatim, so the row is what gives uz/ru.
    'Discount': {
        'en': 'Discount', 'uz': 'Chegirma', 'ru': 'Скидка'
    },
    'Tier discount (bot & website perk)': {
        'en': 'Tier discount (bot & website perk)',
        'uz': 'Daraja chegirmasi (bot va sayt bonusi)',
        'ru': 'Скидка уровня (бонус бота и сайта)',
    },
    'Subscription discount': {
        'en': 'Subscription discount', 'uz': 'Obuna chegirmasi', 'ru': 'Скидка по подписке'
    },
    'Reward discount': {
        'en': 'Reward discount', 'uz': 'Mukofot chegirmasi', 'ru': 'Скидка по награде'
    },
    '{tier} website discount ({percent}%)': {
        'en': '{tier} website discount ({percent}%)',
        'uz': '{tier} sayt chegirmasi ({percent}%)',
        'ru': 'Скидка {tier} на сайте ({percent}%)'
    },
    'Pay cash on delivery and save {amount}': {
        'en': 'Pay cash on delivery and save {amount}',
        'uz': "Yetkazib berishda naqd to‘lasangiz {amount} tejaysiz",
        'ru': 'Оплатите наличными при доставке и сэкономьте {amount}'
    },

    'telegram.orders.selected_address': {
        'en': 'Selected address #{address_id}',
        'uz': 'Tanlangan manzil #{address_id}',
        'ru': 'Выбранный адрес #{address_id}'
    },

    # ============================================================================
    # Telegram Subscription Buttons (telegram.subscription.*)
    # ============================================================================
    'telegram.subscription.create': {
        'en': '➕ Create Subscription',
        'uz': '➕ Obuna yaratish',
        'ru': '➕ Создать подписку'
    },
    'telegram.subscription.statistics': {
        'en': '📊 My Statistics',
        'uz': '📊 Mening statistikam',
        'ru': '📊 Моя статистика'
    },
    'telegram.subscription.edit': {
        'en': '✏️ Edit Subscription',
        'uz': '✏️ Obunani tahrirlash',
        'ru': '✏️ Редактировать подписку'
    },
    'telegram.subscription.manage_items': {
        'en': '📦 Manage Items',
        'uz': '📦 Mahsulotlarni boshqarish',
        'ru': '📦 Управление товарами'
    },
    'telegram.subscription.billing': {
        'en': '💳 Billing',
        'uz': '💳 To\'lovlar',
        'ru': '💳 Платежи'
    },
    'telegram.subscription.add_item': {
        'en': '➕ Add Item',
        'uz': '➕ Mahsulot qo\'shish',
        'ru': '➕ Добавить товар'
    },
    'telegram.subscription.add_more_items': {
        'en': '➕ Add More Items',
        'uz': '➕ Yana qo\'shish',
        'ru': '➕ Добавить ещё'
    },
    'telegram.subscription.change_frequency': {
        'en': '📅 Change Frequency',
        'uz': '📅 Chastotani o\'zgartirish',
        'ru': '📅 Изменить частоту'
    },
    'telegram.subscription.change_payment': {
        'en': '💳 Change Payment Method',
        'uz': '💳 To\'lov usulini o\'zgartirish',
        'ru': '💳 Изменить способ оплаты'
    },
    'telegram.subscription.total_deliveries': {
        'en': 'Total Deliveries',
        'uz': 'Jami yetkazib berishlar',
        'ru': 'Всего доставок'
    },
    'telegram.subscription.total_spent': {
        'en': 'Total Spent',
        'uz': 'Jami sarflangan',
        'ru': 'Всего потрачено'
    },

    # ============================================================================
    # Telegram Help/Support/Admin Messages (telegram.help/support/admin.*)
    # ============================================================================
    'telegram.help.command_hint': {
        'en': 'Choose a section with the buttons below 👇',
        'uz': "Kerakli bo'limni pastdagi tugmalar orqali tanlang 👇",
        'ru': 'Выберите нужный раздел кнопками внизу 👇'
    },
    'telegram.support.menu_coming_soon': {
        'en': '🆘 Support menu coming soon!',
        'uz': '🆘 Yordam menyusi tez orada ishga tushadi!',
        'ru': '🆘 Меню поддержки скоро будет доступно!'
    },
    'telegram.support.faq_coming_soon': {
        'en': '❓ FAQ coming soon!',
        'uz': '❓ Tez-tez so\'raladigan savollar tez orada qo\'shiladi!',
        'ru': '❓ Раздел FAQ скоро будет доступен!'
    },
    'telegram.support.contact_message': {
        'en': '📞 Contact support: @aqua_element_support',
        'uz': '📞 Yordam bilan bog\'lanish: @aqua_element_support',
        'ru': '📞 Связаться с поддержкой: @aqua_element_support'
    },
    'telegram.admin.panel_coming_soon': {
        'en': '🔧 Admin panel functionality coming soon!',
        'uz': '🔧 Admin panel funksiyalari tez orada qo\'shiladi!',
        'ru': '🔧 Функции админ-панели скоро будут доступны!'
    },
    'telegram.admin.orders_panel_coming_soon': {
        'en': '📊 Admin orders panel coming soon!',
        'uz': '📊 Admin buyurtmalar paneli tez orada qo\'shiladi!',
        'ru': '📊 Панель заказов для админа скоро будет доступна!'
    },
    'telegram.admin.analytics_coming_soon': {
        'en': '📈 Admin analytics coming soon!',
        'uz': '📈 Admin analitika tez orada qo\'shiladi!',
        'ru': '📈 Аналитика для админа скоро будет доступна!'
    },
    'telegram.bot.command.start_desc': {
        'en': 'Start the bot and show main menu',
        'uz': 'Botni ishga tushirish va asosiy menyuni ko\'rsatish',
        'ru': 'Запустить бота и открыть главное меню'
    },
    'telegram.bot.command.menu_desc': {
        'en': 'Show main menu',
        'uz': 'Asosiy menyuni ko\'rsatish',
        'ru': 'Показать главное меню'
    },
    'telegram.bot.command.help_desc': {
        'en': 'Get help and support',
        'uz': 'Yordam va qo\'llab-quvvatlash',
        'ru': 'Получить помощь и поддержку'
    },
    'telegram.bot.command.language_desc': {
        'en': 'Change language settings',
        'uz': 'Til sozlamalarini o\'zgartirish',
        'ru': 'Изменить настройки языка'
    },
    'telegram.registration.start_command_prompt': {
        'en': 'Please start with /start command.',
        'uz': 'Iltimos, /start buyrug\'i bilan boshlang.',
        'ru': 'Пожалуйста, начните с команды /start.'
    },
    'telegram.bot.rate_limit_exceeded': {
        'en': '⏳ Please slow down. Try again in a moment.',
        'uz': '⏳ Iltimos, biroz sekinroq yuboring. Bir ozdan keyin yana urinib ko\'ring.',
        'ru': '⏳ Пожалуйста, отправляйте сообщения немного реже. Попробуйте снова через мгновение.'
    },
    'telegram.bot.otp.invalid_format': {
        'en': '❌ Invalid code format. Please enter the 6-digit verification code:',
        'uz': '❌ Kod formati noto\'g\'ri. Iltimos, 6 xonali tasdiqlash kodini kiriting:',
        'ru': '❌ Неверный формат кода. Пожалуйста, введите 6-значный код подтверждения:'
    },
    'telegram.bot.otp.auth_error': {
        'en': '❌ Authentication error. Please try again later.',
        'uz': '❌ Autentifikatsiya xatoligi. Iltimos, keyinroq qayta urinib ko\'ring.',
        'ru': '❌ Ошибка аутентификации. Пожалуйста, попробуйте позже.'
    },
    'telegram.bot.otp.success_message': {
        'en': '✅ *Phone verified successfully!*\n\nYour phone number has been verified. You can now place orders and receive notifications.',
        'uz': '✅ *Telefon muvaffaqiyatli tasdiqlandi!*\n\nTelefon raqamingiz tasdiqlandi. Endi buyurtma berishingiz va bildirishnomalarni olishingiz mumkin.',
        'ru': '✅ *Телефон успешно подтвержден!*\n\nВаш номер телефона подтвержден. Теперь вы можете оформлять заказы и получать уведомления.'
    },
    'telegram.bot.otp.failed_with_reason': {
        'en': '❌ Verification failed: {error}\n\nPlease enter the correct code or click /cancel to stop:',
        'uz': '❌ Tasdiqlash amalga oshmadi: {error}\n\nIltimos, to\'g\'ri kodni kiriting yoki to\'xtatish uchun /cancel ni bosing:',
        'ru': '❌ Проверка не удалась: {error}\n\nПожалуйста, введите правильный код или нажмите /cancel для отмены:'
    },
    'telegram.bot.otp.failed_generic': {
        'en': '❌ Verification failed. Please try again later.',
        'uz': '❌ Tasdiqlash amalga oshmadi. Iltimos, keyinroq qayta urinib ko\'ring.',
        'ru': '❌ Проверка не удалась. Пожалуйста, попробуйте позже.'
    },
    'telegram.bot.location.received_prompt': {
        'en': '📍 Location received! Please provide a title for this address:',
        'uz': '📍 Joylashuv qabul qilindi! Iltimos, ushbu manzilga nom kiriting:',
        'ru': '📍 Местоположение получено! Пожалуйста, укажите название для этого адреса:'
    },
    'telegram.bot.location.shared_general': {
        'en': '📍 Thanks for sharing your location!\n\nLat: {latitude}, Lng: {longitude}\n\nIf you want to add this as a delivery address, please go to:\nProfile → Addresses → Add Address',
        'uz': '📍 Joylashuvingizni ulashganingiz uchun rahmat!\n\nKenglik: {latitude}, Uzunlik: {longitude}\n\nBuni yetkazib berish manzili sifatida qo\'shmoqchi bo\'lsangiz, quyidagiga o\'ting:\nProfil → Manzillar → Manzil qo\'shish',
        'ru': '📍 Спасибо, что поделились местоположением!\n\nШирота: {latitude}, Долгота: {longitude}\n\nЕсли хотите добавить его как адрес доставки, перейдите:\nПрофиль → Адреса → Добавить адрес'
    },
    'telegram.bot.voice.not_supported': {
        'en': '🎙️ Voice message received! Currently, I can only respond to text messages. Please type your message or use the menu buttons.',
        'uz': '🎙️ Ovozli xabar qabul qilindi! Hozircha men faqat matnli xabarlarga javob bera olaman. Iltimos, xabaringizni yozing yoki menyu tugmalaridan foydalaning.',
        'ru': '🎙️ Голосовое сообщение получено! Сейчас я могу отвечать только на текстовые сообщения. Пожалуйста, напишите сообщение или используйте кнопки меню.'
    },

    # ============================================================================
    # Telegram Product Messages (telegram.products.*)
    # ============================================================================
    'telegram.products.category_empty': {
        'en': 'No products found in this category.',
        'uz': 'Ushbu toifada mahsulotlar topilmadi.',
        'ru': 'В этой категории товары не найдены.'
    },
    'telegram.products.invalid_action': {
        'en': 'Invalid action.',
        'uz': 'Noto\'g\'ri amal.',
        'ru': 'Недопустимое действие.'
    },
    'telegram.products.no_results_for_search': {
        'en': 'No products found for "{search_term}".',
        'uz': '"{search_term}" bo\'yicha mahsulot topilmadi.',
        'ru': 'По запросу "{search_term}" товары не найдены.'
    },
    'telegram.products.no_products_found': {
        'en': 'No products found.',
        'uz': 'Mahsulotlar topilmadi.',
        'ru': 'Товары не найдены.'
    },
    # The row under every water list (spec 2026-11-18 §6.27, verbatim); `{icon}` is `shared.constants.ACCESSORIES_ICON`.
    'telegram.products.accessories_button': {
        'en': '{icon} Accessories',
        'uz': '{icon} Aksessuarlar',  # NATIVE-READ
        'ru': '{icon} Аксессуары',  # NATIVE-READ
    },
    'telegram.products.in_stock': {
        'en': 'In stock',
        'uz': 'Mavjud',
        'ru': 'В наличии'
    },
    'telegram.products.out_of_stock': {
        'en': 'Out of stock',
        'uz': 'Tugagan',
        'ru': 'Нет в наличии'
    },
    'telegram.products.volume_label': {
        'en': 'Volume',
        'uz': 'Hajm',
        'ru': 'Объем'
    },
    'telegram.products.stock_label': {
        'en': 'Stock',
        'uz': 'Qoldiq',
        'ru': 'Остаток'
    },
    'telegram.products.search_results_for': {
        'en': '🔍 Search results for "{search_term}":',
        'uz': '🔍 "{search_term}" bo\'yicha qidiruv natijalari:',
        'ru': '🔍 Результаты поиска по запросу "{search_term}":'
    },
    'telegram.products.category_label': {
        'en': 'Category',
        'uz': 'Toifa',
        'ru': 'Категория'
    },
    'telegram.products.cart_cleared': {
        'en': '🗑️ Cart cleared!',
        'uz': '🗑️ Savat tozalandi!',
        'ru': '🗑️ Корзина очищена!'
    },

    # ============================================================================
    # Telegram Profile/Phone Core Messages (telegram.profile/phone/common.*)
    # ============================================================================
    'telegram.common.not_set': {
        'en': 'Not set',
        'uz': 'Belgilanmagan',
        'ru': 'Не указано'
    },
    'telegram.common.unknown': {
        'en': 'Unknown',
        'uz': 'Noma\'lum',
        'ru': 'Неизвестно'
    },
    'telegram.common.address': {
        'en': 'Address',
        'uz': 'Manzil',
        'ru': 'Адрес'
    },
    'telegram.phone.change_number': {
        'en': '📝 Change Phone Number',
        'uz': '📝 Telefon raqamini o\'zgartirish',
        'ru': '📝 Изменить номер телефона'
    },
    'telegram.phone.share_own_phone': {
        'en': '❌ Please share your own phone number.',
        'uz': '❌ Iltimos, o\'zingizning telefon raqamingizni ulashing.',
        'ru': '❌ Пожалуйста, поделитесь своим номером телефона.'
    },
    'telegram.phone.phone_accepted': {
        'en': '✅ Phone number accepted!',
        'uz': '✅ Telefon raqami qabul qilindi!',
        'ru': '✅ Номер телефона принят!'
    },
    'telegram.enter_name': {
        'en': '👤 Please enter your full name:',
        'uz': '👤 Iltimos, to\'liq ismingizni kiriting:',
        'ru': '👤 Пожалуйста, введите ваше полное имя:'
    },
    'telegram.name.too_short': {
        'en': '❌ Name is too short. Please enter at least 2 characters.',
        'uz': '❌ Ism juda qisqa. Iltimos, kamida 2 ta belgi kiriting.',
        'ru': '❌ Имя слишком короткое. Пожалуйста, введите не менее 2 символов.'
    },
    'telegram.name.invalid': {
        'en': '❌ Invalid name. Please try again.',
        'uz': '❌ Noto\'g\'ri ism. Iltimos, qaytadan urinib ko\'ring.',
        'ru': '❌ Некорректное имя. Пожалуйста, попробуйте снова.'
    },
    'telegram.profile_updated': {
        'en': '✅ Profile updated successfully!',
        'uz': '✅ Profil muvaffaqiyatli yangilandi!',
        'ru': '✅ Профиль успешно обновлен!'
    },
    'telegram.phone.verification_sms_sent': {
        'en': '📱 *Phone Verification*\n\nAn SMS with a verification code has been sent to *{phone}*.\n\nPlease reply with the 6-digit code to verify your phone number.',
        'uz': '📱 *Telefonni tasdiqlash*\n\nTasdiqlash kodi yuborildi: *{phone}*.\n\nIltimos, telefon raqamingizni tasdiqlash uchun 6 xonali kodni kiriting.',
        'ru': '📱 *Подтверждение телефона*\n\nSMS с кодом подтверждения отправлено на номер *{phone}*.\n\nПожалуйста, введите 6-значный код для подтверждения номера.'
    },
    'telegram.phone.verification_code_sent_toast': {
        'en': 'Verification code sent!',
        'uz': 'Tasdiqlash kodi yuborildi!',
        'ru': 'Код подтверждения отправлен!'
    },
    'telegram.phone.verification_code_send_failed_toast': {
        'en': 'Failed to send code!',
        'uz': 'Kodni yuborib bo\'lmadi!',
        'ru': 'Не удалось отправить код!'
    },
    'telegram.phone.verification_sms_send_failed': {
        'en': '❌ Could not send verification SMS: {error}\n\nPlease try again later.',
        'uz': '❌ Tasdiqlash SMS xabarini yuborib bo\'lmadi: {error}\n\nIltimos, keyinroq qayta urinib ko\'ring.',
        'ru': '❌ Не удалось отправить SMS с кодом подтверждения: {error}\n\nПожалуйста, попробуйте позже.'
    },
    'telegram.registration.share_contact_prompt': {
        'en': 'Please share your contact:',
        'uz': 'Iltimos, kontaktingizni ulashing:',
        'ru': 'Пожалуйста, поделитесь своим контактом:'
    },
    'telegram.back': {
        'en': '⬅️ Back',
        'uz': '⬅️ Ortga',
        'ru': '⬅️ Назад'
    },
    'telegram.action_cancelled': {
        'en': '❌ Action cancelled.',
        'uz': '❌ Amal bekor qilindi.',
        'ru': '❌ Действие отменено.'
    },
    'telegram.action_cancelled_short': {
        'en': '❌ Cancelled',
        'uz': '❌ Bekor qilindi',
        'ru': '❌ Отменено'
    },
    'telegram.common.processing': {
        'en': 'Processing...',
        'uz': 'Qayta ishlanmoqda...',
        'ru': 'Обработка...'
    },
    'telegram.common.user_fallback': {
        'en': 'User',
        'uz': 'Foydalanuvchi',
        'ru': 'Пользователь'
    },
    'telegram.auth.failed': {
        'en': '❌ Authentication failed.',
        'uz': '❌ Autentifikatsiya muvaffaqiyatsiz.',
        'ru': '❌ Ошибка аутентификации.'
    },
    'telegram.auth.failed_try_again': {
        'en': '❌ Authentication failed. Please try again.',
        'uz': '❌ Autentifikatsiya muvaffaqiyatsiz. Iltimos, qayta urinib ko\'ring.',
        'ru': '❌ Ошибка аутентификации. Пожалуйста, попробуйте снова.'
    },
    'telegram.auth.login_required': {
        'en': '🔐 Please log in first.',
        'uz': '🔐 Iltimos, avval tizimga kiring.',
        'ru': '🔐 Пожалуйста, сначала войдите в систему.'
    },
    'telegram.auth.linking_success': {
        'en': '✅ Your Telegram account has been linked successfully.',
        'uz': '✅ Telegram akkauntingiz muvaffaqiyatli bog\'landi.',
        'ru': '✅ Ваш Telegram-аккаунт успешно привязан.'
    },
    'telegram.auth.linking_already_linked': {
        'en': 'ℹ️ This account is already linked.',
        'uz': 'ℹ️ Bu akkaunt allaqachon bog\'langan.',
        'ru': 'ℹ️ Этот аккаунт уже привязан.'
    },
    'telegram.auth.linking_expired': {
        'en': '⏳ This linking request has expired. Please try again.',
        'uz': '⏳ Bog\'lash so\'rovi muddati tugagan. Iltimos, qayta urinib ko\'ring.',
        'ru': '⏳ Срок действия запроса на привязку истек. Пожалуйста, попробуйте снова.'
    },
    'telegram.auth.linking_failed': {
        'en': '❌ Failed to link your account. Please try again.',
        'uz': '❌ Akkauntni bog\'lab bo\'lmadi. Iltimos, qayta urinib ko\'ring.',
        'ru': '❌ Не удалось привязать аккаунт. Пожалуйста, попробуйте снова.'
    },
    'telegram.auth.linking_error': {
        'en': '❌ An unexpected error occurred during linking.',
        'uz': '❌ Bog\'lash jarayonida kutilmagan xatolik yuz berdi.',
        'ru': '❌ Во время привязки произошла непредвиденная ошибка.'
    },
    'telegram.auth.registration_failed': {
        'en': '❌ Registration failed. Please try again later.',
        'uz': '❌ Ro\'yxatdan o\'tish muvaffaqiyatsiz. Iltimos, keyinroq qayta urinib ko\'ring.',
        'ru': '❌ Не удалось пройти регистрацию. Пожалуйста, попробуйте позже.'
    },
    'telegram.main_menu_prompt': {
        'en': 'Main menu:',
        'uz': 'Asosiy menyu:',
        'ru': 'Главное меню:'
    },
    'telegram.error.unknown': {
        'en': 'Unknown error',
        'uz': 'Noma\'lum xatolik',
        'ru': 'Неизвестная ошибка'
    },
    'telegram.registration_welcome': {
        'en': 'Welcome! Please choose your language.',
        'uz': 'Xush kelibsiz! Iltimos, tilni tanlang.',
        'ru': 'Добро пожаловать! Пожалуйста, выберите язык.'
    },
    'telegram.registration_complete': {
        'en': '✅ Registration completed successfully!',
        'uz': '✅ Ro\'yxatdan o\'tish muvaffaqiyatli yakunlandi!',
        'ru': '✅ Регистрация успешно завершена!'
    },
    'telegram.registration.enter_phone': {
        'en': 'Please share your phone number to continue.',
        'uz': 'Davom etish uchun telefon raqamingizni ulashing.',
        'ru': 'Поделитесь номером телефона, чтобы продолжить.'
    },
    'telegram.registration.invalid_language_selection': {
        'en': '❌ Invalid language selection',
        'uz': '❌ Noto\'g\'ri til tanlandi',
        'ru': '❌ Неверный выбор языка'
    },
    'telegram.registration.failed_toast': {
        'en': '❌ Registration failed',
        'uz': '❌ Ro\'yxatdan o\'tish muvaffaqiyatsiz',
        'ru': '❌ Ошибка регистрации'
    },
    'telegram.registration.failed_contact_support': {
        'en': '❌ Registration failed. Please try again with /start or contact support.',
        'uz': '❌ Ro\'yxatdan o\'tish muvaffaqiyatsiz. Iltimos, /start bilan qayta urinib ko\'ring yoki yordamga murojaat qiling.',
        'ru': '❌ Регистрация не удалась. Попробуйте снова через /start или обратитесь в поддержку.'
    },
    'telegram.registration.failed_try_start': {
        'en': '❌ Registration failed. Please try again with /start.',
        'uz': '❌ Ro\'yxatdan o\'tish muvaffaqiyatsiz. Iltimos, /start bilan qayta urinib ko\'ring.',
        'ru': '❌ Регистрация не удалась. Пожалуйста, попробуйте снова через /start.'
    },
    'telegram.registration.language_updated_toast': {
        'en': '✅ Language updated',
        'uz': '✅ Til yangilandi',
        'ru': '✅ Язык обновлен'
    },
    'telegram.registration.share_own_contact': {
        'en': '❌ Please share your own contact information.',
        'uz': '❌ Iltimos, o\'zingizning kontaktingizni ulashing.',
        'ru': '❌ Пожалуйста, поделитесь своим контактом.'
    },
    'telegram.profile_title': {
        'en': '👤 Profile',
        'uz': '👤 Profil',
        'ru': '👤 Профиль'
    },
    'telegram.profile_name': {
        'en': 'Name',
        'uz': 'Ism',
        'ru': 'Имя'
    },
    'telegram.profile_phone': {
        'en': 'Phone',
        'uz': 'Telefon',
        'ru': 'Телефон'
    },
    'telegram.profile_email': {
        'en': 'Email',
        'uz': 'Email',
        'ru': 'Эл. почта'
    },
    'telegram.profile_language': {
        'en': 'Language',
        'uz': 'Til',
        'ru': 'Язык'
    },
    'telegram.profile.edit_prompt': {
        'en': '✏️ Edit Profile\n\nWhat would you like to update?\n\nType the new information or use /cancel to go back.',
        'uz': '✏️ Profilni tahrirlash\n\nNimani yangilamoqchisiz?\n\nYangi ma\'lumotni kiriting yoki ortga qaytish uchun /cancel dan foydalaning.',
        'ru': '✏️ Редактирование профиля\n\nЧто вы хотите обновить?\n\nВведите новые данные или используйте /cancel для возврата.'
    },
    'telegram.profile.logout_confirm': {
        'en': 'Are you sure you want to logout?',
        'uz': 'Haqiqatan ham chiqishni xohlaysizmi?',
        'ru': 'Вы уверены, что хотите выйти?'
    },
    'telegram.profile.logout_confirmation_text': {
        'en': '🚪 **Are you sure you want to logout?**\n\nThis will log you out from both Telegram bot and web app.\n\nYou can always log back in by using /start',
        'uz': '🚪 **Haqiqatan ham chiqishni xohlaysizmi?**\n\nBu sizni Telegram bot va web ilovadan chiqaradi.\n\nIstalgan vaqtda /start orqali qayta kirishingiz mumkin.',
        'ru': '🚪 **Вы уверены, что хотите выйти?**\n\nВы выйдете из Telegram-бота и веб-приложения.\n\nВы всегда можете снова войти через /start.'
    },
    'telegram.profile.logout_yes_button': {
        'en': '✅ Yes, Logout',
        'uz': '✅ Ha, chiqish',
        'ru': '✅ Да, выйти'
    },
    'telegram.profile.logout_success_text': {
        'en': '🚪 **Logged out successfully!**\n\nYou have been logged out from all platforms.\n\nTo log back in, use the /start command.',
        'uz': '🚪 **Muvaffaqiyatli chiqildi!**\n\nSiz barcha platformalardan chiqarildingiz.\n\nQayta kirish uchun /start buyrug\'idan foydalaning.',
        'ru': '🚪 **Вы успешно вышли!**\n\nВы вышли со всех платформ.\n\nЧтобы войти снова, используйте команду /start.'
    },
    'telegram.profile.logout_success_toast': {
        'en': '✅ Logged out successfully!',
        'uz': '✅ Muvaffaqiyatli chiqildi!',
        'ru': '✅ Вы успешно вышли!'
    },
    'telegram.phone.title': {
        'en': '📱 Phone Verification',
        'uz': '📱 Telefonni tasdiqlash',
        'ru': '📱 Подтверждение телефона'
    },
    'telegram.phone.no_phone_added': {
        'en': 'No phone number added yet.',
        'uz': 'Hali telefon raqami qo\'shilmagan.',
        'ru': 'Номер телефона пока не добавлен.'
    },
    'telegram.phone.add_prompt': {
        'en': '➕ Add Phone Number',
        'uz': '➕ Telefon raqami qo\'shish',
        'ru': '➕ Добавить номер телефона'
    },
    'telegram.phone.verification_prompt': {
        'en': '✅ Verify Phone',
        'uz': '✅ Telefonni tasdiqlash',
        'ru': '✅ Подтвердить телефон'
    },
    'telegram.phone.phone_not_verified': {
        'en': '❌ Phone number is not verified.',
        'uz': '❌ Telefon raqami tasdiqlanmagan.',
        'ru': '❌ Номер телефона не подтвержден.'
    },
    'telegram.phone.phone_verified': {
        'en': '✅ Phone number is verified.',
        'uz': '✅ Telefon raqami tasdiqlangan.',
        'ru': '✅ Номер телефона подтвержден.'
    },
    'telegram.phone.send_code_prompt': {
        'en': 'Please share your phone number to receive a verification code.',
        'uz': 'Tasdiqlash kodini olish uchun telefon raqamingizni ulashing.',
        'ru': 'Поделитесь номером телефона, чтобы получить код подтверждения.'
    },
    'telegram.phone.invalid_format': {
        'en': '❌ Invalid phone number format.',
        'uz': '❌ Telefon raqami formati noto\'g\'ri.',
        'ru': '❌ Неверный формат номера телефона.'
    },
    'telegram.phone.otp_invalid': {
        'en': '❌ Invalid verification code.',
        'uz': '❌ Tasdiqlash kodi noto\'g\'ri.',
        'ru': '❌ Неверный код подтверждения.'
    },
    'telegram.phone.otp_success': {
        'en': '✅ Phone verified successfully!',
        'uz': '✅ Telefon muvaffaqiyatli tasdiqlandi!',
        'ru': '✅ Телефон успешно подтвержден!'
    },
    'telegram.phone.already_registered_link_prompt': {
        'en': '📱 This phone number is already registered to an account ({masked_name}).\n\nWould you like to link your Telegram to this existing account?\nThis will merge your accounts.',
        'uz': '📱 Bu telefon raqami allaqachon hisobga biriktirilgan ({masked_name}).\n\nTelegram akkauntingizni shu hisobga bog\'lamoqchimisiz?\nBu akkauntlaringizni birlashtiradi.',
        'ru': '📱 Этот номер телефона уже привязан к аккаунту ({masked_name}).\n\nХотите связать Telegram с этим аккаунтом?\nЭто объединит ваши аккаунты.'
    },
    'telegram.phone.link_yes_button': {
        'en': '✅ Yes, link accounts',
        'uz': '✅ Ha, akkauntlarni bog\'lash',
        'ru': '✅ Да, связать аккаунты'
    },
    'telegram.phone.link_no_button': {
        'en': '❌ No, use different phone',
        'uz': '❌ Yo\'q, boshqa raqam ishlataman',
        'ru': '❌ Нет, использовать другой номер'
    },
    'telegram.phone.already_registered_use_different': {
        'en': '❌ This phone number is already registered.\nPlease use a different phone number or contact support.',
        'uz': '❌ Bu telefon raqami allaqachon ro\'yxatdan o\'tgan.\nIltimos, boshqa telefon raqamidan foydalaning yoki yordamga murojaat qiling.',
        'ru': '❌ Этот номер телефона уже зарегистрирован.\nПожалуйста, используйте другой номер или обратитесь в поддержку.'
    },
    'telegram.phone.already_linked_other_account': {
        'en': '❌ This phone number already belongs to another account.\nPlease use a different phone number.',
        'uz': '❌ Bu telefon raqami boshqa akkauntga tegishli.\nIltimos, boshqa raqam kiriting.',  # NATIVE-READ
        'ru': '❌ Этот номер телефона уже принадлежит другому аккаунту.\nПожалуйста, укажите другой номер.',  # NATIVE-READ
    },
    'telegram.phone.verify_unavailable': {
        'en': '❌ Unable to verify phone. Please try again.',
        'uz': '❌ Telefonni tekshirib bo\'lmadi. Iltimos, qayta urinib ko\'ring.',
        'ru': '❌ Не удалось проверить номер телефона. Пожалуйста, попробуйте снова.'
    },
    'telegram.phone.verify_unavailable_now': {
        'en': '❌ Unable to verify phone right now. Please try again.',
        'uz': '❌ Hozircha telefonni tekshirib bo\'lmadi. Iltimos, qayta urinib ko\'ring.',
        'ru': '❌ Сейчас не удалось проверить номер телефона. Пожалуйста, попробуйте снова.'
    },
    'telegram.phone.verification_code_sent_to_phone_prompt': {
        'en': '📱 A verification code has been sent to {phone_masked}.\n\nPlease enter the 6-digit code:',
        'uz': '📱 Tasdiqlash kodi {phone_masked} raqamiga yuborildi.\n\nIltimos, 6 xonali kodni kiriting:',
        'ru': '📱 Код подтверждения отправлен на {phone_masked}.\n\nПожалуйста, введите 6-значный код:'
    },
    # /auth/send-otp's 429 RESEND_COOLDOWN in the customer bot: a number gets a new code only once its last one
    # expires (owner 2026-11-14), so the code already sent is the one to type.
    'telegram.phone.code_still_valid_prompt': {
        'en': (
            '📱 The code we sent to {phone_masked} still works.\n\n'
            'Please enter its 6 digits — a new code can be sent once it expires.'
        ),
        'uz': (
            '📱 {phone_masked} raqamiga yuborgan kodimiz hali amal qiladi.\n\n'
            'Iltimos, 6 xonali kodni kiriting — muddati tugagach, yangi kod yuborish mumkin.'
        ),
        'ru': (
            '📱 Код, который мы отправили на {phone_masked}, ещё действует.\n\n'
            'Пожалуйста, введите его 6 цифр — новый код можно получить, когда истечёт его срок.'
        ),
    },
    'telegram.phone.session_expired_share_again': {
        'en': '❌ Session expired. Please share your phone number again.',
        'uz': '❌ Sessiya muddati tugadi. Iltimos, telefon raqamingizni qayta ulashing.',
        'ru': '❌ Сессия истекла. Пожалуйста, снова поделитесь номером телефона.'
    },
    'telegram.phone.session_expired_start_again': {
        'en': '❌ Session expired. Please start again with /start',
        'uz': '❌ Sessiya muddati tugadi. Iltimos, /start bilan qayta boshlang.',
        'ru': '❌ Сессия истекла. Пожалуйста, начните заново с /start.'
    },
    'telegram.phone.too_many_verification_attempts': {
        'en': '⏳ Too many verification attempts. Please wait a few minutes and try again.',
        'uz': '⏳ Tasdiqlash urinishlari juda ko\'p. Iltimos, bir necha daqiqa kutib qayta urinib ko\'ring.',
        'ru': '⏳ Слишком много попыток подтверждения. Подождите несколько минут и попробуйте снова.'
    },
    'telegram.phone.verification_code_send_failed_default': {
        'en': 'Failed to send verification code',
        'uz': 'Tasdiqlash kodini yuborib bo\'lmadi',
        'ru': 'Не удалось отправить код подтверждения'
    },
    'telegram.phone.verification_code_send_failed_retry_or_different': {
        'en': '❌ {error}\n\nPlease try again or use a different phone.',
        'uz': '❌ {error}\n\nIltimos, qayta urinib ko\'ring yoki boshqa raqamdan foydalaning.',
        'ru': '❌ {error}\n\nПожалуйста, попробуйте снова или используйте другой номер.'
    },
    'telegram.phone.verification_code_send_failed_generic': {
        'en': '❌ Failed to send verification code. Please try again.',
        'uz': '❌ Tasdiqlash kodini yuborib bo\'lmadi. Iltimos, qayta urinib ko\'ring.',
        'ru': '❌ Не удалось отправить код подтверждения. Пожалуйста, попробуйте снова.'
    },
    'telegram.phone.share_different_phone_prompt': {
        'en': '📱 Please share a different phone number:',
        'uz': '📱 Iltimos, boshqa telefon raqamini ulashing:',
        'ru': '📱 Пожалуйста, поделитесь другим номером телефона:'
    },
    'telegram.phone.share_phone_using_button': {
        'en': 'Share your phone number using the button below:',
        'uz': 'Quyidagi tugma orqali telefon raqamingizni ulashing:',
        'ru': 'Поделитесь номером телефона с помощью кнопки ниже:'
    },
    'telegram.phone.enter_valid_6_digit_code': {
        'en': '❌ Please enter a valid 6-digit code.',
        'uz': '❌ Iltimos, to\'g\'ri 6 xonali kodni kiriting.',
        'ru': '❌ Пожалуйста, введите корректный 6-значный код.'
    },
    'telegram.phone.invalid_verification_code_default': {
        'en': 'Invalid verification code',
        'uz': 'Tasdiqlash kodi noto\'g\'ri',
        'ru': 'Неверный код подтверждения'
    },
    'telegram.phone.verification_code_expired_start_again': {
        'en': '❌ Verification code expired. Please start again with /start',
        'uz': '❌ Tasdiqlash kodi muddati tugagan. Iltimos, /start bilan qayta boshlang.',
        'ru': '❌ Срок действия кода истек. Пожалуйста, начните заново с /start.'
    },
    'telegram.phone.verification_failed_with_error_retry': {
        'en': '❌ {error}\n\nPlease try again:',
        'uz': '❌ {error}\n\nIltimos, qayta urinib ko\'ring:',
        'ru': '❌ {error}\n\nПожалуйста, попробуйте снова:'
    },
    'telegram.phone.verification_failed_retry': {
        'en': '❌ Verification failed. Please try again:',
        'uz': '❌ Tasdiqlash muvaffaqiyatsiz. Iltimos, qayta urinib ko\'ring:',
        'ru': '❌ Проверка не удалась. Пожалуйста, попробуйте снова:'
    },
    'telegram.phone.verification_failed_with_error_skip': {
        'en': '❌ Verification failed: {error}\n\nPlease enter the correct code or /cancel to skip:',
        'uz': '❌ Tasdiqlash muvaffaqiyatsiz: {error}\n\nTo\'g\'ri kodni kiriting yoki o\'tkazib yuborish uchun /cancel ni bosing:',
        'ru': '❌ Проверка не удалась: {error}\n\nВведите правильный код или используйте /cancel для пропуска:'
    },
    'telegram.phone.verification_failed_skip': {
        'en': '❌ Verification failed. Please try again or /cancel to skip.',
        'uz': '❌ Tasdiqlash muvaffaqiyatsiz. Iltimos, qayta urinib ko\'ring yoki o\'tkazib yuborish uchun /cancel ni bosing.',
        'ru': '❌ Проверка не удалась. Пожалуйста, попробуйте снова или используйте /cancel для пропуска.'
    },
    'telegram.phone.accounts_linked_success': {
        'en': '✅ Accounts linked successfully!\n\nWelcome back, {name}! Your Telegram is now connected to your existing account.',
        'uz': '✅ Akkountlar muvaffaqiyatli bog\'landi!\n\nXush kelibsiz, {name}! Telegram hisobingiz endi mavjud akkauntingizga bog\'landi.',
        'ru': '✅ Аккаунты успешно связаны!\n\nС возвращением, {name}! Ваш Telegram теперь подключен к существующему аккаунту.'
    },
    'telegram.address.no_addresses': {
        'en': 'You have no saved addresses yet.',
        'uz': 'Sizda hali saqlangan manzillar yo\'q.',
        'ru': 'У вас пока нет сохраненных адресов.'
    },
    'telegram.address.list_header': {
        'en': '📍 Your Addresses ({count}):\n\n',
        'uz': '📍 Sizning manzillaringiz ({count}):\n\n',
        'ru': '📍 Ваши адреса ({count}):\n\n'
    },
    'telegram.address.title_fallback': {
        'en': 'Address {index}',
        'uz': 'Manzil {index}',
        'ru': 'Адрес {index}'
    },
    'telegram.address.no_address_placeholder': {
        'en': 'No address',
        'uz': 'Manzil ko\'rsatilmagan',
        'ru': 'Адрес не указан'
    },
    'telegram.address.location_received': {
        'en': '📍 Location received!',
        'uz': '📍 Joylashuv qabul qilindi!',
        'ru': '📍 Местоположение получено!'
    },
    'telegram.address.outside_delivery_area': {
        'en': '⚠️ This location is outside our delivery area (Tashkent). Please share a location within the service area.',
        'uz': '⚠️ Bu joylashuv yetkazib berish hududimizdan (Toshkent) tashqarida. Iltimos, xizmat ko\'rsatish hududidagi joylashuvni yuboring.',
        'ru': '⚠️ Это местоположение находится вне нашей зоны доставки (Ташкент). Пожалуйста, отправьте местоположение в пределах зоны обслуживания.'
    },
    # ─── Subscription builder: daily frequency + day of the month (single-frequency, 2026-10-24) ───
    'landing.custom_subscription.frequency.daily': {
        'en': 'Daily', 'uz': 'Har kuni', 'ru': 'Ежедневно'
    },
    'landing.custom_subscription.frequency.daily_desc': {
        'en': 'Delivered every day', 'uz': 'Har kuni yetkazib beriladi', 'ru': 'Доставляется каждый день'
    },
    'landing.custom_subscription.delivery_day_of_month': {
        'en': 'Day of the month', 'uz': 'Oyning kuni', 'ru': 'День месяца'
    },
    'landing.custom_subscription.select_day_of_month': {
        'en': 'Select a day of the month', 'uz': 'Oyning kunini tanlang', 'ru': 'Выберите день месяца'
    },
    # The slot list's placeholder (index.html, and the builder's island when slots are offered: a slot is then
    # required). It was a database-only row; seeded with the values it already had.
    'landing.custom_subscription.select_time_slot': {
        'en': 'Select a time slot', 'uz': "Vaqt oralig‘ini tanlang", 'ru': "Выберите время"
    },
    # ─── Public delivery-coverage page (/coverage) ───────────────────────
    'landing.nav.coverage': {
        'en': 'Coverage', 'uz': 'Hududlar', 'ru': 'Зона доставки'
    },
    'landing.nav.aqua_club': {
        'en': 'Aqua Club', 'uz': 'Aqua Club', 'ru': 'Aqua Club'
    },
    'landing.nav.aqua_club_badge': {
        'en': 'Rewards', 'uz': 'Bonus', 'ru': 'Бонусы'
    },
    'landing.footer.aqua_club': {
        'en': 'Aqua Club rewards', 'uz': 'Aqua Club dasturi', 'ru': 'Программа Aqua Club'
    },
    'landing.coverage.title': {
        'en': 'Where we deliver', 'uz': 'Biz qayerga yetkazib beramiz', 'ru': 'Куда мы доставляем'
    },
    'landing.coverage.checker_title': {
        'en': 'Check your address', 'uz': 'Manzilingizni tekshiring', 'ru': 'Проверьте свой адрес'
    },
    'landing.coverage.checker_hint': {
        'en': 'Type your address or drop a pin on the map to confirm we deliver to you.',
        'uz': "Yetkazib berishni tasdiqlash uchun manzilingizni kiriting yoki xaritada belgilang.",
        'ru': 'Введите адрес или поставьте метку на карте, чтобы подтвердить доставку.'
    },
    'landing.coverage.districts_label': {
        'en': 'Districts we cover', 'uz': 'Biz qamrab olgan tumanlar', 'ru': 'Районы, которые мы обслуживаем'
    },
    'landing.coverage.address_placeholder': {
        'en': "e.g. Amir Temur ko'chasi 12, Tashkent",
        'uz': "masalan, Amir Temur ko'chasi 12, Toshkent",
        'ru': 'напр. улица Амира Темура 12, Ташкент'
    },
    'landing.coverage.check_btn': {
        'en': 'Check', 'uz': 'Tekshirish', 'ru': 'Проверить'
    },
    'landing.coverage.use_location': {
        'en': 'Use my location', 'uz': 'Joylashuvimdan foydalanish', 'ru': 'Использовать моё местоположение'
    },
    'landing.coverage.result_ok': {
        'en': 'Good news — we deliver to this location.',
        'uz': 'Xush xabar — biz bu joyga yetkazib beramiz.',
        'ru': 'Хорошая новость — мы доставляем по этому адресу.'
    },
    'landing.coverage.result_no': {
        'en': "Sorry — that's outside our delivery area.",
        'uz': "Kechirasiz — bu bizning yetkazib berish hududimizdan tashqarida.",
        'ru': 'К сожалению, это вне нашей зоны доставки.'
    },
    'landing.coverage.home_title': {
        'en': 'Delivering across Tashkent', 'uz': "Toshkent bo‘ylab yetkazib beramiz", 'ru': 'Доставляем по Ташкенту'
    },
    'landing.coverage.home_text': {
        'en': 'All of Tashkent city plus neighbouring areas of the Tashkent Region.',
        'uz': "Butun Toshkent shahri va Toshkent viloyatining qo‘shni hududlari.",
        'ru': 'Весь город Ташкент и прилегающие районы Ташкентской области.'
    },
    'landing.coverage.home_cta': {
        'en': 'Check your address', 'uz': 'Manzilingizni tekshiring', 'ru': 'Проверьте свой адрес'
    },
    'telegram.address.detected_location_prefix': {
        'en': '📍 *Detected location:*\n{address}\n\n',
        'uz': '📍 *Aniqlangan joylashuv:*\n{address}\n\n',
        'ru': '📍 *Определенное местоположение:*\n{address}\n\n'
    },
    'telegram.address.location_based_fallback': {
        'en': 'Location-based address',
        'uz': 'Joylashuv asosidagi manzil',
        'ru': 'Адрес на основе местоположения'
    },
    'telegram.address.title_received': {
        'en': 'Address received. Please provide a title.',
        'uz': 'Manzil qabul qilindi. Iltimos, unga nom bering.',
        'ru': 'Адрес получен. Пожалуйста, укажите название.'
    },
    'telegram.address.added_successfully': {
        'en': '✅ Address "{title}" added successfully!',
        'uz': '✅ "{title}" manzili muvaffaqiyatli qo\'shildi!',
        'ru': '✅ Адрес "{title}" успешно добавлен!'
    },
    'telegram.address.add_failed': {
        'en': '❌ Failed to add address. Please try again.',
        'uz': '❌ Manzilni qo\'shib bo\'lmadi. Iltimos, qayta urinib ko\'ring.',
        'ru': '❌ Не удалось добавить адрес. Пожалуйста, попробуйте снова.'
    },
    'telegram.address.manual_entry_started': {
        'en': '✏️ Manual address entry',
        'uz': '✏️ Manzilni qo\'lda kiritish',
        'ru': '✏️ Ручной ввод адреса'
    },
    'telegram.address.enter_street_required': {
        'en': '📍 District: *{district_name}*\n\n🛤️ Please enter your street name (required):',
        'uz': '📍 Tuman: *{district_name}*\n\n🛤️ Iltimos, ko\'cha nomini kiriting (majburiy):',
        'ru': '📍 Район: *{district_name}*\n\n🛤️ Пожалуйста, введите название улицы (обязательно):'
    },
    'telegram.address.geocode_found_with_address': {
        'en': '📍 *Location Found*\n\nAddress: {address}\n\nIs this location correct?',
        'uz': '📍 *Joylashuv topildi*\n\nManzil: {address}\n\nBu joylashuv to\'g\'rimi?',
        'ru': '📍 *Местоположение найдено*\n\nАдрес: {address}\n\nЭто местоположение верное?'
    },
    'telegram.address.geocode_note_approximate_center': {
        'en': '\n\n⚠️ _Note: Exact location could not be determined. Using approximate district center._',
        'uz': '\n\n⚠️ _Eslatma: Aniq joylashuvni aniqlab bo\'lmadi. Taxminiy tuman markazi ishlatilmoqda._',
        'ru': '\n\n⚠️ _Примечание: Точное местоположение определить не удалось. Используется примерный центр района._'
    },
    'telegram.address.location_confirmed_toast': {
        'en': '✅ Location confirmed!',
        'uz': '✅ Joylashuv tasdiqlandi!',
        'ru': '✅ Местоположение подтверждено!'
    },
    'telegram.address.retry_location': {
        'en': '📍 Let\'s fix the location\n\nPlease share your exact location for accurate delivery,\nor click \'Re-enter Address\' to try again manually.',
        'uz': '📍 Joylashuvni to\'g\'rilaymiz\n\nAniq yetkazib berish uchun aniq joylashuvingizni ulashing,\nyoki qayta qo\'lda kiritish uchun \'Manzilni qayta kiriting\' tugmasini bosing.',
        'ru': '📍 Давайте уточним местоположение\n\nПоделитесь точным местоположением для точной доставки,\nили нажмите \'Ввести адрес заново\', чтобы попробовать вручную.'
    },
    'telegram.address.retry_location_toast': {
        'en': 'Let\'s fix the location!',
        'uz': 'Joylashuvni to\'g\'rilaymiz!',
        'ru': 'Давайте уточним местоположение!'
    },
    'telegram.address.default_title': {
        'en': 'My Address',
        'uz': 'Mening manzilim',
        'ru': 'Мой адрес'
    },
    'telegram.address.default_city': {
        'en': 'Tashkent',
        'uz': 'Toshkent',
        'ru': 'Ташкент'
    },
    'telegram.address.not_found': {
        'en': 'Address not found',
        'uz': 'Manzil topilmadi',
        'ru': 'Адрес не найден'
    },
    'telegram.address.untitled': {
        'en': 'Untitled',
        'uz': 'Nomsiz',
        'ru': 'Без названия'
    },
    'telegram.address.details_title': {
        'en': '📍 **{title}**\n\n',
        'uz': '📍 **{title}**\n\n',
        'ru': '📍 **{title}**\n\n'
    },
    'telegram.address.details_full_address': {
        'en': '**Full Address:** {address}\n',
        'uz': '**To\'liq manzil:** {address}\n',
        'ru': '**Полный адрес:** {address}\n'
    },
    'telegram.address.details_street': {
        'en': '**Street:** {street}\n',
        'uz': '**Ko\'cha:** {street}\n',
        'ru': '**Улица:** {street}\n'
    },
    'telegram.address.details_city': {
        'en': '**City:** {city}\n',
        'uz': '**Shahar:** {city}\n',
        'ru': '**Город:** {city}\n'
    },
    'telegram.address.details_default_badge': {
        'en': '\n🏠 **Default Address**\n',
        'uz': '\n🏠 **Asosiy manzil**\n',
        'ru': '\n🏠 **Адрес по умолчанию**\n'
    },
    'telegram.address.no_addresses_to_edit': {
        'en': 'No addresses to edit',
        'uz': 'Tahrirlash uchun manzillar yo\'q',
        'ru': 'Нет адресов для редактирования'
    },
    'telegram.address.select_edit_prompt': {
        'en': '✏️ **Select address to edit:**\n\nClick on the address you want to modify:',
        'uz': '✏️ **Tahrirlash uchun manzilni tanlang:**\n\nO\'zgartirmoqchi bo\'lgan manzilni bosing:',
        'ru': '✏️ **Выберите адрес для редактирования:**\n\nНажмите адрес, который хотите изменить:'
    },
    'telegram.address.no_addresses_to_delete': {
        'en': 'No addresses to delete',
        'uz': 'O\'chirish uchun manzillar yo\'q',
        'ru': 'Нет адресов для удаления'
    },
    'telegram.address.select_delete_prompt': {
        'en': '🗑️ **Select address to delete:**\n\n⚠️ **Warning:** This action cannot be undone!',
        'uz': '🗑️ **O\'chirish uchun manzilni tanlang:**\n\n⚠️ **Ogohlantirish:** Bu amalni ortga qaytarib bo\'lmaydi!',
        'ru': '🗑️ **Выберите адрес для удаления:**\n\n⚠️ **Внимание:** Это действие нельзя отменить!'
    },
    'telegram.address.set_default_success_toast': {
        'en': '✅ Address set as default!',
        'uz': '✅ Manzil asosiy qilib belgilandi!',
        'ru': '✅ Адрес установлен по умолчанию!'
    },
    'telegram.address.set_default_failed_toast': {
        'en': '❌ Failed to set as default: {error}',
        'uz': '❌ Asosiy qilib belgilab bo\'lmadi: {error}',
        'ru': '❌ Не удалось установить по умолчанию: {error}'
    },
    'telegram.address.edit_options_text': {
        'en': '✏️ **Edit Address Options:**\n\nChoose what you\'d like to edit about this address:\n\n💡 **Quick tip:** For major changes, you can delete this address and add a new one.',
        'uz': '✏️ **Manzilni tahrirlash variantlari:**\n\nUshbu manzilda nimani o\'zgartirmoqchi ekaningizni tanlang:\n\n💡 **Maslahat:** Katta o\'zgarishlar uchun manzilni o\'chirib, yangisini qo\'shishingiz mumkin.',
        'ru': '✏️ **Параметры редактирования адреса:**\n\nВыберите, что хотите изменить в этом адресе:\n\n💡 **Совет:** Для больших изменений удалите адрес и добавьте новый.'
    },
    'telegram.address.edit_title_button': {
        'en': '📝 Edit Title',
        'uz': '📝 Nomini tahrirlash',
        'ru': '📝 Изменить название'
    },
    'telegram.address.edit_location_button': {
        'en': '📍 Edit Location',
        'uz': '📍 Joylashuvni tahrirlash',
        'ru': '📍 Изменить местоположение'
    },
    'telegram.address.edit_details_button': {
        'en': '📋 Edit Details',
        'uz': '📋 Tafsilotlarni tahrirlash',
        'ru': '📋 Изменить детали'
    },
    'telegram.address.edit_instructions_button': {
        'en': '📞 Edit Instructions',
        'uz': '📞 Ko\'rsatmalarni tahrirlash',
        'ru': '📞 Изменить инструкции'
    },
    'telegram.address.delete_readd_button': {
        'en': '🗑️ Delete & Re-add',
        'uz': '🗑️ O\'chirib qayta qo\'shish',
        'ru': '🗑️ Удалить и добавить заново'
    },
    'telegram.address.delete_confirmation': {
        'en': '⚠️ Are you sure you want to delete **{title}**?\n\n{address}',
        'uz': '⚠️ **{title}** manzilini o\'chirmoqchimisiz?\n\n{address}',
        'ru': '⚠️ Вы уверены, что хотите удалить **{title}**?\n\n{address}'
    },
    'telegram.address.delete_confirm_yes': {
        'en': '✅ Yes, Delete',
        'uz': '✅ Ha, o\'chirish',
        'ru': '✅ Да, удалить'
    },
    'telegram.address.deleted_success_toast': {
        'en': '🗑️ Address deleted successfully!',
        'uz': '🗑️ Manzil muvaffaqiyatli o\'chirildi!',
        'ru': '🗑️ Адрес успешно удален!'
    },
    'telegram.address.delete_failed_toast': {
        'en': '❌ Failed to delete address: {error}',
        'uz': '❌ Manzilni o\'chirib bo\'lmadi: {error}',
        'ru': '❌ Не удалось удалить адрес: {error}'
    },
    'telegram.address.delete_failed_detail': {
        'en': '❌ **Error deleting address:**\n\n{error}\n\nPlease try again.',
        'uz': '❌ **Manzilni o\'chirishda xatolik:**\n\n{error}\n\nIltimos, qayta urinib ko\'ring.',
        'ru': '❌ **Ошибка удаления адреса:**\n\n{error}\n\nПожалуйста, попробуйте снова.'
    },
    'telegram.address.edit_title_prompt': {
        'en': '📝 **Edit Address Title**\n\n**Current title:** {current_title}\n\nPlease type the new title for this address:',
        'uz': '📝 **Manzil nomini tahrirlash**\n\n**Joriy nom:** {current_title}\n\nUshbu manzil uchun yangi nom kiriting:',
        'ru': '📝 **Изменение названия адреса**\n\n**Текущее название:** {current_title}\n\nВведите новое название для этого адреса:'
    },
    'telegram.address.location_edit_not_supported': {
        'en': '📍 Location editing: Please delete and re-add the address with the new location for now.',
        'uz': '📍 Joylashuvni tahrirlash: Hozircha manzilni o\'chirib, yangi joylashuv bilan qayta qo\'shing.',
        'ru': '📍 Редактирование местоположения: Пока удалите адрес и добавьте заново с новым местоположением.'
    },
    'telegram.address.details_edit_coming_soon': {
        'en': '📋 Address details editing will be available in the next update!',
        'uz': '📋 Manzil tafsilotlarini tahrirlash keyingi yangilanishda qo\'shiladi!',
        'ru': '📋 Редактирование деталей адреса появится в следующем обновлении!'
    },
    'telegram.address.none_value': {
        'en': 'None',
        'uz': 'Yo\'q',
        'ru': 'Нет'
    },
    'telegram.address.edit_instructions_prompt': {
        'en': '📞 **Edit Delivery Instructions**\n\n**Current instructions:** {current_instructions}\n\nPlease type the new delivery instructions for this address:',
        'uz': '📞 **Yetkazib berish ko\'rsatmalarini tahrirlash**\n\n**Joriy ko\'rsatmalar:** {current_instructions}\n\nUshbu manzil uchun yangi ko\'rsatmalarni kiriting:',
        'ru': '📞 **Изменение инструкций по доставке**\n\n**Текущие инструкции:** {current_instructions}\n\nВведите новые инструкции для этого адреса:'
    },
    'telegram.address.edit_session_expired': {
        'en': '❌ Address editing session expired. Please try again.',
        'uz': '❌ Manzilni tahrirlash sessiyasi tugadi. Iltimos, qayta urinib ko\'ring.',
        'ru': '❌ Сессия редактирования адреса истекла. Пожалуйста, попробуйте снова.'
    },
    'telegram.address.title_too_short': {
        'en': '❌ Title is too short. Please enter at least 2 characters.',
        'uz': '❌ Nom juda qisqa. Iltimos, kamida 2 ta belgi kiriting.',
        'ru': '❌ Название слишком короткое. Пожалуйста, введите не менее 2 символов.'
    },
    'telegram.address.title_too_long': {
        'en': '❌ Title is too long. Please keep it under 50 characters.',
        'uz': '❌ Nom juda uzun. Iltimos, 50 belgidan oshirmang.',
        'ru': '❌ Название слишком длинное. Пожалуйста, не более 50 символов.'
    },
    'telegram.address.title_updated_success': {
        'en': '✅ **Address title updated successfully!**\n\n**New title:** {title}',
        'uz': '✅ **Manzil nomi muvaffaqiyatli yangilandi!**\n\n**Yangi nom:** {title}',
        'ru': '✅ **Название адреса успешно обновлено!**\n\n**Новое название:** {title}'
    },
    'telegram.address.title_update_failed': {
        'en': '❌ **Failed to update address title:**\n\n{error}\n\nPlease try again.',
        'uz': '❌ **Manzil nomini yangilab bo\'lmadi:**\n\n{error}\n\nIltimos, qayta urinib ko\'ring.',
        'ru': '❌ **Не удалось обновить название адреса:**\n\n{error}\n\nПожалуйста, попробуйте снова.'
    },
    'telegram.address.title_update_error': {
        'en': '❌ An error occurred while updating the address title. Please try again.',
        'uz': '❌ Manzil nomini yangilashda xatolik yuz berdi. Iltimos, qayta urinib ko\'ring.',
        'ru': '❌ Произошла ошибка при обновлении названия адреса. Пожалуйста, попробуйте снова.'
    },
    'telegram.address.instructions_too_long': {
        'en': '❌ Instructions are too long. Please keep them under 200 characters.',
        'uz': '❌ Ko\'rsatmalar juda uzun. Iltimos, 200 belgidan oshirmang.',
        'ru': '❌ Инструкции слишком длинные. Пожалуйста, не более 200 символов.'
    },
    'telegram.address.instructions_updated_intro': {
        'en': '📞 **Delivery instructions updated successfully!**\n\n',
        'uz': '📞 **Yetkazib berish ko\'rsatmalari muvaffaqiyatli yangilandi!**\n\n',
        'ru': '📞 **Инструкции по доставке успешно обновлены!**\n\n'
    },
    'telegram.address.instructions_new_value': {
        'en': '**New instructions:** {value}',
        'uz': '**Yangi ko\'rsatmalar:** {value}',
        'ru': '**Новые инструкции:** {value}'
    },
    'telegram.address.instructions_cleared': {
        'en': '**Instructions:** None (cleared)',
        'uz': '**Ko\'rsatmalar:** Yo\'q (tozalandi)',
        'ru': '**Инструкции:** Нет (очищено)'
    },
    'telegram.address.instructions_update_failed': {
        'en': '❌ **Failed to update delivery instructions:**\n\n{error}\n\nPlease try again.',
        'uz': '❌ **Yetkazib berish ko\'rsatmalarini yangilab bo\'lmadi:**\n\n{error}\n\nIltimos, qayta urinib ko\'ring.',
        'ru': '❌ **Не удалось обновить инструкции по доставке:**\n\n{error}\n\nПожалуйста, попробуйте снова.'
    },
    'telegram.address.instructions_update_error': {
        'en': '❌ An error occurred while updating delivery instructions. Please try again.',
        'uz': '❌ Yetkazib berish ko\'rsatmalarini yangilashda xatolik yuz berdi. Iltimos, qayta urinib ko\'ring.',
        'ru': '❌ Произошла ошибка при обновлении инструкций по доставке. Пожалуйста, попробуйте снова.'
    },

    # ============================================================================
    # Telegram Profile Buttons (telegram.profile.*)
    # ============================================================================
    'telegram.profile.edit': {
        'en': '✏️ Edit Profile',
        'uz': '✏️ Profilni tahrirlash',
        'ru': '✏️ Редактировать профиль'
    },
    'telegram.profile.edit_field_name': {'en': '👤 Name', 'uz': '👤 Ism', 'ru': '👤 Имя'},
    'telegram.profile.edit_field_birthday': {'en': '🎂 Birthday', 'uz': "🎂 Tug'ilgan kun", 'ru': '🎂 День рождения'},
    'telegram.profile.edit_field_language': {'en': '🌐 Language', 'uz': '🌐 Til', 'ru': '🌐 Язык'},
    'telegram.profile.edit_field_phone': {'en': '📱 Phone', 'uz': '📱 Telefon', 'ru': '📱 Телефон'},
    'telegram.profile.edit_menu_title': {'en': 'What would you like to edit?', 'uz': "Qaysi ma'lumotni o'zgartirmoqchisiz?", 'ru': 'Что вы хотите изменить?'},
    'telegram.profile.name_prompt': {'en': 'Enter your new first and last name:', 'uz': 'Yangi ism va familiyangizni kiriting:', 'ru': 'Введите новое имя и фамилию:'},
    'telegram.profile.name_updated': {'en': '✅ Name updated', 'uz': '✅ Ism yangilandi', 'ru': '✅ Имя обновлено'},
    'telegram.profile_birthday': {'en': '🎂 Birthday', 'uz': "🎂 Tug'ilgan kun", 'ru': '🎂 День рождения'},
    'telegram.profile.birthday_prompt': {
        'en': "Enter your birthday in DD-MM-YYYY format\n\nExample: 17-05-1990",
        'uz': "Tug'ilgan kuningizni DD-MM-YYYY formatida kiriting\n\nMasalan: 17-05-1990",
        'ru': "Введите дату рождения в формате DD-MM-YYYY\n\nПример: 17-05-1990",
    },
    'telegram.profile.birthday_invalid_format': {
        'en': "Invalid format. Please enter your birthday as DD-MM-YYYY\n\nExample: 17-05-1990",
        'uz': "Noto'g'ri format. Tug'ilgan kuningizni DD-MM-YYYY formatida kiriting\n\nMasalan: 17-05-1990",
        'ru': "Неверный формат. Введите дату рождения в формате DD-MM-YYYY\n\nПример: 17-05-1990",
    },
    'telegram.profile.birthday_updated': {'en': '✅ Birthday updated', 'uz': "✅ Tug'ilgan kun yangilandi", 'ru': '✅ День рождения обновлён'},
    'telegram.profile.birthday_update_failed': {'en': '❌ Could not update birthday', 'uz': "❌ Tug'ilgan kunni yangilab bo'lmadi", 'ru': '❌ Не удалось обновить день рождения'},
    'telegram.profile.addresses': {
        'en': '📍 Addresses',
        'uz': '📍 Manzillar',
        'ru': '📍 Адреса'
    },
    'telegram.profile.phone_verification': {
        'en': '📱 Phone Verification',
        'uz': '📱 Telefonni tasdiqlash',
        'ru': '📱 Подтверждение телефона'
    },
    'telegram.profile.notifications': {
        'en': '🔔 Notifications',
        'uz': '🔔 Bildirishnomalar',
        'ru': '🔔 Уведомления'
    },
    'telegram.notifications.title': {
        'en': '🔔 Notification Settings',
        'uz': '🔔 Bildirishnoma sozlamalari',
        'ru': '🔔 Настройки уведомлений'
    },
    'telegram.notifications.delivery_status_updates_label': {
        'en': 'Telegram delivery status updates',
        'uz': 'Telegram orqali yetkazib berish holati yangilanishlari',
        'ru': 'Обновления статуса доставки в Telegram'
    },
    'telegram.notifications.delivery_status_updates_description': {
        'en': 'Receive Telegram notifications for "in transit" and "arrived" statuses.',
        'uz': '"Yo\'lda" va "yetib bordi" holatlari uchun Telegram bildirishnomalarini qabul qilish.',
        'ru': 'Получать Telegram-уведомления для статусов «в пути» и «прибыл».'
    },
    'telegram.notifications.current_status_enabled': {
        'en': 'Status: ✅ Enabled',
        'uz': 'Holat: ✅ Yoqilgan',
        'ru': 'Статус: ✅ Включено'
    },
    'telegram.notifications.current_status_disabled': {
        'en': 'Status: ❌ Disabled',
        'uz': 'Holat: ❌ O\'chirilgan',
        'ru': 'Статус: ❌ Отключено'
    },
    'telegram.notifications.toggle_disable_button': {
        'en': 'Turn Off',
        'uz': 'O\'chirish',
        'ru': 'Выключить'
    },
    'telegram.notifications.toggle_enable_button': {
        'en': 'Turn On',
        'uz': 'Yoqish',
        'ru': 'Включить'
    },
    'telegram.notifications.update_success': {
        'en': 'Notification setting updated',
        'uz': 'Bildirishnoma sozlamasi yangilandi',
        'ru': 'Настройка уведомлений обновлена'
    },
    'telegram.notifications.update_failed': {
        'en': 'Failed to update notification setting',
        'uz': 'Bildirishnoma sozlamasini yangilab bo\'lmadi',
        'ru': 'Не удалось обновить настройку уведомлений'
    },
    'telegram.profile.payment_methods': {
        'en': '💳 Payment Methods',
        'uz': '💳 To\'lov usullari',
        'ru': '💳 Способы оплаты'
    },
    'telegram.profile.my_bottles': {
        'en': '📦 My Bottles',
        'uz': '📦 Mening idishlarim',
        'ru': '📦 Моя тара'
    },
    'telegram.bottles.title': {
        'en': 'My Bottle Balance',
        'uz': 'Mening idish balansim',
        'ru': 'Мой баланс тары'
    },
    # Empty state of the /bottles screen. Since bottle balances were re-keyed
    # onto the PLACE, `_build_balance_lines` renders one row per distinct place
    # and this string is reached ONLY when there are no rows at all — i.e. the
    # cluster has no saved delivery addresses. It no longer means "zero
    # bottles": a saved address with zero empties still gets a row.
    'telegram.bottles.no_balance': {
        'en': 'No delivery addresses saved yet — add one and your bottle balance will appear here.',
        'uz': "Hozircha saqlangan yetkazib berish manzili yo'q — manzil qo'shsangiz, idish balansingiz shu yerda ko'rinadi.",
        'ru': 'Сохранённых адресов доставки пока нет — добавьте адрес, и баланс тары появится здесь.'
    },
    'telegram.bottles.load_error': {
        'en': 'Could not load bottle balance. Please try again.',
        'uz': 'Idish balansini yuklab bo\'lmadi. Qayta urinib ko\'ring.',
        'ru': 'Не удалось загрузить баланс тары. Попробуйте снова.'
    },
    'telegram.profile.share_phone': {
        'en': '📱 Share Phone Number',
        'uz': '📱 Telefon raqamini ulashish',
        'ru': '📱 Поделиться номером'
    },
    'telegram.menu.products': {
        'en': '💧 Order Water',
        'uz': '💧 Suv buyurtma berish',
        'ru': '💧 Заказать воду'
    },
    'telegram.menu.orders': {
        'en': '📦 My Orders',
        'uz': '📦 Buyurtmalarim',
        'ru': '📦 Мои заказы'
    },
    'telegram.cart_title': {
        'en': '🛒 My Cart',
        'uz': '🛒 Savatim',
        'ru': '🛒 Моя корзина'
    },
    'telegram.menu.subscriptions': {
        'en': '🔄 Auto-Delivery',
        'uz': '🔄 Avto-yetkazib berish',
        'ru': '🔄 Автодоставка'
    },
    'telegram.menu.loyalty': {
        'en': '🎁 Aqua Club',
        'uz': '🎁 Aqua Club',
        'ru': '🎁 Aqua Club'
    },
    'telegram.menu.profile': {
        'en': '👤 My Profile',
        'uz': '👤 Profilim',
        'ru': '👤 Мой профиль'
    },
    'telegram.menu.support': {
        'en': '🆘 Get Help',
        'uz': '🆘 Yordam',
        'ru': '🆘 Помощь'
    },
    'telegram.menu.language': {
        'en': '🌐 Language',
        'uz': '🌐 Til',
        'ru': '🌐 Язык'
    },
    'telegram.product.add_to_cart': {
        'en': '➕ Add to Cart',
        'uz': '➕ Savatga qo\'shish',
        'ru': '➕ Добавить в корзину'
    },
    'telegram.cart.checkout': {
        'en': '✅ Checkout',
        'uz': '✅ Buyurtma berish',
        'ru': '✅ Оформить заказ'
    },
    'telegram.cart.add_more': {
        'en': 'Add more items to reach minimum order amount',
        'uz': 'Minimal buyurtma summasiga yetish uchun yana mahsulot qo\'shing',
        'ru': 'Добавьте товары, чтобы достичь минимальной суммы заказа'
    },
    # Cart edit-mode controls (Deliverable B — full cart editing)
    'telegram.cart.remove': {
        'en': '🗑 Remove',
        'uz': '🗑 O\'chirish',
        'ru': '🗑 Удалить'
    },
    'telegram.cart.add_product': {
        'en': '➕ Add product',
        'uz': '➕ Mahsulot qo\'shish',
        'ru': '➕ Добавить товар'
    },
    'telegram.cart.back_to_cart': {
        'en': '🛒 Back to cart',
        'uz': '🛒 Savatchaga qaytish',
        'ru': '🛒 Назад в корзину'
    },
    'telegram.cart.done': {
        'en': '✅ Done',
        'uz': '✅ Tayyor',
        'ru': '✅ Готово'
    },
    'telegram.back_to_order': {
        'en': 'Back to Order',
        'uz': 'Buyurtmaga qaytish',
        'ru': 'Назад к заказу'
    },
    'telegram.address.reenter_manually_button': {
        'en': '✏️ Re-enter Address',
        'uz': '✏️ Manzilni qayta kiritish',
        'ru': '✏️ Ввести адрес заново'
    },
    'telegram.subscription.select_day_of_week': {
        'en': 'On which day of the week should we deliver?',
        'uz': 'Qaysi hafta kuni yetkazib beramiz?',
        'ru': 'В какой день недели доставлять?'
    },
    'telegram.subscription.select_day_of_month': {
        'en': 'On which day of the month should we deliver? Months with fewer days use their last day.',
        'uz': 'Oyning qaysi kuni yetkazib beramiz? Kunlari kam oylarda oxirgi kun olinadi.',
        'ru': 'В какой день месяца доставлять? В коротких месяцах это будет последний день.'
    },
    'telegram.subscription.select_time_slot': {
        'en': 'Choose a delivery time.',
        'uz': 'Yetkazib berish vaqtini tanlang.',
        'ru': 'Выберите время доставки.'
    },
    'telegram.subscription.any_time': {
        'en': 'Any time',
        'uz': 'Istalgan vaqtda',  # NATIVE-READ
        'ru': 'В любое время'  # NATIVE-READ
    },
    'telegram.subscription.delivery_day': {
        'en': 'Delivery day',
        'uz': 'Yetkazib berish kuni',
        'ru': 'День доставки'
    },
    'telegram.subscription.delivery_time': {
        'en': 'Delivery time',
        'uz': 'Yetkazib berish vaqti',
        'ru': 'Время доставки'
    },
    'telegram.subscription.weekday_0': {
        'en': 'Monday',
        'uz': 'Dushanba',
        'ru': 'Понедельник'
    },
    'telegram.subscription.weekday_1': {
        'en': 'Tuesday',
        'uz': 'Seshanba',
        'ru': 'Вторник'
    },
    'telegram.subscription.weekday_2': {
        'en': 'Wednesday',
        'uz': 'Chorshanba',
        'ru': 'Среда'
    },
    'telegram.subscription.weekday_3': {
        'en': 'Thursday',
        'uz': 'Payshanba',
        'ru': 'Четверг'
    },
    'telegram.subscription.weekday_4': {
        'en': 'Friday',
        'uz': 'Juma',
        'ru': 'Пятница'
    },
    'telegram.subscription.weekday_5': {
        'en': 'Saturday',
        'uz': 'Shanba',
        'ru': 'Суббота'
    },
    'telegram.subscription.weekday_6': {
        'en': 'Sunday',
        'uz': 'Yakshanba',
        'ru': 'Воскресенье'
    },
    'telegram.subscription.status_active': {
        'en': 'Active',
        'uz': 'Faol',
        'ru': 'Активна'
    },
    'telegram.subscription.status_paused': {
        'en': 'Paused',
        'uz': 'To\'xtatilgan',
        'ru': 'Приостановлена'
    },
    'telegram.subscription.status_cancelled': {
        'en': 'Cancelled',
        'uz': 'Bekor qilingan',
        'ru': 'Отменена'
    },
    'telegram.subscription.status_expired': {
        'en': 'Expired',
        'uz': 'Muddati tugagan',
        'ru': 'Истекла'
    },
    'telegram.subscription.status_trial': {
        'en': 'Trial',
        'uz': 'Sinov',
        'ru': 'Пробная'
    },
    'telegram.subscription.frequency_daily': {
        'en': 'Daily',
        'uz': 'Har kuni',
        'ru': 'Ежедневно'
    },
    'telegram.subscription.frequency_weekly': {
        'en': 'Weekly',
        'uz': 'Haftalik',
        'ru': 'Еженедельно'
    },
    'telegram.subscription.frequency_biweekly': {
        'en': 'Every 2 Weeks',
        'uz': 'Har 2 haftada',
        'ru': 'Каждые 2 недели'
    },
    'telegram.subscription.frequency_monthly': {
        'en': 'Monthly',
        'uz': 'Oylik',
        'ru': 'Ежемесячно'
    },
    'telegram.admin.orders': {
        'en': '📊 Orders',
        'uz': '📊 Buyurtmalar',
        'ru': '📊 Заказы'
    },
    'telegram.admin.analytics': {
        'en': '📈 Analytics',
        'uz': '📈 Analitika',
        'ru': '📈 Аналитика'
    },
    'telegram.admin.users': {
        'en': '👥 Users',
        'uz': '👥 Foydalanuvchilar',
        'ru': '👥 Пользователи'
    },
    'telegram.admin.products': {
        'en': '🧴 Products',
        'uz': '🧴 Mahsulotlar',
        'ru': '🧴 Товары'
    },

    # ============================================================================
    # Telegram Address Buttons (telegram.address.*)
    # ============================================================================
    'telegram.address.add_new': {
        'en': '➕ Add New Address',
        'uz': '➕ Yangi manzil qo\'shish',
        'ru': '➕ Добавить новый адрес'
    },
    'telegram.address.edit': {
        'en': '✏️ Edit Address',
        'uz': '✏️ Manzilni tahrirlash',
        'ru': '✏️ Редактировать адрес'
    },
    'telegram.address.delete': {
        'en': '🗑️ Delete Address',
        'uz': '🗑️ Manzilni o\'chirish',
        'ru': '🗑️ Удалить адрес'
    },
    'telegram.address.add_first': {
        'en': '➕ Add Your First Address',
        'uz': '➕ Birinchi manzilingizni qo\'shing',
        'ru': '➕ Добавьте первый адрес'
    },
    'telegram.address.set_default': {
        'en': '⭐ Set as Default',
        'uz': '⭐ Asosiy qilib belgilash',
        'ru': '⭐ Сделать основным'
    },

    # ============================================================================
    # Telegram Quick Order (telegram.quick_order.*)
    # ============================================================================
    'telegram.quick_order.repeat_last': {
        'en': '🔁 Repeat last: {qty}× {product}',
        'uz': '🔁 Oxirgisini takrorlash: {qty}× {product}',
        'ru': '🔁 Повторить последний: {qty}× {product}'
    },
    'telegram.quick_order.repeat_last_multi': {
        'en': '🔁 Repeat last order ({n} items)',
        'uz': '🔁 Oxirgi buyurtmani takrorlash ({n} ta mahsulot)',
        'ru': '🔁 Повторить последний заказ ({n} товаров)'
    },
    'telegram.quick_order.usual': {
        'en': '⭐ Your usual: {qty}× {product}',
        'uz': '⭐ Odatdagisi: {qty}× {product}',
        'ru': '⭐ Ваше обычное: {qty}× {product}'
    },
    'telegram.quick_order.no_history': {
        'en': 'No previous orders found to repeat.',
        'uz': 'Takrorlash uchun avvalgi buyurtmalar topilmadi.',
        'ru': 'Нет предыдущих заказов для повтора.'
    },
    'telegram.quick_order.unavailable': {
        'en': 'This product is no longer available. Please pick from the products list.',
        'uz': 'Bu mahsulot endi mavjud emas. Iltimos, mahsulotlar ro\'yxatidan tanlang.',
        'ru': 'Этот товар больше недоступен. Пожалуйста, выберите из списка товаров.'
    },
    'telegram.orders.open_order_notice': {
        'uz': '📦 Sizda faol buyurtma bor: {order_number} — {status}.',
        'ru': '📦 У вас уже есть активный заказ: {order_number} — {status}.',
        'en': '📦 You already have an order in progress: {order_number} — {status}.'
    },

    # ============================================================================
    # Telegram Checkout (telegram.checkout.*)
    # ============================================================================
    'telegram.checkout.delivering_to': {
        'en': '📍 Deliver to this address?',
        'uz': '📍 Shu manzilga yetkazib beraylikmi?',
        'ru': '📍 Доставить по этому адресу?'
    },
    'telegram.checkout.deliver_here': {
        'en': '✅ Yes, deliver here',
        'uz': '✅ Ha, shu manzilga',
        'ru': '✅ Да, по этому адресу'
    },
    'telegram.checkout.change_address': {
        'en': '🔁 Change address',
        'uz': '🔁 Manzilni o\'zgartirish',
        'ru': '🔁 Изменить адрес'
    },

    # ============================================================================
    # Telegram Payment Method Buttons (telegram.payment_*)
    # ============================================================================
    'telegram.payment_card': {
        'en': '💳 Card',
        'uz': '💳 Karta',
        'ru': '💳 Карта'
    },
    'telegram.payment_cash': {
        'en': '💰 Cash on Delivery',
        'uz': '💰 Naqd pul',
        'ru': '💰 Наличными'
    },
    'telegram.payment_business_account': {
        'en': '🏦 Bank Transfer',
        'uz': "🏦 Bank o'tkazmasi",
        'ru': '🏦 Банковский перевод'
    },
    'telegram.payment_payme': {
        'en': '📱 Payme',
        'uz': '📱 Payme',
        'ru': '📱 Payme'
    },
    # ============================================================================
    # Telegram Runtime Keys Added From Bot Scan
    # ============================================================================
    'telegram.back_to_menu': {
        'en': 'Back to menu',
        'uz': 'Menyuga qaytish',
        'ru': 'Назад в меню'
    },
    'telegram.cart_empty': {
        'en': 'Your cart is empty. Add some water to get started!',
        'uz': 'Savatingiz bo\'sh. Boshlash uchun suv qo\'shing!',
        'ru': 'Ваша корзина пуста. Добавьте воду, чтобы начать!'
    },
    'telegram.cart_min_order_warning': {
        'en': 'Minimum order is {min_amount} so\'m. Add {remaining} so\'m more to check out.',
        'uz': 'Eng kam buyurtma {min_amount} so\'m. Buyurtma berish uchun yana {remaining} so\'m qo\'shing.',  # NATIVE-READ
        'ru': 'Минимальный заказ — {min_amount} сум. Добавьте ещё {remaining} сум для оформления.'  # NATIVE-READ
    },
    'telegram.cart_min_qty_warning': {
        'en': '{product_name}: minimum order quantity is {min_qty}, add {remaining} more',
        'uz': '{product_name}: minimal buyurtma soni {min_qty}, yana {remaining} ta qo\'shing',
        'ru': '{product_name}: минимальное количество заказа {min_qty}, добавьте ещё {remaining}'
    },
    'telegram.cart_ready_checkout': {
        'en': 'Your cart is ready for checkout!',
        'uz': 'Savatingiz buyurtma berishga tayyor!',
        'ru': 'Корзина готова к оформлению!'
    },
    # The quantity screen's price line: the price of ONE item, so it is never read as the total
    # shown under the quantity (owner 2026-10-22).
    'telegram.products.unit_price_label': {
        'en': 'Price: {price} so\'m each',
        'uz': 'Narxi: {price} so\'m (1 dona)',  # NATIVE-READ
        'ru': 'Цена: {price} сум за 1 шт.'  # NATIVE-READ
    },
    'telegram.products.min_order_quantity_label': {
        'en': 'Minimum order: {min_qty}',
        'uz': 'Minimal buyurtma: {min_qty}',
        'ru': 'Минимальный заказ: {min_qty}'
    },
    # Spec 2026-10-09 §4.4: a contract customer browses at the catalogue (D5); the contract price
    # applies once a payment method is chosen at checkout. Never mentions calling.
    'telegram.products.contract_price_at_checkout': {
        'en': '🤝 Your contract price applies at checkout',
        'uz': "🤝 Shartnoma narxingiz buyurtmani rasmiylashtirishda qo'llanadi",
        'ru': '🤝 Цена по договору применяется при оформлении заказа'
    },
    # A quantity TYPED at the cart quantity screen
    # (telegram_bot/handlers/products.py::handle_typed_quantity). The hint is
    # shown on the screen itself; the three refusals answer a number the
    # product's bounds (`_purchase_bounds`) cannot accept — nothing is written.
    'telegram.products.type_quantity_hint': {
        'en': '✏️ Or just type the quantity you need',
        'uz': '✏️ Yoki kerakli miqdorni yozing',
        'ru': '✏️ Или просто напишите нужное количество'
    },
    'telegram.products.typed_quantity_below_min': {
        'en': 'The minimum order for this product is {min_qty}. Please type {min_qty} or more.',
        'uz': "Bu mahsulot uchun eng kam buyurtma — {min_qty} ta. {min_qty} yoki undan ko'p son yozing.",
        'ru': 'Минимальный заказ этого товара — {min_qty} шт. Напишите {min_qty} или больше.'
    },
    'telegram.products.typed_quantity_above_max': {
        'en': 'You can order at most {max_qty} of this product right now. Please type a smaller number.',
        'uz': "Hozir bu mahsulotdan ko'pi bilan {max_qty} ta buyurtma qilish mumkin. Kichikroq son yozing.",
        'ru': 'Сейчас можно заказать не больше {max_qty} шт. этого товара. Напишите число поменьше.'
    },
    'telegram.products.typed_quantity_not_whole': {
        'en': 'Please type a whole number from {min_qty} to {max_qty}.',
        'uz': 'Iltimos, {min_qty} dan {max_qty} gacha butun son yozing.',
        'ru': 'Пожалуйста, напишите целое число от {min_qty} до {max_qty}.'
    },
    'telegram.cart_total': {
        'en': 'Cart total',
        'uz': 'Savat jami',
        'ru': 'Итого по корзине'
    },
    'telegram.confirm': {
        'en': 'Confirm',
        'uz': 'Tasdiqlash',
        'ru': 'Подтвердить'
    },
    'telegram.continue': {
        'en': 'Continue',
        'uz': 'Davom etish',
        'ru': 'Продолжить'
    },
    'telegram.currency.uzs': {
        'en': 'so\'m',
        'uz': 'so\'m',
        'ru': 'сум'
    },
    'telegram.delivery_address': {
        'en': 'Delivery address',
        'uz': 'Yetkazib berish manzili',
        'ru': 'Адрес доставки'
    },
    'telegram.error.auth_failed': {
        'en': '⚠️ Your session has expired. Please log in again to continue.',
        'uz': '⚠️ Sessiyangiz muddati tugadi. Davom etish uchun qaytadan tizimga kiring.',
        'ru': '⚠️ Сессия истекла. Пожалуйста, войдите снова, чтобы продолжить.'
    },
    'telegram.error.generic': {
        'en': '⚠️ Something went wrong. Please try again in a moment.',
        'uz': '⚠️ Nimadir xato ketdi. Iltimos, birozdan so\'ng qayta urinib ko\'ring.',
        'ru': '⚠️ Что-то пошло не так. Пожалуйста, повторите попытку чуть позже.'
    },
    'telegram.error.invalid_input': {
        'en': '⚠️ Sorry, I didn\'t understand that. Please try again or use the menu.',
        'uz': '⚠️ Kechirasiz, buni tushunmadim. Qaytadan urinib ko\'ring yoki menyudan foydalaning.',
        'ru': '⚠️ Извините, не удалось распознать запрос. Попробуйте ещё раз или воспользуйтесь меню.'
    },
    'telegram.error.product_error': {
        'en': '⚠️ We couldn\'t load the products right now. Please try again in a moment.',
        'uz': '⚠️ Mahsulotlarni hozir yuklab bo\'lmadi. Iltimos, birozdan so\'ng qayta urinib ko\'ring.',
        'ru': '⚠️ Не удалось загрузить товары прямо сейчас. Пожалуйста, повторите попытку чуть позже.'
    },
    'telegram.error_occurred': {
        'en': '⚠️ Something went wrong. Please try again in a moment.',
        'uz': '⚠️ Nimadir xato ketdi. Iltimos, birozdan so\'ng qayta urinib ko\'ring.',
        'ru': '⚠️ Что-то пошло не так. Пожалуйста, повторите попытку чуть позже.'
    },
    'telegram.language.already_selected': {
        'en': 'You\'re already using this language.',
        'uz': 'Siz allaqachon shu tildan foydalanyapsiz.',
        'ru': 'Вы уже используете этот язык.'
    },
    'telegram.language.changed_success': {
        'en': 'Language changed',
        'uz': 'Til o\'zgartirildi',
        'ru': 'Язык изменён'
    },
    'telegram.language.confirmation_message': {
        'en': 'All menus and messages will now appear in your new language. Enjoy Aqua Element!',
        'uz': 'Barcha menyular va xabarlar endi yangi tilingizda ko\'rsatiladi. Aqua Element xizmatidan zavqlaning!',
        'ru': 'Теперь все меню и сообщения будут на новом языке. Приятного пользования Aqua Element!'
    },
    'telegram.language.confirmation_title': {
        'en': 'Language updated',
        'uz': 'Til yangilandi',
        'ru': 'Язык обновлён'
    },
    'telegram.language.current': {
        'en': 'Current language',
        'uz': 'Joriy til',
        'ru': 'Текущий язык'
    },
    'telegram.language.error_changing': {
        'en': 'Couldn\'t change the language. Please try again.',
        'uz': 'Tilni o\'zgartirib bo\'lmadi. Iltimos, qaytadan urinib ko\'ring.',
        'ru': 'Не удалось изменить язык. Пожалуйста, попробуйте ещё раз.'
    },
    'telegram.language.invalid_selection': {
        'en': 'This language isn\'t available. Please choose another.',
        'uz': 'Bu til mavjud emas. Iltimos, boshqasini tanlang.',
        'ru': 'Этот язык недоступен. Пожалуйста, выберите другой.'
    },
    # `{language_name}` is HISTORY, not a live constraint. `Translation.get`
    # used to bind its second parameter BY KEYWORD (`def get(self, key,
    # language=None, *args, **kwargs)`), so `i18n.get(key, code,
    # language=name)` raised "got multiple values for argument 'language'" and
    # a `{language}` placeholder was unfillable through the only door allowed
    # to fill it. That is why this row was respelled.
    #
    # `key` and `language` are POSITIONAL-ONLY now on both bots (`def get(self,
    # key, language=None, /, *args, **kwargs)` — telegram_bot/i18n.py,
    # staff_bot/i18n.py), so `get()` binds NO name by keyword: every keyword a
    # caller passes lands in `**kwargs` as an interpolation value, and no
    # parameter name is reserved against the copy any more. `{language}` would
    # fill today.
    #
    # The respelling stays regardless, because reverting it is a DB migration
    # dressed as a rename: telegram_bot/handlers/language.py passes
    # `language_name=`, and any deployment whose row was seeded before the
    # rename would render the humanised key ("Now using") until it was
    # reseeded — the exact failure the rename was made to end. Guarded by
    # tests/telegram_bot/test_translation_placeholders_are_fillable.py (the
    # reserved-name set is empty BECAUSE the signature binds nothing) and
    # tests/telegram_bot/test_language_confirmation_names_the_language.py (this
    # row really does render the language's name).
    'telegram.language.now_using': {
        'en': 'You\'re now using {language_name}',
        'uz': 'Endi {language_name} tilidan foydalanyapsiz',
        'ru': 'Теперь вы используете язык {language_name}'
    },
    'telegram.language.select_prompt': {
        'en': 'Choose your language:',
        'uz': 'Tilingizni tanlang:',
        'ru': 'Выберите язык:'
    },
    'telegram.loyalty.and_more': {
        'en': '...and {count} more',
        'uz': '...va yana {count} ta',
        'ru': '...и ещё {count}'
    },
    'telegram.loyalty.available_rewards': {
        'en': 'Available rewards',
        'uz': 'Mavjud mukofotlar',
        'ru': 'Доступные награды'
    },
    'telegram.loyalty.current_balance': {
        'en': 'Current balance',
        'uz': 'Joriy balans',
        'ru': 'Текущий баланс'
    },
    'telegram.loyalty.lifetime_earned': {
        'en': 'Total earned',
        'uz': 'Jami yig\'ilgan',
        'ru': 'Всего заработано'
    },
    # The loyalty screen's "<period>: N AquaCoins" label: the tier window the backend publishes as
    # `qualifying_window` on GET /api/v1/loyalty/points (`tier_window_period`: 12 months for 365 days, else days).
    # The tier-downgrade message renders the same rows for its "{tier_window_label}" line
    # (NotificationService._loyalty_tier_window_label), so both say the same words.
    # CLDR plural forms picked by shared.i18n_rendering.plural_key (ru one/few/many, en and uz one/other); all four
    # are seeded in every language.
    'telegram.loyalty.qualifying_window.months.one': {
        'en': 'Last {count} month', 'uz': "So'nggi {count} oy", 'ru': 'За последний {count} месяц',
    },
    'telegram.loyalty.qualifying_window.months.few': {
        'en': 'Last {count} months', 'uz': "So'nggi {count} oy", 'ru': 'За последние {count} месяца',
    },
    'telegram.loyalty.qualifying_window.months.many': {
        'en': 'Last {count} months', 'uz': "So'nggi {count} oy", 'ru': 'За последние {count} месяцев',
    },
    'telegram.loyalty.qualifying_window.months.other': {
        'en': 'Last {count} months', 'uz': "So'nggi {count} oy", 'ru': 'За последние {count} месяца',
    },
    'telegram.loyalty.qualifying_window.days.one': {
        'en': 'Last {count} day', 'uz': "So'nggi {count} kun", 'ru': 'За последний {count} день',
    },
    'telegram.loyalty.qualifying_window.days.few': {
        'en': 'Last {count} days', 'uz': "So'nggi {count} kun", 'ru': 'За последние {count} дня',
    },
    'telegram.loyalty.qualifying_window.days.many': {
        'en': 'Last {count} days', 'uz': "So'nggi {count} kun", 'ru': 'За последние {count} дней',
    },
    'telegram.loyalty.qualifying_window.days.other': {
        'en': 'Last {count} days', 'uz': "So'nggi {count} kun", 'ru': 'За последние {count} дня',
    },
    'telegram.loyalty.tier_line': {
        'en': 'Level: {tier}',
        'uz': 'Daraja: {tier}',
        'ru': 'Уровень: {tier}'
    },
    'telegram.loyalty.tier_cod_perk': {
        'en': '{pct}% off every order you place here in the bot or on our website, paid on delivery',
        'uz': "Shu bot yoki saytimiz orqali beradigan, yetkazib berishda to'lanadigan har bir buyurtmangizga {pct}% chegirma",
        'ru': 'Скидка {pct}% на каждый заказ здесь, в боте, или на сайте с оплатой при доставке'
    },
    'telegram.loyalty.tier_secured': {
        'en': 'Status secured',
        'uz': 'Daraja mustahkamlangan',
        'ru': 'Статус закреплён'
    },
    'telegram.loyalty.tier_keep_hint': {
        'en': '{points} more AquaCoins to keep this level',
        'uz': "Darajani saqlash uchun yana {points} AquaCoins",
        'ru': 'Ещё {points} AquaCoins, чтобы сохранить уровень'
    },
    'telegram.loyalty.to_next_tier': {
        'en': 'To {tier}: {points} more',
        'uz': '{tier} gacha: yana {points}',
        'ru': 'До {tier}: ещё {points}'
    },
    'telegram.loyalty.no_history': {
        'en': 'You have no AquaCoins transactions yet.',
        'uz': 'Sizda hali AquaCoins bo\'yicha amallar yo\'q.',
        'ru': 'У вас пока нет операций с AquaCoins.'
    },
    'telegram.loyalty.no_rewards_available': {
        'en': 'No rewards are available right now.',
        'uz': 'Hozircha mukofotlar mavjud emas.',
        'ru': 'Пока нет доступных наград.'
    },
    'telegram.loyalty.points_history': {
        'en': 'AquaCoins history',
        'uz': 'AquaCoins tarixi',
        'ru': 'История AquaCoins'
    },
    'telegram.loyalty.points_unit': {
        'en': 'AquaCoins',
        'uz': 'AquaCoins',
        'ru': 'AquaCoins'
    },
    'telegram.loyalty.redeem_success': {
        'en': 'Reward redeemed successfully!',
        'uz': 'Mukofot muvaffaqiyatli almashtirildi!',
        'ru': 'Награда успешно обменяна!'
    },
    'telegram.loyalty.reward_selected': {
        'en': 'Reward selected — it will be applied at checkout',
        'uz': "Mukofot tanlandi — buyurtma rasmiylashtirilganda qo'llaniladi",
        'ru': 'Награда выбрана — она будет применена при оформлении заказа'
    },
    'telegram.loyalty.apply_reward': {
        'en': 'Apply reward',
        'uz': 'Mukofotni qo\'llash',
        'ru': 'Применить награду'
    },
    'telegram.loyalty.change_reward': {
        'en': 'Change reward',
        'uz': 'Mukofotni o\'zgartirish',
        'ru': 'Изменить награду'
    },
    'telegram.loyalty.remove_reward': {
        'en': 'Remove reward',
        'uz': 'Mukofotni olib tashlash',
        'ru': 'Убрать награду'
    },
    'telegram.loyalty.choose_reward_title': {
        'en': 'Choose a reward to apply to this order',
        'uz': 'Ushbu buyurtmaga qo\'llash uchun mukofotni tanlang',
        'ru': 'Выберите награду для этого заказа'
    },
    'telegram.loyalty.no_rewards_for_order': {
        'en': 'No rewards are available for this order yet.',
        'uz': 'Ushbu buyurtma uchun hozircha mukofotlar mavjud emas.',
        'ru': 'Для этого заказа пока нет доступных наград.'
    },
    'telegram.loyalty.reward_removed': {
        'en': 'Reward removed',
        'uz': 'Mukofot olib tashlandi',
        'ru': 'Награда убрана'
    },
    'telegram.loyalty.balance_header': {
        'en': 'Your balance: {points} AquaCoins',
        'uz': 'Sizning balansingiz: {points} AquaCoins',
        'ru': 'Ваш баланс: {points} AquaCoins'
    },
    'telegram.loyalty.lock_need_coins': {
        'en': 'need +{points} AquaCoins',
        'uz': "yana +{points} AquaCoins kerak",
        'ru': 'нужно ещё +{points} AquaCoins'
    },
    'telegram.loyalty.lock_add_order': {
        'en': 'add +{amount} so\'m to your order',
        'uz': "buyurtmaga +{amount} so'm qo'shing",
        'ru': 'добавьте +{amount} сум к заказу'
    },
    'telegram.loyalty.refer_friends': {
        'en': 'Invite friends',
        'uz': 'Do\'stlarni taklif qilish',
        'ru': 'Пригласить друзей'
    },
    'telegram.loyalty.referral_code': {
        'en': 'Referral code',
        'uz': 'Referal kod',
        'ru': 'Реферальный код'
    },
    'telegram.loyalty.referral_total': {
        'en': 'Total referrals',
        'uz': 'Jami referallar',
        'ru': 'Всего рефералов'
    },
    'telegram.loyalty.referral_pending': {
        'en': 'Pending referrals',
        'uz': 'Kutilayotgan referallar',
        'ru': 'Ожидающие рефералы'
    },
    'telegram.loyalty.referral_points_earned': {
        'en': 'AquaCoins earned',
        'uz': "Yig'ilgan AquaCoins",
        'ru': 'Заработано AquaCoins'
    },
    'telegram.loyalty.redeem': {
        'en': 'Redeem',
        'uz': 'Almashtirish',
        'ru': 'Обменять'
    },
    'telegram.loyalty.reward_fallback': {
        'en': 'Reward',
        'uz': 'Mukofot',
        'ru': 'Награда'
    },
    'telegram.loyalty.reward_applied': {
        'en': 'Reward applied',
        'uz': "Mukofot qo'llanildi",
        'ru': 'Награда применена'
    },
    'telegram.loyalty.free_suffix': {
        'en': 'free',
        'uz': 'bepul',
        'ru': 'бесплатно'
    },
    # Shown when a reward is tapped on a card that has been sitting in the chat
    # and is no longer redeemable — coins spent elsewhere, deactivated by an
    # admin, expired, or max_uses_per_user reached. Deliberately reason-neutral:
    # the bot knows only `can_redeem`, and `lock_need_coins` would claim a
    # shortfall that may not be why.
    'telegram.loyalty.reward_not_available': {
        'en': "🎁 That reward isn't available any more. Open Aqua Club to see what you can claim now.",
        'uz': "🎁 Bu sovg'a endi mavjud emas. Hozir nima olishingiz mumkinligini ko'rish uchun Aqua Club'ni oching.",
        'ru': "🎁 Эта награда больше недоступна. Откройте Aqua Club, чтобы увидеть, что можно получить сейчас."
    },
    'telegram.loyalty.not_available': {
        'en': "🎁 The loyalty program isn't available for your account.",
        'uz': "🎁 Sodiqlik dasturi hisobingiz uchun mavjud emas.",
        'ru': "🎁 Программа лояльности недоступна для вашего аккаунта."
    },
    # AquaCoins history labels — localized, category-based (derived from the
    # transaction's action_type/transaction_type in the bot). These replace the
    # old telegram.loyalty.transaction_* keys, which were never translated and
    # showed confusing "Transaction other/earned/redeemed" in every language.
    'telegram.loyalty.txn.order_earn': {
        'en': 'Order earnings',
        'uz': 'Buyurtma uchun hisoblandi',
        'ru': 'Начислено за заказ',
    },
    'telegram.loyalty.txn.referral': {
        'en': 'Referral bonus',
        'uz': 'Referal bonusi',
        'ru': 'Реферальный бонус',
    },
    'telegram.loyalty.txn.welcome': {
        'en': 'Welcome bonus',
        'uz': 'Xush kelibsiz bonusi',
        'ru': 'Приветственный бонус',
    },
    'telegram.loyalty.txn.birthday': {
        'en': 'Birthday bonus',
        'uz': "Tug'ilgan kun bonusi",
        'ru': 'Бонус на день рождения',
    },
    'telegram.loyalty.txn.streak': {
        'en': 'Streak bonus',
        'uz': 'Seriya bonusi',
        'ru': 'Бонус за серию заказов',
    },
    'telegram.loyalty.txn.surprise': {
        'en': 'Surprise reward',
        'uz': 'Kutilmagan mukofot',
        'ru': 'Сюрприз-бонус',
    },
    'telegram.loyalty.txn.redeem': {
        'en': 'Reward redeemed',
        'uz': 'Mukofot almashtirildi',
        'ru': 'Обмен на награду',
    },
    'telegram.loyalty.txn.redeem_named': {
        'en': 'Redeemed: {name}',
        'uz': 'Almashtirildi: {name}',
        'ru': 'Обмен: {name}',
    },
    'telegram.loyalty.txn.refund': {
        'en': 'Reward refund',
        'uz': 'Mukofot qaytarildi',
        'ru': 'Возврат обмена',
    },
    'telegram.loyalty.txn.refund_order': {
        'en': 'Reward refund (order #{order_id})',
        'uz': 'Mukofot qaytarildi (buyurtma #{order_id})',
        'ru': 'Возврат обмена (заказ #{order_id})',
    },
    'telegram.loyalty.txn.adjustment': {
        'en': 'Adjustment',
        'uz': 'Tuzatish',
        'ru': 'Корректировка',
    },
    'telegram.loyalty.txn.bonus': {
        'en': 'Bonus',
        'uz': 'Bonus',
        'ru': 'Бонус',
    },
    'telegram.loyalty.txn.expired': {
        'en': 'Expired',
        'uz': 'Muddati tugadi',
        'ru': 'Срок действия истёк',
    },
    'telegram.loyalty.txn.other': {
        'en': 'Transaction',
        'uz': 'Amal',
        'ru': 'Операция',
    },
    'telegram.loyalty.view_rewards': {
        'en': 'View rewards',
        'uz': 'Mukofotlarni ko\'rish',
        'ru': 'Посмотреть награды'
    },
    'telegram.main_menu': {
        'en': '💧 Welcome to Aqua Element! Choose an option below to get started.',
        'uz': '💧 Aqua Elementga xush kelibsiz! Boshlash uchun quyidagi bo\'limlardan birini tanlang.',
        'ru': '💧 Добро пожаловать в Aqua Element! Выберите нужный раздел ниже, чтобы начать.'
    },
    'telegram.price': {
        'en': 'Price',
        'uz': 'Narxi',
        'ru': 'Цена'
    },
    'telegram.quantity': {
        'en': 'Quantity',
        'uz': 'Soni',
        'ru': 'Количество'
    },
    'telegram.subscription.active': {
        'en': 'Active',
        'uz': 'Faol',
        'ru': 'Активные'
    },
    'telegram.subscription.add_address': {
        'en': 'Add Address',
        'uz': 'Manzil qo\'shish',
        'ru': 'Добавить адрес'
    },
    'telegram.subscription.add_more_or_continue': {
        'en': 'Add more items or continue.',
        'uz': 'Yana mahsulot qo\'shing yoki davom eting.',
        'ru': 'Добавьте ещё товары или продолжите.'
    },
    'telegram.subscription.add_new_address': {
        'en': 'Add New Address',
        'uz': 'Yangi manzil qo\'shish',
        'ru': 'Добавить новый адрес'
    },
    'telegram.subscription.amount': {
        'en': 'Amount',
        'uz': 'Summa',
        'ru': 'Сумма'
    },
    # The card's money line: the backend's estimate at the current customer price (spec 2026-10-26 §12, B10).
    'telegram.subscription.per_delivery': {
        'en': 'Per delivery',
        'uz': 'Har bir yetkazishda',
        'ru': 'За одну доставку'
    },
    # A subscription item the backend publishes as `available: False` (no longer sold, or deleted) is left out of
    # every order (spec 2026-10-26 §8.5): its line says so instead of a price, and the card and the items screen
    # add the note for `items_availability` 'some' or 'none'. The same words as the website's cabinet.subs.items.*.
    'telegram.subscription.item_not_included': {
        'en': 'Not included',
        'uz': 'Kiritilmaydi',
        'ru': 'Не входит'
    },
    'telegram.subscription.some_unavailable_note': {
        'en': "Some products are no longer available. We'll deliver the rest of your order without them.",
        'uz': "Ba'zi mahsulotlar endi mavjud emas. Buyurtmaning qolgan qismini ularsiz yetkazamiz.",
        'ru': 'Некоторых товаров больше нет в продаже. Остальное привезём без них.'
    },
    'telegram.subscription.none_available_note': {
        'en': "None of these products are available any more, so we can't place your next order. "
              "Change your items to keep your deliveries coming.",
        'uz': "Bu mahsulotlarning hech biri endi mavjud emas, shuning uchun keyingi buyurtmani bera olmaymiz. "
              "Yetkazib berish davom etishi uchun mahsulotlarni o'zgartiring.",
        'ru': 'Ни одного из этих товаров больше нет в продаже, поэтому мы не можем оформить следующий заказ. '
              'Измените товары, чтобы доставки продолжились.'
    },
    'telegram.subscription.average_order': {
        'en': 'Average order',
        'uz': 'O\'rtacha buyurtma',
        'ru': 'Средний заказ'
    },
    'telegram.subscription.back_to_items': {
        'en': 'Back to Items',
        'uz': 'Mahsulotlarga qaytish',
        'ru': 'Назад к товарам'
    },
    'telegram.subscription.billing_history': {
        'en': 'Billing History',
        'uz': 'To\'lovlar tarixi',
        'ru': 'История списаний'
    },
    'telegram.subscription.cancelled_success': {
        'en': 'Subscription cancelled.',
        'uz': 'Obuna bekor qilindi.',
        'ru': 'Подписка отменена.'
    },
    'telegram.subscription.confirm_title': {
        'en': 'Confirm Subscription',
        'uz': 'Obunani tasdiqlash',
        'ru': 'Подтверждение подписки'
    },
    'telegram.subscription.created_success': {
        'en': 'Subscription created.',
        'uz': 'Obuna yaratildi.',
        'ru': 'Подписка создана.'
    },
    'telegram.subscription.creation_cancelled': {
        'en': 'Subscription creation cancelled.',
        'uz': 'Obuna yaratish bekor qilindi.',
        'ru': 'Создание подписки отменено.'
    },
    'telegram.subscription.current_items': {
        'en': 'Current items',
        'uz': 'Joriy mahsulotlar',
        'ru': 'Текущие товары'
    },
    'telegram.subscription.details_title': {
        'en': 'Subscription Details',
        'uz': 'Obuna tafsilotlari',
        'ru': 'Детали подписки'
    },
    'telegram.subscription.edit_menu': {
        'en': 'What would you like to change in your subscription?',
        'uz': 'Obunangizda nimani o\'zgartirmoqchisiz?',
        'ru': 'Что вы хотите изменить в подписке?'
    },
    'telegram.subscription.favorite_product': {
        'en': 'Favorite product',
        'uz': 'Sevimli mahsulot',
        'ru': 'Любимый товар'
    },
    'telegram.subscription.frequency': {
        'en': 'Frequency',
        'uz': 'Davriylik',
        'ru': 'Периодичность'
    },
    'telegram.subscription.id': {
        'en': 'Subscription ID',
        'uz': 'Obuna ID',
        'ru': 'ID подписки'
    },
    'telegram.subscription.item_added': {
        'en': 'Item added to your subscription.',
        'uz': 'Mahsulot obunangizga qo\'shildi.',
        'ru': 'Товар добавлен в подписку.'
    },
    'telegram.subscription.items': {
        'en': 'Items',
        'uz': 'Mahsulotlar',
        'ru': 'Товары'
    },
    'telegram.subscription.next_delivery': {
        'en': 'Next delivery',
        'uz': 'Keyingi yetkazib berish',
        'ru': 'Следующая доставка'
    },
    'telegram.subscription.no_addresses': {
        'en': 'You don\'t have any saved addresses yet.',
        'uz': 'Sizda hali saqlangan manzillar yo\'q.',
        'ru': 'У вас пока нет сохранённых адресов.'
    },
    'telegram.subscription.no_billing_history': {
        'en': 'No billing history yet.',
        'uz': 'Hozircha to\'lovlar tarixi yo\'q.',
        'ru': 'Пока нет истории платежей.'
    },
    'telegram.subscription.no_items': {
        'en': 'No items in this subscription yet.',
        'uz': 'Bu obunada hali mahsulotlar yo\'q.',
        'ru': 'В этой подписке пока нет товаров.'
    },
    'telegram.subscription.no_subscriptions': {
        'en': 'You don\'t have any subscriptions yet.',
        'uz': 'Sizda hali obunalar yo\'q.',
        'ru': 'У вас пока нет подписок.'
    },
    'telegram.subscription.paused': {
        'en': 'Paused',
        'uz': 'To\'xtatilgan',
        'ru': 'Приостановлено'
    },
    'telegram.subscription.paused_success': {
        'en': 'Subscription paused.',
        'uz': 'Obuna to\'xtatildi.',
        'ru': 'Подписка приостановлена.'
    },
    'telegram.subscription.payment_method_updated_successfully': {
        'en': 'Payment method updated.',
        'uz': 'To\'lov usuli yangilandi.',
        'ru': 'Способ оплаты обновлён.'
    },
    'telegram.subscription.resumed_success': {
        'en': 'Subscription resumed.',
        'uz': 'Obuna qayta tiklandi.',
        'ru': 'Подписка возобновлена.'
    },
    'telegram.subscription.select_address': {
        'en': 'Choose a delivery address:',
        'uz': 'Yetkazib berish manzilini tanlang:',
        'ru': 'Выберите адрес доставки:'
    },
    'telegram.subscription.select_at_least_one_item': {
        'en': 'Please add at least one item.',
        'uz': 'Kamida bitta mahsulot qo\'shing.',
        'ru': 'Добавьте хотя бы один товар.'
    },
    'telegram.subscription.select_frequency': {
        'en': 'How often should we deliver?',
        'uz': 'Qanchalik tez-tez yetkazib beraylik?',
        'ru': 'Как часто доставлять?'
    },
    'telegram.subscription.select_new_frequency': {
        'en': 'Choose a new delivery frequency:',
        'uz': 'Yangi yetkazib berish davriyligini tanlang:',
        'ru': 'Выберите новую частоту доставки:'
    },
    'telegram.subscription.select_new_payment_method': {
        'en': 'Choose a new payment method:',
        'uz': 'Yangi to\'lov usulini tanlang:',
        'ru': 'Выберите новый способ оплаты:'
    },
    'telegram.subscription.select_new_quantity': {
        'en': 'Select new quantity:',
        'uz': 'Yangi miqdorni tanlang:',
        'ru': 'Выберите новое количество:'
    },
    'telegram.subscription.select_payment': {
        'en': 'Choose a payment method:',
        'uz': 'To\'lov usulini tanlang:',
        'ru': 'Выберите способ оплаты:'
    },
    'telegram.subscription.select_product_to_add': {
        'en': 'Select a product to add:',
        'uz': 'Qo\'shish uchun mahsulotni tanlang:',
        'ru': 'Выберите товар для добавления:'
    },
    'telegram.subscription.select_products': {
        'en': 'Select products for your subscription:',
        'uz': 'Obunangiz uchun mahsulotlarni tanlang:',
        'ru': 'Выберите товары для подписки:'
    },
    'telegram.subscription.select_quantity': {
        'en': 'Select quantity:',
        'uz': 'Miqdorni tanlang:',
        'ru': 'Выберите количество:'
    },
    'telegram.subscription.select_quantity_for_item': {
        'en': 'Select quantity for this item:',
        'uz': 'Ushbu mahsulot uchun miqdorni tanlang:',
        'ru': 'Выберите количество для этого товара:'
    },
    'telegram.subscription.skip_success': {
        'en': 'Next delivery skipped.',
        'uz': 'Keyingi yetkazib berish o\'tkazib yuborildi.',
        'ru': 'Следующая доставка пропущена.'
    },
    'telegram.subscription.status': {
        'en': 'Status',
        'uz': 'Holati',
        'ru': 'Статус'
    },
    'telegram.subscription.title': {
        'en': '🔄 My subscriptions',
        'uz': '🔄 Mening obunalarim',
        'ru': '🔄 Мои подписки'
    },
    'telegram.subscription.total': {
        'en': 'Total',
        'uz': 'Jami',
        'ru': 'Итого'
    },
    'telegram.subscription.total_items': {
        'en': 'Total items',
        'uz': 'Jami mahsulotlar',
        'ru': 'Всего товаров'
    },
    'telegram.subscription.trial': {
        'en': 'Free trial: {} days',
        'uz': 'Bepul sinov: {} kun',
        'ru': 'Бесплатный пробный период: {} дн.'
    },
    'telegram.subscription.view': {
        'en': 'View subscription',
        'uz': 'Obunani ko\'rish',
        'ru': 'Открыть подписку'
    },
    'telegram.total': {
        'en': 'Total',
        'uz': 'Jami',
        'ru': 'Итого'
    },
    'telegram.unknown_action': {
        'en': 'Unknown action. Please try again.',
        'uz': 'Noma\'lum amal. Iltimos, qaytadan urinib ko\'ring.',
        'ru': 'Неизвестное действие. Пожалуйста, попробуйте снова.'
    },
    'telegram.welcome': {
        'en': '👋 Welcome to Aqua Element! Your registration is complete. Use the menu below to start ordering.',
        'uz': '👋 Aqua Elementga xush kelibsiz! Ro\'yxatdan o\'tish yakunlandi. Buyurtma berishni boshlash uchun quyidagi menyudan foydalaning.',
        'ru': '👋 Добро пожаловать в Aqua Element! Регистрация завершена. Используйте меню ниже, чтобы оформить заказ.'
    },

    # ============================================================================
    # Sales module - manager in-app alert for a new outlet activation request
    # (business_app/tasks/sales_agent_tasks.py renders these through
    # get_translation). Twins of the staff-bot copies in
    # scripts/seed_staff_translations.py: both seeders upsert the same
    # `translations` table by key, and staff_bot/i18n.py accepts any row whose
    # key starts with 'staff.', so seeding from either side is enough and
    # seeding from both is harmless.
    # ============================================================================
    'staff.sales.notify.activation_requested': {
        'en': '🆕 New outlet awaiting activation: <b>{outlet_name}</b>',
        'uz': '🆕 Faollashtirishni kutayotgan yangi savdo nuqtasi: <b>{outlet_name}</b>',
        'ru': '🆕 Новая торговая точка ждёт активации: <b>{outlet_name}</b>'
    },
    'staff.notification.subject.outlet_activation_requested': {
        'en': 'Outlet activation requested',
        'uz': 'Savdo nuqtasini faollashtirish so\'rovi',
        'ru': 'Заявка на активацию точки'
    },
    # The IN_APP body. Deliberately a markup-FREE twin of
    # 'staff.sales.notify.activation_requested': the admin UI prints notification
    # `content` as plain text, so the <b>...</b> the staff-bot push needs
    # (parse_mode='HTML') would ship to a manager as literal tags.
    'staff.notification.content.outlet_activation_requested': {
        'en': '🆕 New outlet awaiting activation: {outlet_name}',
        'uz': '🆕 Faollashtirishni kutayotgan yangi savdo nuqtasi: {outlet_name}',
        'ru': '🆕 Новая торговая точка ждёт активации: {outlet_name}'
    },
    # The managers' daily exception summary (08:00 local,
    # business_app/tasks/sales_agent_tasks.py::notify_managers_exception_summary). Seeded
    # HERE only: the runtime reader is `get_translation`, and a second copy in
    # scripts/seed_staff_translations.py would silently re-file the row's category on
    # whichever seed ran last (`translations` is unique on (key, language) alone).
    # Markup-free for the same reason as the twin above — the admin UI prints `content` as
    # plain text — and `{path}` carries the feed's own URL rather than a literal typed
    # three times.
    'staff.notification.subject.sales_exception_summary': {
        'en': 'Sales exceptions yesterday',
        'uz': 'Kechagi savdo chetlanishlari',
        'ru': 'Отклонения в продажах за вчера'
    },
    'staff.notification.content.sales_exception_summary': {
        'en': '⚠️ {count} sales exception(s) recorded on {day}. Review them at {path}',
        'uz': '⚠️ {day} sanasida {count} ta savdo chetlanishi qayd etildi. Ko\'rish: {path}',
        'ru': '⚠️ За {day} зафиксировано отклонений: {count}. Посмотреть: {path}'
    },
    # An agent's second order at one outlet today waits for a manager (compensation spec C14,
    # business_app/tasks/sales_agent_tasks.py::notify_managers_agent_order_awaiting_approval).
    # Seeded HERE only, like the summary above, and markup-free for the same reason. `{path}` is
    # the queue's own URL (ORDER_APPROVALS_PATH). No amount: a manager's alert never carries pay.
    'staff.notification.subject.agent_order_awaiting_approval': {
        'en': 'Agent order awaiting approval',
        'uz': 'Agent buyurtmasi tasdiqlashni kutmoqda',
        'ru': 'Заказ агента ждёт одобрения'
    },
    'staff.notification.content.agent_order_awaiting_approval': {
        'en': '🕒 {agent_name} placed another order today for {outlet_name} ({order_number}). '
              'Approve or reject it at {path}',
        'uz': '🕒 {agent_name} bugun {outlet_name} uchun yana bir buyurtma berdi ({order_number}). '
              'Tasdiqlang yoki rad eting: {path}',
        'ru': '🕒 {agent_name} оформил(а) ещё один заказ за сегодня для {outlet_name} ({order_number}). '
              'Одобрите или отклоните: {path}'
    },
    # ============================================================================
    # Sales module - the customer-bot proposal for an order a sales agent placed
    # on this store's behalf (telegram_bot/webhook_server.py
    # ::agent_order_proposed_handler + telegram_bot/handlers/agent_orders.py).
    # `proposed` is the whole frame: the item lines are rendered one by one with
    # `item` and handed in as {items}, because i18n.get fills placeholders itself
    # and a caller may not .format() its result.
    # ============================================================================
    'telegram.agent_order.proposed': {
        'en': '🧾 <b>Order proposal {order_number}</b>\n\n'
              '{agent_name} prepared this order for <b>{outlet_name}</b>:\n'
              '📍 {address}\n{items}\n\n'
              '💰 Total: {total} so\'m\n🚚 Delivery: {delivery_date}\n\n'
              'Please confirm or decline.',
        'uz': '🧾 <b>{order_number} — buyurtma taklifi</b>\n\n'
              '{agent_name} <b>{outlet_name}</b> uchun quyidagi buyurtmani tayyorladi:\n'
              '📍 {address}\n{items}\n\n'
              '💰 Jami: {total} so\'m\n🚚 Yetkazib berish: {delivery_date}\n\n'
              'Iltimos, tasdiqlang yoki rad eting.',
        'ru': '🧾 <b>Предложение заказа {order_number}</b>\n\n'
              '{agent_name} подготовил заказ для <b>{outlet_name}</b>:\n'
              '📍 {address}\n{items}\n\n'
              '💰 Итого: {total} сум\n🚚 Доставка: {delivery_date}\n\n'
              'Пожалуйста, подтвердите или отклоните.'
    },
    # A localized unit word, not the same symbolic line three times: the
    # per-key Cyrillic guard in tests/telegram_bot/test_agent_order_copy_is_seeded.py
    # exists to catch a ru row that is really the English string, and exempting
    # this key from it would blind the guard for every future key too.
    'telegram.agent_order.item': {
        'en': '• {name} × {qty}',
        'uz': '• {name} — {qty} dona',
        'ru': '• {name} — {qty} шт.'
    },
    'telegram.agent_order.confirm_button': {
        'en': '✅ Confirm',
        'uz': '✅ Tasdiqlash',
        'ru': '✅ Подтвердить'
    },
    'telegram.agent_order.decline_button': {
        'en': '❌ Decline',
        'uz': '❌ Rad etish',
        'ru': '❌ Отклонить'
    },
    'telegram.agent_order.confirmed': {
        'en': '✅ Order confirmed. Thank you!',
        'uz': '✅ Buyurtma tasdiqlandi. Rahmat!',
        'ru': '✅ Заказ подтверждён. Спасибо!'
    },
    'telegram.agent_order.declined': {
        'en': '❌ Order declined.',
        'uz': '❌ Buyurtma rad etildi.',
        'ru': '❌ Заказ отклонён.'
    },
    # An answered proposal now loses its buttons and gains the answer
    # (telegram_bot/handlers/base.py::BaseHandler._settle_callback_message), so a second tap means the
    # edit was refused (past the 48h window, a deleted message) or the answer came
    # from elsewhere. Still ordinary, still needs this sentence.
    # The backend answers 409 SALES_CONFIRMATION_NOT_PENDING and the
    # store reads this instead of the backend's English message.
    'telegram.agent_order.not_pending': {
        'en': 'This order has already been answered.',
        'uz': 'Bu buyurtmaga allaqachon javob berilgan.',
        'ru': 'На этот заказ уже дан ответ.'
    },
    # ============================================================================
    # Customer notices (plan 2026-10-24 Task 3; spec 2026-10-23 §9), rendered by
    # telegram_bot/webhook_server.py::_customer_notice_text for the backend's
    # business_app/services/customer_notices.py. `order_created` is the frame; the delivery
    # line, the item lines and the payment line are rendered with their own keys and handed
    # in, because i18n.get fills placeholders itself. Never "call us": the bot chat is the
    # way to reach us. uz/ru need a native read before prod.
    # ============================================================================
    'telegram.customer_notice.order_created': {
        'en': '🗓 <b>Your subscription order {order_number} is placed</b>\n\n'
              '🚚 Delivery: {delivery}\n{items}\n\n'
              '💰 Total: {total} so\'m\n{payment}',
        'uz': '🗓 <b>Obuna bo\'yicha {order_number} buyurtmangiz yaratildi</b>\n\n'
              '🚚 Yetkazib berish: {delivery}\n{items}\n\n'
              '💰 Jami: {total} so\'m\n{payment}',
        'ru': '🗓 <b>Создан заказ {order_number} по вашей подписке</b>\n\n'
              '🚚 Доставка: {delivery}\n{items}\n\n'
              '💰 Итого: {total} сум\n{payment}'
    },
    'telegram.customer_notice.delivery_window': {
        'en': '{date}, from {start} to {end}',
        'uz': '{date}, soat {start} dan {end} gacha',
        'ru': '{date}, с {start} до {end}'
    },
    'telegram.customer_notice.delivery_tbc': {
        'en': '{date}, time to be confirmed',
        'uz': '{date}, vaqti tasdiqlanadi',  # NATIVE-READ
        'ru': '{date}, время уточняется'  # NATIVE-READ
    },
    'telegram.customer_notice.delivery_any_time': {
        'en': '{date}, any time',
        'uz': '{date}, istalgan vaqtda',  # NATIVE-READ
        'ru': '{date}, в любое время'  # NATIVE-READ
    },
    # A localized unit word, as telegram.agent_order.item: the Cyrillic guard catches a ru row
    # that is really the English string.
    'telegram.customer_notice.item': {
        'en': '• {name} × {qty}',
        'uz': '• {name} — {qty} dona',
        'ru': '• {name} — {qty} шт.'
    },
    # A product the subscription lists that is no longer available is left out of the order and named here
    # (spec 2026-10-26 §8.5); one line per product, after the item lines.
    'telegram.customer_notice.not_included': {
        'en': '⚠️ Not included: {name} (no longer available)',
        'uz': '⚠️ Kiritilmadi: {name} (endi mavjud emas)',
        'ru': '⚠️ Не включено: {name} (больше недоступно)'
    },
    'telegram.customer_notice.pay_cash': {
        'en': '💵 Pay {amount} so\'m to the driver at the door.',
        'uz': '💵 Kuryerga eshik oldida {amount} so\'m to\'laysiz.',
        'ru': '💵 Оплата курьеру при получении: {amount} сум.'
    },
    'telegram.customer_notice.pay_cash_prepaid': {
        'en': '💳 {amount} so\'m of your prepaid balance is applied.',
        'uz': '💳 Oldindan to\'lov balansingizdan {amount} so\'m hisobga olindi.',
        'ru': '💳 Учтено {amount} сум с вашего предоплаченного баланса.'
    },
    'telegram.customer_notice.pay_cash_covered': {
        'en': '✅ Nothing to pay at the door.',
        'uz': '✅ Eshik oldida hech narsa to\'lash shart emas.',
        'ru': '✅ При получении ничего платить не нужно.'
    },
    'telegram.customer_notice.pay_company_account': {
        'en': '🏢 Charged to your company account.',
        'uz': '🏢 Kompaniya hisobingizdan yechiladi.',
        'ru': '🏢 Списывается с корпоративного счёта.'
    },
    # Shown only while the published Pay is allowed (customer_notices.payment_facts); {deadline} is when it closes. It
    # names no button: the Pay button's label is the published one ("Pay 30 000 so'm"). The email says the same.
    # Like `api.orders.actions.pay.deadline`: {deadline} is the payment link's expiry, not a time to pay by.
    'telegram.customer_notice.pay_online': {
        'en': '💳 The payment link is valid until {deadline}; an order not paid by then is cancelled.',
        'uz': '💳 To\'lov havolasining amal qilish muddati: {deadline}. Shu vaqtgacha to\'lanmagan buyurtma bekor qilinadi.',  # NATIVE-READ
        'ru': '💳 Срок действия ссылки на оплату: {deadline}. Заказ, не оплаченный к этому времени, будет отменён.',  # NATIVE-READ
    },
    'telegram.customer_notice.pay_online_paid': {
        'en': '✅ Paid.',
        'uz': '✅ To\'langan.',
        'ru': '✅ Оплачено.'
    },
    # {reason} is api.subscriptions.skip_reason.<code>, rendered by the backend in the same language.
    'telegram.customer_notice.delivery_skipped': {
        'en': '⏭ <b>Delivery skipped</b>\n\n'
              'The delivery of your subscription «{subscription_name}» on {dates} was skipped because {reason}.\n\n'
              '🚚 Next delivery: {next_date}',
        'uz': '⏭ <b>Yetkazib berish o\'tkazib yuborildi</b>\n\n'
              '«{subscription_name}» obunangiz bo\'yicha {dates} kungi yetkazib berish o\'tkazib yuborildi, '
              'chunki {reason}.\n\n'
              '🚚 Keyingi yetkazib berish: {next_date}',
        'ru': '⏭ <b>Доставка пропущена</b>\n\n'
              'Доставка по вашей подписке «{subscription_name}» на {dates} пропущена: {reason}.\n\n'
              '🚚 Следующая доставка: {next_date}'
    },
    'telegram.customer_notice.paid_order_kept_skip': {
        'en': '📦 <b>Your paid order {order_number} stays</b>\n\n'
              'It is already paid, so it will be delivered on {date}. '
              'Your skip applies to the delivery after it; your next delivery after that is {next_date}.',
        'uz': '📦 <b>To\'langan {order_number} buyurtmangiz saqlanadi</b>\n\n'
              'U allaqachon to\'langan, shuning uchun {date} kuni yetkazib beriladi. '
              'O\'tkazib yuborish undan keyingi yetkazib berishga tegishli; keyingi yetkazib berish — {next_date}.',
        'ru': '📦 <b>Оплаченный заказ {order_number} остаётся</b>\n\n'
              'Он уже оплачен, поэтому будет доставлен {date}. '
              'Пропуск относится к следующей за ним доставке; следующая доставка — {next_date}.'
    },
    'telegram.customer_notice.paid_order_kept_pause': {
        'en': '📦 <b>Your paid order {order_number} stays</b>\n\n'
              'It is already paid, so it will be delivered on {date}. '
              'Your subscription is paused: no new orders until you resume it.',
        'uz': '📦 <b>To\'langan {order_number} buyurtmangiz saqlanadi</b>\n\n'
              'U allaqachon to\'langan, shuning uchun {date} kuni yetkazib beriladi. '
              'Obunangiz to\'xtatildi: qayta yoqmaguningizcha yangi buyurtmalar yaratilmaydi.',
        'ru': '📦 <b>Оплаченный заказ {order_number} остаётся</b>\n\n'
              'Он уже оплачен, поэтому будет доставлен {date}. '
              'Подписка приостановлена: новых заказов не будет, пока вы её не возобновите.'
    },
    'telegram.customer_notice.paid_order_kept_cancel': {
        'en': '📦 <b>Your paid order {order_number} stays</b>\n\n'
              'It is already paid, so it will be delivered on {date}. '
              'Your subscription is cancelled: no new orders will be created.',
        'uz': '📦 <b>To\'langan {order_number} buyurtmangiz saqlanadi</b>\n\n'
              'U allaqachon to\'langan, shuning uchun {date} kuni yetkazib beriladi. '
              'Obunangiz bekor qilindi: yangi buyurtmalar yaratilmaydi.',
        'ru': '📦 <b>Оплаченный заказ {order_number} остаётся</b>\n\n'
              'Он уже оплачен, поэтому будет доставлен {date}. '
              'Подписка отменена: новые заказы создаваться не будут.'
    },
    # The same, for an order a company contract covers: never called paid (owner, 2026-12-22). uz/ru: NATIVE-READ.
    'telegram.customer_notice.contract_order_kept_skip': {
        'en': '📦 <b>Your order {order_number} stays</b>\n\n'
              'It is covered by your company\'s contract, so it will be delivered on {date}. '
              'Your skip applies to the delivery after it; your next delivery after that is {next_date}.',
        'uz': '📦 <b>{order_number} buyurtmangiz saqlanadi</b>\n\n'
              'U kompaniyangiz shartnomasi bo\'yicha rasmiylashtirilgan, shuning uchun {date} kuni yetkazib beriladi. '
              'O\'tkazib yuborish undan keyingi yetkazib berishga tegishli; keyingi yetkazib berish — {next_date}.',
        'ru': '📦 <b>Заказ {order_number} остаётся</b>\n\n'
              'Он оформлен по договору вашей компании, поэтому будет доставлен {date}. '
              'Пропуск относится к следующей за ним доставке; следующая доставка — {next_date}.'
    },
    'telegram.customer_notice.contract_order_kept_pause': {
        'en': '📦 <b>Your order {order_number} stays</b>\n\n'
              'It is covered by your company\'s contract, so it will be delivered on {date}. '
              'Your subscription is paused: no new orders until you resume it.',
        'uz': '📦 <b>{order_number} buyurtmangiz saqlanadi</b>\n\n'
              'U kompaniyangiz shartnomasi bo\'yicha rasmiylashtirilgan, shuning uchun {date} kuni yetkazib beriladi. '
              'Obunangiz to\'xtatildi: qayta yoqmaguningizcha yangi buyurtmalar yaratilmaydi.',
        'ru': '📦 <b>Заказ {order_number} остаётся</b>\n\n'
              'Он оформлен по договору вашей компании, поэтому будет доставлен {date}. '
              'Подписка приостановлена: новых заказов не будет, пока вы её не возобновите.'
    },
    'telegram.customer_notice.contract_order_kept_cancel': {
        'en': '📦 <b>Your order {order_number} stays</b>\n\n'
              'It is covered by your company\'s contract, so it will be delivered on {date}. '
              'Your subscription is cancelled: no new orders will be created.',
        'uz': '📦 <b>{order_number} buyurtmangiz saqlanadi</b>\n\n'
              'U kompaniyangiz shartnomasi bo\'yicha rasmiylashtirilgan, shuning uchun {date} kuni yetkazib beriladi. '
              'Obunangiz bekor qilindi: yangi buyurtmalar yaratilmaydi.',
        'ru': '📦 <b>Заказ {order_number} остаётся</b>\n\n'
              'Он оформлен по договору вашей компании, поэтому будет доставлен {date}. '
              'Подписка отменена: новые заказы создаваться не будут.'
    },
    'telegram.customer_notice.payment_expired': {
        'en': '❌ <b>Order {order_number} cancelled</b>\n\nIt was not paid by {deadline}, so we cancelled it.',
        'uz': '❌ <b>{order_number} buyurtmasi bekor qilindi</b>\n\n'
              'U {deadline} gacha to\'lanmagani uchun bekor qilindi.',
        'ru': '❌ <b>Заказ {order_number} отменён</b>\n\nОн не был оплачен до {deadline}, поэтому мы его отменили.'
    },
    # A prepaid-balance return recorded by an admin (spec 2026-11-10 P8). No buttons.
    'telegram.customer_notice.prepayment_returned': {
        'en': '✅ We returned {amount} so\'m of your prepaid balance to you.\n'
              '💳 Prepaid balance now: {balance} so\'m',
        'uz': '✅ Oldindan to\'langan qoldig\'ingizdan {amount} so\'m sizga qaytarildi.\n'
              '💳 Oldindan to\'langan qoldiq endi: {balance} so\'m',
        'ru': '✅ Мы вернули вам {amount} сум из предоплаченного остатка.\n'
              '💳 Предоплаченный остаток теперь: {balance} сум'
    },
    # An admin recorded a company's bank transfer on its contract (owner, 2026-12-22): the notice, the amount when one
    # was entered, then the product's balance, or what is still to pay for while the contract is in debt. No buttons.
    # uz/ru: NATIVE-READ.
    'telegram.customer_notice.corporate_topup': {
        'en': '✅ <b>We received your bank transfer</b>\n\n'
              '📄 Contract: № {contract_number}\n'
              '➕ Added: {product}, {units} pcs',
        'uz': '✅ <b>Bank o\'tkazmangizni qabul qildik</b>\n\n'
              '📄 Shartnoma: № {contract_number}\n'
              '➕ Qo\'shildi: {product}, {units} dona',
        'ru': '✅ <b>Мы получили ваш банковский перевод</b>\n\n'
              '📄 Договор: № {contract_number}\n'
              '➕ Начислено: {product}, {units} шт.'
    },
    'telegram.customer_notice.corporate_topup_amount': {
        'en': '💵 Amount: {amount} so\'m',
        'uz': '💵 Summa: {amount} so\'m',
        'ru': '💵 Сумма: {amount} сум'
    },
    'telegram.customer_notice.corporate_topup_balance': {
        'en': '📦 Balance now: {units} pcs',
        'uz': '📦 Hozirgi qoldiq: {units} dona',
        'ru': '📦 Остаток сейчас: {units} шт.'
    },
    'telegram.customer_notice.corporate_topup_owed': {
        'en': '📦 Still to pay for: {units} pcs',
        'uz': '📦 To\'lanishi kerak: {units} dona',
        'ru': '📦 Осталось оплатить: {units} шт.'
    },
    # The price change (spec 2026-11-16 §5.3): the announcement, its reminder, one price line, the subscriber
    # sentence. No buttons, no digits, no courtesy mention; "so'm" / "сум" is typed beside {price} because the
    # bot's format_price prints only the number. Orders placed before the date keep today's price.
    'telegram.customer_notice.price_change_announcement': {
        'en': '💧 <b>Our new prices take effect on {date}</b>\n\n'
              'Starting {date}, the prices for our water will be:\n{items}\n\n'
              'Why are prices increasing?\n'
              'The costs of water purification, electricity, delivery, packaging and other operational expenses have increased.\n'
              'To continue providing you with high-quality water and reliable service, we need to adjust our prices accordingly.\n\n'
              '<b>What stays the same?:</b> free delivery, bottle exchange, your accumulated AquaCoins and your loyalty tier and corresponding discount.\n\n'
              '<b>A benefit for you:</b> Every order placed before {date} keeps today\'s price, even if it is delivered later.\n\n'
              'Thank you for your continued trust in Aqua Element!',
        'uz': '💧 <b>{date} dan yangi narxlar amal qiladi</b>\n\n'
              '{date} dan boshlab suvimiz quyidagi narxlarda sotiladi:\n{items}\n\n'
              'Narxlar nima sababdan oshmoqda?\n'
              'So\'nggi vaqtlarda suvni tozalash, elektr energiyasi, yetkazib berish, idishlar va boshqa operatsion xarajatlar oshdi.\n'
              'Sizga yuqori sifatli suv va ishonchli xizmat ko\'rsatishda davom etish uchun narxlarimizni shunga mos ravishda yangilashga majburmiz.\n\n'
              '<b>Nimalar o\'zgarishsiz qoladi?:</b> bepul yetkazib berish, idishlarni almashtirish, Jamg\'arilgan AquaCoinslaringiz va Sodiqlik darajangiz va unga tegishli chegirma.\n\n'
              '<b>Siz uchun muhim:</b> {date} dan oldin berilgan barcha buyurtmalar, yetkazib berish keyinroq amalga oshirilsa ham, amaldagi eski narxlarda hisoblanadi.\n\n'
              'Aqua Elementga bildirayotgan ishonchingiz uchun rahmat!',
        'ru': '💧 <b>С {date} вступают в силу новые цены</b>\n\n'
              'С {date} наша вода будет стоить:\n{items}\n\n'
              '<b>Почему повышаются цены?:</b> За последнее время выросли расходы на очистку воды, электроэнергию, доставку, тару и другие операционные затраты.\n'
              'Чтобы и дальше обеспечивать вас качественной водой и надёжным сервисом, мы вынуждены скорректировать цены.\n\n'
              '<b>Что остаётся без изменений?:</b> бесплатная доставка, обмен бутылей, накопленные AquaCoins и ваш уровень программы лояльности и соответствующая скидка.\n\n'
              '<b>Важный момент:</b> Все заказы, оформленные до {date}, будут рассчитаны по прежним ценам, даже если доставка состоится позднее.\n\n'
              'Спасибо за ваше доверие к Aqua Element!'
    },
    'telegram.customer_notice.price_change_reminder': {
        'en': '💧 <b>A reminder: our new prices take effect on {date}</b>\n\n'
              'Starting {date}, the prices for our water will be:\n{items}\n\n'
              'All orders placed before {date} will be charged at the current prices, even if delivery takes place after that date.\n'
              'Free delivery, bottle exchange, your accumulated AquaCoins, and your loyalty tier discount will all remain unchanged.\n\n'
              'Thank you for your continued trust in Aqua Element!',
        'uz': '💧 <b>Eslatma: {date} dan yangi narxlar amal qiladi</b>\n\n'
              '{date} dan boshlab suvimiz quyidagi narxlarda sotiladi:\n{items}\n\n'
              '{date} dan oldin berilgan barcha buyurtmalar, yetkazib berish keyinroq amalga oshirilsa ham, amaldagi eski narxlarda hisoblanadi.\n'
              'Bepul yetkazib berish, idishlarni almashtirish, jamg\'arilgan AquaCoinslaringiz, sodiqlik darajangiz va unga tegishli chegirma o\'zgarishsiz qoladi.\n\n'
              'Aqua Elementga bildirayotgan ishonchingiz uchun rahmat!',
        'ru': '💧 <b>Напоминаем: с {date} вступают в силу новые цены</b>\n\n'
              'С {date} наша вода будет стоить:\n{items}\n\n'
              'Все заказы, оформленные до {date}, будут рассчитаны по прежним ценам, даже если доставка состоится позднее.\n'
              'Бесплатная доставка, обмен бутылей, накопленные AquaCoins, ваш уровень программы лояльности и соответствующая скидка остаются без изменений.\n\n'
              'Спасибо за ваше доверие к Aqua Element!'
    },
    'telegram.customer_notice.price_change_item': {
        'en': '• {name}: {price} so\'m',
        'uz': '• {name}: {price} so\'m',  # NATIVE-READ
        'ru': '• {name}: {price} сум'  # NATIVE-READ
    },
    'telegram.customer_notice.price_change_subscriber': {
        'en': '🔁 For your subscription, orders created from {date} are at the new price.',
        'uz': '🔁 Obunangiz bo\'yicha {date} dan boshlab yaratiladigan buyurtmalar yangi narxda bo\'ladi.',  # NATIVE-READ
        'ru': '🔁 Заказы по вашей подписке, созданные с {date}, будут по новой цене.'  # NATIVE-READ
    },

    # ============================================================================
    # Driver's bottle trip (bottle.trip.*): BottleTrackingService.returnable_line_head
    # ============================================================================
    # The returnable line's name when several products are returnable (they share the trip's bottle columns), or none.
    # Session payloads carry the uz value.
    'bottle.trip.returnable_line_name': {
        'en': 'Water in returnable bottles',
        'uz': 'Idishli suv',  # NATIVE-READ
        'ru': 'Вода в возвратной таре'  # NATIVE-READ
    },

}


# BEGIN AUTO-GENERATED ADMIN UI ORDER/PRODUCT TRANSLATIONS
def _ui_tr(en: str, uz: str | None = None, ru: str | None = None) -> dict[str, str | None]:
    """Build a UI translation row.

    Locale values left as ``None`` will use English only for missing DB rows
    and will not overwrite existing localized translations on re-seed.
    """
    return {'en': en, 'uz': uz, 'ru': ru}


def _resolve_seed_value(
    translations: dict[str, str | None],
    language: str,
) -> tuple[str, bool]:
    """Return the value to seed and whether existing rows must be preserved."""
    english_value = translations['en']
    if language == 'en':
        return english_value, False

    localized_value = translations.get(language)
    if localized_value is None:
        return english_value, True

    return localized_value, False


_DOTTED_KEY = re.compile(r'^[a-z][a-z0-9_]*\.\S+$')


def _category_for(key: str) -> str:
    """Derive the Translation.category for a key.

    A dotted key (ui.loyalty.x) uses its first segment, but only when it is
    shaped like one: prefix.rest with no whitespace. English-literal
    storefront keys (looked up by the literal text via the t filter) have no
    category and default to general, mirroring
    TranslationService._get_cache_timeout; an English sentence that merely holds a
    dot ("Code expired.") is such a key. The result is capped to the
    varchar(50) column width so a long key can never abort the reseed.
    """
    category = key.split('.')[0] if _DOTTED_KEY.match(key) else 'general'
    return category[:50]


ADMIN_UI_ORDER_TRANSLATIONS = {
    'ui.common.archive': _ui_tr('Archive', 'Arxivlash', 'Архивировать'),
    'ui.common.back': _ui_tr('Back', 'Orqaga', 'Назад'),
    'ui.common.disabled': _ui_tr('Disabled', "O'chirilgan", 'Отключено'),
    'ui.common.enabled': _ui_tr('Enabled', 'Yoqilgan', 'Включено'),
    'ui.common.failed': _ui_tr('Failed', 'Muvaffaqiyatsiz', 'Неудачно'),
    'ui.common.no': _ui_tr('No', "Yo'q", 'Нет'),
    'ui.common.refresh': _ui_tr('Refresh', 'Yangilash', 'Обновить'),
    'ui.common.success': _ui_tr('Success', 'Muvaffaqiyatli', 'Успешно'),
    'ui.common.yes': _ui_tr('Yes', 'Ha', 'Да'),
    'ui.orders.action': _ui_tr('Action', 'Amal', 'Действие'),
    'ui.orders.actions': _ui_tr('Actions', 'Amallar', 'Действия'),
    'ui.orders.add_item': _ui_tr('Add Item'),
    'ui.orders.address_required': _ui_tr('Please select a delivery address', 'Yetkazib berish manzilini tanlang', 'Выберите адрес доставки'),
    'ui.orders.amount': _ui_tr('Amount', 'Summa', 'Сумма'),
    'ui.orders.amount_collected': _ui_tr('Collected', "Yig'ilgan", 'Собрано'),
    'ui.orders.amount_required': _ui_tr('Amount is required'),
    'ui.orders.audit_action': _ui_tr('Action'),
    'ui.orders.audit_status': _ui_tr('Status'),
    'ui.orders.callback_note': _ui_tr('Note'),
    'ui.orders.callback_result': _ui_tr('Result'),
    'ui.orders.callback_stage': _ui_tr('Stage'),
    'ui.orders.cancel_order': _ui_tr('Cancel Order'),
    'ui.orders.cancel_order_confirm': _ui_tr('Cancel order'),
    'ui.orders.cancel_order_title': _ui_tr('Cancel order'),
    'ui.orders.click_callback_history': _ui_tr('Click Callback History'),
    'ui.orders.click_orders': _ui_tr('Click/Card Orders', 'Click/karta buyurtmalari', 'Заказы Click/карта'),
    'ui.orders.close': _ui_tr('Close'),
    'ui.orders.cod_restricted': _ui_tr('Cash on delivery is restricted for this customer'),
    'ui.orders.cod_restricted_description': _ui_tr('This customer has reached the active COD debt limit. Use one of the prepaid methods below.'),
    'ui.orders.consume_marking_codes': _ui_tr('Consume Marking Codes', 'Markirovka kodlarini sarflash', 'Списывать коды маркировки'),
    'ui.orders.consume_marking_codes_help': _ui_tr('Leave disabled unless this business-account order should permanently consume product marking codes.'),
    'ui.orders.create_order': _ui_tr('Create Order', 'Buyurtma yaratish', 'Создать заказ'),
    'ui.orders.customer': _ui_tr('Customer', 'Mijoz', 'Клиент'),
    'ui.orders.customer_required': _ui_tr('Please select a customer'),
    'ui.orders.delivery_notes': _ui_tr('Delivery Notes', 'Yetkazish izohlari', 'Примечания к доставке'),
    'ui.orders.delivery_notes_placeholder': _ui_tr('Any special delivery instructions...'),
    'ui.orders.email': _ui_tr('Email', 'Email', 'Email'),
    'ui.orders.end_date': _ui_tr('End date'),
    'ui.orders.error': _ui_tr('Error'),
    'ui.orders.export_orders': _ui_tr('Export Orders'),
    'ui.orders.filter_by_status': _ui_tr('Filter by status'),
    'ui.orders.fiscalization': _ui_tr('Fiscalization', 'Fiskalizatsiya', 'Фискализация'),
    'ui.orders.fiscalization_audit_trail': _ui_tr('Fiscalization Audit Trail', 'Fiskalizatsiya auditi', 'Журнал фискализации'),
    'ui.orders.fiscalization_completed': _ui_tr('Completed', 'Yakunlandi', 'Завершена'),
    'ui.orders.fiscalization_failed': _ui_tr('Failed', 'Muvaffaqiyatsiz', 'Не удалась'),
    'ui.orders.fiscalization_failure_reason': _ui_tr('Failure Reason'),
    'ui.orders.fiscalization_not_required': _ui_tr('Not Required', 'Talab etilmaydi', 'Не требуется'),
    'ui.orders.fiscalization_pending': _ui_tr('Pending', 'Kutilmoqda', 'Ожидает'),
    'ui.orders.fiscalization_processing': _ui_tr('Processing', 'Bajarilmoqda', 'Обрабатывается'),
    'ui.orders.fiscalization_retry_failed': _ui_tr('Failed to retry fiscalization'),
    'ui.orders.fiscalization_retry_success': _ui_tr('Fiscalization retry queued successfully'),
    'ui.orders.fiscalization_status': _ui_tr('Fiscalization Status', 'Fiskalizatsiya holati', 'Статус фискализации'),
    'ui.orders.items': _ui_tr('Items', 'Mahsulotlar', 'Товары'),
    'ui.orders.items_count': _ui_tr('items'),
    # A standing Alert under the Create Order payment-method field while the menu read fails (O21g).
    'ui.orders.load_customer_context_failed': _ui_tr(
        'Failed to load customer payment context',
        "Mijozning to'lov usullarini yuklab bo'lmadi",  # NATIVE-READ
        'Не удалось загрузить способы оплаты клиента',  # NATIVE-READ
    ),
    'ui.orders.marking_code': _ui_tr('Marking Code', 'Markirovka kodi', 'Код маркировки'),
    'ui.orders.marking_code_activity': _ui_tr('Marking-Code Activity', 'Markirovka kodi faolligi', 'Активность кодов маркировки'),
    'ui.orders.marking_code_event_archived': _ui_tr('Archived', 'Arxivlangan', 'Архивирован'),
    'ui.orders.marking_code_event_created': _ui_tr('Created', 'Yaratilgan', 'Создан'),
    'ui.orders.marking_code_event_imported': _ui_tr('Imported', 'Import qilingan', 'Импортирован'),
    'ui.orders.marking_code_event_released': _ui_tr('Released', "Bo'shatilgan", 'Освобождён'),
    'ui.orders.marking_code_event_reserved': _ui_tr('Reserved', 'Rezervlangan', 'Зарезервирован'),
    'ui.orders.marking_code_event_restored': _ui_tr('Restored', 'Tiklangan', 'Восстановлен'),
    'ui.orders.marking_code_event_used': _ui_tr('Used', 'Ishlatilgan', 'Использован'),
    'ui.orders.marking_code_event_utilised': _ui_tr('Utilised', 'Sarflangan', 'Утилизирован'),
    'ui.orders.marking_code_summary': _ui_tr('Marking-Code Summary', 'Markirovka kodi xulosasi', 'Сводка по кодам маркировки'),
    'ui.orders.marking_codes': _ui_tr('Marking Codes', 'Markirovka kodlari', 'Коды маркировки'),
    'ui.orders.marking_codes_count': _ui_tr('{{count}} codes', '{{count}} ta kod', '{{count}} кодов'),
    'ui.orders.more_items': _ui_tr('more'),
    'ui.orders.new_status': _ui_tr('New Status'),
    'ui.orders.no_address_hint': _ui_tr('This user has no saved addresses. Please add an address from the Users page first.'),
    'ui.orders.no_addresses': _ui_tr('No addresses found for this user'),
    'ui.orders.no_click_callbacks': _ui_tr('No Click callback history recorded yet'),
    'ui.orders.no_fiscalization_audit_trail': _ui_tr('No fiscalization audit trail recorded yet'),
    'ui.orders.no_marking_code_activity': _ui_tr('No marking-code activity recorded for this order'),
    'ui.orders.no_payment_transactions': _ui_tr('No payment transactions recorded yet'),
    'ui.orders.notes': _ui_tr('Notes', 'Izohlar', 'Примечания'),
    'ui.orders.notes_placeholder': _ui_tr('Notes'),
    'ui.orders.notes_required': _ui_tr('Notes are required'),
    'ui.orders.open_payment_link': _ui_tr('Open Payment Link', "To'lov havolasini ochish", 'Открыть ссылку оплаты'),
    'ui.orders.open_receipt': _ui_tr('Open receipt', 'Chekni ochish', 'Открыть чек'),
    'ui.orders.order_context_missing': _ui_tr('Order context is missing'),
    'ui.orders.order_create_failed': _ui_tr('Failed to create order'),
    'ui.orders.order_created_success': _ui_tr('Order created successfully'),
    'ui.orders.order_date': _ui_tr('Order Date', 'Buyurtma sanasi', 'Дата заказа'),
    'ui.orders.order_details': _ui_tr('Order Details', 'Buyurtma tafsilotlari', 'Детали заказа'),
    'ui.orders.order_item': _ui_tr('Order Item', 'Buyurtma pozitsiyasi', 'Позиция заказа'),
    'ui.orders.order_items': _ui_tr('Order Items', 'Buyurtma mahsulotlari', 'Товары заказа'),
    'ui.orders.order_number': _ui_tr('Order Number', 'Buyurtma raqami', 'Номер заказа'),
    'ui.orders.order_total': _ui_tr('Order Total', 'Buyurtma jami', 'Итого по заказу'),
    'ui.orders.outstanding_amount': _ui_tr('Outstanding', 'Qoldiq qarz', 'Остаток долга'),
    'ui.orders.reserved_prepayment_amount': _ui_tr(
        'Covered by prepayment', 'Oldindan to‘lov bilan qoplangan', 'Покрыто предоплатой'
    ),
    'ui.orders.net_outstanding_amount': _ui_tr('Left to collect', 'Yig‘ish kerak', 'Осталось собрать'),
    'ui.orders.net_outstanding_hint': _ui_tr(
        'The customer has already prepaid part of this order.',
        'Mijoz bu buyurtmaning bir qismini oldindan to‘lagan.',
        'Клиент уже внёс предоплату за часть этого заказа.',
    ),
    'ui.orders.pagination_text': _ui_tr('orders'),
    'ui.orders.payment_link': _ui_tr('Payment Link', "To'lov havolasi", 'Ссылка оплаты'),
    # B3 -- shown INSTEAD of a clickable link when `payable_payment_link` is
    # null but `payment_link` is not: a link was issued and the backend says it
    # is no longer payable. Keeps "issued, now dead" distinguishable from
    # "never issued" without offering an admin a link that cannot work.
    'ui.orders.payment_link_not_payable': _ui_tr(
        'Link issued, no longer payable',
        "Havola yaratilgan, endi to'lab bo'lmaydi",
        'Ссылка была создана, оплата больше недоступна',
    ),
    'ui.orders.payment_link_ready': _ui_tr('Payment link created'),
    'ui.orders.payment_method': _ui_tr('Payment Method', "To'lov usuli", 'Способ оплаты'),
    'ui.orders.payment_method_required': _ui_tr('Please select a payment method'),
    'ui.orders.payment_method_unavailable': _ui_tr('Selected payment method is not available for this user'),
    # --- Payment-method edit feature (admin modal + method-select labels) ---
    'ui.orders.payment_cash': _ui_tr('Cash', 'Naqd pul', 'Наличные'),
    'ui.orders.payment_card': _ui_tr('Card', 'Karta', 'Карта'),
    'ui.orders.payment_click': _ui_tr('Click', 'Click', 'Click'),
    'ui.orders.payment_payme': _ui_tr('Payme', 'Payme', 'Payme'),
    'ui.orders.edit_payment_method': _ui_tr('Change', "O'zgartirish", 'Изменить'),
    'ui.orders.current_payment_method': _ui_tr('Current method', 'Joriy usul', 'Текущий способ'),
    'ui.orders.new_payment_method': _ui_tr('New payment method', "Yangi to'lov usuli", 'Новый способ оплаты'),
    'ui.orders.order_delivered': _ui_tr('Order delivered', 'Buyurtma yetkazildi', 'Заказ доставлен'),
    'ui.orders.payment_method_preview_title': _ui_tr(
        'Confirm Payment Method Change',
        "To'lov usuli o'zgarishini tasdiqlash",
        'Подтверждение изменения способа оплаты',
    ),
    'ui.orders.payment_method_edit_hint': _ui_tr(
        'Changing the payment method reconciles the corporate ledger and money side automatically. '
        'Preview the impact before applying.',
        "To'lov usulini o'zgartirish korporativ hisob-kitob va pul harakatini avtomatik moslashtiradi. "
        "Qo'llashdan oldin ta'sirini ko'rib chiqing.",
        'Изменение способа оплаты автоматически согласует корпоративный баланс и денежную часть. '
        'Просмотрите последствия перед применением.',
    ),
    'ui.orders.payment_method_reason_min_length': _ui_tr(
        'Reason must be at least 5 characters',
        "Sabab kamida 5 ta belgidan iborat bo'lishi kerak",
        'Причина должна содержать не менее 5 символов',
    ),
    'ui.orders.payment_method_reason_placeholder': _ui_tr(
        'Example: customer requested switch to corporate billing',
        "Masalan: mijoz korporativ to'lovga o'tishni so'radi",
        'Например: клиент попросил перейти на корпоративную оплату',
    ),
    'ui.orders.payment_method_preview_failed': _ui_tr(
        'Failed to preview payment-method change',
        "To'lov usuli o'zgarishini ko'rib chiqishda xatolik yuz berdi",
        'Не удалось предварительно просмотреть изменение способа оплаты',
    ),
    'ui.orders.payment_method_updated_success': _ui_tr(
        'Payment method updated successfully',
        "To'lov usuli muvaffaqiyatli yangilandi",
        'Способ оплаты успешно обновлён',
    ),
    'ui.orders.payment_method_warnings_title': _ui_tr(
        'Payment method updated with warnings',
        "To'lov usuli ogohlantirishlar bilan yangilandi",
        'Способ оплаты обновлён с предупреждениями',
    ),
    'ui.orders.payment_method_update_failed': _ui_tr(
        'Failed to update payment method',
        "To'lov usulini yangilashda xatolik yuz berdi",
        'Не удалось обновить способ оплаты',
    ),
    'ui.orders.payment_method_link_ready': _ui_tr(
        'New payment link created: ',
        "Yangi to'lov havolasi yaratildi: ",
        'Создана новая ссылка на оплату: ',
    ),
    'ui.orders.payment_provider': _ui_tr('Payment Provider', "To'lov provayderi", 'Провайдер оплаты'),
    'ui.orders.payment_status': _ui_tr('Payment Status', "To'lov holati", 'Статус оплаты'),
    'ui.orders.payment_summary': _ui_tr('Payment Summary', "To'lov xulosasi", 'Сводка оплаты'),
    # Order money breakdown (Orders.js detail modal). Every line is published by
    # the backend. The tier discount applies only to cash-on-delivery orders the
    # customer places THEMSELVES in the bot or on the website; staff-entered and
    # subscription orders carry 0, so the label names that channel.
    'ui.orders.money_breakdown': _ui_tr('Money Breakdown', 'Summa tafsiloti', 'Расшифровка суммы'),
    'ui.orders.subtotal': _ui_tr('Subtotal', 'Oraliq jami', 'Промежуточная сумма'),
    'ui.orders.subscription_discount': _ui_tr(
        'Subscription discount', 'Obuna chegirmasi', 'Скидка по подписке'
    ),
    'ui.orders.loyalty_discount': _ui_tr('Reward discount', 'Mukofot chegirmasi', 'Скидка по награде'),
    'ui.orders.tier_discount': _ui_tr(
        "Tier discount (customer's bot/web order)",
        "Daraja chegirmasi (mijozning bot/sayt buyurtmasi)",
        'Скидка уровня (заказ клиента в боте/на сайте)',
    ),
    'ui.orders.delivery_fee': _ui_tr('Delivery fee', 'Yetkazib berish narxi', 'Стоимость доставки'),
    'ui.orders.payment_timeline': _ui_tr('Payment Timeline', "To'lov tarixi", 'Лента оплаты'),
    'ui.orders.payment_transactions': _ui_tr('Payment Transactions', "To'lov tranzaksiyalari", 'Платежные транзакции'),
    'ui.orders.pending_orders': _ui_tr('Pending Orders', 'Kutilayotgan buyurtmalar', 'Ожидающие заказы'),
    'ui.orders.personal_card_notes_placeholder': _ui_tr('Example: Customer transferred to owner personal card'),
    'ui.orders.personal_card_payment_failed': _ui_tr('Failed to record personal card payment'),
    'ui.orders.personal_card_payment_recorded': _ui_tr('Personal card payment recorded'),
    'ui.orders.phone': _ui_tr('Phone', 'Telefon', 'Телефон'),
    'ui.orders.product_name': _ui_tr('Product', 'Mahsulot', 'Товар'),
    'ui.orders.product_required': _ui_tr('Select product'),
    'ui.orders.provider_transaction_id': _ui_tr('Provider Transaction ID', 'Provayder tranzaksiya ID', 'ID транзакции провайдера'),
    'ui.orders.quantity': _ui_tr('Qty', 'Soni', 'Кол-во'),
    'ui.orders.quantity_required': _ui_tr('Qty'),
    'ui.orders.receipt_id': _ui_tr('Receipt ID', 'Chek ID', 'ID чека'),
    'ui.orders.receipt_link': _ui_tr('Receipt Link', 'Chek havolasi', 'Ссылка на чек'),
    'ui.orders.record_personal_card_payment': _ui_tr('Record Personal Card Payment', "Shaxsiy karta to'lovini qayd etish", 'Зафиксировать оплату на личную карту'),
    'ui.orders.retry_fiscalization': _ui_tr('Retry Fiscalization', 'Fiskalizatsiyani qayta yuborish', 'Повторить фискализацию'),
    'ui.orders.search_customer': _ui_tr('Search customer by name or phone'),
    'ui.orders.search_placeholder': _ui_tr('Search orders'),
    'ui.orders.select_address': _ui_tr('Select Delivery Address'),
    'ui.orders.select_address_placeholder': _ui_tr('Select an address'),
    'ui.orders.select_customer': _ui_tr('Select Customer'),
    'ui.orders.select_customer_first': _ui_tr('Select a customer first', 'Avval mijozni tanlang', 'Сначала выберите клиента'),
    'ui.orders.select_payment_method': _ui_tr('Select a payment method', "To'lov usulini tanlang", 'Выберите способ оплаты'),
    'ui.orders.select_product': _ui_tr('Select product'),
    'ui.orders.select_status_required': _ui_tr('Please select a status'),
    'ui.orders.start_date': _ui_tr('Start date', 'Boshlanish sanasi', 'Дата начала'),
    'ui.orders.status': _ui_tr('Status', 'Holat', 'Статус'),
    'ui.orders.status_update_failed': _ui_tr('Failed to update order status'),
    'ui.orders.status_updated_success': _ui_tr('Order status updated successfully'),
    'ui.orders.time': _ui_tr('Time', 'Vaqt', 'Время'),
    'ui.orders.timeline_amount': _ui_tr('Amount'),
    'ui.orders.timeline_notes': _ui_tr('Notes'),
    'ui.orders.timeline_timestamp': _ui_tr('Timestamp'),
    'ui.orders.timeline_type': _ui_tr('Type'),
    'ui.orders.total_amount': _ui_tr('Total Amount', 'Jami summa', 'Общая сумма'),
    'ui.orders.total_orders': _ui_tr('Total Orders', 'Jami buyurtmalar', 'Всего заказов'),
    'ui.orders.total_price': _ui_tr('Total'),
    'ui.orders.total_revenue': _ui_tr('Total Revenue', 'Jami tushum', 'Общая выручка'),
    'ui.orders.transaction_status': _ui_tr('Status'),
    'ui.orders.transaction_type': _ui_tr('Type'),
    'ui.orders.unit_price': _ui_tr('Unit Price', 'Birlik narxi', 'Цена за единицу'),
    'ui.orders.update_order_status': _ui_tr('Update Order Status', 'Buyurtma holatini yangilash', 'Обновить статус заказа'),
    'ui.orders.update_status': _ui_tr('Update Status', 'Holatni yangilash', 'Обновить статус'),
    'ui.orders.view_details': _ui_tr('View Details', "Batafsil ko'rish", 'Посмотреть детали'),
    # ---- Admin order-edit feature (Edit Items modal + Order Changes history) ----
    'ui.orders.edit_items': _ui_tr('Edit Items', 'Mahsulotlarni tahrirlash', 'Редактировать товары'),
    'ui.orders.edit_items_hint': _ui_tr(
        'Set the FINAL desired quantity per line. 0 removes a line. Add new rows to insert new line items.',
        'Har bir qator uchun YAKUNIY istalgan miqdorni belgilang. 0 qatorni olib tashlaydi. Yangi qatorlar qo\'shish uchun "Mahsulot qo\'shish" tugmasini bosing.',
        'Укажите ОКОНЧАТЕЛЬНОЕ желаемое количество для каждой позиции. 0 удаляет позицию. Добавьте новые строки, чтобы вставить новые товары.',
    ),
    'ui.orders.edit_reason': _ui_tr('Reason', 'Sabab', 'Причина'),
    'ui.orders.reason_required': _ui_tr('Reason is required', 'Sabab kerak', 'Причина обязательна'),
    'ui.orders.reason_min_length': _ui_tr('Reason must be at least 3 characters', 'Sabab kamida 3 ta belgi bo\'lishi kerak', 'Причина должна быть не менее 3 символов'),
    'ui.orders.reason_placeholder': _ui_tr(
        'Example: customer asked for 2 extra bottles on arrival',
        'Misol: mijoz yetkazib berishda yana 2 ta idish so\'radi',
        'Например: клиент попросил ещё 2 бутыли при доставке',
    ),
    'ui.orders.preview_impacts': _ui_tr('Preview impacts', 'Ta\'sirini ko\'rib chiqish', 'Предпросмотр последствий'),
    'ui.orders.edit_preview_title': _ui_tr('Confirm Order Edit', 'Buyurtma tahririni tasdiqlash', 'Подтвердите редактирование заказа'),
    'ui.orders.edit_preview_failed': _ui_tr('Failed to preview order edit', 'Tahririni oldindan ko\'rishda xatolik', 'Не удалось сформировать предпросмотр'),
    'ui.orders.edit_preview_missing': _ui_tr('Preview the change before applying.', 'Qo\'llashdan oldin o\'zgarishni ko\'rib chiqing.', 'Перед применением посмотрите предпросмотр.'),
    'ui.orders.edit_failed': _ui_tr('Failed to apply order edit', 'Tahririni qo\'llashda xatolik', 'Не удалось применить редактирование'),
    'ui.orders.edit_applied_success': _ui_tr('Order updated successfully', 'Buyurtma muvaffaqiyatli yangilandi', 'Заказ успешно обновлён'),
    'ui.orders.edit_warnings_title': _ui_tr('Order updated with warnings', 'Buyurtma ogohlantirishlar bilan yangilandi', 'Заказ обновлён с предупреждениями'),
    'ui.orders.edit_warnings': _ui_tr('Warnings', 'Ogohlantirishlar', 'Предупреждения'),
    'ui.orders.edit_blocked': _ui_tr('This edit cannot proceed', 'Ushbu tahrir davom etolmaydi', 'Это редактирование невозможно'),
    # The edit previews' accessory reasons (spec 2026-11-18 §6.5 W4/W5, §6.14, §6.20), keyed by the code before the
    # colon of a published `<code>: <names>` reason or warning; `{{names}}` is what follows it. Read through
    # admin_ui/src/utils/orderEditReasons.js; pinned by tests/unit/test_order_van_stock_ui_translations.py.
    'ui.orders.edit_reason.cash_only_needs_cash_order': _ui_tr(
        'These items are sold for cash only, and this order is not paid in cash: {{names}}',
        "Bu mahsulotlar faqat naqd pulga sotiladi, bu buyurtma esa naqd pul bilan to'lanmaydi: {{names}}",  # NATIVE-READ
        'Эти товары продаются только за наличные, а этот заказ оплачивается не наличными: {{names}}',  # NATIVE-READ
    ),
    'ui.orders.edit_reason.cash_only_needs_cash_order_remedy': _ui_tr(
        'Sell them on a separate cash order.',
        'Ularni alohida naqd buyurtma qilib soting.',  # NATIVE-READ
        'Оформите их отдельным заказом за наличные.',  # NATIVE-READ
    ),
    'ui.orders.edit_reason.cash_only_items': _ui_tr(
        'These items are sold for cash only, so this order stays on cash: {{names}}',
        "Bu mahsulotlar faqat naqd pulga sotiladi, shuning uchun buyurtma naqd to'lovda qoladi: {{names}}",  # NATIVE-READ
        'Эти товары продаются только за наличные, поэтому заказ остаётся с оплатой наличными: {{names}}',  # NATIVE-READ
    ),
    'ui.orders.edit_reason.accessory_after_delivery': _ui_tr(
        'Accessories cannot be changed or added after delivery.',
        "Yetkazib berilgandan keyin aksessuarlarni o'zgartirib yoki qo'shib bo'lmaydi.",  # NATIVE-READ
        'После доставки аксессуары нельзя менять или добавлять.',  # NATIVE-READ
    ),
    'ui.orders.edit_reason.stock_unavailable': _ui_tr(
        'Not enough available to sell: {{names}}',
        'Sotish uchun yetarli emas: {{names}}',  # NATIVE-READ
        'Недостаточно в наличии для продажи: {{names}}',  # NATIVE-READ
    ),
    'ui.orders.edit_reason.van_short': _ui_tr(
        "The driver's van does not have enough free units: {{names}}",
        "Haydovchi mashinasida bo'sh dona yetarli emas: {{names}}",  # NATIVE-READ
        'В машине водителя не хватает свободных единиц: {{names}}',  # NATIVE-READ
    ),
    # A held agent order's payment-method change (owner-decisions batch O7): the rail waits for the manager.
    'ui.orders.edit_reason.order_awaiting_staff_approval': _ui_tr(
        "This order waits for a manager's approval on the Order approvals page; its payment method cannot change until then.",
        "Bu buyurtma Buyurtmalarni tasdiqlash sahifasida menejer tasdig'ini kutmoqda; ungacha to'lov usulini o'zgartirib bo'lmaydi.",  # NATIVE-READ
        'Этот заказ ждёт подтверждения менеджера на странице «Подтверждение заказов»; до этого способ оплаты изменить нельзя.',  # NATIVE-READ
    ),
    # A move onto a card rail or a business account refused for the order's address (zone refusal, owner
    # 2026-12-14): `OrderPaymentMethodEditService.preview`'s `order_address_outside_delivery_zone`.
    'ui.orders.edit_reason.order_address_outside_delivery_zone': _ui_tr(
        "This order's address is outside the delivery zone, so it cannot move to a card payment or a business "
        "account. Change the order's address first.",
        "Bu buyurtma manzili yetkazib berish hududidan tashqarida, shuning uchun uni karta to‘loviga yoki biznes "
        "hisobiga o‘tkazib bo‘lmaydi. Avval manzilni o‘zgartiring.",
        'Адрес этого заказа вне зоны доставки, поэтому его нельзя перевести на оплату картой или на бизнес-счёт. '
        'Сначала измените адрес заказа.',
    ),
    # Create Order: the payment menu for these lines is empty because of the lines (`basket_restricted`, spec
    # 2026-11-18 §6.4, the bots' no_rails_basket).
    'ui.orders.no_rails_basket': _ui_tr(
        'No payment method fits all of these items together. Change the items to go on.',
        "Bu mahsulotlarning hammasiga birga mos to'lov usuli yo'q. Davom etish uchun mahsulotlarni o'zgartiring.",  # NATIVE-READ
        'Нет способа оплаты, подходящего для всех этих товаров вместе. Измените товары, чтобы продолжить.',  # NATIVE-READ
    ),
    # The apply's notices carry their amount as an i18next var (owner-decisions batch O5): a row without the
    # placeholder drops the number in every language.
    'ui.orders.edit_prepayment_created': _ui_tr(
        'Prepayment credit of {{amount}} UZS recorded for the customer.',
        "Mijoz uchun {{amount}} UZS oldindan to'lov krediti qayd etildi.",  # NATIVE-READ
        'Клиенту зачислен кредит предоплаты {{amount}} UZS.',  # NATIVE-READ
    ),
    'ui.orders.edit_collect_extra_cash': _ui_tr(
        'Collect {{amount}} UZS extra via Personal Card Payment.',
        "Shaxsiy karta to'lovi orqali qo'shimcha {{amount}} UZS yig'ing.",  # NATIVE-READ
        'Соберите доплату {{amount}} UZS через «Оплата на личную карту».',  # NATIVE-READ
    ),
    'ui.orders.back_to_edit': _ui_tr('Back to edit', 'Tahrirga qaytish', 'Назад к редактированию'),
    'ui.orders.confirm_apply': _ui_tr('Confirm and apply', 'Tasdiqlash va qo\'llash', 'Подтвердить и применить'),
    'ui.orders.total_before': _ui_tr('Total before', 'Eski jami', 'Сумма до'),
    'ui.orders.total_after': _ui_tr('Total after', 'Yangi jami', 'Сумма после'),
    'ui.orders.subtotal_before': _ui_tr('Subtotal before', 'Eski oraliq jami', 'Промежуточная сумма до'),
    'ui.orders.subtotal_after': _ui_tr('Subtotal after', 'Yangi oraliq jami', 'Промежуточная сумма после'),
    # The edit preview's tier discount pair (decision batch 2026-12-02, B6).
    'ui.orders.tier_discount_before': _ui_tr(
        'Tier discount before',
        'Daraja chegirmasi (oldin)',  # NATIVE-READ
        'Скидка уровня (до)',  # NATIVE-READ
    ),
    'ui.orders.tier_discount_after': _ui_tr(
        'Tier discount after',
        'Daraja chegirmasi (keyin)',  # NATIVE-READ
        'Скидка уровня (после)',  # NATIVE-READ
    ),
    'ui.orders.cascade_impact': _ui_tr('Cascade Impact', 'Kaskad ta\'siri', 'Каскадный эффект'),
    'ui.orders.payment_impact': _ui_tr('Payment', 'To\'lov', 'Оплата'),
    'ui.orders.loyalty_impact': _ui_tr('Loyalty', 'Sodiqlik', 'Лояльность'),
    'ui.orders.bottle_impact': _ui_tr('Bottle balance', 'Idish qoldig\'i', 'Баланс тары'),
    'ui.orders.corporate_impact': _ui_tr('Corporate contract', 'Korporativ shartnoma', 'Корпоративный договор'),
    # The edit preview's payment line carries its amount as an i18next var (O5). A card order's credit is its own
    # whole sentence, never an English fragment appended to the cash one.
    'ui.orders.payment_prepayment': _ui_tr(
        'Prepayment credit of {{amount}} UZS will be recorded',
        "{{amount}} UZS oldindan to'lov krediti qayd etiladi",  # NATIVE-READ
        'Будет записан кредит предоплаты {{amount}} UZS',  # NATIVE-READ
    ),
    'ui.orders.payment_prepayment_card': _ui_tr(
        "Prepayment credit of {{amount}} UZS will be recorded (the card payment is not refunded; the credit pays the "
        "customer's next cash orders)",
        "{{amount}} UZS oldindan to'lov krediti qayd etiladi (karta to'lovi qaytarilmaydi; kredit mijozning keyingi "  # NATIVE-READ
        "naqd buyurtmalarini to'laydi)",  # NATIVE-READ
        'Будет записан кредит предоплаты {{amount}} UZS (оплата картой не возвращается; кредит оплатит следующие '  # NATIVE-READ
        'заказы клиента за наличные)',  # NATIVE-READ
    ),
    'ui.orders.payment_extra_cash': _ui_tr(
        'Collect {{amount}} UZS extra in CASH via Personal Card Payment (card will not be re-charged)',
        "Shaxsiy karta to'lovi orqali qo'shimcha {{amount}} UZS NAQD yig'ing (karta qayta yechilmaydi)",  # NATIVE-READ
        'Соберите доплату {{amount}} UZS НАЛИЧНЫМИ через «Оплата на личную карту» (карта повторно не списывается)',  # NATIVE-READ
    ),
    'ui.orders.payment_totals_only': _ui_tr('Totals updated; no payment change', 'Jami yangilandi; to\'lov o\'zgarmadi', 'Итоги обновлены; оплата не изменилась'),
    'ui.orders.payment_from_balance': _ui_tr(
        "Paid from the customer's balance",
        'Mijoz balansidan to\'landi',  # NATIVE-READ
        'Оплачено с баланса клиента',  # NATIVE-READ
    ),
    # The edit preview's balance line when the edit spends nothing (owner-decisions batch O15): what it hands back
    # net (`balance_gained`), else that the balance does not move. Never "Paid from the customer's balance: 0".
    'ui.orders.payment_returned_to_balance': _ui_tr(
        "Returned to the customer's balance",
        'Mijoz balansiga qaytarildi',  # NATIVE-READ
        'Возвращено на баланс клиента',  # NATIVE-READ
    ),
    'ui.orders.payment_balance_unchanged': _ui_tr(
        "The customer's balance does not change",
        "Mijoz balansi o'zgarmaydi",  # NATIVE-READ
        'Баланс клиента не меняется',  # NATIVE-READ
    ),
    'ui.orders.payment_collect_on_delivery': _ui_tr(
        'collect on delivery',
        'yetkazib berishda yig\'iladi',  # NATIVE-READ
        'получить при доставке',  # NATIVE-READ
    ),
    'ui.orders.loyalty_change': _ui_tr(
        '{{old}} AquaCoins → {{new}} AquaCoins',
        '{{old}} AquaCoins → {{new}} AquaCoins',  # NATIVE-READ
        '{{old}} AquaCoins → {{new}} AquaCoins',  # NATIVE-READ
    ),
    'ui.orders.no_bottle_change': _ui_tr('No bottle balance change', 'Idish qoldig\'i o\'zgarmaydi', 'Баланс тары не изменяется'),
    'ui.orders.no_corporate_change': _ui_tr('No corporate ledger change', 'Korporativ buxgalteriya o\'zgarmaydi', 'Корпоративная книга не изменяется'),
    'ui.orders.corporate_manual': _ui_tr(
        'Finance must reconcile contract ledger manually',
        'Moliya korporativ buxgalteriyani qo\'lda solishtirishi kerak',
        'Финансы должны вручную сверить корпоративную книгу',
    ),
    'ui.orders.corporate_adjusted': _ui_tr(
        'Contract reserve ledger will be adjusted',
        'Shartnoma rezerv buxgalteriyasi tuzatiladi',
        'Резервная книга договора будет скорректирована',
    ),
    'ui.orders.session_will_reopen': _ui_tr(
        "Driver's trip will be reopened",
        'Haydovchi reysi qayta ochiladi',  # NATIVE-READ
        'Рейс водителя будет переоткрыт',  # NATIVE-READ
    ),
    # The edit preview's "Driver trip" row: what the edit changes on the driver's trip (`cascade_summary.trip_effect`).
    'ui.orders.trip_impact': _ui_tr(
        'Driver trip',
        'Haydovchi reysi',  # NATIVE-READ
        'Рейс водителя',  # NATIVE-READ
    ),
    'ui.orders.no_trip_change': _ui_tr(
        "No change on the driver's trip",
        "Haydovchi reysida o'zgarish yo'q",  # NATIVE-READ
        'Рейс водителя не меняется',  # NATIVE-READ
    ),
    'ui.orders.trip_reopen_refused': _ui_tr(
        'The driver has another open trip or rides on one: this edit will be refused until they close or leave it.',
        "Haydovchida boshqa ochiq reys bor yoki u boshqa reysda yuribdi: u uni yopmaguncha yoki undan "  # NATIVE-READ
        "chiqmaguncha bu tahrir rad etiladi.",  # NATIVE-READ
        'У водителя есть другой открытый рейс или он едет в чужом рейсе: правка будет отклонена, '  # NATIVE-READ
        'пока он его не закроет или не выйдет из него.',  # NATIVE-READ
    ),
    # ---- Collected-cash admin edit ----
    'ui.orders.edit_collected_cash': _ui_tr(
        'Edit collected cash',
        "Yig'ilgan summani tahrirlash",
        'Изменить собранную сумму',
    ),
    'ui.orders.collected_cash_confirm': _ui_tr(
        'Confirm cash correction',
        'Tuzatishni tasdiqlang',
        'Подтвердите корректировку',
    ),
    'ui.orders.collected_cash_hint': _ui_tr(
        'Enter the actual cash the driver collected. Any surplus over the order total becomes the customer\'s prepaid credit.',
        'Haydovchi yig\'gan haqiqiy summani kiriting. Buyurtma summasidan ortig\'i mijozning oldindan to\'lovi bo\'ladi.',
        'Введите фактически собранную курьером сумму. Излишек сверх суммы заказа станет предоплатой клиента.',
    ),
    'ui.orders.new_collected_amount': _ui_tr(
        'Actual collected amount',
        'Haqiqiy yig\'ilgan summa',
        'Фактически собранная сумма',
    ),
    'ui.orders.collected_cash_reason': _ui_tr('Reason', 'Sabab', 'Причина'),
    'ui.orders.collected_cash_amount_required': _ui_tr('Enter the collected amount', 'Summani kiriting', 'Введите сумму'),
    'ui.orders.collected_cash_reason_required': _ui_tr('Reason (min 5 chars) is required', 'Sabab (kamida 5 belgi) kerak', 'Требуется причина (мин. 5 симв.)'),
    'ui.orders.cash_session_will_reopen': _ui_tr('Driver session reopen', 'Haydovchi sessiyasi qayta ochiladi', 'Переоткрытие сессии курьера'),
    'ui.orders.preview_impact': _ui_tr('Preview impact', "Ko'rib chiqish", 'Предпросмотр'),
    'ui.orders.applied_to_order': _ui_tr(
        'Applied to this order',
        'Shu buyurtmaga hisoblandi',
        'Зачтено в этот заказ',
    ),
    'ui.orders.projected_outstanding': _ui_tr(
        'Order still unpaid',
        "Buyurtma bo'yicha qoldiq",
        'Остаток по заказу',
    ),
    'ui.orders.customer_credit': _ui_tr(
        'Customer credit change',
        "Mijoz krediti o'zgarishi",
        'Изменение кредита клиента',
    ),
    'ui.orders.apply_correction': _ui_tr('Apply correction', "Qo'llash", 'Применить'),
    'ui.orders.collected_cash_updated': _ui_tr(
        'Collected cash updated',
        'Yig\'ilgan summa yangilandi',
        'Собранная сумма обновлена',
    ),
    'ui.orders.collected_cash_failed': _ui_tr(
        'Failed to update collected cash',
        'Summani yangilab bo\'lmadi',
        'Не удалось обновить сумму',
    ),
    'ui.orders.collected_cash_warnings': _ui_tr(
        'Please note',
        "E'tibor bering",
        'Обратите внимание',
    ),
    'ui.orders.bottles': _ui_tr('bottles', 'idishlar', 'бутыли'),
    # Order Changes (history) section
    'ui.orders.order_changes': _ui_tr('Order Changes', 'Buyurtma o\'zgarishlari', 'Изменения заказа'),
    'ui.orders.no_edit_history': _ui_tr(
        'No admin edits recorded for this order',
        'Ushbu buyurtma uchun admin tahrirlari yo\'q',
        'Для этого заказа нет правок администратора',
    ),
    'ui.orders.edited_at': _ui_tr('When', 'Vaqti', 'Когда'),
    'ui.orders.edited_by': _ui_tr('By', 'Kim tomonidan', 'Кем'),
    'ui.orders.edit_post_delivery': _ui_tr('Post-delivery', 'Yetkazib berilgandan keyin', 'После доставки'),
    'ui.orders.items_before': _ui_tr('Items before', 'Oldingi mahsulotlar', 'Товары до'),
    'ui.orders.items_after': _ui_tr('Items after', 'Yangi mahsulotlar', 'Товары после'),
    'ui.orders.totals_before': _ui_tr('Totals before', 'Eski jami', 'Итоги до'),
    'ui.orders.totals_after': _ui_tr('Totals after', 'Yangi jami', 'Итоги после'),
    # ---- Delivery schedule: Create Order picker, list column, detail row ----
    # Rendered since the scheduled-orders feature (2026-08-19) but never seeded, so a ru/uz admin
    # read English. Pinned by tests/unit/test_order_reschedule_ui_translations.py.
    'ui.orders.delivery_schedule': _ui_tr('Delivery schedule', 'Yetkazib berish vaqti', 'Дата и время доставки'),
    'ui.orders.awaiting_release': _ui_tr('Scheduled', 'Rejalashtirilgan', 'Запланировано'),
    'ui.orders.deliver_asap': _ui_tr(
        'Deliver as soon as possible',
        'Imkon qadar tezroq yetkazish',
        'Доставить как можно скорее',
    ),
    'ui.orders.window_between': _ui_tr('{{start}}–{{end}}', '{{start}}–{{end}}', '{{start}}–{{end}}'),
    'ui.orders.window_until': _ui_tr('Before {{end}}', '{{end}} gacha', 'До {{end}}'),
    'ui.orders.window_after': _ui_tr('After {{start}}', '{{start}} dan keyin', 'После {{start}}'),
    'ui.orders.window_anytime': _ui_tr('Anytime', 'Istalgan vaqtda', 'В любое время'),
    'ui.orders.window_morning': _ui_tr('Morning', 'Ertalab', 'Утро'),
    'ui.orders.window_afternoon': _ui_tr('Afternoon', 'Kunduzi', 'День'),
    'ui.orders.window_evening': _ui_tr('Evening', 'Kechqurun', 'Вечер'),
    'ui.orders.window_custom': _ui_tr('Custom', 'Boshqa vaqt', 'Своё время'),
    'ui.orders.window_from_any': _ui_tr('From (any)', 'Dan (istalgan)', 'С (любое)'),
    'ui.orders.window_to_any': _ui_tr('To (any)', 'Gacha (istalgan)', 'До (любое)'),
    # ---- Reschedule modal + detail row (docs/superpowers/specs/2026-09-23-admin-order-reschedule-design.md §6) ----
    'ui.orders.delivery_status': _ui_tr('Delivery status', 'Yetkazib berish holati', 'Статус доставки'),
    'ui.orders.reschedule': _ui_tr('Reschedule', "Ko'chirish", 'Перенести'),
    'ui.orders.reschedule_title': _ui_tr('Reschedule delivery', "Yetkazib berishni ko'chirish", 'Перенос доставки'),
    'ui.orders.reschedule_reason': _ui_tr('Reason (optional)', 'Sabab (ixtiyoriy)', 'Причина (необязательно)'),
    'ui.orders.reschedule_reason_placeholder': _ui_tr(
        'Staff only — never shown to the customer',
        "Faqat xodimlar uchun — mijozga ko'rsatilmaydi",
        'Только для сотрудников — клиенту не показывается',
    ),
    'ui.orders.reschedule_notifies_customer_telegram': _ui_tr(
        'The customer will be notified of the new date in Telegram.',
        'Mijozga yangi sana haqida Telegram orqali xabar yuboriladi.',
        'Клиент получит уведомление о новой дате в Telegram.',
    ),
    'ui.orders.reschedule_notifies_customer_email': _ui_tr(
        'The customer will be notified of the new date by email.',
        'Mijozga yangi sana haqida elektron pochta orqali xabar yuboriladi.',
        'Клиент получит уведомление о новой дате по электронной почте.',
    ),
    'ui.orders.reschedule_customer_unreachable': _ui_tr(
        "The customer can't be notified automatically — tell them yourself.",
        "Mijozga avtomatik xabar yuborib bo'lmaydi — unga o'zingiz ayting.",
        'Клиента нельзя уведомить автоматически — сообщите ему сами.',
    ),
    'ui.orders.reschedule_driver_loses_stop': _ui_tr(
        'Driver {{name}} will lose this stop.',
        "Haydovchi {{name}} bu manzilni marshrutidan yo'qotadi.",
        'Курьер {{name}} лишится этой точки маршрута.',
    ),
    'ui.orders.reschedule_success': _ui_tr('Delivery rescheduled', "Yetkazib berish ko'chirildi", 'Доставка перенесена'),
    'ui.orders.reschedule_error.ORDER_NOT_RESCHEDULABLE': _ui_tr(
        'This order is delivered, cancelled or returned, so it can no longer be rescheduled.',
        "Bu buyurtma yetkazilgan, bekor qilingan yoki qaytarilgan, shuning uchun uni endi ko'chirib bo'lmaydi.",
        'Этот заказ доставлен, отменён или возвращён, поэтому перенести его уже нельзя.',
    ),
    'ui.orders.reschedule_error.DELIVERY_NOT_RESCHEDULABLE': _ui_tr(
        "This order's delivery is already delivered, cancelled or returned, so it can't be rescheduled.",
        "Bu buyurtmaning yetkazib berilishi allaqachon yakunlangan, bekor qilingan yoki qaytarilgan, "
        "shuning uchun uni ko'chirib bo'lmaydi.",
        'Доставка этого заказа уже выполнена, отменена или возвращена, поэтому перенести её нельзя.',
    ),
    'ui.orders.reschedule_error.DELIVERY_DATE_REQUIRED': _ui_tr(
        'Pick a delivery date: this order has already been released to drivers.',
        'Yetkazib berish sanasini tanlang: bu buyurtma haydovchilarga allaqachon chiqarilgan.',
        'Выберите дату доставки: этот заказ уже передан курьерам.',
    ),
    'ui.orders.reschedule_error.ORDER_RESCHEDULE_PAST_CONTRACT_END': _ui_tr(
        "The customer's contract ends before that date. Pick an earlier date.",
        'Mijozning shartnomasi bu sanadan oldin tugaydi. Oldinroq sanani tanlang.',
        'Договор клиента заканчивается раньше этой даты. Выберите более раннюю дату.',
    ),
    # R24 (owner, 2026-09-24): DeliveryStatusHistory.reason is String(100).
    'ui.orders.reschedule_error.ORDER_RESCHEDULE_REASON_TOO_LONG': _ui_tr(
        'The reason can be at most 100 characters.',
        "Sabab ko'pi bilan 100 belgidan iborat bo'lishi mumkin.",
        'Причина — не более 100 символов.',
    ),
    # ---- A failed delivery awaits a new date (docs/superpowers/specs/2026-09-25-failed-delivery-awaits-new-date-design.md) ----
    # Pinned by tests/unit/test_order_awaiting_new_date_ui_translations.py and
    # tests/unit/test_order_reschedule_ui_translations.py.
    # F10: OrderScheduleService.reschedule owns the date and window rule and refuses with these.
    'ui.orders.reschedule_error.ORDER_RESCHEDULE_DATE_IN_PAST': _ui_tr(
        'That date has already passed. Pick today or a later day.',
        "Bu sana allaqachon o'tib ketgan. Bugungi yoki undan keyingi kunni tanlang.",
        'Эта дата уже прошла. Выберите сегодняшний или более поздний день.',
    ),
    'ui.orders.reschedule_error.ORDER_RESCHEDULE_BEYOND_HORIZON': _ui_tr(
        'That date is too far ahead. Pick a day the calendar offers.',
        'Bu sana juda uzoqda. Kalendarda taklif qilingan kunlardan birini tanlang.',
        'Эта дата слишком далеко. Выберите день, который предлагает календарь.',
    ),
    'ui.orders.reschedule_error.ORDER_RESCHEDULE_WINDOW_INVALID': _ui_tr(
        'The delivery window must start before it ends.',
        "Yetkazib berish vaqt oralig'i tugashidan oldin boshlanishi kerak.",
        'Интервал доставки должен начинаться раньше, чем заканчивается.',
    ),
    'ui.orders.reschedule_error.ORDER_RESCHEDULE_WINDOW_PASSED': _ui_tr(
        'That delivery window has already ended today. Pick a later window or another day.',
        "Bu yetkazib berish vaqt oralig'i bugun allaqachon tugagan. Keyinroq oraliqni yoki boshqa kunni tanlang.",
        'Этот интервал доставки сегодня уже закончился. Выберите более поздний интервал или другой день.',
    ),
    # F11's same-day Save, refused under the lock: an operator re-dated the delivery after the
    # modal read it.
    'ui.orders.reschedule_error.STAFF_DELIVERY_NOT_REDISPATCHABLE': _ui_tr(
        'Someone already gave this delivery a new date. Close and reopen to see it.',
        "Bu yetkazib berishga kimdir allaqachon yangi sana belgilagan. Ko'rish uchun oynani yopib, qayta oching.",
        'Кто-то уже назначил этой доставке новую дату. Закройте окно и откройте снова, чтобы её увидеть.',
    ),
    # Zone refusal (owner 2026-12-14, decision 5): an out-of-zone order is never rescheduled.
    'ui.orders.reschedule_error.ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE': _ui_tr(
        "This order's address is outside the delivery zone. Change the order's address first, then reschedule.",
        'Bu buyurtma manzili hududdan tashqarida. Avval manzilni o‘zgartiring, keyin sanani ko‘chiring.',
        'Адрес заказа вне зоны доставки. Сначала измените адрес, затем переносите.',
    ),
    # Admin order address change (docs/superpowers/specs/2026-10-18-admin-order-address-change-design.md).
    'ui.orders.delivery_address': _ui_tr(
        'Delivery address',
        'Yetkazib berish manzili',
        'Адрес доставки',
    ),
    'ui.orders.address_default': _ui_tr(
        'Default',
        'Standart',
        'По умолчанию',
    ),
    'ui.orders.change_address': _ui_tr(
        'Change address',
        "Manzilni o'zgartirish",
        'Изменить адрес',
    ),
    'ui.orders.change_address_title': _ui_tr(
        'Change delivery address',
        "Yetkazib berish manzilini o'zgartirish",
        'Изменить адрес доставки',
    ),
    'ui.orders.change_address_select': _ui_tr(
        'New address',
        'Yangi manzil',
        'Новый адрес',
    ),
    'ui.orders.change_address_note': _ui_tr(
        'Note (optional)',
        'Izoh (ixtiyoriy)',
        'Примечание (необязательно)',
    ),
    'ui.orders.change_address_success': _ui_tr(
        'Delivery address changed',
        "Yetkazib berish manzili o'zgartirildi",
        'Адрес доставки изменён',
    ),
    'ui.orders.change_address_driver_notice': _ui_tr(
        'Driver {{name}} will get the new address in the staff bot.',
        'Haydovchi {{name}} yangi manzilni xodimlar botida oladi.',
        'Курьер {{name}} получит новый адрес в боте для сотрудников.',
    ),
    'ui.orders.change_address_agent_warning': _ui_tr(
        'This order will count for {{newBranch}} (agent {{newAgent}}) instead of {{oldBranch}} (agent {{oldAgent}}). Commission stays with the agent who placed the order.',
        "Bu buyurtma {{oldBranch}} (agent {{oldAgent}}) o'rniga {{newBranch}} (agent {{newAgent}}) hisobiga yoziladi. Komissiya buyurtmani joylashtirgan agentda qoladi.",
        'Этот заказ будет засчитан филиалу {{newBranch}} (агент {{newAgent}}) вместо {{oldBranch}} (агент {{oldAgent}}). Комиссия остаётся у агента, оформившего заказ.',
    ),
    'ui.orders.change_address_no_branch': _ui_tr(
        'no branch',
        'filialsiz',
        'без филиала',
    ),
    'ui.orders.change_address_none_pickable': _ui_tr(
        'No other saved address can be picked. Add one on the Users page, then come back.',
        "Boshqa saqlangan manzilni tanlab bo'lmaydi. Foydalanuvchilar sahifasida manzil qo'shing va qayting.",
        'Другой сохранённый адрес выбрать нельзя. Добавьте адрес на странице «Пользователи» и вернитесь.',
    ),
    'ui.orders.change_address_reason_current': _ui_tr(
        'Current address',
        'Joriy manzil',
        'Текущий адрес',
    ),
    'ui.orders.change_address_reason_no_pin': _ui_tr(
        'No map pin',
        "Xaritada belgisi yo'q",
        'Нет метки на карте',
    ),
    'ui.orders.change_address_reason_outside_zone': _ui_tr(
        'Outside the delivery area',
        'Yetkazib berish hududidan tashqarida',
        'Вне зоны доставки',
    ),
    # The admin flag of a zone-held order (`delivery_zone_hold`, `?zone_hold=true`; zone refusal, owner 2026-12-14):
    # the status-cell tag, the list toggle, and the order drawer's alert.
    'ui.orders.zone_hold_tag': _ui_tr(
        'Outside delivery zone',
        'Yetkazib berish hududidan tashqarida',
        'Вне зоны доставки',
    ),
    'ui.orders.zone_hold_only': _ui_tr(
        'Outside delivery zone',
        'Hududdan tashqarida',
        'Вне зоны доставки',
    ),
    'ui.orders.zone_hold_alert': _ui_tr(
        "This order's address is outside the delivery zone or has no map pin, so it will not be confirmed or sent "
        "to drivers. Change the order's address to one inside the zone, or cancel the order.",
        'Bu buyurtma manzili yetkazib berish hududidan tashqarida yoki xaritada belgilanmagan, shuning uchun u '
        'tasdiqlanmaydi va haydovchilarga yuborilmaydi. Manzilni hudud ichidagisiga o‘zgartiring yoki buyurtmani '
        'bekor qiling.',
        'Адрес этого заказа вне зоны доставки или без метки на карте, поэтому заказ не будет подтверждён и передан '
        'водителям. Измените адрес на адрес в зоне или отмените заказ.',
    ),
    'ui.orders.change_address_reason_cod_capped': _ui_tr(
        'Cash limit reached at this place',
        'Bu joyda naqd pul limiti tugagan',
        'Лимит наличных по этому месту исчерпан',
    ),
    'ui.orders.change_address_reason_self_decision': _ui_tr(
        'Moves your own pay',
        "O'z maoshingizga ta'sir qiladi",
        'Затрагивает вашу собственную оплату',
    ),
    # Contract ↔ address binding (spec 2026-12-07 §4): a move between contracts re-prices the order.
    'ui.orders.change_address_reason_address_other_contract': _ui_tr(
        'Another company contract',
        'Boshqa kompaniya shartnomasi',
        'Другой договор компании',
    ),
    'ui.orders.change_address_reason_paid_price_change': _ui_tr(
        'Paid order: the price would change',
        "To'langan buyurtma: narx o'zgarib qoladi",
        'Оплаченный заказ: цена изменится',
    ),
    'ui.orders.change_address_effect': _ui_tr(
        'New total {{total}} · paid by {{method}}',
        "Yangi jami {{total}} · to'lov: {{method}}",
        'Новая сумма {{total}} · оплата: {{method}}',
    ),
    'ui.orders.change_address_method_cash': _ui_tr('cash', 'naqd', 'наличными'),
    'ui.orders.change_address_method_business_account': _ui_tr(
        'bank transfer', "bank o'tkazmasi", 'банковский перевод',
    ),
    'ui.orders.change_address_method_click': _ui_tr('Click', 'Click', 'Click'),
    'ui.orders.change_address_error_locked': _ui_tr(
        'This order can no longer change its address.',
        "Bu buyurtmaning manzilini endi o'zgartirib bo'lmaydi.",
        'Адрес этого заказа больше нельзя изменить.',
    ),
    'ui.orders.change_address_error_invalid': _ui_tr(
        'This address does not belong to the customer.',
        'Bu manzil mijozga tegishli emas.',
        'Этот адрес не принадлежит клиенту.',
    ),
    'ui.orders.history_address_change': _ui_tr(
        'Address: {{before}} → {{after}}',
        'Manzil: {{before}} → {{after}}',
        'Адрес: {{before}} → {{after}}',
    ),
    'ui.orders.history_branch_change': _ui_tr(
        'Branch: {{before}} → {{after}}',
        'Filial: {{before}} → {{after}}',
        'Филиал: {{before}} → {{after}}',
    ),
    # The duplicate-address guard's pin move (OrderEditHistory.diff.pin_moved_m), one line under the address change.
    'ui.orders.history_pin_moved': _ui_tr(
        'Pin moved ~{{distance}} m',
        'Nuqta ~{{distance}} m ko‘chirildi',
        'Точка перенесена на ~{{distance}} м',
    ),
    # F6: the cancel/return confirmation and the Update Status modal.
    'ui.orders.awaiting_new_date_notice': _ui_tr(
        "This order's delivery failed and is waiting for a new date.",
        "Bu buyurtmani yetkazib berib bo'lmadi, u yangi sanani kutmoqda.",
        'Доставка этого заказа не удалась, заказ ждёт новую дату.',
    ),
    'ui.orders.reschedule_instead': _ui_tr('Reschedule instead', "Buning o'rniga ko'chirish", 'Лучше перенести'),
    'ui.orders.reason_internal_label': _ui_tr(
        'Reason (internal, not shown to the customer)',
        "Sabab (ichki, mijozga ko'rsatilmaydi)",
        'Причина (внутренняя, клиенту не показывается)',
    ),
    'ui.orders.notes_customer_visible': _ui_tr(
        'Note to the customer (optional)',
        'Mijoz uchun izoh (ixtiyoriy)',
        'Комментарий для клиента (необязательно)',
    ),
    'ui.orders.return_order_title': _ui_tr(
        'Mark order as returned',
        'Buyurtmani qaytarilgan deb belgilash',
        'Отметить заказ как возвращённый',
    ),
    'ui.orders.return_order_confirm': _ui_tr(
        'Mark order {{number}} as returned?',
        '{{number}} buyurtmasi qaytarilgan deb belgilansinmi?',
        'Отметить заказ {{number}} как возвращённый?',
    ),
    'ui.orders.mark_returned': _ui_tr('Mark as returned', 'Qaytarilgan deb belgilash', 'Отметить как возвращённый'),
    # F18 and F6: PUT /admin/orders/<id>/status refusals, by `data.error_code`.
    'ui.orders.status_error.ORDER_AWAITING_NEW_DATE': _ui_tr(
        "This order's delivery failed and is waiting for a new date. Reschedule it before moving it forward.",
        "Bu buyurtmani yetkazib berib bo'lmadi, u yangi sanani kutmoqda. "
        "Keyingi bosqichga o'tkazishdan oldin uni boshqa sanaga ko'chiring.",
        'Доставка этого заказа не удалась, заказ ждёт новую дату. Перенесите его, прежде чем двигать дальше.',
    ),
    'ui.orders.status_error.ADMIN_REASON_REQUIRED': _ui_tr(
        'Enter a reason for cancelling or returning this order.',
        'Buyurtmani bekor qilish yoki qaytarish sababini kiriting.',
        'Укажите причину отмены или возврата заказа.',
    ),
    # OrderStatusHistory.reason is String(100), like the DeliveryStatusHistory column above.
    'ui.orders.status_error.ADMIN_REASON_TOO_LONG': _ui_tr(
        'The reason can be at most 100 characters.',
        "Sabab ko'pi bilan 100 belgidan iborat bo'lishi mumkin.",
        'Причина — не более 100 символов.',
    ),
    # F8: the Alerts tag on the list row and the detail, and the list filter. The same wording as
    # the staff-bot alert (Task 12) and the dispatch map pin (Task 19).
    'ui.orders.delivery_failed_needs_new_date': _ui_tr(
        'Delivery failed: needs a new date',
        'Yetkazib berilmadi: yangi sana kerak',
        'Доставка не удалась: нужна новая дата',
    ),
    # Quoted, in each language, by the staff-bot alert's admin hint
    # (staff.notification.delivery_failed_admin_hint). tests/staff_bot/test_webhook_delivery_failed.py
    # holds the two together: reword both or neither.
    'ui.orders.delivery_failed_only': _ui_tr('Delivery failed', 'Yetkazib berilmadi', 'Доставка не удалась'),
    # C14 (sales-agent compensation spec §6.6): the tag beside an agent's held same-day order, and
    # the reviewers' link to the approval queue. Pinned by
    # tests/unit/test_admin_ui_payload_fixture_contracts.py.
    'ui.orders.awaiting_staff_approval': _ui_tr(
        'Awaiting manager approval', "Menejer tasdig'ini kutmoqda", 'Ждёт одобрения менеджера',
    ),
    'ui.orders.open_order_approvals': _ui_tr(
        'Open order approvals', 'Tasdiqlash navbatini ochish', 'Открыть одобрение заказов',
    ),
    # F19: the latest admin cancel or return, in the admin order detail only.
    'ui.orders.closing_reason': _ui_tr(
        'Internal reason: {{reason}}',
        'Ichki sabab: {{reason}}',
        'Внутренняя причина: {{reason}}',
    ),
}

ADMIN_UI_PRODUCT_TRANSLATIONS = {
    'ui.common.archive': _ui_tr('Archive', 'Arxivlash', 'Архивировать'),
    'ui.common.disabled': _ui_tr('Disabled', "O'chirilgan", 'Отключено'),
    'ui.common.enabled': _ui_tr('Enabled', 'Yoqilgan', 'Включено'),
    'ui.common.failed': _ui_tr('Failed', 'Muvaffaqiyatsiz', 'Неудачно'),
    'ui.products.actions': _ui_tr('Actions', 'Amallar', 'Действия'),
    'ui.products.add_marking_codes': _ui_tr('Add Marking Codes', "Markirovka kodlarini qo'shish", 'Добавить коды маркировки'),
    'ui.products.add_new_product': _ui_tr('Add New Product', "Yangi mahsulot qo'shish", 'Добавить новый товар'),
    'ui.products.add_product': _ui_tr('Add Product', "Mahsulot qo'shish", 'Добавить товар'),
    'ui.products.archive': _ui_tr('Archive'),
    'ui.products.archive_marking_code': _ui_tr('Archive marking code'),
    'ui.products.archived': _ui_tr('Archived', 'Arxivlangan', 'Архивировано'),
    'ui.products.available': _ui_tr('Available', 'Mavjud', 'Доступно'),
    'ui.products.available_codes': _ui_tr('Available codes', 'Mavjud kodlar', 'Доступные коды'),
    'ui.products.barcode': _ui_tr('Barcode', 'Shtrix-kod', 'Штрихкод'),
    'ui.products.category': _ui_tr('Category', 'Kategoriya', 'Категория'),
    'ui.products.category_label': _ui_tr('Category'),
    'ui.products.category_placeholder': _ui_tr('Select category'),
    'ui.products.category_required': _ui_tr('Category is required'),
    'ui.products.close': _ui_tr('Close', 'Yopish', 'Закрыть'),
    'ui.products.counted_on_bottle_trip': _ui_tr(
        "Counted on the driver's trip",
        "Haydovchi reysida hisoblanadi",  # NATIVE-READ
        'Учитывается в рейсе водителя',  # NATIVE-READ
    ),
    'ui.products.counted_on_bottle_trip_help': _ui_tr(
        "Drivers type this product's load and return on their trip. Change it only when every trip is closed.",
        "Haydovchilar bu mahsulotning yuklangan va qaytgan sonini reysda kiritadi. "  # NATIVE-READ
        "Faqat barcha reyslar yopilganda o'zgartiring.",
        'Водители вводят загрузку и возврат этого товара в рейсе. '  # NATIVE-READ
        'Меняйте только когда все рейсы закрыты.',
    ),
    'ui.products.on_driver_trip_locked_help': _ui_tr(
        'A returnable bottle is always counted on the trip.',
        'Qaytariladigan idish har doim reysda hisoblanadi.',  # NATIVE-READ
        'Возвратная бутыль всегда учитывается в рейсе.',  # NATIVE-READ
    ),
    'ui.products.create_failed': _ui_tr('Failed to create product'),
    'ui.products.create_marking_codes': _ui_tr('Create Codes'),
    'ui.products.create_product': _ui_tr('Create Product', 'Mahsulot yaratish', 'Создать товар'),
    'ui.products.created': _ui_tr('Created', 'Yaratilgan', 'Создано'),
    'ui.products.created_success': _ui_tr('Product created successfully'),
    'ui.products.delete': _ui_tr('Delete'),
    'ui.products.delete_failed': _ui_tr('Failed to delete product'),
    'ui.products.delete_product': _ui_tr('Delete Product'),
    'ui.products.delete_product_confirm': _ui_tr('Delete product'),
    'ui.products.delete_product_title': _ui_tr('Delete product'),
    'ui.products.deleted_success': _ui_tr('Product deleted successfully'),
    'ui.products.description': _ui_tr('Description', 'Tavsif', 'Описание'),
    'ui.products.description_en': _ui_tr('Description (EN)'),
    'ui.products.description_label': _ui_tr('Description'),
    'ui.products.description_placeholder': _ui_tr('Description'),
    'ui.products.description_ru': _ui_tr('Description (RU)'),
    'ui.products.edit': _ui_tr('Edit'),
    'ui.products.edit_marking_code': _ui_tr('Edit Marking Code', 'Markirovka kodini tahrirlash', 'Редактировать код маркировки'),
    'ui.products.edit_product': _ui_tr('Edit Product', 'Mahsulotni tahrirlash', 'Редактировать товар'),
    'ui.products.edit_product_title': _ui_tr('Edit Product'),
    'ui.products.error.accessory_returnable': _ui_tr(
        'An accessory cannot track returnable bottles.',
        'Aksessuar qaytariladigan idishni hisobga olmaydi.',  # NATIVE-READ
        'Аксессуар не учитывает возвратную тару.',  # NATIVE-READ
    ),
    'ui.products.error.counted_twice': _ui_tr(
        'An accessory is counted on the van, so it cannot also be counted on the driver\'s trip.',
        'Aksessuar mashinada hisoblanadi, shuning uchun uni haydovchi reysida ham hisoblab bo\'lmaydi.',  # NATIVE-READ
        'Аксессуар учитывается в машине, поэтому его нельзя учитывать ещё и в рейсе водителя.',  # NATIVE-READ
    ),
    'ui.products.error.accessory_tryout': _ui_tr(
        'An accessory cannot be a try-out product.',
        'Aksessuar sinov mahsuloti bo\'la olmaydi.',  # NATIVE-READ
        'Аксессуар не может быть пробным товаром.',  # NATIVE-READ
    ),
    'ui.products.error.stock_not_zero': _ui_tr(
        'Set the stock to 0 and close its open orders before moving a product into Accessories. Record a receipt on the Van stock page afterwards.',
        'Mahsulotni Aksessuarlarga o\'tkazishdan oldin qoldiqni 0 qiling va ochiq buyurtmalarini yoping. Keyin Mashina zaxirasi sahifasida kirim kiriting.',  # NATIVE-READ
        'Перед переносом товара в Аксессуары обнулите остаток и закройте его открытые заказы. Затем оформите приход на странице «Запас в машинах».',  # NATIVE-READ
    ),
    'ui.products.error.named_by_reward': _ui_tr(
        'An active free-product reward gives this product away, so it cannot be moved into Accessories. Switch the reward off or give it another product first.',
        'Faol bepul mahsulot mukofoti shu mahsulotni beradi, shuning uchun uni Aksessuarlarga o\'tkazib bo\'lmaydi. Avval mukofotni o\'chiring yoki unga boshqa mahsulot tanlang.',  # NATIVE-READ
        'Этот товар выдаётся по активной награде «бесплатный товар», поэтому его нельзя перенести в Аксессуары. Сначала отключите награду или выберите для неё другой товар.',  # NATIVE-READ
    ),
    'ui.products.error.stock_managed_by_van_stock': _ui_tr(
        'An accessory\'s stock is managed on the Van stock page. Record a receipt, a load or a count there.',
        'Aksessuar qoldig\'i Mashina zaxirasi sahifasida yuritiladi. Kirim, yuklash yoki sanoqni o\'sha yerda kiriting.',  # NATIVE-READ
        'Остаток аксессуара ведётся на странице «Запас в машинах». Оформите приход, загрузку или пересчёт там.',  # NATIVE-READ
    ),
    'ui.products.error.fact_change_blocked.live_subscription': _ui_tr(
        'This product is on an active, paused or trial subscription, so it cannot be made cash only or moved into Accessories.',
        'Bu mahsulot faol, to\'xtatilgan yoki sinov obunasida, shuning uchun uni faqat naqd qilib yoki Aksessuarlarga o\'tkazib bo\'lmaydi.',  # NATIVE-READ
        'Этот товар есть в активной, приостановленной или пробной подписке, поэтому его нельзя сделать «только наличные» или перенести в Аксессуары.',  # NATIVE-READ
    ),
    'ui.products.error.fact_change_blocked.contract_bank_price': _ui_tr(
        'A contract has a bank-transfer price for this product ({{contracts}}), so it cannot be made cash only or moved into Accessories. Clear that price on the contract first.',
        'Shartnomada bu mahsulot uchun bank o\'tkazmasi narxi bor ({{contracts}}), shuning uchun uni faqat naqd qilib yoki Aksessuarlarga o\'tkazib bo\'lmaydi. Avval shartnomadagi o\'sha narxni o\'chiring.',  # NATIVE-READ
        'В договоре есть цена по банковскому переводу для этого товара ({{contracts}}), поэтому его нельзя сделать только за наличные или перенести в Аксессуары. Сначала удалите эту цену в договоре.',  # NATIVE-READ
    ),
    'ui.products.error.fact_change_blocked.contract_prepayment_line': _ui_tr(
        'A contract pays for this product from its prepayment ({{contracts}}), so it cannot be made cash only or moved into Accessories. Turn off prepayment for it on the contract first.',
        'Shartnoma bu mahsulotni oldindan to\'lovdan to\'laydi ({{contracts}}), shuning uchun uni faqat naqd qilib yoki Aksessuarlarga o\'tkazib bo\'lmaydi. Avval shartnomada u uchun oldindan to\'lovni o\'chiring.',  # NATIVE-READ
        'Договор оплачивает этот товар из предоплаты ({{contracts}}), поэтому его нельзя сделать только за наличные или перенести в Аксессуары. Сначала отключите для него предоплату в договоре.',  # NATIVE-READ
    ),
    'ui.products.error.fact_change_blocked.open_non_cash_order': _ui_tr(
        'This product is on an open order that is not paid in cash, so it cannot be made cash only or moved into Accessories.',
        'Bu mahsulot naqd bo\'lmagan ochiq buyurtmada, shuning uchun uni faqat naqd qilib yoki Aksessuarlarga o\'tkazib bo\'lmaydi.',  # NATIVE-READ
        'Этот товар есть в открытом заказе с безналичной оплатой, поэтому его нельзя сделать «только наличные» или перенести в Аксессуары.',  # NATIVE-READ
    ),
    'ui.products.error.fact_change_blocked.pending_price_change': _ui_tr(
        'A scheduled price change holds this product, so it cannot be made cash only or moved into Accessories.',
        'Rejalashtirilgan narx o\'zgarishi bu mahsulotni ushlab turibdi, shuning uchun uni faqat naqd qilib yoki Aksessuarlarga o\'tkazib bo\'lmaydi.',  # NATIVE-READ
        'Этот товар входит в запланированное изменение цен, поэтому его нельзя сделать «только наличные» или перенести в Аксессуары.',  # NATIVE-READ
    ),
    'ui.products.error.fact_change_blocked.fiscalization_off': _ui_tr(
        'Cash only can be switched off only once fiscalization is on for this product.',
        '"Faqat naqd"ni faqat mahsulot uchun fiskalizatsiya yoqilgandan keyin o\'chirish mumkin.',  # NATIVE-READ
        '«Только наличные» можно отключить, только когда для товара включена фискализация.',  # NATIVE-READ
    ),
    'ui.products.export_csv': _ui_tr('Export CSV', 'CSV eksport', 'Экспорт CSV'),
    'ui.products.export_failed': _ui_tr('Export failed'),
    'ui.products.export_products': _ui_tr('Export Products', 'Mahsulotlarni eksport qilish', 'Экспорт товаров'),
    'ui.products.featured_product_label': _ui_tr('Featured Product'),
    'ui.products.filter_by_category': _ui_tr('Filter by category'),
    'ui.products.filter_by_status': _ui_tr('Filter by status'),
    'ui.products.filter_marking_codes': _ui_tr('Filter by status'),
    'ui.products.fiscal_enabled': _ui_tr('Fiscal enabled'),
    'ui.products.fiscal_profile': _ui_tr('Fiscal Profile', 'Fiscal profil', 'Фискальный профиль'),
    'ui.products.fiscalization_enabled': _ui_tr('Fiscalization Enabled', 'Fiskalizatsiya yoqilgan', 'Фискализация включена'),
    'ui.products.fiscalized_products': _ui_tr('Fiscalized Products', 'Fiskal mahsulotlar', 'Фискализируемые товары'),
    'ui.products.image': _ui_tr('Image', 'Rasm', 'Изображение'),
    'ui.products.image_too_large': _ui_tr('Image is too large'),
    'ui.products.image_upload_failed': _ui_tr('Image upload failed'),
    'ui.products.import_csv': _ui_tr('Import CSV', 'CSV import', 'Импорт CSV'),
    'ui.products.in_sales_stock_check': _ui_tr(
        'Sales stock check',
        'Savdo agenti qoldiqni tekshiradi',
        'Агент проверяет остаток',
    ),
    'ui.products.is_tryout_eligible': _ui_tr('Try-out Eligible'),
    'ui.products.low_marking_stock': _ui_tr('Low labels'),
    'ui.products.low_marking_stock_products': _ui_tr('Low Marking-Code Stock', 'Kam markirovka zaxirasi', 'Низкий запас кодов маркировки'),
    'ui.products.low_stock_items': _ui_tr('Low Stock Items', 'Kam qoldiqli mahsulotlar', 'Товары с низким остатком'),
    'ui.products.marked_product': _ui_tr('Marked', 'Markirovkalangan', 'Маркируемый'),
    'ui.products.marking_code': _ui_tr('Marking Code', 'Markirovka kodi', 'Код маркировки'),
    'ui.products.marking_code_import_issues': _ui_tr('CSV import completed with issues'),
    'ui.products.marking_code_required': _ui_tr('Marking code is required'),
    'ui.products.marking_code_status_archived': _ui_tr('Archived', 'Arxivlangan', 'Архивирован'),
    'ui.products.marking_code_status_available': _ui_tr('Available', 'Mavjud', 'Доступен'),
    'ui.products.marking_code_status_available_pre_utilised': _ui_tr('Available (pre-utilised)', 'Mavjud (oldindan faollashtirilgan)', 'Доступен (предв. утилизирован)'),
    'ui.products.marking_code_status_available_unutilised': _ui_tr('Available (not utilised)', 'Mavjud (faollashtirilmagan)', 'Доступен (не утилизирован)'),
    'ui.products.marking_code_status_reserved': _ui_tr('Reserved', 'Band qilingan', 'Зарезервирован'),
    'ui.products.marking_code_status_used': _ui_tr('Used', 'Ishlatilgan', 'Использован'),
    'ui.products.marking_code_threshold': _ui_tr('Low-Stock Threshold'),
    'ui.products.marking_code_update_failed': _ui_tr('Failed to update marking code'),
    'ui.products.marking_code_updated': _ui_tr('Marking code updated successfully'),
    'ui.products.marking_codes': _ui_tr('Marking Codes', 'Markirovka kodlari', 'Коды маркировки'),
    'ui.products.marking_codes_create_failed': _ui_tr('Failed to create marking codes'),
    'ui.products.marking_codes_created': _ui_tr('{{count}} marking codes created'),
    'ui.products.marking_codes_help': _ui_tr('Enter one code per line or comma-separated'),
    'ui.products.marking_codes_import_failed': _ui_tr('Failed to import marking codes'),
    'ui.products.marking_codes_imported': _ui_tr('{{count}} marking codes imported'),
    'ui.products.marking_codes_low_stock_alert': _ui_tr('Marking-code stock is below the operational threshold'),
    'ui.products.marking_codes_required': _ui_tr('Enter at least one code'),
    'ui.products.missing_fiscal_fields': _ui_tr('Fiscal profile is incomplete'),
    'ui.products.no_marking_codes_required': _ui_tr('No labels required'),
    'ui.products.notes': _ui_tr('Notes', 'Izohlar', 'Примечания'),
    'ui.products.only_csv_allowed': _ui_tr('Only CSV files are allowed'),
    'ui.products.only_images_allowed': _ui_tr('Only image files are allowed'),
    'ui.products.overview': _ui_tr('Overview', "Umumiy ko'rinish", 'Обзор'),
    'ui.products.package_code': _ui_tr('Package Code', 'Qadoq kodi', 'Код упаковки'),
    'ui.products.pagination_text': _ui_tr('products'),
    'ui.products.price': _ui_tr('Price', 'Narx', 'Цена'),
    'ui.products.price_label': _ui_tr('Price'),
    'ui.products.price_required': _ui_tr('Price is required'),
    'ui.products.product_basics': _ui_tr('Product Basics', "Mahsulot asosiy ma'lumotlari", 'Основные данные товара'),
    'ui.products.product_details': _ui_tr('Product Details', 'Mahsulot tafsilotlari', 'Детали товара'),
    'ui.products.product_image_label': _ui_tr('Product Image'),
    'ui.products.product_name': _ui_tr('Product', 'Mahsulot', 'Товар'),
    'ui.products.product_name_en': _ui_tr('Product name (EN)'),
    'ui.products.product_name_label': _ui_tr('Product name'),
    'ui.products.product_name_placeholder': _ui_tr('Product name'),
    'ui.products.product_name_required': _ui_tr('Product name is required'),
    'ui.products.product_name_ru': _ui_tr('Product name (RU)'),
    'ui.products.product_operations': _ui_tr('Operational Settings', 'Operatsion sozlamalar', 'Операционные настройки'),
    'ui.products.requires_marking_codes': _ui_tr('Requires Marking Codes', 'Markirovka kodlari talab qilinadi', 'Требуются коды маркировки'),
    'ui.products.reserved': _ui_tr('Reserved', 'Band qilingan', 'Зарезервировано'),
    'ui.products.restore': _ui_tr('Restore', 'Qayta tiklash', 'Восстановить'),
    'ui.products.returnable_bottles_per_unit': _ui_tr(
        'Returnable Bottles Per Unit',
        'Har bir dona uchun qaytariladigan idishlar',  # NATIVE-READ
        'Возвратных бутылей на единицу',  # NATIVE-READ
    ),
    'ui.products.returnable_bottles_per_unit_required': _ui_tr(
        'Must be greater than 0 while this product tracks returnable bottles',
        'Ushbu mahsulot qaytariladigan idishlarni hisobga olar ekan, 0 dan katta bo\'lishi kerak',
        'Должно быть больше 0, пока товар учитывает возвратную тару',
    ),
    'ui.products.sales_stock_check_help': _ui_tr(
        'Agents count this SKU at a visit only while the product is also Active.',
        'Agent bu mahsulotni tashrifda faqat u Faol bo\'lganda hisoblaydi.',
        'Агент считает этот товар на визите, только пока товар активен.',
    ),
    'ui.products.sales_stock_check_tag': _ui_tr('Stock check', 'Qoldiq tekshiruvi', 'Проверка остатка'),
    'ui.products.search_marking_codes': _ui_tr('Search marking codes'),
    'ui.products.search_placeholder': _ui_tr('Search products'),
    'ui.products.select_csv': _ui_tr('Select CSV'),
    'ui.products.select_csv_file': _ui_tr('Select a CSV file first'),
    'ui.products.sku': _ui_tr('SKU', 'SKU', 'SKU'),
    'ui.products.sku_label': _ui_tr('SKU'),
    'ui.products.sku_placeholder': _ui_tr('SKU'),
    'ui.products.sku_required': _ui_tr('SKU is required'),
    'ui.products.spic': _ui_tr('SPIC', 'SPIC', 'SPIC'),
    'ui.products.status': _ui_tr('Status', 'Holat', 'Статус'),
    'ui.products.status_label': _ui_tr('Status'),
    'ui.products.status_placeholder': _ui_tr('Select status'),
    'ui.products.status_required': _ui_tr('Status is required'),
    'ui.products.stock': _ui_tr('Stock', 'Qoldiq', 'Остаток'),
    # An accessory sold beyond what is on hand (owner-decisions O17): the Stock tag reads 0, this line names the excess.
    'ui.products.over_promised': _ui_tr(
        '{{count}} promised beyond stock',
        "Qoldiqdan {{count}} ta ortiq va'da qilingan",  # NATIVE-READ
        'Обещано сверх остатка: {{count}}',  # NATIVE-READ
    ),
    # An accessory's two numbers: the Stock tag is what is left to sell, the line below it where the units on hand are.
    'ui.products.stock_left_to_sell': _ui_tr(
        'left to sell',
        'sotish mumkin',  # NATIVE-READ
        'можно продать',  # NATIVE-READ
    ),
    'ui.products.stock_on_hand': _ui_tr(
        '{{n}} on hand: warehouse {{warehouse}}, vans {{vans}}',
        'Jami {{n}}: omborda {{warehouse}}, mashinalarda {{vans}}',  # NATIVE-READ
        'Всего {{n}}: на складе {{warehouse}}, в машинах {{vans}}',  # NATIVE-READ
    ),
    'ui.products.stock_on_hand_moving': _ui_tr(
        '{{n}} on hand: warehouse {{warehouse}}, vans {{vans}}, between vans {{moving}}',
        "Jami {{n}}: omborda {{warehouse}}, mashinalarda {{vans}}, mashinalar orasida yo'lda {{moving}}",  # NATIVE-READ
        'Всего {{n}}: на складе {{warehouse}}, в машинах {{vans}}, передаётся между машинами {{moving}}',  # NATIVE-READ
    ),
    'ui.products.stock_quantity_label': _ui_tr('Stock Quantity'),
    'ui.products.stock_quantity_required': _ui_tr('Stock quantity is required'),
    'ui.products.min_order_quantity_label': _ui_tr(
        'Minimum Order Quantity',
        'Minimal buyurtma soni',
        'Минимальное количество заказа',
    ),
    'ui.products.min_order_quantity_tooltip': _ui_tr(
        'Customers cannot check out with fewer units of this product than this minimum.',
        "Mijozlar ushbu mahsulotning ushbu minimumdan kam birligini xarid qila olmaydi.",
        'Покупатели не смогут оформить заказ с меньшим количеством этого товара.',
    ),
    'ui.products.min_order_quantity_min': _ui_tr(
        'Must be at least 1',
        "Kamida 1 bo'lishi kerak",
        'Должно быть не меньше 1',
    ),
    'ui.products.total_inventory_value': _ui_tr('Total Inventory Value', 'Jami ombor qiymati', 'Общая стоимость запасов'),
    'ui.products.total_products': _ui_tr('Total Products', 'Jami mahsulotlar', 'Всего товаров'),
    'ui.products.trip_unit_on_returnable': _ui_tr(
        'Untick the trip setting before making a product returnable.',
        "Reysda hisoblanadigan mahsulotni qaytariladigan qilishdan oldin reys sozlamasini o'chiring.",  # NATIVE-READ
        'Перед тем как сделать товар возвратным, снимите настройку рейса.',  # NATIVE-READ
    ),
    'ui.products.trip_unit_setting_blocked': _ui_tr(
        'Close these open trips first: {{trips}}',
        'Avval bu ochiq reyslarni yoping: {{trips}}',  # NATIVE-READ
        'Сначала закройте эти открытые рейсы: {{trips}}',  # NATIVE-READ
    ),
    'ui.products.tracks_returnable_bottles': _ui_tr(
        'Tracks Returnable Bottles',
        'Qaytariladigan idishlarni hisobga oladi',  # NATIVE-READ
        'Учитывает возвратную тару',  # NATIVE-READ
    ),
    'ui.products.tracks_returnable_bottles_help': _ui_tr(
        'On = every unit sold leaves an empty bottle the customer owes back, and delivering it '
        'moves their bottle balance. Off = the customer keeps the container (e.g. the 10 L bottle).',
        'Yoqilgan = sotilgan har bir dona mijoz qaytarishi lozim bo\'lgan bo\'sh idish qoldiradi va '
        'yetkazib berish uning idish balansini o\'zgartiradi. O\'chirilgan = idish mijozda qoladi '
        '(masalan, 10 l butilka).',
        'Вкл = каждая проданная единица оставляет пустую тару, которую клиент должен вернуть, и '
        'доставка меняет его баланс тары. Выкл = тара остаётся у клиента (например, бутыль 10 л).',
    ),
    'ui.products.units': _ui_tr('Units', "O'lchov birligi", 'Единицы'),
    'ui.products.update_failed': _ui_tr('Failed to update product'),
    'ui.products.update_product': _ui_tr('Update Product', 'Mahsulotni yangilash', 'Обновить товар'),
    'ui.products.updated_success': _ui_tr('Product updated successfully'),
    'ui.products.upload_image': _ui_tr('Upload image'),
    'ui.products.used': _ui_tr('Used', 'Ishlatilgan', 'Использовано'),
    'ui.products.used_at': _ui_tr('Used', 'Ishlatilgan vaqti', 'Использовано'),
    'ui.products.vat_percent': _ui_tr('VAT %', 'QQS %', 'НДС %'),
    'ui.products.view_details': _ui_tr('View Details', "Batafsil ko'rish", 'Посмотреть детали'),
    'ui.products.volume': _ui_tr('Volume', 'Hajm', 'Объем'),
    'ui.products.volume_label': _ui_tr('Volume'),
    'ui.products.volume_required': _ui_tr('Volume is required'),
    # The accessory form (spec 2026-11-18 §6.23): admin-only copy, read by admin_ui/src/pages/Products.js with these
    # English strings as its inline fallbacks. "Faqat naqd", "mijozlarga ko'rsatilmaydi" and "Van stock sahifasida
    # boshqariladi" are the spec's words, verbatim.
    'ui.products.accessory_settings': _ui_tr(
        'Accessory settings',
        'Aksessuar sozlamalari',  # NATIVE-READ
        'Настройки аксессуара',  # NATIVE-READ
    ),
    'ui.products.cash_only': _ui_tr(
        'Cash only',
        'Faqat naqd',  # NATIVE-READ
        'Только наличные',  # NATIVE-READ
    ),
    'ui.products.cash_only_help': _ui_tr(
        'Not shown to customers',
        "mijozlarga ko'rsatilmaydi",  # NATIVE-READ
        'Клиентам не показывается',  # NATIVE-READ
    ),
    'ui.products.suggest_at_checkout': _ui_tr(
        'Suggest at checkout',
        "To'lovdan oldin taklif qilish",  # NATIVE-READ
        'Предлагать при оформлении заказа',  # NATIVE-READ
    ),
    'ui.products.alert_at': _ui_tr(
        'Alert at',
        'Ogohlantirish chegarasi',  # NATIVE-READ
        'Порог оповещения',  # NATIVE-READ
    ),
    'ui.products.alert_at_help': _ui_tr(
        'Shown as low once the units left to sell fall to this number.',
        "Sotish uchun qolgan dona shu songa tushganda kam qoldiq deb ko'rsatiladi.",  # NATIVE-READ
        'Остаток считается низким, когда доступных к продаже единиц остаётся столько или меньше.',  # NATIVE-READ
    ),
    'ui.products.stock_managed_on_van_stock_page': _ui_tr(
        'Managed on the Van stock page',
        'Van stock sahifasida boshqariladi',  # NATIVE-READ
        'Ведётся на странице «Запас в машинах»',  # NATIVE-READ
    ),
    'ui.products.tryout_never_for_accessory': _ui_tr(
        'Accessories are never try-out products.',
        "Aksessuarlar hech qachon sinov mahsuloti bo'lmaydi.",  # NATIVE-READ
        'Аксессуары не бывают пробными товарами.',  # NATIVE-READ
    ),
}

BACKEND_TRANSLATIONS.update(ADMIN_UI_ORDER_TRANSLATIONS)
BACKEND_TRANSLATIONS.update(ADMIN_UI_PRODUCT_TRANSLATIONS)
# END AUTO-GENERATED ADMIN UI ORDER/PRODUCT TRANSLATIONS


# ===========================================================================
# Admin UI — Marking Code Operations page
# ===========================================================================

ADMIN_UI_MARKING_CODE_TRANSLATIONS = {
    'ui.nav.marking_codes': _ui_tr('Marking Codes', 'Markirovka kodlari', 'Маркировочные коды'),

    'ui.marking_codes.title': _ui_tr(
        'Marking Code Operations',
        'Markirovka kodlari operatsiyalari',
        'Операции с маркировочными кодами',
    ),
    'ui.marking_codes.tabs.schedule': _ui_tr('Schedule & Config', 'Jadval va sozlamalar', 'Расписание и настройки'),
    'ui.marking_codes.tabs.runs': _ui_tr('Task Runs', 'Vazifa ishga tushishlari', 'Запуски задач'),
    'ui.marking_codes.tabs.pool': _ui_tr('Pool Status', 'Hovuz holati', 'Состояние пула'),

    'ui.marking_codes.section.schedule': _ui_tr('Schedule', 'Jadval', 'Расписание'),
    'ui.marking_codes.section.target_sizing': _ui_tr('Target sizing', 'Maqsadli hajm', 'Целевой размер'),
    'ui.marking_codes.section.thresholds': _ui_tr('Thresholds', "Bo'sag'alar", 'Пороги'),
    'ui.marking_codes.section.tc_behavior': _ui_tr(
        'Tax Committee behavior',
        'Soliq qo‘mitasi xulq-atvori',
        'Поведение налогового комитета',
    ),

    'ui.marking_codes.schedule.daily': _ui_tr('Daily', 'Har kuni', 'Ежедневно'),
    'ui.marking_codes.schedule.weekly': _ui_tr('Weekly', 'Haftalik', 'Еженедельно'),
    'ui.marking_codes.schedule.interval': _ui_tr(
        'Every N days', 'Har N kunda', 'Каждые N дней',
    ),

    'ui.marking_codes.fields.schedule_type': _ui_tr('Frequency', 'Davriylik', 'Частота'),
    'ui.marking_codes.fields.day_of_week': _ui_tr('Day of week', 'Hafta kuni', 'День недели'),
    'ui.marking_codes.fields.interval_days': _ui_tr(
        'Run every N days', 'Har N kunda ishga tushirish', 'Запускать каждые N дней',
    ),
    'ui.marking_codes.fields.execution_time': _ui_tr(
        'Execution time (UTC)', "Bajarilish vaqti (UTC)", 'Время выполнения (UTC)',
    ),

    'ui.marking_codes.actions.save': _ui_tr('Save', 'Saqlash', 'Сохранить'),
    'ui.marking_codes.actions.save_success': _ui_tr(
        'Saved. The beat container will reload within ~1 minute.',
        'Saqlandi. Beat konteyneri ~1 daqiqada qayta yuklanadi.',
        'Сохранено. Контейнер beat перезагрузится в течение ~1 минуты.',
    ),
    'ui.marking_codes.actions.run_all': _ui_tr(
        'Run for all products', 'Barcha mahsulotlar uchun ishga tushirish', 'Запустить для всех товаров',
    ),
    'ui.marking_codes.actions.run_product': _ui_tr(
        'Run for this product', 'Bu mahsulot uchun ishga tushirish', 'Запустить для этого товара',
    ),
    'ui.marking_codes.actions.edit_overrides': _ui_tr(
        'Edit overrides', "O'zgartirishlarni tahrirlash", 'Изменить переопределения',
    ),
    'ui.marking_codes.actions.run_enqueued': _ui_tr(
        'Run enqueued', 'Ishga tushirish navbatga qo‘shildi', 'Запуск поставлен в очередь',
    ),
    'ui.marking_codes.actions.overrides_saved': _ui_tr(
        'Overrides saved', "O'zgartirishlar saqlandi", 'Переопределения сохранены',
    ),
}

BACKEND_TRANSLATIONS.update(ADMIN_UI_MARKING_CODE_TRANSLATIONS)


# ===========================================================================
# Admin UI — Orders page additions for terminally-failed Click fiscalizations
# (Alerts column badge + filter switch to show only those orders)
# ===========================================================================

ADMIN_UI_FISCALIZATION_FAILURES_TRANSLATIONS = {
    'ui.orders.alerts': _ui_tr('Alerts', 'Ogohlantirishlar', 'Оповещения'),
    'ui.orders.fiscalization_retries_exhausted': _ui_tr(
        'Fiscalization Failed',
        'Fiskalizatsiya muvaffaqiyatsiz',
        'Фискализация не удалась',
    ),
    'ui.orders.fiscalization_failed_only': _ui_tr(
        'Fiscalization failed only',
        'Faqat muvaffaqiyatsiz fiskalizatsiyalar',
        'Только сбои фискализации',
    ),
}

BACKEND_TRANSLATIONS.update(ADMIN_UI_FISCALIZATION_FAILURES_TRANSLATIONS)


# ===========================================================================
# Admin UI — Backfill block for keys discovered via scripts/audit_translation_keys.py.
# Most are short label phrases for the Analytics, Blog, Delivery, Dashboard,
# Login, Nav, Orders, Users, Common, Corporate, Settings, Role, User-menu and
# Marking-codes pages. Grouped by sub-namespace for readability.
# ===========================================================================

ADMIN_UI_BACKFILL_TRANSLATIONS = {
    # ---- ui.analytics.* ----
    'ui.analytics.active_customers': _ui_tr('Active Customers', 'Faol mijozlar', 'Активные клиенты'),
    'ui.analytics.at_risk_customers': _ui_tr('At-Risk Customers', 'Xavf ostidagi mijozlar', 'Клиенты под угрозой оттока'),
    'ui.analytics.avg_delivery_time': _ui_tr('Avg Delivery Time', 'O\'rtacha yetkazib berish vaqti', 'Среднее время доставки'),
    'ui.analytics.avg_order_value': _ui_tr('Avg Order Value', 'O\'rtacha buyurtma qiymati', 'Средний чек'),
    'ui.analytics.churn_rate': _ui_tr('Churn Rate', 'Mijozlar yo\'qotish darajasi', 'Уровень оттока'),
    'ui.analytics.confidence_level': _ui_tr('Confidence Level', 'Ishonch darajasi', 'Уровень достоверности'),
    'ui.analytics.conversion_rate': _ui_tr('Conversion Rate', 'Konversiya darajasi', 'Конверсия'),
    'ui.analytics.customer': _ui_tr('Customer', 'Mijoz', 'Клиент'),
    'ui.analytics.customer_churn': _ui_tr('Customer Churn', 'Mijozlar yo\'qotish', 'Отток клиентов'),
    'ui.analytics.customer_churn_risk_analysis': _ui_tr('Customer Churn Risk Analysis', 'Mijozlar yo\'qotish xavfi tahlili', 'Анализ риска оттока клиентов'),
    'ui.analytics.customer_segments': _ui_tr('Customer Segments', 'Mijoz segmentlari', 'Сегменты клиентов'),
    'ui.analytics.deliveries': _ui_tr('Deliveries', 'Yetkazib berishlar', 'Доставки'),
    'ui.analytics.delivery_performance': _ui_tr('Delivery Performance', 'Yetkazib berish samaradorligi', 'Эффективность доставки'),
    'ui.analytics.export_report': _ui_tr('Export Report', 'Hisobotni eksport qilish', 'Экспортировать отчёт'),
    'ui.analytics.failed_deliveries': _ui_tr('Failed Deliveries', 'Muvaffaqiyatsiz yetkazib berishlar', 'Неудачные доставки'),
    'ui.analytics.forecast_factors': _ui_tr('Forecast Factors', 'Prognoz omillari', 'Факторы прогноза'),
    'ui.analytics.forecasted_revenue': _ui_tr('Forecasted Revenue', 'Bashorat qilingan daromad', 'Прогнозируемая выручка'),
    'ui.analytics.growth_rate': _ui_tr('Growth Rate', 'O\'sish darajasi', 'Темп роста'),
    'ui.analytics.high_risk_customers': _ui_tr('High Risk Customers', 'Yuqori xavfli mijozlar', 'Клиенты высокого риска'),
    'ui.analytics.historical_revenue': _ui_tr('Historical Revenue', 'Tarixiy daromad', 'Историческая выручка'),
    'ui.analytics.hours': _ui_tr('Hours', 'Soatlar', 'Часы'),
    'ui.analytics.hrs': _ui_tr('hrs', 'soat', 'ч'),
    'ui.analytics.impact': _ui_tr('Impact', 'Ta\'sir', 'Влияние'),
    'ui.analytics.last_30_days': _ui_tr('Last 30 days', 'So\'nggi 30 kun', 'Последние 30 дней'),
    'ui.analytics.last_7_days': _ui_tr('Last 7 days', 'So\'nggi 7 kun', 'Последние 7 дней'),
    'ui.analytics.last_90_days': _ui_tr('Last 90 days', 'So\'nggi 90 kun', 'Последние 90 дней'),
    'ui.analytics.last_year': _ui_tr('Last year', 'O\'tgan yil', 'Прошлый год'),
    'ui.analytics.monthly_orders': _ui_tr('Monthly Orders', 'Oylik buyurtmalar', 'Заказы за месяц'),
    'ui.analytics.monthly_revenue': _ui_tr('Monthly Revenue', 'Oylik daromad', 'Выручка за месяц'),
    'ui.analytics.next_month_forecast': _ui_tr('Next Month Forecast', 'Keyingi oy prognozi', 'Прогноз на следующий месяц'),
    'ui.analytics.next_quarter_forecast': _ui_tr('Next Quarter Forecast', 'Keyingi chorak prognozi', 'Прогноз на следующий квартал'),
    'ui.analytics.on_time_rate': _ui_tr('On-Time Rate', 'O\'z vaqtida yetkazib berish darajasi', 'Доля доставок вовремя'),
    'ui.analytics.orders': _ui_tr('Orders', 'Buyurtmalar', 'Заказы'),
    'ui.analytics.overall_on_time_rate': _ui_tr('Overall On-Time Rate', 'Umumiy o\'z vaqtida darajasi', 'Общая доля доставок вовремя'),
    'ui.analytics.overview': _ui_tr('Overview', 'Umumiy ko\'rinish', 'Обзор'),
    'ui.analytics.performance': _ui_tr('Performance', 'Samaradorlik', 'Эффективность'),
    'ui.analytics.recent_insights': _ui_tr('Recent Insights', 'So\'nggi tahlillar', 'Недавние инсайты'),
    'ui.analytics.regional_delivery_performance': _ui_tr('Regional Delivery Performance', 'Hududiy yetkazib berish samaradorligi', 'Эффективность доставки по регионам'),
    'ui.analytics.revenue': _ui_tr('Revenue', 'Daromad', 'Выручка'),
    'ui.analytics.revenue_forecast': _ui_tr('Revenue Forecast', 'Daromad prognozi', 'Прогноз выручки'),
    'ui.analytics.revenue_forecast_analysis': _ui_tr('Revenue Forecast Analysis', 'Daromad prognozi tahlili', 'Анализ прогноза выручки'),
    'ui.analytics.revenue_trend': _ui_tr('Revenue Trend', 'Daromad tendentsiyasi', 'Динамика выручки'),
    'ui.analytics.risk_level': _ui_tr('Risk Level', 'Xavf darajasi', 'Уровень риска'),
    'ui.analytics.risk_score': _ui_tr('Risk Score', 'Xavf bahosi', 'Оценка риска'),
    'ui.analytics.sales': _ui_tr('Sales', 'Sotuvlar', 'Продажи'),
    'ui.analytics.sales_performance_over_time': _ui_tr('Sales Performance Over Time', 'Vaqt davomida sotuvlar samaradorligi', 'Динамика продаж'),
    'ui.analytics.sales_trends': _ui_tr('Sales Trends', 'Sotuvlar tendentsiyasi', 'Тенденции продаж'),
    'ui.analytics.segment_active': _ui_tr('Active', 'Faol', 'Активные'),
    'ui.analytics.segment_loyal': _ui_tr('Loyal', 'Sodiq', 'Лояльные'),
    'ui.analytics.segment_new': _ui_tr('New', 'Yangi', 'Новые'),
    'ui.analytics.top_products': _ui_tr('Top Products', 'Eng yaxshi mahsulotlar', 'Лучшие товары'),
    'ui.analytics.total_revenue': _ui_tr('Total Revenue', 'Jami daromad', 'Общая выручка'),

    # ---- top-level ui.* singletons ----
    'ui.app_name_full': _ui_tr('Aqua Element Admin Panel', 'Aqua Element Admin paneli', 'Панель администратора Aqua Element'),
    'ui.app_name_short': _ui_tr('Aqua Element', 'Aqua Element', 'Aqua Element'),
    'ui.language': _ui_tr('Language', 'Til', 'Язык'),
    'ui.loyalty.no_reward_details': _ui_tr('No reward details available', 'Mukofot tafsilotlari mavjud emas', 'Подробности награды отсутствуют'),
    'ui.status.offline': _ui_tr('Offline', 'Oflayn', 'Офлайн'),
    'ui.sync_failed': _ui_tr('Sync failed', 'Sinxronlashtirish muvaffaqiyatsiz', 'Синхронизация не удалась'),
    'ui.sync_success': _ui_tr('Synced successfully', 'Muvaffaqiyatli sinxronlashtirildi', 'Синхронизация выполнена'),
    'ui.sync_translations': _ui_tr('Sync translations', 'Tarjimalarni sinxronlash', 'Синхронизировать переводы'),

    # ---- ui.blog.* ----
    'ui.blog.actions': _ui_tr('Actions', 'Amallar', 'Действия'),
    'ui.blog.blog_posts': _ui_tr('Blog Posts', 'Blog yozuvlari', 'Записи блога'),
    'ui.blog.cancel': _ui_tr('Cancel', 'Bekor qilish', 'Отмена'),
    'ui.blog.category': _ui_tr('Category', 'Kategoriya', 'Категория'),
    'ui.blog.category_company_news': _ui_tr('Company News', 'Kompaniya yangiliklari', 'Новости компании'),
    'ui.blog.category_environment': _ui_tr('Environment', 'Atrof-muhit', 'Экология'),
    'ui.blog.category_health_tips': _ui_tr('Health Tips', 'Sog\'liq bo\'yicha maslahatlar', 'Советы по здоровью'),
    'ui.blog.category_lifestyle': _ui_tr('Lifestyle', 'Hayot tarzi', 'Образ жизни'),
    'ui.blog.category_quality_assurance': _ui_tr('Quality Assurance', 'Sifat nazorati', 'Контроль качества'),
    'ui.blog.category_water_benefits': _ui_tr('Water Benefits', 'Suvning foydalari', 'Польза воды'),
    'ui.blog.create': _ui_tr('Create', 'Yaratish', 'Создать'),
    'ui.blog.create_blog_post': _ui_tr('Create Blog Post', 'Blog yozuvini yaratish', 'Создать запись блога'),
    'ui.blog.create_failed': _ui_tr('Failed to create post', 'Yozuvni yaratib bo\'lmadi', 'Не удалось создать запись'),
    'ui.blog.created_success': _ui_tr('Post created successfully', 'Yozuv muvaffaqiyatli yaratildi', 'Запись успешно создана'),
    'ui.blog.delete': _ui_tr('Delete', 'O\'chirish', 'Удалить'),
    'ui.blog.delete_confirm': _ui_tr('Are you sure you want to delete this post?', 'Ushbu yozuvni o\'chirishni xohlaysizmi?', 'Вы уверены, что хотите удалить эту запись?'),
    'ui.blog.delete_failed': _ui_tr('Failed to delete post', 'Yozuvni o\'chirib bo\'lmadi', 'Не удалось удалить запись'),
    'ui.blog.delete_post': _ui_tr('Delete Post', 'Yozuvni o\'chirish', 'Удалить запись'),
    'ui.blog.deleted_success': _ui_tr('Post deleted successfully', 'Yozuv muvaffaqiyatli o\'chirildi', 'Запись успешно удалена'),
    'ui.blog.edit': _ui_tr('Edit', 'Tahrirlash', 'Редактировать'),
    'ui.blog.edit_blog_post': _ui_tr('Edit Blog Post', 'Blog yozuvini tahrirlash', 'Редактировать запись блога'),
    'ui.blog.featured': _ui_tr('Featured', 'Tanlangan', 'Избранное'),
    'ui.blog.form_author_en': _ui_tr('Author (English)', 'Muallif (Inglizcha)', 'Автор (английский)'),
    'ui.blog.form_author_placeholder': _ui_tr('Enter author name', 'Muallif ismini kiriting', 'Введите имя автора'),
    'ui.blog.form_author_ru': _ui_tr('Author (Russian)', 'Muallif (Ruscha)', 'Автор (русский)'),
    'ui.blog.form_author_uz': _ui_tr('Author (Uzbek)', 'Muallif (O\'zbekcha)', 'Автор (узбекский)'),
    'ui.blog.form_category': _ui_tr('Category', 'Kategoriya', 'Категория'),
    'ui.blog.form_category_placeholder': _ui_tr('Select a category', 'Kategoriyani tanlang', 'Выберите категорию'),
    'ui.blog.form_category_required': _ui_tr('Category is required', 'Kategoriya talab qilinadi', 'Категория обязательна'),
    'ui.blog.form_change_image': _ui_tr('Change image', 'Rasmni o\'zgartirish', 'Изменить изображение'),
    'ui.blog.form_content_en': _ui_tr('Content (English)', 'Mazmun (Inglizcha)', 'Содержание (английский)'),
    'ui.blog.form_content_en_required': _ui_tr('English content is required', 'Inglizcha mazmun talab qilinadi', 'Английское содержание обязательно'),
    'ui.blog.form_content_ru': _ui_tr('Content (Russian)', 'Mazmun (Ruscha)', 'Содержание (русский)'),
    'ui.blog.form_content_ru_required': _ui_tr('Russian content is required', 'Ruscha mazmun talab qilinadi', 'Русское содержание обязательно'),
    'ui.blog.form_content_uz': _ui_tr('Content (Uzbek)', 'Mazmun (O\'zbekcha)', 'Содержание (узбекский)'),
    'ui.blog.form_content_uz_required': _ui_tr('Uzbek content is required', 'O\'zbekcha mazmun talab qilinadi', 'Узбекское содержание обязательно'),
    'ui.blog.form_excerpt_en': _ui_tr('Excerpt (English)', 'Qisqacha (Inglizcha)', 'Краткое описание (английский)'),
    'ui.blog.form_excerpt_en_placeholder': _ui_tr('Short summary in English', 'Inglizcha qisqacha bayoni', 'Краткое описание на английском'),
    'ui.blog.form_excerpt_en_required': _ui_tr('English excerpt is required', 'Inglizcha qisqacha talab qilinadi', 'Английское описание обязательно'),
    'ui.blog.form_excerpt_ru': _ui_tr('Excerpt (Russian)', 'Qisqacha (Ruscha)', 'Краткое описание (русский)'),
    'ui.blog.form_excerpt_ru_placeholder': _ui_tr('Short summary in Russian', 'Ruscha qisqacha bayoni', 'Краткое описание на русском'),
    'ui.blog.form_excerpt_ru_required': _ui_tr('Russian excerpt is required', 'Ruscha qisqacha talab qilinadi', 'Русское описание обязательно'),
    'ui.blog.form_excerpt_uz': _ui_tr('Excerpt (Uzbek)', 'Qisqacha (O\'zbekcha)', 'Краткое описание (узбекский)'),
    'ui.blog.form_excerpt_uz_placeholder': _ui_tr('Short summary in Uzbek', 'O\'zbekcha qisqacha bayoni', 'Краткое описание на узбекском'),
    'ui.blog.form_excerpt_uz_required': _ui_tr('Uzbek excerpt is required', 'O\'zbekcha qisqacha talab qilinadi', 'Узбекское описание обязательно'),
    'ui.blog.form_featured_homepage': _ui_tr('Featured on homepage', 'Bosh sahifada tanlangan', 'Избранное на главной'),
    'ui.blog.form_featured_image': _ui_tr('Featured image', 'Asosiy rasm', 'Главное изображение'),
    'ui.blog.form_image_alt': _ui_tr('Image alt text', 'Rasm alt matni', 'Альт-текст изображения'),
    'ui.blog.form_image_alt_placeholder': _ui_tr('Describe the image', 'Rasmni tasvirlab bering', 'Опишите изображение'),
    'ui.blog.form_image_url_placeholder': _ui_tr('Image URL', 'Rasm URL manzili', 'URL изображения'),
    'ui.blog.form_meta_description_en': _ui_tr('Meta description (English)', 'Meta tavsif (Inglizcha)', 'Мета-описание (английский)'),
    'ui.blog.form_meta_description_en_placeholder': _ui_tr('Meta description in English', 'Inglizcha meta tavsif', 'Мета-описание на английском'),
    'ui.blog.form_meta_description_ru': _ui_tr('Meta description (Russian)', 'Meta tavsif (Ruscha)', 'Мета-описание (русский)'),
    'ui.blog.form_meta_description_ru_placeholder': _ui_tr('Meta description in Russian', 'Ruscha meta tavsif', 'Мета-описание на русском'),
    'ui.blog.form_meta_description_uz': _ui_tr('Meta description (Uzbek)', 'Meta tavsif (O\'zbekcha)', 'Мета-описание (узбекский)'),
    'ui.blog.form_meta_description_uz_placeholder': _ui_tr('Meta description in Uzbek', 'O\'zbekcha meta tavsif', 'Мета-описание на узбекском'),
    'ui.blog.form_meta_title_en': _ui_tr('Meta title (English)', 'Meta sarlavha (Inglizcha)', 'Мета-заголовок (английский)'),
    'ui.blog.form_meta_title_en_placeholder': _ui_tr('Meta title in English', 'Inglizcha meta sarlavha', 'Мета-заголовок на английском'),
    'ui.blog.form_meta_title_ru': _ui_tr('Meta title (Russian)', 'Meta sarlavha (Ruscha)', 'Мета-заголовок (русский)'),
    'ui.blog.form_meta_title_ru_placeholder': _ui_tr('Meta title in Russian', 'Ruscha meta sarlavha', 'Мета-заголовок на русском'),
    'ui.blog.form_meta_title_uz': _ui_tr('Meta title (Uzbek)', 'Meta sarlavha (O\'zbekcha)', 'Мета-заголовок (узбекский)'),
    'ui.blog.form_meta_title_uz_placeholder': _ui_tr('Meta title in Uzbek', 'O\'zbekcha meta sarlavha', 'Мета-заголовок на узбекском'),
    'ui.blog.form_or_enter_url': _ui_tr('Or enter URL', 'Yoki URL kiriting', 'Или введите URL'),
    'ui.blog.form_seo_settings': _ui_tr('SEO settings', 'SEO sozlamalari', 'Настройки SEO'),
    'ui.blog.form_settings': _ui_tr('Settings', 'Sozlamalar', 'Настройки'),
    'ui.blog.form_slug': _ui_tr('Slug', 'Slug', 'Slug'),
    'ui.blog.form_slug_placeholder': _ui_tr('url-friendly-slug', 'url-uchun-slug', 'url-дружественный-slug'),
    'ui.blog.form_slug_required': _ui_tr('Slug is required', 'Slug talab qilinadi', 'Slug обязателен'),
    'ui.blog.form_sort_order': _ui_tr('Sort order', 'Tartiblash', 'Порядок сортировки'),
    'ui.blog.form_status': _ui_tr('Status', 'Holati', 'Статус'),
    'ui.blog.form_tags': _ui_tr('Tags', 'Teglar', 'Теги'),
    'ui.blog.form_tags_placeholder': _ui_tr('Comma-separated tags', 'Vergul bilan ajratilgan teglar', 'Теги через запятую'),
    'ui.blog.form_title_en': _ui_tr('Title (English)', 'Sarlavha (Inglizcha)', 'Заголовок (английский)'),
    'ui.blog.form_title_en_placeholder': _ui_tr('Title in English', 'Inglizcha sarlavha', 'Заголовок на английском'),
    'ui.blog.form_title_en_required': _ui_tr('English title is required', 'Inglizcha sarlavha talab qilinadi', 'Английский заголовок обязателен'),
    'ui.blog.form_title_ru': _ui_tr('Title (Russian)', 'Sarlavha (Ruscha)', 'Заголовок (русский)'),
    'ui.blog.form_title_ru_placeholder': _ui_tr('Title in Russian', 'Ruscha sarlavha', 'Заголовок на русском'),
    'ui.blog.form_title_ru_required': _ui_tr('Russian title is required', 'Ruscha sarlavha talab qilinadi', 'Русский заголовок обязателен'),
    'ui.blog.form_title_uz': _ui_tr('Title (Uzbek)', 'Sarlavha (O\'zbekcha)', 'Заголовок (узбекский)'),
    'ui.blog.form_title_uz_placeholder': _ui_tr('Title in Uzbek', 'O\'zbekcha sarlavha', 'Заголовок на узбекском'),
    'ui.blog.form_title_uz_required': _ui_tr('Uzbek title is required', 'O\'zbekcha sarlavha talab qilinadi', 'Узбекский заголовок обязателен'),
    'ui.blog.form_upload_error_type': _ui_tr('Unsupported file type', 'Qo\'llab-quvvatlanmaydigan fayl turi', 'Неподдерживаемый тип файла'),
    'ui.blog.form_upload_failed': _ui_tr('Upload failed', 'Yuklash muvaffaqiyatsiz', 'Не удалось загрузить'),
    'ui.blog.form_upload_image': _ui_tr('Upload image', 'Rasmni yuklash', 'Загрузить изображение'),
    'ui.blog.form_upload_success': _ui_tr('Upload successful', 'Yuklash muvaffaqiyatli', 'Загрузка успешна'),
    'ui.blog.form_uploading': _ui_tr('Uploading...', 'Yuklanmoqda...', 'Загрузка...'),
    'ui.blog.image': _ui_tr('Image', 'Rasm', 'Изображение'),
    'ui.blog.no': _ui_tr('No', 'Yo\'q', 'Нет'),
    'ui.blog.posts': _ui_tr('Posts', 'Yozuvlar', 'Записи'),
    'ui.blog.publish': _ui_tr('Publish', 'E\'lon qilish', 'Опубликовать'),
    'ui.blog.publish_failed': _ui_tr('Failed to publish', 'E\'lon qilib bo\'lmadi', 'Не удалось опубликовать'),
    'ui.blog.published': _ui_tr('Published', 'E\'lon qilingan', 'Опубликовано'),
    'ui.blog.published_success': _ui_tr('Published successfully', 'Muvaffaqiyatli e\'lon qilindi', 'Успешно опубликовано'),
    'ui.blog.search_posts': _ui_tr('Search posts', 'Yozuvlarni qidirish', 'Поиск записей'),
    'ui.blog.status': _ui_tr('Status', 'Holati', 'Статус'),
    'ui.blog.status_archived': _ui_tr('Archived', 'Arxivlangan', 'В архиве'),
    'ui.blog.status_draft': _ui_tr('Draft', 'Qoralama', 'Черновик'),
    'ui.blog.status_published': _ui_tr('Published', 'E\'lon qilingan', 'Опубликовано'),
    'ui.blog.title': _ui_tr('Title', 'Sarlavha', 'Заголовок'),
    'ui.blog.total': _ui_tr('Total', 'Jami', 'Всего'),
    'ui.blog.unpublish': _ui_tr('Unpublish', 'E\'londan olib tashlash', 'Снять с публикации'),
    'ui.blog.unpublish_failed': _ui_tr('Failed to unpublish', 'E\'londan olib tashlab bo\'lmadi', 'Не удалось снять с публикации'),
    'ui.blog.unpublished_success': _ui_tr('Unpublished successfully', 'Muvaffaqiyatli e\'londan olib tashlandi', 'Снято с публикации'),
    'ui.blog.update': _ui_tr('Update', 'Yangilash', 'Обновить'),
    'ui.blog.update_failed': _ui_tr('Update failed', 'Yangilab bo\'lmadi', 'Не удалось обновить'),
    'ui.blog.updated_success': _ui_tr('Updated successfully', 'Muvaffaqiyatli yangilandi', 'Успешно обновлено'),
    'ui.blog.views': _ui_tr('Views', 'Ko\'rishlar', 'Просмотры'),
    'ui.blog.yes': _ui_tr('Yes', 'Ha', 'Да'),
    'ui.blog.yes_delete': _ui_tr('Yes, delete', 'Ha, o\'chirish', 'Да, удалить'),

    # ---- ui.common.* ----
    # `actions`, `total` and `view`: the staff and sales pages read them as bare `common:` keys, which only resolved
    # through another page's row (decision batch 2026-12-02, B21).
    'ui.common.actions': _ui_tr(
        'Actions',
        'Amallar',  # NATIVE-READ
        'Действия',  # NATIVE-READ
    ),
    'ui.common.clear': _ui_tr('Clear', 'Tozalash', 'Очистить'),
    'ui.common.confirm': _ui_tr('Confirm', 'Tasdiqlash', 'Подтвердить'),
    'ui.common.loading': _ui_tr('Loading...', 'Yuklanmoqda...', 'Загрузка...'),
    'ui.common.search': _ui_tr('Search', 'Qidirish', 'Поиск'),
    'ui.common.searching': _ui_tr('Searching...', 'Qidirilmoqda...', 'Поиск...'),
    'ui.common.total': _ui_tr(
        'Total',
        'Jami',  # NATIVE-READ
        'Итого',  # NATIVE-READ
    ),
    'ui.common.view': _ui_tr(
        'View',
        "Ko'rish",  # NATIVE-READ
        'Просмотр',  # NATIVE-READ
    ),

    # ---- ui.corporate.* ----
    'ui.corporate.loyalty_eligible': _ui_tr('Loyalty Eligible', 'Sodiqlikka loyiq', 'Доступна программа лояльности'),
    'ui.corporate.loyalty_ineligible': _ui_tr('Loyalty Ineligible', 'Sodiqlikka loyiq emas', 'Программа лояльности недоступна'),
    'ui.corporate.loyalty_points': _ui_tr('Loyalty AquaCoins', 'Sodiqlik AquaCoins', 'AquaCoins лояльности'),
    'ui.corporate.loyalty_points_eligible': _ui_tr('Loyalty AquaCoins eligible', 'Sodiqlik AquaCoins olishga loyiq', 'Доступно для начисления AquaCoins'),
    # Carries the numbers CorporateContracts.js passes (owner-decisions batch O5).
    'ui.corporate.overlap_conflicts_summary': _ui_tr(
        '{{count}} conflicts across {{products}} product(s) and {{contracts}} contract(s).',
        '{{count}} ta ziddiyat: {{products}} ta mahsulot va {{contracts}} ta shartnomada.',  # NATIVE-READ
        'Конфликтов: {{count}} — товаров: {{products}}, договоров: {{contracts}}.',  # NATIVE-READ
    ),

    # ---- ui.dashboard.* ----
    'ui.dashboard.active_deliveries': _ui_tr('Active Deliveries', 'Faol yetkazib berishlar', 'Активные доставки'),
    'ui.dashboard.apr': _ui_tr('Apr', 'Apr', 'Апр'),
    'ui.dashboard.cancelled': _ui_tr('Cancelled', 'Bekor qilingan', 'Отменено'),
    'ui.dashboard.delivered': _ui_tr('Delivered', 'Yetkazib berildi', 'Доставлено'),
    'ui.dashboard.failed_today': _ui_tr('Failed Today', 'Bugun muvaffaqiyatsiz', 'Сбои за сегодня'),
    'ui.dashboard.feb': _ui_tr('Feb', 'Fev', 'Фев'),
    'ui.dashboard.jan': _ui_tr('Jan', 'Yan', 'Янв'),
    'ui.dashboard.jun': _ui_tr('Jun', 'Iyun', 'Июн'),
    'ui.dashboard.mar': _ui_tr('Mar', 'Mar', 'Мар'),
    'ui.dashboard.may': _ui_tr('May', 'May', 'Май'),
    'ui.dashboard.monthly_revenue': _ui_tr('Monthly Revenue', 'Oylik daromad', 'Выручка за месяц'),
    'ui.dashboard.order_status_distribution': _ui_tr('Order Status Distribution', 'Buyurtma holatlari taqsimoti', 'Распределение статусов заказов'),
    'ui.dashboard.orders': _ui_tr('Orders', 'Buyurtmalar', 'Заказы'),
    'ui.dashboard.pending': _ui_tr('Pending', 'Kutilmoqda', 'В ожидании'),
    'ui.dashboard.processing': _ui_tr('Processing', 'Qayta ishlanmoqda', 'Обрабатывается'),
    'ui.dashboard.refresh': _ui_tr('Refresh', 'Yangilash', 'Обновить'),
    'ui.dashboard.refresh_10s': _ui_tr('10s', '10s', '10с'),
    'ui.dashboard.refresh_1m': _ui_tr('1m', '1m', '1мин'),
    'ui.dashboard.refresh_30s': _ui_tr('30s', '30s', '30с'),
    'ui.dashboard.refresh_off': _ui_tr('Off', 'O\'chirilgan', 'Выкл'),
    'ui.dashboard.revenue': _ui_tr('Revenue', 'Daromad', 'Выручка'),
    'ui.dashboard.revenue_trend': _ui_tr('Revenue Trend', 'Daromad tendentsiyasi', 'Динамика выручки'),
    'ui.dashboard.sales_performance': _ui_tr('Sales Performance', 'Sotuvlar samaradorligi', 'Эффективность продаж'),
    'ui.dashboard.this_week': _ui_tr('This Week', 'Bu hafta', 'На этой неделе'),
    'ui.dashboard.title': _ui_tr('Dashboard', 'Boshqaruv paneli', 'Панель управления'),
    'ui.dashboard.today': _ui_tr('Today', 'Bugun', 'Сегодня'),
    'ui.dashboard.top_products': _ui_tr('Top Products', 'Eng yaxshi mahsulotlar', 'Лучшие товары'),
    'ui.dashboard.total_orders': _ui_tr('Total Orders', 'Jami buyurtmalar', 'Всего заказов'),
    'ui.dashboard.total_users': _ui_tr('Total Users', 'Jami foydalanuvchilar', 'Всего пользователей'),
    'ui.dashboard.units_sold': _ui_tr('Units Sold', 'Sotilgan birliklar', 'Продано единиц'),
    'ui.dashboard.week': _ui_tr('Week', 'Hafta', 'Неделя'),

    # ---- ui.delivery.* ----
    'ui.delivery.actions': _ui_tr('Actions', 'Amallar', 'Действия'),
    'ui.delivery.active_deliveries': _ui_tr('Active Deliveries', 'Faol yetkazib berishlar', 'Активные доставки'),
    'ui.delivery.address': _ui_tr('Address', 'Manzil', 'Адрес'),
    'ui.delivery.assign_driver': _ui_tr('Assign Driver', 'Haydovchi tayinlash', 'Назначить водителя'),
    'ui.delivery.assigned_to_driver': _ui_tr('Assigned to driver', 'Haydovchiga tayinlangan', 'Назначено водителю'),
    'ui.delivery.cancel': _ui_tr('Cancel', 'Bekor qilish', 'Отмена'),
    'ui.delivery.cancelled_at': _ui_tr('Cancelled at', 'Bekor qilingan vaqt', 'Отменено в'),
    'ui.delivery.close': _ui_tr('Close', 'Yopish', 'Закрыть'),
    'ui.delivery.completion_rate': _ui_tr('Completion Rate', 'Bajarish darajasi', 'Доля выполненных'),
    'ui.delivery.create_delivery_coming_soon': _ui_tr('Create delivery — coming soon', 'Yetkazib berish yaratish — tez orada', 'Создание доставки — скоро'),
    'ui.delivery.current_status': _ui_tr('Current Status', 'Joriy holat', 'Текущий статус'),
    'ui.delivery.customer': _ui_tr('Customer', 'Mijoz', 'Клиент'),
    'ui.delivery.customer_phone': _ui_tr('Customer Phone', 'Mijoz telefoni', 'Телефон клиента'),
    'ui.delivery.delivered': _ui_tr('Delivered', 'Yetkazib berildi', 'Доставлено'),
    'ui.delivery.delivered_at': _ui_tr('Delivered at', 'Yetkazib berildi vaqti', 'Доставлено в'),
    'ui.delivery.delivery_address': _ui_tr('Delivery Address', 'Yetkazib berish manzili', 'Адрес доставки'),
    'ui.delivery.delivery_cancelled': _ui_tr('Delivery cancelled', 'Yetkazib berish bekor qilindi', 'Доставка отменена'),
    'ui.delivery.delivery_details': _ui_tr('Delivery Details', 'Yetkazib berish tafsilotlari', 'Детали доставки'),
    'ui.delivery.delivery_failed': _ui_tr('Delivery failed', 'Yetkazib berish muvaffaqiyatsiz', 'Доставка не удалась'),
    'ui.delivery.delivery_id': _ui_tr('Delivery ID', 'Yetkazib berish ID', 'ID доставки'),
    'ui.delivery.delivery_notes': _ui_tr('Delivery Notes', 'Yetkazib berish eslatmalari', 'Примечания к доставке'),
    'ui.delivery.delivery_progress': _ui_tr('Delivery Progress', 'Yetkazib berish jarayoni', 'Ход доставки'),
    'ui.delivery.delivery_request_created': _ui_tr('Delivery request created', 'Yetkazib berish so\'rovi yaratildi', 'Запрос на доставку создан'),
    'ui.delivery.driver': _ui_tr('Driver', 'Haydovchi', 'Водитель'),
    'ui.delivery.driver_assigned': _ui_tr('Driver assigned', 'Haydovchi tayinlandi', 'Водитель назначен'),
    'ui.delivery.driver_collected_package': _ui_tr('Driver collected package', 'Haydovchi paketni oldi', 'Водитель забрал заказ'),
    'ui.delivery.driver_phone': _ui_tr('Driver Phone', 'Haydovchi telefoni', 'Телефон водителя'),
    'ui.delivery.end_date': _ui_tr('End Date', 'Tugash sanasi', 'Дата окончания'),
    'ui.delivery.estimated_delivery': _ui_tr('Estimated Delivery', 'Taxminiy yetkazib berish', 'Ожидаемая доставка'),
    'ui.delivery.export_report': _ui_tr('Export Report', 'Hisobotni eksport qilish', 'Экспортировать отчёт'),
    'ui.delivery.failed_at': _ui_tr('Failed at', 'Muvaffaqiyatsiz tugadi', 'Сбой в'),
    'ui.delivery.failure_customer_refused': _ui_tr('Customer refused', 'Mijoz rad etdi', 'Клиент отказался'),
    'ui.delivery.failure_customer_unavailable': _ui_tr('Customer unavailable', 'Mijoz mavjud emas', 'Клиент недоступен'),
    'ui.delivery.failure_other': _ui_tr('Other', 'Boshqa', 'Другое'),
    'ui.delivery.failure_product_damaged': _ui_tr('Product damaged', 'Mahsulot shikastlangan', 'Товар повреждён'),
    'ui.delivery.failure_reason': _ui_tr('Failure Reason', 'Muvaffaqiyatsizlik sababi', 'Причина сбоя'),
    'ui.delivery.failure_wrong_address': _ui_tr('Wrong address', 'Noto\'g\'ri manzil', 'Неверный адрес'),
    'ui.delivery.filter_by_status': _ui_tr('Filter by status', 'Holat bo\'yicha filtrlash', 'Фильтр по статусу'),
    'ui.delivery.in_transit': _ui_tr('In Transit', 'Yo\'lda', 'В пути'),
    'ui.delivery.items': _ui_tr('Items', 'Mahsulotlar', 'Товары'),
    'ui.delivery.na': _ui_tr('N/A', 'Mavjud emas', 'Н/Д'),
    'ui.delivery.no_data_to_export': _ui_tr('No data to export', 'Eksport qilish uchun ma\'lumot yo\'q', 'Нет данных для экспорта'),
    'ui.delivery.no_timestamp_available': _ui_tr('No timestamp available', 'Vaqt belgisi mavjud emas', 'Временная метка отсутствует'),
    'ui.delivery.not_assigned': _ui_tr('Not assigned', 'Tayinlanmagan', 'Не назначено'),
    'ui.delivery.notes': _ui_tr('Notes', 'Eslatmalar', 'Примечания'),
    'ui.delivery.notes_placeholder': _ui_tr('Add notes', 'Eslatmalar qo\'shing', 'Добавьте примечания'),
    'ui.delivery.order_created': _ui_tr('Order created', 'Buyurtma yaratildi', 'Заказ создан'),
    'ui.delivery.order_number': _ui_tr('Order Number', 'Buyurtma raqami', 'Номер заказа'),
    'ui.delivery.package_arrived_destination': _ui_tr('Package arrived at destination', 'Paket yetkazish joyiga yetib keldi', 'Заказ прибыл к месту доставки'),
    'ui.delivery.package_delivered_success': _ui_tr('Package delivered successfully', 'Paket muvaffaqiyatli yetkazib berildi', 'Заказ успешно доставлен'),
    'ui.delivery.package_on_way': _ui_tr('Package on the way', 'Paket yo\'lda', 'Заказ в пути'),
    'ui.delivery.package_picked_up': _ui_tr('Package picked up', 'Paket olindi', 'Заказ забран'),
    'ui.delivery.pagination_text': _ui_tr('{from}-{to} of {total}', '{from}-{to} / {total}', '{from}-{to} из {total}'),
    'ui.delivery.pending': _ui_tr('Pending', 'Kutilmoqda', 'В ожидании'),
    'ui.delivery.priority': _ui_tr('Priority', 'Ustuvorlik', 'Приоритет'),
    'ui.delivery.reassign_driver': _ui_tr('Reassign Driver', 'Haydovchini qayta tayinlash', 'Переназначить водителя'),
    # F13: a failed row's Reschedule opens the Orders page's modal. Worded exactly as
    # `ui.orders.reschedule`: one action, one name. Reword both or neither
    # (tests/unit/test_backend_translation_seed_regressions.py holds them equal).
    'ui.delivery.reschedule': _ui_tr('Reschedule', "Ko'chirish", 'Перенести'),
    # F6: a move to Returned closes the order, so it is confirmed and names an
    # internal reason. The page fills {{order}} with the order number. The button
    # and the reason field are worded exactly as `ui.orders.mark_returned`,
    # `ui.orders.reason_internal_label` and `ui.orders.reason_required`; reword
    # both sides or neither.
    'ui.delivery.return_confirm_title': _ui_tr(
        'Mark this delivery as returned?',
        'Yetkazib berish qaytarilgan deb belgilansinmi?',
        'Отметить доставку как возвращённую?',
    ),
    'ui.delivery.return_confirm_message': _ui_tr(
        'Order {{order}} will be closed as returned and its driver released.',
        "{{order}} buyurtmasi qaytarilgan sifatida yopiladi va haydovchisi bo'shatiladi.",
        'Заказ {{order}} будет закрыт как возвращённый, а водитель освобождён.',
    ),
    'ui.delivery.return_confirm_ok': _ui_tr('Mark as returned', 'Qaytarilgan deb belgilash', 'Отметить как возвращённый'),
    'ui.delivery.return_reason_label': _ui_tr(
        'Reason (internal, not shown to the customer)',
        "Sabab (ichki, mijozga ko'rsatilmaydi)",
        'Причина (внутренняя, клиенту не показывается)',
    ),
    'ui.delivery.return_reason_required': _ui_tr('Reason is required', 'Sabab kerak', 'Причина обязательна'),
    'ui.delivery.schedule_delivery': _ui_tr('Schedule Delivery', 'Yetkazib berishni rejalashtirish', 'Запланировать доставку'),
    'ui.delivery.scheduled': _ui_tr('Scheduled', 'Rejalashtirilgan', 'Запланировано'),
    'ui.delivery.scheduled_date': _ui_tr('Scheduled Date', 'Rejalashtirilgan sana', 'Дата планирования'),
    'ui.delivery.search_placeholder': _ui_tr('Search...', 'Qidirish...', 'Поиск...'),
    'ui.delivery.select_failure_reason': _ui_tr('Select a failure reason', 'Muvaffaqiyatsizlik sababini tanlang', 'Выберите причину сбоя'),
    'ui.delivery.select_status_required': _ui_tr('Status selection is required', 'Holatni tanlash talab qilinadi', 'Требуется выбрать статус'),
    'ui.delivery.start_date': _ui_tr('Start Date', 'Boshlanish sanasi', 'Дата начала'),
    'ui.delivery.status': _ui_tr('Status', 'Holati', 'Статус'),
    'ui.delivery.status_arrived': _ui_tr('Arrived', 'Yetib keldi', 'Прибыл'),
    'ui.delivery.status_assigned': _ui_tr('Assigned', 'Tayinlangan', 'Назначено'),
    'ui.delivery.status_cancelled': _ui_tr('Cancelled', 'Bekor qilingan', 'Отменено'),
    'ui.delivery.status_delivered': _ui_tr('Delivered', 'Yetkazib berildi', 'Доставлено'),
    'ui.delivery.status_failed': _ui_tr('Failed', 'Muvaffaqiyatsiz', 'Сбой'),
    'ui.delivery.status_in_transit': _ui_tr('In Transit', 'Yo\'lda', 'В пути'),
    'ui.delivery.status_pending': _ui_tr('Pending', 'Kutilmoqda', 'В ожидании'),
    'ui.delivery.status_picked_up': _ui_tr('Picked up', 'Olindi', 'Забрано'),
    'ui.delivery.status_returned': _ui_tr('Returned', 'Qaytarildi', 'Возвращено'),
    'ui.delivery.status_scheduled': _ui_tr('Scheduled', 'Rejalashtirilgan', 'Запланировано'),
    'ui.delivery.status_rescheduled': _ui_tr('Rescheduled', 'Ko\'chirildi', 'Перенесено'),
    # Spec 2026-11-09 A9: an admin status move skips the bottle count but still needs the driver on a
    # bottle trip. Delivery.js shows this for BOTTLE_SESSION_REQUIRED instead of the backend's driver text.
    'ui.delivery.status_error.BOTTLE_SESSION_REQUIRED': _ui_tr(
        "This driver has no open trip. Ask them to open one or join a colleague's trip.",
        "Bu haydovchining ochiq reysi yo'q. Reys ochishini yoki hamkasbi reysiga qo'shilishini so'rang.",  # NATIVE-READ
        'У этого водителя нет открытого рейса. Попросите открыть рейс или присоединиться к рейсу коллеги.',  # NATIVE-READ
    ),
    # The update action on a row with no status move (failed, delivered, cancelled,
    # returned, held): the same form, for its notes only.
    'ui.delivery.edit_notes': _ui_tr('Edit notes', 'Izohni tahrirlash', 'Изменить заметки'),
    'ui.delivery.time_slot': _ui_tr('Time Slot', 'Vaqt oralig\'i', 'Временной слот'),
    'ui.delivery.total_amount': _ui_tr('Total Amount', 'Jami summa', 'Общая сумма'),
    'ui.delivery.total_deliveries': _ui_tr('Total Deliveries', 'Jami yetkazib berishlar', 'Всего доставок'),
    'ui.delivery.track_delivery': _ui_tr('Track Delivery', 'Yetkazib berishni kuzatish', 'Отследить доставку'),
    'ui.delivery.track_delivery_title': _ui_tr('Track Delivery', 'Yetkazib berishni kuzatish', 'Отслеживание доставки'),
    'ui.delivery.tracking_number': _ui_tr('Tracking Number', 'Kuzatuv raqami', 'Номер отслеживания'),
    'ui.delivery.update_delivery': _ui_tr('Update Delivery', 'Yetkazib berishni yangilash', 'Обновить доставку'),
    'ui.delivery.update_delivery_button': _ui_tr('Update Delivery', 'Yetkazib berishni yangilash', 'Обновить доставку'),
    'ui.delivery.update_failed': _ui_tr('Update failed', 'Yangilash muvaffaqiyatsiz', 'Не удалось обновить'),
    'ui.delivery.update_status': _ui_tr('Update Status', 'Holatni yangilash', 'Обновить статус'),
    'ui.delivery.updated_success': _ui_tr('Updated successfully', 'Muvaffaqiyatli yangilandi', 'Успешно обновлено'),
    'ui.delivery.view_details': _ui_tr('View Details', 'Tafsilotlarni ko\'rish', 'Подробнее'),
    'ui.delivery.waiting_for_arrival': _ui_tr('Waiting for arrival', 'Yetib kelishini kutilmoqda', 'Ожидается прибытие'),
    'ui.delivery.waiting_for_assignment': _ui_tr('Waiting for assignment', 'Tayinlashni kutilmoqda', 'Ожидается назначение'),
    'ui.delivery.waiting_for_delivery': _ui_tr('Waiting for delivery', 'Yetkazib berishni kutilmoqda', 'Ожидается доставка'),

    # ---- ui.login.* ----
    'ui.login.app_name': _ui_tr('Aqua Element Admin', 'Aqua Element Admin', 'Aqua Element Admin'),
    'ui.login.copyright': _ui_tr('© Aqua Element', '© Aqua Element', '© Aqua Element'),
    'ui.login.email_or_phone': _ui_tr('Email or Phone', 'Email yoki telefon', 'Email или телефон'),
    'ui.login.email_or_phone_placeholder': _ui_tr('Enter email or phone', 'Email yoki telefonni kiriting', 'Введите email или телефон'),
    'ui.login.email_required': _ui_tr('Email is required', 'Email talab qilinadi', 'Email обязателен'),
    'ui.login.password': _ui_tr('Password', 'Parol', 'Пароль'),
    'ui.login.password_placeholder': _ui_tr('Enter password', 'Parolni kiriting', 'Введите пароль'),
    'ui.login.password_required': _ui_tr('Password is required', 'Parol talab qilinadi', 'Пароль обязателен'),
    'ui.login.restricted_access': _ui_tr('Restricted Access', 'Cheklangan kirish', 'Ограниченный доступ'),
    'ui.login.restricted_description': _ui_tr('This area is restricted to authorized staff only.', 'Bu hudud faqat ruxsat etilgan xodimlar uchun.', 'Эта зона доступна только авторизованному персоналу.'),
    'ui.login.sign_in': _ui_tr('Sign In', 'Kirish', 'Войти'),
    'ui.login.subtitle': _ui_tr('Admin Panel', 'Admin paneli', 'Панель администратора'),

    # ---- ui.marking_codes.* ----
    'ui.marking_codes.fields.api_chunk_size_help': _ui_tr('Number of marking codes per API request.', 'Har bir API so\'rov uchun markirovka kodlari soni.', 'Количество маркировочных кодов на один API-запрос.'),
    'ui.marking_codes.section.target_sizing_help': _ui_tr('Configure target sizing for marking code allocation.', 'Markirovka kodi taqsimoti uchun mo\'ljal hajmini sozlang.', 'Настройте целевые размеры для распределения маркировочных кодов.'),

    # ---- ui.nav.* ----
    'ui.nav.analytics': _ui_tr('Analytics', 'Tahlil', 'Аналитика'),
    'ui.nav.blog': _ui_tr('Blog', 'Blog', 'Блог'),
    'ui.nav.bottle_tracking': _ui_tr('Bottle Tracking', 'Idishni kuzatish', 'Отслеживание тары'),
    'ui.nav.categories': _ui_tr('Categories', 'Kategoriyalar', 'Категории'),
    'ui.nav.dashboard': _ui_tr('Dashboard', 'Boshqaruv paneli', 'Панель управления'),
    'ui.nav.deliveries': _ui_tr('Deliveries', 'Yetkazib berishlar', 'Доставки'),
    'ui.nav.delivery': _ui_tr('Delivery', 'Yetkazib berish', 'Доставка'),
    'ui.nav.delivery_persons': _ui_tr('Delivery Persons', 'Yetkazib beruvchilar', 'Курьеры'),
    'ui.nav.delivery_reports': _ui_tr('Delivery Reports', 'Yetkazib berish hisobotlari', 'Отчёты по доставкам'),
    'ui.nav.eta_accuracy': _ui_tr(
        'Delivery time accuracy',
        'Yetkazib berish vaqti aniqligi',  # NATIVE-READ
        'Точность времени доставки',  # NATIVE-READ
    ),
    'ui.nav.notifications': _ui_tr('Notifications', 'Bildirishnomalar', 'Уведомления'),
    'ui.nav.operators': _ui_tr('Operators', 'Operatorlar', 'Операторы'),
    'ui.nav.orders': _ui_tr('Orders', 'Buyurtmalar', 'Заказы'),
    'ui.nav.products': _ui_tr('Products', 'Mahsulotlar', 'Товары'),
    'ui.nav.settings': _ui_tr('Settings', 'Sozlamalar', 'Настройки'),
    'ui.nav.staff': _ui_tr('Staff', 'Xodimlar', 'Персонал'),
    'ui.nav.staff_management': _ui_tr('Staff Management', 'Xodimlarni boshqarish', 'Управление персоналом'),
    'ui.nav.time_slots': _ui_tr('Time Slots', 'Vaqt oraliqlari', 'Временные слоты'),
    'ui.nav.translations': _ui_tr('Translations', 'Tarjimalar', 'Переводы'),
    'ui.nav.tryouts': _ui_tr('Tryouts', 'Sinovlar', 'Пробники'),
    'ui.nav.users': _ui_tr('Users', 'Foydalanuvchilar', 'Пользователи'),
    'ui.nav.support_inbox': _ui_tr('Support Inbox', 'Qoʻllab-quvvatlash', 'Поддержка'),

    # ---- ui.support.* ----
    'ui.support.title': _ui_tr('Support Inbox', 'Qoʻllab-quvvatlash', 'Поддержка'),
    'ui.support.conversations': _ui_tr('Conversations', 'Suhbatlar', 'Диалоги'),
    'ui.support.no_conversations': _ui_tr('No conversations yet', 'Hozircha suhbatlar yoʻq', 'Пока нет диалогов'),
    'ui.support.search_placeholder': _ui_tr('Search by name or phone', 'Ism yoki telefon boʻyicha qidirish', 'Поиск по имени или телефону'),
    'ui.support.message_placeholder': _ui_tr('Type a message…', 'Xabar yozing…', 'Введите сообщение…'),
    'ui.support.send': _ui_tr('Send', 'Yuborish', 'Отправить'),
    'ui.support.new_message': _ui_tr('New message', 'Yangi xabar', 'Новое сообщение'),
    'ui.support.select_user': _ui_tr('Select a Telegram-connected user', 'Telegramga ulangan foydalanuvchini tanlang', 'Выберите пользователя с Telegram'),
    'ui.support.sent': _ui_tr('Message sent', 'Xabar yuborildi', 'Сообщение отправлено'),
    'ui.support.send_failed': _ui_tr('Failed to send message', 'Xabar yuborilmadi', 'Не удалось отправить сообщение'),
    'ui.support.delivery_failed': _ui_tr('Not delivered', 'Yetkazilmadi', 'Не доставлено'),
    'ui.support.unread': _ui_tr('unread', 'oʻqilmagan', 'непрочитано'),
    'ui.support.empty_thread': _ui_tr('No messages in this conversation', 'Bu suhbatda xabarlar yoʻq', 'В этом диалоге нет сообщений'),
    'ui.support.select_conversation': _ui_tr('Select a conversation to view messages', 'Xabarlarni koʻrish uchun suhbatni tanlang', 'Выберите диалог, чтобы увидеть сообщения'),
    'ui.support.load_earlier': _ui_tr('Load earlier messages', 'Oldingi xabarlarni yuklash', 'Загрузить более ранние сообщения'),

    # ---- ui.upload.* ---- why a photo was refused (admin_ui/src/utils/imageRefusals.js)
    'ui.upload.error.type_not_allowed': _ui_tr(
        'This file type is not accepted. Use one of these: {{types}}.',
        'Bu turdagi fayl qabul qilinmaydi. Quyidagilardan birini tanlang: {{types}}.',
        'Файлы этого типа не принимаются. Используйте один из этих: {{types}}.',
    ),
    'ui.upload.error.content_mismatch': _ui_tr(
        'This file is named .{{extension}}, but it is a different kind of file inside. Open it and save it again as JPG or PNG.',
        'Fayl nomi .{{extension}} bilan tugaydi, lekin ichida boshqa turdagi fayl. Uni ochib, JPG yoki PNG sifatida qayta saqlang.',
        'Файл назван .{{extension}}, но внутри это файл другого типа. Откройте его и сохраните заново как JPG или PNG.',
    ),
    'ui.upload.error.too_large': _ui_tr(
        'This file is too large. The limit is {{max}} MB.',
        'Fayl hajmi juda katta. Ruxsat etilgan hajm: {{max}} MB.',
        'Файл слишком большой. Максимум {{max}} МБ.',
    ),
    'ui.upload.error.too_many_pixels': _ui_tr(
        'This photo has too many pixels. The limit is {{max}} megapixels. Make it smaller and try again.',
        'Rasm oʻlchami juda katta. Ruxsat etilgan chegara: {{max}} megapiksel. Uni kichraytirib, qayta urinib koʻring.',
        'В этом фото слишком много пикселей. Максимум {{max}} мегапикселей. Уменьшите его и попробуйте снова.',
    ),
    'ui.upload.error.unreadable': _ui_tr(
        'This photo could not be opened. The file may be damaged.',
        'Rasmni ochib boʻlmadi. Fayl buzilgan boʻlishi mumkin.',
        'Не удалось открыть фото. Возможно, файл повреждён.',
    ),

    # ---- ui.orders.* ----
    'ui.orders.bottles_returned': _ui_tr('Bottles Returned', 'Qaytarilgan idishlar', 'Возвращено тары'),
    'ui.orders.bottles_returned_hint': _ui_tr('Number of returnable bottles the customer handed back', 'Mijoz qaytargan qaytariladigan idishlar soni', 'Количество возвратной тары, переданной клиентом'),
    'ui.orders.no_customers_found': _ui_tr('No customers found', 'Mijozlar topilmadi', 'Клиенты не найдены'),
    'ui.orders.no_orders': _ui_tr('No orders', 'Buyurtmalar yo\'q', 'Заказов нет'),
    'ui.orders.no_valid_transitions': _ui_tr('No valid status transitions', 'Yaroqli holat o\'tishlari yo\'q', 'Нет допустимых переходов статуса'),
    'ui.orders.payment': _ui_tr('Payment', 'To\'lov', 'Оплата'),
    'ui.orders.search_customer_hint': _ui_tr('Search by name, phone or email', 'Ism, telefon yoki email bo\'yicha qidirish', 'Поиск по имени, телефону или email'),

    # ---- ui.role.* ----
    'ui.role.admin': _ui_tr('Admin', 'Admin', 'Администратор'),
    'ui.role.super_admin': _ui_tr('Super Admin', 'Super admin', 'Супер-администратор'),

    # ---- ui.settings.* ----
    'ui.settings.coming_soon': _ui_tr('Coming soon', 'Tez orada', 'Скоро'),
    'ui.settings.description': _ui_tr('Application settings', 'Ilova sozlamalari', 'Настройки приложения'),
    'ui.settings.title': _ui_tr('Settings', 'Sozlamalar', 'Настройки'),

    # ---- ui.user_menu.* ----
    'ui.user_menu.logout': _ui_tr('Logout', 'Chiqish', 'Выйти'),
    'ui.user_menu.profile': _ui_tr('Profile', 'Profil', 'Профиль'),
    'ui.user_menu.settings': _ui_tr('Settings', 'Sozlamalar', 'Настройки'),

    # ---- ui.users.* ----
    'ui.users.account_unlocked': _ui_tr('Account unlocked', 'Hisob qulfi ochildi', 'Аккаунт разблокирован'),
    'ui.users.actions': _ui_tr('Actions', 'Amallar', 'Действия'),
    'ui.users.activate': _ui_tr('Activate', 'Faollashtirish', 'Активировать'),
    'ui.users.active_cod_debt_count': _ui_tr('Active COD Debts', 'Faol COD qarzlari', 'Активные долги COD'),
    'ui.users.activity': _ui_tr('Activity', 'Faollik', 'Активность'),
    'ui.users.activity_information': _ui_tr('Activity Information', 'Faollik haqida ma\'lumot', 'Информация об активности'),
    'ui.users.add': _ui_tr('Add', 'Qo\'shish', 'Добавить'),
    'ui.users.add_address': _ui_tr('Add Address', 'Manzil qo\'shish', 'Добавить адрес'),
    'ui.users.add_user': _ui_tr('Add User', 'Foydalanuvchi qo\'shish', 'Добавить пользователя'),
    'ui.users.address_create_failed': _ui_tr('Failed to create address', 'Manzil yaratib bo\'lmadi', 'Не удалось создать адрес'),
    'ui.users.address_created': _ui_tr('Address created', 'Manzil yaratildi', 'Адрес создан'),
    'ui.users.address_delete_failed': _ui_tr('Failed to delete address', 'Manzil o\'chirib bo\'lmadi', 'Не удалось удалить адрес'),
    'ui.users.address_deleted': _ui_tr('Address deleted', 'Manzil o\'chirildi', 'Адрес удалён'),
    'ui.users.address_required': _ui_tr('Address is required', 'Manzil talab qilinadi', 'Адрес обязателен'),
    'ui.users.address_title': _ui_tr('Address Title', 'Manzil nomi', 'Название адреса'),
    'ui.users.address_title_placeholder': _ui_tr('e.g. Home, Work', 'Masalan, Uy, Ish', 'Например: Дом, Работа'),
    'ui.users.address_update_failed': _ui_tr('Failed to update address', 'Manzilni yangilab bo\'lmadi', 'Не удалось обновить адрес'),
    'ui.users.address_updated': _ui_tr('Address updated', 'Manzil yangilandi', 'Адрес обновлён'),
    'ui.users.addresses': _ui_tr('Addresses', 'Manzillar', 'Адреса'),
    'ui.users.addresses_load_failed': _ui_tr('Failed to load addresses', 'Manzillarni yuklab bo\'lmadi', 'Не удалось загрузить адреса'),
    'ui.users.admin_notes': _ui_tr('Admin Notes', 'Admin eslatmalari', 'Заметки администратора'),
    'ui.users.amount_collected': _ui_tr('Amount Collected', 'Yig\'ilgan summa', 'Собранная сумма'),
    'ui.users.apartment': _ui_tr('Apartment', 'Xonadon', 'Квартира'),
    'ui.users.apartment_placeholder': _ui_tr('Apartment number', 'Xonadon raqami', 'Номер квартиры'),
    'ui.users.ban': _ui_tr('Ban', 'Bloklash', 'Заблокировать'),
    'ui.users.basic_information': _ui_tr('Basic Information', 'Asosiy ma\'lumot', 'Основная информация'),
    'ui.users.bot': _ui_tr('Bot', 'Bot', 'Бот'),
    'ui.users.building_details': _ui_tr('Building Details', 'Bino tafsilotlari', 'Сведения о здании'),
    'ui.users.cart': _ui_tr('Cart', 'Savat', 'Корзина'),
    'ui.users.cart_product': _ui_tr('Product', 'Mahsulot', 'Товар'),
    'ui.users.cart_quantity': _ui_tr('Quantity', 'Miqdori', 'Количество'),
    'ui.users.cart_unit_price': _ui_tr('Unit price', 'Birlik narxi', 'Цена за единицу'),
    'ui.users.cart_line_total': _ui_tr('Line total', 'Qator jami', 'Сумма строки'),
    'ui.users.cart_item_count': _ui_tr('Items', 'Mahsulotlar', 'Товаров'),
    'ui.users.cart_subtotal': _ui_tr('Subtotal', 'Oraliq jami', 'Подытог'),
    'ui.users.cart_total': _ui_tr('Estimated total', 'Taxminiy jami', 'Примерный итог'),
    'ui.users.cart_updated_at': _ui_tr('Last updated', 'Oxirgi yangilanish', 'Последнее обновление'),
    'ui.users.cart_empty': _ui_tr('Cart is empty.', 'Savat bo\'sh.', 'Корзина пуста.'),
    'ui.users.cart_load_failed': _ui_tr('Failed to load cart', 'Savatni yuklab bo\'lmadi', 'Не удалось загрузить корзину'),
    'ui.users.change_status_confirm': _ui_tr('Confirm status change', 'Holatni o\'zgartirishni tasdiqlang', 'Подтвердите изменение статуса'),
    'ui.users.change_status_title': _ui_tr('Change User Status', 'Foydalanuvchi holatini o\'zgartirish', 'Изменить статус пользователя'),
    'ui.users.cod_restricted': _ui_tr('COD restricted', 'COD cheklangan', 'COD ограничен'),
    'ui.users.cod_statement': _ui_tr('COD Statement', 'COD hisoboti', 'Отчёт COD'),
    'ui.users.contact': _ui_tr('Contact', 'Aloqa', 'Контакт'),
    'ui.users.create': _ui_tr('Create', 'Yaratish', 'Создать'),
    'ui.users.create_new_user': _ui_tr('Create New User', 'Yangi foydalanuvchi yaratish', 'Создать нового пользователя'),
    'ui.users.created': _ui_tr('Created', 'Yaratilgan', 'Создан'),
    'ui.users.default': _ui_tr('Default', 'Standart', 'По умолчанию'),
    # The row menu's way to set a user `inactive` (PUT /admin/users/<id>/status accepts only UserStatus values; the old
    # "Suspend" sent `suspended`, which it refuses).
    'ui.users.deactivate': _ui_tr('Deactivate', 'Faolsizlantirish', 'Деактивировать'),  # NATIVE-READ
    'ui.users.date_of_birth': _ui_tr('Date of Birth', "Tug'ilgan kun", 'День рождения'),
    'ui.users.delete': _ui_tr('Delete', 'O\'chirish', 'Удалить'),
    'ui.users.delete_address_confirm': _ui_tr('Are you sure you want to delete this address?', 'Ushbu manzilni o\'chirishni xohlaysizmi?', 'Вы уверены, что хотите удалить этот адрес?'),
    'ui.users.delivery_info': _ui_tr('Delivery Info', 'Yetkazib berish ma\'lumoti', 'Информация о доставке'),
    'ui.users.delivery_instructions': _ui_tr('Delivery Instructions', 'Yetkazib berish ko\'rsatmalari', 'Инструкции по доставке'),
    'ui.users.delivery_instructions_placeholder': _ui_tr('Optional instructions for the driver', 'Haydovchi uchun ixtiyoriy ko\'rsatmalar', 'Необязательные инструкции для водителя'),
    'ui.users.district': _ui_tr('District', 'Tuman', 'Район'),
    'ui.users.edit_address': _ui_tr('Edit Address', 'Manzilni tahrirlash', 'Редактировать адрес'),
    'ui.users.email': _ui_tr('Email', 'Email', 'Email'),
    'ui.users.email_verified': _ui_tr('Email Verified', 'Email tasdiqlangan', 'Email подтверждён'),
    'ui.users.enter_email_optional': _ui_tr('Enter email (optional)', 'Email kiriting (ixtiyoriy)', 'Введите email (необязательно)'),
    'ui.users.enter_first_name': _ui_tr('Enter first name', 'Ismni kiriting', 'Введите имя'),
    'ui.users.enter_last_name': _ui_tr('Enter last name', 'Familiyani kiriting', 'Введите фамилию'),
    'ui.users.export': _ui_tr('Export', 'Eksport qilish', 'Экспорт'),
    'ui.users.filter_by_status': _ui_tr('Filter by status', 'Holat bo\'yicha filtrlash', 'Фильтр по статусу'),
    'ui.users.first_name': _ui_tr('First Name', 'Ismi', 'Имя'),
    'ui.users.first_name_required': _ui_tr('First name is required', 'Ism talab qilinadi', 'Имя обязательно'),
    'ui.users.floor': _ui_tr('Floor', 'Qavat', 'Этаж'),
    'ui.users.floor_placeholder': _ui_tr('Floor number', 'Qavat raqami', 'Номер этажа'),
    'ui.users.full_address': _ui_tr('Full Address', 'To\'liq manzil', 'Полный адрес'),
    'ui.users.full_address_placeholder': _ui_tr('Street, building, etc.', 'Ko\'cha, bino va h.k.', 'Улица, дом и т.д.'),
    'ui.users.invalid_email': _ui_tr('Invalid email', 'Noto\'g\'ri email', 'Неверный email'),
    'ui.users.invalid_phone': _ui_tr('Invalid phone', 'Noto\'g\'ri telefon', 'Неверный телефон'),
    'ui.users.is_business': _ui_tr('Business', 'Tadbirkor', 'Бизнес'),
    'ui.users.landmark': _ui_tr('Landmark', 'Mo\'ljal', 'Ориентир'),
    'ui.users.landmark_placeholder': _ui_tr('Nearby landmark', 'Yaqin mo\'ljal', 'Ближайший ориентир'),
    'ui.users.language': _ui_tr('Language', 'Til', 'Язык'),
    'ui.users.last_bot_interaction': _ui_tr('Last Bot Interaction', 'Bot bilan oxirgi muloqot', 'Последнее взаимодействие с ботом'),
    'ui.users.last_login': _ui_tr('Last Login', 'Oxirgi kirish', 'Последний вход'),
    'ui.users.last_name': _ui_tr('Last Name', 'Familiya', 'Фамилия'),
    'ui.users.location_details': _ui_tr('Location Details', 'Joylashuv tafsilotlari', 'Сведения о местоположении'),
    'ui.users.locked': _ui_tr('Locked', 'Bloklangan', 'Заблокирован'),
    'ui.users.login': _ui_tr('Login', 'Kirish', 'Логин'),
    'ui.users.na': _ui_tr('N/A', 'Mavjud emas', 'Н/Д'),
    'ui.users.name': _ui_tr('Name', 'Ismi', 'Имя'),
    'ui.users.never': _ui_tr('Never', 'Hech qachon', 'Никогда'),
    'ui.users.no': _ui_tr('No', 'Yo\'q', 'Нет'),
    'ui.users.no_addresses_yet': _ui_tr('No addresses yet', 'Hozircha manzillar yo\'q', 'Адресов пока нет'),
    'ui.users.no_cod_statement': _ui_tr('No COD statement', 'COD hisoboti yo\'q', 'Отчёт COD отсутствует'),
    'ui.users.note': _ui_tr('Note', 'Eslatma', 'Примечание'),
    'ui.users.notes_placeholder': _ui_tr('Add notes', 'Eslatmalar qo\'shing', 'Добавьте примечания'),
    'ui.users.order_number': _ui_tr('Order Number', 'Buyurtma raqami', 'Номер заказа'),
    'ui.users.outstanding_amount': _ui_tr('Outstanding Amount', 'Qoldiq summa', 'Сумма задолженности'),
    'ui.users.pagination_text': _ui_tr('{from}-{to} of {total}', '{from}-{to} / {total}', '{from}-{to} из {total}'),
    'ui.users.phone': _ui_tr('Phone', 'Telefon', 'Телефон'),
    'ui.users.phone_required': _ui_tr('Phone is required', 'Telefon talab qilinadi', 'Телефон обязателен'),
    'ui.users.phone_verified': _ui_tr('Phone Verified', 'Telefon tasdiqlangan', 'Телефон подтверждён'),
    'ui.users.quick_select': _ui_tr('Quick Select', 'Tez tanlash', 'Быстрый выбор'),
    'ui.users.registration_source': _ui_tr('Registration Source', 'Ro\'yxatdan o\'tish manbai', 'Источник регистрации'),
    'ui.users.remove_from_staff': _ui_tr('Remove from staff', 'Xodimlikdan chiqarish', 'Убрать из персонала'),  # NATIVE-READ
    'ui.users.role': _ui_tr('Role', 'Rol', 'Роль'),
    'ui.users.search_placeholder': _ui_tr('Search users...', 'Foydalanuvchilarni qidirish...', 'Поиск пользователей...'),
    'ui.users.select_district': _ui_tr('Select district', 'Tumanni tanlang', 'Выберите район'),
    'ui.users.select_location_on_map': _ui_tr('Select location on map', 'Xaritada joylashuvni tanlang', 'Выберите местоположение на карте'),
    'ui.users.set_as_default': _ui_tr('Set as default', 'Standart qilib o\'rnatish', 'Установить по умолчанию'),
    'ui.users.status': _ui_tr('Status', 'Holati', 'Статус'),
    'ui.users.status_active': _ui_tr('Active', 'Faol', 'Активен'),
    'ui.users.status_banned': _ui_tr('Banned', 'Bloklangan', 'Заблокирован'),
    'ui.users.status_changed_by_admin': _ui_tr('Status changed by admin', 'Holat admin tomonidan o\'zgartirildi', 'Статус изменён администратором'),
    'ui.users.status_inactive': _ui_tr('Inactive', 'Faol emas', 'Неактивен'),
    'ui.users.status_suspended': _ui_tr('Suspended', 'To\'xtatilgan', 'Приостановлен'),
    'ui.users.status_update_failed': _ui_tr('Status update failed', 'Holatni yangilash muvaffaqiyatsiz', 'Не удалось обновить статус'),
    'ui.users.status_updated_success': _ui_tr('Status updated', 'Holat yangilandi', 'Статус обновлён'),
    'ui.users.street': _ui_tr('Street', 'Ko\'cha', 'Улица'),
    'ui.users.street_placeholder': _ui_tr('Street name', 'Ko\'cha nomi', 'Название улицы'),
    'ui.users.telegram_id': _ui_tr('Telegram ID', 'Telegram ID', 'Telegram ID'),
    'ui.users.telegram_information': _ui_tr('Telegram Information', 'Telegram ma\'lumoti', 'Информация Telegram'),
    'ui.users.title_home': _ui_tr('Home', 'Uy', 'Дом'),
    'ui.users.title_other': _ui_tr('Other', 'Boshqa', 'Другое'),
    'ui.users.title_work': _ui_tr('Work', 'Ish', 'Работа'),
    'ui.users.total': _ui_tr('Total', 'Jami', 'Всего'),
    'ui.users.total_amount': _ui_tr('Total Amount', 'Jami summa', 'Общая сумма'),
    'ui.users.total_outstanding_amount': _ui_tr('Total Outstanding Amount', 'Jami qoldiq summa', 'Общая сумма задолженности'),
    'ui.users.unlock': _ui_tr('Unlock', 'Qulfini ochish', 'Разблокировать'),
    'ui.users.unlock_account': _ui_tr('Unlock Account', 'Hisob qulfini ochish', 'Разблокировать аккаунт'),
    'ui.users.unlock_account_confirm': _ui_tr('Are you sure you want to unlock this account?', 'Ushbu hisob qulfini ochishni xohlaysizmi?', 'Вы уверены, что хотите разблокировать аккаунт?'),
    'ui.users.unlock_account_title': _ui_tr('Unlock Account', 'Hisob qulfini ochish', 'Разблокировка аккаунта'),
    'ui.users.unlock_failed': _ui_tr('Failed to unlock account', 'Hisob qulfini ochib bo\'lmadi', 'Не удалось разблокировать аккаунт'),
    'ui.users.updated': _ui_tr('Updated', 'Yangilangan', 'Обновлён'),
    'ui.users.user': _ui_tr('User', 'Foydalanuvchi', 'Пользователь'),
    'ui.users.user_create_failed': _ui_tr('Failed to create user', 'Foydalanuvchi yaratib bo\'lmadi', 'Не удалось создать пользователя'),
    'ui.users.user_created_success': _ui_tr('User created successfully', 'Foydalanuvchi muvaffaqiyatli yaratildi', 'Пользователь успешно создан'),
    'ui.users.user_details': _ui_tr('User Details', 'Foydalanuvchi tafsilotlari', 'Сведения о пользователе'),
    'ui.users.username': _ui_tr('Username', 'Foydalanuvchi nomi', 'Имя пользователя'),
    'ui.users.verified': _ui_tr('Verified', 'Tasdiqlangan', 'Подтверждён'),
    'ui.users.view_details': _ui_tr('View Details', 'Tafsilotlarni ko\'rish', 'Подробнее'),
    'ui.users.yes': _ui_tr('Yes', 'Ha', 'Да'),
}

BACKEND_TRANSLATIONS.update(ADMIN_UI_BACKFILL_TRANSLATIONS)


# ── Public loyalty handbook (/loyalty-guide) + bot entry button ──────────────
# Prose for the customer-facing loyalty program guide. Numbers are interpolated
# at render time from get_loyalty_handbook_context (live program/tier config),
# so these strings stay free of hard-coded amounts. Placeholders: {uzs} {unit}
# {pts} {you} {friend} {orders} {days} {spend} {base} {tier} {mult} {points}.
LOYALTY_GUIDE_TRANSLATIONS = {
    'loyalty_guide.meta.title': _ui_tr(
        'Loyalty Program Guide — Earn, Redeem & Rise',
        "Sodiqlik dasturi qo‘llanmasi — Yig‘ing, sarflang, ko‘tariling",
        'Гид по программе лояльности — копите, тратьте, растите',
    ),
    'loyalty_guide.meta.description': _ui_tr(
        'Everything about the Aqua Element loyalty program: how you earn AquaCoins, tiers and multipliers, expiry, and how to redeem rewards.',
        "Aqua Element sodiqlik dasturi haqida hammasi: AquaCoins qanday yig‘asiz, darajalar va koeffitsiyentlar, amal qilish muddati va mukofotlarni almashtirish.",
        'Всё о программе лояльности Aqua Element: как начисляются AquaCoins, уровни и множители, срок действия и как обменивать награды.',
    ),
    'loyalty_guide.hero.eyebrow': _ui_tr('Aqua Club · Loyalty Program', 'Aqua Club · Sodiqlik dasturi', 'Aqua Club · Программа лояльности'),
    'loyalty_guide.hero.title': _ui_tr('Every drop rewards you.', 'Har bir tomchi sizni mukofotlaydi.', 'Каждая капля вознаграждает вас.'),
    'loyalty_guide.hero.subtitle': _ui_tr(
        "Earn AquaCoins on every order, climb the tiers, and turn your loyalty into real discounts and free water.",
        "Har bir buyurtmada AquaCoins to‘plang, darajalar bo‘ylab ko‘tariling va sodiqligingizni haqiqiy chegirma va bepul suvga aylantiring.",
        "Зарабатывайте AquaCoins за каждый заказ, поднимайтесь по уровням и превращайте лояльность в реальные скидки и бесплатную воду.",
    ),
    'loyalty_guide.hero.cta_primary': _ui_tr('Start earning', "Yig‘ishni boshlash", 'Начать копить'),
    'loyalty_guide.hero.cta_secondary': _ui_tr('See the tiers', "Darajalarni ko‘rish", 'Смотреть уровни'),

    'loyalty_guide.unit.point': _ui_tr('AquaCoin', 'AquaCoin', 'AquaCoin'),
    'loyalty_guide.unit.points': _ui_tr('AquaCoins', 'AquaCoins', 'AquaCoins'),
    'loyalty_guide.unit.uzs': _ui_tr('UZS', "so‘m", 'сум'),

    'loyalty_guide.stat.rate_label': _ui_tr('for every {uzs} {unit} spent', 'har {uzs} {unit} uchun', 'за каждые {uzs} {unit}'),
    'loyalty_guide.stat.welcome_label': _ui_tr('welcome bonus', 'xush kelibsiz bonusi', 'приветственный бонус'),
    'loyalty_guide.stat.tiers_label': _ui_tr('status tiers', 'daraja', 'уровня статуса'),
    'loyalty_guide.stat.multiplier_label': _ui_tr('max AquaCoins rate', 'maksimal AquaCoins', 'макс. множитель'),

    'loyalty_guide.earn.kicker': _ui_tr('Earning', "Yig‘ish", 'Начисление'),
    'loyalty_guide.earn.title': _ui_tr('How you earn AquaCoins', "AquaCoins qanday yig‘asiz", 'Как вы зарабатываете AquaCoins'),
    'loyalty_guide.earn.subtitle': _ui_tr(
        "Easy ways to grow your balance — most of them happen automatically.",
        "Balansingizni oshirishning oson yo‘llari — aksariyati avtomatik.",
        "Простые способы пополнить баланс — большинство срабатывает автоматически.",
    ),
    'loyalty_guide.earn.purchase_title': _ui_tr('Every order', 'Har bir buyurtma', 'Каждый заказ'),
    'loyalty_guide.earn.purchase_desc': _ui_tr(
        'Earn 1 AquaCoin for every {uzs} {unit} you spend — then multiplied by your tier rate.',
        "Sarflagan har {uzs} {unit} uchun 1 AquaCoin oling — so‘ng darajangiz koeffitsiyentiga ko‘paytiriladi.",
        'Получайте 1 AquaCoin за каждые {uzs} {unit} — затем сумма умножается на множитель вашего уровня.',
    ),
    'loyalty_guide.earn.welcome_title': _ui_tr('Welcome gift', "Xush kelibsiz sovg‘asi", 'Приветственный подарок'),
    'loyalty_guide.earn.welcome_desc': _ui_tr(
        'Get {pts} AquaCoins the moment you join. Our gift to start you off.',
        "Qo‘shilishingiz bilan {pts} AquaCoins oling. Boshlashingiz uchun sovg‘amiz.",
        'Получите {pts} AquaCoins сразу при регистрации. Наш подарок для старта.',
    ),
    'loyalty_guide.earn.referral_title': _ui_tr('Invite friends', "Do‘stlarni taklif qiling", 'Приглашайте друзей'),
    'loyalty_guide.earn.referral_desc': _ui_tr(
        'Invite a friend: you get {you} AquaCoins and they get {friend}, after their first delivered and paid order.',
        "Do‘stingizni taklif qiling: ularning birinchi yetkazib berilgan va to‘langan buyurtmasidan so‘ng siz {you} AquaCoins, ular {friend} AquaCoins olasiz.",
        'Пригласите друга: вы получите {you} AquaCoins, а он — {friend}, после его первого доставленного и оплаченного заказа.',
    ),
    'loyalty_guide.earn.birthday_title': _ui_tr('Birthday bonus', "Tug‘ilgan kun bonusi", 'Бонус на день рождения'),
    'loyalty_guide.earn.birthday_desc': _ui_tr(
        "Celebrate with {pts} bonus AquaCoins on your birthday.",
        "Tug‘ilgan kuningizda {pts} bonus AquaCoins bilan nishonlang.",
        "Отпразднуйте с {pts} бонусными AquaCoins в день рождения.",
    ),
    'loyalty_guide.earn.streak_title': _ui_tr('Order streak', 'Buyurtmalar seriyasi', 'Серия заказов'),
    'loyalty_guide.earn.streak_desc': _ui_tr(
        'Place {orders} orders within {days} days and earn a {pts}-AquaCoin streak bonus.',
        '{days} kun ichida {orders} ta buyurtma bering va {pts} AquaCoinlik seriya bonusini oling.',
        'Сделайте {orders} заказа за {days} дней и получите бонус серии в {pts} AquaCoins.',
    ),
    'loyalty_guide.earn.streak_line': _ui_tr(
        "{orders} orders within {days} days earn you +{pts} {unit}",
        "{days} kun ichida {orders} ta buyurtma uchun +{pts} {unit}",
        # Plural-safe: "Заказов: 5 за 21 дн." reads right for any count.
        "Заказов: {orders} за {days} дн. — бонус +{pts} {unit}",
    ),
    'loyalty_guide.earn.streak_min': _ui_tr(
        'each order ≥ {uzs} {unit}',
        'har bir buyurtma ≥ {uzs} {unit}',
        'каждый заказ ≥ {uzs} {unit}',
    ),
    'loyalty_guide.earn.consec_title': _ui_tr(
        "Consecutive streaks", 'Ketma-ket seriyalar', 'Серии подряд'),
    'loyalty_guide.earn.consec_and': _ui_tr('and', 'va', 'и'),
    'loyalty_guide.earn.consec_or': _ui_tr('or', 'yoki', 'или'),
    'loyalty_guide.earn.consec_line_all': _ui_tr(
        "Achieve {strikes} {n} times in a row to earn +{pts} {unit}",
        "«{strikes}» shartini ketma-ket {n} marta bajaring va +{pts} {unit} oling",
        "Выполните {strikes} {n} раз подряд и получите +{pts} {unit}"),
    'loyalty_guide.earn.consec_line_any': _ui_tr(
        "Achieve {strikes} {n} times in a row to earn +{pts} {unit}",
        "«{strikes}» shartlaridan birini ketma-ket {n} marta bajaring va +{pts} {unit} oling",
        "Выполните {strikes} {n} раз подряд и получите +{pts} {unit}"),
    'loyalty_guide.faq.q9': _ui_tr(
        'How do consecutive-streak rewards work?',
        'Ketma-ket seriya mukofotlari qanday ishlaydi?',
        'Как работают награды за серии подряд?'),
    'loyalty_guide.faq.a9': _ui_tr(
        'Keep achieving the same order goal in consecutive periods. Reach the required number of consecutive achievements and you earn bonus AquaCoins — then it repeats. Skipping a period resets the streak.',
        "Bir xil buyurtma maqsadini ketma-ket davrlarda bajaring. Talab qilingan ketma-ket bajarishlar soniga yeting va bonus AquaCoins olasiz — keyin u takrorlanadi. Davrni o‘tkazib yuborsangiz seriya nolga tushadi.",
        'Достигайте одной и той же цели по заказам в последовательные периоды. Наберите нужное число последовательных достижений и получите бонусные AquaCoins — затем всё повторяется. Пропуск периода сбрасывает серию.'),
    # Which orders get the tier discount. Appended to the FAQ (accordion +
    # FAQPage JSON-LD) only when some tier carries a rate - same condition as
    # the tier-grid footnote. NO literal percentage.
    'loyalty_guide.faq.q10': _ui_tr(
        'Which orders get my tier discount?',
        "Daraja chegirmasi qaysi buyurtmalarga qo‘llaniladi?",
        'К каким заказам применяется скидка уровня?'),
    'loyalty_guide.faq.a10': _ui_tr(
        "Every order you place yourself in our Telegram bot or on our website and pay on delivery in cash. It's taken off automatically at checkout: our thank-you for ordering in the bot or on the website.",
        "Telegram botimiz yoki saytimiz orqali o‘zingiz beradigan va yetkazib berishda naqd to‘laydigan har bir buyurtmangizga. Chegirma rasmiylashtirishda avtomatik qo‘llaniladi — bu bot yoki sayt orqali buyurtma berganingiz uchun minnatdorchiligimiz.",
        'К каждому заказу, который вы оформляете сами в нашем Telegram-боте или на сайте и оплачиваете при доставке наличными. Скидка применяется автоматически при оформлении — это наша благодарность за заказ в боте или на сайте.'),
    'loyalty_guide.earn.surprise_title': _ui_tr('Surprise rewards', 'Kutilmagan mukofotlar', 'Сюрприз-награды'),
    'loyalty_guide.earn.surprise_desc': _ui_tr(
        "Every now and then we surprise members who order with a little extra — a bonus of AquaCoins that lands in your balance when you least expect it. No schedule, no formula; that's what keeps it a surprise.",
        "Vaqti-vaqti bilan buyurtma bergan a’zolarni kichik sovg‘a bilan xursand qilamiz — siz kutmagan paytda balansingizga AquaCoins bonusi tushadi. Jadval ham, formula ham yo‘q; mana shu uni chinakam syurprizga aylantiradi.",
        'Время от времени мы радуем участников, которые делают заказы, приятным бонусом — AquaCoins появляются на вашем балансе тогда, когда вы меньше всего этого ждёте. Без расписания и без формул — именно это и делает его сюрпризом.',
    ),

    'loyalty_guide.example.title': _ui_tr('See it in action', "Amalda ko‘ring", 'Пример расчёта'),
    'loyalty_guide.example.body': _ui_tr(
        "Spend {spend} {unit} as a {tier} tier member and you'll earn {base} base AquaCoins × {mult} = {points} AquaCoins.",
        "{tier} darajasidagi a’zo sifatida {spend} {unit} sarflang va {base} asosiy AquaCoins × {mult} = {points} AquaCoins yig‘asiz.",
        'Потратьте {spend} {unit} как участник уровня {tier} — и получите {base} базовых AquaCoins × {mult} = {points} AquaCoins.',
    ),

    # --- Referral section (dedicated "How referrals work" flow) ---
    'loyalty_guide.referral.kicker': _ui_tr('Refer & earn', "Taklif qiling va yig‘ing", 'Приглашайте и зарабатывайте'),
    'loyalty_guide.referral.title': _ui_tr(
        'Invite friends, earn together',
        "Do‘stlarni taklif qiling — birga yig‘ing",
        'Приглашайте друзей — зарабатывайте вместе',
    ),
    'loyalty_guide.referral.subtitle': _ui_tr(
        'Share your personal link. When a friend joins and completes their first order, you get {you} AquaCoins and they get {friend}.',
        "Shaxsiy havolangizni ulashing. Do‘stingiz qo‘shilib, birinchi buyurtmasini yakunlaganda siz {you} AquaCoins, u esa {friend} AquaCoins oladi.",
        'Поделитесь своей персональной ссылкой. Когда друг зарегистрируется и завершит первый заказ, вы получите {you} AquaCoins, а он — {friend}.',
    ),
    'loyalty_guide.referral.s1_title': _ui_tr('Share your link', 'Havolangizni ulashing', 'Поделитесь ссылкой'),
    'loyalty_guide.referral.s1_desc': _ui_tr(
        'Open the Loyalty section in our Telegram bot to get your personal referral link, then send it to a friend.',
        "Telegram botimizdagi Sodiqlik bo‘limini ochib, shaxsiy referal havolangizni oling va do‘stingizga yuboring.",
        'Откройте раздел «Лояльность» в нашем Telegram-боте, получите персональную реферальную ссылку и отправьте другу.',
    ),
    'loyalty_guide.referral.s2_title': _ui_tr('Your friend joins', "Do‘stingiz qo‘shiladi", 'Друг присоединяется'),
    'loyalty_guide.referral.s2_desc': _ui_tr(
        'They open your link, register and start ordering. The referral now shows as Pending.',
        "U havolangizni ochadi, ro‘yxatdan o‘tadi va buyurtma bera boshlaydi. Referal endi «Kutilmoqda» holatida ko‘rinadi.",
        'Он переходит по ссылке, регистрируется и начинает заказывать. Реферал отображается как «Ожидается».',
    ),
    'loyalty_guide.referral.s3_title': _ui_tr('You both earn', "Ikkalangiz ham yig‘asiz", 'Вы оба зарабатываете'),
    'loyalty_guide.referral.s3_desc': _ui_tr(
        "Once your friend's first order is delivered and fully paid, you get {you} AquaCoins and they get {friend} — added automatically.",
        "Do‘stingizning birinchi buyurtmasi yetkazib berilib, to‘liq to‘langach, siz {you} AquaCoins, u esa {friend} AquaCoins olasiz — avtomatik qo‘shiladi.",
        'Как только первый заказ друга доставлен и полностью оплачен, вы получаете {you} AquaCoins, а он — {friend} — начисляется автоматически.',
    ),
    'loyalty_guide.referral.note_title': _ui_tr(
        'When does a referral count?',
        'Referal qachon hisobga olinadi?',
        'Когда реферал засчитывается?',
    ),
    'loyalty_guide.referral.note_body': _ui_tr(
        "A referral is successful only when your friend's first order is both delivered and fully paid. Until then it stays Pending — a delivered order that hasn't been paid yet (for example, cash on delivery awaiting collection) does not count.",
        "Referal faqat do‘stingizning birinchi buyurtmasi yetkazib berilib, to‘liq to‘langandagina muvaffaqiyatli hisoblanadi. Shu paytgacha u «Kutilmoqda» bo‘lib qoladi — yetkazib berilgan, ammo hali to‘lanmagan buyurtma (masalan, yetkazib berishda naqd to‘lov hali yig‘ilmagan) hisobga olinmaydi.",
        'Реферал считается успешным, только когда первый заказ друга доставлен и полностью оплачен. До этого он остаётся «Ожидается» — доставленный, но ещё не оплаченный заказ (например, наличными при доставке, оплата ещё не получена) не засчитывается.',
    ),
    'loyalty_guide.referral.timing': _ui_tr(
        'Bonuses are granted automatically and may take up to a day to appear after the order is delivered and paid.',
        "Bonuslar avtomatik qo‘shiladi va buyurtma yetkazib berilib, to‘langach paydo bo‘lishi bir kungacha vaqt olishi mumkin.",
        'Бонусы начисляются автоматически и могут появиться в течение суток после доставки и оплаты заказа.',
    ),

    'loyalty_guide.tiers.kicker': _ui_tr('Status', 'Maqom', 'Статус'),
    'loyalty_guide.tiers.title': _ui_tr('Climb the tiers', "Darajalar bo‘ylab ko‘tariling", 'Поднимайтесь по уровням'),
    'loyalty_guide.tiers.subtitle': _ui_tr(
        "The more AquaCoins you earn, the higher you rise — and the faster every future AquaCoin adds up.",
        "Qancha ko‘p AquaCoins yig‘sangiz, shuncha yuqori ko‘tarilasiz — va har bir kelajakdagi AquaCoin tezroq to‘planadi.",
        "Чем больше AquaCoins вы зарабатываете, тем выше поднимаетесь — и тем быстрее растут будущие AquaCoins.",
    ),
    'loyalty_guide.tier.from': _ui_tr('From {pts} AquaCoins', '{pts} AquaCoinsdan', 'От {pts} AquaCoins'),
    'loyalty_guide.tier.label_multiplier': _ui_tr('AquaCoins rate', 'AquaCoins koeffitsiyenti', 'множитель'),
    # The tier discount is a perk of orders the customer places themselves in
    # our Telegram bot or on our website (paid on delivery). The stat label and
    # the perk bullet are the two places the card publishes the rate, so both
    # name the channel. The rate itself is always the {pct} parameter.
    'loyalty_guide.tier.label_discount': _ui_tr(
        'bot & website discount', 'bot va sayt chegirmasi', 'скидка в боте и на сайте'
    ),

    # Tier NAMES are model-translatable (LoyaltyTierConfig.name entity translations,
    # editable in admin) — intentionally NOT seeded here as static keys.
    #
    # Multiplier & discount perks are SHARED, config-driven keys rendered per tier
    # from live LoyaltyTierConfig; the discount bullet is hidden at 0%.
    'loyalty_guide.tier.perk_multiplier': _ui_tr('{mult}× AquaCoins on every order', 'Har buyurtmada {mult}× AquaCoins', '{mult}× AquaCoins за каждый заказ'),
    'loyalty_guide.tier.perk_discount': _ui_tr(
        '{pct}% off orders you place in our bot or on our website, paid on delivery',
        "Botimiz yoki saytimiz orqali beriladigan, yetkazib berishda to‘lanadigan buyurtmalarga {pct}% chegirma",
        'Скидка {pct}% на заказы в нашем боте или на сайте с оплатой при доставке',
    ),
    # Quiet fine-print footnote anchored to the tier stat's `*` marker (see
    # loyalty_guide.html) — states the rule (bot/website perk, paid on delivery;
    # subscription deliveries keep the subscription price) once. Replaces the earlier dedicated COD section, which
    # the owner found too loud for what is a small disclosure. Rendered once,
    # beneath the tier grid, only when some active tier carries a rate. NO
    # literal percentage — the rate itself is always the {pct} parameter
    # elsewhere on the card.
    'loyalty_guide.tier.discount_footnote': _ui_tr(
        "* Your tier discount is a perk of ordering in our Telegram bot or on our website: it's taken off automatically when you place the order yourself and pay on delivery in cash. Subscription deliveries keep their own subscription price; your tier perk is there whenever you place an extra order in the bot or on the website.",
        "* Daraja chegirmasi — Telegram botimiz yoki saytimiz orqali buyurtma berishning afzalligi: buyurtmani o‘zingiz berib, yetkazib berishda naqd to‘laganingizda u avtomatik qo‘llaniladi. Obuna yetkazmalari o‘z obuna narxida qoladi; bot yoki sayt orqali qo‘shimcha buyurtma berganingizda daraja bonusingiz doim siz bilan.",
        '* Скидка уровня — преимущество заказа в нашем Telegram-боте и на сайте: она применяется автоматически, когда вы оформляете заказ сами и оплачиваете при доставке наличными. Доставки по подписке идут по своей цене подписки; бонус уровня всегда ждёт вас, когда вы оформляете дополнительный заказ в боте или на сайте.',
    ),

    # Tagline + qualitative benefit bullets are keyed by tier display_order (0=lowest
    # tier), a rename-proof identity — renaming a tier never drops its handbook copy.
    'loyalty_guide.tier.0.tagline': _ui_tr('Where every member starts', "Har bir a’zo shu yerdan boshlaydi", 'С этого начинают все'),
    'loyalty_guide.tier.0.benefit1': _ui_tr('Full access to the rewards catalog', "Mukofotlar katalogiga to‘liq kirish", 'Полный доступ к каталогу наград'),
    'loyalty_guide.tier.0.benefit2': _ui_tr('Standard delivery, always free', 'Standart yetkazib berish, doim bepul', 'Стандартная доставка, всегда бесплатно'),

    # Tiers 1-3 list only their live multiplier and discount: the support / VIP / manager perks were promises the
    # business does not make (owner, 2026-11-13), and their rows are deleted on dev and prod.
    'loyalty_guide.tier.1.tagline': _ui_tr('For our regulars', 'Doimiy mijozlarimiz uchun', 'Для постоянных клиентов'),

    'loyalty_guide.tier.2.tagline': _ui_tr('For true water lovers', 'Haqiqiy suv ixlosmandlari uchun', 'Для настоящих ценителей воды'),

    'loyalty_guide.tier.3.tagline': _ui_tr('Our most valued members', "Eng qadrli a’zolarimiz", 'Самые ценные участники'),

    'loyalty_guide.promo.title': _ui_tr('How tier promotion works', 'Daraja oshirish qanday ishlaydi', 'Как происходит повышение уровня'),
    'loyalty_guide.promo.s1_title': _ui_tr('Cross a threshold', "Chegaradan o‘ting", 'Преодолейте порог'),
    'loyalty_guide.promo.s1_desc': _ui_tr(
        "Reach a tier's AquaCoin threshold and you're upgraded instantly — no waiting.",
        "Daraja AquaCoins chegarasiga yeting va darhol ko‘tarilasiz — kutishsiz.",
        'Достигните порога уровня — и повышение происходит мгновенно, без ожидания.',
    ),
    'loyalty_guide.promo.s2_title': _ui_tr("Locked in for {days} days", "{days} kunga mustahkamlanadi", "Закреплён на {days} дней"),
    'loyalty_guide.promo.s2_desc': _ui_tr(
        "Your new tier is guaranteed for {days} days — you won't be downgraded while you stay active.",
        "Yangi darajangiz {days} kunga kafolatlanadi — faol bo‘lib turganingizda pasaytirilmaysiz.",
        'Ваш новый уровень гарантирован на {days} дней — вы не понизитесь, пока остаётесь активны.',
    ),
    'loyalty_guide.promo.s3_title': _ui_tr('Stay active', "Faol bo‘ling", 'Оставайтесь активны'),
    'loyalty_guide.promo.s3_desc': _ui_tr(
        'Keep ordering to refresh your status and hold your tier — or climb to the next one.',
        "Maqomingizni yangilash va darajangizni saqlash uchun buyurtma berishda davom eting — yoki keyingisiga ko‘tariling.",
        'Продолжайте заказывать, чтобы обновлять статус и сохранять уровень — или подняться выше.',
    ),
    'loyalty_guide.rolling.title': _ui_tr("Your status uses the last {days} days.", "Maqomingiz so‘nggi {days} kunga asoslanadi.", "Статус считается за последние {days} дней."),
    'loyalty_guide.rolling.body': _ui_tr(
        'Only AquaCoins earned in the trailing {days} days count toward your tier. Spending AquaCoins on rewards never changes your status.',
        "Faqat so‘nggi {days} kun ichida yig‘ilgan AquaCoins darajangizga hisoblanadi. Mukofotlarga AquaCoins sarflash maqomingizni o‘zgartirmaydi.",
        'К уровню учитываются только AquaCoins за последние {days} дней. Трата AquaCoins на награды никогда не меняет статус.',
    ),

    'loyalty_guide.twopoints.kicker': _ui_tr('Good to know', "Bilib qo‘ying", 'Важно знать'),
    'loyalty_guide.twopoints.title': _ui_tr('Two kinds of AquaCoins', 'Ikki xil AquaCoins', 'Два вида AquaCoins'),
    'loyalty_guide.twopoints.balance_title': _ui_tr('Spendable balance', 'Sarflanadigan balans', 'Доступный баланс'),
    'loyalty_guide.twopoints.balance_desc': _ui_tr(
        'The AquaCoins you can redeem right now for discounts and free products.',
        'Hozir chegirma va bepul mahsulotlarga almashtira oladigan AquaCoins.',
        'AquaCoins, которые можно прямо сейчас обменять на скидки и товары.',
    ),
    'loyalty_guide.twopoints.status_title': _ui_tr('Status AquaCoins', 'Maqom AquaCoins', 'Статусные AquaCoins'),
    'loyalty_guide.twopoints.status_desc': _ui_tr(
        'AquaCoins earned in the last {days} days. These decide your tier — and redeeming never reduces them.',
        "So‘nggi {days} kun ichida yig‘ilgan AquaCoins. Ular darajangizni belgilaydi — va almashtirish ularni kamaytirmaydi.",
        'AquaCoins за последние {days} дней. Они определяют уровень — и обмен их не уменьшает.',
    ),
    'loyalty_guide.twopoints.note': _ui_tr(
        'Redeeming rewards never lowers your tier. Spend your balance freely — your status stays.',
        'Mukofotlarni almashtirish darajangizni hech qachon pasaytirmaydi. Balansingizni bemalol sarflang — maqomingiz saqlanadi.',
        'Обмен наград никогда не понижает уровень. Тратьте баланс свободно — статус сохраняется.',
    ),

    'loyalty_guide.rewards.kicker': _ui_tr('Rewards', 'Mukofotlar', 'Награды'),
    'loyalty_guide.rewards.title': _ui_tr("Rewards you'll love", 'Sizga yoqadigan mukofotlar', 'Награды, которые вам понравятся'),
    'loyalty_guide.rewards.subtitle': _ui_tr(
        'Turn your AquaCoins into savings on the water you already order.',
        'AquaCoins allaqachon buyurtma qilayotgan suvingizdagi tejamga aylantiring.',
        'Превратите AquaCoins в экономию на воде, которую вы и так заказываете.',
    ),
    'loyalty_guide.rewards.discount_title': _ui_tr('Discounts', 'Chegirmalar', 'Скидки'),
    'loyalty_guide.rewards.discount_desc': _ui_tr(
        'Knock a fixed amount off your order total at checkout.',
        "To‘lov paytida buyurtma summangizdan belgilangan miqdorni chegiring.",
        'Снижайте сумму заказа на фиксированную величину при оформлении.',
    ),
    'loyalty_guide.rewards.product_title': _ui_tr('Free products', 'Bepul mahsulotlar', 'Бесплатные товары'),
    'loyalty_guide.rewards.product_desc': _ui_tr(
        'Add a free bottle of water straight to your order.',
        "Buyurtmangizga bepul suv shishasini qo‘shing.",
        'Добавьте бесплатную бутылку воды прямо в заказ.',
    ),
    'loyalty_guide.redeem.title': _ui_tr('How to redeem', 'Qanday almashtirish', 'Как обменять'),
    'loyalty_guide.redeem.s1': _ui_tr(
        "Pick a reward at checkout on the website or in our Telegram bot.",
        "Saytda yoki Telegram botda to‘lov paytida mukofotni tanlang.",
        "Выберите награду при оформлении заказа на сайте или в Telegram-боте.",
    ),
    'loyalty_guide.redeem.s2': _ui_tr('Your AquaCoins are deducted instantly.', 'AquaCoins darhol yechib olinadi.', 'AquaCoins списываются мгновенно.'),
    'loyalty_guide.redeem.s3': _ui_tr(
        'The discount or free item applies to that order.',
        "Chegirma yoki bepul mahsulot o‘sha buyurtmaga qo‘llaniladi.",
        'Скидка или бесплатный товар применяется к этому заказу.',
    ),
    'loyalty_guide.redeem.note': _ui_tr(
        'One reward per order. Some rewards have a minimum order value. Cancel an order and your AquaCoins are refunded.',
        "Har buyurtmaga bitta mukofot. Ba’zi mukofotlarda minimal buyurtma summasi bor. Buyurtmani bekor qilsangiz, AquaCoins qaytariladi.",
        'Одна награда на заказ. У некоторых наград есть минимальная сумма заказа. При отмене заказа AquaCoins возвращаются.',
    ),

    'loyalty_guide.expiry.title': _ui_tr('Make them count.', 'AquaCoins ishlating.', 'Используйте вовремя.'),
    'loyalty_guide.expiry.body': _ui_tr(
        "AquaCoins are valid for {days} days from the day you earn them, and we always use your oldest AquaCoins first — so use them before they expire.",
        "AquaCoins yig‘ilgan kundan {days} kun amal qiladi va biz doim eng eski AquaCoins birinchi ishlatamiz — shuning uchun ularni muddati tugashidan oldin ishlating.",
        "AquaCoins действуют {days} дней с момента начисления, и мы всегда используем самые старые AquaCoins первыми — поэтому тратьте их, пока срок не истёк.",
    ),
    'loyalty_guide.delivery_note': _ui_tr(
        'Delivery is always free — you never spend AquaCoins on it.',
        'Yetkazib berish doim bepul — bunga hech qachon AquaCoins sarflamaysiz.',
        'Доставка всегда бесплатна — AquaCoins на неё не тратятся.',
    ),

    'loyalty_guide.faq.kicker': _ui_tr('FAQ', 'Savol-javob', 'Вопросы и ответы'),
    'loyalty_guide.faq.title': _ui_tr('Questions, answered', 'Savollarga javoblar', 'Ответы на вопросы'),
    'loyalty_guide.faq.q1': _ui_tr('Do my AquaCoins expire?', 'AquaCoins muddati tugaydimi?', 'Сгорают ли мои AquaCoins?'),
    'loyalty_guide.faq.a1': _ui_tr(
        'Yes — AquaCoins stay valid for {days} days from when you earn them. We always spend your oldest AquaCoins first.',
        "Ha — AquaCoins yig‘ilgan kundan {days} kun amal qiladi. Biz doim eng eski AquaCoins birinchi sarflaymiz.",
        'Да — AquaCoins действуют {days} дней с момента начисления. Сначала всегда расходуются самые старые.',
    ),
    'loyalty_guide.faq.q2': _ui_tr('Does redeeming rewards lower my tier?', 'Mukofot almashtirish darajamni pasaytiradimi?', 'Понижает ли обмен наград мой уровень?'),
    'loyalty_guide.faq.a2': _ui_tr(
        "No. Your tier is based on the AquaCoins you've earned, not your spendable balance. Redeem freely — your status stays.",
        "Yo‘q. Darajangiz sarflanadigan balansga emas, yig‘gan AquaCoins miqdoringizga asoslanadi. Bemalol almashtiring — maqomingiz saqlanadi.",
        'Нет. Уровень зависит от заработанных AquaCoins, а не от доступного баланса. Обменивайте свободно — статус сохраняется.',
    ),
    'loyalty_guide.faq.q3': _ui_tr('How is my tier decided?', 'Darajam qanday aniqlanadi?', 'Как определяется мой уровень?'),
    'loyalty_guide.faq.a3': _ui_tr(
        "By the AquaCoins you earn in the last {days} days. Cross a threshold and you're upgraded instantly, then locked in.",
        "So‘nggi {days} kun ichida yig‘gan AquaCoins bo‘yicha. Chegaradan o‘tsangiz, darhol ko‘tarilasiz va daraja mustahkamlanadi.",
        "По AquaCoins, заработанным за последние {days} дней. Преодолели порог — повышение мгновенно, затем уровень закрепляется.",
    ),
    'loyalty_guide.faq.q4': _ui_tr('How do I redeem a reward?', 'Mukofotni qanday almashtiraman?', 'Как обменять награду?'),
    'loyalty_guide.faq.a4': _ui_tr(
        "Pick a reward at checkout on the website or in our Telegram bot. Your AquaCoins are deducted and the benefit applies to that order.",
        "Saytda yoki Telegram botimizda to‘lov paytida mukofotni tanlang. AquaCoins yechiladi va imtiyoz o‘sha buyurtmaga qo‘llaniladi.",
        "Выберите награду при оформлении заказа на сайте или в Telegram-боте. AquaCoins спишутся, а выгода применится к заказу.",
    ),
    'loyalty_guide.faq.q5': _ui_tr('Where can I see my balance and tier?', "Balans va darajamni qayerdan ko‘raman?", 'Где посмотреть баланс и уровень?'),
    'loyalty_guide.faq.a5': _ui_tr(
        'Open the Loyalty section in our Telegram bot, or your account on the website — your balance, tier and history are all there.',
        "Telegram botimizdagi Sodiqlik bo‘limini yoki saytdagi hisobingizni oching — balans, daraja va tarix shu yerda.",
        'Откройте раздел «Лояльность» в Telegram-боте или личный кабинет на сайте — там баланс, уровень и история.',
    ),
    'loyalty_guide.faq.q6': _ui_tr('Is delivery free?', 'Yetkazib berish bepulmi?', 'Доставка бесплатная?'),
    'loyalty_guide.faq.a6': _ui_tr(
        'Yes, delivery is always free — you never need to spend AquaCoins on it.',
        'Ha, yetkazib berish doim bepul — bunga AquaCoins sarflash shart emas.',
        'Да, доставка всегда бесплатна — тратить на неё AquaCoins не нужно.',
    ),
    'loyalty_guide.faq.q7': _ui_tr(
        'When does a referral count as successful?',
        'Referal qachon muvaffaqiyatli hisoblanadi?',
        'Когда реферал считается успешным?',
    ),
    'loyalty_guide.faq.a7': _ui_tr(
        "When your invited friend's first order is both delivered and fully paid. Until then it shows as Pending; once both are done, you and your friend receive your AquaCoins automatically.",
        "Taklif qilgan do‘stingizning birinchi buyurtmasi yetkazib berilib, to‘liq to‘langanda. Shu paytgacha u «Kutilmoqda» bo‘lib turadi; ikkala shart bajarilgach, siz va do‘stingiz AquaCoins avtomatik olasiz.",
        'Когда первый заказ приглашённого друга доставлен и полностью оплачен. До этого он показывается как «Ожидается»; после выполнения обоих условий вы и ваш друг получаете AquaCoins автоматически.',
    ),
    'loyalty_guide.faq.q8': _ui_tr(
        'What are surprise rewards?',
        'Kutilmagan mukofotlar nima?',
        'Что такое сюрприз-награды?',
    ),
    'loyalty_guide.faq.a8': _ui_tr(
        "Exactly what the name says — a little delight. Once in a while, members who order are picked at random to receive a bonus of AquaCoins. We won't say when it happens or how much it'll be; just keep ordering, and one might quietly land in your balance.",
        "Nomidan ko‘rinib turibdi — yoqimli kutilmagan sovg‘a. Vaqti-vaqti bilan buyurtma bergan a’zolar tasodifan tanlanib, AquaCoins bonusini oladi. Qachon va qancha bo‘lishini aytmaymiz; faqat buyurtma berishda davom eting — bonus balansingizga sokin tushib qolishi mumkin.",
        'Ровно то, что следует из названия, — приятный сюрприз. Время от времени участники, которые делают заказы, случайно выбираются для бонуса AquaCoins. Мы не скажем, когда это случится и сколько это будет; просто продолжайте заказывать — и он может тихо появиться на вашем балансе.',
    ),

    'loyalty_guide.cta.title': _ui_tr('Ready to start earning?', "Yig‘ishni boshlashga tayyormisiz?", 'Готовы начать копить?'),
    'loyalty_guide.cta.body': _ui_tr(
        'Every bottle brings you closer to your next reward. Place an order and watch your AquaCoins grow.',
        "Har bir shisha sizni keyingi mukofotingizga yaqinlashtiradi. Buyurtma bering va AquaCoins o‘sishini kuzating.",
        'Каждая бутылка приближает вас к следующей награде. Сделайте заказ и наблюдайте, как растут AquaCoins.',
    ),
    'loyalty_guide.cta.button': _ui_tr('Order now', 'Hozir buyurtma berish', 'Заказать сейчас'),

    # Bot entry button (Telegram Loyalty menu → opens /loyalty-guide).
    'telegram.loyalty.guide_button': _ui_tr('How it works', 'Qanday ishlaydi', 'Как это работает'),

    # Web storefront (loyalty.html / my_account.html) — the migrated English
    # AquaCoins strings are keyed by their English text via the |t filter, so
    # these provide the uz/ru localizations. The coin name stays Latin.
    'AquaCoins': _ui_tr('AquaCoins', 'AquaCoins', 'AquaCoins'),
    'AquaCoins Balance': _ui_tr('AquaCoins Balance', 'AquaCoins balansi', 'Баланс AquaCoins'),
    'AquaCoins to next tier': _ui_tr(
        'AquaCoins to next tier',
        'keyingi darajagacha AquaCoins',
        'AquaCoins до следующего уровня',
    ),
    'Blue Stream AquaCoins': _ui_tr('Blue Stream AquaCoins', 'Blue Stream AquaCoins', 'Blue Stream AquaCoins'),
    'Earn AquaCoins with every purchase, build streaks, and unlock exclusive rewards': _ui_tr(
        'Earn AquaCoins with every purchase, build streaks, and unlock exclusive rewards',
        "Har bir xariddan AquaCoins yig'ing, streaklar to'plang va eksklyuziv mukofotlarni oching",
        'Зарабатывайте AquaCoins с каждой покупкой, копите серии и открывайте эксклюзивные награды',
    ),
    'Earn 1 AquaCoin for every 250 UZS spent. Higher tiers earn up to 2x coins!': _ui_tr(
        'Earn 1 AquaCoin for every 250 UZS spent. Higher tiers earn up to 2x coins!',
        "Har 250 so'm uchun 1 AquaCoin oling. Yuqori darajalar 2 baravargacha AquaCoins beradi!",
        'Получайте 1 AquaCoin за каждые 250 UZS. Высокие уровни дают до 2x AquaCoins!',
    ),
    'AquaCoins History': _ui_tr(
        'AquaCoins History',
        'AquaCoins tarixi',
        'История AquaCoins',
    ),
    'AquaCoins Earned': _ui_tr(
        'AquaCoins Earned',
        "Yig'ilgan AquaCoins",
        'Начисленные AquaCoins',
    ),
    'AquaCoins Redeemed': _ui_tr(
        'AquaCoins Redeemed',
        'Ishlatilgan AquaCoins',
        'Списанные AquaCoins',
    ),
    'AquaCoins Expired': _ui_tr(
        'AquaCoins Expired',
        'Muddati tugagan AquaCoins',
        'Истёкшие AquaCoins',
    ),
    'Loading AquaCoins history...': _ui_tr(
        'Loading AquaCoins history...',
        'AquaCoins tarixi yuklanmoqda...',
        'Загрузка истории AquaCoins...',
    ),
    'Ways to Earn AquaCoins': _ui_tr(
        'Ways to Earn AquaCoins',
        "AquaCoins yig'ish yo'llari",
        'Способы заработать AquaCoins',
    ),
    'Invite friends with your referral code. Earn 500 AquaCoins when they place their first order!': _ui_tr(
        'Invite friends with your referral code. Earn 500 AquaCoins when they place their first order!',
        "Referal kodingiz bilan do'stlaringizni taklif qiling. Ular birinchi buyurtmasini berganda 500 AquaCoins oling!",
        'Приглашайте друзей по реферальному коду. Получите 500 AquaCoins, когда они сделают первый заказ!',
    ),
    'Share your experience by reviewing products. Get 50 AquaCoins for each review!': _ui_tr(
        'Share your experience by reviewing products. Get 50 AquaCoins for each review!',
        "Mahsulotlarga sharh qoldirib, tajribangiz bilan o'rtoqlashing. Har bir sharh uchun 50 AquaCoins oling!",
        'Делитесь опытом, оставляя отзывы о товарах. Получайте 50 AquaCoins за каждый отзыв!',
    ),
    'Celebrate with us! Receive 200 bonus AquaCoins automatically on your birthday.': _ui_tr(
        'Celebrate with us! Receive 200 bonus AquaCoins automatically on your birthday.',
        "Biz bilan nishonlang! Tug'ilgan kuningizda avtomatik ravishda 200 bonus AquaCoins oling.",
        'Празднуйте с нами! Получите 200 бонусных AquaCoins автоматически в день рождения.',
    ),
    'No AquaCoins history found': _ui_tr(
        'No AquaCoins history found',
        'AquaCoins tarixi topilmadi',
        'История AquaCoins не найдена',
    ),
    'Failed to load AquaCoins history': _ui_tr(
        'Failed to load AquaCoins history',
        'AquaCoins tarixini yuklab bo\'lmadi',
        'Не удалось загрузить историю AquaCoins',
    ),
    'Need more AquaCoins': _ui_tr(
        'Need more AquaCoins',
        "Ko'proq AquaCoins kerak",
        'Нужно больше AquaCoins',
    ),
    'AquaCoins Required': _ui_tr(
        'AquaCoins Required',
        'Kerakli AquaCoins',
        'Требуется AquaCoins',
    ),
    'Your AquaCoins': _ui_tr(
        'Your AquaCoins',
        'Sizning AquaCoins',
        'Ваши AquaCoins',
    ),
    'landing.loyalty.points': _ui_tr('AquaCoins', 'AquaCoins', 'AquaCoins'),
    'landing.loyalty.subtitle': _ui_tr(
        'Earn AquaCoins with every purchase and redeem them for amazing rewards!',
        "Har bir xarid bilan AquaCoins to'plang va ularni ajoyib mukofotlarga almashtiring!",
        'Зарабатывайте AquaCoins с каждой покупкой и обменивайте их на удивительные награды!',
    ),
    # The home page's Aqua Club block reads public_earn, public_redeem(_title) and public_cta_primary; the old
    # public_title / subtitle / earn_title / tiers_title rows were read by nothing and were deleted (review home-10).
    'landing.loyalty.public_earn': {
        'en': 'Get a {bonus} AquaCoins welcome bonus when you join, then earn on every delivered, paid order.',
        'uz': "Qo‘shilganingizda {bonus} AquaCoins kutib olish bonusini oling, so‘ngra har bir yetkazilgan va to‘langan buyurtmada yig‘ing.",
        'ru': 'Получите приветственный бонус {bonus} AquaCoins при вступлении, затем копите с каждого доставленного оплаченного заказа.'
    },
    'landing.loyalty.public_redeem_title': {
        'en': 'Redeem for rewards', 'uz': "Sovg‘alarga almashtiring", 'ru': 'Обменивайте на награды'
    },
    'landing.loyalty.public_redeem': {
        'en': 'Spend your AquaCoins on discounts and free products at checkout.',
        'uz': "AquaCoins’ni to‘lov vaqtida chegirmalar va bepul mahsulotlarga sarflang.",
        'ru': 'Тратьте AquaCoins на скидки и бесплатные товары при оформлении заказа.'
    },
    'landing.loyalty.public_cta_primary': {
        'en': 'See how Aqua Club works', 'uz': "Aqua Club qanday ishlashini ko‘ring", 'ru': 'Узнать, как работает Aqua Club'
    },
}
BACKEND_TRANSLATIONS.update(LOYALTY_GUIDE_TRANSLATIONS)


# ============================================================================
# Subscription copy on customer pages (/subscriptions, /services).
# A subscription gives NO discount (billing charges the regular price), delivery is free, AquaCoins
# are earned at the user's tier rate, and the point of it is that the system places every order on
# schedule. Pinned by tests/integration/test_subscriptions_page_truthful_copy.py.
# ============================================================================
SUBSCRIPTION_PAGE_TRANSLATIONS = {
    # The /subscriptions page's own copy ships in scripts/seed_web_ui_subs_translations.py (web.subs.*); the 21
    # natural-English rows that lived here were read by nothing and were deleted on 2026-11-14 (review subs-r07).
    # /services blurb: DB-only until now, so the old "special discounts" text lived only in the database. It makes no
    # delivery-fee claim: the fee is the public offer's fact, printed where the page prints the offer.
    'landing.services.subscription_plans.description': _ui_tr(
        'Set a delivery schedule and we place every order for you, so you never forget to order water and never run out when you need it most.',
        "Yetkazib berish jadvalini belgilang, har bir buyurtmani biz o‘zimiz beramiz: suv buyurtma qilishni unutmaysiz va eng kerakli paytda suvsiz qolmaysiz.",
        'Задайте расписание доставки, и каждый заказ мы оформим за вас: вы не забудете заказать воду и не останетесь без неё в самый нужный момент.',
    ),
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_PAGE_TRANSLATIONS)

# English-literal storefront keys of the home-page subscription builder (index.html hands them to
# subscription-constructor.js; `{day}` is filled in by the script) and of /my-subscriptions.
SUBSCRIPTION_WEB_TRANSLATIONS = {
    'Day {day} of the month': _ui_tr('Day {day} of the month', 'Oyning {day}-kuni', '{day}-е число месяца'),
    'Shown once you are signed in': _ui_tr(
        'Shown once you are signed in',
        "Tizimga kirganingizdan so‘ng ko‘rsatiladi",
        'Будет показано после входа в аккаунт',
    ),
    'Please select a day of the month': _ui_tr(
        'Please select a day of the month', 'Iltimos, oyning kunini tanlang', 'Пожалуйста, выберите день месяца'
    ),
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_WEB_TRANSLATIONS)


# ============================================================================
# Reorder reminders - customer copy (docs/superpowers/specs/
# 2026-10-09-lapsed-customer-reorder-reminders-design.md §7.5).
# Rendered ONLY through shared/reorder_reminder_copy.py: the customer bot's
# message, its buttons, the Later/Stop confirmations, the Profile ->
# Notifications line and the reminder email all read these rows. Every
# language carries the same placeholders and no string asks the customer to
# call (tests/unit/test_reorder_reminder_copy_is_seeded.py). The `days.*` rows
# are CLDR integer plural forms picked by shared.i18n_rendering.plural_key
# (ru one/few/many, en and uz one/other); all four are seeded in every
# language. Native-speaker review is required before REORDER_REMINDERS_MODE=on.
# ============================================================================
REORDER_REMINDER_TRANSLATIONS = {
    'telegram.reorder_reminder.greeting': {
        'en': 'Hi {name}!',
        'uz': 'Assalomu alaykum, {name}!',
        'ru': 'Здравствуйте, {name}!',
    },
    'telegram.reorder_reminder.greeting_noname': {
        'en': 'Hello!',
        'uz': 'Assalomu alaykum!',
        'ru': 'Здравствуйте!',
    },
    'telegram.reorder_reminder.r1_personal': {
        'en': '{greeting} Your last water delivery was {days_phrase} ago, '
              'and you usually order about every {gap_phrase}.',
        'uz': '{greeting} Oxirgi suv yetkazib berilganiga {days_phrase} boʻldi, '
              'odatda esa taxminan har {gap_phrase}da buyurtma berasiz.',
        'ru': '{greeting} Последняя доставка воды была {days_phrase} назад, '
              'а обычно вы заказываете примерно раз в {gap_phrase}.',
    },
    'telegram.reorder_reminder.r1_preset': {
        'en': '{greeting} Your last water delivery was {days_phrase} ago. Running low?',
        'uz': '{greeting} Oxirgi suv yetkazib berilganiga {days_phrase} boʻldi. Suvingiz tugayaptimi?',
        'ru': '{greeting} Последняя доставка воды была {days_phrase} назад. Вода заканчивается?',
    },
    'telegram.reorder_reminder.r2': {
        'en': '{greeting} Just a quick reminder.',
        'uz': '{greeting} Kichik eslatma.',
        'ru': '{greeting} Небольшое напоминание.',
    },
    'telegram.reorder_reminder.tap_line': {
        'en': "Tap 🛒 Order again and we'll bring your usual {items}.",
        'uz': '«🛒 Yana buyurtma berish» tugmasini bosing — odatdagidek {items} olib kelamiz.',
        'ru': 'Нажмите «🛒 Заказать снова» — привезём как обычно: {items}.',
    },
    'telegram.reorder_reminder.email_cta_line': {
        'en': "Order on our website or in our Telegram bot and we'll bring your usual {items}.",
        'uz': 'Saytimizda yoki Telegram-botimizda buyurtma bering — odatdagidek {items} olib kelamiz.',
        'ru': 'Закажите на сайте или в нашем Telegram-боте — привезём как обычно: {items}.',
    },
    'telegram.reorder_reminder.item': {
        'en': '{qty} × {name}',
        'uz': '{qty} ta {name}',
        'ru': '{qty} × {name}',
    },
    'telegram.reorder_reminder.items_fallback': {
        'en': 'water',
        'uz': 'suv',
        'ru': 'воду',
    },
    'telegram.reorder_reminder.days.one': {'en': '{n} day', 'uz': '{n} kun', 'ru': '{n} день'},
    'telegram.reorder_reminder.days.few': {'en': '{n} days', 'uz': '{n} kun', 'ru': '{n} дня'},
    'telegram.reorder_reminder.days.many': {'en': '{n} days', 'uz': '{n} kun', 'ru': '{n} дней'},
    'telegram.reorder_reminder.days.other': {'en': '{n} days', 'uz': '{n} kun', 'ru': '{n} дня'},
    'telegram.reorder_reminder.btn_order': {
        'en': '🛒 Order again',
        'uz': '🛒 Yana buyurtma berish',
        'ru': '🛒 Заказать снова',
    },
    'telegram.reorder_reminder.btn_later': {
        'en': '⏰ Remind me in {snooze_phrase}',
        'uz': '⏰ {snooze_phrase}dan keyin eslatish',
        'ru': '⏰ Напомнить через {snooze_phrase}',
    },
    'telegram.reorder_reminder.btn_stop': {
        'en': '🔕 Stop these reminders',
        'uz': '🔕 Eslatmalarni oʻchirish',
        'ru': '🔕 Не напоминать',
    },
    'telegram.reorder_reminder.later_ok': {
        'en': "⏰ OK — we'll remind you in {snooze_phrase}.",
        'uz': '⏰ Yaxshi — {snooze_phrase}dan keyin eslatamiz.',
        'ru': '⏰ Хорошо — напомним через {snooze_phrase}.',
    },
    'telegram.reorder_reminder.stop_ok': {
        'en': '🔕 Done — no more reminders from us. Order and delivery updates will still arrive. You can turn reminders back on in {profile_label} → {notifications_label}.',
        'uz': '🔕 Tayyor — endi sizga eslatmalar yuborilmaydi. Buyurtma va yetkazib berish xabarlari kelishda davom etadi. Eslatmalarni «{profile_label}» → «{notifications_label}» boʻlimida qayta yoqishingiz mumkin.',
        'ru': '🔕 Готово — напоминания больше не придут. Уведомления о заказах и доставке останутся. Включить напоминания снова можно в разделе «{profile_label}» → «{notifications_label}».',
    },
    'telegram.reorder_reminder.expired': {
        'en': 'This reminder is no longer active.',
        'uz': 'Bu eslatma endi amal qilmaydi.',
        'ru': 'Это напоминание уже неактуально.',
    },
    'telegram.reorder_reminder.email_btn_website': {
        'en': 'Order on the website',
        'uz': 'Saytda buyurtma berish',
        'ru': 'Заказать на сайте',
    },
    'telegram.reorder_reminder.email_btn_telegram': {
        'en': 'Order in Telegram',
        'uz': 'Telegramda buyurtma berish',
        'ru': 'Заказать в Telegram',
    },
    'telegram.reorder_reminder.email_unsubscribe_line': {
        'en': "Don't want these reminders? Unsubscribe",
        'uz': 'Bunday eslatmalarni olishni xohlamaysizmi? Obunani bekor qilish',
        'ru': 'Не хотите получать такие напоминания? Отписаться',
    },
    'telegram.reorder_reminder.settings_on': {
        'en': 'Reminders: On',
        'uz': 'Eslatmalar: yoqilgan',
        'ru': 'Напоминания: вкл.',
    },
    'telegram.reorder_reminder.settings_off': {
        'en': 'Reminders: Off',
        'uz': 'Eslatmalar: oʻchirilgan',
        'ru': 'Напоминания: выкл.',
    },
    'telegram.reorder_reminder.settings_button_on': {
        'en': '🔔 Turn reminders on',
        'uz': '🔔 Eslatmalarni yoqish',
        'ru': '🔔 Включить напоминания',
    },
    'telegram.reorder_reminder.settings_button_off': {
        'en': '🔕 Turn reminders off',
        'uz': '🔕 Eslatmalarni oʻchirish',
        'ru': '🔕 Выключить напоминания',
    },
}
BACKEND_TRANSLATIONS.update(REORDER_REMINDER_TRANSLATIONS)

# The reorder-reminder unsubscribe page (frontend/reminders_unsubscribe.html, spec §7.4),
# looked up by the storefront `|t` filter in the language of the email's `?lang=` link. Never
# "call us": the expired page points to the website profile settings (the switch an email-only
# customer has, Task 19c) and to the bot only as an extra (final review E3; native review pending).
REORDER_UNSUBSCRIBE_PAGE_TRANSLATIONS = {
    'reorder_unsubscribe.title': {
        'en': 'Reminders',
        'uz': 'Eslatmalar',
        'ru': 'Напоминания',
    },
    'reorder_unsubscribe.confirm_text': {
        'en': 'Stop all reminders from us? Order and delivery updates will still arrive.',
        'uz': 'Bizdan keladigan barcha eslatmalar oʻchirilsinmi? Buyurtma va yetkazib berish xabarlari kelishda davom etadi.',
        'ru': 'Отключить все напоминания от нас? Уведомления о заказах и доставке останутся.',
    },
    'reorder_unsubscribe.confirm_button': {
        'en': 'Unsubscribe',
        'uz': 'Obunani bekor qilish',
        'ru': 'Отписаться',
    },
    'reorder_unsubscribe.done_text': {
        'en': 'Done — you will no longer receive reminders.',
        'uz': 'Tayyor — eslatmalar endi yuborilmaydi.',
        'ru': 'Готово — напоминания больше не придут.',
    },
    'reorder_unsubscribe.undo_button': {
        'en': 'Undo',
        'uz': 'Ortga qaytarish',
        'ru': 'Отменить',
    },
    'reorder_unsubscribe.undone_text': {
        'en': 'Reminders are back on.',
        'uz': 'Eslatmalar yana yoqildi.',
        'ru': 'Напоминания снова включены.',
    },
    'reorder_unsubscribe.expired_text': {
        'en': 'This link is no longer active. You can manage reminders in your profile settings on our website '
              'or in our Telegram bot.',
        'uz': 'Bu havola endi amal qilmaydi. Eslatmalarni saytdagi profil sozlamalarida yoki Telegram-botimizda '
              'boshqarishingiz mumkin.',
        'ru': 'Эта ссылка больше не действует. Управлять напоминаниями можно в настройках профиля на нашем сайте '
              'или в нашем Telegram-боте.',
    },
    'reorder_unsubscribe.home_link': {
        'en': 'Back to the home page',
        'uz': 'Bosh sahifaga qaytish',
        'ru': 'На главную',
    },
}
BACKEND_TRANSLATIONS.update(REORDER_UNSUBSCRIBE_PAGE_TRANSLATIONS)

# The storefront profile's Reorder reminders switch (profile_settings.html + profile-settings.js,
# spec §8). Dotless English SOURCE strings: the storefront `|t` filter looks the key up verbatim, and
# `_category_for` files them under 'general'. They deliberately do not use the
# `telegram.reorder_reminder.` prefix, which belongs to the bot/email copy that
# shared/reorder_reminder_copy.py alone composes (tests/unit/test_reorder_reminder_copy_is_seeded.py).
# Never "call us": the switch only states what it does.
REORDER_REMINDER_WEB_TRANSLATIONS = {
    'Reorder reminders': {
        'en': 'Reorder reminders',
        'uz': 'Buyurtma eslatmalari',
        'ru': 'Напоминания о заказе',
    },
    'Reminders: when it is usually time to reorder water, and about an order or sign-up you started': {
        'en': 'Reminders: when it is usually time to reorder water, and about an order or sign-up you started',
        'uz': 'Eslatmalar: odatda suv buyurtma qiladigan vaqtimda hamda boshlagan buyurtmam yoki roʻyxatdan oʻtishim haqida',
        'ru': 'Напоминания: когда обычно пора заказать воду, а также о начатом заказе или регистрации',
    },
    'Reminder setting saved': {
        'en': 'Reminder setting saved',
        'uz': 'Eslatma sozlamasi saqlandi',
        'ru': 'Настройка напоминаний сохранена',
    },
    'Failed to save the reminder setting': {
        'en': 'Failed to save the reminder setting',
        'uz': 'Eslatma sozlamasini saqlab boʻlmadi',
        'ru': 'Не удалось сохранить настройку напоминаний',
    },
}
BACKEND_TRANSLATIONS.update(REORDER_REMINDER_WEB_TRANSLATIONS)


# ===========================================================================
# Admin UI — reorder-reminder setting (Users page switch; the label helper
# admin_ui/src/utils/reorderReminderSetting.js is shared with the Lapsed
# customers page). Reorder-reminders spec §8, plan Task 21b.
#
# These are dotted `ui.*` keys, so `_category_for` files them under the shared
# `ui` category. AdminUiTranslationService serves that category in the `common`
# bundle, which every namespace falls back to (admin_ui/src/i18n.js fallbackNS),
# and `ui.users.*` also in the `users` bundle by prefix — the namespace Users.js
# loads. The seeded `en` value must equal the call site's inline fallback.
# ===========================================================================

ADMIN_UI_REORDER_REMINDER_SETTING_TRANSLATIONS = {
    'ui.reminders.label': _ui_tr(
        'Reminders',
        'Eslatmalar',
        'Напоминания',
    ),
    'ui.users.reorder_reminders_setting': _ui_tr(
        'Reorder reminders', 'Qayta buyurtma eslatmalari', 'Напоминания о повторном заказе'
    ),
    'ui.users.reorder_reminders_setting_help': _ui_tr(
        'One switch for every reminder: up to two reorder reminders when the customer is late against their usual rhythm, and reminders about a sign-up, address or order they started.',
        "Barcha eslatmalar uchun bitta tugma: mijoz odatdagi ritmidan kechiksa ko'pi bilan ikkita qayta buyurtma eslatmasi hamda u boshlagan roʻyxatdan oʻtish, manzil yoki buyurtma haqidagi eslatmalar.",
        'Один переключатель для всех напоминаний: не более двух напоминаний о повторном заказе, когда клиент опаздывает относительно своего ритма, и напоминания о начатой регистрации, адресе или заказе.',
    ),
    'ui.users.reorder_reminders_reason_prompt_enable': _ui_tr(
        'Please provide a reason for turning reminders on.',
        'Eslatmalarni yoqish sababini kiriting.',
        'Укажите причину включения напоминаний.',
    ),
    'ui.users.reorder_reminders_reason_prompt_disable': _ui_tr(
        'Please provide a reason for turning reminders off.',
        "Eslatmalarni o'chirish sababini kiriting.",
        'Укажите причину отключения напоминаний.',
    ),
    # Spec §8: an admin off upgrades a customer's own off to a staff off (Users page action).
    'ui.users.reorder_reminders_exclude': _ui_tr(
        'Exclude (staff off)',
        "Chiqarib tashlash (xodim o'chirishi)",
        'Исключить (отключено сотрудником)',
    ),
    'ui.users.reorder_reminders_exclude_help': _ui_tr(
        'The customer switched reminders off. Excluding records a staff off with your reason; '
        'a later Stop by the customer will not change it.',
        "Mijoz eslatmalarni o'zi o'chirgan. Chiqarib tashlash sizning sababingiz bilan xodim "
        "o'chirishini qayd etadi; mijozning keyingi Stop bosishi uni o'zgartirmaydi.",
        'Клиент сам отключил напоминания. Исключение фиксирует отключение сотрудником с вашей '
        'причиной; последующий «Стоп» клиента его не изменит.',
    ),
    'ui.users.reorder_reminders_reason_prompt_exclude': _ui_tr(
        'Please provide a reason for excluding this customer from reminders (staff off).',
        "Mijozni eslatmalardan chiqarib tashlash (xodim o'chirishi) sababini kiriting.",
        'Укажите причину исключения клиента из напоминаний (отключение сотрудником).',
    ),
    'ui.users.reorder_reminders_reason': _ui_tr('Reason: {{reason}}', 'Sabab: {{reason}}', 'Причина: {{reason}}'),
    'ui.reorder_reminders.setting_on': _ui_tr('Reminders on', 'Eslatmalar yoqilgan', 'Напоминания включены'),
    'ui.reorder_reminders.setting_off': _ui_tr('Reminders off', "Eslatmalar o'chirilgan", 'Напоминания выключены'),
    'ui.reorder_reminders.source.default': _ui_tr('never changed', "hech qachon o'zgartirilmagan", 'не менялось'),
    'ui.reorder_reminders.source.customer': _ui_tr('by the customer', 'mijoz tomonidan', 'клиентом'),
    'ui.reorder_reminders.source.admin': _ui_tr('by staff', 'xodim tomonidan', 'сотрудником'),
    'ui.reorder_reminders.via.telegram_button': _ui_tr(
        'Telegram reminder button', 'Telegram eslatma tugmasi', 'кнопка в напоминании Telegram'
    ),
    'ui.reorder_reminders.via.telegram_settings': _ui_tr(
        'Telegram bot settings', 'Telegram bot sozlamalari', 'настройки Telegram-бота'
    ),
    'ui.reorder_reminders.via.email_link': _ui_tr(
        'email unsubscribe link', 'emaildagi obunani bekor qilish havolasi', 'ссылка отписки в письме'
    ),
    'ui.reorder_reminders.via.web_settings': _ui_tr('website settings', 'sayt sozlamalari', 'настройки на сайте'),
    'ui.reorder_reminders.via.admin_ui': _ui_tr('admin panel', 'admin panel', 'админ-панель'),
    'ui.reorder_reminders.via.worklist': _ui_tr(
        'Lapsed customers outcome', "Yo'qolgan mijozlar natijasi", 'итог в списке пропавших клиентов'
    ),
}

BACKEND_TRANSLATIONS.update(ADMIN_UI_REORDER_REMINDER_SETTING_TRANSLATIONS)


# ===========================================================================
# Lapsed customers — escalation flag labels. One copy for the admin UI page
# (Task 23a) and the morning digest email (Task 22b): one row per value of
# `ESCALATION_FLAGS` (business_app/models/reorder_reminder.py), guarded by
# tests/unit/test_reorder_escalation_digest_registration.py. Spec §9.1, §9.2.
# Dotted `ui.*` keys, so `_category_for` files them under the shared `ui`
# category (the admin UI `common` bundle).
# ===========================================================================

ADMIN_UI_LAPSED_FLAG_TRANSLATIONS = {
    'ui.lapsed.flag.no_response': _ui_tr('No response', "Javob yo'q", 'Нет ответа'),
    'ui.lapsed.flag.no_channel': _ui_tr('No way to reach', "Bog'lanish kanali yo'q", 'Нет канала связи'),
    'ui.lapsed.flag.stopped': _ui_tr('Turned reminders off', "Eslatmalarni o'chirgan", 'Отключил напоминания'),
    'ui.lapsed.flag.blocked': _ui_tr('Blocked the bot', 'Botni bloklagan', 'Заблокировал бота'),
    'ui.lapsed.flag.snoozed': _ui_tr(
        'Asked to be reminded later', "Keyinroq eslatishni so'ragan", 'Просил напомнить позже'
    ),
    'ui.lapsed.flag.replied': _ui_tr('Replied', 'Javob yozgan', 'Ответил'),
    'ui.lapsed.flag.stuck_order': _ui_tr('Stuck order', 'Tiqilib qolgan buyurtma', 'Зависший заказ'),
    'ui.lapsed.flag.long_lapsed': _ui_tr('Long lapsed', "Uzoq vaqt buyurtma yo'q", 'Давно без заказов'),
    'ui.lapsed.flag.outlet_dormant': _ui_tr(
        'Dormant outlet', "Faol bo'lmagan savdo nuqtasi", 'Неактивная торговая точка'
    ),
}

BACKEND_TRANSLATIONS.update(ADMIN_UI_LAPSED_FLAG_TRANSLATIONS)


# ===========================================================================
# Admin UI — Lapsed customers worklist page (reorder-reminders spec §9.1,
# plan Task 23a). The flag labels are ADMIN_UI_LAPSED_FLAG_TRANSLATIONS above.
# ===========================================================================

ADMIN_UI_LAPSED_CUSTOMERS_TRANSLATIONS = {
    'ui.nav.lapsed_customers': _ui_tr('Lapsed customers', "Yo'qolgan mijozlar", 'Пропавшие клиенты'),
    'ui.lapsed.title': _ui_tr('Lapsed customers', "Yo'qolgan mijozlar", 'Пропавшие клиенты'),
    'ui.lapsed.hint': _ui_tr(
        'Customers who stopped ordering against their own rhythm. Record an outcome for every row you work.',
        "O'z ritmiga ko'ra buyurtma berishni to'xtatgan mijozlar. Ishlagan har bir qator uchun natijani yozing.",
        'Клиенты, которые перестали заказывать в своём обычном ритме. Фиксируйте итог по каждой отработанной строке.',
    ),
    'ui.lapsed.call_hours': _ui_tr(
        'Call customers only between 09:00 and 18:00.',
        "Mijozlarga faqat 09:00 dan 18:00 gacha qo'ng'iroq qiling.",
        'Звоните клиентам только с 09:00 до 18:00.',
    ),
    'ui.lapsed.mode_dry_run': _ui_tr(
        'Dry-run — simulated rows, discarded at go-live.',
        "Sinov rejimi — taqlidiy qatorlar, ishga tushirilganda o'chiriladi.",
        'Тестовый режим — смоделированные строки, удаляются при запуске.',
    ),
    'ui.lapsed.mode_off': _ui_tr(
        'Off — no reminders are sent.', "O'chirilgan — eslatmalar yuborilmaydi.", 'Выключено — напоминания не отправляются.'
    ),
    'ui.lapsed.settings_title': _ui_tr(
        'Reminder settings (read-only)', "Eslatma sozlamalari (faqat o'qish uchun)", 'Настройки напоминаний (только чтение)'
    ),
    'ui.lapsed.settings.fallback_days': _ui_tr('Preset threshold, days', 'Standart chegara, kun', 'Стандартный порог, дней'),
    'ui.lapsed.settings.ratio': _ui_tr(
        'Personal threshold × usual gap', 'Shaxsiy chegara × odatiy oraliq', 'Личный порог × обычный интервал'
    ),
    'ui.lapsed.settings.min_deliveries': _ui_tr(
        'Delivery days for a personal rhythm', 'Shaxsiy ritm uchun yetkazib berish kunlari', 'Дней доставки для личного ритма'
    ),
    'ui.lapsed.settings.max_per_episode': _ui_tr('Reminders per lapse', 'Har bir uzilishga eslatmalar', 'Напоминаний на один перерыв'),
    'ui.lapsed.settings.gap_days': _ui_tr('Days between reminders', 'Eslatmalar orasidagi kunlar', 'Дней между напоминаниями'),
    'ui.lapsed.settings.snooze_days': _ui_tr(
        '"Remind me later" delay, days', '"Keyinroq eslatish" kechikishi, kun', 'Отсрочка «Напомнить позже», дней'
    ),
    'ui.lapsed.settings.escalate_after_days': _ui_tr(
        'Escalate after the last reminder, days',
        "Oxirgi eslatmadan keyin xodimga o'tkazish, kun",
        'Передать сотрудникам после последнего напоминания, дней',
    ),
    'ui.lapsed.settings.fresh_days': _ui_tr('Fresh lapse window, days', 'Yangi uzilish oynasi, kun', 'Окно свежего перерыва, дней'),
    'ui.lapsed.settings.live_order_grace_days': _ui_tr(
        'Live order grace, days', 'Faol buyurtma uchun muhlat, kun', 'Ожидание активного заказа, дней'
    ),
    'ui.lapsed.settings.local_time': _ui_tr(
        'Daily run (local time)', 'Kunlik ishga tushish (mahalliy vaqt)', 'Ежедневный запуск (местное время)'
    ),
    'ui.lapsed.metrics_title': _ui_tr('Last 30 days', 'Oxirgi 30 kun', 'Последние 30 дней'),
    'ui.lapsed.metric.lapses_started': _ui_tr('Lapses started', 'Boshlangan uzilishlar', 'Начатые перерывы'),
    'ui.lapsed.metric.reminders_sent': _ui_tr('Reminders sent', 'Yuborilgan eslatmalar', 'Отправлено напоминаний'),
    'ui.lapsed.metric.reminders_simulated': _ui_tr(
        'Reminders simulated', 'Taqlid qilingan eslatmalar', 'Смоделировано напоминаний'
    ),
    'ui.lapsed.metric.reordered_after_reminder': _ui_tr(
        'Reordered after a reminder', 'Eslatmadan keyin qayta buyurtma berdi', 'Заказали после напоминания'
    ),
    'ui.lapsed.metric.place_resupplied': _ui_tr(
        'Place resupplied by another member', "Joyni boshqa a'zo ta'minladi", 'Место пополнил другой участник'
    ),
    'ui.lapsed.metric.reordered_before_contact': _ui_tr(
        'Reordered before contact', "Bog'lanishdan oldin buyurtma berdi", 'Заказали до связи'
    ),
    'ui.lapsed.metric.stuck_order_delivered': _ui_tr(
        'Stuck order delivered', 'Tiqilgan buyurtma yetkazildi', 'Зависший заказ доставлен'
    ),
    'ui.lapsed.metric.switched_off_by_customers': _ui_tr(
        'Switched off by customers', "Mijozlar o'chirgan", 'Отключили клиенты'
    ),
    'ui.lapsed.metric.blocks_after_reminder': _ui_tr(
        'Bot blocks within 3 days of a reminder',
        'Eslatmadan keyin 3 kun ichida botni bloklash',
        'Блокировки бота в течение 3 дней после напоминания',
    ),
    'ui.lapsed.metric.escalated_by_flag': _ui_tr(
        'Escalated, by reason', "Xodimga o'tkazilgan, sabab bo'yicha", 'Передано сотрудникам, по причинам'
    ),
    'ui.lapsed.channel.telegram': _ui_tr('Telegram', 'Telegram', 'Telegram'),
    'ui.lapsed.channel.email': _ui_tr('Email', 'Email', 'Email'),
    'ui.lapsed.tab.follow_up': _ui_tr('Needs follow-up', "E'tibor talab qiladi", 'Требуют внимания'),
    'ui.lapsed.tab.reminding': _ui_tr('Being reminded', 'Eslatilmoqda', 'Получают напоминания'),
    'ui.lapsed.tab.paused': _ui_tr('Paused', "To'xtatilgan", 'Приостановлено'),
    'ui.lapsed.tab.resolved': _ui_tr('Resolved', 'Hal qilingan', 'Закрыто'),
    'ui.lapsed.suspend.subscription': _ui_tr('Live subscription', 'Faol obuna', 'Активная подписка'),
    'ui.lapsed.suspend.outlet': _ui_tr('Sales outlet account', 'Savdo nuqtasi hisobi', 'Аккаунт торговой точки'),
    'ui.lapsed.suspend.admin_off': _ui_tr(
        'Reminders off by staff', "Eslatmalar xodim tomonidan o'chirilgan", 'Напоминания отключены сотрудником'
    ),
    'ui.lapsed.suspend.no_recipient': _ui_tr(
        'No reachable account', "Bog'lanish mumkin bo'lgan hisob yo'q", 'Нет доступного аккаунта'
    ),
    'ui.lapsed.outcome.reordered': _ui_tr('Ordered / will order', 'Buyurtma berdi / beradi', 'Заказал / закажет'),
    'ui.lapsed.outcome.away': _ui_tr('Away', 'Uzoqda', 'В отъезде'),
    'ui.lapsed.outcome.moved': _ui_tr('Moved', "Ko'chib ketgan", 'Переехал'),
    'ui.lapsed.outcome.other_supplier': _ui_tr(
        'Uses another supplier', 'Boshqa yetkazib beruvchidan foydalanadi', 'Пользуется другим поставщиком'
    ),
    'ui.lapsed.outcome.price': _ui_tr('Price', 'Narx', 'Цена'),
    'ui.lapsed.outcome.service_issue': _ui_tr('Service issue', "Xizmat bilan bog'liq muammo", 'Проблема с сервисом'),
    'ui.lapsed.outcome.unreachable': _ui_tr('Unreachable', "Bog'lanib bo'lmadi", 'Не удалось связаться'),
    'ui.lapsed.outcome.do_not_contact': _ui_tr('Do not contact', "Bog'lanmang", 'Не связываться'),
    'ui.lapsed.outcome.other': _ui_tr('Other', 'Boshqa', 'Другое'),
    'ui.lapsed.event.opened': _ui_tr('Lapse opened', 'Uzilish ochildi', 'Перерыв открыт'),
    'ui.lapsed.event.reminder_queued': _ui_tr('Reminder queued', "Eslatma navbatga qo'yildi", 'Напоминание в очереди'),
    'ui.lapsed.event.reminder_sent': _ui_tr('Reminder sent', 'Eslatma yuborildi', 'Напоминание отправлено'),
    'ui.lapsed.event.reminder_failed': _ui_tr('Reminder failed', 'Eslatma yuborilmadi', 'Напоминание не отправлено'),
    'ui.lapsed.event.reminder_skipped': _ui_tr(
        'Reminder skipped', "Eslatma o'tkazib yuborildi", 'Напоминание пропущено'
    ),
    'ui.lapsed.event.reminder_simulated': _ui_tr(
        'Reminder simulated', 'Eslatma taqlid qilindi', 'Напоминание смоделировано'
    ),
    'ui.lapsed.event.later': _ui_tr(
        'Asked to be reminded later', "Keyinroq eslatishni so'radi", 'Попросил напомнить позже'
    ),
    'ui.lapsed.event.stop': _ui_tr("Stopped reminders", "Eslatmalarni to'xtatdi", 'Отключил напоминания'),
    'ui.lapsed.event.replied': _ui_tr('Replied', 'Javob yozdi', 'Ответил'),
    'ui.lapsed.event.escalated': _ui_tr('Passed to staff', "Xodimga o'tkazildi", 'Передано сотрудникам'),
    'ui.lapsed.event.suspended': _ui_tr('Paused', "To'xtatildi", 'Приостановлено'),
    'ui.lapsed.event.resumed': _ui_tr('Resumed', 'Davom ettirildi', 'Возобновлено'),
    'ui.lapsed.event.resolved': _ui_tr('Outcome recorded', 'Natija yozildi', 'Итог записан'),
    'ui.lapsed.event.closed': _ui_tr(
        'Closed by a new delivery', 'Yangi yetkazib berish bilan yopildi', 'Закрыто новой доставкой'
    ),
    'ui.lapsed.event.setting_changed': _ui_tr("Setting changed", "Sozlama o'zgartirildi", 'Настройка изменена'),
    'ui.lapsed.event.blocked': _ui_tr('Blocked the bot', 'Botni blokladi', 'Заблокировал бота'),
    'ui.lapsed.event.unblocked': _ui_tr('Unblocked the bot', 'Botni blokdan chiqardi', 'Разблокировал бота'),
    'ui.lapsed.event.continued': _ui_tr('Tapped Continue', 'Davom etishni bosdi', 'Нажал «Продолжить»'),
    'ui.lapsed.event.help_requested': _ui_tr('Asked for help', 'Yordam so\'radi', 'Попросил помощи'),
    'ui.lapsed.event.reason_given': _ui_tr('Gave a reason', 'Sabab aytdi', 'Назвал причину'),
    'ui.lapsed.search_placeholder': _ui_tr(
        'Search by name or phone', "Ism yoki telefon bo'yicha qidirish", 'Поиск по имени или телефону'
    ),
    'ui.lapsed.col.customer': _ui_tr('Customer', 'Mijoz', 'Клиент'),
    'ui.lapsed.col.lapse': _ui_tr('Lapse', 'Uzilish', 'Перерыв'),
    'ui.lapsed.col.reminders': _ui_tr('Reminders', 'Eslatmalar', 'Напоминания'),
    'ui.lapsed.col.status': _ui_tr('Reason', 'Sabab', 'Причина'),
    'ui.lapsed.col.value': _ui_tr('Value', 'Qiymat', 'Ценность'),
    'ui.lapsed.col.actions': _ui_tr('Actions', 'Amallar', 'Действия'),
    'ui.lapsed.recipient': _ui_tr('reminded account', 'eslatma oluvchi hisob', 'получатель напоминаний'),
    'ui.lapsed.blocked_bot': _ui_tr('blocked bot', 'botni bloklagan', 'заблокировал бота'),
    'ui.lapsed.dry_run_row': _ui_tr('Simulated', 'Taqlidiy', 'Смоделировано'),
    'ui.lapsed.last_delivery': _ui_tr(
        'Last delivery {{date}} · {{days}} days ago',
        'Oxirgi yetkazib berish {{date}} · {{days}} kun oldin',
        'Последняя доставка {{date}} · {{days}} дн. назад',
    ),
    'ui.lapsed.rhythm_personal': _ui_tr(
        'Usual gap {{gap}} days · threshold {{threshold}}',
        'Odatiy oraliq {{gap}} kun · chegara {{threshold}}',
        'Обычный интервал {{gap}} дн. · порог {{threshold}}',
    ),
    'ui.lapsed.rhythm_preset': _ui_tr(
        'Preset · threshold {{threshold}} days', 'Standart · chegara {{threshold}} kun', 'Стандарт · порог {{threshold}} дн.'
    ),
    'ui.lapsed.days_overdue': _ui_tr(
        '{{days}} days overdue (due {{date}})', '{{days}} kun kechikdi (muddat {{date}})', 'Просрочка {{days}} дн. (срок {{date}})'
    ),
    'ui.lapsed.step': _ui_tr('Step {{step}}', '{{step}}-qadam', 'Шаг {{step}}'),
    'ui.lapsed.step_next': _ui_tr(
        'Step {{step}} · next {{date}}', '{{step}}-qadam · keyingisi {{date}}', 'Шаг {{step}} · следующий {{date}}'
    ),
    'ui.lapsed.reply': _ui_tr(
        'Customer replied: “{{excerpt}}”', 'Mijoz javobi: “{{excerpt}}”', 'Ответ клиента: «{{excerpt}}»'
    ),
    'ui.lapsed.stuck_order': _ui_tr(
        'Order {{number}} · {{status}} · {{days}} days old',
        'Buyurtma {{number}} · {{status}} · {{days}} kun oldin',
        'Заказ {{number}} · {{status}} · {{days}} дн.',
    ),
    'ui.lapsed.awaiting_new_date': _ui_tr('awaiting a new date', 'yangi sana kutilmoqda', 'ожидает новую дату'),
    'ui.lapsed.place_title': _ui_tr('Shared place: {{label}}', 'Umumiy joy: {{label}}', 'Общее место: {{label}}'),
    'ui.lapsed.place_member': _ui_tr(
        '{{name}} · {{phone}} · last delivery {{date}}',
        '{{name}} · {{phone}} · oxirgi yetkazib berish {{date}}',
        '{{name}} · {{phone}} · последняя доставка {{date}}',
    ),
    'ui.lapsed.place_member_never': _ui_tr(
        '{{name}} · {{phone}} · no delivery here',
        "{{name}} · {{phone}} · bu yerga yetkazib berilmagan",
        '{{name}} · {{phone}} · сюда не доставляли',
    ),
    'ui.lapsed.outlet': _ui_tr(
        'Outlet {{name}} · dormant since {{date}} · agent {{agent}}',
        'Savdo nuqtasi {{name}} · {{date}} dan beri faol emas · agent {{agent}}',
        'Точка {{name}} · неактивна с {{date}} · агент {{agent}}',
    ),
    'ui.lapsed.outlet_no_agent': _ui_tr('none', "yo'q", 'нет'),
    'ui.lapsed.restriction_stopped': _ui_tr(
        'Customer switched reminders off on {{date}} via {{via}} — service follow-up only.',
        "Mijoz {{date}} kuni {{via}} orqali eslatmalarni o'chirgan — faqat xizmat bo'yicha bog'laning.",
        'Клиент отключил напоминания {{date}} через {{via}} — только сервисный контакт.',
    ),
    'ui.lapsed.restriction_blocked': _ui_tr(
        'Customer blocked the bot on {{date}}.', 'Mijoz {{date}} kuni botni bloklagan.', 'Клиент заблокировал бота {{date}}.'
    ),
    'ui.lapsed.value': _ui_tr(
        '{{deliveries}} deliveries · {{bottles}} bottles held · debt {{debt}}',
        "{{deliveries}} ta yetkazib berish · qo'lida {{bottles}} ta idish · qarz {{debt}}",
        'Доставок: {{deliveries}} · бутылей на руках: {{bottles}} · долг {{debt}}',
    ),
    'ui.lapsed.action.resolve': _ui_tr('Record outcome', 'Natijani yozish', 'Записать итог'),
    'ui.lapsed.action.turn_off': _ui_tr('Turn off reminders', "Eslatmalarni o'chirish", 'Отключить напоминания'),
    'ui.lapsed.resolve_title': _ui_tr('Record the outcome', 'Natijani yozing', 'Запишите итог'),
    'ui.lapsed.resolve_outcome': _ui_tr('Outcome', 'Natija', 'Итог'),
    'ui.lapsed.resolve_note': _ui_tr('Note (optional)', 'Izoh (ixtiyoriy)', 'Комментарий (необязательно)'),
    'ui.lapsed.resolve_ok': _ui_tr('Outcome saved', 'Natija saqlandi', 'Итог сохранён'),
    'ui.lapsed.turn_off_title': _ui_tr(
        'Turn off reminders',
        "Eslatmalarni o'chirish",
        'Отключить напоминания',
    ),
    'ui.lapsed.turn_off_hint': _ui_tr(
        'The customer gets no more reminders of any kind. Order and delivery updates continue.',
        'Mijozga hech qanday eslatma yuborilmaydi. Buyurtma va yetkazib berish xabarlari davom etadi.',
        'Клиент больше не получит никаких напоминаний. Уведомления о заказах и доставке продолжатся.',
    ),
    'ui.lapsed.turn_off_reason': _ui_tr('Reason', 'Sabab', 'Причина'),
    'ui.lapsed.turn_off_ok': _ui_tr('Reminders turned off', "Eslatmalar o'chirildi", 'Напоминания отключены'),
    'ui.lapsed.reason_required': _ui_tr('Reason is required', "Sabab ko'rsatish majburiy", 'Необходимо указать причину'),
    'ui.lapsed.empty': _ui_tr('Nothing here.', "Bu yerda hech narsa yo'q.", 'Здесь пусто.'),
    'ui.lapsed.outcome_label': _ui_tr('Outcome: {{outcome}}', 'Natija: {{outcome}}', 'Итог: {{outcome}}'),
    'ui.lapsed.place_title_address': _ui_tr(
        'Shared place: {{label}} · {{address}}',
        'Umumiy joy: {{label}} · {{address}}',
        'Общее место: {{label}} · {{address}}',
    ),
    'ui.lapsed.outcomes_unavailable': _ui_tr(
        'The list of outcomes is not available. Close this window and reload the page to try again.',
        "Natijalar ro'yxati mavjud emas. Bu oynani yopib, sahifani qayta yuklang va qaytadan urinib ko'ring.",
        'Список итогов недоступен. Закройте это окно и перезагрузите страницу, чтобы повторить попытку.',
    ),
    'ui.lapsed.pending_close': _ui_tr(
        'Already reordered — closes at the next run',
        'Allaqachon buyurtma bergan — keyingi ishga tushirishda yopiladi',
        'Уже заказал — закроется при следующем запуске',
    ),
    'ui.lapsed.not_resolvable': _ui_tr(
        'This lapse was already handled by someone else. The list has been refreshed.',
        "Bu uzilish allaqachon boshqa xodim tomonidan ko'rib chiqilgan. Ro'yxat yangilandi.",
        'Этот случай уже обработан другим сотрудником. Список обновлён.',
    ),
    'ui.lapsed.outlets_unavailable': _ui_tr(
        'Outlet details are unavailable',
        "Savdo nuqtasi ma'lumotlari mavjud emas",
        'Данные о торговых точках недоступны',
    ),
    'ui.lapsed.reminder_language': _ui_tr('Reminder language', 'Eslatma tili', 'Язык напоминания'),
    # The stuck order's own status, one row per live status (`ACTIVE_ORDER_STATUSES`).
    'ui.lapsed.order_status.pending': _ui_tr('pending', 'kutilmoqda', 'ожидает'),
    'ui.lapsed.order_status.confirmed': _ui_tr('confirmed', 'tasdiqlangan', 'подтверждён'),
    'ui.lapsed.order_status.preparing': _ui_tr('preparing', 'tayyorlanmoqda', 'готовится'),
    'ui.lapsed.order_status.out_for_delivery': _ui_tr('out for delivery', 'yetkazib berishga chiqqan', 'в пути'),
    'ui.lapsed.open_list': _ui_tr(
        'Open Lapsed customers', "Yo'qolgan mijozlarni ochish", 'Открыть список пропавших клиентов'
    ),
    # Task 24b: the Analytics inactive-customers table measures the last DELIVERY of the customer's
    # linked-account cluster (spec §9.3), so its two columns are renamed. They replace
    # `ui.analytics.days_since_last_order`; `ui.analytics.last_order` stays, the churn table shares it.
    'ui.analytics.last_delivery': _ui_tr('Last Delivery', 'Oxirgi yetkazib berish', 'Последняя доставка'),
    'ui.analytics.days_since_last_delivery': _ui_tr(
        'Days Since Last Delivery', 'Oxirgi yetkazib berishdan beri kunlar', 'Дней с последней доставки'
    ),
}

BACKEND_TRANSLATIONS.update(ADMIN_UI_LAPSED_CUSTOMERS_TRANSLATIONS)

# ---------------------------------------------------------------------------
# Admin UI: the Unfinished sign-ups page (unfinished-reminders plan Task 18).
# NATIVE-READ: uz/ru copy to be read by a native speaker.
# ---------------------------------------------------------------------------
ADMIN_UI_ONBOARDING_REMINDERS_TRANSLATIONS = {
    'ui.nav.onboarding_reminders': _ui_tr(
        'Unfinished sign-ups',
        "Tugallanmagan ro'yxatdan o'tishlar",
        'Незавершённые регистрации',
    ),
    'ui.onboarding_reminders.title': _ui_tr(
        'Unfinished sign-ups and checkouts',
        "Tugallanmagan ro'yxatdan o'tish va buyurtmalar",
        'Незавершённые регистрации и оформления заказов',
    ),
    'ui.onboarding_reminders.live': _ui_tr(
        'Live',
        'Haqiqiy yuborilganlar',
        'Реальные отправки',
    ),
    'ui.onboarding_reminders.dry_run': _ui_tr(
        'Dry run (nothing sent)',
        'Sinov rejimi (hech narsa yuborilmagan)',
        'Пробный режим (ничего не отправлено)',
    ),
    'ui.onboarding_reminders.open': _ui_tr(
        'Open',
        'Ochiq',
        'Открытые',
    ),
    'ui.onboarding_reminders.sent': _ui_tr(
        'Sent',
        'Yuborilgan',
        'Отправлено',
    ),
    # The summary counts an order DELIVERED within 7 days of the episode (onboarding_reminders/summary.py).
    'ui.onboarding_reminders.recovered': _ui_tr(
        'Delivered within 7 days',
        '7 kun ichida buyurtmasini olganlar',
        'Получили заказ в течение 7 дней',
    ),
    'ui.onboarding_reminders.treated': _ui_tr(
        'Reminded',
        'Eslatma olganlar',
        'Получили напоминание',
    ),
    'ui.onboarding_reminders.holdout': _ui_tr(
        'Holdout',
        'Nazorat guruhi',
        'Контрольная группа',
    ),
    'ui.onboarding_reminders.blocks_72h': _ui_tr(
        'Blocked the bot within 72 h',
        '72 soat ichida botni bloklaganlar',
        'Заблокировали бота в течение 72 ч',
    ),
    'ui.onboarding_reminders.stop_taps': _ui_tr(
        'Stop taps',
        "«To'xtatish» bosilganlar",
        'Нажатия «Остановить»',
    ),
    'ui.onboarding_reminders.help_requests': _ui_tr(
        'Help requests',
        "Yordam so'rovlari",
        'Запросы помощи',
    ),
    'ui.onboarding_reminders.reasons': _ui_tr(
        'What stopped them',
        "Nima to'xtatdi",
        'Что их остановило',
    ),
    'ui.onboarding_reminders.kind.registration': _ui_tr(
        'Sign-up (bot)',
        "Ro'yxatdan o'tish (bot)",
        'Регистрация (бот)',
    ),
    'ui.onboarding_reminders.kind.address_form': _ui_tr(
        'Address form (bot)',
        'Manzil shakli (bot)',
        'Форма адреса (бот)',
    ),
    'ui.onboarding_reminders.kind.registration_closed': _ui_tr(
        'Sign-up, last nudge',
        "Ro'yxatdan o'tish, oxirgi eslatma",
        'Регистрация, последнее напоминание',
    ),
    'ui.onboarding_reminders.kind.address': _ui_tr(
        'Address',
        'Manzil',
        'Адрес',
    ),
    'ui.onboarding_reminders.kind.cart': _ui_tr(
        'Checkout',
        'Buyurtma rasmiylashtirish',
        'Оформление заказа',
    ),
    'ui.onboarding_reminders.step.phone': _ui_tr(
        'Phone',
        'Telefon',
        'Телефон',
    ),
    'ui.onboarding_reminders.step.address': _ui_tr(
        'Address',
        'Manzil',
        'Адрес',
    ),
    'ui.onboarding_reminders.step.checkout': _ui_tr(
        'Checkout',
        'Buyurtma rasmiylashtirish',
        'Оформление заказа',
    ),
    'ui.onboarding_reminders.reason.price': _ui_tr(
        'Price',
        'Narx',
        'Цена',
    ),
    'ui.onboarding_reminders.reason.delivery_time': _ui_tr(
        'Delivery time',
        'Yetkazib berish vaqti',
        'Время доставки',
    ),
    'ui.onboarding_reminders.reason.payment': _ui_tr(
        'Payment',
        "To'lov",
        'Оплата',
    ),
    'ui.onboarding_reminders.reason.phone_or_location': _ui_tr(
        'Phone or location',
        'Telefon yoki joylashuv',
        'Телефон или геолокация',
    ),
    'ui.onboarding_reminders.reason.just_looking': _ui_tr(
        'Just looking',
        'Faqat qarab turibman',
        'Просто смотрю',
    ),
    'ui.onboarding_reminders.reason.later': _ui_tr(
        'Later',
        'Keyinroq',
        'Позже',
    ),
}

BACKEND_TRANSLATIONS.update(ADMIN_UI_ONBOARDING_REMINDERS_TRANSLATIONS)


# ===========================================================================
# Privacy notice: the reorder-reminder purpose (reorder-reminders spec §16,
# §17 item 6; plan Task 24c). Rendered on /privacy, section 2.
# COUNSEL REVIEW PENDING: approve or edit before REORDER_REMINDERS_MODE=on.
# ===========================================================================

PRIVACY_REORDER_REMINDER_TRANSLATIONS = {
    'landing.privacy.reorder_reminders_purpose': {
        'en': (
            "Reorder reminders based on your order history and your own ordering rhythm: when you are "
            "later than usual to reorder, we may send you up to two reminders by Telegram or email. You can "
            "stop them at any time from the message itself, in the bot's notification settings, in your "
            "profile settings on our website, or with the unsubscribe link in the email."
        ),
        'uz': "Buyurtmalar tarixingizga asoslangan qayta buyurtma eslatmalari (o‘zingizning buyurtma berish odatingizga ko‘ra): odatdagidan kechroq buyurtma bersangiz, sizga Telegram yoki email orqali ko‘pi bilan ikkita eslatma yuborishimiz mumkin. Ularni istalgan vaqtda xabarning o‘zidan, botning bildirishnoma sozlamalarida, saytdagi profil sozlamalarida yoki emaildagi obunani bekor qilish havolasi orqali to‘xtatishingiz mumkin.",
        'ru': (
            'Напоминания о повторном заказе на основе истории ваших заказов и вашей обычной частоты заказов: '
            'если вы заказываете позже обычного, мы можем отправить вам не более двух напоминаний в Telegram '
            'или по электронной почте. Отключить их можно в любой момент: прямо в сообщении, в настройках '
            'уведомлений бота, в настройках профиля на сайте или по ссылке для отписки в письме.'
        ),
    },
}

BACKEND_TRANSLATIONS.update(PRIVACY_REORDER_REMINDER_TRANSLATIONS)

PRIVACY_SERVICE_REMINDER_TRANSLATIONS = {
    'landing.privacy.service_reminders_purpose': {
        'en': "Service reminders about an order or sign-up you started: if you stop before finishing sign-up, adding your delivery address or placing an order, we may remind you a few times of the one step left, by Telegram or, for an address or an order, by email. We do this to prepare the contract you asked for. You can stop them at any time with the stop button in the message, in the bot's notification settings, in your profile settings on our website, or with the unsubscribe link in the email.",
        'uz': 'Siz boshlagan buyurtma yoki roʻyxatdan oʻtish haqida xizmat eslatmalari: roʻyxatdan oʻtish, yetkazib berish manzilini qoʻshish yoki buyurtma berishni tugatmasangiz, qolgan bitta qadam haqida bir necha marta Telegram orqali, manzil yoki buyurtma haqida esa email orqali eslatishimiz mumkin. Bu siz soʻragan shartnomani tayyorlash uchun qilinadi. Ularni istalgan vaqtda xabardagi toʻxtatish tugmasi, botning bildirishnoma sozlamalari, saytdagi profil sozlamalari yoki emaildagi obunani bekor qilish havolasi orqali toʻxtatishingiz mumkin.',
        'ru': 'Сервисные напоминания о начатом вами заказе или регистрации: если вы не закончили регистрацию, добавление адреса доставки или оформление заказа, мы можем несколько раз напомнить об оставшемся шаге в Telegram, а об адресе или заказе — по email. Мы делаем это для подготовки договора, о котором вы просили. Отключить их можно в любой момент кнопкой остановки в сообщении, в настройках уведомлений бота, в настройках профиля на сайте или по ссылке отписки в письме.',
    },
}
BACKEND_TRANSLATIONS.update(PRIVACY_SERVICE_REMINDER_TRANSLATIONS)


# ===========================================================================
# Web-to-Telegram link: the API messages of POST /api/v1/auth/telegram-link
# (spec 2026-10-19 D4, RF4). /my-account shows them in its toast, read with
# `get_translation` in CustomerTelegramLinkService. Never "call us".
# ===========================================================================

TELEGRAM_LINK_API_TRANSLATIONS = {
    'api.auth.telegram_link_not_available': {
        'en': "Telegram is already connected to this account, or it can't be connected here.",
        'uz': "Bu hisobga Telegram allaqachon ulangan yoki uni bu yerda ulab bo‘lmaydi.",
        'ru': 'Telegram уже подключён к этому аккаунту или его нельзя подключить здесь.',
    },
    'api.auth.telegram_link_store_unavailable': {
        'en': 'Something went wrong. Please try again in a minute.',
        'uz': "Nimadir xato ketdi. Bir daqiqadan so‘ng qayta urinib ko‘ring.",
        'ru': 'Что-то пошло не так. Попробуйте ещё раз через минуту.',
    },
}
BACKEND_TRANSLATIONS.update(TELEGRAM_LINK_API_TRANSLATIONS)


# ===========================================================================
# Web-to-Telegram link: the customer bot's side (spec 2026-10-19 R4-R6, D5,
# D8, D12, D15). `confirm_prompt` is sent with parse_mode='HTML': `{account}` is
# the masked label, HTML-escaped as data by the bot. The R6 sentences are the
# owner's fixed copy. Cancel reuses `telegram.cancel`. Never "call us".
# ===========================================================================

TELEGRAM_LINK_BOT_TRANSLATIONS = {
    'telegram.web_link.confirm_prompt': {
        'en': 'Connect this Telegram to your Aqua Element account <b>{account}</b>?',
        'uz': "Ushbu Telegram'ni Aqua Element hisobingizga ulaymizmi: <b>{account}</b>?",
        'ru': 'Подключить этот Telegram к вашему аккаунту Aqua Element <b>{account}</b>?',
    },
    'telegram.web_link.yes_button': {
        'en': '✅ Yes, connect',
        'uz': '✅ Ha, ulash',
        'ru': '✅ Да, подключить',
    },
    'telegram.web_link.connected': {
        'en': '✅ Connected, {name}! Delivery updates will come here.',
        'uz': '✅ Ulandi, {name}! Yetkazib berish xabarlari shu yerga keladi.',
        'ru': '✅ Подключено, {name}! Уведомления о доставке будут приходить сюда.',
    },
    'telegram.web_link.expired': {
        'en': 'Open your account on the website and tap the button again.',
        'uz': 'Saytdagi hisobingizni oching va tugmani yana bosing.',
        'ru': 'Откройте свой аккаунт на сайте и нажмите кнопку ещё раз.',
    },
    'telegram.web_link.has_account': {
        'en': "Write to us here in the chat and we'll help.",
        'uz': 'Shu chatda bizga yozing, yordam beramiz.',
        'ru': 'Напишите нам здесь в чате, и мы поможем.',
    },
    'telegram.web_link.cancelled': {
        'en': 'OK, nothing was connected. You can tap the button on the website again.',
        'uz': "Mayli, hech narsa ulanmadi. Saytdagi tugmani yana bosishingiz mumkin.",
        'ru': 'Хорошо, ничего не подключено. Можно снова нажать кнопку на сайте.',
    },
    'telegram.web_link.failed': {
        'en': 'Something went wrong. Please tap the button on the website again in a minute.',
        'uz': "Nimadir xato ketdi. Bir daqiqadan so'ng saytdagi tugmani yana bosing.",
        'ru': 'Что-то пошло не так. Нажмите кнопку на сайте ещё раз через минуту.',
    },
    'telegram.web_link.confirm_number_prompt': {
        'en': '📱 One more step: confirm your number {phone_masked}. Type the 6-digit code we just sent by SMS.',
        'uz': (
            '📱 Yana bir qadam: {phone_masked} raqamingizni tasdiqlang. '
            'Hozirgina SMS orqali yuborgan 6 xonali kodimizni kiriting.'
        ),
        'ru': (
            '📱 Ещё один шаг: подтвердите номер {phone_masked}. '
            'Введите 6-значный код из SMS, которое мы только что отправили.'
        ),
    },
    # D8: the Support button promised on the /my-account card. Free text already
    # reaches the admin Support Inbox.
    'telegram.support.menu_intro': {
        'en': '🆘 Have a question? Just type it here in this chat, and our team will answer you here.',
        'uz': '🆘 Savolingiz bormi? Uni shu chatga yozing, jamoamiz shu yerda javob beradi.',
        'ru': '🆘 Есть вопрос? Просто напишите его в этот чат, и наша команда ответит здесь.',
    },
}
BACKEND_TRANSLATIONS.update(TELEGRAM_LINK_BOT_TRANSLATIONS)


# ===========================================================================
# Web-to-Telegram link: the /my-account card and notes (spec 2026-10-19 D6, D7,
# D13, D14). Storefront keys are dotless English, rendered `|t(current_language)`.
# Never "call us".
# ===========================================================================

TELEGRAM_LINK_WEB_TRANSLATIONS = {
    'Get delivery updates in Telegram': {
        'en': 'Get delivery updates in Telegram',
        'uz': "Yetkazib berish xabarlarini Telegram’da oling",
        'ru': 'Получайте уведомления о доставке в Telegram',
    },
    'Know when your order is confirmed, when the courier is on the way and when they arrive.': {
        'en': 'Know when your order is confirmed, when the courier is on the way and when they arrive.',
        'uz': "Buyurtmangiz qachon tasdiqlangani, kuryer qachon yo‘lga chiqqani va qachon yetib kelganini bilib turing.",
        'ru': 'Узнавайте, когда заказ подтверждён, когда курьер в пути и когда он приехал.',
    },
    'Order again in a few taps': {
        'en': 'Order again in a few taps',
        'uz': 'Bir necha bosishda qayta buyurtma bering',
        'ru': 'Повторный заказ в пару нажатий',
    },
    'Chat with us right in Telegram': {
        'en': 'Chat with us right in Telegram',
        'uz': "Savollaringizni to‘g‘ridan-to‘g‘ri Telegram’da yozing",
        'ru': 'Пишите нам прямо в Telegram',
    },
    'Open in Telegram': {
        'en': 'Open in Telegram',
        'uz': "Telegram’da ochish",
        'ru': 'Открыть в Telegram',
    },
    'Telegram connected. Delivery updates now come to Telegram instead of email.': {
        'en': 'Telegram connected. Delivery updates now come to Telegram instead of email.',
        'uz': "Telegram ulandi. Yetkazib berish xabarlari endi email o‘rniga Telegram’ga keladi.",
        'ru': 'Telegram подключён. Уведомления о доставке теперь приходят в Telegram, а не на email.',
    },
    'Open the bot': {
        'en': 'Open the bot',
        'uz': 'Botni ochish',
        'ru': 'Открыть бота',
    },
    'Telegram is connected, but our bot is stopped in your Telegram, so updates come by email. Open the bot and press Start to get them in Telegram again.': {
        'en': 'Telegram is connected, but our bot is stopped in your Telegram, so updates come by email. Open the bot and press Start to get them in Telegram again.',
        'uz': "Telegram ulangan, lekin botimiz Telegram’ingizda to‘xtatilgan, shuning uchun xabarlar email orqali keladi. Ularni yana Telegram’da olish uchun botni oching va «Boshlash» tugmasini bosing.",
        'ru': 'Telegram подключён, но наш бот остановлен в вашем Telegram, поэтому уведомления приходят на email. Откройте бота и нажмите «Запустить», чтобы снова получать их в Telegram.',
    },
    'Something went wrong. Please try again in a minute.': {
        'en': 'Something went wrong. Please try again in a minute.',
        'uz': "Nimadir xato ketdi. Bir daqiqadan so‘ng qayta urinib ko‘ring.",
        'ru': 'Что-то пошло не так. Попробуйте ещё раз через минуту.',
    },
}
BACKEND_TRANSLATIONS.update(TELEGRAM_LINK_WEB_TRANSLATIONS)


# ===========================================================================
# Onboarding on the web: the checkout phone step and its refusal (spec
# 2026-12-10 D7, F4). Storefront keys are dotless English; the dotted key is
# the whole refusal sentence create_order raises. Never "call us".
# ===========================================================================

ONBOARDING_WEB_TRANSLATIONS = {
    'Add your phone so the driver can reach you': {
        'en': 'Add your phone so the driver can reach you',
        'uz': 'Haydovchi siz bilan bogʻlana olishi uchun telefon raqamingizni qoʻshing',
        'ru': 'Добавьте номер телефона, чтобы водитель мог с вами связаться',
    },
    'Add phone number': {
        'en': 'Add phone number',
        'uz': 'Telefon raqamini qoʻshish',
        'ru': 'Добавить номер телефона',
    },
    'Back to checkout': {
        'en': 'Back to checkout',
        'uz': 'Buyurtmani rasmiylashtirishga qaytish',
        'ru': 'Вернуться к оформлению заказа',
    },
    'api.orders.phone_required': {
        'en': 'Add your phone number so the driver can reach you, then place your order.',
        'uz': 'Haydovchi siz bilan bogʻlana olishi uchun telefon raqamingizni qoʻshing, soʻng buyurtma bering.',
        'ru': 'Добавьте номер телефона, чтобы водитель мог с вами связаться, и оформите заказ.',
    },
}
BACKEND_TRANSLATIONS.update(ONBOARDING_WEB_TRANSLATIONS)


# ============================================================================
# Subscription action guards (docs/superpowers/specs/2026-10-26-web-subscription-management-design.md
# §5 B1, B8, B9, §12). ONE guard per action in SubscriptionService publishes each refusal as
# `allowed_actions.<action>.block_reason` AND answers the refused write with the same text, so the
# website, the bot and admin show one sentence. Page-unique keys under api.subscriptions.action.* /
# .schedule.* / .payment.*. The three skip_reason rows are the customer's own skip reasons (the chips),
# beside the system reasons above. Positive tone; never "call us". uz/ru need a native read before prod.
# ============================================================================
SUBSCRIPTION_ACTION_GUARD_TRANSLATIONS = {
    'api.subscriptions.action.pay.nothing_to_pay': {
        'en': "There's nothing to pay right now.",
        'uz': "Hozircha to'lanadigan narsa yo'q.",
        'ru': 'Сейчас оплачивать нечего.',
    },
    'api.subscriptions.action.skip.not_active': {
        'en': 'You can skip a delivery while the subscription is active.',
        'uz': "Obuna faol bo'lganda yetkazib berishni o'tkazib yuborishingiz mumkin.",
        'ru': 'Пропустить доставку можно, пока подписка активна.',
    },
    'api.subscriptions.action.pause.not_active': {
        'en': "This subscription isn't running right now, so there's nothing to pause.",
        'uz': "Bu obuna hozir ishlamayapti, shuning uchun to'xtatadigan narsa yo'q.",
        'ru': 'Эта подписка сейчас не действует, поэтому приостанавливать нечего.',
    },
    'api.subscriptions.action.resume.not_paused': {
        'en': "This subscription isn't paused, so there's nothing to resume.",
        'uz': "Bu obuna to'xtatilmagan, shuning uchun davom ettiradigan narsa yo'q.",
        'ru': 'Эта подписка не приостановлена, поэтому возобновлять нечего.',
    },
    'api.subscriptions.action.cancel.already_cancelled': {
        'en': 'This subscription is already cancelled.',
        'uz': 'Bu obuna allaqachon bekor qilingan.',
        'ru': 'Эта подписка уже отменена.',
    },
    'api.subscriptions.action.edit.closed': {
        'en': "This subscription has ended, so it can't be changed. You can set up a new one any time.",
        'uz': "Bu obuna yakunlangan, shuning uchun uni o'zgartirib bo'lmaydi. Istalgan vaqtda yangisini yaratishingiz mumkin.",
        'ru': 'Эта подписка завершена, поэтому изменить её нельзя. Вы можете оформить новую в любое время.',
    },
    'api.subscriptions.action.remove_item.last_item': {
        'en': 'A subscription needs at least one product. Need a break instead? Pause.',
        'uz': "Obunada kamida bitta mahsulot bo'lishi kerak. Tanaffus kerakmi? To'xtatib qo'ying.",
        'ru': 'В подписке должен быть хотя бы один товар. Нужен перерыв? Приостановите её.',
    },
    'api.subscriptions.action.create_next_order.not_active': {
        'en': 'Orders are created only while the subscription is active.',
        'uz': "Buyurtmalar faqat obuna faol bo'lganda yaratiladi.",
        'ru': 'Заказы создаются, только пока подписка активна.',
    },
    'api.subscriptions.schedule.day_of_week_required': {
        'en': 'Choose the day of the week for your deliveries.',
        'uz': 'Yetkazib berish uchun hafta kunini tanlang.',
        'ru': 'Выберите день недели для доставки.',
    },
    'api.subscriptions.schedule.day_of_month_required': {
        'en': 'Choose the day of the month for your deliveries.',
        'uz': 'Yetkazib berish uchun oyning kunini tanlang.',
        'ru': 'Выберите число месяца для доставки.',
    },
    'api.subscriptions.schedule.slot_not_offered_on_day': {
        'en': "This delivery time isn't available on the day you chose. Pick another time, or Any time.",
        'uz': "Bu yetkazib berish vaqti siz tanlagan kunda mavjud emas. Boshqa vaqtni yoki «Istalgan vaqtda»ni tanlang.",  # NATIVE-READ
        'ru': 'Это время доставки недоступно в выбранный день. Выберите другое время или «В любое время».',  # NATIVE-READ
    },
    # Reworded in step 4 (spec 2026-10-27 §6.4): a monthly slot must cover every DELIVERY day, not every weekday.
    'api.subscriptions.schedule.slot_not_every_day': {
        'en': "For a monthly delivery, pick a time that's available on every delivery day, or Any time.",
        'uz': "Oylik yetkazib berish uchun har bir yetkazib berish kunida mavjud vaqtni yoki «Istalgan vaqtda»ni tanlang.",  # NATIVE-READ
        'ru': 'Для ежемесячной доставки выберите время, доступное в каждый день доставки, или «В любое время».',  # NATIVE-READ
    },
    'api.subscriptions.payment.method_not_offered': {
        'en': "This payment method isn't available for this subscription right now. Pick another one.",
        'uz': "Bu to'lov usuli hozircha ushbu obuna uchun mavjud emas. Boshqasini tanlang.",
        'ru': 'Этот способ оплаты сейчас недоступен для этой подписки. Выберите другой.',
    },
    'api.subscriptions.skip_reason.still_have_water': {
        'en': 'I still have water',
        'uz': 'Suvim hali bor',
        'ru': 'Вода ещё есть',
    },
    'api.subscriptions.skip_reason.away': {
        'en': "I'll be away",
        'uz': "Men bo'lmayman",
        'ru': 'Меня не будет',
    },
    'api.subscriptions.skip_reason.other': {
        'en': 'Other',
        'uz': 'Boshqa',
        'ru': 'Другое',
    },
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_ACTION_GUARD_TRANSLATIONS)


# ============================================================================
# Website display labels (docs/superpowers/specs/2026-10-26-web-subscription-management-design.md §5 B11):
# business_app/utils/display_labels.py words every date, delivery window, amount, "today"/"tomorrow"/
# "in N days" and payment-method name the website shows, from these rows. Website-only (spec §12): the bot
# and the emails keep their own formats. Every date label is in the nominative (ru/uz weekday names lower
# case), so copy that embeds one places it after a colon or a dash. `in_days.*` are CLDR integer plural
# forms picked by shared.i18n_rendering.plural_key (ru one/few/many, en and uz one/other); all four are
# seeded in every language. Money keeps a no-break space before the unit. uz/ru need a native read.
# ============================================================================
_WEEKDAYS = (
    ('Monday', 'dushanba', 'понедельник'),
    ('Tuesday', 'seshanba', 'вторник'),
    ('Wednesday', 'chorshanba', 'среда'),
    ('Thursday', 'payshanba', 'четверг'),
    ('Friday', 'juma', 'пятница'),
    ('Saturday', 'shanba', 'суббота'),
    ('Sunday', 'yakshanba', 'воскресенье'),
)
_WEEKDAYS_SHORT = (
    ('Mon', 'Du', 'пн'), ('Tue', 'Se', 'вт'), ('Wed', 'Ch', 'ср'), ('Thu', 'Pa', 'чт'),
    ('Fri', 'Ju', 'пт'), ('Sat', 'Sh', 'сб'), ('Sun', 'Ya', 'вс'),
)
# The month as it follows a day number ("30 October", "30-oktabr", "30 октября").
_MONTHS = (
    ('January', 'yanvar', 'января'), ('February', 'fevral', 'февраля'), ('March', 'mart', 'марта'),
    ('April', 'aprel', 'апреля'), ('May', 'may', 'мая'), ('June', 'iyun', 'июня'),
    ('July', 'iyul', 'июля'), ('August', 'avgust', 'августа'), ('September', 'sentabr', 'сентября'),
    ('October', 'oktabr', 'октября'), ('November', 'noyabr', 'ноября'), ('December', 'dekabr', 'декабря'),
)
_MONTHS_SHORT = (
    ('Jan', 'yan', 'янв.'), ('Feb', 'fev', 'февр.'), ('Mar', 'mar', 'мар.'), ('Apr', 'apr', 'апр.'),
    ('May', 'may', 'мая'), ('Jun', 'iyn', 'июн.'), ('Jul', 'iyl', 'июл.'), ('Aug', 'avg', 'авг.'),
    ('Sep', 'sen', 'сент.'), ('Oct', 'okt', 'окт.'), ('Nov', 'noy', 'нояб.'), ('Dec', 'dek', 'дек.'),
)


def _named(prefix, names, start):
    return {
        f'{prefix}.{index}': {'en': en, 'uz': uz, 'ru': ru}
        for index, (en, uz, ru) in enumerate(names, start=start)
    }


WEB_DISPLAY_LABEL_TRANSLATIONS = {
    **_named('web.display_labels.weekday', _WEEKDAYS, 0),
    **_named('web.display_labels.weekday_short', _WEEKDAYS_SHORT, 0),
    **_named('web.display_labels.month', _MONTHS, 1),
    **_named('web.display_labels.month_short', _MONTHS_SHORT, 1),
    'web.display_labels.date_long': {
        'en': '{weekday}, {day} {month}', 'uz': '{day}-{month}, {weekday}', 'ru': '{weekday}, {day} {month}',
    },
    'web.display_labels.date_short': {
        'en': '{weekday} {day} {month}', 'uz': '{day}-{month}, {weekday}', 'ru': '{weekday}, {day} {month}',
    },
    'web.display_labels.day_month': {'en': '{day} {month}', 'uz': '{day}-{month}', 'ru': '{day} {month}'},
    'web.display_labels.money': {'en': "{amount}\u00a0so'm", 'uz': "{amount}\u00a0so'm", 'ru': '{amount}\u00a0сум'},
    'web.display_labels.litres': {
        'en': '{amount}\u00a0L',
        'uz': '{amount}\u00a0l',  # NATIVE-READ
        'ru': '{amount}\u00a0л',  # NATIVE-READ
    },
    'web.display_labels.today': {'en': 'today', 'uz': 'bugun', 'ru': 'сегодня'},
    'web.display_labels.tomorrow': {'en': 'tomorrow', 'uz': 'ertaga', 'ru': 'завтра'},
    'web.display_labels.in_days.one': {'en': 'in {count} day', 'uz': '{count} kundan keyin', 'ru': 'через {count} день'},
    'web.display_labels.in_days.few': {'en': 'in {count} days', 'uz': '{count} kundan keyin', 'ru': 'через {count} дня'},
    'web.display_labels.in_days.many': {'en': 'in {count} days', 'uz': '{count} kundan keyin', 'ru': 'через {count} дней'},
    'web.display_labels.in_days.other': {'en': 'in {count} days', 'uz': '{count} kundan keyin', 'ru': 'через {count} дня'},
    'web.display_labels.deadline.today': {'en': '{time} today', 'uz': 'bugun, soat {time}', 'ru': 'сегодня, {time}'},
    'web.display_labels.deadline.tomorrow': {
        'en': '{time} tomorrow', 'uz': 'ertaga, soat {time}', 'ru': 'завтра, {time}',
    },
    'web.display_labels.deadline.weekday': {
        'en': '{time} on {weekday}', 'uz': '{weekday}, soat {time}', 'ru': '{weekday}, {time}',
    },
    'web.display_labels.deadline.date': {'en': '{time} on {date}', 'uz': '{date}, soat {time}', 'ru': '{date}, {time}'},
    'web.display_labels.payment_method.cash': {'en': 'Cash', 'uz': 'Naqd pul', 'ru': 'Наличные'},
    'web.display_labels.payment_method.click': {'en': 'Click', 'uz': 'Click', 'ru': 'Click'},
    'web.display_labels.payment_method.card': {'en': 'Card', 'uz': 'Karta', 'ru': 'Карта'},
    'web.display_labels.payment_method.payme': {'en': 'Payme', 'uz': 'Payme', 'ru': 'Payme'},
    'web.display_labels.payment_method.loyalty_points': {'en': 'AquaCoins', 'uz': 'AquaCoins', 'ru': 'AquaCoins'},
    'web.display_labels.payment_method.business_account': {
        'en': 'Bank transfer', 'uz': "Bank o‘tkazmasi", 'ru': 'Банковский перевод',
    },
}
BACKEND_TRANSLATIONS.update(WEB_DISPLAY_LABEL_TRANSLATIONS)


# ============================================================================
# Duplicate-address guard (spec 2026-11-18-duplicate-address-guard §6.11): the refusals raised by
# business_app/services/address_guard_service.py (the possible-duplicate 409 and the customer pin rules' 400s) and
# the move route's missing-pin 400. Perk tone; never "call us": Support or the bot chat. uz/ru are the spec's
# draft, for the owner to skim. tests/unit/test_address_duplicate_copy_is_seeded.py holds every key of the feature.
# ============================================================================
ADDRESS_DUPLICATE_GUARD_TRANSLATIONS = {
    # The admin panel's possible-duplicate dialog (admin_ui/src/pages/Users.js; the staff and bot copy is below).
    'ui.users.address_duplicate_title': {
        'en': 'Possible duplicate address',
        'uz': 'Takroriy manzil bo‘lishi mumkin',
        'ru': 'Возможный дубликат адреса',
    },
    'ui.users.address_duplicate_body': {
        'en': 'This customer already has an address close to this pin:',
        'uz': 'Mijozning shu nuqtaga yaqin manzili bor:',
        'ru': 'У клиента уже есть адрес рядом с этой точкой:',
    },
    'ui.users.address_duplicate_create_anyway': {
        'en': 'Create anyway',
        'uz': 'Baribir yaratish',
        'ru': 'Всё равно создать',
    },
    'ui.users.address_duplicate_save_anyway': {
        'en': 'Save anyway',
        'uz': 'Baribir saqlash',
        'ru': 'Всё равно сохранить',
    },
    # The outlet-held address pin (admin_ui/src/pages/Users.js): the edit modal's note, its button and the card tag.
    'ui.users.address_pin_outlet_note': {
        'en': 'This address belongs to the outlet {{name}}. Its pin moves with the outlet: open the outlet and use Move pin.',
        'uz': "Bu manzil {{name}} savdo nuqtasiga tegishli. Uning xaritadagi nuqtasi savdo nuqtasi bilan birga ko‘chadi: savdo nuqtasini oching va «Nuqtani ko'chirish» tugmasini bosing.",  # NATIVE-READ
        'ru': 'Этот адрес принадлежит торговой точке {{name}}. Его точка на карте переносится вместе с ней: откройте торговую точку и нажмите «Перенести точку».',  # NATIVE-READ
    },
    'ui.users.address_pin_outlet_open': {
        'en': 'Open outlet',
        'uz': 'Savdo nuqtasini ochish',  # NATIVE-READ
        'ru': 'Открыть торговую точку',  # NATIVE-READ
    },
    'ui.users.address_outlet_tag': {
        'en': 'Outlet: {{name}}',
        'uz': 'Savdo nuqtasi: {{name}}',  # NATIVE-READ
        'ru': 'Торговая точка: {{name}}',  # NATIVE-READ
    },
    'api.addresses.error.possible_duplicate': {
        'en': 'You already have an address saved at this spot.',
        'uz': 'Bu joyda saqlangan manzilingiz allaqachon bor.',
        'ru': 'У вас уже есть сохранённый адрес в этом месте.',
    },
    'api.addresses.error.pin_with_driver': {
        'en': "Your order is already on its way to this address. You can move its pin as soon as it's delivered.",
        'uz': 'Buyurtmangiz shu manzilga yo‘lda. Yetkazilgach, nuqtasini ko‘chirishingiz mumkin.',
        'ru': 'Ваш заказ уже едет по этому адресу. Перенести точку можно сразу после доставки.',
    },
    'api.addresses.error.pin_shared_place': {
        'en': (
            'This address is shared with other customers, so our team looks after its pin. '
            "Write to us in Support and we'll move it for you."
        ),
        'uz': (
            'Bu manzil boshqa mijozlar bilan umumiy, shuning uchun uning nuqtasini jamoamiz boshqaradi. '
            'Qo‘llab-quvvatlashga yozing — o‘zimiz ko‘chirib qo‘yamiz.'
        ),
        'ru': (
            'Этот адрес общий с другими клиентами, поэтому его точкой занимается наша команда. '
            'Напишите нам в поддержку — мы перенесём её сами.'
        ),
    },
    'api.addresses.error.pin_outlet': {
        'en': (
            'This address belongs to a business branch, so our team looks after its pin. '
            "Write to us in Support and we'll move it for you."
        ),
        'uz': (
            'Bu manzil filialga tegishli, shuning uchun uning nuqtasini jamoamiz boshqaradi. '
            'Qo‘llab-quvvatlashga yozing — o‘zimiz ko‘chirib qo‘yamiz.'
        ),
        'ru': (
            'Этот адрес принадлежит филиалу, поэтому его точкой занимается наша команда. '
            'Напишите нам в поддержку — мы перенесём её сами.'
        ),
    },
    # The staff OUTLET rule (address_guard_service.py assert_pin_movable(staff=True): the admin Users page) and the
    # outlet pin write's stale-outlet 409 (address_pin_service.py apply_pin_change with an outlet), spec 2026-11-23
    # §4.3. Admin copy: an outlet-held pin moves only with the outlet.
    'api.admin.addresses.error.pin_outlet': {
        'en': (
            'This address belongs to a business outlet, so its pin moves with the outlet. '
            'Open the outlet in Sales → Outlets and move the pin there.'
        ),
        'uz': (
            'Bu manzil savdo nuqtasiga tegishli, shuning uchun uning xaritadagi nuqtasi '  # NATIVE-READ
            'savdo nuqtasi bilan birga ko‘chadi. Savdo → Savdo nuqtalari bo‘limida '  # NATIVE-READ
            'savdo nuqtasini oching va nuqtani o‘sha yerda ko‘chiring.'  # NATIVE-READ
        ),
        'ru': (
            'Этот адрес принадлежит торговой точке, поэтому его точка на карте переносится '  # NATIVE-READ
            'вместе с ней. Откройте торговую точку в разделе Продажи → Торговые точки '  # NATIVE-READ
            'и перенесите точку там.'  # NATIVE-READ
        ),
    },
    'api.admin.outlets.error.address_changed': {
        'en': "The outlet's address changed while its pin was being moved. Open the outlet again and retry.",
        'uz': (
            'Nuqta ko‘chirilayotganda savdo nuqtasining manzili o‘zgardi. '  # NATIVE-READ
            'Savdo nuqtasini qaytadan oching va yana urinib ko‘ring.'  # NATIVE-READ
        ),
        'ru': (
            'Пока переносилась точка, у торговой точки сменился адрес. '  # NATIVE-READ
            'Откройте торговую точку заново и повторите.'  # NATIVE-READ
        ),
    },
    'api.addresses.error.move_too_far': {
        'en': "That's a new place! Add it as a new address, so each place keeps its own bottle count.",
        'uz': 'Bu yangi joy! Uni yangi manzil sifatida qo‘shing — har bir joyning idishlar hisobi alohida yuritiladi.',
        'ru': 'Это новое место! Добавьте его как новый адрес — у каждого места будет свой учёт бутылей.',
    },
    'api.addresses.error.move_needs_pin': {
        'en': 'Drop a pin on the map to move this address.',
        'uz': 'Manzilni ko‘chirish uchun xaritada nuqta belgilang.',
        'ru': 'Чтобы перенести адрес, поставьте точку на карте.',
    },
    # The customer bot's duplicate prompt (telegram_bot/handlers/profile.py::_show_duplicate_prompt) and what its
    # Use / Move buttons answer. Sent with no parse mode, so the customer's own labels need no escaping.
    'telegram.address.duplicate_prompt_header': {
        'en': '📍 You already have an address saved right here:',
        'uz': '📍 Aynan shu yerda saqlangan manzilingiz bor:',
        'ru': '📍 Здесь у вас уже есть сохранённый адрес:',
    },
    'telegram.address.duplicate_prompt_line': {
        'en': '{label} · ~{distance} m',
        'uz': '{label} · ~{distance} m',
        'ru': '{label} · ~{distance} м',
    },
    'telegram.address.duplicate_prompt_footer': {
        'en': 'Choose it and your orders and bottle count stay in one place.',
        'uz': 'Uni tanlang — buyurtmalar va idishlar hisobi bir joyda qoladi.',
        'ru': 'Выберите его — заказы и учёт бутылей останутся в одном месте.',
    },
    'telegram.address.duplicate_use_button': {
        'en': '✅ Use “{label}”',
        'uz': '✅ «{label}» manzilini tanlash',
        'ru': '✅ Выбрать «{label}»',
    },
    'telegram.address.duplicate_move_button': {
        'en': '📌 Move “{label}” to this pin',
        'uz': '📌 «{label}»ni shu nuqtaga ko‘chirish',
        'ru': '📌 Перенести «{label}» на эту точку',
    },
    'telegram.address.duplicate_new_button': {
        'en': '➕ Save as a new address',
        'uz': '➕ Yangi manzil sifatida saqlash',
        'ru': '➕ Сохранить как новый адрес',
    },
    'telegram.address.duplicate_save_here_button': {
        'en': '📌 Save here anyway',
        'uz': '📌 Baribir shu yerga saqlash',
        'ru': '📌 Всё равно сохранить здесь',
    },
    'telegram.address.duplicate_kept': {
        'en': '👍 Kept your saved address “{label}”.',
        'uz': '👍 Saqlangan «{label}» manzilingiz qoldirildi.',
        'ru': '👍 Оставили ваш сохранённый адрес «{label}».',
    },
    'telegram.address.duplicate_moved': {
        'en': '📌 “{label}” is now at the new pin.',
        'uz': '📌 «{label}» endi yangi nuqtada.',
        'ru': '📌 «{label}» теперь на новой точке.',
    },
    # The bot's copy for each pin-move refusal (`details.reason`), keyed by telegram_bot/handlers/profile.py's
    # PIN_REFUSAL_COPY.
    'telegram.address.pin_with_driver': {
        'en': "🚚 Your order is already on its way to “{label}”. You can move its pin as soon as it's delivered.",
        'uz': '🚚 Buyurtmangiz «{label}» manziliga yo‘lda. Yetkazilgach, nuqtasini ko‘chirishingiz mumkin.',
        'ru': '🚚 Ваш заказ уже едет на «{label}». Перенести точку можно сразу после доставки.',
    },
    'telegram.address.pin_shared_place': {
        'en': (
            '🤝 “{label}” is shared with other customers, so our team looks after its pin. '
            "Write to us in Support and we'll move it for you."
        ),
        'uz': (
            '🤝 «{label}» boshqa mijozlar bilan umumiy, shuning uchun uning nuqtasini jamoamiz boshqaradi. '
            'Qo‘llab-quvvatlashga yozing — o‘zimiz ko‘chirib qo‘yamiz.'
        ),
        'ru': (
            '🤝 «{label}» — общий адрес с другими клиентами, поэтому его точкой занимается наша команда. '
            'Напишите нам в поддержку — мы перенесём её сами.'
        ),
    },
    'telegram.address.pin_outlet': {
        'en': (
            '🏪 “{label}” belongs to a business branch, so our team looks after its pin. '
            "Write to us in Support and we'll move it for you."
        ),
        'uz': (
            '🏪 «{label}» filialga tegishli, shuning uchun uning nuqtasini jamoamiz boshqaradi. '
            'Qo‘llab-quvvatlashga yozing — o‘zimiz ko‘chirib qo‘yamiz.'
        ),
        'ru': (
            '🏪 «{label}» принадлежит филиалу, поэтому его точкой занимается наша команда. '
            'Напишите нам в поддержку — мы перенесём её сами.'
        ),
    },
    'telegram.address.move_too_far': {
        'en': "✨ That's a new place! Add it as a new address, so each place keeps its own bottle count.",
        'uz': (
            '✨ Bu yangi joy! Uni yangi manzil sifatida qo‘shing — '
            'har bir joyning idishlar hisobi alohida yuritiladi.'
        ),
        'ru': '✨ Это новое место! Добавьте его как новый адрес — у каждого места будет свой учёт бутылей.',
    },
    # Edit location (telegram_bot/handlers/profile.py::edit_location_handler / relocation_pin_received): the durable
    # prompt, its expiry, and the moved address. The expiry quotes 'telegram.address.edit_location_button' as seeded
    # in each language, without its 📍, so the customer finds the button it names.
    'telegram.address.location_edit_prompt': {
        'en': '📍 Send the new location for “{label}”: tap the button below or 📎 → Location.',
        'uz': '📍 «{label}» uchun yangi joylashuvni yuboring: pastdagi tugma yoki 📎 → Joylashuv.',
        'ru': '📍 Отправьте новую геопозицию для «{label}»: кнопка ниже или 📎 → Геопозиция.',
    },
    'telegram.address.location_edit_send_pin': {
        'en': '📍 Just send the location with the button below, and we\'ll move “{label}” there.',
        'uz': '📍 Pastdagi tugma orqali joylashuvni yuboring — «{label}»ni o‘sha yerga ko‘chiramiz.',
        'ru': '📍 Просто отправьте геопозицию кнопкой ниже — и мы перенесём «{label}» туда.',
    },
    'telegram.address.location_edit_expired': {
        'en': '⏱ That location request has expired. Open the address and tap “Edit Location” again.',
        'uz': '⏱ Joylashuv so‘rovi muddati tugadi. Manzilni oching va «Joylashuvni tahrirlash»ni qayta bosing.',
        'ru': '⏱ Запрос геопозиции истёк. Откройте адрес и снова нажмите «Изменить местоположение».',
    },
    'telegram.address.location_updated': {
        'en': '📌 Location of “{label}” updated. The address text stays: {line}',
        'uz': '📌 «{label}» joylashuvi yangilandi. Manzil matni o‘zgarmadi: {line}',
        'ru': '📌 Геопозиция «{label}» обновлена. Текст адреса остался: {line}',
    },
}
BACKEND_TRANSLATIONS.update(ADDRESS_DUPLICATE_GUARD_TRANSLATIONS)


# ============================================================================
# The subscription page's published answers (spec 2026-10-26 §5 B2-B6, §12), worded by
# business_app/services/subscription_display.py: the status chips (one palette, `{code, label, tone}`), the
# line under the next delivery's order, the schedule and summary sentences, the kept-order note and the
# preview's sentence. Page-unique keys under api.subscriptions.page.*. Positive tone; never "call us"; no
# discount or savings language. `preview.per_month.*` are CLDR plural forms (see above). uz/ru need a
# native read before prod.
# ============================================================================
SUBSCRIPTION_PAGE_DATA_TRANSLATIONS = {
    'api.subscriptions.page.status.paid': {'en': 'Paid', 'uz': "To'langan", 'ru': 'Оплачено'},
    'api.subscriptions.page.status.delivered': {'en': 'Delivered', 'uz': 'Yetkazildi', 'ru': 'Доставлено'},
    'api.subscriptions.page.status.awaiting_payment': {
        'en': 'Waiting for payment', 'uz': "To'lov kutilmoqda", 'ru': 'Ожидает оплаты',
    },
    'api.subscriptions.page.status.awaiting_new_date': {
        'en': 'Awaiting new date', 'uz': 'Yangi sana kutilmoqda', 'ru': 'Ждёт новую дату',
    },
    'api.subscriptions.page.status.placed': {'en': 'Placed', 'uz': 'Rasmiylashtirildi', 'ru': 'Оформлен'},
    'api.subscriptions.page.status.on_the_way': {'en': 'On the way', 'uz': "Yo'lda", 'ru': 'В пути'},
    'api.subscriptions.page.status.pay_on_delivery': {
        'en': 'Pay on delivery', 'uz': "Yetkazib berishda to'lov", 'ru': 'Оплата при получении',
    },
    'api.subscriptions.page.status.bank_transfer': {
        'en': 'Bank transfer', 'uz': "Bank o'tkazmasi", 'ru': 'Банковский перевод',
    },
    'api.subscriptions.page.status.cancelled': {'en': 'Cancelled', 'uz': 'Bekor qilindi', 'ru': 'Отменён'},
    'api.subscriptions.page.status.returned': {'en': 'Returned', 'uz': 'Qaytarildi', 'ru': 'Возвращён'},
    'api.subscriptions.page.status.skipped': {'en': 'Skipped', 'uz': "O'tkazib yuborildi", 'ru': 'Пропущено'},
    'api.subscriptions.page.status.payment_failed': {
        'en': 'Payment failed', 'uz': "To'lov amalga oshmadi", 'ru': 'Оплата не прошла',
    },
    'api.subscriptions.page.payment_note.pay_by': {
        'en': 'Pay by {deadline} so we can bring it.',
        'uz': "Buyurtmani olib kelishimiz uchun to'lov muddati: {deadline}.",
        'ru': 'Срок оплаты — {deadline}. Оплатите, чтобы мы привезли заказ.',
    },
    'api.subscriptions.page.payment_note.payment_failed': {
        'en': "That payment didn't go through. Your order is still waiting, and you can try again until {deadline}.",
        'uz': "To'lov amalga oshmadi. Buyurtmangiz hali kutmoqda, qayta urinib ko'rish muddati: {deadline}.",
        'ru': 'Оплата не прошла. Заказ всё ещё ждёт, попробовать снова можно до срока — {deadline}.',
    },
    'api.subscriptions.page.payment_note.paid': {
        'en': 'Paid. This delivery will arrive as planned.',
        'uz': "To'langan. Bu yetkazib berish rejadagidek keladi.",
        'ru': 'Оплачено. Доставка приедет по плану.',
    },
    'api.subscriptions.page.payment_note.pay_on_delivery': {
        'en': 'Pay the driver at the door.',
        'uz': "To'lovni eshik oldida haydovchiga qilasiz.",
        'ru': 'Оплатите курьеру при получении.',
    },
    'api.subscriptions.page.payment_note.bank_transfer': {
        'en': 'Your company pays by bank transfer under its contract.',
        'uz': "Kompaniyangiz shartnoma bo'yicha bank o'tkazmasi orqali to'laydi.",
        'ru': 'Ваша компания оплачивает банковским переводом по договору.',
    },
    'api.subscriptions.page.cadence.daily': {'en': 'Every day', 'uz': 'Har kuni', 'ru': 'Каждый день'},
    'api.subscriptions.page.cadence.weekly': {
        'en': 'Every {weekday}', 'uz': 'Har hafta: {weekday}', 'ru': 'Каждую неделю: {weekday}',
    },
    'api.subscriptions.page.cadence.biweekly': {
        'en': 'Every other {weekday}', 'uz': 'Ikki haftada bir: {weekday}', 'ru': 'Раз в две недели: {weekday}',
    },
    'api.subscriptions.page.cadence.monthly': {
        'en': 'Every month on day {day}', 'uz': 'Har oyning {day}-kuni', 'ru': 'Каждый месяц, {day}-го числа',
    },
    'api.subscriptions.page.cadence.weekly_no_day': {'en': 'Every week', 'uz': 'Har hafta', 'ru': 'Каждую неделю'},
    'api.subscriptions.page.cadence.biweekly_no_day': {
        'en': 'Every 2 weeks', 'uz': 'Ikki haftada bir', 'ru': 'Раз в две недели',
    },
    'api.subscriptions.page.cadence.monthly_no_day': {'en': 'Every month', 'uz': 'Har oy', 'ru': 'Каждый месяц'},
    'api.subscriptions.page.schedule_with_window': {
        'en': '{cadence}, {window}', 'uz': '{cadence}, {window}', 'ru': '{cadence}, {window}',
    },
    'api.subscriptions.page.since': {'en': 'Since {date}.', 'uz': '{date}dan beri.', 'ru': 'С {date}.'},
    'api.subscriptions.page.summary': {
        'en': '{schedule}. {since}', 'uz': '{schedule}. {since}', 'ru': '{schedule}. {since}',
    },
    'api.subscriptions.page.date_with_window': {
        'en': '{date}, {window}', 'uz': '{date}, {window}', 'ru': '{date}, {window}',
    },
    'api.subscriptions.page.kept_order_note': {
        'en': 'Your order for {date} stays as it is.',
        'uz': "{date} uchun buyurtmangiz o'zgarishsiz qoladi.",
        'ru': 'Заказ на {date} остаётся без изменений.',
    },
    'api.subscriptions.page.preview.first_delivery': {
        'en': 'Your first delivery with these changes: {date}.',
        'uz': "O'zgarishlardan keyingi birinchi yetkazib berish: {date}.",
        'ru': 'Первая доставка с этими изменениями: {date}.',
    },
    'api.subscriptions.page.preview.first_delivery_paused': {
        'en': 'If you resume today, your first delivery with these changes: {date}.',
        'uz': "Bugun davom ettirsangiz, o'zgarishlardan keyingi birinchi yetkazib berish: {date}.",
        'ru': 'Если возобновить сегодня, первая доставка с этими изменениями: {date}.',
    },
    'api.subscriptions.page.preview.per_month.one': {
        'en': 'About {count} delivery a month, about {amount}.',
        'uz': 'Oyiga taxminan {count} ta yetkazib berish, taxminan {amount}.',
        'ru': 'Примерно {count} доставка в месяц, около {amount}.',
    },
    'api.subscriptions.page.preview.per_month.few': {
        'en': 'About {count} deliveries a month, about {amount}.',
        'uz': 'Oyiga taxminan {count} ta yetkazib berish, taxminan {amount}.',
        'ru': 'Примерно {count} доставки в месяц, около {amount}.',
    },
    'api.subscriptions.page.preview.per_month.many': {
        'en': 'About {count} deliveries a month, about {amount}.',
        'uz': 'Oyiga taxminan {count} ta yetkazib berish, taxminan {amount}.',
        'ru': 'Примерно {count} доставок в месяц, около {amount}.',
    },
    'api.subscriptions.page.preview.per_month.other': {
        'en': 'About {count} deliveries a month, about {amount}.',
        'uz': 'Oyiga taxminan {count} ta yetkazib berish, taxminan {amount}.',
        'ru': 'Примерно {count} доставки в месяц, около {amount}.',
    },
    'api.subscriptions.error.invalid_page': {
        'en': 'Page numbers must be whole numbers from 1.',
        'uz': "Sahifa raqami 1 dan boshlanadigan butun son bo'lishi kerak.",
        'ru': 'Номер страницы должен быть целым числом от 1.',
    },
    'api.subscriptions.error.too_many_items': {
        'en': 'A subscription can hold up to {maximum} products.',
        'uz': "Obunada ko'pi bilan {maximum} ta mahsulot bo'lishi mumkin.",
        'ru': 'В подписке может быть не больше {maximum} товаров.',
    },
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_PAGE_DATA_TRANSLATIONS)


# ============================================================================
# The customer bot's subscription screens, reading the backend's published answers (plan 2026-10-26 Task 5;
# spec §6): a stale Skip says so, and the delivery time can be changed. Cancel's label and confirm words are the
# backend's published `allowed_actions.cancel` (step 4).
# Positive tone; never "call us"; no discount language. uz/ru need a native read before prod.
# ============================================================================
SUBSCRIPTION_BOT_PUBLISHED_ANSWERS_TRANSLATIONS = {
    'telegram.subscription.skip_stale': {
        'en': 'This changed. Refresh to see the latest.',
        'uz': "Ma'lumot o'zgargan. Yangilab, so'nggisini ko'ring.",
        'ru': 'Данные изменились. Обновите, чтобы увидеть актуальные.',
    },
    'telegram.subscription.change_time_slot': {
        'en': '🕘 Change Delivery Time',
        'uz': "🕘 Yetkazish vaqtini o'zgartirish",
        'ru': '🕘 Изменить время доставки',
    },
    'telegram.subscription.select_new_time_slot': {
        'en': 'Choose the new delivery time:',
        'uz': 'Yangi yetkazish vaqtini tanlang:',
        'ru': 'Выберите новое время доставки:',
    },
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_BOT_PUBLISHED_ANSWERS_TRANSLATIONS)


# ============================================================================
# /my-subscriptions, the page's own words (spec 2026-10-26 §4, §12; UX brief "copy_examples").
# The template hands every `cabinet.subs.*` row below to static/js/pages/my-subscriptions.js through
# its page-data island (island key = the key without the `cabinet.subs.` prefix); the JS renders
# them around the backend's published labels and decides nothing. `{name}` placeholders are filled
# by the JS with published labels only. `frequency.*` are the frequency names (my_account.html; the
# schedule editor). Page-unique namespace (the step-2 seed-collision lesson). Positive tone; never
# "call us"; no discount or savings language. uz/ru need a native read before prod.
# ============================================================================
MY_SUBSCRIPTIONS_PAGE_TRANSLATIONS = {
    'cabinet.subs.title': {'en': 'My subscriptions', 'uz': 'Obunalarim', 'ru': 'Мои подписки'},
    'cabinet.subs.loading': {
        'en': 'Loading your subscriptions…', 'uz': 'Obunalaringiz yuklanmoqda…', 'ru': 'Загружаем ваши подписки…',
    },
    'cabinet.subs.load_failed': {
        'en': "We couldn't load your subscriptions just now. Please try again.",
        'uz': "Obunalaringizni hozir yuklab bo‘lmadi. Qayta urinib ko‘ring.",
        'ru': 'Сейчас не удалось загрузить подписки. Попробуйте ещё раз.',
    },
    'cabinet.subs.retry': {'en': 'Try again', 'uz': 'Qayta urinish', 'ru': 'Попробовать снова'},
    # The strip of subscription cards.
    'cabinet.subs.strip.label': {'en': 'Your subscriptions', 'uz': 'Sizning obunalaringiz', 'ru': 'Ваши подписки'},
    'cabinet.subs.strip.next': {'en': 'Next: {date}', 'uz': 'Keyingisi: {date}', 'ru': 'Следующая: {date}'},
    'cabinet.subs.strip.cancelled_on': {
        'en': 'Cancelled {date}', 'uz': 'Bekor qilingan: {date}', 'ru': 'Отменена {date}',
    },
    'cabinet.subs.strip.show_cancelled': {
        'en': 'Show cancelled ({count})',
        'uz': "Bekor qilinganlarni ko‘rsatish ({count})",
        'ru': 'Показать отменённые ({count})',
    },
    'cabinet.subs.strip.hide_cancelled': {
        'en': 'Hide cancelled', 'uz': 'Bekor qilinganlarni yashirish', 'ru': 'Скрыть отменённые',
    },
    'cabinet.subs.strip.new': {'en': 'New subscription', 'uz': 'Yangi obuna', 'ru': 'Новая подписка'},
    # A subscription's own state, beside its name (never "Active": the next date says it).
    'cabinet.subs.chip.paused': {'en': 'Paused', 'uz': "To‘xtatilgan", 'ru': 'Приостановлена'},
    'cabinet.subs.chip.cancelled': {'en': 'Cancelled', 'uz': 'Bekor qilingan', 'ru': 'Отменена'},
    'cabinet.subs.chip.on_the_way': {'en': 'On the way', 'uz': "Yo‘lda", 'ru': 'В пути'},
    # Phone-only jump links and the section headings.
    'cabinet.subs.jump.label': {'en': 'On this page', 'uz': 'Ushbu sahifada', 'ru': 'На этой странице'},
    'cabinet.subs.jump.orders': {'en': 'Orders', 'uz': 'Buyurtmalar', 'ru': 'Заказы'},
    'cabinet.subs.section.items': {'en': 'Items', 'uz': 'Mahsulotlar', 'ru': 'Товары'},
    'cabinet.subs.section.schedule': {'en': 'Schedule', 'uz': 'Jadval', 'ru': 'Расписание'},
    'cabinet.subs.section.payment': {'en': 'Payment', 'uz': "To‘lov", 'ru': 'Оплата'},
    'cabinet.subs.section.orders': {
        'en': 'Orders from this subscription', 'uz': 'Ushbu obuna buyurtmalari', 'ru': 'Заказы по этой подписке',
    },
    'cabinet.subs.change': {'en': 'Change', 'uz': "O‘zgartirish", 'ru': 'Изменить'},
    'cabinet.subs.change_label.items': {
        'en': 'Change items', 'uz': "Mahsulotlarni o‘zgartirish", 'ru': 'Изменить товары',
    },
    'cabinet.subs.change_label.schedule': {
        'en': 'Change schedule', 'uz': "Jadvalni o‘zgartirish", 'ru': 'Изменить расписание',
    },
    'cabinet.subs.change_label.payment': {
        'en': 'Change payment method', 'uz': "To‘lov usulini o‘zgartirish", 'ru': 'Изменить способ оплаты',
    },
    # The next-delivery card.
    'cabinet.subs.hero.label': {'en': 'Next delivery', 'uz': 'Keyingi yetkazib berish', 'ru': 'Следующая доставка'},
    'cabinet.subs.hero.window_days': {'en': '{window}, {days}', 'uz': '{window}, {days}', 'ru': '{window}, {days}'},
    'cabinet.subs.hero.order': {'en': 'Order {number}', 'uz': 'Buyurtma {number}', 'ru': 'Заказ {number}'},
    'cabinet.subs.hero.will_place': {
        'en': "We'll place this order on {date}.",
        'uz': "Buyurtmani o‘zimiz rasmiylashtiramiz: {date}.",
        'ru': 'Заказ оформим сами: {date}.',
    },
    'cabinet.subs.hero.paused_since': {
        'en': 'Paused since {date}', 'uz': "{date}dan beri to‘xtatilgan", 'ru': 'Приостановлена с {date}',
    },
    'cabinet.subs.hero.paused': {'en': 'Paused', 'uz': "To‘xtatilgan", 'ru': 'Приостановлена'},
    'cabinet.subs.hero.paused_note': {
        'en': 'No new orders until you resume. Your items and schedule are saved.',
        'uz': "Davom ettirmaguningizcha yangi buyurtmalar berilmaydi. Mahsulotlaringiz va jadvalingiz saqlangan.",
        'ru': 'Новых заказов не будет, пока вы не возобновите подписку. Товары и расписание сохранены.',
    },
    'cabinet.subs.hero.cancelled_on': {
        'en': 'Cancelled on {date}', 'uz': '{date} kuni bekor qilingan', 'ru': 'Отменена {date}',
    },
    'cabinet.subs.hero.cancelled': {'en': 'Cancelled', 'uz': 'Bekor qilingan', 'ru': 'Отменена'},
    'cabinet.subs.hero.cancelled_note': {
        'en': 'Your past orders are below.', 'uz': "O‘tgan buyurtmalaringiz quyida.", 'ru': 'Прошлые заказы — ниже.',
    },
    'cabinet.subs.hero.date_window': {'en': '{date}, {window}', 'uz': '{date}, {window}', 'ru': '{date}, {window}'},
    'cabinet.subs.hero.on_the_way_note': {
        'en': 'Your driver has this order and is on the way.',
        'uz': "Haydovchi bu buyurtmani olgan va yo‘lda.",
        'ru': 'Курьер уже забрал этот заказ и везёт его.',
    },
    'cabinet.subs.hero.none_available': {
        'en': "None of these products are available any more, so we can't place your next order. "
              "Change your items to keep your deliveries coming.",
        'uz': "Bu mahsulotlarning hech biri endi mavjud emas, shuning uchun keyingi buyurtmani bera olmaymiz. Yetkazib berish davom etishi uchun mahsulotlarni o‘zgartiring.",
        'ru': 'Ни одного из этих товаров больше нет в продаже, поэтому мы не можем оформить следующий заказ. '
              'Измените товары, чтобы доставки продолжились.',
    },
    'cabinet.subs.hero.not_included': {
        'en': 'Not included: {products} (no longer available).',
        'uz': 'Kiritilmaydi: {products} (endi mavjud emas).',
        'ru': 'Не войдёт в заказ: {products} (больше нет в продаже).',
    },
    'cabinet.subs.hero.no_date': {
        'en': "Your next delivery date will show here once it's set.",
        'uz': "Keyingi yetkazib berish sanasi belgilangach, shu yerda ko‘rinadi.",
        'ru': 'Дата следующей доставки появится здесь, как только её назначат.',
    },
    # The waterline: the next deliveries as bottles on a line.
    'cabinet.subs.wl.label': {'en': 'Next deliveries', 'uz': 'Keyingi yetkazishlar', 'ru': 'Ближайшие доставки'},
    'cabinet.subs.wl.item': {'en': '{date}, {state}', 'uz': '{date}, {state}', 'ru': '{date}, {state}'},
    'cabinet.subs.wl.state.placed': {'en': 'order placed', 'uz': 'buyurtma berilgan', 'ru': 'заказ оформлен'},
    'cabinet.subs.wl.state.planned': {'en': 'planned', 'uz': 'rejalashtirilgan', 'ru': 'запланирована'},
    'cabinet.subs.wl.state.skipped': {'en': 'skipped', 'uz': "o‘tkazib yuborilgan", 'ru': 'пропущена'},
    'cabinet.subs.wl.state.on_the_way': {'en': 'on the way', 'uz': "yo‘lda", 'ru': 'в пути'},
    'cabinet.subs.wl.legend.placed': {'en': 'Order placed', 'uz': 'Buyurtma berilgan', 'ru': 'Заказ оформлен'},
    'cabinet.subs.wl.legend.planned': {'en': 'Planned', 'uz': 'Rejalashtirilgan', 'ru': 'Запланирована'},
    'cabinet.subs.wl.legend.skipped': {'en': 'Skipped', 'uz': "O‘tkazib yuborilgan", 'ru': 'Пропущена'},
    'cabinet.subs.wl.legend.on_the_way': {'en': 'On the way', 'uz': "Yo‘lda", 'ru': 'В пути'},
    'cabinet.subs.wl.if_resume': {
        'en': 'If you resume today: {date}', 'uz': 'Bugun davom ettirsangiz: {date}', 'ru': 'Если возобновить сегодня: {date}',
    },
    # Items.
    'cabinet.subs.items.qty_price': {'en': '{quantity} × {price}', 'uz': '{quantity} × {price}', 'ru': '{quantity} × {price}'},
    'cabinet.subs.items.per_delivery': {'en': 'Per delivery', 'uz': 'Har bir yetkazishda', 'ru': 'За одну доставку'},
    'cabinet.subs.items.per_month': {'en': 'About a month', 'uz': 'Oyiga taxminan', 'ru': 'Примерно в месяц'},
    'cabinet.subs.items.benefit': {
        'en': "{free}, and every order earns AquaCoins at your tier's rate.",
        'uz': "{free}, har bir buyurtma uchun esa darajangiz stavkasi bo‘yicha AquaCoins olasiz.",
        'ru': '{free}, а за каждый заказ начисляются AquaCoins по ставке вашего уровня.',
    },
    # Printed only while the public offer says delivery is free (my_subscriptions island `delivery_free`).
    'cabinet.subs.items.benefit_free': {
        'en': 'Delivery is free', 'uz': 'Yetkazib berish bepul', 'ru': 'Доставка бесплатная',
    },
    'cabinet.subs.items.unavailable': {
        'en': "No longer available. We'll deliver the rest of your order without it.",
        'uz': 'Endi mavjud emas. Buyurtmaning qolgan qismini usiz yetkazamiz.',
        'ru': 'Больше нет в продаже. Остальное привезём без этого товара.',
    },
    'cabinet.subs.items.unavailable_none': {
        'en': 'No longer available.', 'uz': 'Endi mavjud emas.', 'ru': 'Больше нет в продаже.',
    },
    'cabinet.subs.items.not_included': {'en': 'Not included', 'uz': 'Kiritilmaydi', 'ru': 'Не входит'},
    'cabinet.subs.items.unknown_product': {
        'en': 'A product we no longer sell', 'uz': 'Endi sotilmaydigan mahsulot', 'ru': 'Товар, который больше не продаётся',
    },
    # Payment: the one-line consequence of each method.
    'cabinet.subs.payment.note.click': {
        'en': "Pay online for each order. We'll remind you before the deadline.",
        'uz': "Har bir buyurtmani onlayn to‘laysiz. Muddatdan oldin eslatamiz.",
        'ru': 'Каждый заказ оплачивается онлайн. Мы напомним до срока оплаты.',
    },
    'cabinet.subs.payment.note.cash': {
        'en': 'Pay the driver at the door.',
        'uz': "To‘lovni eshik oldida haydovchiga qilasiz.",
        'ru': 'Оплата курьеру при получении.',
    },
    'cabinet.subs.payment.note.business_account': {
        'en': 'Your company pays by bank transfer under its contract.',
        'uz': "Kompaniyangiz shartnoma bo‘yicha bank o‘tkazmasi orqali to‘laydi.",
        'ru': 'Ваша компания оплачивает банковским переводом по договору.',
    },
    # Orders from this subscription.
    'cabinet.subs.orders.pay': {'en': 'Pay', 'uz': "To‘lash", 'ru': 'Оплатить'},
    'cabinet.subs.orders.pay_label': {
        'en': 'Pay for order {number}', 'uz': "{number} buyurtmani to‘lash", 'ru': 'Оплатить заказ {number}',
    },
    'cabinet.subs.orders.more': {
        'en': 'Show more orders', 'uz': "Yana buyurtmalarni ko‘rsatish", 'ru': 'Показать ещё заказы',
    },
    'cabinet.subs.orders.showing': {
        'en': 'Showing {shown} of {total} orders',
        'uz': "{total} ta buyurtmadan {shown} tasi ko‘rsatilmoqda",
        'ru': 'Показано {shown} из {total}',
    },
    'cabinet.subs.orders.empty_planned': {
        'en': 'Your first order will show up here once we place it on {date}.',
        'uz': "Birinchi buyurtmangiz biz uni rasmiylashtirganimizdan keyin shu yerda ko‘rinadi: {date}.",
        'ru': 'Первый заказ появится здесь, когда мы его оформим: {date}.',
    },
    'cabinet.subs.orders.empty': {
        'en': 'Your orders will show up here.', 'uz': "Buyurtmalaringiz shu yerda ko‘rinadi.", 'ru': 'Здесь появятся ваши заказы.',
    },
    'cabinet.subs.orders.load_failed': {
        'en': "We couldn't load your orders just now.",
        'uz': "Buyurtmalarni hozir yuklab bo‘lmadi.",
        'ru': 'Сейчас не удалось загрузить заказы.',
    },
    # The footer zone.
    'cabinet.subs.footer.help': {'en': 'Questions? {link}.', 'uz': 'Savollar bormi? {link}.', 'ru': 'Есть вопросы? {link}.'},
    'cabinet.subs.footer.help_link': {
        'en': 'Message us in the Telegram bot', 'uz': 'Telegram botimizga yozing', 'ru': 'Напишите нам в Telegram-боте',
    },
    # No subscriptions yet.
    'cabinet.subs.empty.title': {
        'en': 'Water that arrives on its own', 'uz': "O‘zi yetib keladigan suv", 'ru': 'Вода, которая приезжает сама',
    },
    # No delivery-fee claim here: the empty state shows whatever the fee is (the items' benefit line is gated on it).
    'cabinet.subs.empty.body': {
        'en': "Pick your bottles and a day, and we'll place the order for you every time, so you never forget "
              "and never run out.",
        'uz': "Butilkalar va kunni tanlang, har safar buyurtmani biz o‘zimiz beramiz: unutmaysiz va suvsiz "
              "qolmaysiz.",
        'ru': 'Выберите бутыли и день, и мы будем каждый раз оформлять заказ за вас: вы не забудете и не '
              'останетесь без воды.',
    },
    'cabinet.subs.empty.cta': {'en': 'Set up a subscription', 'uz': "Obunani rasmiylashtirish", 'ru': 'Оформить подписку'},
    # The frequency names (my_account.html; the schedule editor).
    'cabinet.subs.frequency.daily': {'en': 'Daily', 'uz': 'Har kuni', 'ru': 'Ежедневно'},
    'cabinet.subs.frequency.weekly': {'en': 'Weekly', 'uz': 'Har hafta', 'ru': 'Еженедельно'},
    'cabinet.subs.frequency.biweekly': {'en': 'Every 2 weeks', 'uz': 'Ikki haftada bir', 'ru': 'Раз в 2 недели'},
    'cabinet.subs.frequency.monthly': {'en': 'Monthly', 'uz': 'Har oy', 'ru': 'Ежемесячно'},
}
BACKEND_TRANSLATIONS.update(MY_SUBSCRIPTIONS_PAGE_TRANSLATIONS)


# ============================================================================
# /my-subscriptions, the write side (docs/superpowers/plans/2026-10-26-web-subscription-management.md Task 4b;
# UX brief interaction rules and copy). Pay, the inline Skip and Pause confirms, Resume, the Cancel modal, the
# read-then-edit sections (Items with the product picker, Schedule with its live preview, Payment), the save
# bar and every status line. Page-unique `cabinet.subs.*` keys, handed to the script by the page-data island.
# Dates in these templates are the backend's nominative labels, so ru/uz put them after a colon or a dash.
# Positive tone; help is the Telegram bot; no savings wording. uz/ru need a native read before prod.
# ============================================================================
MY_SUBSCRIPTIONS_WRITE_TRANSLATIONS = {
    # Buttons while their request is in flight.
    'cabinet.subs.busy.paying': {'en': 'Opening payment…', 'uz': "To‘lov ochilmoqda…", 'ru': 'Открываем оплату…'},
    'cabinet.subs.busy.skipping': {'en': 'Skipping…', 'uz': "O‘tkazib yuborilmoqda…", 'ru': 'Пропускаем…'},
    'cabinet.subs.busy.pausing': {'en': 'Pausing…', 'uz': "To‘xtatilmoqda…", 'ru': 'Приостанавливаем…'},
    'cabinet.subs.busy.resuming': {'en': 'Resuming…', 'uz': 'Davom ettirilmoqda…', 'ru': 'Возобновляем…'},
    'cabinet.subs.busy.cancelling': {'en': 'Cancelling…', 'uz': 'Bekor qilinmoqda…', 'ru': 'Отменяем…'},
    'cabinet.subs.busy.saving': {'en': 'Saving…', 'uz': 'Saqlanmoqda…', 'ru': 'Сохраняем…'},
    'cabinet.subs.busy.loading': {'en': 'Loading…', 'uz': 'Yuklanmoqda…', 'ru': 'Загружаем…'},
    # Errors, next to the control that failed; they stay until the next try.
    'cabinet.subs.error.action': {
        'en': "We couldn't do that just now. Please try again.",
        'uz': "Buni hozir bajarib bo‘lmadi. Qayta urinib ko‘ring.",
        'ru': 'Сейчас не получилось. Попробуйте ещё раз.',
    },
    'cabinet.subs.error.pay': {
        'en': "We couldn't open the payment just now. Please try again.",
        'uz': "To‘lovni hozir ochib bo‘lmadi. Qayta urinib ko‘ring.",
        'ru': 'Сейчас не удалось открыть оплату. Попробуйте ещё раз.',
    },
    'cabinet.subs.error.save': {
        'en': "We couldn't save just now. Your changes are still here, so try again.",
        'uz': "Hozir saqlab bo‘lmadi. O‘zgarishlaringiz shu yerda, qayta urinib ko‘ring.",
        'ru': 'Сейчас не удалось сохранить. Ваши изменения на месте, попробуйте ещё раз.',
    },
    'cabinet.subs.error.preview': {
        'en': "We couldn't check these changes just now. Please try again.",
        'uz': "Bu o‘zgarishlarni hozir tekshirib bo‘lmadi. Qayta urinib ko‘ring.",
        'ru': 'Сейчас не удалось проверить изменения. Попробуйте ещё раз.',
    },
    # Skip: the inline two-step in the next-delivery card.
    'cabinet.subs.skip.reasons': {
        'en': 'Want to tell us why? (optional)',
        'uz': 'Sababini aytasizmi? (ixtiyoriy)',
        'ru': 'Расскажете почему? (необязательно)',
    },
    'cabinet.subs.skip.reason_text': {
        'en': 'In a few words (optional)', 'uz': "Bir necha so‘z bilan (ixtiyoriy)", 'ru': 'Пару слов (необязательно)',
    },
    'cabinet.subs.skip.done': {
        'en': 'Skipped. Your next delivery is {date}.',
        'uz': "O‘tkazib yuborildi. Keyingi yetkazish: {date}.",
        'ru': 'Пропущено. Следующая доставка: {date}.',
    },
    'cabinet.subs.skip.done_plain': {'en': 'Skipped.', 'uz': "O‘tkazib yuborildi.", 'ru': 'Пропущено.'},
    # Pause (inline two-step only when it cancels an order) and Resume (never asks).
    'cabinet.subs.pause.done': {
        'en': "Paused. Tap Resume whenever you're ready.",
        'uz': "To‘xtatildi. Tayyor bo‘lganingizda davom ettiring.",
        'ru': 'Приостановлено. Возобновите, когда будете готовы.',
    },
    'cabinet.subs.resume.done': {
        'en': 'Welcome back. Your next delivery is {date}.',
        'uz': 'Xush kelibsiz! Keyingi yetkazish: {date}.',
        'ru': 'С возвращением! Следующая доставка: {date}.',
    },
    'cabinet.subs.resume.done_plain': {
        'en': 'Welcome back. Your deliveries are on again.',
        'uz': 'Xush kelibsiz! Yetkazish qayta yoqildi.',
        'ru': 'С возвращением! Доставки снова включены.',
    },
    # The one Cancel modal: consequences, the two alternatives, an optional reason.
    'cabinet.subs.cancel.title': {
        'en': 'Cancel “{name}”?', 'uz': '«{name}» bekor qilinsinmi?', 'ru': 'Отменить подписку «{name}»?',
    },
    'cabinet.subs.cancel.alternatives': {
        'en': 'Running low on space or still have water?',
        'uz': 'Joy kammi yoki suv hali bormi?',
        'ru': 'Мало места или вода ещё осталась?',
    },
    'cabinet.subs.cancel.pause_instead': {'en': 'Pause instead', 'uz': "To‘xtatib turish", 'ru': 'Лучше приостановить'},
    'cabinet.subs.cancel.less_often': {'en': 'Deliver less often', 'uz': 'Kamroq yetkazing', 'ru': 'Доставлять реже'},
    'cabinet.subs.cancel.reason': {
        'en': 'Anything we could do better? (optional)',
        'uz': 'Nimani yaxshilashimiz mumkin? (ixtiyoriy)',
        'ru': 'Что нам стоит улучшить? (необязательно)',
    },
    'cabinet.subs.cancel.close': {'en': 'Close', 'uz': 'Yopish', 'ru': 'Закрыть'},
    'cabinet.subs.cancel.done': {'en': 'Subscription cancelled.', 'uz': 'Obuna bekor qilindi.', 'ru': 'Подписка отменена.'},
    # The read-then-edit sections and their save bar.
    'cabinet.subs.edit.unsaved': {'en': 'Unsaved changes', 'uz': "Saqlanmagan o‘zgarishlar", 'ru': 'Несохранённые изменения'},
    'cabinet.subs.edit.discard': {'en': 'Discard', 'uz': 'Qaytarish', 'ru': 'Отменить изменения'},
    'cabinet.subs.edit.save': {'en': 'Save changes', 'uz': 'Saqlash', 'ru': 'Сохранить'},
    'cabinet.subs.edit.checking': {
        'en': 'Checking your changes…', 'uz': "O‘zgarishlar tekshirilmoqda…", 'ru': 'Проверяем изменения…',
    },
    'cabinet.subs.edit.new_total': {
        'en': 'New total {amount} per delivery',
        'uz': 'Har bir yetkazish uchun yangi summa: {amount}',
        'ru': 'Новая сумма за доставку: {amount}',
    },
    'cabinet.subs.edit.dirty_guard': {
        'en': 'Save or discard these changes first.',
        'uz': "Avval bu o‘zgarishlarni saqlang yoki qaytaring.",
        'ru': 'Сначала сохраните или отмените эти изменения.',
    },
    'cabinet.subs.edit.saved': {'en': 'Saved.', 'uz': 'Saqlandi.', 'ru': 'Сохранено.'},
    'cabinet.subs.edit.saved_schedule': {
        'en': 'Saved. Your next delivery is {date}.',
        'uz': 'Saqlandi. Keyingi yetkazish: {date}.',
        'ru': 'Сохранено. Следующая доставка: {date}.',
    },
    'cabinet.subs.edit.saved_items': {
        'en': 'Saved. Each delivery is now {amount}.',
        'uz': 'Saqlandi. Endi har bir yetkazish: {amount}.',
        'ru': 'Сохранено. Теперь одна доставка: {amount}.',
    },
    'cabinet.subs.edit.saved_payment': {
        'en': "Saved. You'll pay by {method}.",
        'uz': "Saqlandi. To‘lov usuli: {method}.",
        'ru': 'Сохранено. Способ оплаты: {method}.',
    },
    # Items in edit mode and the product picker.
    'cabinet.subs.items.edit_note': {
        'en': 'Changes start with your next new order.',
        'uz': "O‘zgarishlar keyingi yangi buyurtmadan boshlanadi.",
        'ru': 'Изменения начнут действовать со следующего нового заказа.',
    },
    'cabinet.subs.items.fewer': {'en': 'Fewer: {name}', 'uz': 'Kamaytirish: {name}', 'ru': 'Меньше: {name}'},
    'cabinet.subs.items.more': {'en': 'More: {name}', 'uz': "Ko‘paytirish: {name}", 'ru': 'Больше: {name}'},
    'cabinet.subs.items.quantity': {'en': 'Quantity: {name}', 'uz': 'Miqdori: {name}', 'ru': 'Количество: {name}'},
    'cabinet.subs.items.remove': {'en': 'Remove: {name}', 'uz': 'Olib tashlash: {name}', 'ru': 'Убрать: {name}'},
    'cabinet.subs.items.last_item': {
        'en': 'A subscription needs at least one product. Need a break instead? Pause.',
        'uz': "Obunada kamida bitta mahsulot bo‘lishi kerak. Tanaffus kerakmi? To‘xtatib qo‘ying.",
        'ru': 'В подписке должен быть хотя бы один товар. Нужен перерыв? Приостановите её.',
    },
    'cabinet.subs.items.add': {'en': 'Add a product', 'uz': "Mahsulot qo‘shish", 'ru': 'Добавить товар'},
    'cabinet.subs.picker.title': {'en': 'Add to your subscription', 'uz': "Obunangizga qo‘shish", 'ru': 'Добавить в подписку'},
    'cabinet.subs.picker.add': {
        'en': 'Add {quantity} × {name}', 'uz': "Qo‘shish: {quantity} × {name}", 'ru': 'Добавить: {quantity} × {name}',
    },
    'cabinet.subs.picker.empty': {
        'en': 'Every product is already in your subscription.',
        'uz': 'Barcha mahsulotlar obunangizda bor.',
        'ru': 'Все товары уже есть в подписке.',
    },
    'cabinet.subs.picker.failed': {
        'en': "We couldn't load the products just now.",
        'uz': "Mahsulotlarni hozir yuklab bo‘lmadi.",
        'ru': 'Сейчас не удалось загрузить товары.',
    },
    # Schedule in edit mode.
    'cabinet.subs.schedule.how_often': {'en': 'How often', 'uz': 'Qanchalik tez-tez', 'ru': 'Как часто'},
    'cabinet.subs.schedule.which_day': {'en': 'Which day', 'uz': 'Qaysi kuni', 'ru': 'В какой день'},
    'cabinet.subs.schedule.day_of_month': {'en': 'Day of the month', 'uz': 'Oyning kuni', 'ru': 'День месяца'},
    'cabinet.subs.schedule.choose_day': {'en': 'Choose a day', 'uz': 'Kunni tanlang', 'ru': 'Выберите день'},
    'cabinet.subs.schedule.short_months': {
        'en': "On the 29th to the 31st, in shorter months we'll deliver on the last day of the month.",
        'uz': '29–31-kunlar: qisqa oylarda oyning oxirgi kunida yetkazamiz.',
        'ru': '29–31 числа: в коротких месяцах доставим в последний день месяца.',
    },
    'cabinet.subs.schedule.time': {'en': 'Delivery time', 'uz': 'Yetkazish vaqti', 'ru': 'Время доставки'},
    'cabinet.subs.schedule.hint.daily': {'en': 'about 30 a month', 'uz': 'oyiga 30 martacha', 'ru': 'около 30 в месяц'},
    'cabinet.subs.schedule.hint.weekly': {'en': 'about 4 a month', 'uz': 'oyiga 4 martacha', 'ru': 'около 4 в месяц'},
    'cabinet.subs.schedule.hint.biweekly': {'en': 'about 2 a month', 'uz': 'oyiga 2 martacha', 'ru': 'около 2 в месяц'},
    'cabinet.subs.schedule.hint.monthly': {'en': 'once a month', 'uz': 'oyiga bir marta', 'ru': 'раз в месяц'},
    'cabinet.subs.schedule.slot_missing': {
        'en': "Your usual time isn't available on {day}. Choose another time or Any time.",
        'uz': "Odatdagi vaqtingiz bu kunda yo‘q: {day}. Boshqa vaqtni yoki «Istalgan vaqtda»ni tanlang.",  # NATIVE-READ
        'ru': 'Ваше обычное время недоступно в этот день: {day}. Выберите другое время или «В любое время».',  # NATIVE-READ
    },
    'cabinet.subs.schedule.slot_missing_plain': {
        'en': "Your usual time isn't available on this schedule. Choose another time or Any time.",
        'uz': "Odatdagi vaqtingiz bu jadvalda yo‘q. Boshqa vaqtni yoki «Istalgan vaqtda»ni tanlang.",  # NATIVE-READ
        'ru': 'Ваше обычное время недоступно в этом расписании. Выберите другое время или «В любое время».',  # NATIVE-READ
    },
    'cabinet.subs.schedule.slots_failed': {
        'en': "We couldn't load the delivery times just now.",
        'uz': "Yetkazish vaqtlarini hozir yuklab bo‘lmadi.",
        'ru': 'Сейчас не удалось загрузить время доставки.',
    },
    'cabinet.subs.slot.window': {'en': '{start}–{end}', 'uz': '{start}–{end}', 'ru': '{start}–{end}'},
    # Payment in edit mode.
    'cabinet.subs.payment.legend': {'en': 'How you pay', 'uz': "To‘lov usuli", 'ru': 'Способ оплаты'},
    'cabinet.subs.payment.methods_failed': {
        'en': "We couldn't load the payment methods just now.",
        'uz': "To‘lov usullarini hozir yuklab bo‘lmadi.",
        'ru': 'Сейчас не удалось загрузить способы оплаты.',
    },
}
BACKEND_TRANSLATIONS.update(MY_SUBSCRIPTIONS_WRITE_TRANSLATIONS)


# ============================================================================
# The one Pay rule's words (spec 2026-10-27 §4.2): `customer_actions.pay` on every customer order payload
# (business_app/services/customer_order_actions.py), the sentence a refused Pay answers with, and the
# subscription page's payment note when Pay has no deadline (the driver has the order). Backend-rendered
# `api.*` keys. The uz/ru of `pay.label` are `cabinet.subs.hero.pay`'s; every other uz/ru needs a native read.
# ============================================================================
CUSTOMER_PAY_ACTION_TRANSLATIONS = {
    'api.orders.actions.pay.label': {'en': 'Pay {amount}', 'uz': "{amount} to'lash", 'ru': 'Оплатить {amount}'},
    # {deadline} is when the Click link closes and the unpaid order is cancelled, never a grace period to pay after
    # the water arrives: the line names it as the payment link's expiry, not as a time to pay by.
    'api.orders.actions.pay.deadline': {
        'en': 'The payment link is valid until {deadline}.',
        'uz': "To'lov havolasining amal qilish muddati: {deadline}.",  # NATIVE-READ
        'ru': 'Срок действия ссылки на оплату: {deadline}.',  # NATIVE-READ
    },
    'api.orders.actions.pay.refusal.not_online': {
        'en': 'This order is paid at the door or by bank transfer, so there is nothing to pay online.',
        'uz': "Bu buyurtma eshik oldida yoki bank o'tkazmasi orqali to'lanadi, onlayn to'lash shart emas.",  # NATIVE-READ
        'ru': 'Этот заказ оплачивается при получении или банковским переводом, онлайн оплачивать ничего не нужно.',  # NATIVE-READ
    },
    'api.orders.actions.pay.refusal.partly_paid': {
        'en': 'Part of this order is already paid. The driver will collect the rest at the door.',
        'uz': "Bu buyurtmaning bir qismi allaqachon to'langan. Qolganini haydovchi eshik oldida oladi.",  # NATIVE-READ
        'ru': 'Часть заказа уже оплачена. Остаток курьер примет при получении.',  # NATIVE-READ
    },
    'api.orders.actions.pay.refusal.deadline_passed': {
        'en': 'The time to pay for this order online has ended.',
        'uz': "Bu buyurtmani onlayn to'lash muddati tugadi.",  # NATIVE-READ
        'ru': 'Срок онлайн-оплаты этого заказа истёк.',  # NATIVE-READ
    },
    # A sales agent's order held for a manager's approval (owner-decisions batch O7): Pay returns once approved.
    'api.orders.actions.pay.refusal.awaiting_approval': {
        'en': 'Our team is confirming this order. You can pay for it as soon as it is confirmed.',
        'uz': "Jamoamiz bu buyurtmani tasdiqlamoqda. Tasdiqlanishi bilan uni to'lashingiz mumkin.",  # NATIVE-READ
        'ru': 'Наша команда подтверждает этот заказ. Оплатить его можно сразу после подтверждения.',  # NATIVE-READ
    },
    'api.subscriptions.page.payment_note.pay_online': {
        'en': "Pay online whenever you're ready.",
        'uz': "Tayyor bo'lganingizda onlayn to'lang.",  # NATIVE-READ
        'ru': 'Оплатите онлайн, когда будет удобно.',  # NATIVE-READ
    },
    'api.subscriptions.page.payment_note.payment_failed_retry': {
        'en': "That payment didn't go through. You can try again.",
        'uz': "To'lov amalga oshmadi. Qayta urinib ko'rishingiz mumkin.",  # NATIVE-READ
        'ru': 'Оплата не прошла. Можно попробовать снова.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(CUSTOMER_PAY_ACTION_TRANSLATIONS)


# ============================================================================
# The one answer to a stale customer write (spec 2026-10-27 §16 M2): the screen showed an amount, a date or a state
# that has moved since (`StateChangedError`, `api_responses.state_changed_response`). Backend-rendered `api.*` key.
# All three languages are those of the retired `api.subscriptions.action.skip.stale`, already native-read.
# ============================================================================
STATE_CHANGED_TRANSLATIONS = {
    'api.common.state_changed': {
        'en': 'This changed. Refresh to see the latest.',
        'uz': "Bu o‘zgardi. Eng so‘nggi holatni ko‘rish uchun yangilang.",
        'ru': 'Это изменилось. Обновите, чтобы увидеть актуальное.',
    },
}
BACKEND_TRANSLATIONS.update(STATE_CHANGED_TRANSLATIONS)


# ============================================================================
# The rail rule's refusals (spec 2026-10-27 §4.3, D4, D5; `payment_service._refuse_customer_rail_move`).
# Backend-rendered `api.*` keys.
# - rail_move_not_allowed: a customer write asked for a rail move other than a legacy online order onto Click
#   (RAIL_MOVE_NOT_ALLOWED).
# - marking_codes_pool_short: a legacy Payme order paid through Click when the marking-code pool cannot cover
#   it (MARKING_CODES_POOL_SHORT). It names no other way to pay: the customer cannot move the order to cash
#   (D5), and it is usually delivered already. `api.payments.marking_codes_unavailable` ("pay with cash on
#   delivery") was the retired `POST /payments/create`'s cash -> Click refusal.
#   OWNER-APPROVAL: draft wording (Task 2b fix round 1), awaiting the owner.
# ============================================================================
RAIL_MOVE_TRANSLATIONS = {
    'api.payments.error.rail_move_not_allowed': {
        'en': "The payment method of this order can't be changed.",
        'uz': "Bu buyurtmaning to'lov usulini o'zgartirib bo'lmaydi.",  # NATIVE-READ
        'ru': 'Способ оплаты этого заказа изменить нельзя.',  # NATIVE-READ
    },
    'api.payments.error.marking_codes_pool_short': {
        'en': "Online payment for {product} isn't available just now. Please try again a little later.",
        'uz': "{product} uchun onlayn to'lov hozircha mavjud emas. Birozdan so'ng qayta urinib ko'ring.",  # NATIVE-READ
        'ru': 'Онлайн-оплата для {product} сейчас недоступна. Пожалуйста, попробуйте чуть позже.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(RAIL_MOVE_TRANSLATIONS)


# ============================================================================
# The one Cancel rule's published words (spec 2026-10-27 §5.1-5.3; `customer_order_actions.cancel_action` /
# `confirm_action`, `OrderService.remove_order_as_customer`). Backend-rendered `api.*` keys, the same on the bot and
# the website. `{date}` / `{next}` are `display_labels.date_long`.
# - <via>.label / .confirm_text: the button and its inline confirm for a skip, a cancel or a decline.
# - skip.confirm_text_no_next: the skip's confirm when no next delivery is known.
# - skip.done / .done_no_next / decline.done: the write's answer.
# Copied rows (literal strings, never references; their sources are retired later): skip.label from
# `cabinet.subs.hero.skip`, cancel.label from `web.order_modal.cancel_yes`, cancel.confirm_text from
# `web.order_modal.cancel_question`, skip.done from `cabinet.subs.skip.done`, skip.done_no_next from
# `cabinet.subs.skip.done_plain`.
# ============================================================================
CUSTOMER_ORDER_REMOVAL_TRANSLATIONS = {
    'api.orders.actions.skip.label': {
        'en': 'Skip this delivery', 'uz': "Bu yetkazishni o'tkazib yuborish", 'ru': 'Пропустить эту доставку',
    },
    'api.orders.actions.cancel.label': {'en': 'Cancel order', 'uz': 'Buyurtmani bekor qilish', 'ru': 'Отменить заказ'},
    'api.orders.actions.decline.label': {
        'en': 'Decline order',
        'uz': 'Buyurtmani rad etish',  # NATIVE-READ
        'ru': 'Отклонить заказ',  # NATIVE-READ
    },
    'api.orders.actions.confirm.label': {
        'en': 'Confirm order',
        'uz': 'Buyurtmani tasdiqlash',  # NATIVE-READ
        'ru': 'Подтвердить заказ',  # NATIVE-READ
    },
    'api.orders.actions.skip.confirm_text': {
        'en': 'Your {date} delivery will be skipped. Next delivery: {next}.',
        'uz': "Bu yetkazish o'tkazib yuboriladi: {date}. Keyingi yetkazish: {next}.",  # NATIVE-READ
        'ru': 'Эта доставка будет пропущена: {date}. Следующая доставка: {next}.',  # NATIVE-READ
    },
    'api.orders.actions.skip.confirm_text_no_next': {
        'en': 'Your {date} delivery will be skipped.',
        'uz': "Bu yetkazish o'tkazib yuboriladi: {date}.",  # NATIVE-READ
        'ru': 'Эта доставка будет пропущена: {date}.',  # NATIVE-READ
    },
    'api.orders.actions.cancel.confirm_text': {
        'en': 'Cancel this order?', 'uz': 'Bu buyurtma bekor qilinsinmi?', 'ru': 'Отменить этот заказ?',
    },
    'api.orders.actions.decline.confirm_text': {
        'en': "Decline this order? We'll let your sales agent know.",
        'uz': 'Buyurtma rad etilsinmi? Savdo agentingizga xabar beramiz.',  # NATIVE-READ
        'ru': 'Отклонить этот заказ? Мы сообщим вашему торговому агенту.',  # NATIVE-READ
    },
    'api.orders.actions.skip.done': {
        'en': 'Skipped. Your next delivery is {date}.',
        'uz': "O'tkazib yuborildi. Keyingi yetkazish: {date}.",
        'ru': 'Пропущено. Следующая доставка: {date}.',
    },
    'api.orders.actions.skip.done_no_next': {'en': 'Skipped.', 'uz': "O'tkazib yuborildi.", 'ru': 'Пропущено.'},
    'api.orders.actions.decline.done': {
        'en': "Declined. We've let your sales agent know.",
        'uz': 'Rad etildi. Savdo agentingizga xabar berdik.',  # NATIVE-READ
        'ru': 'Отклонено. Мы сообщили вашему торговому агенту.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(CUSTOMER_ORDER_REMOVAL_TRANSLATIONS)


# ============================================================================
# The subscription page's finished sentences and button labels (spec 2026-10-27 §5.3, §8, §16 M3;
# `SubscriptionService._consequences`, `subscription_display.action_label` / `kept_line` / `skip_confirm` /
# `settle_lines` / `pay_note`). Backend-rendered `api.subscriptions.actions.*` keys: `allowed_actions.<action>` carries
# these words, and the website and the bot render them as they are. "Copied" rows are the step-3 `cabinet.subs.*`
# strings, repeated here as literals (their sources are retired later).
# - <action>.label: the button. skip.do: the Skip confirm's button ({date} = day and month).
# - skip.confirm_*: the Skip's confirm, by what the skip does (unpaid order cancelled, paid order kept, the driver's
#   order kept, plain). pause.confirm / cancel.confirm: the first line of a pause's and a cancel's confirm.
# - will_cancel / kept.*: the lines naming each order a pause or cancel cancels or keeps.
# - pay.delivered_note: the line under Pay for an order already delivered and still unpaid.
# ============================================================================
SUBSCRIPTION_PUBLISHED_SENTENCES_TRANSLATIONS = {
    'api.subscriptions.actions.skip.label': {
        'en': 'Skip this delivery', 'uz': "Bu yetkazishni o'tkazib yuborish", 'ru': 'Пропустить эту доставку',
    },
    'api.subscriptions.actions.pause.label': {'en': 'Pause', 'uz': "To'xtatib turish", 'ru': 'Приостановить'},
    'api.subscriptions.actions.resume.label': {
        'en': 'Resume deliveries', 'uz': 'Yetkazishni davom ettirish', 'ru': 'Возобновить доставки',
    },
    'api.subscriptions.actions.cancel.label': {
        'en': 'Cancel subscription', 'uz': 'Obunani bekor qilish', 'ru': 'Отменить подписку',
    },
    'api.subscriptions.actions.skip.confirm_unpaid': {
        'en': "Skip {date}? We'll cancel that order. Your next delivery will be {next}.",
        'uz': "Yetkazish o'tkazib yuborilsinmi: {date}? Bu buyurtmani bekor qilamiz. Keyingi yetkazish: {next}.",
        'ru': 'Пропустить доставку: {date}? Мы отменим этот заказ. Следующая доставка: {next}.',
    },
    'api.subscriptions.actions.skip.confirm_paid': {
        'en': "This order is paid, so it will still arrive on {kept}. We'll skip the one after it, on {date}.",
        'uz': "Bu buyurtma to'langan, u baribir yetkaziladi: {kept}. Undan keyingisini o'tkazib yuboramiz: {date}.",
        'ru': 'Этот заказ оплачен, он всё равно приедет: {kept}. Пропустим следующую доставку: {date}.',
    },
    # A Bank Transfer order: covered by the contract, never "paid" (owner, 2026-12-22).
    'api.subscriptions.actions.skip.confirm_on_contract': {
        'en': "This order is covered by your company's contract, so it will still arrive on {kept}. "
              "We'll skip the one after it, on {date}.",
        'uz': "Bu buyurtma kompaniyangiz shartnomasi bo'yicha rasmiylashtirilgan, u baribir yetkaziladi: {kept}. "
              "Undan keyingisini o'tkazib yuboramiz: {date}.",  # NATIVE-READ
        'ru': 'Этот заказ оформлен по договору вашей компании, он всё равно приедет: {kept}. '
              'Пропустим следующую доставку: {date}.',  # NATIVE-READ
    },
    'api.subscriptions.actions.skip.confirm_on_the_way': {
        'en': "Your driver already has your order for {kept}, so it will still arrive. "
              "We'll skip the one after it, on {date}.",
        'uz': "Haydovchi buyurtmangizni olib ketgan, u baribir yetkaziladi: {kept}. "
              "Undan keyingisini o'tkazib yuboramiz: {date}.",
        'ru': 'Курьер уже везёт ваш заказ, он приедет: {kept}. Пропустим следующую доставку: {date}.',
    },
    'api.subscriptions.actions.skip.confirm_plain': {
        'en': 'Skip {date}? Your next delivery will be {next}.',
        'uz': "Yetkazish o'tkazib yuborilsinmi: {date}? Keyingi yetkazish: {next}.",
        'ru': 'Пропустить доставку: {date}? Следующая доставка: {next}.',
    },
    'api.subscriptions.actions.skip.do': {
        'en': 'Skip {date}', 'uz': "O'tkazib yuborish: {date}", 'ru': 'Пропустить: {date}',
    },
    'api.subscriptions.actions.skip.keep': {
        'en': 'Keep this delivery', 'uz': 'Yetkazish qolsin', 'ru': 'Оставить доставку',
    },
    'api.subscriptions.actions.skip.keep_both': {
        'en': 'Keep both', 'uz': 'Ikkalasi ham qolsin', 'ru': 'Оставить обе',
    },
    'api.subscriptions.actions.pause.confirm': {
        'en': "Pause deliveries? We won't place new orders until you resume.",
        'uz': "Yetkazish to'xtatilsinmi? Davom ettirmaguningizcha yangi buyurtma bermaymiz.",  # NATIVE-READ
        'ru': 'Приостановить доставки? Новых заказов не будет, пока вы их не возобновите.',  # NATIVE-READ
    },
    'api.subscriptions.actions.pause.do': {
        'en': 'Pause subscription', 'uz': "Obunani to'xtatish", 'ru': 'Приостановить подписку',
    },
    'api.subscriptions.actions.pause.keep': {
        'en': 'Keep delivering', 'uz': 'Yetkazish davom etsin', 'ru': 'Продолжить доставки',
    },
    'api.subscriptions.actions.cancel.confirm': {
        'en': "We won't place any more automatic orders.",
        'uz': 'Boshqa avtomatik buyurtma bermaymiz.',
        'ru': 'Мы больше не будем оформлять автоматические заказы.',
    },
    'api.subscriptions.actions.cancel.coins': {
        'en': 'Your AquaCoins stay with you.',
        'uz': "AquaCoins'laringiz o'zingizda qoladi.",
        'ru': 'Ваши AquaCoins останутся с вами.',
    },
    'api.subscriptions.actions.cancel.keep': {
        'en': 'Keep subscription', 'uz': 'Obuna qolsin', 'ru': 'Оставить подписку',
    },
    'api.subscriptions.actions.will_cancel': {
        'en': "We'll cancel your order for {date}.",
        'uz': 'Buyurtmangiz bekor qilinadi: {date}.',
        'ru': 'Заказ будет отменён: {date}.',
    },
    'api.subscriptions.actions.kept.paid': {
        'en': 'Your paid order for {date} will still be delivered.',
        'uz': "To'langan buyurtmangiz baribir yetkaziladi: {date}.",
        'ru': 'Оплаченный заказ всё равно будет доставлен: {date}.',
    },
    'api.subscriptions.actions.kept.on_contract': {
        'en': 'Your order for {date} will still be delivered.',
        'uz': "Buyurtmangiz baribir yetkaziladi: {date}.",
        'ru': 'Ваш заказ всё равно будет доставлен: {date}.',
    },
    'api.subscriptions.actions.kept.with_driver': {
        'en': 'Your order for {date} is on the way.',
        'uz': "Buyurtmangiz yo'lda: {date}.",
        'ru': 'Ваш заказ уже в пути: {date}.',
    },
    'api.subscriptions.actions.kept.awaiting_new_date': {
        'en': "Your order {number} stays: we'll deliver it on its new date.",
        'uz': "{number} buyurtmangiz saqlanadi: uni yangi sanada yetkazib beramiz.",
        'ru': 'Заказ {number} остаётся в силе: мы доставим его в новую дату.',
    },
    'api.subscriptions.actions.kept.other': {
        'en': 'Your order {number} stays as it is.',
        'uz': "{number} buyurtmangiz o'zgarishsiz qoladi.",
        'ru': 'Заказ {number} остаётся без изменений.',
    },
    'api.subscriptions.actions.pay.delivered_note': {
        'en': 'For your order delivered on {date}.',
        'uz': 'Yetkazilgan buyurtma uchun: {date}.',  # NATIVE-READ
        'ru': 'За доставленный заказ: {date}.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_PUBLISHED_SENTENCES_TRANSLATIONS)


# Step 4 Task 6a (spec 2026-10-27 §6.4, §17 Q7): a delivery day is a weekday an active slot is offered on. A weekly or
# biweekly day that is not one is refused on create, the schedule save and the preview, in these words.
SUBSCRIPTION_DELIVERY_DAY_TRANSLATIONS = {
    'api.subscriptions.schedule.day_not_delivery_day': {
        'en': "We don't deliver on that day of the week. Choose another day.",
        'uz': 'Haftaning bu kunida yetkazib bermaymiz. Boshqa kunni tanlang.',  # NATIVE-READ
        'ru': 'В этот день недели мы не доставляем. Выберите другой день.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_DELIVERY_DAY_TRANSLATIONS)


# "Any time" and "Time to be confirmed": the ONE wording of a delivery's time on every surface (spec 2026-10-27
# §6.3, D14), and the refusal that asks the customer to choose when the stored slot no longer covers the schedule
# (§6.2). Step 4, Task 6b.
SUBSCRIPTION_ANY_TIME_TRANSLATIONS = {
    'api.subscriptions.time.any_time': {
        'en': 'Any time',
        'uz': 'Istalgan vaqtda',  # NATIVE-READ
        'ru': 'В любое время',  # NATIVE-READ
    },
    'api.subscriptions.time.to_be_confirmed': {
        'en': 'Time to be confirmed',
        'uz': 'Vaqti tasdiqlanadi',  # NATIVE-READ
        'ru': 'Время уточняется',  # NATIVE-READ
    },
    'api.subscriptions.time.any_time_inline': {
        'en': 'any time',
        'uz': 'istalgan vaqtda',  # NATIVE-READ
        'ru': 'в любое время',  # NATIVE-READ
    },
    'api.subscriptions.time.to_be_confirmed_inline': {
        'en': 'time to be confirmed',
        'uz': 'vaqti tasdiqlanadi',  # NATIVE-READ
        'ru': 'время уточняется',  # NATIVE-READ
    },
    'api.subscriptions.schedule.slot_choice_required': {
        'en': "Your usual delivery time isn't available for this schedule. Choose a time, or Any time.",
        'uz': "Odatiy yetkazib berish vaqtingiz bu jadvalda mavjud emas. Vaqtni yoki «Istalgan vaqtda»ni tanlang.",  # NATIVE-READ
        'ru': 'Ваше обычное время доставки недоступно для этого расписания. Выберите время или «В любое время».',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_ANY_TIME_TRANSLATIONS)


# One slot writer (spec 2026-10-27 §6.5, §17 Q7; step 4 Task 7). A slot write that switches a slot off, narrows its
# days, changes its times, or adds or removes a delivery day rewrites the schedules it touches and tells each customer
# once: the bot's `schedule_changed` message holds one `schedule_change.<code>` line per change. The admin's slot
# writes answer in these words.
SUBSCRIPTION_SLOT_CHANGE_TRANSLATIONS = {
    'telegram.customer_notice.schedule_changed': {
        'en': '🕒 <b>{subscription_name}</b>: your delivery schedule has changed.\n\n{lines}',
        'uz': "🕒 <b>{subscription_name}</b>: yetkazib berish jadvalingiz o'zgardi.\n\n{lines}",  # NATIVE-READ
        'ru': '🕒 <b>{subscription_name}</b>: расписание доставки изменилось.\n\n{lines}',  # NATIVE-READ
    },
    'telegram.customer_notice.schedule_changed_next': {
        'en': '📅 Next delivery: {date}',
        'uz': '📅 Keyingi yetkazib berish: {date}',  # NATIVE-READ
        'ru': '📅 Следующая доставка: {date}',  # NATIVE-READ
    },
    'telegram.customer_notice.schedule_change.time_cleared': {
        'en': 'The {old_window} delivery time is no longer offered, so your deliveries now come at any time of the '
              'day. You can choose another time in your subscription.',
        'uz': "{old_window} yetkazib berish vaqti endi taklif qilinmaydi, shuning uchun buyurtmalaringiz kunning "
              "istalgan vaqtida keltiriladi. Obunada boshqa vaqtni tanlashingiz mumkin.",  # NATIVE-READ
        'ru': 'Время доставки {old_window} больше не предлагается, поэтому доставки теперь в любое время дня. '
              'Другое время можно выбрать в подписке.',  # NATIVE-READ
    },
    'telegram.customer_notice.schedule_change.time_changed': {
        'en': 'Your delivery time is now {new_window} (it was {old_window}).',
        'uz': 'Yetkazib berish vaqtingiz endi {new_window} (avval {old_window} edi).',  # NATIVE-READ
        'ru': 'Время доставки теперь {new_window} (было {old_window}).',  # NATIVE-READ
    },
    'telegram.customer_notice.schedule_change.day_moved': {
        'en': 'We no longer deliver on this day of the week ({old_day}). Your new delivery day: {new_day}. '
              'You can change it in your subscription.',
        'uz': 'Haftaning bu kunida ({old_day}) endi yetkazib bermaymiz. Yangi yetkazib berish kuningiz: {new_day}. '
              "Uni obunada o'zgartirishingiz mumkin.",  # NATIVE-READ
        'ru': 'В этот день недели ({old_day}) мы больше не доставляем. Новый день доставки: {new_day}. '
              'Его можно изменить в подписке.',  # NATIVE-READ
    },
    'telegram.customer_notice.schedule_change.days_added': {
        'en': 'New delivery days: {days}. Your daily deliveries now come on these days too. You can pause or change '
              'your subscription at any time.',
        'uz': 'Yangi yetkazib berish kunlari: {days}. Kundalik yetkazib berishlaringiz endi shu kunlarda ham keladi. '
              "Obunani istalgan vaqtda to'xtatib turish yoki o'zgartirish mumkin.",  # NATIVE-READ
        'ru': 'Новые дни доставки: {days}. Ежедневные доставки теперь приходят и в эти дни. Подписку можно '
              'приостановить или изменить в любое время.',  # NATIVE-READ
    },
    'telegram.customer_notice.schedule_change.date_moved': {
        'en': 'We no longer deliver on this day of the week ({old_day}), so your next delivery moves to the next '
              'delivery day.',
        'uz': "Haftaning bu kunida ({old_day}) endi yetkazib bermaymiz, shuning uchun keyingi yetkazib berish "
              "navbatdagi yetkazib berish kuniga o'tadi.",  # NATIVE-READ
        'ru': 'В этот день недели ({old_day}) мы больше не доставляем, поэтому следующая доставка переносится на '
              'ближайший день доставки.',  # NATIVE-READ
    },
    'api.subscriptions.log.schedule_changed': {
        'en': 'The delivery schedule changed with our delivery times.',
        'uz': 'Yetkazib berish jadvali yetkazib berish vaqtlarimiz bilan birga o\'zgardi.',  # NATIVE-READ
        'ru': 'Расписание доставки изменилось вместе с нашим временем доставки.',  # NATIVE-READ
    },
    'api.admin.error.time_slot_in_use': {
        'en': 'Subscriptions still use this time slot ({count}). Switch it off instead: they move to Any time and '
              'each customer is told.',
        'uz': "Bu vaqt oralig'idan hali obunalar foydalanmoqda ({count}). Uning o'rniga uni o'chiring: ular "
              "«Istalgan vaqtda»ga o'tadi va har bir mijozga xabar beriladi.",  # NATIVE-READ
        'ru': 'Этот интервал ещё используют подписки ({count}). Вместо удаления выключите его: подписки перейдут на '
              '«В любое время», и каждый клиент получит уведомление.',  # NATIVE-READ
    },
    'api.admin.error.time_slot_days_invalid': {
        'en': 'Choose at least one day of the week.',
        'uz': 'Haftaning kamida bitta kunini tanlang.',  # NATIVE-READ
        'ru': 'Выберите хотя бы один день недели.',  # NATIVE-READ
    },
    'api.admin.error.time_slot_times_invalid': {
        'en': 'Enter the start and end times as HH:MM.',
        'uz': "Boshlanish va tugash vaqtini SS:DD ko'rinishida kiriting.",  # NATIVE-READ
        'ru': 'Укажите время начала и окончания в формате ЧЧ:ММ.',  # NATIVE-READ
    },
    'api.admin.error.time_slot_not_found': {
        'en': 'Time slot not found.',
        'uz': "Vaqt oralig'i topilmadi.",  # NATIVE-READ
        'ru': 'Интервал не найден.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_SLOT_CHANGE_TRANSLATIONS)


# A customer's subscription address change (spec 2026-10-27 §7, §17 Q6; step 4 Task 8). The preview's confirm names
# where the deliveries go from now on and what happens to each order already placed; a method the new address does not
# offer is asked for in the same flow. `order_stays` names the order's own address and never calls it "old": an order
# the driver has may already sit at the new address (staff moved it there). `payment.not_offered` is the card's B8
# warning, which the cabinet and the bot render: copied from `cabinet.subs.payment.not_offered` as literal strings.
SUBSCRIPTION_ADDRESS_CHANGE_TRANSLATIONS = {
    'api.subscriptions.actions.address.goes_to': {
        'en': 'From now on, your deliveries go to {address}.',
        'uz': 'Endi yetkazishlar shu manzilga boradi: {address}.',  # NATIVE-READ
        'ru': 'Теперь доставки будут приезжать сюда: {address}.',  # NATIVE-READ
    },
    'api.subscriptions.actions.address.order_moves': {
        'en': 'Your delivery on {date} moves there too.',
        'uz': "Bu yetkazish ham shu manzilga o'tadi: {date}.",  # NATIVE-READ
        'ru': 'Эта доставка тоже переедет туда: {date}.',  # NATIVE-READ
    },
    'api.subscriptions.actions.address.order_moves_new_total': {
        'en': 'Your delivery on {date} moves there too, at the price for that address: {total}.',
        'uz': "Bu yetkazish ham shu manzilga o'tadi, o'sha manzil narxida: {date}, {total}.",
        'ru': 'Эта доставка тоже переедет туда, по цене для этого адреса: {date}, {total}.',
    },
    'api.subscriptions.actions.address.order_stays': {
        'en': 'Your delivery on {date} still goes to {address}.',
        'uz': 'Bu yetkazish baribir {address} manziliga boradi: {date}.',  # NATIVE-READ
        'ru': 'Эта доставка всё равно приедет по адресу {address}: {date}.',  # NATIVE-READ
    },
    'api.subscriptions.actions.address.choose_method': {
        'en': "{method} isn't offered at this address. Choose how you'd like to pay.",
        'uz': "Bu manzilda «{method}» usuli yo'q. Qulay to'lov usulini tanlang.",  # NATIVE-READ
        'ru': 'По этому адресу способ «{method}» недоступен. Выберите, как удобнее оплатить.',  # NATIVE-READ
    },
    'api.subscriptions.address.payment_method_required': {
        'en': "Choose how you'd like to pay at the new address first.",
        'uz': "Avval yangi manzil uchun to'lov usulini tanlang.",  # NATIVE-READ
        'ru': 'Сначала выберите способ оплаты для нового адреса.',  # NATIVE-READ
    },
    'api.subscriptions.page.payment.not_offered': {
        'en': 'Not available right now. Choose another method.',
        'uz': 'Hozir mavjud emas. Boshqa usulni tanlang.',
        'ru': 'Сейчас недоступно. Выберите другой способ.',
    },
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_ADDRESS_CHANGE_TRANSLATIONS)


# The same-site hop (spec 2026-10-27 §4.6, §17 Q4; step 4 Task 9; `business_app/utils/page_auth.py`). A customer page
# reached from another site reloads itself once so the browser sends our SameSite=Strict cookies; a browser without
# script gets this link to the same page instead. Website `web.*` key.
PAGE_AUTH_TRANSLATIONS = {
    'web.page_auth.continue': {
        'en': 'Continue',
        'uz': 'Davom etish',  # NATIVE-READ
        'ru': 'Продолжить',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(PAGE_AUTH_TRANSLATIONS)


# The order surfaces' shared script (spec 2026-10-27 §5.3, §8; step 4 Task 10a; `static/js/pages/order-actions.js`),
# drawn on the My orders cards, the order modal and the tracking page. The buttons' labels and sentences are
# published by the backend (`customer_actions`); these are the few words the script adds. Website `web.*` keys, plus
# the sentence a second answer to an agent's order gets. uz/ru need a native read.
WEB_ORDER_ACTIONS_TRANSLATIONS = {
    'web.order_actions.keep': {
        'en': 'Keep it',
        'uz': 'Qolsin',  # NATIVE-READ
        'ru': 'Оставить',  # NATIVE-READ
    },
    'web.order_actions.working': {
        'en': 'One moment…',
        'uz': 'Bir lahza…',  # NATIVE-READ
        'ru': 'Секунду…',  # NATIVE-READ
    },
    'web.order_actions.failed': {
        'en': "That didn't go through. Please try again.",
        'uz': "Amalga oshmadi. Qaytadan urinib ko‘ring.",  # NATIVE-READ
        'ru': 'Не получилось. Попробуйте ещё раз.',  # NATIVE-READ
    },
    'web.order_actions.reason_prompt': {
        'en': 'Want to tell us why? (optional)',
        'uz': 'Sababini aytasizmi? (ixtiyoriy)',  # NATIVE-READ
        'ru': 'Расскажете почему? (необязательно)',  # NATIVE-READ
    },
    'web.order_actions.reason_text': {
        'en': 'In a few words (optional)',
        'uz': "Bir necha so‘z bilan (ixtiyoriy)",  # NATIVE-READ
        'ru': 'Пару слов (необязательно)',  # NATIVE-READ
    },
    'web.order_actions.confirmed': {
        'en': 'Thanks! Your order is confirmed.',
        'uz': 'Rahmat! Buyurtmangiz tasdiqlandi.',  # NATIVE-READ
        'ru': 'Спасибо! Заказ подтверждён.',  # NATIVE-READ
    },
    'web.order_actions.open_subscription': {
        'en': 'Open the subscription',
        'uz': 'Obunani ochish',  # NATIVE-READ
        'ru': 'Открыть подписку',  # NATIVE-READ
    },
    'web.order_actions.preparing_payment': {
        'en': "Preparing your payment. We're registering your items with the tax authority (Asl belgisi); Click opens in a moment.",
        'uz': "To‘lovingiz tayyorlanmoqda. Mahsulotlaringiz soliq tizimida («Asl belgisi») ro‘yxatdan o‘tkazilmoqda; Click birozdan so‘ng ochiladi.",  # NATIVE-READ
        'ru': 'Готовим оплату. Регистрируем товары в налоговой системе («Asl belgisi»); Click откроется через мгновение.',  # NATIVE-READ
    },
    'web.order_actions.switch_to_cash': {
        'en': 'Pay with cash',
        'uz': "Naqd pul bilan to‘lash",  # NATIVE-READ
        'ru': 'Оплатить наличными',  # NATIVE-READ
    },
    'web.order_actions.try_again': {
        'en': 'Try again',
        'uz': 'Qayta urinish',  # NATIVE-READ
        'ru': 'Попробовать снова',  # NATIVE-READ
    },
    'web.order_actions.reorder_dropped': {
        'en': 'Some items from this order are no longer available and were left out.',
        'uz': "Bu buyurtmadagi ayrim mahsulotlar endi mavjud emas, ular qo‘shilmadi.",  # NATIVE-READ
        'ru': 'Некоторых товаров из этого заказа больше нет, они не добавлены.',  # NATIVE-READ
    },
    'api.orders.agent_confirmation.not_pending': {
        'en': 'This order is no longer waiting for your answer.',
        'uz': 'Bu buyurtma endi javobingizni kutmayapti.',  # NATIVE-READ
        'ru': 'Этот заказ больше не ждёт вашего ответа.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(WEB_ORDER_ACTIONS_TRANSLATIONS)


# The payment return pages' neutral copy (spec 2026-10-27 §4.5; step 4 Task 10b): what /payment/success and
# /payment/cancel say to a browser whose session cookie did not come along. It names no order and no amount.
# Website `web.*` keys. uz/ru need a native read.
PAYMENT_RETURN_TRANSLATIONS = {
    'web.payment_return.neutral_success': {
        'en': "Thank you! We're confirming your payment and will message you in the bot or by email once it's done.",
        'uz': "Rahmat! To‘lovingizni tasdiqlayapmiz va tayyor bo‘lgach, botda yoki elektron pochta orqali xabar beramiz.",  # NATIVE-READ
        'ru': 'Спасибо! Мы подтверждаем оплату и сообщим в боте или по почте, когда всё будет готово.',  # NATIVE-READ
    },
    'web.payment_return.neutral_cancel': {
        'en': "The payment wasn't completed, and no money was taken.",
        'uz': "To‘lov yakunlanmadi, hech qanday pul yechilmadi.",  # NATIVE-READ
        'ru': 'Оплата не завершена, деньги не списаны.',  # NATIVE-READ
    },
    # The tax-system outage sentence for a customer the cash-debt limit keeps off cash: the same outage, without
    # the "choose cash payment" half, because the page and the bot offer them no cash button. One published answer
    # (the 503 picks the sentence by `payment_restrictions.cod_restricted`); clients render it as it comes.
    'api.orders.tax_committee_unavailable_retry_only': {
        'en': 'Tax authority system (Asl belgisi) is temporarily unavailable. Please try again in a moment.',
        'uz': "«Asl belgisi» tizimi hozirda mavjud emas. Iltimos, birozdan so'ng qayta urinib ko'ring.",  # NATIVE-READ
        'ru': 'Система «Asl belgisi» временно недоступна. Попробуйте снова чуть позже.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(PAYMENT_RETURN_TRANSLATIONS)


# /my-subscriptions Orders rows (spec 2026-10-27 §5.3; step 4 Task 11a): a row's Skip or Cancel opens an inline
# confirm in the order's own published words; this is the button that closes it and keeps the order. Website
# `cabinet.*` key. uz/ru need a native read.
CABINET_SUBS_ORDER_ROW_TRANSLATIONS = {
    'cabinet.subs.orders.keep': {
        'en': 'Keep it',
        'uz': 'Qolsin',  # NATIVE-READ
        'ru': 'Оставить',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(CABINET_SUBS_ORDER_ROW_TRANSLATIONS)


# /my-subscriptions Schedule "Any time" tile and the Delivery address section (spec 2026-10-27 §6.2, §7, D14, D20; step 4
# Task 11b). Website `cabinet.*` keys. `slot.any` carries D14's exact words, as `api.subscriptions.time.any_time`
# does for the card. uz/ru need a native read.
CABINET_SUBS_ANY_TIME_ADDRESS_TRANSLATIONS = {
    'cabinet.subs.slot.any': {
        'en': 'Any time',
        'uz': 'Istalgan vaqtda',  # NATIVE-READ
        'ru': 'В любое время',  # NATIVE-READ
    },
    'cabinet.subs.section.address': {
        'en': 'Delivery address',
        'uz': 'Yetkazish manzili',  # NATIVE-READ
        'ru': 'Адрес доставки',  # NATIVE-READ
    },
    'cabinet.subs.change_label.address': {
        'en': 'Change the delivery address',
        'uz': "Yetkazish manzilini o‘zgartirish",  # NATIVE-READ
        'ru': 'Изменить адрес доставки',  # NATIVE-READ
    },
    'cabinet.subs.address.legend': {
        'en': 'Where we deliver',
        'uz': 'Qayerga yetkazamiz',  # NATIVE-READ
        'ru': 'Куда доставляем',  # NATIVE-READ
    },
    'cabinet.subs.address.add': {
        'en': 'Add a new address',
        'uz': "Yangi manzil qo‘shish",  # NATIVE-READ
        'ru': 'Добавить новый адрес',  # NATIVE-READ
    },
    'cabinet.subs.address.method_legend': {
        'en': "Your usual way to pay isn't offered at this address. Choose how you'll pay there.",
        'uz': "Odatdagi to‘lov usulingiz bu manzilda yo‘q. U yerda qanday to‘lashingizni tanlang.",  # NATIVE-READ
        'ru': 'Ваш обычный способ оплаты недоступен по этому адресу. Выберите, как будете платить там.',  # NATIVE-READ
    },
    'cabinet.subs.address.load_failed': {
        'en': "We couldn't load your addresses. Please try again.",
        'uz': "Manzillaringizni yuklab bo‘lmadi. Qayta urinib ko‘ring.",  # NATIVE-READ
        'ru': 'Не удалось загрузить ваши адреса. Попробуйте ещё раз.',  # NATIVE-READ
    },
    'cabinet.subs.edit.saved_address': {
        'en': "Saved. We'll deliver to {address}.",
        'uz': "Saqlandi. Endi bu manzilga yetkazamiz: {address}.",  # NATIVE-READ
        'ru': 'Сохранено. Будем доставлять сюда: {address}.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(CABINET_SUBS_ANY_TIME_ADDRESS_TRANSLATIONS)


# The home-page subscription builder in the visitor's language (spec 2026-10-27 §6.2, §11; step 4 Task 12a):
# "Any time" (D14's exact words), the builder's errors, address list, review card and name generator, and the four
# frequency names (weekly, biweekly and monthly were database-only rows; daily is seeded above). index.html hands
# them to subscription-constructor.js in one data island. uz/ru need a native read, except `any_time`.
SUBSCRIPTION_BUILDER_TRANSLATIONS = {
    'landing.custom_subscription.any_time': {
        'en': 'Any time',
        'uz': 'Istalgan vaqtda',
        'ru': 'В любое время',
    },
    'landing.custom_subscription.created': {
        'en': 'Your subscription is set up.',
        'uz': "Obunangiz rasmiylashtirildi.",  # NATIVE-READ
        'ru': 'Ваша подписка оформлена.',  # NATIVE-READ
    },
    'landing.custom_subscription.error.products': {
        'en': 'Choose at least one product.',
        'uz': 'Kamida bitta mahsulotni tanlang.',  # NATIVE-READ
        'ru': 'Выберите хотя бы один товар.',  # NATIVE-READ
    },
    'landing.custom_subscription.error.frequency': {
        'en': 'Choose how often we deliver.',
        'uz': "Qanchalik tez-tez yetkazib berishimizni tanlang.",  # NATIVE-READ
        'ru': 'Выберите, как часто доставлять.',  # NATIVE-READ
    },
    'landing.custom_subscription.error.day': {
        'en': 'Choose a delivery day.',
        'uz': 'Yetkazib berish kunini tanlang.',  # NATIVE-READ
        'ru': 'Выберите день доставки.',  # NATIVE-READ
    },
    'landing.custom_subscription.error.time': {
        'en': 'Choose a delivery time or Any time.',
        'uz': "Yetkazib berish vaqtini yoki «Istalgan vaqtda»ni tanlang.",  # NATIVE-READ
        'ru': 'Выберите время доставки или «В любое время».',  # NATIVE-READ
    },
    'landing.custom_subscription.error.address': {
        'en': 'Choose a delivery address.',
        'uz': 'Yetkazib berish manzilini tanlang.',  # NATIVE-READ
        'ru': 'Выберите адрес доставки.',  # NATIVE-READ
    },
    'landing.custom_subscription.error.payment': {
        'en': "Choose how you'll pay.",
        'uz': "Qanday to‘lashingizni tanlang.",  # NATIVE-READ
        'ru': 'Выберите, как будете платить.',  # NATIVE-READ
    },
    'landing.custom_subscription.error.slots_failed': {
        'en': "We couldn't load the delivery times. Please try again.",
        'uz': "Yetkazib berish vaqtlarini yuklab bo‘lmadi. Qayta urinib ko‘ring.",  # NATIVE-READ
        'ru': 'Не удалось загрузить время доставки. Попробуйте ещё раз.',  # NATIVE-READ
    },
    'landing.custom_subscription.error.methods_failed': {
        'en': "We couldn't load the ways to pay. Please try again.",
        'uz': "To‘lov usullarini yuklab bo‘lmadi. Qayta urinib ko‘ring.",  # NATIVE-READ
        'ru': 'Не удалось загрузить способы оплаты. Попробуйте ещё раз.',  # NATIVE-READ
    },
    'landing.custom_subscription.error.load_failed': {
        'en': "We couldn't load the subscription builder. Please refresh the page.",
        'uz': "Obuna konstruktorini yuklab bo‘lmadi. Sahifani yangilang.",  # NATIVE-READ
        'ru': 'Не удалось загрузить конструктор подписки. Обновите страницу.',  # NATIVE-READ
    },
    'landing.custom_subscription.error.sign_in': {
        'en': 'Please sign in to continue.',
        'uz': "Davom etish uchun tizimga kiring.",  # NATIVE-READ
        'ru': 'Войдите в аккаунт, чтобы продолжить.',  # NATIVE-READ
    },
    'landing.custom_subscription.error.create_failed': {
        'en': "We couldn't set up your subscription. Please try again.",
        'uz': "Obunangizni rasmiylashtirib bo‘lmadi. Qayta urinib ko‘ring.",  # NATIVE-READ
        'ru': 'Не удалось оформить подписку. Попробуйте ещё раз.',  # NATIVE-READ
    },
    'landing.custom_subscription.address.none_title': {
        'en': 'No addresses yet',
        'uz': "Hozircha manzillar yo‘q",  # NATIVE-READ
        'ru': 'Адресов пока нет',  # NATIVE-READ
    },
    'landing.custom_subscription.address.none_body': {
        'en': 'Add a delivery address to continue.',
        'uz': "Davom etish uchun yetkazib berish manzilini qo‘shing.",  # NATIVE-READ
        'ru': 'Добавьте адрес доставки, чтобы продолжить.',  # NATIVE-READ
    },
    'landing.custom_subscription.address.add': {
        'en': 'Add new address',
        'uz': "Yangi manzil qo‘shish",  # NATIVE-READ
        'ru': 'Добавить новый адрес',  # NATIVE-READ
    },
    'landing.custom_subscription.address.add_elsewhere': {
        'en': 'Add a new address in My addresses, then come back here.',
        'uz': "Yangi manzilni «Manzillarim» bo‘limida qo‘shing, so‘ng shu yerga qayting.",  # NATIVE-READ
        'ru': 'Добавьте новый адрес в разделе «Мои адреса», затем вернитесь сюда.',  # NATIVE-READ
    },
    'landing.custom_subscription.address.apartment': {
        'en': 'Apt. {number}',
        'uz': '{number}-xonadon',  # NATIVE-READ
        'ru': 'кв. {number}',  # NATIVE-READ
    },
    'landing.custom_subscription.review.name_title': {
        'en': 'Subscription name',
        'uz': 'Obuna nomi',  # NATIVE-READ
        'ru': 'Название подписки',  # NATIVE-READ
    },
    'landing.custom_subscription.review.name_label': {
        'en': "Give your subscription a name you'll recognise",
        'uz': "Obunangizga tanish nom bering",  # NATIVE-READ
        'ru': 'Назовите подписку так, чтобы её было легко узнать',  # NATIVE-READ
    },
    'landing.custom_subscription.review.name_placeholder': {
        'en': 'For example: Water for home',
        'uz': 'Masalan: Uy uchun suv',  # NATIVE-READ
        'ru': 'Например: Вода для дома',  # NATIVE-READ
    },
    'landing.custom_subscription.review.name_hint': {
        'en': 'We suggested a name from your choices. You can change it.',
        'uz': "Tanlovlaringiz asosida nom taklif qildik. Uni o‘zgartirishingiz mumkin.",  # NATIVE-READ
        'ru': 'Мы предложили название на основе вашего выбора. Его можно изменить.',  # NATIVE-READ
    },
    'landing.custom_subscription.review.products_title': {
        'en': 'Selected products',
        'uz': 'Tanlangan mahsulotlar',  # NATIVE-READ
        'ru': 'Выбранные товары',  # NATIVE-READ
    },
    'landing.custom_subscription.review.quantity': {
        'en': 'Qty: {quantity}',
        'uz': 'Soni: {quantity}',  # NATIVE-READ
        'ru': 'Кол-во: {quantity}',  # NATIVE-READ
    },
    'landing.custom_subscription.review.schedule_title': {
        'en': 'Delivery schedule',
        'uz': 'Yetkazib berish jadvali',  # NATIVE-READ
        'ru': 'График доставки',  # NATIVE-READ
    },
    'landing.custom_subscription.review.frequency': {
        'en': 'How often',
        'uz': 'Qanchalik tez-tez',  # NATIVE-READ
        'ru': 'Как часто',  # NATIVE-READ
    },
    'landing.custom_subscription.review.day': {
        'en': 'Delivery day',
        'uz': 'Yetkazib berish kuni',  # NATIVE-READ
        'ru': 'День доставки',  # NATIVE-READ
    },
    'landing.custom_subscription.review.time': {
        'en': 'Delivery time',
        'uz': 'Yetkazib berish vaqti',  # NATIVE-READ
        'ru': 'Время доставки',  # NATIVE-READ
    },
    'landing.custom_subscription.review.address_title': {
        'en': 'Delivery address',
        'uz': 'Yetkazib berish manzili',  # NATIVE-READ
        'ru': 'Адрес доставки',  # NATIVE-READ
    },
    'landing.custom_subscription.review.payment_title': {
        'en': 'Payment method',
        'uz': "To‘lov usuli",  # NATIVE-READ
        'ru': 'Способ оплаты',  # NATIVE-READ
    },
    'landing.custom_subscription.review.cost_title': {
        'en': 'Cost summary',
        'uz': 'Umumiy narx',  # NATIVE-READ
        'ru': 'Итоговая стоимость',  # NATIVE-READ
    },
    'landing.custom_subscription.review.per_delivery': {
        'en': 'Per delivery',
        'uz': 'Har bir yetkazib berish uchun',  # NATIVE-READ
        'ru': 'За одну доставку',  # NATIVE-READ
    },
    'landing.custom_subscription.review.per_delivery_hint': {
        'en': 'One delivery',
        'uz': 'Bitta yetkazib berish',  # NATIVE-READ
        'ru': 'Одна доставка',  # NATIVE-READ
    },
    'landing.custom_subscription.review.per_month': {
        'en': 'About a month',
        'uz': 'Taxminan bir oy uchun',  # NATIVE-READ
        'ru': 'Примерно за месяц',  # NATIVE-READ
    },
    'landing.custom_subscription.review.per_month_hint.one': {
        'en': 'About {count} delivery a month',
        'uz': 'Oyiga taxminan {count} ta yetkazib berish',  # NATIVE-READ
        'ru': 'Примерно {count} доставка в месяц',  # NATIVE-READ
    },
    'landing.custom_subscription.review.per_month_hint.few': {
        'en': 'About {count} deliveries a month',
        'uz': 'Oyiga taxminan {count} ta yetkazib berish',  # NATIVE-READ
        'ru': 'Примерно {count} доставки в месяц',  # NATIVE-READ
    },
    'landing.custom_subscription.review.per_month_hint.many': {
        'en': 'About {count} deliveries a month',
        'uz': 'Oyiga taxminan {count} ta yetkazib berish',  # NATIVE-READ
        'ru': 'Примерно {count} доставок в месяц',  # NATIVE-READ
    },
    'landing.custom_subscription.review.per_month_hint.other': {
        'en': 'About {count} deliveries a month',
        'uz': 'Oyiga taxminan {count} ta yetkazib berish',  # NATIVE-READ
        'ru': 'Примерно {count} доставки в месяц',  # NATIVE-READ
    },
    'landing.custom_subscription.review.note': {
        'en': 'Your subscription starts once you confirm. You can change, pause or cancel it any time in My subscriptions.',
        'uz': "Obunangiz tasdiqlaganingizdan so‘ng boshlanadi. Uni istalgan vaqtda «Obunalarim» bo‘limida o‘zgartirishingiz, to‘xtatib turishingiz yoki bekor qilishingiz mumkin.",  # NATIVE-READ
        'ru': 'Подписка начнётся после вашего подтверждения. Изменить, приостановить или отменить её можно в любой момент в разделе «Мои подписки».',  # NATIVE-READ
    },
    'landing.custom_subscription.name.more': {
        'en': '+{count} more',
        'uz': 'va yana {count} ta',  # NATIVE-READ
        'ru': 'и ещё {count}',  # NATIVE-READ
    },
    'landing.custom_subscription.name.to': {
        'en': 'to {place}',
        'uz': '{place} manziliga',  # NATIVE-READ
        'ru': 'на адрес «{place}»',  # NATIVE-READ
    },
    'landing.custom_subscription.name.default': {
        'en': 'My subscription',
        'uz': 'Mening obunam',  # NATIVE-READ
        'ru': 'Моя подписка',  # NATIVE-READ
    },
    'landing.custom_subscription.frequency.weekly': {
        'en': 'Weekly',
        'uz': 'Haftalik',  # NATIVE-READ
        'ru': 'Еженедельно',  # NATIVE-READ
    },
    'landing.custom_subscription.frequency.biweekly': {
        'en': "Every two weeks",
        'uz': 'Ikki haftada bir marta',  # NATIVE-READ
        'ru': 'Раз в две недели',  # NATIVE-READ
    },
    'landing.custom_subscription.frequency.monthly': {
        'en': 'Monthly',
        'uz': 'Oylik',  # NATIVE-READ
        'ru': 'Ежемесячно',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_BUILDER_TRANSLATIONS)


# The bot's order screens (spec 2026-10-27 §5.3, §16 M5; step 4 Task 13). A subscription order's Skip asks its
# reason with the backend's own chips (`customer_actions.cancel.reasons`), or none; a cancel or a decline is
# confirmed with its published label. These are the buttons that skip without a reason and keep the order, and the
# answer to a `/start order_<id>` / `sub_<id>` link this account does not own. Bot `telegram.*` keys. uz/ru need a
# native read.
BOT_ORDER_ACTIONS_TRANSLATIONS = {
    'telegram.orders.skip_no_reason': {
        'en': 'Skip without a reason',
        'uz': "Sababsiz o'tkazib yuborish",  # NATIVE-READ
        'ru': 'Пропустить без причины',  # NATIVE-READ
    },
    'telegram.orders.keep_delivery': {
        'en': '↩️ Keep this delivery',
        'uz': '↩️ Bu yetkazib berishni qoldirish',  # NATIVE-READ
        'ru': '↩️ Оставить эту доставку',  # NATIVE-READ
    },
    'telegram.orders.keep_order': {
        'en': '↩️ Keep my order',
        'uz': '↩️ Buyurtmani qoldirish',  # NATIVE-READ
        'ru': '↩️ Оставить заказ',  # NATIVE-READ
    },
    'telegram.deep_link.not_found': {
        'en': "We couldn't find that. Here's the main menu.",
        'uz': 'Buni topa olmadik. Mana asosiy menyu.',  # NATIVE-READ
        'ru': 'Не удалось найти. Вот главное меню.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(BOT_ORDER_ACTIONS_TRANSLATIONS)


# The bot's subscription card and order history (spec 2026-10-27 §5.3 D12, §7 D19, §16 M3; step 4 Task 14). The card
# prints the backend's published sentences and labels; these are only the bot's own chrome around them (the dates line,
# the per-month figure, the payment line, the Orders button and the history screen). Pause, Resume, Pay, Skip and
# Cancel, and their confirm and keep buttons, are the backend's published labels, so no key here repeats them. Bot
# `telegram.*` keys. uz/ru need a native read.
BOT_SUBSCRIPTION_CARD_TRANSLATIONS = {
    'telegram.subscription.next_dates': {
        'en': 'Next deliveries',
        'uz': 'Keyingi yetkazib berishlar',  # NATIVE-READ
        'ru': 'Ближайшие доставки',  # NATIVE-READ
    },
    'telegram.subscription.if_resume': {
        'en': 'If you resume today',
        'uz': 'Bugun davom ettirsangiz',  # NATIVE-READ
        'ru': 'Если возобновить сегодня',  # NATIVE-READ
    },
    'telegram.subscription.date_skipped': {
        'en': 'skipped',
        'uz': "o'tkazib yuborildi",  # NATIVE-READ
        'ru': 'пропущена',  # NATIVE-READ
    },
    'telegram.subscription.per_month': {
        'en': 'About a month',
        'uz': 'Oyiga taxminan',  # NATIVE-READ
        'ru': 'Примерно в месяц',  # NATIVE-READ
    },
    'telegram.subscription.payment': {
        'en': 'Payment',
        'uz': "To'lov",  # NATIVE-READ
        'ru': 'Оплата',  # NATIVE-READ
    },
    'telegram.subscription.orders': {
        'en': '📋 Orders',
        'uz': '📋 Buyurtmalar',  # NATIVE-READ
        'ru': '📋 Заказы',  # NATIVE-READ
    },
    'telegram.subscription.history_title': {
        'en': '📋 Orders from this subscription',
        'uz': '📋 Ushbu obunadagi buyurtmalar',  # NATIVE-READ
        'ru': '📋 Заказы по этой подписке',  # NATIVE-READ
    },
    'telegram.subscription.history_empty': {
        'en': 'No orders yet.',
        'uz': "Hozircha buyurtmalar yo'q.",  # NATIVE-READ
        'ru': 'Заказов пока нет.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(BOT_SUBSCRIPTION_CARD_TRANSLATIONS)


# The bot's schedule and items edits: every change is previewed, then saved (spec 2026-10-27 §6.2, §7; step 4 Task 15a).
# The preview's sentences and the item lines are the backend's own words, so these are only the chrome around them:
# the title above the preview, the Save button and the two success toasts. Bot `telegram.*` keys. uz/ru need a native
# read.
BOT_SUBSCRIPTION_EDIT_PREVIEW_TRANSLATIONS = {
    'telegram.subscription.preview_title': {
        'en': 'Check the change before saving:',
        'uz': "Saqlashdan oldin o'zgarishni tekshiring:",  # NATIVE-READ
        'ru': 'Проверьте изменение перед сохранением:',  # NATIVE-READ
    },
    'telegram.subscription.save_change': {
        'en': '✅ Save',
        'uz': '✅ Saqlash',  # NATIVE-READ
        'ru': '✅ Сохранить',  # NATIVE-READ
    },
    'telegram.subscription.schedule_updated_successfully': {
        'en': 'Schedule updated.',
        'uz': 'Jadval yangilandi.',  # NATIVE-READ
        'ru': 'Расписание обновлено.',  # NATIVE-READ
    },
    'telegram.subscription.items_updated_successfully': {
        'en': 'Products updated.',
        'uz': 'Mahsulotlar yangilandi.',  # NATIVE-READ
        'ru': 'Товары обновлены.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(BOT_SUBSCRIPTION_EDIT_PREVIEW_TRANSLATIONS)


# The bot's payment-method and delivery-address changes (spec 2026-10-27 §7; step 4 Task 15b). The consequence and
# preview sentences are the backend's own words; these are the chrome around them. Bot `telegram.*` keys. uz/ru need
# a native read.
BOT_SUBSCRIPTION_ADDRESS_PAYMENT_TRANSLATIONS = {
    'telegram.subscription.change_address': {
        'en': '📍 Change address',
        'uz': "📍 Manzilni o'zgartirish",  # NATIVE-READ
        'ru': '📍 Изменить адрес',  # NATIVE-READ
    },
    'telegram.subscription.select_new_address': {
        'en': 'Choose the new delivery address:',
        'uz': 'Yangi yetkazib berish manzilini tanlang:',  # NATIVE-READ
        'ru': 'Выберите новый адрес доставки:',  # NATIVE-READ
    },
    'telegram.subscription.address_choose_method': {
        'en': 'At this address you can pay with these methods. Choose one:',
        'uz': "Bu manzilda quyidagi usullar bilan to'lash mumkin. Birini tanlang:",  # NATIVE-READ
        'ru': 'По этому адресу доступны такие способы оплаты. Выберите один:',  # NATIVE-READ
    },
    'telegram.subscription.address_updated_successfully': {
        'en': 'Delivery address updated.',
        'uz': 'Yetkazib berish manzili yangilandi.',  # NATIVE-READ
        'ru': 'Адрес доставки обновлён.',  # NATIVE-READ
    },
    'telegram.subscription.new_payment_method': {
        'en': 'New payment method',
        'uz': "Yangi to'lov usuli",  # NATIVE-READ
        'ru': 'Новый способ оплаты',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(BOT_SUBSCRIPTION_ADDRESS_PAYMENT_TRANSLATIONS)


# "Open on website" could not sign the customer in (spec 2026-10-27 §9; step 4 Task 16a; `business_app/frontend/routes.py`
# `telegram_login_page`, `templates/frontend/telegram_login_refused.html`). Each sentence sends the customer back to the
# bot, never to a phone. Website `web.*` keys. uz/ru need a native read.
TELEGRAM_LOGIN_PAGE_TRANSLATIONS = {
    'web.telegram_login.title': {
        'en': "We couldn't sign you in",
        'uz': "Kirishning iloji bo‘lmadi",  # NATIVE-READ
        'ru': 'Не удалось войти',  # NATIVE-READ
    },
    'web.telegram_login.expired': {
        'en': 'This sign-in link has expired. Go back to the bot and tap “Open on website” again.',
        'uz': "Bu kirish havolasining muddati tugagan. Botga qayting va «Saytda ochish» tugmasini yana bosing.",  # NATIVE-READ
        'ru': 'Срок действия ссылки для входа истёк. Вернитесь в бот и снова нажмите «Открыть на сайте».',  # NATIVE-READ
    },
    'web.telegram_login.no_account': {
        'en': "We couldn't find your account. Open our Telegram bot, finish signing up there, then tap “Open on website”.",
        'uz': (
            "Hisobingizni topa olmadik. Telegram botimizni oching, u yerda ro‘yxatdan o‘tishni yakunlang, so‘ng «Saytda ochish» tugmasini bosing."
        ),  # NATIVE-READ
        'ru': (
            'Мы не нашли ваш аккаунт. Откройте нашего Telegram-бота, завершите там регистрацию '
            'и нажмите «Открыть на сайте».'
        ),  # NATIVE-READ
    },
    'web.telegram_login.staff': {
        'en': 'Staff accounts sign in to the admin panel.',
        'uz': 'Xodimlar hisoblari admin paneli orqali kiradi.',  # NATIVE-READ
        'ru': 'Сотрудники входят через панель администратора.',  # NATIVE-READ
    },
    'web.telegram_login.busy': {
        'en': 'Too many sign-in attempts. Please try again in a few minutes.',
        'uz': "Kirishga urinishlar juda ko‘p. Bir necha daqiqadan so‘ng qayta urinib ko‘ring.",  # NATIVE-READ
        'ru': 'Слишком много попыток входа. Попробуйте через несколько минут.',  # NATIVE-READ
    },
    'web.telegram_login.unavailable': {
        'en': "Signing in from the bot isn't available right now. Please try again in a few minutes.",
        'uz': "Botdan kirish hozircha ishlamayapti. Bir necha daqiqadan so‘ng qayta urinib ko‘ring.",  # NATIVE-READ
        'ru': 'Вход из бота сейчас недоступен. Попробуйте через несколько минут.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(TELEGRAM_LOGIN_PAGE_TRANSLATIONS)

# Step 4 Task 16b: the bot's "Open on website" button and the forgot-password page's pointer to it.
OPEN_ON_WEBSITE_TRANSLATIONS = {
    'telegram.common.open_on_website': {
        'en': '🌐 Open on website',
        'uz': '🌐 Saytda ochish',  # NATIVE-READ
        'ru': '🌐 Открыть на сайте',  # NATIVE-READ
    },
    'web.forgot_password.telegram_hint': {
        'en': "Signed up in our Telegram bot? You don't need a password: open the bot, go to My Profile and tap “Open on website”.",
        'uz': "Telegram botimizda ro‘yxatdan o‘tganmisiz? Parol kerak emas: botni oching, «Profilim» bo‘limiga kiring va «Saytda ochish» tugmasini bosing.",  # NATIVE-READ
        'ru': 'Регистрировались в нашем Telegram-боте? Пароль не нужен: откройте бота, перейдите в «Мой профиль» и нажмите «Открыть на сайте».',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(OPEN_ON_WEBSITE_TRANSLATIONS)

# Step 4 Task 19 (D24): the website cabinet's page copy. This block is the ONE owner of every literal key the cabinet
# templates render; `tests/unit/test_cabinet_template_keys_are_seeded.py` fails when a cabinet key has no row here.
# Keys that other pages also use under the bare English text got page-unique names (`cabinet.*`, `web.order_modal.*`).
CABINET_PAGE_TRANSLATIONS = {
    'cabinet.addresses.home': {
        'en': 'Home',
        'uz': 'Uy',  # NATIVE-READ
        'ru': 'Дом',  # NATIVE-READ
    },
    'landing.account.dashboard': {
        'en': 'Dashboard',
        'uz': 'Boshqaruv paneli',  # NATIVE-READ
        'ru': 'Панель управления',  # NATIVE-READ
    },
    'landing.account.profile': {
        'en': 'Profile Settings',
        'uz': 'Profil sozlamalari',  # NATIVE-READ
        'ru': 'Настройки профиля',  # NATIVE-READ
    },
    'landing.account.addresses': {
        'en': 'My Addresses',
        'uz': 'Manzillarim',  # NATIVE-READ
        'ru': 'Мои адреса',  # NATIVE-READ
    },
    'landing.account.security': {
        'en': 'Security',
        'uz': 'Xavfsizlik',  # NATIVE-READ
        'ru': 'Безопасность',  # NATIVE-READ
    },
    'landing.account.orders': {
        'en': 'My Orders',
        'uz': 'Buyurtmalarim',  # NATIVE-READ
        'ru': 'Мои заказы',  # NATIVE-READ
    },
    'landing.account.loyalty': {
        'en': 'Aqua Club',
        'uz': 'Aqua Club',
        'ru': 'Aqua Club',
    },
    'landing.nav.home': {
        'en': 'Home',
        'uz': 'Bosh sahifa',  # NATIVE-READ
        'ru': 'Главная',  # NATIVE-READ
    },
    'landing.nav.my_account': {
        'en': 'My Account',
        'uz': 'Mening hisobim',  # NATIVE-READ
        'ru': 'Мой аккаунт',  # NATIVE-READ
    },
    'landing.nav.subscriptions': {
        'en': 'Subscriptions',
        'uz': 'Obunalar',  # NATIVE-READ
        'ru': 'Подписки',  # NATIVE-READ
    },
    'landing.nav.logout': {
        'en': 'Logout',
        'uz': 'Chiqish',  # NATIVE-READ
        'ru': 'Выйти',  # NATIVE-READ
    },
    'landing.nav.login': {
        'en': 'Login',
        'uz': 'Kirish',  # NATIVE-READ
        'ru': 'Войти',  # NATIVE-READ
    },
    'landing.button.view_all': {
        'en': 'View All',
        'uz': "Barchasini ko'rish",  # NATIVE-READ
        'ru': 'Посмотреть все',  # NATIVE-READ
    },
    'landing.contact.info.address': {
        'en': 'Address',
        'uz': 'Manzil',  # NATIVE-READ
        'ru': 'Адрес',  # NATIVE-READ
    },
    'cabinet.account.actions': {
        'en': 'Actions',
        'uz': 'Harakatlar',  # NATIVE-READ
        'ru': 'Действия',  # NATIVE-READ
    },
    'cabinet.account.date': {
        'en': 'Date',
        'uz': 'Sana',  # NATIVE-READ
        'ru': 'Дата',  # NATIVE-READ
    },
    'cabinet.account.status': {
        'en': 'Status',
        'uz': 'Holat',  # NATIVE-READ
        'ru': 'Статус',  # NATIVE-READ
    },
    'cabinet.account.total': {
        'en': 'Total',
        'uz': 'Jami',  # NATIVE-READ
        'ru': 'Итого',  # NATIVE-READ
    },
    'cabinet.account.order_number': {
        'en': 'Order #',
        'uz': 'Buyurtma №',  # NATIVE-READ
        'ru': 'Заказ №',  # NATIVE-READ
    },
    'cabinet.account.active': {
        'en': 'Active',
        'uz': 'Faol',  # NATIVE-READ
        'ru': 'Активный',  # NATIVE-READ
    },
    'cabinet.account.last_order': {
        'en': 'Last order',
        'uz': 'Oxirgi buyurtma',  # NATIVE-READ
        'ru': 'Последний заказ',  # NATIVE-READ
    },
    'cabinet.account.manage': {
        'en': 'Manage',
        'uz': 'Boshqarish',  # NATIVE-READ
        'ru': 'Управлять',  # NATIVE-READ
    },
    'cabinet.account.manage_addresses': {
        'en': 'Manage Addresses',
        'uz': 'Manzillarni boshqarish',  # NATIVE-READ
        'ru': 'Управлять адресами',  # NATIVE-READ
    },
    'cabinet.account.tier': {
        'en': 'Tier',
        'uz': 'Daraja',  # NATIVE-READ
        'ru': 'Уровень',  # NATIVE-READ
    },
    'cabinet.security.active': {
        'en': 'Active',
        'uz': 'Faol',  # NATIVE-READ
        'ru': 'Активный',  # NATIVE-READ
    },
    'cabinet.addresses.back': {
        'en': 'Back',
        'uz': 'Orqaga',  # NATIVE-READ
        'ru': 'Назад',  # NATIVE-READ
    },
    'cabinet.addresses.cancel': {
        'en': 'Cancel',
        'uz': 'Bekor qilish',  # NATIVE-READ
        'ru': 'Отмена',  # NATIVE-READ
    },
    'cabinet.addresses.city': {
        'en': 'City',
        'uz': 'Shahar',  # NATIVE-READ
        'ru': 'Город',  # NATIVE-READ
    },
    'cabinet.addresses.confirm': {
        'en': 'Confirm',
        'uz': 'Tasdiqlash',  # NATIVE-READ
        'ru': 'Подтвердить',  # NATIVE-READ
    },
    'cabinet.addresses.district': {
        'en': 'District',
        'uz': 'Tuman',  # NATIVE-READ
        'ru': 'Район',  # NATIVE-READ
    },
    'cabinet.addresses.edit': {
        'en': 'Edit',
        'uz': 'Tahrirlash',  # NATIVE-READ
        'ru': 'Редактировать',  # NATIVE-READ
    },
    'cabinet.addresses.floor': {
        'en': 'Floor',
        'uz': 'Qavat',  # NATIVE-READ
        'ru': 'Этаж',  # NATIVE-READ
    },
    'cabinet.addresses.next': {
        'en': 'Next',
        'uz': 'Keyingisi',  # NATIVE-READ
        'ru': 'Далее',  # NATIVE-READ
    },
    'cabinet.addresses.other': {
        'en': 'Other',
        'uz': 'Boshqa',  # NATIVE-READ
        'ru': 'Другое',  # NATIVE-READ
    },
    'cabinet.orders.order': {
        'en': 'Order',
        'uz': 'Buyurtma',  # NATIVE-READ
        'ru': 'Заказ',  # NATIVE-READ
    },
    'cabinet.orders.quantity': {
        'en': 'Quantity',
        'uz': 'Miqdor',  # NATIVE-READ
        'ru': 'Количество',  # NATIVE-READ
    },
    'cabinet.orders.tracking': {
        'en': 'Tracking',
        'uz': 'Kuzatuv',  # NATIVE-READ
        'ru': 'Отслеживание',  # NATIVE-READ
    },
    'cabinet.loyalty.close': {
        'en': 'Close',
        'uz': 'Yopish',  # NATIVE-READ
        'ru': 'Закрыть',  # NATIVE-READ
    },
    'cabinet.loyalty.order': {
        'en': 'Order',
        'uz': 'Buyurtma',  # NATIVE-READ
        'ru': 'Заказ',  # NATIVE-READ
    },
    'cabinet.loyalty.share': {
        'en': 'Share',
        'uz': 'Ulashish',  # NATIVE-READ
        'ru': 'Поделиться',  # NATIVE-READ
    },
    'cabinet.loyalty.discount': {
        'en': 'discount',
        'uz': 'chegirma',  # NATIVE-READ
        'ru': 'скидка',  # NATIVE-READ
    },
    'cabinet.profile.first_name': {
        'en': 'First Name',
        'uz': 'Ism',  # NATIVE-READ
        'ru': 'Имя',  # NATIVE-READ
    },
    'cabinet.profile.last_name': {
        'en': 'Last Name',
        'uz': 'Familiya',  # NATIVE-READ
        'ru': 'Фамилия',  # NATIVE-READ
    },
    'cabinet.profile.verified': {
        'en': 'Verified',
        'uz': 'Tasdiqlangan',  # NATIVE-READ
        'ru': 'Подтверждено',  # NATIVE-READ
    },
    'web.order_modal.close': {
        'en': 'Close',
        'uz': 'Yopish',  # NATIVE-READ
        'ru': 'Закрыть',  # NATIVE-READ
    },
    'web.order_modal.delivery_fee': {
        'en': 'Delivery Fee',
        'uz': 'Yetkazib berish narxi',  # NATIVE-READ
        'ru': 'Плата за доставку',  # NATIVE-READ
    },
    'web.order_modal.order': {
        'en': 'Order',
        'uz': 'Buyurtma',  # NATIVE-READ
        'ru': 'Заказ',  # NATIVE-READ
    },
    'web.order_modal.price': {
        'en': 'Price',
        'uz': 'Narx',  # NATIVE-READ
        'ru': 'Цена',  # NATIVE-READ
    },
    'web.order_modal.quantity': {
        'en': 'Quantity',
        'uz': 'Miqdor',  # NATIVE-READ
        'ru': 'Количество',  # NATIVE-READ
    },
    'web.order_modal.subtotal': {
        'en': 'Subtotal',
        'uz': 'Oraliq summa',  # NATIVE-READ
        'ru': 'Промежуточный итог',  # NATIVE-READ
    },
    'web.order_modal.total': {
        'en': 'Total',
        'uz': 'Jami',  # NATIVE-READ
        'ru': 'Итого',  # NATIVE-READ
    },
    'Account Activity': {
        'en': 'Account Activity',
        'uz': 'Hisob faoliyati',  # NATIVE-READ
        'ru': 'Активность аккаунта',  # NATIVE-READ
    },
    'Account Created': {
        'en': 'Account Created',
        'uz': 'Hisob yaratildi',  # NATIVE-READ
        'ru': 'Аккаунт создан',  # NATIVE-READ
    },
    'Account Security': {
        'en': 'Account Security',
        'uz': 'Hisob xavfsizligi',  # NATIVE-READ
        'ru': 'Безопасность аккаунта',  # NATIVE-READ
    },
    'Account Status': {
        'en': 'Account Status',
        'uz': 'Hisob holati',  # NATIVE-READ
        'ru': 'Статус аккаунта',  # NATIVE-READ
    },
    'Account data downloaded successfully!': {
        'en': 'Account data downloaded successfully!',
        'uz': "Hisob ma'lumotlari muvaffaqiyatli yuklab olindi!",  # NATIVE-READ
        'ru': 'Данные аккаунта успешно загружены!',  # NATIVE-READ
    },
    'Account was successfully created': {
        'en': 'Account was successfully created',
        'uz': 'Hisob muvaffaqiyatli yaratildi',  # NATIVE-READ
        'ru': 'Аккаунт был успешно создан',  # NATIVE-READ
    },
    'Active Subscriptions': {
        'en': 'Active Subscriptions',
        'uz': 'Faol obunalar',  # NATIVE-READ
        'ru': 'Активные подписки',  # NATIVE-READ
    },
    'Add New Address': {
        'en': 'Add New Address',
        'uz': "Yangi manzil qo'shish",  # NATIVE-READ
        'ru': 'Добавить новый адрес',  # NATIVE-READ
    },
    'Add Your First Address': {
        'en': 'Add Your First Address',
        'uz': "Birinchi manzilingizni qo'shing",  # NATIVE-READ
        'ru': 'Добавьте свой первый адрес',  # NATIVE-READ
    },
    'Add an extra layer of security by requiring SMS verification for login.': {
        'en': 'Add an extra layer of security by requiring SMS verification for login.',
        'uz': "Kirish uchun SMS tasdiqlashni talab qilib, qo'shimcha xavfsizlik qatlamini qo'shing.",  # NATIVE-READ
        'ru': 'Добавьте дополнительный уровень безопасности, требуя SMS-подтверждение для входа.',  # NATIVE-READ
    },
    'Add your delivery addresses to make ordering easier': {
        'en': 'Add your delivery addresses to make ordering easier',
        'uz': "Buyurtmani osonlashtirish uchun yetkazib berish manzillaringizni qo'shing",  # NATIVE-READ
        'ru': 'Добавьте адреса доставки, чтобы упростить заказ',  # NATIVE-READ
    },
    'Address Details': {
        'en': 'Address Details',
        'uz': 'Manzil tafsilotlari',  # NATIVE-READ
        'ru': 'Данные адреса',  # NATIVE-READ
    },
    'Address Summary': {
        'en': 'Address Summary',
        'uz': 'Manzil xulosasi',  # NATIVE-READ
        'ru': 'Сводка по адресу',  # NATIVE-READ
    },
    'Address Title': {
        'en': 'Address Title',
        'uz': 'Manzil nomi',  # NATIVE-READ
        'ru': 'Название адреса',  # NATIVE-READ
    },
    'Address deleted successfully!': {
        'en': 'Address deleted successfully!',
        'uz': "Manzil muvaffaqiyatli o'chirildi!",  # NATIVE-READ
        'ru': 'Адрес успешно удалён!',  # NATIVE-READ
    },
    'All Activity': {
        'en': 'All Activity',
        'uz': 'Barcha faoliyat',  # NATIVE-READ
        'ru': 'Вся активность',  # NATIVE-READ
    },
    'All Orders': {
        'en': 'All Orders',
        'uz': 'Barcha buyurtmalar',  # NATIVE-READ
        'ru': 'Все заказы',  # NATIVE-READ
    },
    'All Time': {
        'en': 'All Time',
        'uz': 'Har doim',  # NATIVE-READ
        'ru': 'Все время',  # NATIVE-READ
    },
    'Apartment': {
        'en': 'Apartment',
        'uz': 'Xonadon',  # NATIVE-READ
        'ru': 'Квартира',  # NATIVE-READ
    },
    'Apartment #': {
        'en': 'Apartment #',
        'uz': 'Xonadon raqami',  # NATIVE-READ
        'ru': 'Номер квартиры',  # NATIVE-READ
    },
    'Apartment/Floor': {
        'en': 'Apartment/Floor',
        'uz': 'Kvartira/Qavat',  # NATIVE-READ
        'ru': 'Квартира/Этаж',  # NATIVE-READ
    },
    'Applied automatically to every order': {
        'en': 'Applied automatically to every order',
        'uz': "Har bir buyurtmaga avtomatik qo'llanadi",  # NATIVE-READ
        'ru': 'Применяется к каждому заказу автоматически',  # NATIVE-READ
    },
    'Are you sure you want to delete this address?': {
        'en': 'Are you sure you want to delete this address?',
        'uz': "Ushbu manzilni o'chirib tashlamoqchimisiz?",  # NATIVE-READ
        'ru': 'Вы уверены, что хотите удалить этот адрес?',  # NATIVE-READ
    },
    'Auto-Applied': {
        'en': 'Auto-Applied',
        'uz': "Avtomatik qo'llanadi",  # NATIVE-READ
        'ru': 'Применяется автоматически',  # NATIVE-READ
    },
    'Auto-filled from map selection': {
        'en': 'Auto-filled from map selection',
        'uz': "Xaritadan tanlangan joy bo'yicha avtomatik to'ldirildi",  # NATIVE-READ
        'ru': 'Заполнено автоматически по выбранной на карте точке',  # NATIVE-READ
    },
    'Available Rewards': {
        'en': 'Available Rewards',
        'uz': 'Mavjud mukofotlar',  # NATIVE-READ
        'ru': 'Доступные награды',  # NATIVE-READ
    },
    'Birthday Bonus': {
        'en': 'Birthday Bonus',
        'uz': "Tug'ilgan kun bonusi",  # NATIVE-READ
        'ru': 'Бонус на день рождения',  # NATIVE-READ
    },
    'Bonus: 3 Orders/Month': {
        'en': 'Bonus: 3 Orders/Month',
        'uz': 'Bonus: oyiga 3 ta buyurtma',  # NATIVE-READ
        'ru': 'Бонус: 3 заказа в месяц',  # NATIVE-READ
    },
    'Building': {
        'en': 'Building',
        'uz': 'Bino',  # NATIVE-READ
        'ru': 'Здание',  # NATIVE-READ
    },
    'Building #': {
        'en': 'Building #',
        'uz': 'Bino raqami',  # NATIVE-READ
        'ru': 'Номер здания',  # NATIVE-READ
    },
    'Business': {
        'en': 'Business',
        'uz': 'Biznes',  # NATIVE-READ
        'ru': 'Бизнес',  # NATIVE-READ
    },
    'Change Password': {
        'en': 'Change Password',
        'uz': "Parolni o'zgartirish",  # NATIVE-READ
        'ru': 'Изменить пароль',  # NATIVE-READ
    },
    'Click on the map to select your delivery location. You can drag the marker to adjust the position.': {
        'en': 'Click on the map to select your delivery location. You can drag the marker to adjust the position.',
        'uz': "Yetkazib berish joyini tanlash uchun xaritani bosing. Joylashuvni aniqlashtirish uchun belgini sudrab o'tkazishingiz mumkin.",  # NATIVE-READ
        'ru': 'Нажмите на карту, чтобы выбрать место доставки. Чтобы уточнить позицию, перетащите маркер.',  # NATIVE-READ
    },
    'Confirm & Save': {
        'en': 'Confirm & Save',
        'uz': 'Tasdiqlash va saqlash',  # NATIVE-READ
        'ru': 'Подтвердить и сохранить',  # NATIVE-READ
    },
    'Confirm New Password': {
        'en': 'Confirm New Password',
        'uz': 'Yangi parolni tasdiqlash',  # NATIVE-READ
        'ru': 'Подтвердите новый пароль',  # NATIVE-READ
    },
    'Confirm new password': {
        'en': 'Confirm new password',
        'uz': 'Yangi parolni tasdiqlang',  # NATIVE-READ
        'ru': 'Подтвердите новый пароль',  # NATIVE-READ
    },
    'Connect': {
        'en': 'Connect',
        'uz': 'Ulanish',  # NATIVE-READ
        'ru': 'Подключить',  # NATIVE-READ
    },
    'Connected': {
        'en': 'Connected',
        'uz': 'Ulandi',  # NATIVE-READ
        'ru': 'Подключено',  # NATIVE-READ
    },
    'Connected platforms': {
        'en': 'Connected platforms',
        'uz': 'Ulangan platformalar',  # NATIVE-READ
        'ru': 'Подключенные платформы',  # NATIVE-READ
    },
    'Contact Information': {
        'en': 'Contact Information',
        'uz': "Aloqa ma'lumotlari",  # NATIVE-READ
        'ru': 'Контактная информация',  # NATIVE-READ
    },
    'Contact information updated successfully!': {
        'en': 'Contact information updated successfully!',
        'uz': "Aloqa ma'lumotlari muvaffaqiyatli yangilandi!",  # NATIVE-READ
        'ru': 'Контактная информация успешно обновлена!',  # NATIVE-READ
    },
    'Copy Code': {
        'en': 'Copy Code',
        'uz': 'Kod nusxalash',  # NATIVE-READ
        'ru': 'Скопировать код',  # NATIVE-READ
    },
    'Current Password': {
        'en': 'Current Password',
        'uz': 'Joriy parol',  # NATIVE-READ
        'ru': 'Текущий пароль',  # NATIVE-READ
    },
    'Date of Birth': {
        'en': 'Date of Birth',
        'uz': "Tug'ilgan sana",  # NATIVE-READ
        'ru': 'Дата рождения',  # NATIVE-READ
    },
    'Default': {
        'en': 'Default',
        'uz': 'Standart',  # NATIVE-READ
        'ru': 'По умолчанию',  # NATIVE-READ
    },
    'Default address updated!': {
        'en': 'Default address updated!',
        'uz': 'Standart manzil yangilandi!',  # NATIVE-READ
        'ru': 'Адрес по умолчанию обновлен!',  # NATIVE-READ
    },
    'Delivery Address': {
        'en': 'Delivery Address',
        'uz': 'Yetkazib berish manzili',  # NATIVE-READ
        'ru': 'Адрес доставки',  # NATIVE-READ
    },
    'Delivery Instructions': {
        'en': 'Delivery Instructions',
        'uz': "Yetkazib berish bo'yicha ko'rsatmalar",  # NATIVE-READ
        'ru': 'Инструкции по доставке',  # NATIVE-READ
    },
    'Delivery Location': {
        'en': 'Delivery Location',
        'uz': 'Yetkazib berish joyi',  # NATIVE-READ
        'ru': 'Место доставки',  # NATIVE-READ
    },
    'Edit Profile': {
        'en': 'Edit Profile',
        'uz': 'Profilni tahrirlash',  # NATIVE-READ
        'ru': 'Редактировать профиль',  # NATIVE-READ
    },
    'Email Address': {
        'en': 'Email Address',
        'uz': 'Elektron pochta manzili',  # NATIVE-READ
        'ru': 'Адрес электронной почты',  # NATIVE-READ
    },
    'Email Verification': {
        'en': 'Email Verification',
        'uz': 'Elektron pochtani tasdiqlash',  # NATIVE-READ
        'ru': 'Подтверждение электронной почты',  # NATIVE-READ
    },
    'Email address cannot be changed. Contact support if needed.': {
        'en': 'Email address cannot be changed. Contact support if needed.',
        'uz': "Elektron pochta manzilini o'zgartirib bo'lmaydi. Kerak bo'lsa, yordam xizmati bilan bog'laning.",  # NATIVE-READ
        'ru': 'Адрес электронной почты нельзя изменить. Свяжитесь с поддержкой, если необходимо.',  # NATIVE-READ
    },
    'Enable 2FA': {
        'en': 'Enable 2FA',
        'uz': 'Ikki bosqichli autentifikatsiyani yoqish',  # NATIVE-READ
        'ru': 'Включить двухфакторную аутентификацию',  # NATIVE-READ
    },
    'Enter current password': {
        'en': 'Enter current password',
        'uz': 'Joriy parolni kiriting',  # NATIVE-READ
        'ru': 'Введите текущий пароль',  # NATIVE-READ
    },
    'Enter first name': {
        'en': 'Enter first name',
        'uz': 'Ismni kiriting',  # NATIVE-READ
        'ru': 'Введите имя',  # NATIVE-READ
    },
    'Enter last name': {
        'en': 'Enter last name',
        'uz': 'Familiyani kiriting',  # NATIVE-READ
        'ru': 'Введите фамилию',  # NATIVE-READ
    },
    'Enter new password': {
        'en': 'Enter new password',
        'uz': 'Yangi parolni kiriting',  # NATIVE-READ
        'ru': 'Введите новый пароль',  # NATIVE-READ
    },
    'Entrance': {
        'en': 'Entrance',
        'uz': 'Podyezd',  # NATIVE-READ
        'ru': 'Подъезд',  # NATIVE-READ
    },
    'Entrance #': {
        'en': 'Entrance #',
        'uz': 'Podyezd raqami',  # NATIVE-READ
        'ru': 'Номер подъезда',  # NATIVE-READ
    },
    'Est. delivery': {
        'en': 'Est. delivery',
        'uz': 'Taxminiy yetkazib berish',  # NATIVE-READ
        'ru': 'Ориентировочная доставка',  # NATIVE-READ
    },
    'Expires': {
        'en': 'Expires',
        'uz': 'Muddati tugaydi',  # NATIVE-READ
        'ru': 'Истекает',  # NATIVE-READ
    },
    'Export Data': {
        'en': 'Export Data',
        'uz': "Ma'lumotlarni eksport qilish",  # NATIVE-READ
        'ru': 'Экспорт данных',  # NATIVE-READ
    },
    'Failed to change password': {
        'en': 'Failed to change password',
        'uz': "Parolni o'zgartirib bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось изменить пароль',  # NATIVE-READ
    },
    'Failed to copy referral code': {
        'en': 'Failed to copy referral code',
        'uz': "Referal kodni nusxalab bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось скопировать реферальный код',  # NATIVE-READ
    },
    'Failed to delete address': {
        'en': 'Failed to delete address',
        'uz': "Manzilni o'chirib bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось удалить адрес',  # NATIVE-READ
    },
    'Failed to download account data. Please try again.': {
        'en': 'Failed to download account data. Please try again.',
        'uz': "Hisob ma'lumotlarini yuklab bo'lmadi. Iltimos, qaytadan urinib ko'ring.",  # NATIVE-READ
        'ru': 'Не удалось загрузить данные учетной записи. Пожалуйста, попробуйте снова.',  # NATIVE-READ
    },
    'Failed to generate referral code': {
        'en': 'Failed to generate referral code',
        'uz': "Referal kodni yaratib bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось сгенерировать реферальный код',  # NATIVE-READ
    },
    'Failed to load membership tiers': {
        'en': 'Failed to load membership tiers',
        'uz': "A'zolik darajalarini yuklab bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось загрузить уровни членства',  # NATIVE-READ
    },
    'Failed to load order details': {
        'en': 'Failed to load order details',
        'uz': "Buyurtma tafsilotlarini yuklab bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось загрузить детали заказа',  # NATIVE-READ
    },
    'Failed to load orders': {
        'en': 'Failed to load orders',
        'uz': "Buyurtmalarni yuklab bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось загрузить заказы',  # NATIVE-READ
    },
    'Failed to load orders. Please try again.': {
        'en': 'Failed to load orders. Please try again.',
        'uz': "Buyurtmalarni yuklab bo'lmadi. Iltimos, qaytadan urinib ko'ring.",  # NATIVE-READ
        'ru': 'Не удалось загрузить заказы. Пожалуйста, попробуйте снова.',  # NATIVE-READ
    },
    'Failed to load reward details': {
        'en': 'Failed to load reward details',
        'uz': "Mukofot tafsilotlarini yuklab bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось загрузить детали награды',  # NATIVE-READ
    },
    'Failed to load rewards': {
        'en': 'Failed to load rewards',
        'uz': "Mukofotlarni yuklab bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось загрузить награды',  # NATIVE-READ
    },
    'Failed to redeem reward': {
        'en': 'Failed to redeem reward',
        'uz': 'Mukofotni olish amalga oshmadi',  # NATIVE-READ
        'ru': 'Не удалось использовать награду',  # NATIVE-READ
    },
    'Failed to send verification email': {
        'en': 'Failed to send verification email',
        'uz': 'Tasdiqlash xati yuborilmadi',  # NATIVE-READ
        'ru': 'Не удалось отправить письмо для подтверждения',  # NATIVE-READ
    },
    'Failed to set default address': {
        'en': 'Failed to set default address',
        'uz': "Asosiy manzilni belgilab bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось установить адрес по умолчанию',  # NATIVE-READ
    },
    'Failed to update contact information': {
        'en': 'Failed to update contact information',
        'uz': "Kontakt ma'lumotlarini yangilab bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось обновить контактную информацию',  # NATIVE-READ
    },
    'Failed to update personal information': {
        'en': 'Failed to update personal information',
        'uz': "Shaxsiy ma'lumotlarni yangilab bo'lmadi",  # NATIVE-READ
        'ru': 'Не удалось обновить личные данные',  # NATIVE-READ
    },
    'Fair': {
        'en': 'Fair',
        'uz': "O'rtacha",  # NATIVE-READ
        'ru': 'Удовлетворительно',  # NATIVE-READ
    },
    'Female': {
        'en': 'Female',
        'uz': 'Ayol',  # NATIVE-READ
        'ru': 'Женский',  # NATIVE-READ
    },
    'Filter': {
        'en': 'Filter',
        'uz': 'Filtr',  # NATIVE-READ
        'ru': 'Фильтр',  # NATIVE-READ
    },
    'Floor #': {
        'en': 'Floor #',
        'uz': 'Qavat raqami',  # NATIVE-READ
        'ru': 'Номер этажа',  # NATIVE-READ
    },
    'Free Product': {
        'en': 'Free Product',
        'uz': 'Bepul mahsulot',  # NATIVE-READ
        'ru': 'Бесплатный товар',  # NATIVE-READ
    },
    'Friends Referred': {
        'en': 'Friends Referred',
        'uz': "Taklif qilingan do'stlar",  # NATIVE-READ
        'ru': 'Привлеченные друзья',  # NATIVE-READ
    },
    'Gender': {
        'en': 'Gender',
        'uz': 'Jins',  # NATIVE-READ
        'ru': 'Пол',  # NATIVE-READ
    },
    'Get My Referral Code': {
        'en': 'Get My Referral Code',
        'uz': 'Referal kodimni oling',  # NATIVE-READ
        'ru': 'Получить мой реферальный код',  # NATIVE-READ
    },
    'Gift Card': {
        'en': 'Gift Card',
        'uz': "Sovg'a kartasi",  # NATIVE-READ
        'ru': 'Подарочная карта',  # NATIVE-READ
    },
    'Good': {
        'en': 'Good',
        'uz': 'Yaxshi',  # NATIVE-READ
        'ru': 'Хорошо',  # NATIVE-READ
    },
    'Guaranteed until': {
        'en': 'Guaranteed until',
        'uz': 'Kafolat muddati:',  # NATIVE-READ
        'ru': 'Гарантировано до',  # NATIVE-READ
    },
    'Instructions': {
        'en': 'Instructions',
        'uz': "Ko'rsatmalar",  # NATIVE-READ
        'ru': 'Инструкции',  # NATIVE-READ
    },
    'Join Aqua Element Water Delivery': {
        'en': 'Join Aqua Element Water Delivery',
        'uz': "Aqua Element suv yetkazib berish xizmatiga qo'shiling",  # NATIVE-READ
        'ru': 'Присоединяйтесь к доставке воды Aqua Element',  # NATIVE-READ
    },
    'Landmark': {
        'en': 'Landmark',
        'uz': "Mo'ljal",  # NATIVE-READ
        'ru': 'Ориентир',  # NATIVE-READ
    },
    'Last 3 Months': {
        'en': 'Last 3 Months',
        'uz': 'Oxirgi 3 oy',  # NATIVE-READ
        'ru': 'Последние 3 месяца',  # NATIVE-READ
    },
    'Last 30 Days': {
        'en': 'Last 30 Days',
        'uz': 'Oxirgi 30 kun',  # NATIVE-READ
        'ru': 'Последние 30 дней',  # NATIVE-READ
    },
    'Last 7 Days': {
        'en': 'Last 7 Days',
        'uz': 'Oxirgi 7 kun',  # NATIVE-READ
        'ru': 'Последние 7 дней',  # NATIVE-READ
    },
    'Last Login': {
        'en': 'Last Login',
        'uz': 'Oxirgi kirish',  # NATIVE-READ
        'ru': 'Последний вход',  # NATIVE-READ
    },
    'Last Year': {
        'en': 'Last Year',
        'uz': "O'tgan yil",  # NATIVE-READ
        'ru': 'Прошлый год',  # NATIVE-READ
    },
    'Last login': {
        'en': 'Last login',
        'uz': 'Oxirgi kirish',  # NATIVE-READ
        'ru': 'Последний вход',  # NATIVE-READ
    },
    'Loading membership tiers...': {
        'en': 'Loading membership tiers...',
        'uz': "A'zolik darajalari yuklanmoqda...",  # NATIVE-READ
        'ru': 'Загрузка уровней членства...',  # NATIVE-READ
    },
    'Loading rewards...': {
        'en': 'Loading rewards...',
        'uz': 'Mukofotlar yuklanmoqda...',  # NATIVE-READ
        'ru': 'Загрузка наград...',  # NATIVE-READ
    },
    'Loading your orders...': {
        'en': 'Loading your orders...',
        'uz': 'Buyurtmalaringiz yuklanmoqda...',  # NATIVE-READ
        'ru': 'Загрузка ваших заказов...',  # NATIVE-READ
    },
    'Make Purchases': {
        'en': 'Make Purchases',
        'uz': 'Xarid qilish',  # NATIVE-READ
        'ru': 'Совершать покупки',  # NATIVE-READ
    },
    'Male': {
        'en': 'Male',
        'uz': 'Erkak',  # NATIVE-READ
        'ru': 'Мужчина',  # NATIVE-READ
    },
    'Manage All': {
        'en': 'Manage All',
        'uz': 'Hammasini boshqarish',  # NATIVE-READ
        'ru': 'Управлять всем',  # NATIVE-READ
    },
    'Manage your account, orders, and preferences from your unified dashboard.': {
        'en': 'Manage your account, orders, and preferences from your unified dashboard.',
        'uz': 'Hisobingiz, buyurtmalaringiz va sozlamalaringizni yagona boshqaruv panelidan boshqaring.',  # NATIVE-READ
        'ru': 'Управляйте аккаунтом, заказами и настройками из единой панели.',  # NATIVE-READ
    },
    'Member Since': {
        'en': 'Member Since',
        'uz': "Aʼzo bo'lgan vaqtidan",  # NATIVE-READ
        'ru': 'Участник с',  # NATIVE-READ
    },
    'Membership Tiers': {
        'en': 'Membership Tiers',
        'uz': 'Aʼzolik darajalari',  # NATIVE-READ
        'ru': 'Уровни членства',  # NATIVE-READ
    },
    'Month Streak': {
        'en': 'Month Streak',
        'uz': 'Oylik ketma-ketlik',  # NATIVE-READ
        'ru': 'Месяцев подряд',  # NATIVE-READ
    },
    'Nearby landmark': {
        'en': 'Nearby landmark',
        'uz': "Yaqin mo'ljal",  # NATIVE-READ
        'ru': 'Ближайший ориентир',  # NATIVE-READ
    },
    'Network error. Please try again.': {
        'en': 'Network error. Please try again.',
        'uz': "Tarmoq xatosi. Qayta urinib ko'ring.",  # NATIVE-READ
        'ru': 'Ошибка сети. Пожалуйста, попробуйте снова.',  # NATIVE-READ
    },
    'New Password': {
        'en': 'New Password',
        'uz': 'Yangi parol',  # NATIVE-READ
        'ru': 'Новый пароль',  # NATIVE-READ
    },
    'New passwords do not match': {
        'en': 'New passwords do not match',
        'uz': 'Yangi parollar mos kelmayapti',  # NATIVE-READ
        'ru': 'Новые пароли не совпадают',  # NATIVE-READ
    },
    'No addresses saved yet': {
        'en': 'No addresses saved yet',
        'uz': 'Hali manzillar saqlanmagan',  # NATIVE-READ
        'ru': 'Адреса еще не сохранены',  # NATIVE-READ
    },
    'No delivery address provided': {
        'en': 'No delivery address provided',
        'uz': "Yetkazib berish manzili ko'rsatilmagan",  # NATIVE-READ
        'ru': 'Адрес доставки не указан',  # NATIVE-READ
    },
    'No membership tiers available': {
        'en': 'No membership tiers available',
        'uz': "A'zolik darajalari mavjud emas",  # NATIVE-READ
        'ru': 'Уровни членства недоступны',  # NATIVE-READ
    },
    'No orders found': {
        'en': 'No orders found',
        'uz': 'Buyurtmalar topilmadi',  # NATIVE-READ
        'ru': 'Заказы не найдены',  # NATIVE-READ
    },
    'No orders yet': {
        'en': 'No orders yet',
        'uz': "Hali buyurtmalar yo'q",  # NATIVE-READ
        'ru': 'Пока нет заказов',  # NATIVE-READ
    },
    'No rewards available': {
        'en': 'No rewards available',
        'uz': 'Mukofotlar mavjud emas',  # NATIVE-READ
        'ru': 'Нет доступных наград',  # NATIVE-READ
    },
    'Order Date': {
        'en': 'Order Date',
        'uz': 'Buyurtma sanasi',  # NATIVE-READ
        'ru': 'Дата заказа',  # NATIVE-READ
    },
    'Order Details': {
        'en': 'Order Details',
        'uz': 'Buyurtma tafsilotlari',  # NATIVE-READ
        'ru': 'Детали заказа',  # NATIVE-READ
    },
    'Order Items': {
        'en': 'Order Items',
        'uz': 'Buyurtmadagi mahsulotlar',  # NATIVE-READ
        'ru': 'Товары в заказе',  # NATIVE-READ
    },
    'Order Status': {
        'en': 'Order Status',
        'uz': 'Buyurtma holati',  # NATIVE-READ
        'ru': 'Статус заказа',  # NATIVE-READ
    },
    'Order Summary': {
        'en': 'Order Summary',
        'uz': 'Buyurtma xulosasi',  # NATIVE-READ
        'ru': 'Сводка заказа',  # NATIVE-READ
    },
    'Order Tracking': {
        'en': 'Order Tracking',
        'uz': 'Buyurtma kuzatuvi',  # NATIVE-READ
        'ru': 'Отслеживание заказа',  # NATIVE-READ
    },
    'Order more to keep streak!': {
        'en': 'Order more to keep streak!',
        'uz': 'Ketma-ketlikni saqlash uchun yana buyurtma bering!',  # NATIVE-READ
        'ru': 'Закажите ещё, чтобы сохранить серию!',  # NATIVE-READ
    },
    'Order number, product name...': {
        'en': 'Order number, product name...',
        'uz': 'Buyurtma raqami, mahsulot nomi...',  # NATIVE-READ
        'ru': 'Номер заказа, название товара...',  # NATIVE-READ
    },
    'Password Protection': {
        'en': 'Password Protection',
        'uz': 'Parol bilan himoya',  # NATIVE-READ
        'ru': 'Защита паролем',  # NATIVE-READ
    },
    'Password changed successfully!': {
        'en': 'Password changed successfully!',
        'uz': "Parol muvaffaqiyatli o'zgartirildi!",  # NATIVE-READ
        'ru': 'Пароль успешно изменён!',  # NATIVE-READ
    },
    'Password is too weak. Please choose a stronger password.': {
        'en': 'Password is too weak. Please choose a stronger password.',
        'uz': 'Parol juda zaif. Iltimos, kuchliroq parol tanlang.',  # NATIVE-READ
        'ru': 'Пароль слишком слабый. Пожалуйста, выберите более надежный пароль.',  # NATIVE-READ
    },
    'Password must be at least 8 characters long': {
        'en': 'Password must be at least 8 characters long',
        'uz': "Parol kamida 8 ta belgidan iborat bo'lishi kerak",  # NATIVE-READ
        'ru': 'Пароль должен содержать не менее 8 символов',  # NATIVE-READ
    },
    'Password strength': {
        'en': 'Password strength',
        'uz': 'Parol kuchi',  # NATIVE-READ
        'ru': 'Надежность пароля',  # NATIVE-READ
    },
    'Personal Information': {
        'en': 'Personal Information',
        'uz': "Shaxsiy ma'lumotlar",  # NATIVE-READ
        'ru': 'Личная информация',  # NATIVE-READ
    },
    'Personal information updated successfully!': {
        'en': 'Personal information updated successfully!',
        'uz': "Shaxsiy ma'lumotlar muvaffaqiyatli yangilandi!",  # NATIVE-READ
        'ru': 'Личная информация успешно обновлена!',  # NATIVE-READ
    },
    'Personal information was updated': {
        'en': 'Personal information was updated',
        'uz': "Shaxsiy ma'lumotlar yangilandi",  # NATIVE-READ
        'ru': 'Личная информация обновлена',  # NATIVE-READ
    },
    'Phone Number': {
        'en': 'Phone Number',
        'uz': 'Telefon raqami',  # NATIVE-READ
        'ru': 'Номер телефона',  # NATIVE-READ
    },
    'Phone Verification': {
        'en': 'Phone Verification',
        'uz': 'Telefonni tasdiqlash',  # NATIVE-READ
        'ru': 'Подтверждение телефона',  # NATIVE-READ
    },
    'Place New Order': {
        'en': 'Place New Order',
        'uz': 'Yangi buyurtma berish',  # NATIVE-READ
        'ru': 'Сделать новый заказ',  # NATIVE-READ
    },
    'Placed on': {
        'en': 'Placed on',
        'uz': 'Joylashtirilgan',  # NATIVE-READ
        'ru': 'Размещено',  # NATIVE-READ
    },
    'Platform Usage': {
        'en': 'Platform Usage',
        'uz': 'Platformadan foydalanish',  # NATIVE-READ
        'ru': 'Использование платформы',  # NATIVE-READ
    },
    'Please verify your email address to access all features': {
        'en': 'Please verify your email address to access all features',
        'uz': 'Iltimos, barcha funksiyalardan foydalanish uchun emailingizni tasdiqlang',  # NATIVE-READ
        'ru': 'Пожалуйста, подтвердите свой адрес электронной почты, чтобы получить доступ ко всем функциям',  # NATIVE-READ
    },
    'Please verify your phone number for enhanced security': {
        'en': 'Please verify your phone number for enhanced security',
        'uz': 'Iltimos, xavfsizlikni oshirish uchun telefon raqamingizni tasdiqlang',  # NATIVE-READ
        'ru': 'Пожалуйста, подтвердите номер телефона для повышения безопасности',  # NATIVE-READ
    },
    'Preferences': {
        'en': 'Preferences',
        'uz': 'Sozlamalar',  # NATIVE-READ
        'ru': 'Настройки',  # NATIVE-READ
    },
    'Preferences saved successfully!': {
        'en': 'Preferences saved successfully!',
        'uz': 'Sozlamalar muvaffaqiyatli saqlandi!',  # NATIVE-READ
        'ru': 'Настройки успешно сохранены!',  # NATIVE-READ
    },
    'Preferred Language': {
        'en': 'Preferred Language',
        'uz': "Afzal ko'rilgan til",  # NATIVE-READ
        'ru': 'Предпочтительный язык',  # NATIVE-READ
    },
    'Preparing your account data for download...': {
        'en': 'Preparing your account data for download...',
        'uz': "Hisob ma'lumotlaringizni yuklab olish uchun tayyorlanmoqda...",  # NATIVE-READ
        'ru': 'Подготавливаем данные вашего аккаунта для скачивания...',  # NATIVE-READ
    },
    'Profile Updated': {
        'en': 'Profile Updated',
        'uz': 'Profil yangilandi',  # NATIVE-READ
        'ru': 'Профиль обновлен',  # NATIVE-READ
    },
    'Profile updated': {
        'en': 'Profile updated',
        'uz': 'Profil yangilandi',  # NATIVE-READ
        'ru': 'Профиль обновлен',  # NATIVE-READ
    },
    'Quick Actions': {
        'en': 'Quick Actions',
        'uz': 'Tezkor amallar',  # NATIVE-READ
        'ru': 'Быстрые действия',  # NATIVE-READ
    },
    'Quick Select Title': {
        'en': 'Quick Select Title',
        'uz': 'Sarlavhani tez tanlash',  # NATIVE-READ
        'ru': 'Быстрый выбор названия',  # NATIVE-READ
    },
    'Receive SMS notifications about deliveries': {
        'en': 'Receive SMS notifications about deliveries',
        'uz': 'Yetkazib berish haqida SMS xabarnomalarini oling',  # NATIVE-READ
        'ru': 'Получать SMS-уведомления о доставках',  # NATIVE-READ
    },
    'Receive email notifications about orders': {
        'en': 'Receive email notifications about orders',
        'uz': 'Buyurtmalar haqida email xabarnomalarini oling',  # NATIVE-READ
        'ru': 'Получать email-уведомления о заказах',  # NATIVE-READ
    },
    'Receive promotional emails and offers': {
        'en': 'Receive promotional emails and offers',
        'uz': 'Reklama email va takliflarni oling',  # NATIVE-READ
        'ru': 'Получать рекламные письма и предложения',  # NATIVE-READ
    },
    'Recent Account Activity': {
        'en': 'Recent Account Activity',
        'uz': "Hisobdagi so'nggi faoliyat",  # NATIVE-READ
        'ru': 'Последняя активность аккаунта',  # NATIVE-READ
    },
    'Recent Activity': {
        'en': 'Recent Activity',
        'uz': "So'nggi faoliyat",  # NATIVE-READ
        'ru': 'Последняя активность',  # NATIVE-READ
    },
    'Redeem': {
        'en': 'Redeem',
        'uz': 'Foydalanish',  # NATIVE-READ
        'ru': 'Использовать',  # NATIVE-READ
    },
    'Refer Friends': {
        'en': 'Refer Friends',
        'uz': "Do'stlarni taklif qilish",  # NATIVE-READ
        'ru': 'Пригласить друзей',  # NATIVE-READ
    },
    'Referral code copied to clipboard!': {
        'en': 'Referral code copied to clipboard!',
        'uz': 'Referal kod xotiraga nusxalandi!',  # NATIVE-READ
        'ru': 'Реферальный код скопирован в буфер обмена!',  # NATIVE-READ
    },
    'Registration Source': {
        'en': 'Registration Source',
        'uz': "Ro'yxatdan o'tish manbai",  # NATIVE-READ
        'ru': 'Источник регистрации',  # NATIVE-READ
    },
    'Reward redeemed successfully!': {
        'en': 'Reward redeemed successfully!',
        'uz': 'Mukofot muvaffaqiyatli foydalanildi!',  # NATIVE-READ
        'ru': 'Награда успешно использована!',  # NATIVE-READ
    },
    'SKU': {
        'en': 'SKU',
        'uz': 'SKU',  # NATIVE-READ
        'ru': 'Артикул',  # NATIVE-READ
    },
    'SMS Authentication': {
        'en': 'SMS Authentication',
        'uz': 'SMS autentifikatsiya',  # NATIVE-READ
        'ru': 'SMS-аутентификация',  # NATIVE-READ
    },
    'Save Address': {
        'en': 'Save Address',
        'uz': 'Manzilni saqlash',  # NATIVE-READ
        'ru': 'Сохранить адрес',  # NATIVE-READ
    },
    'Save Changes': {
        'en': 'Save Changes',
        'uz': "O'zgarishlarni saqlash",  # NATIVE-READ
        'ru': 'Сохранить изменения',  # NATIVE-READ
    },
    'Save Preferences': {
        'en': 'Save Preferences',
        'uz': 'Afzalliklarni saqlash',  # NATIVE-READ
        'ru': 'Сохранить предпочтения',  # NATIVE-READ
    },
    'Save Security Settings': {
        'en': 'Save Security Settings',
        'uz': 'Xavfsizlik sozlamalarini saqlash',  # NATIVE-READ
        'ru': 'Сохранить настройки безопасности',  # NATIVE-READ
    },
    'Saved Addresses': {
        'en': 'Saved Addresses',
        'uz': 'Saqlangan manzillar',  # NATIVE-READ
        'ru': 'Сохраненные адреса',  # NATIVE-READ
    },
    'Search Orders': {
        'en': 'Search Orders',
        'uz': 'Buyurtmalarni qidirish',  # NATIVE-READ
        'ru': 'Поиск заказов',  # NATIVE-READ
    },
    'Search for an address...': {
        'en': 'Search for an address...',
        'uz': 'Manzilni qidiring...',  # NATIVE-READ
        'ru': 'Найдите адрес...',  # NATIVE-READ
    },
    'Security Overview': {
        'en': 'Security Overview',
        'uz': 'Xavfsizlikga umumiy nazar',  # NATIVE-READ
        'ru': 'Обзор безопасности',  # NATIVE-READ
    },
    'Security Settings': {
        'en': 'Security Settings',
        'uz': 'Xavfsizlik sozlamalari',  # NATIVE-READ
        'ru': 'Настройки безопасности',  # NATIVE-READ
    },
    'Security settings saved successfully!': {
        'en': 'Security settings saved successfully!',
        'uz': 'Xavfsizlik sozlamalari muvaffaqiyatli saqlandi!',  # NATIVE-READ
        'ru': 'Настройки безопасности успешно сохранены!',  # NATIVE-READ
    },
    'Select District': {
        'en': 'Select District',
        'uz': 'Tumanni tanlang',  # NATIVE-READ
        'ru': 'Выберите район',  # NATIVE-READ
    },
    'Select Gender': {
        'en': 'Select Gender',
        'uz': 'Jinsni tanlang',  # NATIVE-READ
        'ru': 'Выберите пол',  # NATIVE-READ
    },
    'Select Location': {
        'en': 'Select Location',
        'uz': 'Joylashuvni tanlang',  # NATIVE-READ
        'ru': 'Выберите местоположение',  # NATIVE-READ
    },
    'Select Your Location': {
        'en': 'Select Your Location',
        'uz': 'Joylashuvingizni tanlang',  # NATIVE-READ
        'ru': 'Выберите ваше местоположение',  # NATIVE-READ
    },
    'Send email notifications for new logins': {
        'en': 'Send email notifications for new logins',
        'uz': 'Yangi kirishlar uchun email xabarnoma yuborish',  # NATIVE-READ
        'ru': 'Отправлять уведомления по email о новых входах',  # NATIVE-READ
    },
    'Send email notifications for password changes': {
        'en': 'Send email notifications for password changes',
        'uz': "Parol o'zgarishlari uchun email xabarnoma yuborish",  # NATIVE-READ
        'ru': 'Отправлять уведомления по email об изменении пароля',  # NATIVE-READ
    },
    'Set Default': {
        'en': 'Set Default',
        'uz': 'Standart qilib belgilash',  # NATIVE-READ
        'ru': 'Установить по умолчанию',  # NATIVE-READ
    },
    'Set as default address': {
        'en': 'Set as default address',
        'uz': 'Standart manzil sifatida belgilash',  # NATIVE-READ
        'ru': 'Установить как адрес по умолчанию',  # NATIVE-READ
    },
    'Share this code with friends': {
        'en': 'Share this code with friends',
        'uz': "Ushbu kodni do'stlaringiz bilan ulashing",  # NATIVE-READ
        'ru': 'Поделитесь этим кодом с друзьями',  # NATIVE-READ
    },
    'Shop Products': {
        'en': 'Shop Products',
        'uz': 'Mahsulotlarni xarid qilish',  # NATIVE-READ
        'ru': 'Товары магазина',  # NATIVE-READ
    },
    'Show passwords': {
        'en': 'Show passwords',
        'uz': "Parollarni ko'rsatish",  # NATIVE-READ
        'ru': 'Показать пароли',  # NATIVE-READ
    },
    'Special instructions for delivery (e.g., ring doorbell, leave at door, etc.)': {
        'en': 'Special instructions for delivery (e.g., ring doorbell, leave at door, etc.)',
        'uz': "Yetkazib berish bo'yicha maxsus ko'rsatmalar (masalan, qo'ng'iroq qiling, eshik oldiga qoldiring va h.k.)",  # NATIVE-READ
        'ru': 'Особые указания по доставке (например, позвонить в дверь, оставить у двери и т. д.)',  # NATIVE-READ
    },
    'Start Shopping': {
        'en': 'Start Shopping',
        'uz': 'Xarid qilishni boshlang',  # NATIVE-READ
        'ru': 'Начать покупки',  # NATIVE-READ
    },
    'Start shopping to see your orders here': {
        'en': 'Start shopping to see your orders here',
        'uz': "Buyurtmalaringizni bu yerda ko'rish uchun xarid qilishni boshlang",  # NATIVE-READ
        'ru': 'Начните покупки, чтобы увидеть свои заказы здесь',  # NATIVE-READ
    },
    'Status Secured': {
        'en': 'Status Secured',
        'uz': 'Maqom saqlab qolindi',  # NATIVE-READ
        'ru': 'Статус сохранён',  # NATIVE-READ
    },
    'Street': {
        'en': 'Street',
        'uz': "Ko'cha",  # NATIVE-READ
        'ru': 'Улица',  # NATIVE-READ
    },
    'Street name': {
        'en': 'Street name',
        'uz': "Ko'cha nomi",  # NATIVE-READ
        'ru': 'Название улицы',  # NATIVE-READ
    },
    'Strong': {
        'en': 'Strong',
        'uz': 'Kuchli',  # NATIVE-READ
        'ru': 'Сильный',  # NATIVE-READ
    },
    'Successful login from web browser': {
        'en': 'Successful login from web browser',
        'uz': 'Veb-brauzer orqali muvaffaqiyatli kirildi',  # NATIVE-READ
        'ru': 'Успешный вход через веб-браузер',  # NATIVE-READ
    },
    'Sync Error': {
        'en': 'Sync Error',
        'uz': 'Sinxronizatsiya xatosi',  # NATIVE-READ
        'ru': 'Ошибка синхронизации',  # NATIVE-READ
    },
    'Synchronized': {
        'en': 'Synchronized',
        'uz': 'Sinxronlashtirildi',  # NATIVE-READ
        'ru': 'Синхронизировано',  # NATIVE-READ
    },
    'Syncing...': {
        'en': 'Syncing...',
        'uz': 'Sinxronizatsiya qilinmoqda...',  # NATIVE-READ
        'ru': 'Синхронизация...',  # NATIVE-READ
    },
    'Tax': {
        'en': 'Tax',
        'uz': 'Soliq',  # NATIVE-READ
        'ru': 'Налог',  # NATIVE-READ
    },
    'Telegram Bot': {
        'en': 'Telegram Bot',
        'uz': 'Telegram bot',  # NATIVE-READ
        'ru': 'Телеграм-бот',  # NATIVE-READ
    },
    'This is a business address': {
        'en': 'This is a business address',
        'uz': 'Bu ish manzili',  # NATIVE-READ
        'ru': 'Это рабочий адрес',  # NATIVE-READ
    },
    'Time Period': {
        'en': 'Time Period',
        'uz': "Vaqt oralig'i",  # NATIVE-READ
        'ru': 'Период времени',  # NATIVE-READ
    },
    'Total Orders': {
        'en': 'Total Orders',
        'uz': 'Jami buyurtmalar',  # NATIVE-READ
        'ru': 'Всего заказов',  # NATIVE-READ
    },
    'Track Package': {
        'en': 'Track Package',
        'uz': 'Posilkani kuzatish',  # NATIVE-READ
        'ru': 'Отслеживать посылку',  # NATIVE-READ
    },
    'Tracking Number': {
        'en': 'Tracking Number',
        'uz': 'Kuzatuv raqami',  # NATIVE-READ
        'ru': 'Номер отслеживания',  # NATIVE-READ
    },
    'Two-Factor Authentication': {
        'en': 'Two-Factor Authentication',
        'uz': 'Ikki bosqichli autentifikatsiya',  # NATIVE-READ
        'ru': 'Двухфакторная аутентификация',  # NATIVE-READ
    },
    'Two-factor authentication setup coming soon!': {
        'en': 'Two-factor authentication setup coming soon!',
        'uz': "Ikki bosqichli autentifikatsiya sozlamasi tez orada qo'shiladi!",  # NATIVE-READ
        'ru': 'Настройка двухфакторной аутентификации скоро появится!',  # NATIVE-READ
    },
    'Update Contact Info': {
        'en': 'Update Contact Info',
        'uz': "Aloqa ma'lumotlarini yangilash",  # NATIVE-READ
        'ru': 'Обновить контактную информацию',  # NATIVE-READ
    },
    'Use My Location': {
        'en': 'Use My Location',
        'uz': 'Mening joylashuvimdan foydalanish',  # NATIVE-READ
        'ru': 'Использовать моё местоположение',  # NATIVE-READ
    },
    'Use my referral code': {
        'en': 'Use my referral code',
        'uz': 'Mening referal kodimdan foydalaning',  # NATIVE-READ
        'ru': 'Используйте мой реферальный код',  # NATIVE-READ
    },
    'Verification email sent! Please check your inbox.': {
        'en': 'Verification email sent! Please check your inbox.',
        'uz': 'Tasdiqlash xati yuborildi! Iltimos, pochtangizni tekshiring.',  # NATIVE-READ
        'ru': 'Письмо с подтверждением отправлено! Пожалуйста, проверьте вашу почту.',  # NATIVE-READ
    },
    'Verify Phone First': {
        'en': 'Verify Phone First',
        'uz': 'Avval telefonni tasdiqlang',  # NATIVE-READ
        'ru': 'Сначала подтвердите телефон',  # NATIVE-READ
    },
    'Very Strong': {
        'en': 'Very Strong',
        'uz': 'Juda kuchli',  # NATIVE-READ
        'ru': 'Очень сильный',  # NATIVE-READ
    },
    'Weak': {
        'en': 'Weak',
        'uz': 'Kuchsiz',  # NATIVE-READ
        'ru': 'Слабый',  # NATIVE-READ
    },
    'Web App': {
        'en': 'Web App',
        'uz': 'Veb ilova',  # NATIVE-READ
        'ru': 'Веб-приложение',  # NATIVE-READ
    },
    'Welcome back': {
        'en': 'Welcome back',
        'uz': 'Xush kelibsiz',  # NATIVE-READ
        'ru': 'С возвращением',  # NATIVE-READ
    },
    'Work': {
        'en': 'Work',
        'uz': 'Ish',  # NATIVE-READ
        'ru': 'Работа',  # NATIVE-READ
    },
    'Would you like to verify your new phone number now?': {
        'en': 'Would you like to verify your new phone number now?',
        'uz': 'Yangi telefon raqamingizni hozir tasdiqlamoqchimisiz?',  # NATIVE-READ
        'ru': 'Хотите подтвердить свой новый номер телефона сейчас?',  # NATIVE-READ
    },
    'Write Reviews': {
        'en': 'Write Reviews',
        'uz': 'Sharh yozish',  # NATIVE-READ
        'ru': 'Написать отзывы',  # NATIVE-READ
    },
    'You havent placed any orders yet or no orders match your filters': {
        'en': "You haven't placed any orders yet or no orders match your filters",
        'uz': 'Siz hali buyurtma qilmagansiz yoki hech qanday buyurtma filtrlaringizga mos kelmaydi',  # NATIVE-READ
        'ru': 'Вы еще не сделали заказ или ни один заказ не соответствует вашим фильтрам',  # NATIVE-READ
    },
    'You need to verify your phone number before enabling 2FA. Go to phone verification?': {
        'en': 'You need to verify your phone number before enabling 2FA. Go to phone verification?',
        'uz': "Ikki faktorli autentifikatsiyani yoqishdan oldin telefon raqamingizni tasdiqlashingiz kerak. Telefonni tasdiqlashga o'tasizmi?",  # NATIVE-READ
        'ru': 'Вам нужно подтвердить свой номер телефона, прежде чем включить двухфакторную аутентификацию. Перейти к подтверждению номера?',  # NATIVE-READ
    },
    'Your Referral Code': {
        'en': 'Your Referral Code',
        'uz': 'Sizning referal kodingiz',  # NATIVE-READ
        'ru': 'Ваш реферальный код',  # NATIVE-READ
    },
    'Your address will be saved with the location you selected on the map. Make sure the pin was placed correctly.': {
        'en': 'Your address will be saved with the location you selected on the map. Make sure the pin was placed correctly.',
        'uz': "Manzilingiz xaritada tanlangan joylashuv bilan saqlanadi. Belgi to'g'ri qo'yilganiga ishonch hosil qiling.",  # NATIVE-READ
        'ru': 'Адрес будет сохранён с точкой, выбранной на карте. Убедитесь, что метка поставлена верно.',  # NATIVE-READ
    },
    'and': {
        'en': 'and',
        'uz': 'va',  # NATIVE-READ
        'ru': 'и',  # NATIVE-READ
    },
    'e.g., Home, Office, etc.': {
        'en': 'e.g., Home, Office, etc.',
        'uz': 'masalan, Uy, Ofis va boshqalar',  # NATIVE-READ
        'ru': 'например, Дом, Офис и т.д.',  # NATIVE-READ
    },
    'more items': {
        'en': 'more items',
        'uz': "ko'proq mahsulot",  # NATIVE-READ
        'ru': 'больше товаров',  # NATIVE-READ
    },
    'this month': {
        'en': 'this month',
        'uz': 'shu oyda',  # NATIVE-READ
        'ru': 'за этот месяц',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(CABINET_PAGE_TRANSLATIONS)


# Step 4 Task 20a (D25): the checkout's delivery-window words. Only the word is stored; checkout.js adds the times from
# its own window table, so the bounds live in one place. The uz/ru words are the `ui.orders.window_*` ones.
CHECKOUT_WINDOW_TRANSLATIONS = {
    'web.checkout.window_morning': {
        'en': 'Morning',
        'uz': 'Ertalab',  # NATIVE-READ
        'ru': 'Утро',  # NATIVE-READ
    },
    'web.checkout.window_afternoon': {
        'en': 'Afternoon',
        'uz': 'Kunduzi',  # NATIVE-READ
        'ru': 'День',  # NATIVE-READ
    },
    'web.checkout.window_evening': {
        'en': 'Evening',
        'uz': 'Kechqurun',  # NATIVE-READ
        'ru': 'Вечер',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(CHECKOUT_WINDOW_TRANSLATIONS)


# Step 4 final fix wave, part 1 (M4): a second cash rescue of the same Asl belgisi-cancelled order (the bot and the
# website both offer it) answers 409 with this sentence; the website shows it under the rescue, the bot as its alert.
CASH_RESCUE_ONCE_TRANSLATIONS = {
    'api.orders.cash_rescue.already_placed': {
        'en': "This order has already been placed for cash payment. You'll find it in My orders.",
        'uz': "Bu buyurtma naqd to'lov bilan allaqachon rasmiylashtirilgan. Uni «Buyurtmalarim» bo'limidan topasiz.",  # NATIVE-READ
        'ru': 'Этот заказ уже оформлен с оплатой наличными. Он есть в разделе «Мои заказы».',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(CASH_RESCUE_ONCE_TRANSLATIONS)


# Step 4 final fix wave, part 2 (subscriptions). S1: a slot write that takes delivery days away from a daily
# subscription tells it which days stop (bot `schedule_change.days_removed`; the email has the same paragraph). S3: a
# daily schedule that does not deliver all week names its days ("Every day (Mon–Sat)", `{days}` from
# `display_labels.weekday_span`, the short weekday names in brackets). S4: the bot's Change address names the current
# address instead of offering it.
SUBSCRIPTION_FINAL_FIX_TRANSLATIONS = {
    'telegram.customer_notice.schedule_change.days_removed': {
        'en': 'Days without delivery from now on: {days}. Your daily deliveries continue on the other days. You can '
              'pause or change your subscription at any time.',
        'uz': 'Endi yetkazib berilmaydigan kunlar: {days}. Kundalik yetkazib berishlaringiz qolgan kunlarda davom '
              "etadi. Obunani istalgan vaqtda to'xtatib turish yoki o'zgartirish mumkin.",  # NATIVE-READ
        'ru': 'Дни, когда доставки больше не будет: {days}. Ежедневные доставки продолжатся в остальные дни. '
              'Подписку можно приостановить или изменить в любое время.',  # NATIVE-READ
    },
    'api.subscriptions.page.cadence.daily_on_days': {
        'en': 'Every day ({days})',
        'uz': 'Har kuni ({days})',  # NATIVE-READ
        'ru': 'Каждый день ({days})',  # NATIVE-READ
    },
    'telegram.subscription.current_address': {
        'en': '📍 Current address: {address}',
        'uz': '📍 Joriy manzil: {address}',  # NATIVE-READ
        'ru': '📍 Текущий адрес: {address}',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(SUBSCRIPTION_FINAL_FIX_TRANSLATIONS)


# Step 4 final fix wave, part 3 (E1). Reorder is a published customer action (`customer_actions.reorder`, the one
# reorder rule R8): its label is the one word the My orders card, the order modal and the bot draw, and its refusal is
# what POST /cart/fill-from-order/<id> answers a stale button for an order the rule refuses (a subscription's
# delivery, or nothing to copy). The label's uz/ru are the retired `telegram.order.reorder` / 'Reorder' copy without
# its emoji (already read); the refusal is new.
REORDER_ACTION_TRANSLATIONS = {
    'api.orders.actions.reorder.label': {'en': 'Reorder', 'uz': 'Qayta buyurtma berish', 'ru': 'Повторить заказ'},
    'api.orders.actions.reorder.refusal': {
        'en': "This order can't be repeated. To order more, choose products from our catalog.",
        'uz': "Bu buyurtmani takrorlab bo'lmaydi. Yana buyurtma berish uchun katalogimizdan mahsulot tanlang.",  # NATIVE-READ
        'ru': 'Этот заказ нельзя повторить. Чтобы заказать ещё, выберите товары в нашем каталоге.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(REORDER_ACTION_TRANSLATIONS)


# Step 4 live-drive fix D7. A Skip pressed on an order that can no longer be removed (a tab or a chat card left open
# after the delivery was skipped) is refused in skip words, not with the cancel sentence. The backend chooses the words
# once (`customer_order_actions.cancel_refusal_copy`) and publishes their id as `refusal_copy`: the website shows
# `api.orders.<id>` (the cancel route's `message`), the bot `telegram.orders.<id>`. Same tone and next step as each
# family's `cancel_refused.not_cancellable`.
ORDER_SKIP_REFUSAL_TRANSLATIONS = {
    'api.orders.skip_refused.not_skippable': {
        'en': 'This delivery can no longer be skipped. If you have a question about it, '
              'message us in our Telegram bot: {bot_url}',
        'uz': "Bu yetkazishni endi o'tkazib yuborib bo'lmaydi. Savolingiz bo'lsa, "
              'Telegram botimizga yozing: {bot_url}',  # NATIVE-READ
        'ru': 'Эту доставку больше нельзя пропустить. Если у вас есть вопрос, '
              'напишите нам в Telegram-бот: {bot_url}',  # NATIVE-READ
    },
    'telegram.orders.skip_refused.not_skippable': {
        'en': 'This delivery can no longer be skipped. '
              'If you have a question about it, write to us here in the chat.',
        'uz': "Bu yetkazishni endi o'tkazib yuborib bo'lmaydi. Savolingiz bo'lsa, shu chatda bizga yozing.",  # NATIVE-READ
        'ru': 'Эту доставку больше нельзя пропустить. '
              'Если у вас есть вопрос, напишите нам здесь, в этом чате.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(ORDER_SKIP_REFUSAL_TRANSLATIONS)


# Honest-ETA Phase 1 (spec 2026-11-03 §4.8). What the customer is told once the driver is on the way, for the fields
# `DeliveryEtaService.customer_eta` finishes: the minutes left and the "by" time on the Tashkent clock, or "any minute"
# once the "by" time has passed, then where the minutes came from when Google's traffic gave them. `shared/eta_copy.py`
# is the one place that picks which of these lines is said. The backend's in-transit message ends with them
# (`eta_line`); the delivery-update email and the customer bot's Track say the same lines. Two lines are
# the Track screen's alone (`track_lines`): "On the way" while the driver is out and nothing is promised (Google is
# down, say), and "Arrived at your address" once the driver tapped arrived. They carry no emoji (the
# bot puts the stage's marker before the first line) and none of the characters legacy Markdown reads. No line names
# the driver, so `_strip_driver_info_from_delivery_message` keeps every one.
HONEST_ETA_TRANSLATIONS = {
    'telegram.orders.eta_on_the_way': {
        'en': 'Arriving within about {minutes} min (by {time})',
        'uz': 'Taxminan {minutes} daqiqa ichida yetib keladi ({time} gacha)',  # NATIVE-READ
        'ru': 'Прибудет в течение примерно {minutes} мин (до {time})',  # NATIVE-READ
    },
    'telegram.orders.eta_arriving_now': {
        'en': 'Arriving any minute',
        'uz': 'Bir necha daqiqada yetib keladi',  # NATIVE-READ
        'ru': 'Прибудет с минуты на минуту',  # NATIVE-READ
    },
    'telegram.orders.eta_google_attribution': {
        'en': 'Live traffic: Google Maps',
        'uz': 'Jonli tirbandlik: Google Maps',  # NATIVE-READ
        'ru': 'Пробки: Google Maps',  # NATIVE-READ
    },
    'telegram.orders.eta_on_the_way_no_time': {
        'en': 'On the way',
        'uz': "Yo'lda",  # NATIVE-READ
        'ru': 'В пути',  # NATIVE-READ
    },
    'telegram.orders.eta_arrived': {
        'en': 'Arrived at your address',
        'uz': 'Manzilingizga yetib keldi',  # NATIVE-READ
        'ru': 'Доставка прибыла по вашему адресу',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(HONEST_ETA_TRANSLATIONS)


# Honest-ETA Phase 1 (spec 2026-11-03 §4.13, §5). The landing page promised what the business does not offer. The
# footer said "Delivery: 24/7"; it lived only in the database until now, so no seed run could ever replace it; it ships
# from here and says "every day", naming no hours. The old call to action (`landing.cta.description`, "within 2 hours" on
# dev, "our own dedicated delivery fleet" on prod) is read by no page since the home redesign (its lead is
# web.home.how.lead) and was deleted (review home-10). The loyalty tiers promise no support level, manager or early access
# (owner, 2026-11-13: no claim the business does not make), so tiers 1-3 carry no `benefit1` row at all.
HONEST_ETA_PUBLIC_COPY = {
    'landing.footer.delivery_hours': {
        'en': 'Delivery: every day',
        'uz': 'Yetkazib berish: har kuni',  # NATIVE-READ
        'ru': 'Доставка: каждый день',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(HONEST_ETA_PUBLIC_COPY)

# The public offer block (plan 2026-11-12, "live price and same-day delivery visibility"). No value here may hold a
# price figure (R1): the figure is filled in from the product at render time.
OFFER_BLOCK_TRANSLATIONS = {
    'landing.offer.price_line': {
        'en': '{name}, {size} — price {price} (UZS).',
        'uz': '{name}, {size} — narxi {price}.',  # NATIVE-READ
        'ru': '{name}, {size} — цена {price}.',  # NATIVE-READ
    },
    # The price line of a product that records no volume: no size is printed (owner, 2026-11-15, the trade size is
    # never shown), so it drops the size ("{name}, {name}" would name the product twice).
    'landing.offer.price_line_no_size': {
        'en': '{name} — price {price} (UZS).',
        'uz': '{name} — narxi {price}.',
        'ru': '{name} — цена {price}.',
    },
    'landing.offer.heading': {
        'en': 'Aqua Element: price and delivery — normally same day or next day',
        'uz': 'Aqua Element: narx va yetkazib berish — odatda shu kuni yoki ertasiga',  # NATIVE-READ
        'ru': 'Aqua Element: цена и доставка — как правило, в день заказа или на следующий день',  # NATIVE-READ
    },
    'landing.offer.list_price': {
        'en': 'Was {price}.',
        'uz': 'Avvalgi narxi {price}.',  # NATIVE-READ
        'ru': 'Прежняя цена {price}.',  # NATIVE-READ
    },
    # `{size}` is the product's label: its volume, or its name when it records no volume.
    'landing.offer.smallest_order': {
        'en': 'Smallest order: {qty} × {size} = {total}.',
        'uz': 'Eng kichik buyurtma: {qty} ta {size} — jami {total}.',  # NATIVE-READ
        'ru': 'Минимальный заказ: {qty} × {size} = {total}.',  # NATIVE-READ
    },
    'landing.offer.no_deposit': {
        'en': 'No deposit for the returnable bottle: the courier collects the empty at your next delivery.',
        'uz': 'Qaytariladigan idish uchun garov puli yo‘q: bo‘sh idishni kuryer keyingi yetkazib berishda almashtirib oladi.',  # NATIVE-READ
        'ru': 'Залога за возвратную бутыль нет: пустую бутыль курьер заберёт при следующей доставке.',  # NATIVE-READ
    },
    'landing.offer.upcoming_price': {
        'en': 'From {date}: {price}.',
        'uz': '{date}dan boshlab: {price}.',  # NATIVE-READ
        'ru': 'С {date}: {price}.',  # NATIVE-READ
    },
    'landing.offer.free_delivery': {
        'en': 'Delivery is free.',
        'uz': 'Yetkazib berish bepul.',  # NATIVE-READ
        'ru': 'Доставка бесплатная.',  # NATIVE-READ
    },
    'landing.offer.delivery_fee': {
        'en': 'Delivery costs {fee}.',
        'uz': 'Yetkazib berish narxi: {fee}.',  # NATIVE-READ
        'ru': 'Стоимость доставки: {fee}.',  # NATIVE-READ
    },
    'landing.offer.every_day': {
        'en': 'We deliver every day, Sunday included.',
        'uz': 'Har kuni yetkazamiz, yakshanba kuni ham.',  # NATIVE-READ
        'ru': 'Доставляем каждый день, включая воскресенье.',  # NATIVE-READ
    },
    'landing.offer.as_of': {
        'en': 'Prices as of {date}.',
        'uz': 'Narxlar {date} holatiga ko‘ra.',  # NATIVE-READ
        'ru': 'Цены указаны на {date}.',  # NATIVE-READ
    },
    'landing.offer.price_label': {
        'en': 'Price:',
        'uz': 'Narxi:',  # NATIVE-READ
        'ru': 'Цена:',  # NATIVE-READ
    },
    'landing.offer.title_home': {
        'en': 'Aqua Element — artesian drinking water delivered across Tashkent',
        'uz': 'Aqua Element — kuler uchun artezian ichimlik suvi, Toshkent bo‘ylab yetkazib berish',  # NATIVE-READ
        'ru': 'Aqua Element — артезианская питьевая вода с доставкой по Ташкенту',  # NATIVE-READ
    },
    'landing.offer.meta_home': {
        'en': 'Aqua Element — artesian drinking water in Tashkent: {prices}.',
        'uz': 'Aqua Element — Toshkentda artezian ichimlik suvi: {prices}.',  # NATIVE-READ
        'ru': 'Aqua Element — артезианская питьевая вода в Ташкенте: {prices}.',  # NATIVE-READ
    },
    'landing.offer.faq.price_q': {
        'en': 'How much does Aqua Element water cost?',
        'uz': 'Aqua Element suvining narxi qancha?',  # NATIVE-READ
        'ru': 'Сколько стоит вода Aqua Element?',  # NATIVE-READ
    },
    'landing.offer.faq.sizes_q': {
        'en': 'Which bottle sizes are available?',
        'uz': 'Qanday hajmdagi idishlar bor?',  # NATIVE-READ
        'ru': 'Какие объёмы бутылей доступны?',  # NATIVE-READ
    },
    'landing.offer.faq.sizes_a': {
        'en': 'We currently sell {sizes} bottles.',
        'uz': 'Hozir {sizes} hajmdagi idishlar mavjud.',  # NATIVE-READ
        'ru': 'Сейчас доступны бутыли объёмом {sizes}.',  # NATIVE-READ
    },
    'landing.offer.faq.minimum_q': {
        'en': 'What is the smallest order?',
        'uz': 'Eng kichik buyurtma qancha?',  # NATIVE-READ
        'ru': 'Какой минимальный заказ?',  # NATIVE-READ
    },
    'landing.offer.faq.deposit_q': {
        'en': 'Is there a deposit for the bottle?',
        'uz': 'Idish uchun garov puli kerakmi?',  # NATIVE-READ
        'ru': 'Нужен ли залог за бутыль?',  # NATIVE-READ
    },
    'landing.offer.faq.same_day_q': {
        'en': 'Does Aqua Element deliver water the same day?',
        'uz': 'Aqua Element suvni shu kuni yetkazib beradimi?',  # NATIVE-READ
        'ru': 'Доставляет ли Aqua Element воду в день заказа?',  # NATIVE-READ
    },
    'landing.offer.faq.empties_q': {
        'en': 'How are empty bottles exchanged?',
        'uz': 'Bo‘sh idishlar qanday almashtiriladi?',  # NATIVE-READ
        'ru': 'Как обмениваются пустые бутыли?',  # NATIVE-READ
    },
    'landing.pricing_policy.title': {
        'en': 'Pricing policy',
        'uz': 'Narx siyosati',  # NATIVE-READ
        'ru': 'Ценовая политика',  # NATIVE-READ
    },
    'landing.offer.own_bottles': {
        'en': 'At each delivery the courier exchanges your empty Aqua Element bottles for full ones. We exchange our own bottles only.',
        'uz': 'Kuryer har yetkazib berishda bo‘sh Aqua Element idishlarini to‘lasiga almashtiradi. Biz faqat o‘zimizning idishlarni almashtiramiz.',  # NATIVE-READ
        'ru': 'При каждой доставке курьер меняет пустые бутыли Aqua Element на полные. Мы обмениваем только собственные бутыли.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(OFFER_BLOCK_TRANSLATIONS)

DELIVERY_PAGE_TRANSLATIONS = {
    'landing.delivery_page.title': {
        'en': 'Water delivery in Tashkent — same day or next day',
        'uz': 'Toshkentda suv yetkazib berish — shu kuni yoki ertasiga',  # NATIVE-READ
        'ru': 'Доставка воды по Ташкенту — в день заказа или на следующий день',  # NATIVE-READ
    },
    'landing.delivery_page.title_free_suffix': {
        'en': ', free',
        'uz': ', bepul',  # NATIVE-READ
        'ru': ', бесплатно',  # NATIVE-READ
    },
    'landing.delivery_page.heading_how': {
        'en': 'How delivery works',
        'uz': 'Yetkazib berish qanday ishlaydi',  # NATIVE-READ
        'ru': 'Как устроена доставка',  # NATIVE-READ
    },
    'landing.delivery_page.live_arrival': {
        'en': 'Once the courier sets off to you, the Telegram bot shows your arrival time.',
        'uz': 'Kuryer yo‘lga chiqqach, Telegram bot yetib kelish vaqtini ko‘rsatadi.',  # NATIVE-READ
        'ru': 'Когда курьер выезжает к вам, Telegram-бот показывает время прибытия.',  # NATIVE-READ
    },
    'landing.delivery_page.bottle_terms': {
        'en': 'Returnable bottle terms',
        'uz': 'Qaytariladigan idishlar shartlari',  # NATIVE-READ
        'ru': 'Условия по возвратным бутылям',  # NATIVE-READ
    },
    'landing.delivery_page.order_anytime': {
        'en': 'Order at any time, in our Telegram bot or on the website.',
        'uz': 'Buyurtmani Telegram botimiz yoki sayt orqali istalgan vaqtda berishingiz mumkin.',  # NATIVE-READ
        'ru': 'Оформить заказ можно в любое время — в нашем Telegram-боте или на сайте.',  # NATIVE-READ
    },
    'landing.delivery_page.choose_date': {
        'en': 'On the website you can choose a delivery date up to {days} days ahead.',
        'uz': 'Saytda yetkazib berish sanasini {days} kungacha oldindan tanlash mumkin.',  # NATIVE-READ
        'ru': 'На сайте можно выбрать дату доставки на срок до {days} дней вперёд.',  # NATIVE-READ
    },
    'landing.delivery_page.payment': {
        'en': 'Pay in cash on delivery or online by Click.',
        'uz': 'To‘lov — yetkazib berilganda naqd pulda yoki Click orqali onlayn.',  # NATIVE-READ
        'ru': 'Оплата — наличными при получении или онлайн через Click.',  # NATIVE-READ
    },
    'landing.delivery_page.support': {
        'en': 'A question about a delivery? Write to us in the Telegram bot.',
        'uz': 'Yetkazib berish bo‘yicha savol bormi? Telegram botimizga yozing.',  # NATIVE-READ
        'ru': 'Есть вопрос по доставке? Напишите нам в Telegram-бот.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(DELIVERY_PAGE_TRANSLATIONS)

FAQ_DELIVERY_TRANSLATIONS = {
    'landing.faq.delayed_a': {
        'en': 'Write to us in the Telegram bot and we will check your delivery and tell you what happens next.',
        'uz': 'Telegram botimizga yozing — yetkazib berishni tekshirib, keyingi qadamni aytamiz.',  # NATIVE-READ
        'ru': 'Напишите нам в Telegram-бот — мы проверим доставку и подскажем, что дальше.',  # NATIVE-READ
    },
    'landing.faq.help': {
        'en': 'Still need help? Write to us in the Telegram bot.',
        'uz': 'Yordam kerakmi? Telegram botimizga yozing.',  # NATIVE-READ
        'ru': 'Нужна помощь? Напишите нам в Telegram-бот.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(FAQ_DELIVERY_TRANSLATIONS)


# The row lived only in the production database, so no deploy could replace its live "Fast and reliable water
# delivery ..." text. Adopted here; the seed run prints `Updating:` for it.
DELIVERY_COPY_CORRECTIONS = {
    'landing.services.home_delivery.description': {
        'en': 'Water delivered to your home or office, every day.',
        'uz': 'Suvni uyingiz yoki ofisingizga har kuni yetkazamiz.',  # NATIVE-READ
        'ru': 'Привозим воду домой и в офис каждый день.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(DELIVERY_COPY_CORRECTIONS)

ORDER_AND_TERMS_TRANSLATIONS = {
    'landing.order.scheduled_for': {
        'en': 'Scheduled for:',
        'uz': 'Rejalashtirilgan sana:',  # NATIVE-READ
        'ru': 'Доставка назначена на:',  # NATIVE-READ
    },
    'landing.terms.bottles_heading': {
        'en': 'Returnable bottles',
        'uz': 'Qaytariladigan idishlar',  # NATIVE-READ
        'ru': 'Возвратные бутыли',  # NATIVE-READ
    },
    'landing.terms.bottles_body': {
        'en': 'The returnable bottles belong to Blue Stream Group. We lend them with no deposit and exchange an empty bottle for a full one at each delivery. If a bottle is lost or damaged, the customer covers its cost.',
        'uz': 'Qaytariladigan idishlar Blue Stream Group mulki hisoblanadi. Biz ularni garov pulisiz beramiz va har yetkazib berishda bo‘sh idishni to‘lasiga almashtiramiz. Idish yo‘qolsa yoki shikastlansa, mijoz uning qiymatini qoplaydi.',  # NATIVE-READ
        'ru': 'Возвратные бутыли принадлежат Blue Stream Group. Мы передаём их без залога и при каждой доставке меняем пустую бутыль на полную. Если бутыль утрачена или повреждена, покупатель возмещает её стоимость.',  # NATIVE-READ
    },
    # The footer of every page points to the bot chat (owner, 2026-11-13). The prompt is printed as
    # order_prompt + <span>order_prompt_bot</span>, the span first in Uzbek; the three rows it replaces
    # (landing.footer.cta_prefix, landing.footer.cta_suffix, landing.common.call_us) are database-only and unread.
    'landing.footer.order_prompt': {
        'en': 'Order water or write to us',
        'uz': 'suv buyurtma qiling yoki bizga yozing',  # NATIVE-READ
        'ru': 'Закажите воду или напишите нам',  # NATIVE-READ
    },
    'landing.footer.order_prompt_bot': {
        'en': 'in our Telegram bot',
        'uz': 'Telegram botimizda',  # NATIVE-READ
        'ru': 'в нашем Telegram-боте',  # NATIVE-READ
    },
    'landing.footer.open_bot': {
        'en': 'Open the bot',
        'uz': 'Botni ochish',  # NATIVE-READ
        'ru': 'Открыть бот',  # NATIVE-READ
    },
    'landing.footer.phone_label': {
        'en': 'Phone:',
        'uz': 'Telefon:',  # NATIVE-READ
        'ru': 'Телефон:',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(ORDER_AND_TERMS_TRANSLATIONS)

# The customer bot's price-change copy (Tasks 45-47). Prices and dates are placeholders the server's
# fields fill; no digit, no typed currency word, no pressure.
PRICE_CHANGE_BOT_TRANSLATIONS = {
    'telegram.price_change.upcoming_line': {
        'en': 'From {date}: {price}',
        'uz': '{date} dan boshlab: {price}',  # NATIVE-READ
        'ru': 'С {date}: {price}',  # NATIVE-READ
    },
    'telegram.price_change.courtesy_split': {
        'en': '{courtesy_qty} × {courtesy_price} (your price, kept for you) + {regular_qty} × {regular_price}',
        'uz': '{courtesy_qty} × {courtesy_price} (sizning narxingiz, siz uchun saqlab qoldik) + {regular_qty} × {regular_price}',  # NATIVE-READ
        'ru': '{courtesy_qty} × {courtesy_price} (ваша цена, сохранили для вас) + {regular_qty} × {regular_price}',  # NATIVE-READ
    },
    'telegram.price_change.courtesy_only': {
        'en': '{courtesy_qty} × {courtesy_price} (your price, kept for you)',
        'uz': '{courtesy_qty} × {courtesy_price} (sizning narxingiz, siz uchun saqlab qoldik)',  # NATIVE-READ
        'ru': '{courtesy_qty} × {courtesy_price} (ваша цена, сохранили для вас)',  # NATIVE-READ
    },
    'telegram.price_change.courtesy_thanks': {
        'en': '💙 Thank you for staying with us: we kept your earlier price for this order.',
        'uz': '💙 Biz bilan qolganingiz uchun rahmat: bu buyurtma uchun avvalgi narxingizni saqlab qoldik.',  # NATIVE-READ
        'ru': '💙 Спасибо, что вы с нами: для этого заказа мы сохранили вашу прежнюю цену.',  # NATIVE-READ
    },
    'telegram.price_change.price_changed_note': {
        'en': 'ℹ️ Your order total was updated while this screen was open. Please check the figures below and confirm.',
        'uz': "ℹ️ Bu oyna ochiq turganda buyurtmangiz summasi yangilandi. Quyidagi raqamlarni tekshirib, tasdiqlang.",  # NATIVE-READ
        'ru': 'ℹ️ Пока этот экран был открыт, сумма заказа обновилась. Проверьте цифры ниже и подтвердите.',  # NATIVE-READ
    },
}
BACKEND_TRANSLATIONS.update(PRICE_CHANGE_BOT_TRANSLATIONS)

# The price-change admin UI's copy (Tasks 53-57), one dict: the page, its drawer and the menu item. Every English
# line is the call site's fallback byte for byte; prices and dates arrive from the server, so no copy types a price
# or a currency word.
ADMIN_UI_PRICE_CHANGE_TRANSLATIONS = {
    'ui.nav.price_changes': _ui_tr(
        'Price changes',
        "Narx o'zgarishlari",  # NATIVE-READ
        'Изменения цен',  # NATIVE-READ
    ),
    'ui.price_changes.title': _ui_tr(
        'Price changes',
        "Narx o'zgarishlari",  # NATIVE-READ
        'Изменения цен',  # NATIVE-READ
    ),
    'ui.price_changes.hint': _ui_tr(
        'Schedule a price change and tell customers ahead of time. New prices start at 00:00 Tashkent time on the change date.',
        "Narx o'zgarishini rejalashtiring va mijozlarga oldindan xabar bering. Yangi narxlar o'zgarish sanasida Toshkent vaqti bilan 00:00 da kuchga kiradi.",  # NATIVE-READ
        'Запланируйте изменение цен и заранее сообщите клиентам. Новые цены начинают действовать в 00:00 по ташкентскому времени в день изменения.',  # NATIVE-READ
    ),
    'ui.price_changes.empty': _ui_tr(
        'No price changes yet',
        "Hozircha narx o'zgarishlari yo'q",  # NATIVE-READ
        'Изменений цен пока нет',  # NATIVE-READ
    ),
    'ui.price_changes.error.product_not_eligible': _ui_tr(
        'This product is not water, so its price cannot be scheduled here.',
        "Bu mahsulot suv emas, shuning uchun uning narxini bu yerda rejalashtirib bo'lmaydi.",  # NATIVE-READ
        'Этот товар не является водой, поэтому его цену нельзя запланировать здесь.',  # NATIVE-READ
    ),
    'ui.price_changes.list_failed': _ui_tr(
        'Could not load the price changes',
        "Narx o'zgarishlarini yuklab bo'lmadi",  # NATIVE-READ
        'Не удалось загрузить изменения цен',  # NATIVE-READ
    ),
    'ui.price_changes.load_failed': _ui_tr(
        'Could not load this price change',
        "Bu narx o'zgarishini yuklab bo'lmadi",  # NATIVE-READ
        'Не удалось загрузить это изменение цен',  # NATIVE-READ
    ),
    'ui.price_changes.details': _ui_tr(
        'Details',
        'Batafsil',  # NATIVE-READ
        'Подробнее',  # NATIVE-READ
    ),
    'ui.price_changes.drawer_title': _ui_tr(
        'Price change',
        "Narx o'zgarishi",  # NATIVE-READ
        'Изменение цен',  # NATIVE-READ
    ),
    'ui.price_changes.col_stage': _ui_tr(
        'Stage',
        'Bosqich',  # NATIVE-READ
        'Этап',  # NATIVE-READ
    ),
    'ui.price_changes.col_announce_on': _ui_tr(
        'Announcement',
        "E'lon",  # NATIVE-READ
        'Объявление',  # NATIVE-READ
    ),
    'ui.price_changes.col_change_on': _ui_tr(
        'New prices from',
        'Yangi narxlar',  # NATIVE-READ
        'Новые цены с',  # NATIVE-READ
    ),
    'ui.price_changes.col_products': _ui_tr(
        'Products',
        'Mahsulotlar',  # NATIVE-READ
        'Товары',  # NATIVE-READ
    ),
    'ui.price_changes.stage.scheduled': _ui_tr(
        'Scheduled',
        'Rejalashtirilgan',  # NATIVE-READ
        'Запланировано',  # NATIVE-READ
    ),
    'ui.price_changes.stage.announcing': _ui_tr(
        'Announcing',
        "E'lon qilinmoqda",  # NATIVE-READ
        'Объявляется',  # NATIVE-READ
    ),
    'ui.price_changes.stage.announced': _ui_tr(
        'Announced',
        "E'lon qilingan",  # NATIVE-READ
        'Объявлено',  # NATIVE-READ
    ),
    'ui.price_changes.stage.reminded': _ui_tr(
        'Reminder sent',
        'Eslatma yuborilgan',  # NATIVE-READ
        'Напоминание отправлено',  # NATIVE-READ
    ),
    'ui.price_changes.stage.applied': _ui_tr(
        'New prices in effect',
        'Yangi narxlar kuchda',  # NATIVE-READ
        'Новые цены действуют',  # NATIVE-READ
    ),
    'ui.price_changes.stage.window_closed': _ui_tr(
        'Old-price window closed',
        'Eski narx muddati tugagan',  # NATIVE-READ
        'Срок старой цены закрыт',  # NATIVE-READ
    ),
    'ui.price_changes.stage.cancelled': _ui_tr(
        'Cancelled',
        'Bekor qilingan',  # NATIVE-READ
        'Отменено',  # NATIVE-READ
    ),
    'ui.price_changes.cancelled_by': _ui_tr(
        'Cancelled by {{name}} on {{at}}',
        '{{name}} tomonidan {{at}} da bekor qilingan',  # NATIVE-READ
        'Отменил(а) {{name}}, {{at}}',  # NATIVE-READ
    ),
    'ui.price_changes.timeline': _ui_tr(
        'Timeline',
        'Jadval',  # NATIVE-READ
        'Хронология',  # NATIVE-READ
    ),
    'ui.price_changes.step_announcement': _ui_tr(
        'Announcement',
        "E'lon",  # NATIVE-READ
        'Объявление',  # NATIVE-READ
    ),
    'ui.price_changes.step_reminder': _ui_tr(
        'Reminder',
        'Eslatma',  # NATIVE-READ
        'Напоминание',  # NATIVE-READ
    ),
    'ui.price_changes.step_new_prices': _ui_tr(
        'New prices',
        'Yangi narxlar',  # NATIVE-READ
        'Новые цены',  # NATIVE-READ
    ),
    'ui.price_changes.step_old_price_orders': _ui_tr(
        'Old-price orders until',
        'Eski narxdagi buyurtmalar muddati',  # NATIVE-READ
        'Заказы по старой цене до',  # NATIVE-READ
    ),
    'ui.price_changes.step_done': _ui_tr(
        'Done {{at}}',
        'Bajarildi: {{at}}',  # NATIVE-READ
        'Выполнено: {{at}}',  # NATIVE-READ
    ),
    'ui.price_changes.products': _ui_tr(
        'Products',
        'Mahsulotlar',  # NATIVE-READ
        'Товары',  # NATIVE-READ
    ),
    'ui.price_changes.col_product': _ui_tr(
        'Product',
        'Mahsulot',  # NATIVE-READ
        'Товар',  # NATIVE-READ
    ),
    'ui.price_changes.col_price_now': _ui_tr(
        'Price now',
        'Hozirgi narx',  # NATIVE-READ
        'Цена сейчас',  # NATIVE-READ
    ),
    'ui.price_changes.col_new_price': _ui_tr(
        'New price',
        'Yangi narx',  # NATIVE-READ
        'Новая цена',  # NATIVE-READ
    ),
    'ui.price_changes.col_old_price': _ui_tr(
        'Old price',
        'Eski narx',  # NATIVE-READ
        'Старая цена',  # NATIVE-READ
    ),
    'ui.price_changes.col_cap': _ui_tr(
        'Old-price units per order',
        'Bir buyurtmada eski narxdagi dona',  # NATIVE-READ
        'Единиц по старой цене в заказе',  # NATIVE-READ
    ),
    'ui.price_changes.notices': _ui_tr(
        'Notices',
        'Xabarlar',  # NATIVE-READ
        'Уведомления',  # NATIVE-READ
    ),
    'ui.price_changes.col_notice': _ui_tr(
        'Notice',
        'Xabar',  # NATIVE-READ
        'Уведомление',  # NATIVE-READ
    ),
    'ui.price_changes.notice_announcement': _ui_tr(
        'Announcement',
        "E'lon",  # NATIVE-READ
        'Объявление',  # NATIVE-READ
    ),
    'ui.price_changes.notice_reminder': _ui_tr(
        'Reminder',
        'Eslatma',  # NATIVE-READ
        'Напоминание',  # NATIVE-READ
    ),
    'ui.price_changes.col_telegram': _ui_tr(
        'Telegram',
        'Telegram',  # NATIVE-READ
        'Telegram',  # NATIVE-READ
    ),
    'ui.price_changes.col_email': _ui_tr(
        'Email',
        'Email',  # NATIVE-READ
        'Email',  # NATIVE-READ
    ),
    'ui.price_changes.col_none': _ui_tr(
        'Could not reach',
        "Yetkazib bo'lmadi",  # NATIVE-READ
        'Не удалось связаться',  # NATIVE-READ
    ),
    'ui.price_changes.col_queued': _ui_tr(
        'Waiting to send',
        'Yuborilishi kutilmoqda',  # NATIVE-READ
        'Ожидает отправки',  # NATIVE-READ
    ),
    'ui.price_changes.eligible': _ui_tr(
        'Customers who keep their price',
        'Narxi saqlanadigan mijozlar',  # NATIVE-READ
        'Клиенты, сохраняющие цену',  # NATIVE-READ
    ),
    'ui.price_changes.courtesy_used': _ui_tr(
        'Orders that used it',
        'Undan foydalangan buyurtmalar',  # NATIVE-READ
        'Заказы, использовавшие её',  # NATIVE-READ
    ),
    'ui.price_changes.exceptions': _ui_tr(
        'Exceptions granted',
        'Berilgan istisnolar',  # NATIVE-READ
        'Предоставлено исключений',  # NATIVE-READ
    ),
    'ui.price_changes.unreachable': _ui_tr(
        'Customers we could not reach',
        'Xabar yetmagan mijozlar',  # NATIVE-READ
        'Клиенты, до которых не дошли',  # NATIVE-READ
    ),
    'ui.price_changes.unreachable_hint': _ui_tr(
        'Call them between 09:00 and 18:00, or ask the driver to tell them at the door.',
        "Ularga 09:00 va 18:00 oralig'ida qo'ng'iroq qiling yoki haydovchidan eshik oldida aytishini so'rang.",  # NATIVE-READ
        'Позвоните им с 09:00 до 18:00 или попросите водителя сообщить у двери.',  # NATIVE-READ
    ),
    'ui.price_changes.col_name': _ui_tr(
        'Name',
        'Ism',  # NATIVE-READ
        'Имя',  # NATIVE-READ
    ),
    'ui.price_changes.col_phone': _ui_tr(
        'Phone',
        'Telefon',  # NATIVE-READ
        'Телефон',  # NATIVE-READ
    ),
    'ui.price_changes.exceptions_title': _ui_tr(
        'Manager exceptions',
        'Menejer istisnolari',  # NATIVE-READ
        'Исключения менеджера',  # NATIVE-READ
    ),
    'ui.price_changes.col_customer': _ui_tr(
        'Customer',
        'Mijoz',  # NATIVE-READ
        'Клиент',  # NATIVE-READ
    ),
    'ui.price_changes.col_reason': _ui_tr(
        'Reason',
        'Sabab',  # NATIVE-READ
        'Причина',  # NATIVE-READ
    ),
    'ui.price_changes.col_granted_by': _ui_tr(
        'Granted by',
        'Bergan shaxs',  # NATIVE-READ
        'Кто предоставил',  # NATIVE-READ
    ),
    'ui.price_changes.col_granted_at': _ui_tr(
        'Granted',
        'Berilgan vaqt',  # NATIVE-READ
        'Когда предоставлено',  # NATIVE-READ
    ),
    'ui.price_changes.col_used_order': _ui_tr(
        'Used by order',
        'Ishlatgan buyurtma',  # NATIVE-READ
        'Использовано в заказе',  # NATIVE-READ
    ),
    'ui.price_changes.cancel_change': _ui_tr(
        'Cancel change',
        "O'zgarishni bekor qilish",  # NATIVE-READ
        'Отменить изменение',  # NATIVE-READ
    ),
    'ui.price_changes.cancel_failed': _ui_tr(
        'Could not cancel the price change',
        "Narx o'zgarishini bekor qilib bo'lmadi",  # NATIVE-READ
        'Не удалось отменить изменение цен',  # NATIVE-READ
    ),
    'ui.price_changes.cancel_keep': _ui_tr(
        'Keep it',
        'Qoldirish',  # NATIVE-READ
        'Оставить',  # NATIVE-READ
    ),
    'ui.price_changes.cancel_not_told': _ui_tr(
        'Prices stay as they are. No customer has been told yet.',
        "Narxlar o'zgarishsiz qoladi. Mijozlarga hali xabar berilmagan.",  # NATIVE-READ
        'Цены останутся прежними. Клиентам ещё ничего не сообщали.',  # NATIVE-READ
    ),
    'ui.price_changes.cancel_title': _ui_tr(
        'Cancel this price change?',
        "Bu narx o'zgarishini bekor qilasizmi?",  # NATIVE-READ
        'Отменить это изменение цен?',  # NATIVE-READ
    ),
    'ui.price_changes.cancel_told': _ui_tr(
        'Customers were already told about this change. Cancelling it sends them nothing, and prices stay as they are.',
        "Mijozlarga bu o'zgarish haqida allaqachon xabar berilgan. Bekor qilish ularga hech narsa yubormaydi, narxlar esa o'zgarishsiz qoladi.",  # NATIVE-READ
        'Клиентам уже сообщили об этом изменении. Отмена ничего им не отправит, а цены останутся прежними.',  # NATIVE-READ
    ),
    'ui.price_changes.edit': _ui_tr(
        'Edit',
        'Tahrirlash',  # NATIVE-READ
        'Изменить',  # NATIVE-READ
    ),
    'ui.price_changes.form.add_product': _ui_tr(
        'Add product',
        "Mahsulot qo'shish",  # NATIVE-READ
        'Добавить товар',  # NATIVE-READ
    ),
    'ui.price_changes.form.announce_on': _ui_tr(
        'Announcement date',
        'Xabar berish sanasi',  # NATIVE-READ
        'Дата объявления',  # NATIVE-READ
    ),
    'ui.price_changes.form.change_on': _ui_tr(
        'New prices from',
        'Yangi narxlar boshlanadigan sana',  # NATIVE-READ
        'Новые цены с',  # NATIVE-READ
    ),
    'ui.price_changes.form.courtesy_cap': _ui_tr(
        'Old-price units per order',
        'Bir buyurtmada eski narxdagi miqdor',  # NATIVE-READ
        'Штук по старой цене в одном заказе',  # NATIVE-READ
    ),
    'ui.price_changes.form.courtesy_days': _ui_tr(
        'Old-price days after the change',
        "O'zgarishdan keyin eski narx amal qiladigan kunlar",  # NATIVE-READ
        'Дней старой цены после изменения',  # NATIVE-READ
    ),
    'ui.price_changes.form.new_price': _ui_tr(
        'New price',
        'Yangi narx',  # NATIVE-READ
        'Новая цена',  # NATIVE-READ
    ),
    'ui.price_changes.form.product': _ui_tr(
        'Product',
        'Mahsulot',  # NATIVE-READ
        'Товар',  # NATIVE-READ
    ),
    'ui.price_changes.form.reminder_lead_days': _ui_tr(
        'Reminder days before the change',
        "O'zgarishdan necha kun oldin eslatma",  # NATIVE-READ
        'За сколько дней до изменения напомнить',  # NATIVE-READ
    ),
    'ui.price_changes.form.remove_product': _ui_tr(
        'Remove',
        "O'chirish",  # NATIVE-READ
        'Удалить',  # NATIVE-READ
    ),
    'ui.price_changes.form.required': _ui_tr(
        'Required',
        'Majburiy',  # NATIVE-READ
        'Обязательно',  # NATIVE-READ
    ),
    'ui.price_changes.form.save': _ui_tr(
        'Save',
        'Saqlash',  # NATIVE-READ
        'Сохранить',  # NATIVE-READ
    ),
    'ui.price_changes.form.save_failed': _ui_tr(
        'Could not save the price change',
        "Narx o'zgarishini saqlab bo'lmadi",  # NATIVE-READ
        'Не удалось сохранить изменение цен',  # NATIVE-READ
    ),
    'ui.price_changes.form.title_edit': _ui_tr(
        'Edit price change',
        "Narx o'zgarishini tahrirlash",  # NATIVE-READ
        'Изменить изменение цен',  # NATIVE-READ
    ),
    'ui.price_changes.new': _ui_tr(
        'New price change',
        "Yangi narx o'zgarishi",  # NATIVE-READ
        'Новое изменение цен',  # NATIVE-READ
    ),
    'ui.price_courtesy.available': _ui_tr(
        'Old price kept for this customer until {{date}}: {{caps}}',
        'Bu mijoz uchun eski narx {{date}} gacha saqlanadi: {{caps}}',  # NATIVE-READ
        'Для этого клиента старая цена сохраняется до {{date}}: {{caps}}',  # NATIVE-READ
    ),
    'ui.price_courtesy.cap': _ui_tr(
        'up to {{cap}} × {{product}}',
        '{{cap}} tagacha × {{product}}',  # NATIVE-READ
        'до {{cap}} × {{product}}',  # NATIVE-READ
    ),
    'ui.price_courtesy.used': _ui_tr(
        'Already used on order {{order_number}}',
        'Allaqachon {{order_number}} buyurtmada ishlatilgan',  # NATIVE-READ
        'Уже использовано в заказе {{order_number}}',  # NATIVE-READ
    ),
    'ui.price_courtesy.title': _ui_tr(
        'Old-price order',
        'Eski narxdagi buyurtma',  # NATIVE-READ
        'Заказ по старой цене',  # NATIVE-READ
    ),
    'ui.price_courtesy.none': _ui_tr(
        'No old-price order for this customer',
        "Bu mijozda eski narxdagi buyurtma yo'q",  # NATIVE-READ
        'У этого клиента нет заказа по старой цене',  # NATIVE-READ
    ),
    'ui.price_courtesy.grant': _ui_tr(
        'Give the old-price order',
        'Eski narxdagi buyurtmani berish',  # NATIVE-READ
        'Дать заказ по старой цене',  # NATIVE-READ
    ),
    'ui.price_courtesy.grant_body': _ui_tr(
        'One order at the old price, with the same limits and until the same day as everyone else. It works in every channel. Each customer can be given it once.',
        'Eski narxda bitta buyurtma, boshqalar bilan bir xil cheklovlar va bir xil kungacha. U barcha kanallarda ishlaydi. Har bir mijozga uni faqat bir marta berish mumkin.',  # NATIVE-READ
        'Один заказ по старой цене, с теми же ограничениями и до того же дня, что и у всех. Работает во всех каналах. Каждому клиенту его можно дать один раз.',  # NATIVE-READ
    ),
    'ui.price_courtesy.reason': _ui_tr(
        'Reason',
        'Sabab',  # NATIVE-READ
        'Причина',  # NATIVE-READ
    ),
    'ui.price_courtesy.reason_placeholder': _ui_tr(
        'Why this customer gets it',
        'Nima uchun bu mijozga beriladi',  # NATIVE-READ
        'Почему этот клиент получает его',  # NATIVE-READ
    ),
    'ui.price_courtesy.granted': _ui_tr(
        'Old-price order given',
        'Eski narxdagi buyurtma berildi',  # NATIVE-READ
        'Заказ по старой цене выдан',  # NATIVE-READ
    ),
    'ui.price_courtesy.grant_failed': _ui_tr(
        'Could not give the old-price order',
        "Eski narxdagi buyurtmani berib bo'lmadi",  # NATIVE-READ
        'Не удалось дать заказ по старой цене',  # NATIVE-READ
    ),
    'ui.order_quote.subtotal': _ui_tr(
        'Subtotal',
        'Oraliq summa',  # NATIVE-READ
        'Подытог',  # NATIVE-READ
    ),
    'ui.order_quote.delivery_fee': _ui_tr(
        'Delivery fee',
        'Yetkazib berish haqi',  # NATIVE-READ
        'Стоимость доставки',  # NATIVE-READ
    ),
    'ui.order_quote.tier_discount': _ui_tr(
        'Tier discount',
        'Daraja chegirmasi',  # NATIVE-READ
        'Скидка по уровню',  # NATIVE-READ
    ),
    'ui.order_quote.total': _ui_tr(
        'Total',
        'Jami',  # NATIVE-READ
        'Итого',  # NATIVE-READ
    ),
    'ui.order_quote.courtesy_applied': _ui_tr(
        'The old price is kept on this order.',
        'Bu buyurtmada eski narx saqlanadi.',  # NATIVE-READ
        'В этом заказе сохраняется старая цена.',  # NATIVE-READ
    ),
    'ui.order_quote.price_changed': _ui_tr(
        'The price changed since this screen was drawn. Check the new total, then create the order again.',
        "Bu ekran chizilganidan beri narx o'zgardi. Yangi jami summani tekshiring, so'ng buyurtmani qayta yarating.",  # NATIVE-READ
        'С момента отрисовки этого экрана цена изменилась. Проверьте новый итог и создайте заказ ещё раз.',  # NATIVE-READ
    ),
    'ui.order_quote.loading': _ui_tr(
        'Pricing…',
        'Narx hisoblanmoqda…',  # NATIVE-READ
        'Расчёт цены…',  # NATIVE-READ
    ),
    'ui.order_quote.failed': _ui_tr(
        'Could not price this basket',
        "Bu savat narxini hisoblab bo'lmadi",  # NATIVE-READ
        'Не удалось рассчитать цену этой корзины',  # NATIVE-READ
    ),
    'ui.price_changes.product_locked': _ui_tr(
        'This price changes on {{date}} through a scheduled price change. Change it there.',
        "Bu narx {{date}} sanasida rejalashtirilgan narx o'zgarishi orqali o'zgaradi. Uni o'sha yerda o'zgartiring.",  # NATIVE-READ
        'Эта цена изменится {{date}} через запланированное изменение цен. Меняйте её там.',  # NATIVE-READ
    ),
    'ui.price_changes.open': _ui_tr(
        'Open price changes',
        "Narx o'zgarishlarini ochish",  # NATIVE-READ
        'Открыть изменения цен',  # NATIVE-READ
    ),
}
BACKEND_TRANSLATIONS.update(ADMIN_UI_PRICE_CHANGE_TRANSLATIONS)


# ============================================================================
# Zone refusal (owner decisions 2026-12-14; plan docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §2.1):
# an order is never placed, confirmed, released, rescheduled or paid by card for an address outside the delivery
# area (`geo_validation.address_in_delivery_zone`). The customer copy points to another address or the bot chat,
# never to a phone call. The admin UI's `ui.orders.*` rows are in ADMIN_UI_ORDER_TRANSLATIONS.
# ============================================================================
ZONE_REFUSAL_TRANSLATIONS = {
    # `geo_validation.order_address_outside_zone_message`: every creator's refusal (code
    # ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE) and create_delivery's final guard.
    'api.orders.error.address_outside_delivery_zone': {
        'en': "We don't deliver to this address: it is outside our delivery area (Tashkent). "
              'Choose another address or add a new one.',
        'uz': 'Bu manzilga yetkazib bermaymiz: u yetkazib berish hududimizdan (Toshkent) tashqarida. '
              'Boshqa manzilni tanlang yoki yangisini qo‘shing.',
        'ru': 'Мы не доставляем по этому адресу: он вне зоны доставки (Ташкент). '
              'Выберите другой адрес или добавьте новый.',
    },
    # The reschedule's refusal (`OrderScheduleService._apply_reschedule`, decision 5).
    'api.orders.error.reschedule_outside_delivery_zone': {
        'en': "This order's address is outside the delivery area. Change the order's address first, then reschedule.",
        'uz': 'Bu buyurtma manzili yetkazib berish hududidan tashqarida. '
              'Avval buyurtma manzilini o‘zgartiring, keyin sanani ko‘chiring.',
        'ru': 'Адрес этого заказа вне зоны доставки. Сначала измените адрес заказа, затем переносите дату.',
    },
    # Pay's refusal `outside_delivery_zone` (`payment_projection.pay_refusal`, the CARD rule).
    'api.orders.actions.pay.refusal.outside_delivery_zone': {
        'en': "This order's address is outside our delivery area, so it can't be paid online. "
              "Write to us in the bot chat and we'll sort it out.",
        'uz': 'Bu buyurtma manzili yetkazib berish hududimizdan tashqarida, shuning uchun uni onlayn to‘lab '
              'bo‘lmaydi. Bot chatida bizga yozing, hal qilamiz.',
        'ru': 'Адрес этого заказа вне зоны доставки, поэтому его нельзя оплатить онлайн. '
              'Напишите нам в чат бота — мы поможем.',
    },
    # A subscription delivery skipped by billing (`subscription_notices.SKIP_OUTSIDE_DELIVERY_ZONE`); completes
    # "... because {reason}", lower-case like every other skip reason.
    'api.subscriptions.skip_reason.outside_delivery_zone': {
        'en': 'the delivery address is outside our delivery area: choose another address for this subscription',
        'uz': 'yetkazib berish manzili hududimizdan tashqarida: bu obuna uchun boshqa manzil tanlang',
        'ru': 'адрес доставки вне зоны доставки: выберите для подписки другой адрес',
    },
    # The customer bot: the alert of a refused address tap or order, and the tag of an out-of-zone picker button.
    'telegram.orders.address_outside_delivery_zone': {
        'en': '📍 This address is outside our delivery area (Tashkent). Choose another address or add a new one.',
        'uz': '📍 Bu manzil yetkazib berish hududimizdan (Toshkent) tashqarida. '
              'Boshqa manzilni tanlang yoki yangisini qo‘shing.',
        'ru': '📍 Этот адрес вне зоны доставки (Ташкент). Выберите другой адрес или добавьте новый.',
    },
    'telegram.orders.address_outside_zone_tag': {
        'en': 'outside delivery area',
        'uz': 'yetkazib berish hududidan tashqarida',
        'ru': 'вне зоны доставки',
    },
    # The website's subscription address tiles (My subscriptions editor, the subscription constructor).
    'cabinet.subs.address.outside_zone': {
        'en': 'Outside our delivery area',
        'uz': 'Yetkazib berish hududimizdan tashqarida',
        'ru': 'Вне зоны доставки',
    },
    'landing.custom_subscription.address.outside_zone': {
        'en': 'Outside our delivery area',
        'uz': 'Yetkazib berish hududimizdan tashqarida',
        'ru': 'Вне зоны доставки',
    },
}
BACKEND_TRANSLATIONS.update(ZONE_REFUSAL_TRANSLATIONS)


# ============================================================================
# Customer type Phase 3 (plan docs/superpowers/plans/2026-12-21-customer-type-phase3-admin-cleanup.md): the contract
# edit's refusals, the admin user type refusal, the merge refusal (customer copy), and the Contracts page's legal
# details and end dialog. The api.* English values are CorporateContractService.REFUSAL_COPY byte for byte.
# ============================================================================
CUSTOMER_TYPE_PHASE3_TRANSLATIONS = {
    'api.corporate.error.contract_contact_locked': {
        'en': "A contract's customer can't be changed. End this contract and create a new one for the other customer.",
        'uz': "Shartnoma mijozini o'zgartirib bo'lmaydi. Bu shartnomani yakunlang va boshqa mijoz uchun yangisini "
              "yarating.",
        'ru': 'Клиента договора изменить нельзя. Завершите этот договор и создайте новый для другого клиента.',
    },
    'api.corporate.error.contract_number_locked': {
        'en': "A contract's number can't be changed.",
        'uz': "Shartnoma raqamini o'zgartirib bo'lmaydi.",
        'ru': 'Номер договора изменить нельзя.',
    },
    'api.corporate.error.legal_name_required': {
        'en': 'Enter the legal name.', 'uz': 'Yuridik nomni kiriting.', 'ru': 'Введите юридическое название.',
    },
    'api.corporate.error.legal_name_too_long': {
        'en': 'The legal name is too long: at most {max} characters.',
        'uz': "Yuridik nom juda uzun: ko'pi bilan {max} ta belgi.",
        'ru': 'Юридическое название слишком длинное: не более {max} символов.',
    },
    'api.corporate.error.legal_form_unknown': {
        'en': 'Choose a legal form from the list.',
        'uz': "Tashkiliy-huquqiy shaklni ro'yxatdan tanlang.",
        'ru': 'Выберите организационно-правовую форму из списка.',
    },
    'api.corporate.error.tax_id_nonconforming': {
        'en': 'This tax ID does not fit the legal form: 9 digits for an LLC, private enterprise or JSC; 9 or 14 for '
              'a sole trader; 9 to 14 otherwise.',
        'uz': "Bu STIR tashkiliy-huquqiy shaklga mos emas: MChJ, xususiy korxona yoki AJ uchun 9 ta raqam; YaTT uchun "
              "9 yoki 14 ta; boshqalar uchun 9 dan 14 tagacha.",
        'ru': 'Этот ИНН не подходит к форме: 9 цифр для ООО, частного предприятия или АО; 9 или 14 для ИП; иначе от 9 '
              'до 14.',
    },
    'api.admin.error.user_type_live_contracts': {
        'en': 'This customer still has live contracts: {contract_numbers}. End them first (untick "Contract is '
              'active" or terminate them), then change the type.',
        'uz': "Bu mijozda hali amaldagi shartnomalar bor: {contract_numbers}. Avval ularni yakunlang (\"Shartnoma "
              "faol\" belgisini olib tashlang yoki bekor qiling), keyin turini o'zgartiring.",
        'ru': 'У этого клиента ещё есть действующие договоры: {contract_numbers}. Сначала завершите их (снимите '
              '«Договор активен» или расторгните), затем меняйте тип.',
    },
    'api.admin.error.user_type_contracts': {
        'en': 'This customer has contracts that are not terminated: {contract_numbers}. Terminate them first, then '
              'change the business type.',
        'uz': "Bu mijozning bekor qilinmagan shartnomalari bor: {contract_numbers}. Avval ularni bekor qiling, keyin "
              "biznes turini o'zgartiring.",
        'ru': 'У этого клиента есть нерасторгнутые договоры: {contract_numbers}. Сначала расторгните их, затем '
              'меняйте тип бизнеса.',
    },
    'api.admin.error.user_subtype_contract_mode': {
        'en': "Contracts {contract_numbers} don't fit this business type. Units contracts belong to a workplace, money "
              "contracts to a grocery store.",
        'uz': "{contract_numbers} shartnomalari bu biznes turiga mos emas. Dona hisobidagi shartnomalar ish joyiga, "
              "pul hisobidagilari oziq-ovqat do'koniga tegishli.",
        'ru': 'Договоры {contract_numbers} не подходят к этому типу бизнеса. Договоры в штуках относятся к рабочему '
              'месту, денежные — к продуктовому магазину.',
    },
    # Customer copy (the bot shows it): never says which account, never says "call". Shown only at the sign-up
    # phone-link step, with no keyboard on screen: it points to the chat, never to a button.
    'api.auth.error.merge_contract': {
        'en': "This account is tied to a company contract, so it can't be joined to another account. Write to us "
              "right here in this chat and we'll help.",
        'uz': "Bu hisob kompaniya shartnomasiga bog'langan, shuning uchun uni boshqa hisobga qo'shib bo'lmaydi. "
              "Shu chatga bizga yozing, yordam beramiz.",
        'ru': 'Этот аккаунт связан с договором компании, поэтому его нельзя объединить с другим аккаунтом. Напишите '
              'нам прямо в этот чат, и мы поможем.',
    },
    'ui.corporate.locked_hint': {
        'en': "The customer and the number of a contract can't be changed.",
        'uz': "Shartnomaning mijozi va raqamini o'zgartirib bo'lmaydi.",
        'ru': 'Клиента и номер договора изменить нельзя.',
    },
    'ui.corporate.legal.section': {'en': 'Legal details', 'uz': "Yuridik ma'lumotlar", 'ru': 'Юридические данные'},
    'ui.corporate.legal.edit_only_hint': {
        'en': "Filled in from the customer's data when the contract was created. Check it here.",
        'uz': "Shartnoma yaratilganda mijoz ma'lumotlaridan to'ldirilgan. Shu yerda tekshiring.",
        'ru': 'Заполнено из данных клиента при создании договора. Проверьте здесь.',
    },
    'ui.corporate.legal.name': {'en': 'Legal name', 'uz': 'Yuridik nomi', 'ru': 'Юридическое название'},
    'ui.corporate.legal.form': {
        'en': 'Legal form', 'uz': 'Tashkiliy-huquqiy shakl', 'ru': 'Организационно-правовая форма',
    },
    'ui.corporate.legal.form_none': {'en': 'Not set', 'uz': 'Belgilanmagan', 'ru': 'Не указана'},
    'ui.corporate.legal.form_llc': {'en': 'LLC (MChJ)', 'uz': 'MChJ', 'ru': 'ООО'},
    'ui.corporate.legal.form_yatt': {'en': 'Sole trader (YaTT)', 'uz': 'YaTT', 'ru': 'ИП'},
    'ui.corporate.legal.form_private_enterprise': {
        'en': 'Private enterprise (XK)', 'uz': 'Xususiy korxona (XK)', 'ru': 'Частное предприятие (ЧП)',
    },
    'ui.corporate.legal.form_jsc': {'en': 'JSC (AJ)', 'uz': 'AJ', 'ru': 'АО'},
    'ui.corporate.legal.form_other': {'en': 'Other', 'uz': 'Boshqa', 'ru': 'Другая'},
    'ui.corporate.legal.tax_id': {'en': 'Tax ID (STIR)', 'uz': 'STIR', 'ru': 'ИНН'},
    'ui.corporate.ending.title': {
        'en': 'End this contract?', 'uz': 'Shartnoma yakunlansinmi?', 'ru': 'Завершить договор?',
    },
    'ui.corporate.ending.intro': {
        'en': 'After saving, this contract applies to no new order. Check what is still open:',
        'uz': "Saqlangandan keyin bu shartnoma yangi buyurtmalarga qo'llanmaydi. Nima ochiq qolganini tekshiring:",
        'ru': 'После сохранения договор не применяется к новым заказам. Проверьте, что ещё открыто:',
    },
    'ui.corporate.ending.open_orders': {
        'en': 'Open orders: {{count}} ({{ids}})',
        'uz': 'Ochiq buyurtmalar: {{count}} ({{ids}})',
        'ru': 'Открытые заказы: {{count}} ({{ids}})',
    },
    'ui.corporate.ending.open_reserves': {
        'en': 'Units reserved for open orders: {{units}}',
        'uz': 'Ochiq buyurtmalar uchun band qilingan dona: {{units}}',
        'ru': 'Зарезервировано под открытые заказы, шт.: {{units}}',
    },
    'ui.corporate.ending.bound_addresses': {
        'en': "Addresses it covers: {{count}}. They stay on it; unbind them in Choose addresses when the place is no "
              "longer the company's.",
        'uz': "U qamrab olgan manzillar: {{count}}. Ular shartnomada qoladi; joy endi kompaniyaniki bo'lmasa, ularni "
              "\"Manzillarni tanlash\"da olib tashlang.",
        'ru': 'Адреса договора: {{count}}. Они остаются за ним; если место больше не принадлежит компании, снимите '
              'их в «Выбрать адреса».',
    },
    'ui.corporate.ending.bt_subscriptions': {
        'en': 'Bank Transfer subscriptions at its addresses: {{count}}. Their next delivery will be skipped: move them '
              'to cash first.',
        'uz': "Uning manzillaridagi bank o'tkazmasi obunalari: {{count}}. Keyingi yetkazib berish o'tkazib "
              "yuboriladi: avval ularni naqd to'lovga o'tkazing.",
        'ru': 'Подписки с оплатой банковским переводом по его адресам: {{count}}. Их следующая доставка будет '
              'пропущена: сначала переведите их на наличные.',
    },
    'ui.corporate.ending.prepaid_units': {
        'en': 'Prepaid units left: {{units}}', 'uz': "Oldindan to'langan dona qoldig'i: {{units}}",
        'ru': 'Остаток предоплаченных штук: {{units}}',
    },
    'ui.corporate.ending.debt_units': {
        'en': 'Units taken on debt: {{units}}', 'uz': 'Qarzga olingan dona: {{units}}',
        'ru': 'Взято в долг, шт.: {{units}}',
    },
    'ui.corporate.ending.amount_owed': {
        'en': 'Money owed on the contract: {{amount}}', 'uz': "Shartnoma bo'yicha qarz: {{amount}}",
        'ru': 'Долг по договору: {{amount}}',
    },
    'ui.corporate.ending.amount_credit': {
        'en': 'Customer credit on the contract: {{amount}}',
        'uz': "Shartnoma bo'yicha mijozning ortiqcha to'lovi: {{amount}}",
        'ru': 'Переплата клиента по договору: {{amount}}',
    },
    'ui.corporate.ending.nothing_open': {
        'en': 'Nothing is open on this contract.', 'uz': "Bu shartnomada ochiq hech narsa yo'q.",
        'ru': 'По этому договору ничего не открыто.',
    },
    'ui.corporate.ending.confirm': {'en': 'End contract', 'uz': 'Shartnomani yakunlash', 'ru': 'Завершить договор'},
    'ui.corporate.ending.preview_failed': {
        'en': "Couldn't check what is open on this contract. Nothing was saved; try again.",
        'uz': "Shartnomada nima ochiqligini tekshirib bo'lmadi. Hech narsa saqlanmadi; qayta urinib ko'ring.",
        'ru': 'Не удалось проверить, что открыто по договору. Ничего не сохранено; попробуйте ещё раз.',
    },
}
BACKEND_TRANSLATIONS.update(CUSTOMER_TYPE_PHASE3_TRANSLATIONS)


def main():
    """Seed backend translation keys"""
    app = create_app()

    with app.app_context():
        print("=" * 70)
        print("BACKEND TRANSLATION SEEDING")
        print("=" * 70)
        print()

        total_keys = len(BACKEND_TRANSLATIONS)
        total_translations = total_keys * 3  # 3 languages per key
        added_count = 0
        updated_count = 0
        skipped_count = 0
        written = {}  # {language: {key: value}} of every row added or changed, for the cache drop below

        print(f"Processing {total_keys} translation keys ({total_translations} total translations)...")
        print()

        for key, translations in BACKEND_TRANSLATIONS.items():
            print(f"  Key: {key}")

            for language in ('en', 'uz', 'ru'):
                value, preserve_existing = _resolve_seed_value(translations, language)

                # Check if translation already exists
                existing = Translation.query.filter_by(
                    key=key,
                    language=language
                ).first()

                if existing:
                    if preserve_existing:
                        skipped_count += 1
                        continue

                    if existing.value != value:
                        print(f"    [{language}] Updating: '{existing.value}' → '{value}'")
                        existing.value = value
                        existing.is_active = True
                        existing.category = _category_for(key)
                        written.setdefault(language, {})[key] = value
                        updated_count += 1
                    else:
                        skipped_count += 1
                else:
                    print(f"    [{language}] Creating: '{value}'")
                    translation = Translation(
                        key=key,
                        language=language,
                        value=value,
                        category=_category_for(key),
                        description=f"Backend translation for {key}",
                        is_active=True
                    )
                    db.session.add(translation)
                    written.setdefault(language, {})[key] = value
                    added_count += 1

        # Commit all changes
        db.session.commit()
        # A changed row must show at once: drop the Redis entries of every row written (best-effort, like the
        # web UI seeds' Translation.bulk_create_or_update), instead of serving the old copy until its TTL runs out.
        Translation._invalidate_translation_cache(written)

        print()
        print("=" * 70)
        print("✓ BACKEND TRANSLATION SEEDING COMPLETED")
        print("=" * 70)
        print()
        print("Summary:")
        print(f"  - Total keys processed: {total_keys}")
        print(f"  - New translations added: {added_count}")
        print(f"  - Existing translations updated: {updated_count}")
        print(f"  - Unchanged translations: {skipped_count}")
        print(f"  - Total translations in database: {added_count + updated_count + skipped_count}")
        print()
        print("Next steps:")
        print("  1. Update API endpoints to use get_translation() for messages")
        print("  2. Update service layer to use translations")
        print("  3. Update exception classes to support i18n")
        print("  4. The Redis entries of the rows written above were dropped; no cache flush is needed")
        print()


if __name__ == '__main__':
    main()
