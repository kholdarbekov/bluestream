"""uz/ru copy of the Settings group `orders` (English: the registry). See __init__.py for the shape."""

GROUP = {
    "uz": {
        "label": "Buyurtmalar",
        "description": "Eng kam buyurtma, mahsulot va miqdor cheklovlari, yetkazib berish narxi, oldindan buyurtma "
        "muddati, tahrirlash va bekor qilish muddatlari, qo'shimcha mahsulotlar, obunalar va rasmiylashtirish.",
    },
    "ru": {
        "label": "Заказы",
        "description": "Минимальный заказ, ограничения по товарам и количеству, стоимость доставки, горизонт "
        "планирования, сроки изменения и отмены, дополнительные товары, подписки и оформление заказа.",
    },
}

LINKS = {
    "time_slots": {"uz": "Yetkazib berish vaqt oraliqlari", "ru": "Интервалы доставки"},
    "price_changes": {"uz": "Narx o'zgarishlari", "ru": "Изменения цен"},
}

SECTIONS = {
    "limits": {"uz": "Cheklovlar", "ru": "Ограничения"},
    "delivery_fees": {"uz": "Yetkazib berish narxi", "ru": "Стоимость доставки"},
    "accessory_offers": {"uz": "Aksessuar takliflari", "ru": "Предложения аксессуаров"},
    "scheduling": {"uz": "Yetkazib berish sanasi va vaqti", "ru": "Дата и время доставки"},
    "order_editing": {"uz": "Buyurtmani tahrirlash", "ru": "Изменение заказа"},
    "anomaly_checks": {"uz": "Shubhali buyurtmalarni tekshirish", "ru": "Проверка необычных заказов"},
    "subscriptions": {"uz": "Obunalar", "ru": "Подписки"},
    "new_orders": {"uz": "Yangi buyurtmalar", "ru": "Новые заказы"},
    "order_lists": {"uz": "Buyurtmalar ro'yxati", "ru": "Списки заказов"},
    "price_changes": {"uz": "Narx o'zgarishlari", "ru": "Изменения цен"},
}

SETTINGS = {
    "MIN_ORDER_AMOUNT": {
        "uz": {
            "label": "Eng kam buyurtma summasi",
            "description": "Buyurtmadagi mahsulotlarning eng kam umumiy summasi. Saytdagi savat, botdagi savat va "
            "rasmiylashtirish qancha yetmayotganini ko'rsatadi, undan kam buyurtma qabul qilinmaydi.",
        },
        "ru": {
            "label": "Минимальная сумма заказа",
            "description": "Минимальная сумма товаров в заказе. Корзина на сайте, корзина в боте и оформление заказа "
            "показывают, сколько не хватает, а заказ на меньшую сумму не принимается.",
        },
    },
    "MAX_ORDER_ITEMS": {
        "uz": {
            "label": "Bitta buyurtmadagi eng ko'p mahsulot turi",
            "description": "Bitta buyurtmada nechta turli mahsulot bo'lishi mumkin. Undan ko'p mahsulotli buyurtma "
            "kim bersa ham (mijoz, xodim yoki obuna) qabul qilinmaydi. Faol yoki to'xtatilgan obunadagi mahsulot "
            "turlaridan kam qiymat saqlanmaydi, rad javobida o'sha obunalar ro'yxati ko'rsatiladi.",
        },
        "ru": {
            "label": "Максимум товаров в одном заказе",
            "description": "Сколько разных товаров может быть в одном заказе. Заказ с большим числом товаров не "
            "принимается, кто бы его ни оформлял (клиент, сотрудник или подписка). Значение меньше числа товаров в "
            "активной или приостановленной подписке не сохраняется, а в отказе перечислены эти подписки.",
        },
    },
    "MAX_CART_ITEMS": {
        "uz": {
            "label": "Savatdagi eng ko'p mahsulot turi",
            "description": "Narxi hisoblanayotganda yoki rasmiylashtirilayotganda mijoz savatida nechta turli "
            "mahsulot bo'lishi mumkin; undan katta savat shu yerda rad etiladi (mahsulot qo'shish to'xtatilmaydi). "
            "Bitta buyurtmadagi eng ko'p mahsulot turidan oshmasligi kerak.",
        },
        "ru": {
            "label": "Максимум товаров в корзине",
            "description": "Сколько разных товаров может быть в корзине клиента при расчёте цены и оформлении; "
            "корзина побольше на этом шаге не принимается (добавлять товары это не мешает). Не может быть больше "
            "максимума товаров в одном заказе.",
        },
    },
    "MAX_QUANTITY_PER_ITEM": {
        "uz": {
            "label": "Bitta mahsulotning eng ko'p miqdori",
            "description": "Buyurtmaning bitta qatorida bitta mahsulotdan eng ko'pi bilan necha dona bo'lishi mumkin. "
            "Botdagi miqdor tanlash oynasi va saytdagi miqdor tugmalari shu yerda to'xtaydi, savdo agentlariga "
            "taklif qilinadigan miqdor shu bilan cheklanadi, undan ko'p buyurtma qabul qilinmaydi. Faol yoki "
            "to'xtatilgan obunadagi bitta mahsulot miqdoridan kam qiymat saqlanmaydi, rad javobida o'sha obunalar "
            "ro'yxati ko'rsatiladi.",
        },
        "ru": {
            "label": "Максимальное количество одного товара",
            "description": "Сколько единиц одного товара может быть в одной строке заказа. Экран выбора количества "
            "в боте и кнопки количества на сайте останавливаются на этом числе, подсказки для торговых агентов "
            "ограничены им, а заказ сверх него не принимается. Значение меньше количества одного товара в активной или "
            "приостановленной подписке не сохраняется, а в отказе перечислены эти подписки.",
        },
    },
    "REORDER_SUGGESTION_MAX_QTY": {
        "uz": {
            "label": "\"Odatdagisi\" tugmasidagi eng ko'p miqdor",
            "description": "Mijozlar botidagi \"⭐ Odatdagisi\" tezkor buyurtma tugmasi mijoz eng ko'p buyurtma "
            "qiladigan mahsulotni uning bir buyurtmadagi o'rtacha miqdorida taklif qiladi, lekin bundan ko'p emas. "
            "Bitta mahsulotning eng ko'p miqdoridan oshmasligi kerak.",
        },
        "ru": {
            "label": "Наибольшее количество в кнопке «Ваше обычное»",
            "description": "Кнопка быстрого заказа «⭐ Ваше обычное» в клиентском боте предлагает товар, который "
            "клиент заказывает чаще всего, в его среднем количестве за заказ, но не больше этого числа. Не может "
            "быть больше максимального количества одного товара.",
        },
    },
    "REORDER_SUGGESTION_HISTORY_DAYS": {
        "uz": {
            "label": "\"Odatdagisi\": ko'rib chiqiladigan buyurtmalar tarixi",
            "description": "Mijozlar botidagi \"⭐ Odatdagisi\" tezkor buyurtma tugmasi mijozning oxirgi shuncha "
            "kunda berilgan va yetkazilgan buyurtmalari orasidan u eng ko'p buyurtma qilgan mahsulotni tanlaydi. Shu "
            "vaqt ichida berilgan yetkazilgan buyurtmasi bo'lmagan mijozga \"Odatdagisi\" tugmasi chiqmaydi.",
        },
        "ru": {
            "label": "«Ваше обычное»: просматриваемая история заказов",
            "description": "Кнопка быстрого заказа «⭐ Ваше обычное» в клиентском боте выбирает товар, который "
            "клиент заказывал чаще всего, среди его доставленных заказов, оформленных за столько последних дней. "
            "Клиент без доставленных заказов, оформленных за это время, не увидит кнопку «Ваше обычное».",
        },
    },
    "DEFAULT_DELIVERY_FEE": {
        "uz": {
            "label": "Yetkazib berish narxi",
            "description": "Har bir yangi buyurtmaga (sayt, bot, xodim va obuna buyurtmalari) qo'shiladigan qat'iy "
            "yetkazib berish narxi; u ommaviy oferta, yetkazib berish sahifasi va narx lentalarida ham ko'rsatiladi. "
            "0 — bepul yetkazib berish. Berilgan buyurtmalar o'z narxini saqlab qoladi.",
            "warning": "Barcha yangi buyurtmalar va ommaviy oferta birdaniga o'zgaradi.",
        },
        "ru": {
            "label": "Стоимость доставки",
            "description": "Фиксированная стоимость доставки, которая добавляется к каждому новому заказу (сайт, бот, "
            "сотрудники и подписки) и указывается в публичной оферте, на странице доставки и в ценовых фидах. 0 — "
            "бесплатная доставка. Уже оформленные заказы сохраняют свою стоимость.",
            "warning": "Все новые заказы и публичная оферта изменятся сразу.",
        },
    },
    "ADD_ON_HIDE_DAYS": {
        "uz": {
            "label": "Rad etilgan aksessuar taklifini yashirish muddati",
            "description": "Mijoz botdagi buyurtmani tasdiqlash oynasidagi aksessuar taklifida ✕ ni bossa, bu "
            "mahsulot unga shuncha kun davomida qayta taklif qilinmaydi.",
        },
        "ru": {
            "label": "Скрывать отклонённое предложение аксессуара",
            "description": "Если клиент нажал ✕ на предложении аксессуара в подтверждении заказа в боте, этот товар "
            "не предлагается ему снова столько дней.",
        },
    },
    "MAX_SCHEDULE_HORIZON_DAYS": {
        "uz": {
            "label": "Yetkazib berishni oldindan belgilash muddati",
            "description": "Yetkazib berish sanasini necha kun oldinga tanlash mumkin: saytdagi rasmiylashtirish "
            "kalendari, admin paneldagi Buyurtma yaratish va Sanani o'zgartirish oynalari hamda yetkazib berish "
            "sahifasi bugundan bugun plus shu kungacha bo'lgan sanalarni taklif qiladi, undan keyingi sana rad "
            "etiladi. Oldinroq uzoqroq sanaga belgilangan buyurtmalar o'z sanasini saqlaydi; faqat yangi sanalar "
            "tekshiriladi.",
        },
        "ru": {
            "label": "Запись на доставку вперёд",
            "description": "На сколько дней вперёд можно выбрать дату доставки: календарь оформления заказа на сайте, "
            "окна «Создать заказ» и «Перенести» в админке и страница доставки предлагают даты от сегодня до сегодня "
            "плюс это число, более поздняя дата отклоняется. Заказы, уже назначенные на более дальние даты, "
            "сохраняют свою дату; проверяются только новые даты.",
        },
    },
    "CHECKOUT_WINDOWS": {
        "uz": {
            "label": "Yetkazib berish vaqti variantlari",
            "description": "Saytdagi rasmiylashtirish taklif qiladigan yetkazib berish vaqti variantlari (birinchisi "
            "oldindan tanlangan bo'ladi) va admin paneldagi Buyurtma yaratish hamda Sanani o'zgartirish oynalaridagi "
            "tayyor variantlar, shu tartibda. {\"key\", \"start\", \"end\"} ro'yxati: key — anytime, morning, "
            "afternoon, evening dan biri (sahifalar tarjima qiladigan nomlar); \"anytime\" qolishi shart va uning "
            "start va end qiymatlari null; qolganlari mahalliy vaqtni HH:MM ko'rinishida beradi, start end dan oldin. "
            "Berilgan buyurtmalar o'z vaqt oralig'ini saqlaydi. Obuna yetkazib berish vaqtlari Yetkazib berish vaqt "
            "oraliqlari sahifasida sozlanadi.",
        },
        "ru": {
            "label": "Варианты времени доставки",
            "description": "Варианты времени доставки, которые предлагает оформление заказа на сайте (первый выбран "
            "заранее), и готовые варианты в окнах «Создать заказ» и «Перенести» в админке, в этом порядке. Список "
            "{\"key\", \"start\", \"end\"}: key — одно из anytime, morning, afternoon, evening (названия, которые "
            "страницы переводят); \"anytime\" должен остаться, его start и end равны null; остальные задают местное "
            "время в виде HH:MM, start раньше end. Уже оформленные заказы сохраняют свой интервал. Время доставки "
            "по подпискам настраивается на странице «Интервалы доставки».",
        },
    },
    "ORDER_EDIT_WINDOW_HOURS": {
        "uz": {
            "label": "Yetkazilgan buyurtma mahsulotlarini tahrirlash muddati",
            "description": "Yetkazib berilgandan keyin necha soat davomida admin yetkazilgan buyurtmaning "
            "mahsulotlarini o'zgartira oladi (buyurtma sahifasidagi Mahsulotlarni tahrirlash); undan keyin tahrir "
            "rad etiladi. Hali yetkazilmagan buyurtmalarni istalgan vaqtda tahrirlash mumkin. Haydovchi olgan naqd "
            "pulning o'z muddati To'lovlar bo'limida.",
        },
        "ru": {
            "label": "Срок изменения товаров доставленного заказа",
            "description": "Сколько часов после доставки администратор может менять товары доставленного заказа "
            "(«Изменить товары» на странице заказа); потом изменение отклоняется. Ещё не доставленные заказы можно "
            "менять в любое время. Для наличных, собранных водителем, свой срок в разделе «Платежи».",
        },
    },
    "LARGE_ORDER_THRESHOLD_UZS": {
        "uz": {
            "label": "Katta buyurtma chegarasi",
            "description": "Har soatlik buyurtmalar tekshiruvi oxirgi bir soatdagi umumiy summasi shundan ko'p "
            "bo'lgan har bir buyurtmani katta buyurtma deb belgilaydi. Bu belgi faqat tekshiruv natijasida va uning "
            "soni server jurnalida ko'rinadi; hech kimga xabar yuborilmaydi va buyurtma to'xtatilmaydi.",
        },
        "ru": {
            "label": "Крупный заказ — свыше",
            "description": "Ежечасная проверка заказов отмечает как крупный каждый заказ за последний час с суммой "
            "выше этой. Отметка видна только в результате проверки и её количество — в журнале сервера; никто не "
            "получает уведомления, и заказ не задерживается.",
        },
    },
    "ORDER_ANOMALY_MAX_ORDERS_PER_HOUR": {
        "uz": {
            "label": "Bir mijozdan bir soatdagi juda ko'p buyurtma",
            "description": "Har soatlik buyurtmalar tekshiruvi oxirgi bir soatda shundan ko'p buyurtma bergan mijozni "
            "belgilaydi. Bu belgi faqat tekshiruv natijasida va uning soni server jurnalida ko'rinadi; hech kimga "
            "xabar yuborilmaydi va buyurtmalar to'xtatilmaydi.",
        },
        "ru": {
            "label": "Слишком много заказов от одного клиента за час",
            "description": "Ежечасная проверка заказов отмечает клиента, сделавшего за последний час больше "
            "заказов, чем это число. Отметка видна только в результате проверки и её количество — в журнале "
            "сервера; никто не получает уведомления, и заказы не задерживаются.",
        },
    },
    "MAX_SUBSCRIPTION_ITEMS": {
        "uz": {
            "label": "Obunadagi eng ko'p mahsulot turi",
            "description": "Bitta obunada nechta turli mahsulot bo'lishi mumkin. Undan ko'p mahsulotli obuna yaratish, "
            "obuna mahsulotlarini saqlash yoki yana bittasini qo'shish (sayt, bot va admin) rad etiladi. Allaqachon "
            "ko'proq mahsulotli obunalar o'z mahsulotlarini saqlab qoladi. Bitta buyurtmadagi eng ko'p mahsulot "
            "turidan oshmasligi kerak.",
        },
        "ru": {
            "label": "Максимум товаров в подписке",
            "description": "Сколько разных товаров может быть в одной подписке. Создать подписку, сохранить её "
            "товары или добавить ещё один (сайт, бот и админка) сверх этого числа не получится. Подписки, в которых "
            "товаров уже больше, сохраняют свои товары. Не может быть больше максимума товаров в одном заказе.",
        },
    },
    "SUBSCRIPTION_ORDER_LEAD_DAYS": {
        "uz": {
            "label": "Obuna buyurtmasini oldindan yaratish",
            "description": "Obuna buyurtmasi yetkazib berishdan necha kun oldin yaratiladi (saytdagi \"Buyurtmani "
            "o‘zimiz rasmiylashtiramiz: ...\"). Yangi obunaning birinchi yetkazib berishi, to'xtatib qayta "
            "yoqilgandan yoki jadval o'zgargandan keyingi birinchisi va adminning \"Keyingi yetkazib berish sanasini "
            "belgilash\"i bugundan shuncha kundan oldin bo'lmaydi.",
            "warning": "Oshirilsa, navbatdagi kunlik hisob-kitob bir necha kunlik buyurtmalarni birdaniga yaratadi.",
        },
        "ru": {
            "label": "Создавать заказ подписки заранее за",
            "description": "За сколько дней до доставки создаётся заказ подписки (на сайте: \"Заказ оформим "
            "сами: ...\"). Первая доставка новой подписки, первая после возобновления или смены расписания и дата, "
            "заданная админом через \"Задать дату следующей доставки\", не раньше чем сегодня плюс это число.",
            "warning": "Если увеличить, ближайший ежедневный запуск оплаты подписок создаст заказы сразу за "
            "несколько дней.",
        },
    },
    "SUBSCRIPTION_UPCOMING_DATES_SHOWN": {
        "uz": {
            "label": "Obunada ko'rsatiladigan navbatdagi yetkazib berishlar",
            "description": "Obuna kartasida nechta navbatdagi yetkazib berish sanasi ko'rsatiladi: saytdagi "
            "\"Obunalarim\" sahifasida va mijozlar botida.",
        },
        "ru": {
            "label": "Сколько ближайших доставок показывать в подписке",
            "description": "Сколько следующих дат доставки показывает карточка подписки: на странице сайта "
            "\"Мои подписки\" и в боте для клиентов.",
        },
    },
    "ORDER_AUTO_CONFIRM_AFTER_MINUTES": {
        "uz": {
            "label": "Kutayotgan buyurtmani tasdiqlash",
            "description": "Berilganidan keyin shuncha daqiqa o'tib ham \"Kutilmoqda\" holatida turgan buyurtma, "
            "agar to'langan yoki naqd pulli bo'lsa, avtomatik tasdiqlanadi. Savdo agenti bergan va do'kon javobini "
            "kutayotgan buyurtmaga tegilmaydi. Tekshiruv qanchalik tez-tez ishlashi Tizim sozlamalarida.",
        },
        "ru": {
            "label": "Подтверждать ожидающий заказ через",
            "description": "Заказ, который через столько минут после оформления всё ещё в статусе \"Ожидает\", "
            "подтверждается автоматически, если он оплачен или оплачивается наличными. Заказ торгового агента, "
            "ждущий ответа магазина, не трогается. Как часто идёт проверка, задаётся в настройках Системы.",
        },
    },
    "INVENTORY_RESERVATION_TTL": {
        "uz": {
            "label": "Yangi buyurtma uchun zaxirani ushlab turish",
            "description": "Buyurtma berilganda u olgan suv shuncha vaqt zaxirada ushlab turiladi, boshqa buyurtma "
            "aynan shu idishlarni ololmaydi; keyin ushlab turish tugaydi va ular yana bo'sh hisoblanadi. Savdo "
            "agentining do'kon javobini kutayotgan buyurtmasi o'zining uzunroq muddati bilan ushlab turiladi. "
            "Kutayotgan buyurtmani tasdiqlashgacha bo'lgan vaqt va bu tekshiruv qanchalik tez-tez ishlashi (Tizim) "
            "yig'indisidan qisqa bo'lmasligi kerak.",
        },
        "ru": {
            "label": "Держать товар нового заказа",
            "description": "Когда заказ оформлен, его вода резервируется на складе на это время, чтобы другой заказ "
            "не забрал те же бутыли; затем резерв снимается, и они снова считаются свободными. Заказ торгового "
            "агента, ждущий ответа магазина, держится своё, более долгое время. Не может быть короче времени до "
            "подтверждения ожидающего заказа плюс частота этой проверки (Система).",
        },
    },
    "ORDER_ITEMS_SUMMARY_LIMIT": {
        "uz": {
            "label": "Buyurtma qatorida ko'rsatiladigan mahsulotlar",
            "description": "Admin buyurtmalar ro'yxati, yetkazib berishlar ro'yxati va dispetcher kartalari "
            "buyurtmaning nechta mahsulotini ko'rsatadi; qolganlari \"+N ta yana\" bo'lib yig'iladi.",
        },
        "ru": {
            "label": "Товаров в строке заказа",
            "description": "Сколько товаров заказа показывают список заказов в админке, список доставок и "
            "карточки диспетчера, прежде чем свернуть остальные в \"+N ещё\".",
        },
    },
    "PRICE_CHANGE_DEFAULT_REMINDER_LEAD_DAYS": {
        "uz": {
            "label": "Narx o'zgarishidan oldingi eslatma (boshlang'ich qiymat)",
            "description": "Narx o'zgarishlari formasida yangi narx o'zgarishi boshlanadigan \"O'zgarishdan necha "
            "kun oldin eslatma\" qiymati, shuningdek usiz saqlangan o'zgarish oladigan qiymat. Har bir o'zgarish "
            "o'z sonini saqlaydi; eslatma baribir e'lon kunidan keyin bo'lishi kerak.",
        },
        "ru": {
            "label": "Напоминание до изменения цен (начальное значение)",
            "description": "Значение \"За сколько дней до изменения напомнить\", с которым новое изменение цен "
            "открывается в форме на странице \"Изменения цен\", и которое получает изменение, сохранённое без "
            "него. Каждое изменение хранит своё число; напоминание всё равно должно быть после дня объявления.",
        },
    },
    "PRICE_CHANGE_DEFAULT_COURTESY_DAYS": {
        "uz": {
            "label": "Narx o'zgarishidan keyin eski narx kunlari (boshlang'ich qiymat)",
            "description": "Narx o'zgarishlari formasida yangi narx o'zgarishi boshlanadigan \"O'zgarishdan keyin "
            "eski narx amal qiladigan kunlar\" qiymati, shuningdek usiz saqlangan o'zgarish oladigan qiymat. Har "
            "bir o'zgarish o'z sonini saqlaydi.",
        },
        "ru": {
            "label": "Дней по старой цене после изменения (начальное значение)",
            "description": "Значение \"Дней старой цены после изменения\", с которым новое изменение цен "
            "открывается в форме на странице \"Изменения цен\", и которое получает изменение, сохранённое без "
            "него. Каждое изменение хранит своё число.",
        },
    },
}
