"""uz/ru copy of the Settings group `company` (English: the registry). See __init__.py for the shape."""

GROUP = {
    "uz": {
        "label": "Kompaniya",
        "description": "Kompaniya nomi va aloqa ma'lumotlari, sayt va qidiruv tizimlari identifikatorlari, xat "
        "yuboruvchi, bot va ijtimoiy tarmoq havolalari, ish vaqti.",
    },
    "ru": {
        "label": "Компания",
        "description": "Название и контакты компании, идентификаторы сайта и поисковых систем, отправитель писем, "
        "ссылки на бота и соцсети, часы работы.",
    },
}

LINKS = {
    "translations": {"uz": "Tarjimalar", "ru": "Переводы"},
}

SECTIONS = {
    "identity": {"uz": "Kompaniya rekvizitlari", "ru": "Реквизиты компании"},
    "contacts": {"uz": "Aloqa", "ru": "Контакты"},
    "address": {"uz": "Manzil", "ru": "Адрес"},
    "links": {"uz": "Havolalar", "ru": "Ссылки"},
    "search": {"uz": "Qidiruv tizimlari va analitika", "ru": "Поисковые системы и аналитика"},
}

SETTINGS = {
    "COMPANY_NAME": {
        "uz": {
            "label": "Brend nomi",
            "description": "Mijozlar kompaniyani taniydigan nom. Sayt sahifalari sarlavhalarida va logotip matnida, "
            "saytning tuzilgan ma'lumotlarida va mahsulot lentalarida, xat mavzulari va pastki qismida, Telegram "
            "xabarlarida, shuningdek yuboruvchi nomi berilmagan bo'lsa, xat yuboruvchisi nomi sifatida ko'rsatiladi. "
            "Sayt pastidagi mualliflik huquqi qatori undan foydalanmaydi.",
        },
        "ru": {
            "label": "Название бренда",
            "description": "Название, под которым компанию знают клиенты. Показывается в заголовках страниц сайта и "
            "в тексте логотипа, в структурированных данных сайта и товарных фидах, в темах и подвале писем, в "
            "уведомлениях Telegram, а также как имя отправителя писем, если оно не задано отдельно. Строка "
            "копирайта в подвале сайта его не использует.",
        },
    },
    "COMPANY_LEGAL_NAME": {
        "uz": {
            "label": "Yuridik nomi",
            "description": "Kompaniyaning ro'yxatdan o'tgan yuridik nomi. Saytning qidiruv tizimlari va AI "
            "yordamchilari uchun tuzilgan ma'lumotlarida legalName sifatida e'lon qilinadi. Bo'sh qoldirilsa, "
            "ko'rsatilmaydi. Sayt pastidagi mualliflik huquqi qatori undan foydalanmaydi.",
        },
        "ru": {
            "label": "Юридическое название",
            "description": "Зарегистрированное юридическое название компании. Публикуется как legalName в "
            "структурированных данных сайта для поисковых систем и ИИ-ассистентов. Если оставить пустым, не "
            "публикуется. Строка копирайта в подвале сайта его не использует.",
        },
    },
    "COMPANY_TIN": {
        "uz": {
            "label": "Kompaniya STIR",
            "description": "Kompaniyaning 9 xonali soliq to'lovchi raqami. Har bir Click chekida (fiskalizatsiya) "
            "yuboriladi, Soliq qo'mitasi (Asl Belgisi) markirovka tokeni uchun ishlatiladi va token xatosi "
            "haqidagi ogohlantirishda ko'rsatiladi.",
            "warning": "Noto'g'ri STIR tuzatilmaguncha har bir Click cheki va Soliq qo'mitasi tokenining har bir "
            "tekshiruvi muvaffaqiyatsiz bo'ladi.",
        },
        "ru": {
            "label": "ИНН компании",
            "description": "9-значный идентификационный номер налогоплательщика компании. Передаётся в каждом чеке "
            "Click (фискализация), используется для токена маркировки Налогового комитета (Asl Belgisi) и "
            "показывается в оповещении о сбое токена.",
            "warning": "С неверным ИНН каждый чек Click и каждая проверка токена Налогового комитета будут "
            "завершаться ошибкой, пока его не исправят.",
        },
    },
    "COMPANY_PHONE": {
        "uz": {
            "label": "Kompaniya telefoni",
            "description": "Sayt sarlavhasi va pastki qismida, saytning tuzilgan ma'lumotlarida va xizmat xatlarida "
            "ko'rsatiladigan ochiq telefon raqami.",
        },
        "ru": {
            "label": "Телефон компании",
            "description": "Публичный номер телефона в шапке и подвале сайта, в структурированных данных сайта и в "
            "транзакционных письмах.",
        },
    },
    "COMPANY_EMAIL": {
        "uz": {
            "label": "Kompaniya e-pochtasi",
            "description": "Sayt pastki qismida va aloqa sahifasida, saytning tuzilgan ma'lumotlarida va mijozlarga "
            "yuboriladigan har bir xatning pastki qismida ko'rsatiladigan ochiq e-pochta manzili.",
        },
        "ru": {
            "label": "Email компании",
            "description": "Публичный адрес электронной почты в подвале сайта и на странице контактов, в "
            "структурированных данных сайта и в подвале каждого письма клиентам.",
        },
    },
    "MAIL_SUPPORT_EMAIL": {
        "uz": {
            "label": "Laboratoriya hisobotlari va hujjatlar uchun e-pochta",
            "description": "Sayt tashrif buyuruvchilarga laboratoriya tahlili hisobotlarini, yuridik shaxslarga esa "
            "shartnoma va sifat hujjatlarini so'rashni taklif qiladigan manzil: filtrlash jarayoni, manbalar va "
            "sifat standartlari sahifalarida hamda AI yordamchilari o'qiydigan llms.txt xulosasida.",
        },
        "ru": {
            "label": "Email для лабораторных отчётов и документов",
            "description": "Адрес, по которому сайт предлагает запросить отчёты лабораторных анализов, а "
            "юридическим лицам — договоры и документы о качестве: на страницах о фильтрации, источниках и "
            "стандартах качества, а также в сводке llms.txt, которую читают ИИ-ассистенты.",
        },
    },
    "BREVO_SENDER_EMAIL": {
        "uz": {
            "label": "Xat yuboruvchi manzili",
            "description": "Tizim (Brevo orqali) yuboradigan har bir xatning «Kimdan» manzili: masalan, e-pochtani "
            "tasdiqlash, parolni tiklash va buyurtma xatlari.",
            "warning": "Brevo faqat Brevo hisobida tasdiqlangan manzil yoki domendan xat yuboradi. Boshqa manzil "
            "tuzatilmaguncha har bir xatni yuborib bo'lmaydi.",
        },
        "ru": {
            "label": "Адрес отправителя писем",
            "description": "Адрес «От кого» в каждом письме, которое отправляет система (через Brevo), например "
            "подтверждение email, сброс пароля и письма о заказах.",
            "warning": "Brevo отправляет письма только с адреса или домена, подтверждённого в аккаунте Brevo. С любым "
            "другим адресом ни одно письмо не уйдёт, пока его не исправят.",
        },
    },
    "BREVO_SENDER_NAME": {
        "uz": {
            "label": "Xat yuboruvchi nomi",
            "description": "Har bir xatda «Kimdan» manzili yonida mijozlar ko'radigan yuboruvchi nomi. Bo'sh "
            "qoldirilsa, brend nomi ishlatiladi.",
        },
        "ru": {
            "label": "Имя отправителя писем",
            "description": "Имя отправителя, которое клиенты видят рядом с адресом «От кого» в каждом письме. Если "
            "оставить пустым, используется название бренда.",
        },
    },
    "COMPANY_TELEGRAM_BOT_URL": {
        "uz": {
            "label": "Mijozlar Telegram botining havolasi",
            "description": "Mijozlar botining havolasi: https://t.me/ va botning foydalanuvchi nomi. U sayt va "
            "xatlardagi har bir «Botni ochish» tugmasida, xabarlardagi bot havolalarida, sayt hisobini Telegramga "
            "bog'lash havolasida va Payme to'lovdan keyin mijozni qaytarganda ishlatiladi. Aloqa sahifasida "
            "@username ko'rinishida chiqadi.",
            "warning": "Bu tizim ishlatadigan bot (bot tokeni tegishli bo'lgan bot) bo'lishi shart. Boshqa botning "
            "havolasi mijozlarni ularni tanimaydigan botga yuboradi va sayt hisobini Telegramga bog'lash ishlamay "
            "qoladi.",
        },
        "ru": {
            "label": "Ссылка на Telegram-бот для клиентов",
            "description": "Ссылка на клиентского бота: https://t.me/ и имя пользователя бота. Используется в "
            "каждой кнопке «Открыть бота» на сайте и в письмах, в ссылках на бота в уведомлениях, в ссылке привязки "
            "аккаунта сайта к Telegram и для возврата клиента из Payme после оплаты. На странице контактов "
            "показывается как @username.",
            "warning": "Это должен быть бот, с которым работает система (тот, кому принадлежит токен бота). Ссылка на "
            "другого бота отправит клиентов к боту, который их не знает, и привязка аккаунта сайта к Telegram "
            "перестанет работать.",
        },
    },
    "STAFF_BOT_USERNAME": {
        "uz": {
            "label": "Xodimlar Telegram botining foydalanuvchi nomi",
            "description": "Xodimlar botining @ belgisisiz foydalanuvchi nomi (masalan, blue_stream_group_staff_bot). "
            "Xodimlar va Savdo agentlari sahifalari yangi haydovchi, operator yoki agent uchun yaratadigan bir "
            "martalik taklif havolalari shu botni ochadi.",
            "warning": "Bu tizim ishlatadigan xodimlar boti (xodimlar boti tokeni tegishli bo'lgan bot) bo'lishi "
            "shart. Boshqa botning nomi bilan har bir yangi taklif havolasi uni qabul qila olmaydigan botni ochadi.",
        },
        "ru": {
            "label": "Имя пользователя Telegram-бота для сотрудников",
            "description": "Имя пользователя бота для сотрудников без @ (например, blue_stream_group_staff_bot). "
            "Одноразовые ссылки-приглашения, которые страницы «Сотрудники» и «Торговые агенты» создают для нового "
            "водителя, оператора или агента, открывают этого бота.",
            "warning": "Это должен быть бот для сотрудников, с которым работает система (тот, кому принадлежит токен "
            "бота для сотрудников). С именем другого бота каждая новая ссылка-приглашение откроет бота, который не "
            "может её принять.",
        },
    },
    "COMPANY_TELEGRAM_CHANNEL_URL": {
        "uz": {
            "label": "Telegram kanal havolasi",
            "description": "Kompaniyaning ochiq Telegram kanali: https://t.me/ va kanalning foydalanuvchi nomi. Sayt "
            "menyusi, pastki qismi, aloqa va galereya sahifalarida havola sifatida turadi, saytning tuzilgan "
            "ma'lumotlarida va ochiq mahsulot va sodiqlik lentalarida ko'rsatiladi va aloqa sahifasida @username "
            "ko'rinishida chiqadi.",
        },
        "ru": {
            "label": "Ссылка на Telegram-канал",
            "description": "Публичный Telegram-канал компании: https://t.me/ и имя пользователя канала. Ссылка стоит в "
            "меню и подвале сайта, на страницах контактов и галереи, указывается в структурированных данных сайта и "
            "в открытых фидах товаров и программы лояльности, а на странице контактов показывается как @username.",
        },
    },
    "COMPANY_INSTAGRAM_URL": {
        "uz": {
            "label": "Instagram havolasi",
            "description": "Kompaniyaning Instagram profili. Sayt menyusi, pastki qismi, aloqa va galereya "
            "sahifalarida havola sifatida turadi, saytning tuzilgan ma'lumotlarida va ochiq mahsulot va sodiqlik "
            "lentalarida ko'rsatiladi va aloqa sahifasida @username ko'rinishida chiqadi.",
        },
        "ru": {
            "label": "Ссылка на Instagram",
            "description": "Профиль компании в Instagram. Ссылка стоит в меню и подвале сайта, на страницах контактов "
            "и галереи, указывается в структурированных данных сайта и в открытых фидах товаров и программы "
            "лояльности, а на странице контактов показывается как @username.",
        },
    },
    "COMPANY_FOUNDING_DATE": {
        "uz": {
            "label": "Tashkil etilgan sana",
            "description": "Kompaniya tashkil etilgan sana, YYYY-MM-DD ko'rinishida (masalan, 2025-04-16). Saytning "
            "tuzilgan ma'lumotlarida foundingDate sifatida e'lon qilinadi. Bo'sh qoldirilsa, ko'rsatilmaydi.",
        },
        "ru": {
            "label": "Дата основания",
            "description": "Дата основания компании в виде ГГГГ-ММ-ДД (например, 2025-04-16). Публикуется как "
            "foundingDate в структурированных данных сайта. Если оставить пустым, не публикуется.",
        },
    },
    "COMPANY_LOGO_URL": {
        "uz": {
            "label": "Logotip rasmi havolasi",
            "description": "Qidiruv tizimlari va AI yordamchilari kompaniya uchun ko'rsatadigan logotip rasmining "
            "to'liq manzili (saytning tuzilgan ma'lumotlari). Bo'sh qoldirilsa, saytning o'z logotipi ishlatiladi.",
        },
        "ru": {
            "label": "Ссылка на изображение логотипа",
            "description": "Полный адрес изображения логотипа, которое поисковые системы и ИИ-ассистенты показывают "
            "для компании (структурированные данные сайта). Если оставить пустым, используется логотип самого сайта.",
        },
    },
    "COMPANY_STREET_ADDRESS": {
        "uz": {
            "label": "Ko'cha va uy",
            "description": "Ofisning ko'chasi va uyi. Saytning tuzilgan ma'lumotlarida, qidiruv tizimlari mahalliy "
            "qidiruvlarda ko'rsatadigan Store blokida e'lon qilinadi. Ko'cha ham, xaritadagi joylashuv ham "
            "berilmagan bo'lsa, bu blok chiqarilmaydi. Mijozlarga yuboriladigan har bir xat pastidagi manzil qatori "
            "ham shu bilan boshlanadi (ko'cha, shahar, pochta indeksi, mamlakat).",
        },
        "ru": {
            "label": "Улица и дом",
            "description": "Улица и дом офиса. Публикуются в структурированных данных сайта, в блоке Store, который "
            "поисковые системы показывают при местном поиске. Если не заданы ни улица, ни местоположение на карте, "
            "этот блок не выводится. С них же начинается строка адреса в подвале каждого письма клиентам (улица, "
            "город, почтовый индекс, страна).",
        },
    },
    "COMPANY_CITY": {
        "uz": {
            "label": "Shahar",
            "description": "Saytning tuzilgan ma'lumotlarida va mijozlarga yuboriladigan har bir xat pastidagi "
            "manzil qatorida ofis joylashgan shahar. Bo'sh qoldirilsa, ko'rsatilmaydi.",
        },
        "ru": {
            "label": "Город",
            "description": "Город офиса в структурированных данных сайта и в строке адреса в подвале каждого письма "
            "клиентам. Если оставить пустым, не публикуется.",
        },
    },
    "COMPANY_REGION": {
        "uz": {
            "label": "Viloyat",
            "description": "Saytning tuzilgan ma'lumotlarida ofis joylashgan viloyat. Bo'sh qoldirilsa, "
            "ko'rsatilmaydi.",
        },
        "ru": {
            "label": "Область",
            "description": "Область офиса в структурированных данных сайта. Если оставить пустым, не публикуется.",
        },
    },
    "COMPANY_POSTAL_CODE": {
        "uz": {
            "label": "Pochta indeksi",
            "description": "Saytning tuzilgan ma'lumotlarida va mijozlarga yuboriladigan har bir xat pastidagi "
            "manzil qatorida ofisning 6 xonali pochta indeksi. Bo'sh qoldirilsa, ko'rsatilmaydi.",
        },
        "ru": {
            "label": "Почтовый индекс",
            "description": "6-значный почтовый индекс офиса в структурированных данных сайта и в строке адреса в "
            "подвале каждого письма клиентам. Если оставить пустым, не публикуется.",
        },
    },
    "COMPANY_COUNTRY_CODE": {
        "uz": {
            "label": "Mamlakat kodi",
            "description": "Ofis manzilining ikki harfli mamlakat kodi (O'zbekiston uchun UZ). Saytning tuzilgan "
            "ma'lumotlarida manzil bilan doim e'lon qilinadi. Mijozlarga yuboriladigan har bir xat pastidagi manzil "
            "qatori mamlakatning inglizcha nomi bilan tugaydi.",
        },
        "ru": {
            "label": "Код страны",
            "description": "Двухбуквенный код страны в адресе офиса (UZ для Узбекистана). Всегда публикуется вместе "
            "с адресом в структурированных данных сайта. Строка адреса в подвале каждого письма клиентам "
            "заканчивается английским названием страны.",
        },
    },
    "COMPANY_GEO_LATITUDE": {
        "uz": {
            "label": "Ofis kengligi",
            "description": "Ofisning o'nli gradusdagi kengligi, masalan 41.2995. Uzunlik bilan birga saytning "
            "tuzilgan ma'lumotlarida ofisning xaritadagi joylashuvi sifatida e'lon qilinadi. Ikkalasini ham kiriting "
            "yoki ikkalasini ham bo'sh qoldiring. Bu haydovchilar yuk oladigan ombor emas, ofis.",
        },
        "ru": {
            "label": "Широта офиса",
            "description": "Широта офиса в десятичных градусах, например 41.2995. Вместе с долготой публикуется в "
            "структурированных данных сайта как местоположение офиса на карте. Заполните оба поля или оставьте оба "
            "пустыми. Это офис, а не склад, где загружаются водители.",
        },
    },
    "COMPANY_GEO_LONGITUDE": {
        "uz": {
            "label": "Ofis uzunligi",
            "description": "Ofisning o'nli gradusdagi uzunligi, masalan 69.2401. Kenglik bilan birga saytning "
            "tuzilgan ma'lumotlarida ofisning xaritadagi joylashuvi sifatida e'lon qilinadi. Ikkalasini ham kiriting "
            "yoki ikkalasini ham bo'sh qoldiring.",
        },
        "ru": {
            "label": "Долгота офиса",
            "description": "Долгота офиса в десятичных градусах, например 69.2401. Вместе с широтой публикуется в "
            "структурированных данных сайта как местоположение офиса на карте. Заполните оба поля или оставьте оба "
            "пустыми.",
        },
    },
    "COMPANY_OPENING_HOURS": {
        "uz": {
            "label": "Ofis ish vaqti",
            "description": "Ofisning ish vaqti (yetkazib berish vaqti emas), kunlar va soatlar bilan, masalan Mo-Sa "
            "09:00-18:00; bir nechtasi vergul bilan ajratiladi, masalan Mo-Fr 09:00-18:00, Sa 10:00-16:00. Kunlar: "
            "Mo Tu We Th Fr Sa Su. Sayt pastki qismi va aloqa sahifasi uni tashrif buyuruvchi tilida ko'rsatadi, "
            "tuzilgan ma'lumotlar esa e'lon qiladi. Bo'sh qoldirilsa, ofis ish vaqti ko'rsatilmaydi.",
        },
        "ru": {
            "label": "Часы работы офиса",
            "description": "Часы работы офиса (не часы доставки) в виде дней и времени, например Mo-Sa 09:00-18:00; "
            "несколько значений через запятую, например Mo-Fr 09:00-18:00, Sa 10:00-16:00. Дни: Mo Tu We Th Fr Sa "
            "Su. Подвал сайта и страница контактов показывают их на языке посетителя, структурированные данные "
            "публикуют. Если оставить пустым, часы работы офиса не показываются.",
        },
    },
    "COMPANY_WIKIDATA_ID": {
        "uz": {
            "label": "Wikidata elementi",
            "description": "Kompaniyaning Wikidata elementi: Q va raqamlar, masalan Q139719296. Uning havolasi "
            "saytning tuzilgan ma'lumotlarida, ochiq mahsulot va sodiqlik lentalarida, manbalar sahifasida va "
            "llms.txt da ko'rsatiladi. Bo'sh qoldirilsa, ko'rsatilmaydi.",
        },
        "ru": {
            "label": "Элемент Wikidata",
            "description": "Элемент компании в Wikidata: Q и цифры, например Q139719296. Ссылка на него указывается "
            "в структурированных данных сайта, в открытых фидах товаров и программы лояльности, на странице "
            "источников и в llms.txt. Если оставить пустым, не публикуется.",
        },
    },
    "COMPANY_WIKIPEDIA_URL": {
        "uz": {
            "label": "Vikipediya maqolasi havolasi",
            "description": "Kompaniya haqidagi Vikipediya maqolasi. Saytning tuzilgan ma'lumotlarida va ochiq "
            "mahsulot va sodiqlik lentalarida ko'rsatiladi. Bo'sh qoldirilsa, ko'rsatilmaydi.",
        },
        "ru": {
            "label": "Ссылка на статью в Википедии",
            "description": "Статья о компании в Википедии. Указывается в структурированных данных сайта и в "
            "открытых фидах товаров и программы лояльности. Если оставить пустым, не публикуется.",
        },
    },
    "COMPANY_FACEBOOK_URL": {
        "uz": {
            "label": "Facebook sahifasi havolasi",
            "description": "Kompaniyaning Facebook sahifasi. Saytning tuzilgan ma'lumotlarida va ochiq mahsulot va "
            "sodiqlik lentalarida ko'rsatiladi. Bo'sh qoldirilsa, ko'rsatilmaydi.",
        },
        "ru": {
            "label": "Ссылка на страницу Facebook",
            "description": "Страница компании в Facebook. Указывается в структурированных данных сайта и в открытых "
            "фидах товаров и программы лояльности. Если оставить пустым, не публикуется.",
        },
    },
    "COMPANY_YOUTUBE_URL": {
        "uz": {
            "label": "YouTube kanali havolasi",
            "description": "Kompaniyaning YouTube kanali. Saytning tuzilgan ma'lumotlarida va ochiq mahsulot va "
            "sodiqlik lentalarida ko'rsatiladi. Bo'sh qoldirilsa, ko'rsatilmaydi.",
        },
        "ru": {
            "label": "Ссылка на YouTube-канал",
            "description": "YouTube-канал компании. Указывается в структурированных данных сайта и в открытых фидах "
            "товаров и программы лояльности. Если оставить пустым, не публикуется.",
        },
    },
    "COMPANY_GOOGLE_BUSINESS_URL": {
        "uz": {
            "label": "Google Business Profile havolasi",
            "description": "Kompaniyaning Google Business Profile sahifasi (Google Xaritalardagi kartochka). Saytning "
            "tuzilgan ma'lumotlarida, ochiq mahsulot va sodiqlik lentalarida, manbalar sahifasida va llms.txt da "
            "ko'rsatiladi. Bo'sh qoldirilsa, ko'rsatilmaydi (llms.txt unda Google Xaritalarda brend qidiruviga "
            "havola beradi).",
        },
        "ru": {
            "label": "Ссылка на Google Business Profile",
            "description": "Профиль компании в Google Business Profile (карточка в Google Картах). Указывается в "
            "структурированных данных сайта, в открытых фидах товаров и программы лояльности, на странице "
            "источников и в llms.txt. Если оставить пустым, не публикуется (тогда llms.txt ссылается на поиск бренда "
            "в Google Картах).",
        },
    },
    "COMPANY_YANDEX_BUSINESS_URL": {
        "uz": {
            "label": "Yandex Biznes kartochkasi havolasi",
            "description": "Kompaniyaning Yandex Biznes (Yandex Xaritalar) kartochkasi. Saytning tuzilgan "
            "ma'lumotlarida, ochiq mahsulot va sodiqlik lentalarida, manbalar sahifasida va llms.txt da "
            "ko'rsatiladi. Bo'sh qoldirilsa, ko'rsatilmaydi (llms.txt unda Yandex Xaritalarda brend qidiruviga "
            "havola beradi).",
        },
        "ru": {
            "label": "Ссылка на карточку в Яндекс Бизнесе",
            "description": "Карточка компании в Яндекс Бизнесе (Яндекс Картах). Указывается в структурированных "
            "данных сайта, в открытых фидах товаров и программы лояльности, на странице источников и в llms.txt. "
            "Если оставить пустым, не публикуется (тогда llms.txt ссылается на поиск бренда в Яндекс Картах).",
        },
    },
    "COMPANY_TWOGIS_URL": {
        "uz": {
            "label": "2GIS kartochkasi havolasi",
            "description": "Kompaniyaning 2GIS dagi kartochkasi. Saytning tuzilgan ma'lumotlarida va ochiq mahsulot "
            "va sodiqlik lentalarida ko'rsatiladi. Bo'sh qoldirilsa, ko'rsatilmaydi.",
        },
        "ru": {
            "label": "Ссылка на карточку в 2GIS",
            "description": "Карточка компании в 2GIS. Указывается в структурированных данных сайта и в открытых "
            "фидах товаров и программы лояльности. Если оставить пустым, не публикуется.",
        },
    },
    "GA4_MEASUREMENT_ID": {
        "uz": {
            "label": "Google Analytics 4 o'lchov identifikatori",
            "description": "Saytning Google Analytics 4 o'lchov identifikatori: G- va bosh harflar yoki raqamlar "
            "(masalan, G-AB12CD34EF). Saytning har bir ochiq sahifasi Google Analytics'ni u bilan yuklaydi. Bo'sh "
            "qoldirilsa, Google Analytics yuklanmaydi.",
        },
        "ru": {
            "label": "Идентификатор потока Google Analytics 4",
            "description": "Идентификатор потока Google Analytics 4 для сайта: G- и заглавные буквы или цифры "
            "(например, G-AB12CD34EF). С ним каждая открытая страница сайта загружает Google Analytics. Если оставить "
            "пустым, Google Analytics не загружается.",
        },
    },
    "YANDEX_METRICA_ID": {
        "uz": {
            "label": "Yandex Metrika hisoblagichi",
            "description": "Saytning Yandex Metrika hisoblagichi raqami, faqat raqamlar. Saytning har bir ochiq "
            "sahifasi Yandex Metrika'ni u bilan yuklaydi. Bo'sh qoldirilsa, Yandex Metrika yuklanmaydi.",
        },
        "ru": {
            "label": "Счётчик Яндекс Метрики",
            "description": "Номер счётчика Яндекс Метрики для сайта, только цифры. С ним каждая открытая страница "
            "сайта загружает Яндекс Метрику. Если оставить пустым, Яндекс Метрика не загружается.",
        },
    },
    "GOOGLE_SITE_VERIFICATION": {
        "uz": {
            "label": "Google Search Console tasdiqlash kodi",
            "description": "Google Search Console HTML-teg usuli uchun beradigan kod, google-site-verification= "
            "qismisiz, faqat kodning o'zi. Saytning har bir ochiq sahifasi uni meta-tegda saqlaydi. Sayt boshqa usulda "
            "(masalan, DNS yozuvi orqali) tasdiqlangan bo'lsa, bo'sh qoldiring.",
        },
        "ru": {
            "label": "Код подтверждения Google Search Console",
            "description": "Код, который Google Search Console выдаёт для способа с HTML-тегом, только сам код, без "
            "google-site-verification=. Каждая открытая страница сайта содержит его в метатеге. Оставьте пустым, "
            "если сайт подтверждён другим способом (например, DNS-записью).",
        },
    },
    "YANDEX_SITE_VERIFICATION": {
        "uz": {
            "label": "Yandex Vebmaster tasdiqlash kodi",
            "description": "Yandex Vebmaster meta-teg usuli uchun beradigan kod, yandex-verification: qismisiz, faqat "
            "kodning o'zi. Saytning har bir ochiq sahifasi uni meta-tegda saqlaydi. Sayt boshqa usulda tasdiqlangan "
            "bo'lsa, bo'sh qoldiring.",
        },
        "ru": {
            "label": "Код подтверждения Яндекс Вебмастера",
            "description": "Код, который Яндекс Вебмастер выдаёт для способа с метатегом, только сам код, без "
            "yandex-verification:. Каждая открытая страница сайта содержит его в метатеге. Оставьте пустым, если "
            "сайт подтверждён другим способом.",
        },
    },
    "BING_SITE_VERIFICATION": {
        "uz": {
            "label": "Bing Webmaster tasdiqlash kodi",
            "description": "Bing Webmaster Tools meta-teg usuli (msvalidate.01) uchun beradigan kod. Saytning har bir "
            "ochiq sahifasi uni meta-tegda saqlaydi. Sayt boshqa usulda tasdiqlangan bo'lsa, bo'sh qoldiring.",
        },
        "ru": {
            "label": "Код подтверждения Bing Webmaster",
            "description": "Код, который Bing Webmaster Tools выдаёт для способа с метатегом (msvalidate.01). Каждая "
            "открытая страница сайта содержит его в метатеге. Оставьте пустым, если сайт подтверждён другим способом.",
        },
    },
    "INDEXNOW_ENABLED": {
        "uz": {
            "label": "Sahifa o'zgarishlarini Bing va Yandex'ga xabar qilish (IndexNow)",
            "description": "Yoqilgan bo'lsa, ochiq mahsulot sahifasidagi ma'lumot o'zgarganda (nomi, narxi, rasmlari, "
            "yoqilishi yoki o'chirilishi) o'zgarishdan biroz keyin IndexNow orqali Bing va Yandex'dan saytning "
            "barcha ochiq sahifalarini qayta o'qish so'raladi. O'chirilgan bo'lsa, hech narsa yuborilmaydi.",
            "warning": "Faqat sayt manzili haqiqiy ochiq sayt bo'lgan joyda yoqing: u Bing va Yandex'dan shu "
            "manzildagi sahifalarni qayta o'qishni so'raydi.",
        },
        "ru": {
            "label": "Сообщать Bing и Яндексу об изменениях страниц (IndexNow)",
            "description": "Если включено, при изменении того, что показывает открытая страница товара (название, "
            "цена, фото, включение или выключение), вскоре после изменения через IndexNow Bing и Яндекс просят "
            "заново прочитать все открытые страницы сайта. Если выключено, ничего не отправляется.",
            "warning": "Включайте только там, где адрес сайта — настоящий открытый сайт: Bing и Яндекс просят заново "
            "прочитать страницы этого адреса.",
        },
    },
    "INDEXNOW_COUNTDOWN_SECONDS": {
        "uz": {
            "label": "O'zgarishdan keyin IndexNow kutishi",
            "description": "Ochiq mahsulot o'zgarishidan keyin IndexNow yuborilishigacha qancha vaqt o'tishi. Shu "
            "vaqt ichida qilingan barcha o'zgarishlar bitta yuborishda ketadi.",
        },
        "ru": {
            "label": "Ожидание IndexNow после изменения",
            "description": "Через сколько времени после изменения открытого товара отправляется IndexNow. Все "
            "изменения, сделанные за это время, уходят одной отправкой.",
        },
    },
    "SEO_STATIC_SITEMAP_LASTMOD": {
        "uz": {
            "label": "Doimiy sahifalarning sayt xaritasidagi sanasi",
            "description": "Sayt xaritasi qidiruv tizimlariga doimiy sahifalar (bosh sahifa, do'kon, biz haqimizda, "
            "aloqa, qoidalar, savol-javoblar) uchun beradigan oxirgi o'zgarish sanasi, YYYY-MM-DD ko'rinishida. Bo'sh "
            "qoldirilsa, ularning sahifa fayllari oxirgi marta o'zgargan sana olinadi.",
        },
        "ru": {
            "label": "Дата постоянных страниц в карте сайта",
            "description": "Дата последнего изменения, которую карта сайта сообщает поисковым системам для "
            "постоянных страниц (главная, магазин, о нас, контакты, правила, вопросы и ответы), в виде ГГГГ-ММ-ДД. "
            "Если оставить пустым, берётся дата последнего изменения файлов этих страниц.",
        },
    },
}
