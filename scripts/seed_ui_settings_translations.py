"""Seed the admin-UI `settings` i18next namespace (category 'ui_settings'): the Settings page (spec 2026-12-13 §7).

Rows are stored as `ui_settings.<key>` and served under the bare key; the page reads them as `t('settings:<key>',
'English fallback')` (admin_ui/src/pages/settings/). Three families:

* the page chrome (`CHROME`): every literal `t('settings:...', '...')` call of the page; English byte-equal to its
  fallback;
* the registry's words, read through admin_ui/src/pages/settings/settingWords.js with the registry's English as the
  fallback: `setting.<KEY>.label|description|warning`, `group.<id>.label|description`, `group.<id>.link.<slug>`,
  `section.<group>.<slug>`. English is taken from `shared/settings` (never retyped); uz/ru come from
  scripts/ui_settings_translations/<group>.py;
* `unit.<unit>` (`UNITS`) and `service.<name>` (`SERVICES`, English = settingValues.js `SERVICE_LABELS`).

A registered setting, group, section or unit with no uz/ru copy stops the seed (`MissingTranslation`) before anything
is written. Idempotent (an upsert). tests/unit/test_settings_ui_translation_seed.py pins all of it.

Run inside the business_app container. `scripts/` is neither in the image nor mounted and this seed imports its
package, so copy the folder in (never pipe it over stdin):

    docker compose exec -T business_app rm -rf /tmp/scripts
    docker compose cp scripts business_app:/tmp/scripts
    docker compose exec -T -e PYTHONPATH=/app business_app python /tmp/scripts/seed_ui_settings_translations.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:  # run as a file, Python adds it; loaded by the pin test, it does not
    sys.path.insert(0, _HERE)

from business_app.services.admin_ui_translation_service import AdminUiTranslationService  # noqa: E402
from shared.settings import GROUPS, REGISTRY  # noqa: E402
from shared.settings.types import SERVICES as SERVICE_NAMES  # noqa: E402
from ui_settings_translations import BY_GROUP  # noqa: E402

NAMESPACE = "settings"
# Read by tests/unit/test_admin_ui_page_key_bleed.py, which walks every scripts/seed_ui_*.py by its category.
UI_SETTINGS_CATEGORY = AdminUiTranslationService.category_for(NAMESPACE)
LANGUAGES = ("en", "uz", "ru")

# The page's own words: key -> {en, uz, ru}. English = the call site's fallback, byte for byte.
CHROME = {
    "page.title": {"en": "Settings", "uz": "Sozlamalar", "ru": "Настройки"},
    "page.description": {
        "en": "Business rules and operating limits. A change applies to every service within seconds, or after the "
        "restart its row names.",
        "uz": "Biznes qoidalari va ish cheklovlari. O'zgarish bir necha soniyada barcha xizmatlarda kuchga kiradi yoki "
        "qatorida ko'rsatilgan xizmat qayta ishga tushirilgandan keyin.",
        "ru": "Бизнес-правила и рабочие ограничения. Изменение вступает в силу во всех сервисах в течение нескольких "
        "секунд или после перезапуска, указанного в строке настройки.",
    },
    "page.load_failed": {
        "en": "Could not load the settings",
        "uz": "Sozlamalarni yuklab bo'lmadi",
        "ru": "Не удалось загрузить настройки",
    },
    "nav.search_placeholder": {"en": "Search settings", "uz": "Sozlamalarni qidirish", "ru": "Поиск настроек"},
    "nav.matches": {"en": "Matches", "uz": "Mos keladiganlar", "ru": "Совпадения"},
    "nav.errors": {"en": "Refused values", "uz": "Qabul qilinmagan qiymatlar", "ru": "Отклонённые значения"},
    "nav.unsaved": {"en": "Unsaved changes", "uz": "Saqlanmagan o'zgarishlar", "ru": "Несохранённые изменения"},
    "nav.modified": {
        "en": "Changed from the default",
        "uz": "Standart qiymatdan o'zgartirilgan",
        "ru": "Изменено относительно значения по умолчанию",
    },
    "search.no_results": {
        "en": "No setting matches your search",
        "uz": "Qidiruvingizga mos sozlama topilmadi",
        "ru": "Нет настроек по вашему запросу",
    },
    "group.empty": {
        "en": "No settings in this group yet",
        "uz": "Bu guruhda hali sozlamalar yo'q",
        "ru": "В этой группе пока нет настроек",
    },
    "group.also_on": {
        "en": "Also set on:",
        "uz": "Bu sahifalarda ham sozlanadi:",
        "ru": "Также настраивается на страницах:",
    },
    "tag.modified": {"en": "Modified", "uz": "O'zgartirilgan", "ru": "Изменено"},
    "tag.from_env": {"en": "From .env", "uz": ".env faylidan", "ru": "Из .env"},
    "tag.unsaved": {"en": "Unsaved", "uz": "Saqlanmagan", "ru": "Не сохранено"},
    "tag.restart": {
        "en": "Restart: {{services}}",
        "uz": "Qayta ishga tushirish: {{services}}",
        "ru": "Перезапуск: {{services}}",
    },
    "tag.restart_any": {
        "en": "Applies after restart",
        "uz": "Qayta ishga tushirilgandan keyin kuchga kiradi",
        "ru": "Применяется после перезапуска",
    },
    "row.default": {"en": "Default: {{value}}", "uz": "Standart: {{value}}", "ru": "По умолчанию: {{value}}"},
    "row.changed_by": {
        "en": "Changed by {{name}} on {{date}}",
        "uz": "{{date}} kuni {{name}} o'zgartirgan",
        "ru": "Изменено: {{name}}, {{date}}",
    },
    "row.unknown_user": {"en": "unknown", "uz": "noma'lum", "ru": "неизвестно"},
    "row.has_warning": {"en": "Has a warning", "uz": "Ogohlantirish bor", "ru": "Есть предупреждение"},
    "row.undo": {"en": "Undo change", "uz": "O'zgarishni bekor qilish", "ru": "Отменить изменение"},
    "row.reset": {
        "en": "Reset to default",
        "uz": "Standart qiymatga qaytarish",
        "ru": "Вернуть значение по умолчанию",
    },
    "row.reset_confirm": {
        "en": "Reset to the default ({{value}})?",
        "uz": "Standart qiymatga ({{value}}) qaytarilsinmi?",
        "ru": "Вернуть значение по умолчанию ({{value}})?",
    },
    "action.cancel": {"en": "Cancel", "uz": "Bekor qilish", "ru": "Отмена"},
    "save_bar.unsaved": {
        "en": "Unsaved changes: {{count}}",
        "uz": "Saqlanmagan o'zgarishlar: {{count}}",
        "ru": "Несохранённых изменений: {{count}}",
    },
    "save_bar.fix_errors": {
        "en": "Fix the highlighted values before saving.",
        "uz": "Saqlashdan oldin belgilangan qiymatlarni tuzating.",
        "ru": "Исправьте выделенные значения перед сохранением.",
    },
    "save_bar.discard": {"en": "Discard", "uz": "Tashlab yuborish", "ru": "Отбросить"},
    "save_bar.save": {"en": "Review and save", "uz": "Ko'rib chiqish va saqlash", "ru": "Проверить и сохранить"},
    "confirm.title": {"en": "Review changes", "uz": "O'zgarishlarni ko'rib chiqing", "ru": "Проверьте изменения"},
    "confirm.intro": {
        "en": "These values apply to every service. Check them before saving.",
        "uz": "Bu qiymatlar barcha xizmatlarga taalluqli. Saqlashdan oldin tekshiring.",
        "ru": "Эти значения действуют во всех сервисах. Проверьте их перед сохранением.",
    },
    "confirm.ok": {"en": "Save changes", "uz": "O'zgarishlarni saqlash", "ru": "Сохранить изменения"},
    "toast.saved": {"en": "Settings saved", "uz": "Sozlamalar saqlandi", "ru": "Настройки сохранены"},
    "toast.saved_restart": {
        "en": "Saved. Takes effect after a restart of: {{services}}",
        "uz": "Saqlandi. Quyidagilar qayta ishga tushirilgandan keyin kuchga kiradi: {{services}}",
        "ru": "Сохранено. Вступит в силу после перезапуска: {{services}}",
    },
    "toast.reset": {
        "en": "Reset to the default",
        "uz": "Standart qiymatga qaytarildi",
        "ru": "Возвращено значение по умолчанию",
    },
    "error.save_failed": {
        "en": "Could not save the settings",
        "uz": "Sozlamalarni saqlab bo'lmadi",
        "ru": "Не удалось сохранить настройки",
    },
    "error.invalid_json": {"en": "Not valid JSON", "uz": "JSON noto'g'ri", "ru": "Некорректный JSON"},
    "error.whole_numbers": {"en": "Whole numbers only", "uz": "Faqat butun sonlar", "ru": "Только целые числа"},
    "error.at_least": {
        "en": "Must be at least {{min}}",
        "uz": "Kamida {{min}} bo'lishi kerak",
        "ru": "Должно быть не меньше {{min}}",
    },
    "error.at_most": {
        "en": "Must be at most {{max}}",
        "uz": "Ko'pi bilan {{max}} bo'lishi kerak",
        "ru": "Должно быть не больше {{max}}",
    },
    "control.list_placeholder": {
        "en": "Type a value and press Enter",
        "uz": "Qiymatni yozib, Enter tugmasini bosing",
        "ru": "Введите значение и нажмите Enter",
    },
    "value.empty": {"en": "(empty)", "uz": "(bo'sh)", "ru": "(пусто)"},
    "value.on": {"en": "On", "uz": "Yoqilgan", "ru": "Вкл."},
    "value.off": {"en": "Off", "uz": "O'chiq", "ru": "Выкл."},
}

# `unit.<unit>`: every unit a def names. English = the unit as the registry writes it (the page's fallback).
UNITS = {
    "UZS": {"uz": "so'm", "ru": "сум"},
    "min": {"uz": "daq.", "ru": "мин"},
    "days": {"uz": "kun", "ru": "дн."},
    "hours": {"uz": "soat", "ru": "ч"},
    "products": {"uz": "ta mahsulot", "ru": "товаров"},
    "units": {"uz": "dona", "ru": "шт."},
    "orders": {"uz": "ta buyurtma", "ru": "заказов"},
    "addresses": {"uz": "ta manzil", "ru": "адресов"},
    "meters": {"uz": "m", "ru": "м"},
    "seconds": {"uz": "soniya", "ru": "сек"},
    "outlets": {"uz": "ta savdo nuqtasi", "ru": "точек"},
    "km": {"uz": "km", "ru": "км"},
    "bottles": {"uz": "ta idish", "ru": "бутылей"},
    "calls/day": {"uz": "so'rov/kun", "ru": "запросов/день"},
    "characters": {"uz": "belgi", "ru": "симв."},
    "reminders": {"uz": "ta eslatma", "ru": "напоминаний"},
    "lines": {"uz": "ta qator", "ru": "строк"},
    "taps": {"uz": "ta bosish", "ru": "нажатий"},
    "deliveries": {"uz": "ta yetkazish", "ru": "доставок"},
    "customers": {"uz": "ta mijoz", "ru": "клиентов"},
    "requests": {"uz": "ta so'rov", "ru": "запросов"},
    "km/h": {"uz": "km/soat", "ru": "км/ч"},
    "months": {"uz": "oy", "ru": "мес."},
    "%": {"uz": "%", "ru": "%"},
    "entries": {"uz": "ta yozuv", "ru": "записей"},
    "bytes": {"uz": "bayt", "ru": "байт"},
    "files": {"uz": "ta fayl", "ru": "файлов"},
    "trips": {"uz": "ta reys", "ru": "рейсов"},
    "claims": {"uz": "ta so'rov", "ru": "заявок"},
    "rows": {"uz": "ta qator", "ru": "строк"},
    "MB": {"uz": "MB", "ru": "МБ"},
    "reviews": {"uz": "ta sharh", "ru": "отзывов"},
    "photos": {"uz": "ta rasm", "ru": "фото"},
    "posts": {"uz": "ta maqola", "ru": "статей"},
    "subscriptions": {"uz": "ta obuna", "ru": "подписок"},
}

# `service.<name>`: the processes a setting names. English = settingValues.js `SERVICE_LABELS`.
SERVICES = {
    "business_app": {"en": "Backend", "uz": "Server", "ru": "Сервер"},
    "celery_worker": {
        "en": "Celery worker",
        "uz": "Fon vazifalari (Celery worker)",
        "ru": "Фоновые задачи (Celery worker)",
    },
    "celery_beat": {
        "en": "Celery beat",
        "uz": "Vazifalar rejalashtiruvchisi (Celery beat)",
        "ru": "Планировщик задач (Celery beat)",
    },
    "telegram_bot": {"en": "Customer bot", "uz": "Mijozlar boti", "ru": "Клиентский бот"},
    "staff_bot": {"en": "Staff bot", "uz": "Xodimlar boti", "ru": "Бот сотрудников"},
    "admin_ui": {"en": "Admin UI", "uz": "Admin panel", "ru": "Панель администратора"},
}


class MissingTranslation(KeyError):
    """A registry string with no uz/ru copy: add it to scripts/ui_settings_translations/<group>.py first."""


def section_slug(section: str) -> str:
    """settingValues.js `sectionSlug`: the stable key of a section name."""
    return re.sub(r"[^a-z0-9]+", "_", str(section or "general").lower()).strip("_") or "general"


def section_english(section: str) -> str:
    """settingWords.js `humanize`: the English a section shows before it is seeded ("cash_on_delivery" ->
    "Cash on delivery")."""
    words = str(section or "general").replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def _copy(table: dict, key: str, where: str) -> dict:
    try:
        entry = table[key]
    except KeyError:
        raise MissingTranslation(f"{where}: no uz/ru copy for {key!r}") from None
    if set(entry) != {"uz", "ru"}:
        raise MissingTranslation(f"{where}: {key!r} needs exactly uz and ru, has {sorted(entry)}")
    return entry


def build_table() -> dict[str, dict[str, str]]:
    """`{language: {key: value}}` for the whole namespace, from the registry and the uz/ru modules."""
    table: dict[str, dict[str, str]] = {language: {} for language in LANGUAGES}

    def put(key: str, en: str, uz: str, ru: str) -> None:
        for language, value in (("en", en), ("uz", uz), ("ru", ru)):
            if not value or not value.strip():
                raise MissingTranslation(f"{key}: empty {language}")
            table[language][key] = value

    for key, langs in CHROME.items():
        put(key, langs["en"], langs["uz"], langs["ru"])
    for name in SERVICE_NAMES:
        langs = SERVICES[name]
        put(f"service.{name}", langs["en"], langs["uz"], langs["ru"])

    for group in GROUPS:
        module = BY_GROUP[group.id]
        where = f"scripts/ui_settings_translations/{group.id}.py"
        for field in ("label", "description"):
            put(
                f"group.{group.id}.{field}",
                getattr(group, field),
                module.GROUP["uz"][field],
                module.GROUP["ru"][field],
            )
        for page in group.related_pages:
            langs = _copy(module.LINKS, page.slug, where)
            put(f"group.{group.id}.link.{page.slug}", page.label, langs["uz"], langs["ru"])

    for definition in REGISTRY.values():
        module = BY_GROUP[definition.group]
        where = f"scripts/ui_settings_translations/{definition.group}.py"
        langs = _copy(module.SETTINGS, definition.key, where)
        fields = ("label", "description") + (("warning",) if definition.warning else ())
        for field in fields:
            put(
                f"setting.{definition.key}.{field}",
                getattr(definition, field),
                langs["uz"].get(field, ""),
                langs["ru"].get(field, ""),
            )
        section = _copy(module.SECTIONS, definition.section, where)
        put(
            f"section.{definition.group}.{section_slug(definition.section)}",
            section_english(definition.section),
            section["uz"],
            section["ru"],
        )
        if definition.unit:
            unit = _copy(UNITS, definition.unit, "UNITS in scripts/seed_ui_settings_translations.py")
            put(f"unit.{definition.unit}", definition.unit, unit["uz"], unit["ru"])

    return table


def seed_ui_settings_translations(user_id: int | None = None) -> dict[str, dict[str, str]]:
    """Upsert the whole `settings` namespace (idempotent); returns what it wrote."""
    table = build_table()
    AdminUiTranslationService.seed_namespace(NAMESPACE, table, user_id=user_id)
    return table


def main() -> None:
    from business_app import create_app

    app = create_app()
    with app.app_context():
        table = seed_ui_settings_translations()
        print(f"Seeded {sum(len(rows) for rows in table.values())} ui_settings translation rows "
              f"({len(table['en'])} keys x {len(table)} languages).")


if __name__ == "__main__":
    main()
