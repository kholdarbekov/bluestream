"""uz/ru copy of the Settings group `bots` (English: the registry). See __init__.py for the shape."""

GROUP = {
    "uz": {
        "label": "Botlar",
        "description": "Mijozlar va xodimlar botlaridagi jarayonlarning kutish muddatlari, sahifa hajmi, qayta "
        "urinishlar va botlar yuboradigan eslatmalar ketma-ketligi.",
    },
    "ru": {
        "label": "Боты",
        "description": "Тайм-ауты сценариев клиентского бота и бота сотрудников, размеры страниц, повторные попытки "
        "и цепочки напоминаний, которые отправляют боты.",
    },
}

LINKS = {
    "translations": {"uz": "Tarjimalar", "ru": "Переводы"},
}

SECTIONS = {
    "backend_connection": {"uz": "Server bilan aloqa", "ru": "Связь с сервером"},
    "rate_limits": {"uz": "So'rovlar cheklovi", "ru": "Ограничение запросов"},
    "languages": {"uz": "Tillar", "ru": "Языки"},
    "customer_bot_flows": {"uz": "Mijozlar botidagi jarayonlar", "ru": "Сценарии клиентского бота"},
    "bot_reminder_sweep": {"uz": "Botdagi eslatmalarni tekshirish", "ru": "Проверка напоминаний в боте"},
    "customer_screens": {"uz": "Mijozlar boti ekranlari", "ru": "Экраны клиентского бота"},
    "staff_bot": {"uz": "Xodimlar boti", "ru": "Бот сотрудников"},
    "staff_screens": {"uz": "Xodimlar boti ekranlari", "ru": "Экраны бота сотрудников"},
}

SETTINGS = {
    # ── Server bilan aloqa / Связь с сервером ───────────────────────────
    "BUSINESS_API_MAX_RETRIES": {
        "uz": {
            "label": "Botlarning serverga muvaffaqiyatsiz so'rovni takrorlashi",
            "description": "Birinchi urinish ulanish xatosi yoki kutish muddati tugashi bilan muvaffaqiyatsiz "
            "bo'lgach, botlar serverga so'rovni necha marta qayta yuborishi (3: jami 4 tagacha urinish). 0 qayta "
            "urinmaslikni bildiradi. Ikkala bot bir xil hisoblaydi. Allaqachon bajarilgan bo'lishi mumkin bo'lgan "
            "so'rov (buyurtma, to'lov) hech qachon takrorlanmaydi.",
        },
        "ru": {
            "label": "Повторы неудачного запроса ботов к серверу",
            "description": "Сколько раз боты повторяют запрос к серверу после того, как первая попытка не удалась "
            "из-за ошибки соединения или тайм-аута (3: до 4 попыток всего). 0 — без повторов. Оба бота считают "
            "одинаково. Запрос, который мог уже выполниться (заказ, оплата), никогда не повторяется.",
        },
    },
    "BUSINESS_API_RETRY_DELAY_SECONDS": {
        "uz": {
            "label": "Bot serverga so'rovni takrorlashdan oldingi pauza",
            "description": "Botlar muvaffaqiyatsiz so'rovni qayta yuborishdan oldin kutadigan vaqt. Har urinishda "
            "oshadi: uchinchi urinishdan oldin ikki baravar, to'rtinchisidan oldin uch baravar uzoq. Uzunroq pauza "
            "mijoz yoki haydovchini javobni uzoqroq kutishga majbur qiladi.",
        },
        "ru": {
            "label": "Пауза перед повтором запроса бота к серверу",
            "description": "Пауза перед тем, как боты повторят неудачный запрос к серверу. Она растёт с каждой "
            "попыткой: перед третьей она вдвое дольше, перед четвёртой — втрое. Чем длиннее пауза, тем дольше "
            "клиент или водитель ждёт ответа.",
        },
    },
    "BOT_API_CIRCUIT_BREAKER_FAILURES": {
        "uz": {
            "label": "Botlar serverga murojaatni to'xtatishidan oldingi xatolar soni",
            "description": "Ketma-ket shuncha muvaffaqiyatsiz so'rovdan keyin bot serverga bir muddat murojaat "
            "qilmaydi va har bir mijoz yoki haydovchini kutish muddati tugashini kuttirish o'rniga xizmat vaqtincha "
            "ishlamayotganini darhol aytadi.",
        },
        "ru": {
            "label": "Неудачных запросов до паузы в обращениях ботов",
            "description": "После стольких неудачных запросов к серверу подряд бот на время перестаёт обращаться к "
            "серверу и сразу отвечает, что сервис недоступен, вместо того чтобы заставлять каждого клиента или "
            "водителя ждать тайм-аута.",
        },
    },
    "BOT_API_CIRCUIT_BREAKER_RECOVERY_SECONDS": {
        "uz": {
            "label": "Takroriy xatolardan keyingi bot pauzasi",
            "description": "Yuqoridagi xatolardan keyin bot serverga qancha vaqt murojaat qilmasligi. So'ng bitta "
            "so'rov yuboradi; u muvaffaqiyatli bo'lsa, so'rovlar odatdagidek davom etadi.",
        },
        "ru": {
            "label": "Пауза бота после повторных сбоев сервера",
            "description": "Сколько бот не обращается к серверу после сбоев выше. Затем он делает один запрос; если "
            "тот проходит, запросы идут как обычно.",
        },
    },
    "TELEGRAM_USER_CACHE_SECONDS": {
        "uz": {
            "label": "Mijoz profilini qayta ishlatish muddati",
            "description": "Mijozlar boti mijoz profilini serverdan qayta o'qishdan oldin qancha vaqt ishlatishi. "
            "Boshqa joyda (saytda yoki admin tomonidan) kiritilgan o'zgarish botda shuncha vaqt kechikib ko'rinishi "
            "mumkin. 0 bo'lsa, har safar o'qiydi.",
        },
        "ru": {
            "label": "Время повторного использования профиля клиента",
            "description": "Сколько клиентский бот использует профиль клиента, прежде чем снова прочитать его с "
            "сервера. Изменение, сделанное в другом месте (на сайте или администратором), может появиться в боте с "
            "такой задержкой. 0 — читать каждый раз.",
        },
    },
    # ── So'rovlar cheklovi / Ограничение запросов ───────────────────────
    "TELEGRAM_RATE_LIMIT_REQUESTS": {
        "uz": {
            "label": "Bir mijozga oynada ruxsat etilgan xabarlar",
            "description": "Bitta mijoz quyidagi oyna ichida mijozlar botiga nechta xabar va bosish yuborishi "
            "mumkin; undan keyin bot unga bir muddat javob bermaydi.",
        },
        "ru": {
            "label": "Сообщений от клиента за окно",
            "description": "Сколько сообщений и нажатий один клиент может отправить клиентскому боту в пределах окна "
            "ниже, прежде чем бот на время перестанет ему отвечать.",
        },
    },
    "TELEGRAM_RATE_LIMIT_WINDOW": {
        "uz": {
            "label": "Xabarlar cheklovi oynasi",
            "description": "Yuqoridagi xabarlar cheklovi hisoblanadigan siljuvchi vaqt oralig'i.",
        },
        "ru": {
            "label": "Окно ограничения сообщений",
            "description": "Скользящий промежуток времени, за который считается ограничение сообщений выше.",
        },
    },
    "TELEGRAM_OTP_RATE_LIMIT_REQUESTS": {
        "uz": {
            "label": "Mijoz botda so'rashi mumkin bo'lgan SMS kodlar",
            "description": "Bitta mijoz quyidagi kod oynasi ichida mijozlar botidan nechta telefonni tasdiqlash "
            "kodini so'rashi mumkin. Ortiqcha so'rovlar oyna o'tguncha rad etiladi.",
        },
        "ru": {
            "label": "SMS-кодов, которые клиент может запросить в боте",
            "description": "Сколько кодов подтверждения телефона один клиент может запросить у клиентского бота в "
            "пределах окна ниже. Лишние запросы отклоняются, пока окно не пройдёт.",
        },
    },
    "TELEGRAM_OTP_RATE_LIMIT_WINDOW": {
        "uz": {
            "label": "SMS kod cheklovi oynasi",
            "description": "Yuqoridagi SMS kod cheklovi hisoblanadigan siljuvchi vaqt oralig'i.",
        },
        "ru": {
            "label": "Окно ограничения SMS-кодов",
            "description": "Скользящий промежуток времени, за который считается ограничение SMS-кодов выше.",
        },
    },
    "TELEGRAM_RATE_LIMIT_REDIS_RETRY_SECONDS": {
        "uz": {
            "label": "Redis'ga qayta ulanish urinishlari orasidagi pauza",
            "description": "Yuqoridagi cheklovlar Redis bilan aloqani yo'qotgach, mijozlar boti qayta ulanishga "
            "urinishdan oldin qancha kutishi.",
        },
        "ru": {
            "label": "Пауза между попытками переподключения к Redis",
            "description": "Сколько клиентский бот ждёт, прежде чем снова подключиться к Redis после того, как "
            "ограничения выше потеряли с ним связь.",
        },
    },
    # ── Tillar / Языки ──────────────────────────────────────────────────
    "FALLBACK_LANGUAGE": {
        "uz": {
            "label": "Botlarning zaxira tili",
            "description": "Matnning mijoz yoki xodimning o'z tilida tarjimasi bo'lmasa, ikkala bot uni shu tilda "
            "ko'rsatadi. Bu tilda ham bo'lmagan matn kalitidan "
            "olingan o'qiladigan ko'rinishda chiqadi.",
        },
        "ru": {
            "label": "Резервный язык ботов",
            "description": "Язык, на котором оба бота показывают текст, если у него нет перевода на язык клиента или "
            "сотрудника. Текст, которого нет и на этом языке, "
            "показывается в читаемом виде, полученном из его ключа.",
        },
    },
    # ── Mijozlar botidagi jarayonlar / Сценарии клиентского бота ─────────
    "REGISTRATION_BACKSTOP_S": {
        "uz": {
            "label": "Ro'yxatdan o'tishning javobsiz kutish chegarasi",
            "description": "Mijozlar botida tugallanmagan ro'yxatdan o'tish mijozdan shuncha vaqt javob bo'lmasa "
            "tugaydi. Odatda uni eslatmalar ertaroq yopadi; bu faqat ular yopmaganini tugatadi. Eslatmalar "
            "ro'yxatdan o'tishni yopishi mumkin bo'lgan eng kech vaqtdan kam emas (tunda kechiktirilgan oxirgi "
            "eslatma uchun bir kunlik zaxira bilan), saqlangan javoblar muddatidan ko'p emas. Mijozlar boti "
            "qayta ishga tushganda kuchga kiradi.",
        },
        "ru": {
            "label": "Предел ожидания при регистрации",
            "description": "Незавершённая регистрация в клиентском боте заканчивается, если клиент столько времени "
            "ничего не отвечает. Обычно её раньше закрывают напоминания; этот предел закрывает только ту, которую они "
            "не закрыли. Не меньше самого позднего времени, когда напоминания могут закрыть регистрацию (с "
            "запасом в сутки на последнее напоминание, отложенное на ночь), и не больше срока хранения ответов. "
            "Вступает в силу после перезапуска клиентского бота.",
        },
    },
    "WEB_LINK_CARD_TIMEOUT_S": {
        "uz": {
            "label": "Sayt hisobini ulashni tasdiqlash muddati",
            "description": "Botning «Ushbu Telegram'ni sayt hisobingizga ulaymizmi?» kartasi (mijoz saytdagi "
            "hisobida Telegram tugmasini bosgandan keyin chiqadi) «Ha» yoki «Bekor qilish» bosilishini qancha kutishi. "
            "Shundan keyin ulash bekor bo'ladi va mijoz saytdagi tugmani yana bosishi kerak. Mijozlar boti qayta "
            "ishga tushganda kuchga kiradi.",
        },
        "ru": {
            "label": "Срок подтверждения привязки аккаунта сайта",
            "description": "Сколько карточка бота «Подключить этот Telegram к вашему аккаунту на сайте?» (появляется "
            "после нажатия кнопки Telegram в личном кабинете на сайте) ждёт «Да» или «Отмена». После этого привязка "
            "отменяется, и клиенту нужно снова нажать кнопку на сайте. Вступает в силу после перезапуска клиентского "
            "бота.",
        },
    },
    "PHONE_VERIFICATION_TIMEOUT_S": {
        "uz": {
            "label": "Telefonni tasdiqlashda kutish chegarasi",
            "description": "Botda telefon raqamini tasdiqlayotgan yoki o'zgartirayotgan mijoz shuncha vaqt hech narsa "
            "yubormasa, qadamdan chiqadi va menyuga qaytadi. Tasdiqlash kodining amal qilish muddatidan kam emas. "
            "Mijozlar boti qayta ishga tushganda kuchga kiradi, kod muddati esa darhol: ikkalasini oshirsangiz, "
            "saqlagandan keyin darhol mijozlar botini qayta ishga tushiring.",
        },
        "ru": {
            "label": "Предел ожидания при подтверждении телефона",
            "description": "Клиент, который подтверждает или меняет номер телефона в боте и столько времени ничего не "
            "присылает, выходит из шага и возвращается в меню. Не меньше срока действия кода подтверждения. Вступает "
            "в силу после перезапуска клиентского бота, а срок кода — сразу: если увеличиваете оба, перезапустите "
            "клиентский бот сразу после сохранения.",
        },
    },
    "SUBSCRIPTION_CREATION_TIMEOUT_S": {
        "uz": {
            "label": "Yangi obunada kutish chegarasi",
            "description": "Botda obuna tuzayotgan mijoz shuncha vaqt hech narsa yubormasa, tugallanmagan obuna "
            "o'chadi va menyuga qaytadi. Obuna mahsuloti vaqtidan kam emas. Mijozlar boti qayta ishga tushganda "
            "kuchga kiradi.",
        },
        "ru": {
            "label": "Предел ожидания при оформлении подписки",
            "description": "Если клиент, оформляющий подписку в боте, столько времени ничего не присылает, "
            "незавершённая подписка теряется, а клиент возвращается в меню. Не меньше времени на товар подписки. "
            "Вступает в силу после перезапуска клиентского бота.",
        },
    },
    "ITEM_MANAGEMENT_TIMEOUT_S": {
        "uz": {
            "label": "Obuna mahsulotida kutish chegarasi",
            "description": "Botda obunaga mahsulot qo'shayotgan mijoz shuncha vaqt hech narsa yubormasa, qadamdan "
            "chiqadi va menyuga qaytadi. Yangi obuna vaqtidan ko'p emas. Mijozlar boti qayta ishga tushganda kuchga "
            "kiradi.",
        },
        "ru": {
            "label": "Предел ожидания для товара подписки",
            "description": "Клиент, который добавляет товар в подписку в боте и столько времени ничего не присылает, "
            "выходит из шага и возвращается в меню. Не больше времени на оформление подписки. Вступает в силу после "
            "перезапуска клиентского бота.",
        },
    },
    "UPDATE_ITEM_TIMEOUT_S": {
        "uz": {
            "label": "Obuna mahsulotini o'zgartirishda kutish chegarasi",
            "description": "Botda obunadagi mahsulot miqdorini o'zgartirayotgan mijoz shuncha vaqt hech narsa "
            "yubormasa, qadamdan chiqadi va menyuga qaytadi. Mijozlar boti qayta ishga tushganda kuchga kiradi.",
        },
        "ru": {
            "label": "Предел ожидания при изменении товара подписки",
            "description": "Клиент, который меняет количество товара в подписке в боте и столько времени ничего не "
            "присылает, выходит из шага и возвращается в меню. Вступает в силу после перезапуска клиентского бота.",
        },
    },
    "USER_DATA_TTL_SECONDS": {
        "uz": {
            "label": "Mijozning saqlangan javoblari muddati",
            "description": "Mijozlar boti mijozning tugallanmagan qadamlaridagi javoblarni (ro'yxatdan o'tish, manzil, "
            "obuna) qancha saqlashi, bot qayta ishga tushganda ham yo'qolmasligi uchun. Har yangi javob muddatni "
            "qaytadan boshlaydi. Ro'yxatdan o'tishning kutish chegarasidan kam emas. "
            "Mijozlar boti qayta ishga tushganda, o'sha chegara bilan birga kuchga kiradi.",
        },
        "ru": {
            "label": "Срок хранения ответов клиента",
            "description": "Сколько клиентский бот хранит ответы клиента в незавершённых шагах (регистрация, адрес, "
            "подписка), чтобы они пережили перезапуск бота. Каждый новый ответ начинает срок заново. Не меньше "
            "предела ожидания при регистрации. Вступает в силу после перезапуска клиентского бота, вместе с этим "
            "пределом.",
        },
    },
    "QUANTITY_SCREEN_WINDOW_MINUTES": {
        "uz": {
            "label": "Miqdorni yozib yuborish vaqti",
            "description": "Bot mahsulot miqdori ekranini ko'rsatgandan keyin shuncha vaqt ichida mijoz yozgan son "
            "savatdagi miqdorni belgilaydi. Undan keyin yozilgan son qo'llab-quvvatlash xizmatiga xabar sifatida "
            "qabul qilinadi.",
        },
        "ru": {
            "label": "Окно ввода количества текстом",
            "description": "В течение этого времени после того, как бот показал экран количества товара, число, "
            "которое пишет клиент, задаёт количество в корзине. После этого написанное число считается сообщением "
            "в поддержку.",
        },
    },
    "AWAITING_LOCATION_STALE_MINUTES": {
        "uz": {
            "label": "Joylashuv so'rovining muddati",
            "description": "Botning joylashuvni yuborish haqidagi so'rovi qancha vaqt ochiq turishi. Shu vaqt ichida "
            "yuborilgan joylashuv so'ralgan manzilni qo'shadi yoki ko'chiradi; kechroq yuborilganiga so'rov muddati "
            "o'tgani aytiladi yoki u qo'llab-quvvatlash xizmatiga tushadi.",
        },
        "ru": {
            "label": "Срок запроса геолокации",
            "description": "Сколько остаётся открытым запрос бота прислать геолокацию. Геолокация, присланная в этот "
            "срок, добавляет или переносит адрес, для которого её просили; на более позднюю бот отвечает, что запрос "
            "истёк, или она уходит в поддержку.",
        },
    },
    # ── Botdagi eslatmalarni tekshirish / Проверка напоминаний в боте ────
    "REMINDER_LADDER_SWEEP_INTERVAL_SECONDS": {
        "uz": {
            "label": "Bot tugallanmagan formalarni qanchalik tez-tez tekshiradi",
            "description": "Mijozlar boti tugallanmagan ro'yxatdan o'tish va manzil formalarini vaqti kelgan eslatma "
            "yoki yopiladigan forma bor-yo'qligini qanchalik tez-tez tekshirishi. Eslatma shuncha kechikib ketishi "
            "mumkin. Mijozlar boti qayta ishga tushganda kuchga kiradi.",
        },
        "ru": {
            "label": "Как часто бот проверяет незавершённые формы",
            "description": "Как часто клиентский бот просматривает незавершённые регистрации и формы адреса в поисках "
            "напоминания, которое пора отправить, или формы, которую пора закрыть. Напоминание может уйти с такой "
            "задержкой. Вступает в силу после перезапуска клиентского бота.",
        },
    },
    "REMINDER_LINE_FAILURES_TO_CLOSE": {
        "uz": {
            "label": "Forma yopilishidan oldingi muvaffaqiyatsiz eslatmalar",
            "description": "Telegram eslatmani ketma-ket shuncha tekshiruvda rad etsa (bot bloklanganidan boshqa "
            "sabab bilan), bot tugallanmagan ro'yxatdan o'tish yoki manzil formasini botni bloklagan mijozdagi kabi "
            "jimgina yopadi.",
        },
        "ru": {
            "label": "Неудачных отправок напоминания до закрытия формы",
            "description": "Если Telegram столько проверок подряд отклоняет напоминание (не потому, что бот "
            "заблокирован), бот тихо закрывает незавершённую регистрацию или форму адреса, как для клиента, который "
            "его заблокировал.",
        },
    },
    "REMINDER_LADDER_REPORT_ATTEMPTS": {
        "uz": {
            "label": "Eslatma haqida serverga xabar berish urinishlari",
            "description": "Mijozlar boti eslatma yuborilgani yoki forma yopilgani haqida serverga necha marta xabar "
            "berishga urinadi. Barcha urinishlar muvaffaqiyatsiz bo'lsa, xabar tashlab yuboriladi va logga yoziladi.",
        },
        "ru": {
            "label": "Попыток сообщить серверу о напоминании",
            "description": "Сколько раз клиентский бот пытается сообщить серверу, что напоминание отправлено или форма "
            "закрыта. Сообщение, которое не прошло ни с одной попытки, отбрасывается и записывается в журнал.",
        },
    },
    "REMINDER_LADDER_REPORT_RETRY_DELAY_S": {
        "uz": {
            "label": "Eslatma xabarini qayta yuborish orasidagi pauza",
            "description": "Mijozlar boti eslatma haqidagi muvaffaqiyatsiz xabarni qayta yuborishdan oldin kutadigan "
            "vaqt.",
        },
        "ru": {
            "label": "Пауза между попытками сообщить о напоминании",
            "description": "Сколько клиентский бот ждёт, прежде чем повторить неудачное сообщение серверу о "
            "напоминании.",
        },
    },
    # ── Mijozlar boti ekranlari / Экраны клиентского бота ───────────────
    "TELEGRAM_ORDERS_PAGE_SIZE": {
        "uz": {
            "label": "Buyurtmalarim sahifasidagi buyurtmalar soni",
            "description": "Mijozlar botining Buyurtmalarim ekrani bitta sahifada nechta buyurtma ko'rsatishi; "
            "qolganlarini mijoz sahifalab ko'radi. Katta son xabarni Telegram uchun juda uzun qilib qo'yishi mumkin.",
        },
        "ru": {
            "label": "Заказов на странице «Мои заказы»",
            "description": "Сколько заказов экран «Мои заказы» клиентского бота показывает на одной странице; "
            "остальные клиент листает. Большое число может сделать сообщение слишком длинным для Telegram.",
        },
    },
    "TELEGRAM_PRODUCTS_PAGE_SIZE": {
        "uz": {
            "label": "Katalog sahifasidagi mahsulotlar soni",
            "description": "Mijozlar botining katalogi bitta sahifada nechta mahsulot ko'rsatishi; qolganlarini "
            "mijoz sahifalab ko'radi.",
        },
        "ru": {
            "label": "Товаров на странице каталога",
            "description": "Сколько товаров каталог клиентского бота показывает на одной странице; остальные клиент "
            "листает.",
        },
    },
    "TELEGRAM_SUBSCRIPTION_HISTORY_PAGE_SIZE": {
        "uz": {
            "label": "Obuna tarixidagi sahifadagi buyurtmalar soni",
            "description": "Mijozlar boti obuna tarixining bitta sahifasida obunaning nechta buyurtmasini "
            "(o'tkazib yuborilgan sanalar ham shu yerda) ko'rsatishi.",
        },
        "ru": {
            "label": "Заказов на странице истории подписки",
            "description": "Сколько заказов подписки (включая пропущенные даты) клиентский бот показывает на одной "
            "странице истории подписки.",
        },
    },
    "TELEGRAM_LOYALTY_HISTORY_PAGE_SIZE": {
        "uz": {
            "label": "AquaCoins tarixidagi sahifadagi qatorlar soni",
            "description": "Mijozlar boti Aqua Club tarixining bitta sahifasida olingan yoki sarflangan AquaCoins "
            "haqida nechta qator ko'rsatishi.",
        },
        "ru": {
            "label": "Строк на странице истории AquaCoins",
            "description": "Сколько начислений и списаний AquaCoins клиентский бот показывает на одной странице "
            "истории Aqua Club.",
        },
    },
    "TELEGRAM_MAX_DISPLAYED_ADDRESSES": {
        "uz": {
            "label": "Manzillarim ekranida ko'rsatiladigan manzillar",
            "description": "Mijozlar botining Manzillarim ekrani mijozning saqlangan manzillaridan nechtasini tugma "
            "sifatida ko'rsatishi. Bu sondan ortiq manzillar u yerda ko'rinmaydi.",
        },
        "ru": {
            "label": "Адресов на экране «Мои адреса»",
            "description": "Сколько сохранённых адресов клиента экран «Мои адреса» клиентского бота показывает "
            "кнопками. Адреса сверх этого числа там не видны.",
        },
    },
    "TELEGRAM_QUANTITY_PRESET_OFFSETS": {
        "uz": {
            "label": "Miqdorni tez tanlash tugmalari",
            "description": "Mijozlar botining miqdor ekranidagi tez tanlash tugmalari, mahsulotning eng kam buyurtma "
            "miqdoridan yuqori qadamlar sifatida: 3, 6, 10 va eng kam miqdor 2 bo'lsa, tugmalar 5, 8, 12 bo'ladi. "
            "Mijoz buyurtma qila oladiganidan (qoldiq, bitta mahsulotning eng ko'p miqdori) yuqori tugma "
            "ko'rsatilmaydi. 1 tadan 8 tagacha son.",
        },
        "ru": {
            "label": "Кнопки быстрого выбора количества",
            "description": "Кнопки быстрого выбора на экране количества в клиентском боте, как шаги сверх "
            "минимального количества заказа товара: при 3, 6, 10 и минимуме 2 кнопки будут 5, 8, 12. Кнопка выше "
            "того, что клиент может заказать (остаток, максимум одного товара), не показывается. От 1 до 8 чисел.",
        },
    },
    "TELEGRAM_SUBSCRIPTION_QUANTITY_OFFSETS": {
        "uz": {
            "label": "Obuna miqdori tugmalari",
            "description": "Mijoz botda obunaga mahsulot qo'shayotganda chiqadigan miqdor tugmalari, mahsulotning "
            "eng kam buyurtma miqdoridan yuqori qadamlar sifatida: 0, 1, 2 va eng kam miqdor 2 bo'lsa, 2, 3, 4 "
            "bo'ladi. 0 dan (eng kam miqdorning o'zi) boshlanadi, o'sib boradi, 2 tadan 8 tagacha son, eng kattasi "
            "bitta mahsulotning eng ko'p miqdoridan kichik.",
        },
        "ru": {
            "label": "Кнопки количества в подписке",
            "description": "Кнопки количества, когда клиент добавляет товар в подписку в боте, как шаги сверх "
            "минимального количества заказа товара: 0, 1, 2 при минимуме 2 дают 2, 3, 4. Начинается с 0 (сам "
            "минимум), по возрастанию, от 2 до 8 чисел, наибольшее меньше максимума одного товара.",
        },
    },
    # ── Xodimlar boti / Бот сотрудников ─────────────────────────────────
    "STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS": {
        "uz": {
            "label": "Xodimlar botidagi jarayonni kutish muddati",
            "description": "Xodimlar botidagi jarayon (idish yig'ish uchun qidiruv, operator buyurtmasi, savdo "
            "tashrifi qadami va boshqa bosqichma-bosqich ekranlar) xodimning keyingi javobini qancha kutishi. Keyin "
            "jarayon tugaydi, bot bu haqda aytadi va asosiy menyuni qaytaradi.",
        },
        "ru": {
            "label": "Тайм-аут сценария в боте сотрудников",
            "description": "Сколько сценарий бота сотрудников (поиск для сбора бутылей, заказ "
            "оператора, шаг визита агента и любой другой пошаговый экран) ждёт следующего ответа сотрудника. Затем "
            "сценарий завершается, бот сообщает об этом и возвращает главное меню.",
        },
    },
    "STAFF_BOT_ACTIVE_FLOW_TTL_SECONDS": {
        "uz": {
            "label": "Haydovchi jarayonda band hisoblanadigan vaqt",
            "description": "Haydovchi jarayon ichida bo'lganda buyurtmalar havzasidan yangi takliflar kutib turadi va jarayon "
            "tugaganda keladi. Agar jarayon tugaganini aytmasa (nosozlik), haydovchi ko'pi bilan shuncha vaqt band "
            "hisoblanadi. Xodimlar botidagi jarayonni kutish muddatidan kam emas. "
            "Darhol kuchga kiradi, jarayonni kutish muddati esa xodimlar boti qayta ishga tushganda: ikkalasini "
            "kamaytirsangiz, saqlagandan keyin darhol xodimlar botini qayta ishga tushiring.",
        },
        "ru": {
            "label": "Сколько водитель считается занятым в сценарии",
            "description": "Пока водитель внутри сценария, новые предложения из пула ждут и приходят, когда сценарий "
            "закончится. Если сценарий не сообщил о завершении (сбой), водитель считается занятым не дольше этого "
            "времени. Не меньше тайм-аута сценария в боте сотрудников. "
            "Вступает в силу сразу, а тайм-аут сценария — после перезапуска бота сотрудников: если уменьшаете оба, "
            "перезапустите бот сотрудников сразу после сохранения.",
        },
    },
    "STAFF_BOT_POOL_SUGGESTION_TTL_SECONDS": {
        "uz": {
            "label": "Kutib turgan havza taklifining amal qilish muddati",
            "description": "Haydovchi jarayonda bo'lgani uchun ushlab turilgan buyurtmalar havzasi taklifi shuncha vaqtdan keyin "
            "o'chiriladi: bu vaqtga kelib buyurtmani boshqa haydovchi olgan bo'lishi mumkin.",
        },
        "ru": {
            "label": "Срок действия отложенного предложения из пула",
            "description": "Предложение из пула, отложенное, пока водитель был в сценарии, удаляется через это "
            "время: к этому моменту заказ уже может быть у другого водителя.",
        },
    },
    "STAFF_BOT_POOL_SUGGESTION_QUEUE_MAX": {
        "uz": {
            "label": "Bitta haydovchi uchun saqlanadigan havza takliflari",
            "description": "Jarayon ichidagi haydovchi uchun buyurtmalar havzasidan eng yangi takliflardan nechtasi saqlanadi; "
            "eskilari o'chiriladi.",
        },
        "ru": {
            "label": "Отложенных предложений из пула на водителя",
            "description": "Сколько самых новых предложений из пула хранится для водителя, который находится в "
            "сценарии; более старые удаляются.",
        },
    },
    "STAFF_BOT_TELEGRAM_MAX_RETRIES": {
        "uz": {
            "label": "Xodimlar botining xabar yuborishni takrorlashi",
            "description": "Birinchi urinish Telegram javob bermagani (tarmoq xatosi) sababli muvaffaqiyatsiz "
            "bo'lgach, xodimlar boti xabar yuborishga yoki tugma bosilishiga javob berishga yana necha marta "
            "urinadi. 0 qayta urinmaslikni bildiradi.",
        },
        "ru": {
            "label": "Повторы отправки сообщения ботом сотрудников",
            "description": "Сколько раз бот сотрудников повторяет отправку сообщения или ответ на нажатие кнопки "
            "после того, как первая попытка не удалась, потому что Telegram не ответил (сетевая ошибка). 0 — без "
            "повторов.",
        },
    },
    "STAFF_BOT_TELEGRAM_RETRY_DELAY_SECONDS": {
        "uz": {
            "label": "Xodimlar boti xabarni qayta yuborishdan oldingi pauza",
            "description": "Xodimlar boti muvaffaqiyatsiz yuborishni qayta urinishdan oldin kutadigan vaqt. Har "
            "urinishda oshadi: uchinchi urinishdan oldin ikki baravar uzoq.",
        },
        "ru": {
            "label": "Пауза перед повторной отправкой ботом сотрудников",
            "description": "Пауза перед тем, как бот сотрудников повторит неудачную отправку. Она растёт с каждой "
            "попыткой: перед третьей попыткой она вдвое длиннее.",
        },
    },
    "STAFF_BOT_SLOW_UPDATE_SECONDS": {
        "uz": {
            "label": "Xodimlar botining sekin javobi haqida ogohlantirish",
            "description": "Xodimlar boti bundan uzoqroq ishlagan tugma bosilishi yoki xabar jurnalga ogohlantirish "
            "sifatida yoziladi (jurnalda slow_update). Faqat jurnalni o'zgartiradi, xodimlar ko'radigan narsani "
            "hech qachon.",
        },
        "ru": {
            "label": "Предупреждение о медленном ответе бота сотрудников",
            "description": "Нажатие или сообщение, которое бот сотрудников обрабатывает дольше этого времени, "
            "записывается в журнал как предупреждение (slow_update в логах). Меняет только журнал, но не то, что "
            "видят сотрудники.",
        },
    },
    "STAFF_BOT_NAV_URL_MAX_STOPS": {
        "uz": {
            "label": "Haydovchining navigatsiya havolasidagi manzillar",
            "description": "Marshrut kartasidagi ko'p manzilli Yandex Xaritalar havolasi haydovchining keyingi "
            "nechta manzilidan o'tadi. Xaritada belgisi yo'q manzillar o'tkazib yuboriladi.",
        },
        "ru": {
            "label": "Остановок в навигационной ссылке водителя",
            "description": "Через сколько следующих остановок водителя проходит многоточечная ссылка Яндекс Карт "
            "на карточке маршрута. Остановки без точки на карте пропускаются.",
        },
    },
    # ── Xodimlar boti ekranlari / Экраны бота сотрудников ───────────────
    "STAFF_BOT_COD_DEBTORS_PAGE_SIZE": {
        "uz": {
            "label": "Haydovchining naqd pul ekranida sahifadagi qarzdorlar",
            "description": "Haydovchining naqd pul ekrani bir sahifada yetkazishda naqd to'lov bo'yicha qarzi bor "
            "nechta mijozni ko'rsatadi; qolganlari keyingi sahifalarda.",
        },
        "ru": {
            "label": "Должников на странице экрана наличных водителя",
            "description": "Сколько клиентов с долгом за оплату наличными при доставке экран наличных водителя "
            "показывает на одной странице; остальные — на следующих страницах.",
        },
    },
    "STAFF_BOT_ORDER_POOL_PAGE_SIZE": {
        "uz": {
            "label": "Buyurtmalar havzasida sahifadagi buyurtmalar",
            "description": "Buyurtmalar havzasi bir sahifada nechta tayinlanmagan buyurtmani ko'rsatadi, haydovchilar "
            "uchun ham, operatorlar uchun ham.",
        },
        "ru": {
            "label": "Заказов на странице пула заказов",
            "description": "Сколько неназначенных заказов пул заказов показывает на одной странице — и водителям, и "
            "операторам.",
        },
    },
    "STAFF_BOT_HISTORY_PAGE_SIZE": {
        "uz": {
            "label": "Haydovchi tarixida sahifadagi yetkazishlar",
            "description": "Haydovchi tarixi bir sahifada nechta yakunlangan yetkazishni ko'rsatadi.",
        },
        "ru": {
            "label": "Доставок на странице истории водителя",
            "description": "Сколько завершённых доставок история водителя показывает на одной странице.",
        },
    },
    "STAFF_BOT_REDISPATCH_LIST_LIMIT": {
        "uz": {
            "label": "Operatorning qayta tayinlash ro'yxatidagi yetkazishlar",
            "description": "Operatorning qayta tayinlash ro'yxati nechta yetkazishni karta sifatida ko'rsatadi; "
            "ro'yxat yana nechtasi borligini aytadi. Ko'pi bilan 25 — backend bu ro'yxat uchun shuncha yuboradi.",
        },
        "ru": {
            "label": "Доставок в списке переназначения оператора",
            "description": "Сколько доставок список переназначения оператора показывает карточками; список "
            "сообщает, сколько ещё осталось. Не больше 25 — столько бэкенд отдаёт для этого списка.",
        },
    },
    "STAFF_BOT_CLIENT_LIST_LIMIT": {
        "uz": {
            "label": "Operator qidiruvida ko'rsatiladigan mijozlar",
            "description": "Operatorning mijoz qidiruvi nechta mijoz kartasini ko'rsatadi; oxirgi xabar yana "
            "nechtasi topilganini aytadi. Ko'pi bilan 20 — backend qidiruvi shuncha qaytaradi.",
        },
        "ru": {
            "label": "Клиентов в поиске оператора",
            "description": "Сколько карточек клиентов показывает поиск клиентов оператора; последнее сообщение "
            "говорит, сколько ещё найдено. Не больше 20 — столько возвращает поиск бэкенда.",
        },
    },
    "STAFF_BOT_RECENT_ORDERS_LIMIT": {
        "uz": {
            "label": "Operatorning so'nggi buyurtmalar ekranidagi buyurtmalar",
            "description": "Operatorning so'nggi buyurtmalar ekrani eng yangi buyurtmalardan nechtasini ko'rsatadi. "
            "Ko'pi bilan 20 — backend bu ekran uchun shuncha yuboradi.",
        },
        "ru": {
            "label": "Заказов на экране последних заказов оператора",
            "description": "Сколько последних заказов показывает экран последних заказов оператора. Не больше 20 — "
            "столько бэкенд отдаёт для этого экрана.",
        },
    },
    "STAFF_BOT_BOTTLE_SEARCH_RESULTS_LIMIT": {
        "uz": {
            "label": "Idish yig'ish qidiruvida topilgan mijozlar",
            "description": "Haydovchining idish yig'ish qidiruvi nechta mijozni tugma sifatida ko'rsatadi.",
        },
        "ru": {
            "label": "Клиентов в поиске для сбора бутылей",
            "description": "Сколько клиентов поиск водителя для сбора бутылей показывает кнопками.",
        },
    },
    "STAFF_BOT_INBOX_BUTTON_ROWS": {
        "uz": {
            "label": "Haydovchi kiruvchi qutisida tugmali o'tkazmalar",
            "description": "Haydovchining kiruvchi qutisida kutilayotgan idish va furgon zaxirasi o'tkazmalaridan "
            "nechtasiga javob tugmalari chiqadi; yana bir qator qolganlari nechta ekanini aytadi.",
        },
        "ru": {
            "label": "Передач с кнопками во входящих водителя",
            "description": "Сколько ожидающих передач бутылей и товара фургона получают кнопки ответа во входящих "
            "водителя; ещё одна строка говорит, сколько ждут остальные.",
        },
    },
}
