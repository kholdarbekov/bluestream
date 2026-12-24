"""Seed the Support Inbox's new admin-UI strings (both tabs).

Category is `ui`, NOT `admin_ui`: AdminUiTranslationService maps the `common`
namespace to SHARED_UI_CATEGORY = "ui", and that is where every existing
ui.support.* row already lives. `admin_ui` is not a served category at all.

The key set below was collected via:

    grep -rho "ui\\.support\\.[a-z_]*" admin_ui/src/components/support/ admin_ui/src/pages/SupportInbox.js | sort -u

and filtered down to the keys that were NOT already present in the
`translations` table (checked via psql) — those pre-existing keys (title,
send, sent, send_failed, delivery_failed, message_placeholder,
search_placeholder, select_conversation, select_user, no_conversations,
new_message, empty_thread, load_earlier, conversations, unread) already carry all
three languages from scripts/seed_backend_translations.py and are left
untouched here.
"""
from business_app import create_app, db
from business_app.models.translation import Translation

TRANSLATIONS = {
    "en": {
        "ui.support.today": "Today",
        "ui.support.yesterday": "Yesterday",
        "ui.support.forwarded_from": "Forwarded from {{name}}",
        "ui.support.forwarded_from_hidden": "Forwarded from a hidden sender",
        "ui.support.attachment_too_large": "Attachment is too large for Telegram to serve (over 20 MB)",
        "ui.support.attachment_unavailable": "Attachment is unavailable",
        "ui.support.download": "Download",
        "ui.support.open_in_maps": "Open in maps",
        "ui.support.attach": "Attach a file",
        "ui.support.attach_pin": "Attach a pin",
        "ui.support.send_pin": "Send pin",
        "ui.support.bad_coordinates": "Could not read those coordinates",
        "ui.support.unsupported_attachment": "Unsupported attachment",
        "ui.support.play_video": "Play video",
        "ui.support.play_video_size": "Play video · {{size}}",
        "ui.support.attachment_load_failed": "Couldn't load the attachment",
        "ui.support.retry": "Retry",
        "ui.support.media_cant_play": "This file can't play here",
        "ui.support.tab_telegram": "Telegram",
        "ui.support.tab_email": "Email",
        "ui.support.email_search_placeholder": "Search by email, name or subject",
        "ui.support.unknown_sender": "Unknown sender",
        "ui.support.matches_customer": "Matches customer: {{name}}",
        "ui.support.sender_not_verified": "Sender not verified",
        "ui.support.cc": "Cc: {{addresses}}",
        "ui.support.show_quoted": "Show quoted text",
        "ui.support.hide_quoted": "Hide quoted text",
        "ui.support.delivery_pending": "Not confirmed yet",
        "ui.support.email_cut": "Only the beginning of this email is shown. Ask the sender to send the rest again.",
        "ui.support.email_cut_see_gmail": (
            "Only the beginning of this email is shown. Open it in Gmail to read all of it."
        ),
        "ui.support.email_see_gmail": "This email can't be shown here. Open it in Gmail.",
        "ui.support.email_ask_resend": "This email can't be shown here. Ask the sender to send it again.",
        "ui.support.attachment_not_saved": "Not saved",
        "ui.support.reply_placeholder": "Write a reply…",
        "ui.support.reply_goes_to": "Reply goes to {{email}}",
        "ui.support.no_reply_address": "This sender has no address to reply to",
        "ui.support.reply_file_limit": "Up to {{files}} files, {{size}} in total",
        "ui.support.reply_file_limit_count": "Up to {{files}} files",
        "ui.support.reply_unknown": "It is not known whether the reply was sent.",
        "ui.support.reply_unknown_hint": (
            "Check the conversation. Pressing Send again without changing the text or the files will not send it "
            "twice."
        ),
        "ui.support.reply_to_address": "To: {{email}}",
        "ui.support.reply_send_again": "Send as a new email",
        "ui.support.reply_new_email": "Send now sends a NEW email.",
        "ui.support.reply_new_email_hint": "The earlier reply may have arrived. Check the conversation first.",
        "ui.support.mark_spam": "Mark as spam",
        "ui.support.mark_spam_confirm": "Hide this sender as spam? Later emails from them stay hidden too.",
        "ui.support.not_spam": "Not spam",
        "ui.support.show_spam": "Show spam",
    },
    "ru": {
        "ui.support.today": "Сегодня",
        "ui.support.yesterday": "Вчера",
        "ui.support.forwarded_from": "Переслано от {{name}}",
        "ui.support.forwarded_from_hidden": "Переслано от скрытого отправителя",
        "ui.support.attachment_too_large": "Вложение слишком большое для Telegram (более 20 МБ)",
        "ui.support.attachment_unavailable": "Вложение недоступно",
        "ui.support.download": "Скачать",
        "ui.support.open_in_maps": "Открыть на карте",
        "ui.support.attach": "Прикрепить файл",
        "ui.support.attach_pin": "Прикрепить точку",
        "ui.support.send_pin": "Отправить точку",
        "ui.support.bad_coordinates": "Не удалось распознать координаты",
        "ui.support.unsupported_attachment": "Вложение не поддерживается",
        "ui.support.play_video": "Смотреть видео",
        "ui.support.play_video_size": "Смотреть видео · {{size}}",
        "ui.support.attachment_load_failed": "Не удалось загрузить вложение",
        "ui.support.retry": "Повторить",
        "ui.support.media_cant_play": "Этот файл нельзя воспроизвести здесь",
        "ui.support.tab_telegram": "Telegram",
        "ui.support.tab_email": "Почта",
        "ui.support.email_search_placeholder": "Поиск по email, имени или теме",
        "ui.support.unknown_sender": "Неизвестный отправитель",
        "ui.support.matches_customer": "Найден клиент: {{name}}",
        "ui.support.sender_not_verified": "Отправитель не подтверждён",
        "ui.support.cc": "Копия: {{addresses}}",
        "ui.support.show_quoted": "Показать цитату",
        "ui.support.hide_quoted": "Скрыть цитату",
        "ui.support.delivery_pending": "Пока не подтверждено",
        "ui.support.email_cut": "Показано только начало письма. Попросите отправителя прислать остальное ещё раз.",
        "ui.support.email_cut_see_gmail": (
            "Показано только начало письма. Чтобы прочитать целиком, откройте его в Gmail."
        ),
        "ui.support.email_see_gmail": "Это письмо нельзя показать здесь. Откройте его в Gmail.",
        "ui.support.email_ask_resend": "Это письмо нельзя показать здесь. Попросите отправителя прислать его ещё раз.",
        "ui.support.attachment_not_saved": "Не сохранено",
        "ui.support.reply_placeholder": "Напишите ответ…",
        "ui.support.reply_goes_to": "Ответ уйдёт на {{email}}",
        "ui.support.no_reply_address": "У этого отправителя нет адреса для ответа",
        "ui.support.reply_file_limit": "Не более {{files}} файлов, всего до {{size}}",
        "ui.support.reply_file_limit_count": "Не более {{files}} файлов",
        "ui.support.reply_unknown": "Неизвестно, отправлен ли ответ.",
        "ui.support.reply_unknown_hint": (
            "Проверьте переписку. Если нажать «Отправить» ещё раз, не меняя текст и файлы, письмо не уйдёт "
            "дважды."
        ),
        "ui.support.reply_to_address": "Кому: {{email}}",
        "ui.support.reply_send_again": "Отправить новым письмом",
        "ui.support.reply_new_email": "Кнопка «Отправить» теперь отправит НОВОЕ письмо.",
        "ui.support.reply_new_email_hint": "Предыдущий ответ мог дойти. Сначала проверьте переписку.",
        "ui.support.mark_spam": "Отметить как спам",
        "ui.support.mark_spam_confirm": "Скрыть отправителя как спам? Его следующие письма тоже будут скрыты.",
        "ui.support.not_spam": "Не спам",
        "ui.support.show_spam": "Показать спам",
    },
    "uz": {
        "ui.support.today": "Bugun",
        "ui.support.yesterday": "Kecha",
        "ui.support.forwarded_from": "{{name}} dan yuborilgan",
        "ui.support.forwarded_from_hidden": "Yashirin yuboruvchidan yuborilgan",
        "ui.support.attachment_too_large": "Ilova Telegram uchun juda katta (20 MB dan ortiq)",
        "ui.support.attachment_unavailable": "Ilova mavjud emas",
        "ui.support.download": "Yuklab olish",
        "ui.support.open_in_maps": "Xaritada ochish",
        "ui.support.attach": "Fayl biriktirish",
        "ui.support.attach_pin": "Nuqta biriktirish",
        "ui.support.send_pin": "Nuqta yuborish",
        "ui.support.bad_coordinates": "Koordinatalarni o'qib bo'lmadi",
        "ui.support.unsupported_attachment": "Ilova qo'llab-quvvatlanmaydi",
        "ui.support.play_video": "Videoni ko'rish",
        "ui.support.play_video_size": "Videoni ko'rish · {{size}}",
        "ui.support.attachment_load_failed": "Ilovani yuklab bo'lmadi",
        "ui.support.retry": "Qayta urinish",
        "ui.support.media_cant_play": "Bu faylni bu yerda ijro etib bo'lmaydi",
        "ui.support.tab_telegram": "Telegram",
        "ui.support.tab_email": "Email",
        "ui.support.email_search_placeholder": "Email, ism yoki mavzu bo'yicha qidirish",
        "ui.support.unknown_sender": "Noma'lum yuboruvchi",
        "ui.support.matches_customer": "Mos kelgan mijoz: {{name}}",
        "ui.support.sender_not_verified": "Yuboruvchi tasdiqlanmagan",
        "ui.support.cc": "Nusxa: {{addresses}}",
        "ui.support.show_quoted": "Iqtibosni ko'rsatish",
        "ui.support.hide_quoted": "Iqtibosni yashirish",
        "ui.support.delivery_pending": "Hali tasdiqlanmagan",
        "ui.support.email_cut": "Xatning faqat boshi ko'rsatilgan. Yuboruvchidan qolganini qayta yuborishni so'rang.",
        "ui.support.email_cut_see_gmail": "Xatning faqat boshi ko'rsatilgan. To'liq o'qish uchun uni Gmail'da oching.",
        "ui.support.email_see_gmail": "Bu xatni bu yerda ko'rsatib bo'lmaydi. Uni Gmail'da oching.",
        "ui.support.email_ask_resend": (
            "Bu xatni bu yerda ko'rsatib bo'lmaydi. Yuboruvchidan uni qayta yuborishni so'rang."
        ),
        "ui.support.attachment_not_saved": "Saqlanmagan",
        "ui.support.reply_placeholder": "Javob yozing…",
        "ui.support.reply_goes_to": "Javob {{email}} manziliga yuboriladi",
        "ui.support.no_reply_address": "Bu yuboruvchida javob yozish uchun manzil yo'q",
        "ui.support.reply_file_limit": "Ko'pi bilan {{files}} ta fayl, jami {{size}} gacha",
        "ui.support.reply_file_limit_count": "Ko'pi bilan {{files}} ta fayl",
        "ui.support.reply_unknown": "Javob yuborilgan-yuborilmagani noma'lum.",
        "ui.support.reply_unknown_hint": (
            "Yozishmani tekshiring. Matn va fayllarni o'zgartirmasdan «Yuborish» yana bosilsa, xat ikki marta "
            "ketmaydi."
        ),
        "ui.support.reply_to_address": "Kimga: {{email}}",
        "ui.support.reply_send_again": "Yangi xat sifatida yuborish",
        "ui.support.reply_new_email": "Endi «Yuborish» bosilsa, YANGI xat ketadi.",
        "ui.support.reply_new_email_hint": "Oldingi javob yetib borgan bo'lishi mumkin. Avval yozishmani tekshiring.",
        "ui.support.mark_spam": "Spam deb belgilash",
        "ui.support.mark_spam_confirm": (
            "Yuboruvchi spam sifatida yashirilsinmi? Uning keyingi xatlari ham yashirin qoladi."
        ),
        "ui.support.not_spam": "Spam emas",
        "ui.support.show_spam": "Spamni ko'rsatish",
    },
}

if __name__ == "__main__":
    # Guarded so tests can import TRANSLATIONS without writing to a database.
    app = create_app()
    with app.app_context():
        Translation.bulk_create_or_update(TRANSLATIONS, category="ui")
        db.session.commit()
        print(f"Seeded {sum(len(v) for v in TRANSLATIONS.values())} rows into category 'ui'")
