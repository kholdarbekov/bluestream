"""Seed the admin-UI `product_categories` i18next namespace (category='ui_product_categories').

The admin UI serves the `product_categories` namespace from Translation rows
with category='ui_product_categories' and BARE keys (see
AdminUiTranslationService). These are the keys used by the admin
ProductCategories page. English values here MUST match the inline
t(key, { defaultValue: '...' }) fallback strings in
admin_ui/src/pages/ProductCategories.js.

Run inside the business_app container (scripts/ is not mounted, so pipe it in):
    docker compose exec -T business_app python - < scripts/seed_ui_product_categories_translations.py
Then restart business_app so the translations API serves them:
    docker compose restart business_app
"""

from business_app import create_app
from business_app.models.translation import Translation

UI_PRODUCT_CATEGORIES_CATEGORY = "ui_product_categories"

UI_PRODUCT_CATEGORIES_TRANSLATIONS = {
    "en": {
        "total_categories": "Total Categories",
        "active_categories": "Active Categories",
        "total_products": "Total Products",
        "search_placeholder": "Search categories...",
        "add_category": "Add Category",
        "id": "ID",
        "name": "Name",
        "sort_order": "Sort Order",
        "products": "Products",
        "product_singular": "product",
        "product_plural": "products",
        "status": "Status",
        "active": "Active",
        "inactive": "Inactive",
        "created": "Created",
        "actions": "Actions",
        "view_details": "View Details",
        "edit_category": "Edit Category",
        "delete_category": "Delete Category",
        "delete_category_title": "Delete Category?",
        "delete_category_has_products": "This category has {{count}} product(s). The category will be deactivated instead of deleted.",
        "error_kind_locked": "A category's kind cannot be changed once it holds products.",
        # The "Turi" (kind) select (spec 2026-11-18 §6.23).
        "category_kind": "Kind",
        "category_kind_water": "Water",
        "category_kind_accessory": "Accessory",
        "category_kind_locked_help": "Fixed once the category holds products.",
        "delete_category_confirm": 'Are you sure you want to delete "{{name}}"?',
        "deactivate": "Deactivate",
        "delete": "Delete",
        "category_details_title": "Category Details - {{name}}",
        "id_label": "ID:",
        "sort_order_label": "Sort Order:",
        "products_label": "Products:",
        "status_label": "Status:",
        "description": "Description",
        "icon": "Icon",
        "close": "Close",
        "add_new_category": "Add New Category",
        "tab_uzbek": "Uzbek (Default)",
        "tab_russian": "Russian",
        "tab_english": "English",
        "name_uz": "Category Name (Uzbek)",
        "name_required": "Please enter category name",
        "name_placeholder": "Enter category name",
        "description_uz": "Description (Uzbek)",
        "description_placeholder": "Enter category description...",
        "name_ru": "Category Name (Russian)",
        "name_ru_placeholder": "Enter Russian category name",
        "description_ru": "Description (Russian)",
        "description_ru_placeholder": "Enter Russian description...",
        "name_en": "Category Name (English)",
        "name_en_placeholder": "Enter English category name",
        "description_en": "Description (English)",
        "description_en_placeholder": "Enter English description...",
        "icon_url": "Icon URL (optional)",
        "icon_url_placeholder": "Enter icon URL...",
        "cancel": "Cancel",
        "create_category": "Create Category",
        "update_category": "Update Category",
        "edit_category_title": "Edit Category - {{name}}",
        "showing_range": "{{from}}-{{to}} of {{total}} categories",
        "created_toast": "Category created successfully",
        "create_failed": "Failed to create category",
        "updated_toast": "Category updated successfully",
        "update_failed": "Failed to update category",
        "deleted_toast": "Category deleted successfully",
        "delete_failed": "Failed to delete category",
    },
    "uz": {
        "total_categories": "Jami kategoriyalar",
        "active_categories": "Faol kategoriyalar",
        "total_products": "Jami mahsulotlar",
        "search_placeholder": "Kategoriyalarni qidirish...",
        "add_category": "Kategoriya qo'shish",
        "id": "ID",
        "name": "Nomi",
        "sort_order": "Tartib raqami",
        "products": "Mahsulotlar",
        "product_singular": "mahsulot",
        "product_plural": "mahsulot",
        "status": "Holati",
        "active": "Faol",
        "inactive": "Nofaol",
        "created": "Yaratilgan",
        "actions": "Amallar",
        "view_details": "Batafsil ko'rish",
        "edit_category": "Kategoriyani tahrirlash",
        "delete_category": "Kategoriyani o'chirish",
        "delete_category_title": "Kategoriya o'chirilsinmi?",
        "delete_category_has_products": "Ushbu kategoriyada {{count}} ta mahsulot mavjud. Kategoriya o'chirish o'rniga faolsizlantiriladi.",
        "error_kind_locked": "Kategoriyada mahsulotlar bo'lsa, uning turini o'zgartirib bo'lmaydi.",  # NATIVE-READ
        "category_kind": "Turi",  # NATIVE-READ
        "category_kind_water": "Suv",  # NATIVE-READ
        "category_kind_accessory": "Aksessuar",  # NATIVE-READ
        "category_kind_locked_help": "Kategoriyada mahsulotlar paydo bo'lgach, turi o'zgarmaydi.",  # NATIVE-READ
        "delete_category_confirm": '"{{name}}" kategoriyasini o\'chirishga ishonchingiz komilmi?',
        "deactivate": "Faolsizlantirish",
        "delete": "O'chirish",
        "category_details_title": "Kategoriya tafsilotlari - {{name}}",
        "id_label": "ID:",
        "sort_order_label": "Tartib raqami:",
        "products_label": "Mahsulotlar:",
        "status_label": "Holati:",
        "description": "Tavsif",
        "icon": "Belgi",
        "close": "Yopish",
        "add_new_category": "Yangi kategoriya qo'shish",
        "tab_uzbek": "O'zbekcha (Standart)",
        "tab_russian": "Ruscha",
        "tab_english": "Inglizcha",
        "name_uz": "Kategoriya nomi (O'zbekcha)",
        "name_required": "Kategoriya nomini kiriting",
        "name_placeholder": "Kategoriya nomini kiriting",
        "description_uz": "Tavsif (O'zbekcha)",
        "description_placeholder": "Kategoriya tavsifini kiriting...",
        "name_ru": "Kategoriya nomi (Ruscha)",
        "name_ru_placeholder": "Ruscha kategoriya nomini kiriting",
        "description_ru": "Tavsif (Ruscha)",
        "description_ru_placeholder": "Ruscha tavsifni kiriting...",
        "name_en": "Kategoriya nomi (Inglizcha)",
        "name_en_placeholder": "Inglizcha kategoriya nomini kiriting",
        "description_en": "Tavsif (Inglizcha)",
        "description_en_placeholder": "Inglizcha tavsifni kiriting...",
        "icon_url": "Belgi URL (ixtiyoriy)",
        "icon_url_placeholder": "Belgi URL manzilini kiriting...",
        "cancel": "Bekor qilish",
        "create_category": "Kategoriya yaratish",
        "update_category": "Kategoriyani yangilash",
        "edit_category_title": "Kategoriyani tahrirlash - {{name}}",
        "showing_range": "{{total}} tadan {{from}}-{{to}} kategoriya",
        "created_toast": "Kategoriya muvaffaqiyatli yaratildi",
        "create_failed": "Kategoriyani yaratib bo'lmadi",
        "updated_toast": "Kategoriya muvaffaqiyatli yangilandi",
        "update_failed": "Kategoriyani yangilab bo'lmadi",
        "deleted_toast": "Kategoriya muvaffaqiyatli o'chirildi",
        "delete_failed": "Kategoriyani o'chirib bo'lmadi",
    },
    "ru": {
        "total_categories": "Всего категорий",
        "active_categories": "Активные категории",
        "total_products": "Всего товаров",
        "search_placeholder": "Поиск категорий...",
        "add_category": "Добавить категорию",
        "id": "ID",
        "name": "Название",
        "sort_order": "Порядок сортировки",
        "products": "Товары",
        "product_singular": "товар",
        "product_plural": "товаров",
        "status": "Статус",
        "active": "Активна",
        "inactive": "Неактивна",
        "created": "Создано",
        "actions": "Действия",
        "view_details": "Подробнее",
        "edit_category": "Редактировать категорию",
        "delete_category": "Удалить категорию",
        "delete_category_title": "Удалить категорию?",
        "delete_category_has_products": "В этой категории {{count}} товар(ов). Категория будет деактивирована вместо удаления.",
        "error_kind_locked": "Тип категории нельзя изменить, пока в ней есть товары.",  # NATIVE-READ
        "category_kind": "Тип",  # NATIVE-READ
        "category_kind_water": "Вода",  # NATIVE-READ
        "category_kind_accessory": "Аксессуар",  # NATIVE-READ
        "category_kind_locked_help": "Тип не меняется, когда в категории есть товары.",  # NATIVE-READ
        "delete_category_confirm": 'Вы уверены, что хотите удалить "{{name}}"?',
        "deactivate": "Деактивировать",
        "delete": "Удалить",
        "category_details_title": "Детали категории - {{name}}",
        "id_label": "ID:",
        "sort_order_label": "Порядок сортировки:",
        "products_label": "Товары:",
        "status_label": "Статус:",
        "description": "Описание",
        "icon": "Иконка",
        "close": "Закрыть",
        "add_new_category": "Добавить новую категорию",
        "tab_uzbek": "Узбекский (по умолчанию)",
        "tab_russian": "Русский",
        "tab_english": "Английский",
        "name_uz": "Название категории (узб.)",
        "name_required": "Введите название категории",
        "name_placeholder": "Введите название категории",
        "description_uz": "Описание (узб.)",
        "description_placeholder": "Введите описание категории...",
        "name_ru": "Название категории (рус.)",
        "name_ru_placeholder": "Введите название категории на русском",
        "description_ru": "Описание (рус.)",
        "description_ru_placeholder": "Введите описание на русском...",
        "name_en": "Название категории (англ.)",
        "name_en_placeholder": "Введите название категории на английском",
        "description_en": "Описание (англ.)",
        "description_en_placeholder": "Введите описание на английском...",
        "icon_url": "URL иконки (необязательно)",
        "icon_url_placeholder": "Введите URL иконки...",
        "cancel": "Отмена",
        "create_category": "Создать категорию",
        "update_category": "Обновить категорию",
        "edit_category_title": "Редактировать категорию - {{name}}",
        "showing_range": "{{from}}-{{to}} из {{total}} категорий",
        "created_toast": "Категория успешно создана",
        "create_failed": "Не удалось создать категорию",
        "updated_toast": "Категория успешно обновлена",
        "update_failed": "Не удалось обновить категорию",
        "deleted_toast": "Категория успешно удалена",
        "delete_failed": "Не удалось удалить категорию",
    },
}


def _rows_other_pages_hold() -> set[tuple[str, str, str]]:
    """The `(key, language, category)` of every row of this seed's keys that another category holds.

    `translations` is unique on (key, language) alone, while the admin UI serves each scoped namespace from its own
    category with BARE keys (AdminUiTranslationService). Several keys of this page (`created`, `name_required`,
    `search_placeholder`, ...) are also the Time slots, Try-outs and Bottle tracking pages' keys, and the shared upsert
    rewrites a row's value AND category, so writing them would take those pages' copy away.
    """
    keys = {key for translations in UI_PRODUCT_CATEGORIES_TRANSLATIONS.values() for key in translations}
    rows = Translation.query.filter(
        Translation.key.in_(keys), Translation.category != UI_PRODUCT_CATEGORIES_CATEGORY
    ).all()
    return {(row.key, row.language, row.category) for row in rows}


def seed_ui_product_categories_translations(user_id: int | None = None) -> list[tuple[str, str, str]]:
    """Upsert the ui_product_categories admin-UI translations (idempotent), leaving every row another admin page holds
    as it is. Returns those rows, `(key, language, category)`, sorted."""
    held = _rows_other_pages_hold()
    held_pairs = {(key, language) for key, language, _ in held}
    own = {
        language: {key: value for key, value in translations.items() if (key, language) not in held_pairs}
        for language, translations in UI_PRODUCT_CATEGORIES_TRANSLATIONS.items()
    }
    Translation.bulk_create_or_update(own, category=UI_PRODUCT_CATEGORIES_CATEGORY, user_id=user_id)
    return sorted(held)


def main() -> None:
    app = create_app()
    with app.app_context():
        skipped = seed_ui_product_categories_translations()
        total = len(UI_PRODUCT_CATEGORIES_TRANSLATIONS["en"])
        print(f"Seeded {total} ui_product_categories translation keys (x3 languages), less {len(skipped)} rows.")
        for key, language, category in skipped:
            print(f"  skipped {key} [{language}]: held by {category}")


if __name__ == "__main__":
    main()
