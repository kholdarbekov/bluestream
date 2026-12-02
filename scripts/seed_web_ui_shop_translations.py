"""Seed the shop pages' strings (website redesign step 3, group "shop": /shop, /product/<id>, /cart).

Follows scripts/seed_web_ui_shell_translations.py:
- keys under `web.shop.*` only, en / ru / uz for every key;
- natural Russian, Uzbek Latin with ‘ in o‘/g‘ and ’ for the tutuq belgisi (never ʻ or a straight ');
- customer copy in perk tone, never telling the customer to phone (the Telegram bot is the other channel);
- no price, size or minimum typed here: those come live from the offer facts ({n}, {price}, {amount} placeholders);
- `Translation.bulk_create_or_update` inserts missing rows, updates only these keys and drops their cache entries,
  so a re-run is safe.

The shop FAQ's subscription answer keeps the wording the template used to hard-code per language, minus its "delivery is
always free" clause (2026-11-14 review: the delivery fee is the offer facts' answer, printed beside it).

Run on the dev database (scripts/ is not mounted in the container, so pipe it in):
    docker compose exec -T business_app python - < scripts/seed_web_ui_shop_translations.py
"""

from business_app import create_app, db
from business_app.models.translation import Translation

CATEGORY = "web"

TRANSLATIONS = {
    "en": {
        # /shop
        "web.shop.lead": "Add water to your cart, or order in our Telegram bot if that suits you better.",
        "web.shop.meta_description": (
            "Buy {company} drinking water in bottles with delivery: current prices, the smallest order and answers "
            "to common questions."
        ),
        "web.shop.meta_category": "{category} from {company}: current prices, the smallest order and delivery.",
        "web.shop.page_n": "Page {n}",
        "web.shop.page_prev": "Previous page",
        "web.shop.page_next": "Next page",
        "web.shop.products_title": "Products",
        # The /shop section after the water (spec 2026-11-18 §6.27, verbatim).
        "web.shop.accessories_heading": "Accessories",
        "web.shop.title": "Our products",
        "web.shop.categories": "Categories",
        "web.shop.all_products": "All products",
        "web.shop.pages": "Pages",
        "web.shop.no_products": "Nothing found",
        "web.shop.category_empty_text": "There is nothing in this category yet.",
        "web.shop.itemlist_name": "{company} products",
        "web.shop.search_results": "Search results for “{query}”",
        "web.shop.search_count": "Found: {n}",
        "web.shop.search_clear": "Show all products",
        "web.shop.search_empty_text": "Everything we offer is below.",
        "web.shop.faq_title": "Common questions",
        "web.shop.faq.subscription_q": "What does a subscription give me?",
        "web.shop.faq.subscription_a": (
            "A subscription places each order for you on schedule, so you never run out of water. Subscription "
            "deliveries are billed at the regular price."
        ),
        "web.shop.order_in_bot": "Order in the Telegram bot",
        "web.shop.qty_less": "Fewer",
        "web.shop.qty_more": "More",
        "web.shop.stock_low": "Only {n} left",
        "web.shop.stock_out": "Out of stock",
        # /product/<id>
        "web.shop.product.per_unit": "per unit",
        "web.shop.product.qty_from": "From {n} units",
        "web.shop.product.sum": "Total",
        "web.shop.product.quantity": "Quantity",
        "web.shop.product.add_short": "Add to cart",
        "web.shop.product.volume": "Bottle size",
        "web.shop.product.smallest_order": "Smallest order",
        "web.shop.product.units": "{n} units",
        "web.shop.product.no_deposit": "No deposit",
        "web.shop.product.no_deposit_text": "for the returnable bottle",
        "web.shop.product.delivery_free": "Free delivery",
        "web.shop.product.refund_q": "What happens if there is a quality or fulfillment issue?",
        "web.shop.product.refund_a": "Refunds and replacements follow our published refund policy.",
        "web.shop.product.refund_property": "Refund information",
        "web.shop.product.refund_link": "Refund policy",
        "web.shop.product.quality_link": "How we check our water",
        "web.shop.product.description": "Description",
        "web.shop.product.related_title": "Other sizes",
        "web.shop.product.image_choice": "Show image {n}",
        # /cart
        "web.shop.cart.items_title": "Items in your cart",
        "web.shop.cart.units_one": "{n} item",
        "web.shop.cart.units_other": "{n} items",
        "web.shop.cart.unit_price": "{price} each",
        "web.shop.cart.calculating": "Calculating…",
        "web.shop.cart.courtesy_part": "{qty} × {price} (your price, kept for you)",
        "web.shop.cart.courtesy_thanks": "Thank you for staying with us: we kept your earlier price for this order.",
        "web.shop.cart.qty_label": "Quantity of {name}",
        "web.shop.cart.remove": "Remove {name}",
        "web.shop.cart.removed": "{name} was removed from your cart.",
        "web.shop.cart.undo": "Undo",
        "web.shop.cart.clear": "Clear the cart",
        "web.shop.cart.clear_confirm": "Remove everything from your cart?",
        "web.shop.cart.clear_yes": "Yes, clear it",
        "web.shop.cart.clear_no": "Keep it",
        "web.shop.cart.continue": "Continue shopping",
        "web.shop.cart.summary_title": "Your order",
        "web.shop.cart.items_label": "Subtotal",
        "web.shop.cart.delivery": "Delivery",
        "web.shop.cart.delivery_free": "Free",
        "web.shop.cart.checkout": "Check out",
        "web.shop.cart.login_checkout": "Sign in to check out",
        "web.shop.cart.min_amount_title": "Almost there",
        "web.shop.cart.min_amount_text": "Add {remaining} more to place the order: orders start at {minimum}.",
        "web.shop.cart.min_qty_title": "Check the quantity",
        "web.shop.cart.min_qty_line": "{name}: from {min} units, add {remaining} more.",
        "web.shop.cart.loading": "Loading your cart…",
        "web.shop.cart.load_error": "We couldn’t load your cart.",
        "web.shop.cart.retry": "Try again",
        "web.shop.cart.dropped": "Some items are no longer on sale, so we took them out of your cart.",
        "web.shop.cart.meta": "Your {company} cart: check the items, the delivery and the total, then place your order.",
        "web.shop.cart.update_error": "We couldn’t save that change. Please try again.",
        "web.shop.cart.empty_title": "Your cart is empty",
        "web.shop.cart.empty_text": "Pick your water below, or order in our Telegram bot if that’s easier.",
        "web.shop.cart.title": "Cart",
        "web.shop.cart.total": "Total",
        "web.shop.cart.min_qty_hint": "Order from {min} units",
    },
    "ru": {
        "web.shop.lead": "Добавьте воду в корзину или закажите в Telegram-боте — как удобнее.",
        "web.shop.meta_description": (
            "Питьевая вода {company} в бутылях с доставкой: актуальные цены, минимальный заказ и ответы на частые "
            "вопросы."
        ),
        "web.shop.meta_category": "{category} от {company}: актуальные цены, минимальный заказ и доставка.",
        "web.shop.page_n": "Страница {n}",
        "web.shop.page_prev": "Предыдущая страница",
        "web.shop.page_next": "Следующая страница",
        "web.shop.products_title": "Товары",
        "web.shop.accessories_heading": "Аксессуары",  # NATIVE-READ
        "web.shop.title": "Наши продукты",
        "web.shop.categories": "Категории",
        "web.shop.all_products": "Все продукты",
        "web.shop.pages": "Страницы",
        "web.shop.no_products": "Ничего не нашлось",
        "web.shop.category_empty_text": "В этой категории пока ничего нет.",
        "web.shop.itemlist_name": "Товары {company}",
        "web.shop.search_results": "Результаты поиска «{query}»",
        "web.shop.search_count": "Найдено: {n}",
        "web.shop.search_clear": "Показать все товары",
        "web.shop.search_empty_text": "Ниже — всё, что у нас есть.",
        "web.shop.faq_title": "Частые вопросы",
        "web.shop.faq.subscription_q": "Что даёт подписка?",
        "web.shop.faq.subscription_a": (
            "Подписка сама оформляет заказы по расписанию, поэтому вода не закончится в неподходящий момент. "
            "Доставки по подписке оплачиваются по обычной цене."
        ),
        "web.shop.order_in_bot": "Заказать в Telegram-боте",
        "web.shop.qty_less": "Меньше",
        "web.shop.qty_more": "Больше",
        "web.shop.stock_low": "Осталось {n} шт.",
        "web.shop.stock_out": "Нет в наличии",
        "web.shop.product.per_unit": "за 1 шт.",
        "web.shop.product.qty_from": "От {n} шт.",
        "web.shop.product.sum": "Сумма",
        "web.shop.product.quantity": "Количество",
        "web.shop.product.add_short": "В корзину",
        "web.shop.product.volume": "Объём бутыли",
        "web.shop.product.smallest_order": "Минимальный заказ",
        "web.shop.product.units": "{n} шт.",
        "web.shop.product.no_deposit": "Без залога",
        "web.shop.product.no_deposit_text": "за возвратную бутыль",
        "web.shop.product.delivery_free": "Бесплатная доставка",
        "web.shop.product.refund_q": "Что делать, если с заказом что-то не так?",
        "web.shop.product.refund_a": "Возврат и замену мы проводим по опубликованным условиям возврата.",
        "web.shop.product.refund_property": "Возврат",
        "web.shop.product.refund_link": "Условия возврата",
        "web.shop.product.quality_link": "Как мы проверяем воду",
        "web.shop.product.description": "Описание",
        "web.shop.product.related_title": "Другие объёмы",
        "web.shop.product.image_choice": "Показать фото {n}",
        "web.shop.cart.items_title": "Товары в корзине",
        "web.shop.cart.units_one": "{n} шт.",
        "web.shop.cart.units_other": "{n} шт.",
        "web.shop.cart.unit_price": "{price} за шт.",
        "web.shop.cart.calculating": "Считаем…",  # NATIVE-READ
        "web.shop.cart.courtesy_part": "{qty} × {price} (ваша цена, сохранили для вас)",  # NATIVE-READ
        "web.shop.cart.courtesy_thanks": "Спасибо, что вы с нами: для этого заказа мы сохранили вашу прежнюю цену.",  # NATIVE-READ
        "web.shop.cart.qty_label": "Количество: {name}",
        "web.shop.cart.remove": "Убрать «{name}»",
        "web.shop.cart.removed": "«{name}» убрали из корзины.",
        "web.shop.cart.undo": "Вернуть",
        "web.shop.cart.clear": "Очистить корзину",
        "web.shop.cart.clear_confirm": "Убрать все товары из корзины?",
        "web.shop.cart.clear_yes": "Да, очистить",
        "web.shop.cart.clear_no": "Оставить",
        "web.shop.cart.continue": "Продолжить покупки",
        "web.shop.cart.summary_title": "Ваш заказ",
        "web.shop.cart.items_label": "Товары",
        "web.shop.cart.delivery": "Доставка",
        "web.shop.cart.delivery_free": "Бесплатно",
        "web.shop.cart.checkout": "Оформить заказ",
        "web.shop.cart.login_checkout": "Войти и оформить заказ",
        "web.shop.cart.min_amount_title": "Совсем немного до заказа",
        "web.shop.cart.min_amount_text": "Добавьте товаров ещё на {remaining}: заказ оформляется от {minimum}.",
        "web.shop.cart.min_qty_title": "Уточните количество",
        "web.shop.cart.min_qty_line": "{name}: заказ от {min} шт., добавьте ещё {remaining}.",
        "web.shop.cart.loading": "Загружаем корзину…",
        "web.shop.cart.load_error": "Не удалось загрузить корзину.",
        "web.shop.cart.retry": "Попробовать снова",
        "web.shop.cart.dropped": "Некоторых товаров больше нет в продаже — мы убрали их из корзины.",
        "web.shop.cart.meta": "Корзина {company}: проверьте товары, доставку и итоговую сумму, затем оформите заказ.",
        "web.shop.cart.update_error": "Не удалось сохранить изменение. Попробуйте ещё раз.",
        "web.shop.cart.empty_title": "В корзине пока пусто",
        "web.shop.cart.empty_text": "Выберите воду ниже — или закажите в Telegram-боте, если так удобнее.",
        "web.shop.cart.title": "Корзина",
        "web.shop.cart.total": "Итого",
        "web.shop.cart.min_qty_hint": "Заказ от {min} шт.",
    },
    "uz": {
        "web.shop.lead": "Suvni savatga qo‘shing yoki qulay bo‘lsa, Telegram-botda buyurtma bering.",
        "web.shop.meta_description": (
            "{company} ichimlik suvi idishlarda, yetkazib berish bilan: joriy narxlar, eng kichik buyurtma va ko‘p "
            "so‘raladigan savollarga javoblar."
        ),
        "web.shop.meta_category": "{company}dan {category}: joriy narxlar, eng kichik buyurtma va yetkazib berish.",
        "web.shop.page_n": "{n}-sahifa",
        "web.shop.page_prev": "Oldingi sahifa",
        "web.shop.page_next": "Keyingi sahifa",
        "web.shop.products_title": "Mahsulotlar",
        "web.shop.accessories_heading": "Aksessuarlar",  # NATIVE-READ
        "web.shop.title": "Bizning mahsulotlarimiz",
        "web.shop.categories": "Toifalar",
        "web.shop.all_products": "Barcha mahsulotlar",
        "web.shop.pages": "Sahifalar",
        "web.shop.no_products": "Hech narsa topilmadi",
        "web.shop.category_empty_text": "Bu toifada hozircha hech narsa yo‘q.",
        "web.shop.itemlist_name": "{company} mahsulotlari",
        "web.shop.search_results": "«{query}» bo‘yicha qidiruv natijalari",
        "web.shop.search_count": "Topildi: {n}",
        "web.shop.search_clear": "Barcha mahsulotlarni ko‘rsatish",
        "web.shop.search_empty_text": "Bizdagi barcha mahsulotlar quyida.",
        "web.shop.faq_title": "Ko‘p so‘raladigan savollar",
        "web.shop.faq.subscription_q": "Obuna nima beradi?",
        "web.shop.faq.subscription_a": (
            "Obuna buyurtmalarni jadval bo‘yicha o‘zi beradi, shuning uchun suv tugab qolmaydi. Obuna bo‘yicha "
            "yetkazishlar oddiy narxda hisoblanadi."
        ),
        "web.shop.order_in_bot": "Telegram-botda buyurtma berish",
        "web.shop.qty_less": "Kamroq",
        "web.shop.qty_more": "Ko‘proq",
        "web.shop.stock_low": "Faqat {n} dona qoldi",
        "web.shop.stock_out": "Hozircha mavjud emas",
        "web.shop.product.per_unit": "1 dona uchun",
        "web.shop.product.qty_from": "{n} donadan",
        "web.shop.product.sum": "Jami",
        "web.shop.product.quantity": "Miqdor",
        "web.shop.product.add_short": "Savatga",
        "web.shop.product.volume": "Idish hajmi",
        "web.shop.product.smallest_order": "Eng kichik buyurtma",
        "web.shop.product.units": "{n} dona",
        "web.shop.product.no_deposit": "Garovsiz",
        "web.shop.product.no_deposit_text": "qaytariladigan idish uchun",
        "web.shop.product.delivery_free": "Bepul yetkazib berish",
        "web.shop.product.refund_q": "Buyurtmada muammo bo‘lsa, nima qilinadi?",
        "web.shop.product.refund_a": "Qaytarish va almashtirish e’lon qilingan qaytarish shartlari asosida amalga oshiriladi.",
        "web.shop.product.refund_property": "Qaytarish",
        "web.shop.product.refund_link": "Qaytarish shartlari",
        "web.shop.product.quality_link": "Suvni qanday tekshiramiz",
        "web.shop.product.description": "Tavsif",
        "web.shop.product.related_title": "Boshqa hajmlar",
        "web.shop.product.image_choice": "{n}-rasmni ko‘rsatish",
        "web.shop.cart.items_title": "Savatdagi mahsulotlar",
        "web.shop.cart.units_one": "{n} dona",
        "web.shop.cart.units_other": "{n} dona",
        "web.shop.cart.unit_price": "Donasi {price}",
        "web.shop.cart.calculating": "Hisoblanmoqda…",  # NATIVE-READ
        "web.shop.cart.courtesy_part": "{qty} × {price} (sizning narxingiz, siz uchun saqlab qoldik)",  # NATIVE-READ
        "web.shop.cart.courtesy_thanks": "Biz bilan qolganingiz uchun rahmat: bu buyurtma uchun avvalgi narxingizni saqlab qoldik.",  # NATIVE-READ
        "web.shop.cart.qty_label": "Miqdor: {name}",
        "web.shop.cart.remove": "«{name}»ni olib tashlash",
        "web.shop.cart.removed": "«{name}» savatdan olib tashlandi.",
        "web.shop.cart.undo": "Qaytarish",
        "web.shop.cart.clear": "Savatni tozalash",
        "web.shop.cart.clear_confirm": "Savatdagi hamma mahsulotlar olib tashlansinmi?",
        "web.shop.cart.clear_yes": "Ha, tozalash",
        "web.shop.cart.clear_no": "Qoldirish",
        "web.shop.cart.continue": "Xaridni davom ettirish",
        "web.shop.cart.summary_title": "Buyurtmangiz",
        "web.shop.cart.items_label": "Mahsulotlar",
        "web.shop.cart.delivery": "Yetkazib berish",
        "web.shop.cart.delivery_free": "Bepul",
        "web.shop.cart.checkout": "Buyurtmani rasmiylashtirish",
        "web.shop.cart.login_checkout": "Kirish va buyurtma berish",
        "web.shop.cart.min_amount_title": "Buyurtmagacha oz qoldi",
        "web.shop.cart.min_amount_text": "Yana {remaining}lik mahsulot qo‘shing: buyurtma {minimum}dan boshlanadi.",
        "web.shop.cart.min_qty_title": "Miqdorni tekshiring",
        "web.shop.cart.min_qty_line": "{name}: kamida {min} dona, yana {remaining} dona qo‘shing.",
        "web.shop.cart.loading": "Savat yuklanmoqda…",
        "web.shop.cart.load_error": "Savatni yuklab bo‘lmadi.",
        "web.shop.cart.retry": "Qayta urinish",
        "web.shop.cart.dropped": "Ayrim mahsulotlar endi sotuvda yo‘q, ularni savatdan olib tashladik.",
        "web.shop.cart.meta": "{company} savati: mahsulotlar, yetkazib berish va jami summani tekshiring, so‘ng buyurtma bering.",
        "web.shop.cart.update_error": "O‘zgarishni saqlab bo‘lmadi. Qaytadan urinib ko‘ring.",
        "web.shop.cart.empty_title": "Savat hozircha bo‘sh",
        "web.shop.cart.empty_text": "Quyidan suvni tanlang yoki qulay bo‘lsa, Telegram-botda buyurtma bering.",
        "web.shop.cart.title": "Savat",
        "web.shop.cart.total": "Jami",
        "web.shop.cart.min_qty_hint": "Kamida {min} dona",
    },
}

if __name__ == "__main__":
    # Guarded so tests can import TRANSLATIONS without writing to a database.
    app = create_app()
    with app.app_context():
        Translation.bulk_create_or_update(TRANSLATIONS, category=CATEGORY)
        db.session.commit()
        print(f"Seeded {sum(len(v) for v in TRANSLATIONS.values())} rows into category '{CATEGORY}'")
