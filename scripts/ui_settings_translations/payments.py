"""uz/ru copy of the Settings group `payments` (English: the registry). See __init__.py for the shape."""

GROUP = {
    "uz": {
        "label": "To'lovlar",
        "description": "To'lov kutish muddatlari va solishtirish, Click va Payme sozlamalari, naqd to'lov "
        "cheklovlari va eslatmalari, fiskallashtirish, savdo agenti to'lovi chegarasi.",
    },
    "ru": {
        "label": "Платежи",
        "description": "Сроки ожидания оплаты и сверка, параметры Click и Payme, лимиты и напоминания по оплате при "
        "получении, фискализация, предел оплаты торговых агентов.",
    },
}

LINKS = {
    "marking_codes": {"uz": "Markirovka kodlari", "ru": "Коды маркировки"},
}

SECTIONS = {
    "timeouts": {"uz": "Kutish muddatlari", "ru": "Сроки ожидания"},
    "click": {"uz": "Click", "ru": "Click"},
    "payme": {"uz": "Payme", "ru": "Payme"},
    "callbacks": {"uz": "To'lov tizimlaridan xabarlar", "ru": "Уведомления платёжных систем"},
    "fiscalization": {"uz": "Fiskallashtirish", "ru": "Фискализация"},
    "cash_on_delivery": {"uz": "Yetkazib berishda naqd to'lov", "ru": "Оплата наличными при получении"},
    "driver_cash": {"uz": "Haydovchilardagi naqd pul", "ru": "Наличные у водителей"},
    "limits": {"uz": "Cheklovlar", "ru": "Ограничения"},
    "recovery": {"uz": "Uzilib qolgan to'lov amallarini tiklash", "ru": "Восстановление прерванных шагов оплаты"},
}

_IP_LIST_WARNING = {
    "uz": "Noto'g'ri manzil to'lov tizimining haqiqiy xabarlarini rad etadi va to'langan buyurtmalar xato "
    "tuzatilguncha to'lanmagan bo'lib qoladi.",
    "ru": "Неверный адрес отклоняет настоящие уведомления платёжной системы, и оплаченные заказы остаются "
    "неоплаченными, пока ошибку не исправят.",
}

SETTINGS = {
    "PAYMENT_RECONCILE_AFTER_MINUTES": {
        "uz": {
            "label": "Tasdiqlanmagan to'lovlarni tekshirish vaqti",
            "description": "Tasdiq kutayotgan to'lov qancha eski bo'lganda kutilayotgan to'lovlarni tekshirish "
            "(Tizim > To'lovlar jadvali) Click'dan uning holatini so'raydi va Click to'langan desa, to'lovni "
            "yakunlaydi. Yangiroq to'lovlar to'lov tizimining o'z xabarini kutadi.",
        },
        "ru": {
            "label": "Проверять неподтверждённые платежи через",
            "description": "Каким старым должен быть платёж, ожидающий подтверждения, чтобы проверка ожидающих "
            "платежей («Система» > «Расписание: платежи») запросила его статус у Click и завершила платёж, если "
            "Click сообщает об оплате. Более новые платежи ждут уведомления самой платёжной системы.",
        },
    },
    "CLICK_PAYMENT_WINDOW_HOURS": {
        "uz": {
            "label": "Onlayn buyurtmani to'lash muddati",
            "description": "To'lanmagan Click yoki Payme buyurtmasi onlayn to'lash mumkin bo'lgan paytdan boshlab "
            "qancha vaqt to'lanishi mumkin. Mijozga ko'rsatiladigan to'lov muddati shu vaqt bilan hisoblanadi va "
            "muddat to'lanmasdan o'tsa, buyurtma bekor qilinadi. Obuna buyurtmasi yetkazib berish oralig'i "
            "tugaguncha ham kutadi. Haydovchi olib ketgan buyurtmalar hech qachon bekor qilinmaydi.",
            "warning": "Qisqaroq muddat to'lanmagan buyurtmalarni, jumladan to'lovni kutayotganlarini ham, tezroq "
            "bekor qiladi.",
        },
        "ru": {
            "label": "Срок оплаты онлайн-заказа",
            "description": "Сколько времени неоплаченный заказ Click или Payme можно оплатить с момента, когда его "
            "стало можно оплатить онлайн. Срок оплаты, который видит клиент, считается по этому времени, а когда он "
            "проходит без оплаты, заказ отменяется. Заказ по подписке также ждёт окончания своего окна доставки. "
            "Заказы, которые уже у водителя, никогда не отменяются.",
            "warning": "Более короткий срок раньше отменяет неоплаченные заказы, в том числе те, что уже ждут оплаты.",
        },
    },
    "CLICK_MERCHANT_API_TIMEOUT_SECONDS": {
        "uz": {
            "label": "Click API javobini kutish",
            "description": "Click merchant API'ga bitta murojaat (to'lov holati, pulni qaytarish, fiskal chek) "
            "javobni qancha kutadi; shundan keyin murojaat muvaffaqiyatsiz deb hisoblanadi va qayta yuboriladi. "
            "Quyidagi qayta urinishlar va kutishlar bilan birga bitta murojaat 240 soniya ichida tugashi kerak.",
        },
        "ru": {
            "label": "Ожидание ответа Click API",
            "description": "Сколько один запрос к merchant API Click (статус платежа, возврат, фискальный чек) ждёт "
            "ответа, прежде чем считается неудачным и повторяется. Вместе с повторами и паузами ниже один запрос "
            "должен уложиться в 240 секунд.",
        },
    },
    "CLICK_MERCHANT_API_MAX_RETRIES": {
        "uz": {
            "label": "Click API'ga qayta urinishlar",
            "description": "Kutish muddati tugasa, aloqa uzilsa yoki Click serverida xato bo'lsa, Click merchant "
            "API murojaati yana necha marta takrorlanadi. 0 — faqat bitta urinish.",
        },
        "ru": {
            "label": "Повторы запросов к Click API",
            "description": "Сколько ещё раз повторяется запрос к merchant API Click после истечения ожидания, "
            "обрыва соединения или ошибки сервера Click. 0 — только одна попытка.",
        },
    },
    "CLICK_MERCHANT_API_BACKOFF_BASE_SECONDS": {
        "uz": {
            "label": "Click'ka qayta urinishdan oldingi birinchi kutish",
            "description": "Muvaffaqiyatsiz Click merchant API murojaatini birinchi marta takrorlashdan oldingi "
            "tanaffus. Har bir keyingi tanaffus oldingisidan ikki baravar uzun, lekin quyidagi eng uzun kutishdan "
            "oshmaydi.",
        },
        "ru": {
            "label": "Первая пауза перед повтором Click",
            "description": "Пауза перед первым повтором неудачного запроса к merchant API Click. Каждая следующая "
            "пауза вдвое длиннее предыдущей, но не больше самой долгой паузы ниже.",
        },
    },
    "CLICK_MERCHANT_API_BACKOFF_MAX_SECONDS": {
        "uz": {
            "label": "Click'ka qayta urinishdan oldingi eng uzun kutish",
            "description": "Muvaffaqiyatsiz Click merchant API murojaatining ikki urinishi orasidagi eng uzun "
            "tanaffus.",
        },
        "ru": {
            "label": "Самая долгая пауза перед повтором Click",
            "description": "Самая долгая пауза между двумя попытками неудачного запроса к merchant API Click.",
        },
    },
    "CLICK_MERCHANT_API_CIRCUIT_FAILURE_THRESHOLD": {
        "uz": {
            "label": "Click murojaatlarini to'xtatishdan oldingi xatolar",
            "description": "Click merchant API'ga ketma-ket shuncha murojaat muvaffaqiyatsiz bo'lsa, murojaatlar "
            "quyidagi muddatga to'xtatiladi va darhol xato qaytaradi, shunda Click ishlamay qolganda har bir so'rov "
            "kutib qolmaydi.",
        },
        "ru": {
            "label": "Ошибок до паузы запросов к Click",
            "description": "После стольких неудачных запросов к merchant API Click подряд запросы приостанавливаются "
            "на время ниже и сразу завершаются ошибкой, чтобы сбой Click не задерживал каждый запрос.",
        },
    },
    "CLICK_MERCHANT_API_CIRCUIT_RECOVERY_SECONDS": {
        "uz": {
            "label": "Click murojaatlari tanaffusi",
            "description": "Yuqoridagi xatolardan keyin Click merchant API murojaatlari qancha vaqt to'xtatilib "
            "turadi. Keyin bitta murojaat sinab ko'riladi; u ishlasa, murojaatlar davom etadi.",
        },
        "ru": {
            "label": "Пауза запросов к Click",
            "description": "Как долго запросы к merchant API Click остаются приостановленными после ошибок выше. "
            "Затем пробуется один запрос; если он проходит, запросы возобновляются.",
        },
    },
    "CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED": {
        "uz": {
            "label": "Click'dagi takroriy to'lovni avtomatik qaytarish",
            "description": "Click allaqachon to'langan buyurtma uchun ikkinchi to'lovni tasdiqlasa, ikkinchi to'lov "
            "avtomatik qaytariladi. Har ikki holatda ham muhim audit ogohlantirishi yoziladi.",
            "warning": "Bu sozlama pul harakatiga ta'sir qiladi. U o'chiq bo'lsa, takroriy to'lov xodimlar uni qo'lda "
            "qaytarguncha mijozning kartasidan yechilgan holda qoladi.",
        },
        "ru": {
            "label": "Автоматически возвращать повторные списания Click",
            "description": "Когда Click подтверждает второе списание по уже оплаченному заказу, второе списание "
            "автоматически возвращается. В любом случае записывается важное предупреждение в журнал аудита.",
            "warning": "Эта настройка двигает деньги. Когда она выключена, повторное списание остаётся на карте "
            "клиента, пока сотрудники не вернут его вручную.",
        },
    },
    "PAYME_REQUEST_TIMEOUT_SECONDS": {
        "uz": {
            "label": "Payme API javobini kutish",
            "description": "Payme API'ga murojaat (mijoz kartasini saqlash, tekshirish va o'chirish) xato bilan "
            "tugashidan oldin javobni qancha kutadi.",
        },
        "ru": {
            "label": "Ожидание ответа Payme API",
            "description": "Сколько запрос к API Payme (сохранение, проверка и удаление карты клиента) ждёт ответа, "
            "прежде чем завершиться ошибкой.",
        },
    },
    "CLICK_CALLBACK_ALLOWLIST": {
        "uz": {
            "label": "Click xabarlari manzillari",
            "description": "Click to'lov xabarlari keladigan IP manzillar; boshqa manzildan kelgan xabar rad "
            "etiladi. Bo'sh ro'yxat — manzil tekshirilmaydi; asosiy serverda bo'sh ro'yxat qabul qilinmaydi.",
            "warning": _IP_LIST_WARNING["uz"],
        },
        "ru": {
            "label": "Адреса уведомлений Click",
            "description": "IP-адреса, с которых могут приходить уведомления об оплате от Click; уведомление с "
            "другого адреса отклоняется. Пустой список — адрес не проверяется; рабочий сервер не принимает пустой "
            "список.",
            "warning": _IP_LIST_WARNING["ru"],
        },
    },
    "PAYME_WEBHOOK_IPS": {
        "uz": {
            "label": "Payme xabarlari manzillari",
            "description": "Payme to'lov xabarlari keladigan IP manzillar; boshqa manzildan kelgan xabar rad "
            "etiladi. Bo'sh ro'yxat — manzil tekshirilmaydi; asosiy serverda bo'sh ro'yxat qabul qilinmaydi.",
            "warning": _IP_LIST_WARNING["uz"],
        },
        "ru": {
            "label": "Адреса уведомлений Payme",
            "description": "IP-адреса, с которых могут приходить уведомления об оплате от Payme; уведомление с "
            "другого адреса отклоняется. Пустой список — адрес не проверяется; рабочий сервер не принимает пустой "
            "список.",
            "warning": _IP_LIST_WARNING["ru"],
        },
    },
    "WEBHOOK_TIMESTAMP_TOLERANCE": {
        "uz": {
            "label": "Xabar vaqtidagi ruxsat etilgan farq",
            "description": "To'lov xabaridagi vaqt bilan server soati orasidagi eng katta farq. Farqi bundan katta "
            "xabar takroran yuborilgan bo'lishi mumkin deb rad etiladi.",
            "warning": "Juda kichik farq soatlar biroz farq qilganda Click va Payme'ning haqiqiy xabarlarini rad "
            "etadi.",
        },
        "ru": {
            "label": "Допустимое расхождение времени уведомления",
            "description": "Наибольшая разница между временем в уведомлении об оплате и часами сервера. Уведомление "
            "с большим расхождением отклоняется как возможный повтор.",
            "warning": "Слишком малое значение отклоняет настоящие уведомления Click и Payme, когда часы немного "
            "расходятся.",
        },
    },
    "WEBHOOK_NONCE_TTL": {
        "uz": {
            "label": "Takroriy xabarlarni eslab qolish",
            "description": "To'lov xabari qancha vaqt eslab qolinadi; shu vaqt ichida yana yuborilgan aynan shu "
            "xabar takroriy deb rad etiladi.",
        },
        "ru": {
            "label": "Память о повторах",
            "description": "Как долго запоминается уведомление об оплате, чтобы такое же уведомление, присланное "
            "снова за это время, было отклонено как повтор.",
        },
    },
    "PROVIDER_WEBHOOK_GLOBAL_LIMIT": {
        "uz": {
            "label": "Bitta to'lov tizimidan xabarlar chegarasi",
            "description": "Bitta to'lov tizimi (Click yoki Payme) bitta hisoblash oralig'ida yubora oladigan eng "
            "ko'p xabarlar soni. Undan oshsa, server \"band, keyinroq qayta urinib ko'ring\" deb javob beradi va "
            "to'lov tizimi ularni oraliqdan keyin qayta yuboradi.",
            "warning": "Juda past chegara to'lov tizimi bir vaqtda ko'p xabarni qayta yuborganda Click va Payme "
            "to'lov tasdiqlarini kechiktiradi.",
        },
        "ru": {
            "label": "Лимит уведомлений от одной платёжной системы",
            "description": "Наибольшее число уведомлений, которое одна платёжная система (Click или Payme) может "
            "прислать за одно окно подсчёта. Сверх него сервер отвечает «занят, повторите позже», и платёжная "
            "система присылает их снова после окна.",
            "warning": "Слишком низкий лимит задерживает подтверждения оплат Click и Payme, когда платёжная система "
            "повторяет много уведомлений сразу.",
        },
    },
    "PROVIDER_WEBHOOK_WINDOW_SECONDS": {
        "uz": {
            "label": "Xabarlarni hisoblash oralig'i",
            "description": "Yuqoridagi xabarlar chegarasi hisoblanadigan oraliq uzunligi.",
        },
        "ru": {
            "label": "Окно подсчёта уведомлений",
            "description": "Длина окна, в котором считается лимит уведомлений выше.",
        },
    },
    "CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS": {
        "uz": {
            "label": "Fiskal chekni qayta so'rashdan oldin kutish",
            "description": "Click to'lov chekini qabul qilgan, lekin soliq idorasining chek havolasi (QR) hali tayyor "
            "bo'lmasa, chek shu kutishdan keyin qayta so'raladi.",
        },
        "ru": {
            "label": "Пауза перед повторным запросом фискального чека",
            "description": "Если Click принял чек платежа, но ссылка на чек налоговой (QR) ещё не готова, чек "
            "запрашивается снова после этой паузы.",
        },
    },
    "CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS": {
        "uz": {
            "label": "Fiskal chek uchun urinishlar",
            "description": "Bitta to'lovning cheki birinchi yuborishni ham qo'shib hammasi bo'lib necha marta "
            "yuboriladi yoki so'raladi. Shundan keyin chek havolasi avtomatik so'ralmaydi; xodimlar uni to'lov "
            "sahifasidan qayta yuborishi mumkin. 1 — birinchi yuborishdan keyin qayta so'ralmaydi.",
        },
        "ru": {
            "label": "Попытки получить фискальный чек",
            "description": "Сколько раз всего чек одного платежа отправляется или запрашивается, включая первую "
            "отправку. После этого ссылка на чек автоматически не запрашивается; сотрудники могут повторить "
            "попытку со страницы платежа. 1 — после первой отправки больше не запрашивается.",
        },
    },
    "TAX_COMMITTEE_API_TIMEOUT_SECONDS": {
        "uz": {
            "label": "Soliq qo'mitasi API javobini kutish",
            "description": "Soliq qo'mitasining markirovka kodlari xizmatiga (Asl Belgisi) murojaat javobni qancha "
            "kutadi, keyin muvaffaqiyatsiz bo'ladi: chek yuborilishidan oldin mahsulotning markirovka kodlarini "
            "tekshirish va ishlatilgan deb belgilash.",
        },
        "ru": {
            "label": "Ожидание ответа API Налогового комитета",
            "description": "Сколько запрос к сервису кодов маркировки Налогового комитета (Asl Belgisi) ждёт ответа, "
            "прежде чем завершиться ошибкой: проверка и выбытие кодов маркировки товара перед отправкой чека.",
        },
    },
    "MARKING_CODE_LOW_STOCK_THRESHOLD": {
        "uz": {
            "label": "Markirovka kodlari kam deb ogohlantirish chegarasi",
            "description": "Markirovka kodi talab qilinadigan mahsulotda ishlatilmagan kodlar shu sondan kam qolsa, "
            "admin paneldagi Mahsulotlar sahifasida u \"Yorliqlar kam\" deb belgilanadi. Mahsulotning o'z minimal "
            "zaxira darajasi undan yuqori bo'lsa, o'shanisi olinadi.",
        },
        "ru": {
            "label": "Предупреждать о нехватке кодов маркировки ниже",
            "description": "Товар, которому нужны коды маркировки, помечается «Мало этикеток» на странице «Товары» в "
            "панели администратора, когда неиспользованных кодов остаётся меньше этого числа. Если собственный "
            "минимальный остаток товара выше, берётся он.",
        },
    },
    "PRE_PAYMENT_UTILISATION_WAIT_SECONDS": {
        "uz": {
            "label": "Markirovka kodlari ishlatilgandan keyin to'lov havolasigacha kutish",
            "description": "Click yoki karta bilan to'lanadigan buyurtmaning markirovka kodlari rasmiylashtirish "
            "paytida Soliq qo'mitasida ishlatilgan deb belgilanishi kerak bo'lsa (tayyor kodlar zaxirasi buyurtmani "
            "qoplamagan bo'lsa), mijoz to'lov havolasini shu kutishdan keyin oladi, shunda chek yuborilishidan oldin "
            "kodlar ishlatilgan deb qayd etilgan bo'ladi. Bu vaqtda bot va sayt \"tayyorlanmoqda\" xabarini "
            "ko'rsatadi. 0 — kutilmaydi.",
            "warning": "Juda qisqa kutish fiskal chekning rad etilishiga olib kelishi mumkin, chunki mijoz to'lov "
            "qilganda Soliq qo'mitasi kodlarni hali ishlatilgan deb qayd etmagan bo'ladi. Uzoq kutish to'lov "
            "havolasini kechiktiradi va kutish davomida mijozlar botini band qiladi.",
        },
        "ru": {
            "label": "Пауза перед ссылкой на оплату после выбытия кодов маркировки",
            "description": "Если коды маркировки заказа с оплатой через Click или картой нужно вывести из оборота в "
            "Налоговом комитете при оформлении (готовый запас кодов не покрыл заказ), клиент получает ссылку на "
            "оплату после этой паузы, чтобы коды были учтены как выбывшие до отправки чека. Бот и сайт в это время "
            "показывают сообщение «готовим». 0 — без паузы.",
            "warning": "Слишком короткая пауза может привести к отказу в фискальном чеке: когда клиент платит, "
            "Налоговый комитет ещё не учёл коды как выбывшие. Долгая пауза задерживает ссылку на оплату и на всё "
            "это время занимает бот для клиентов.",
        },
    },
    "TAX_COMMITTEE_DEFAULT_EXPIRE_DAYS": {
        "uz": {
            "label": "Markirovka kodlari uchun bildiriladigan yaroqlilik muddati",
            "description": "Mahsulotning markirovka kodlari ishlatilgan deb belgilanganda Soliq qo'mitasiga "
            "bugundan boshlab necha kunlik yaroqlilik muddati bildiriladi — o'z yaroqlilik muddati bo'lmagan "
            "mahsulot uchun. Admin paneldagi Mahsulotlar sahifasidan tashqarida yaratilgan mahsulot ham shu "
            "muddatni oladi.",
        },
        "ru": {
            "label": "Срок годности, сообщаемый для кодов маркировки",
            "description": "Срок годности в днях от сегодняшнего дня, который сообщается Налоговому комитету при "
            "выбытии кодов маркировки товара, если у товара нет своего срока годности. Этот же срок получает товар, "
            "созданный не через страницу «Товары» в панели администратора.",
        },
    },
    "PAYMENT_SIDE_EFFECT_SWEEP_DAYS": {
        "uz": {
            "label": "Yo'qolgan cheklar va tasdiqlarni tiklash muddati",
            "description": "Yakunlangan to'lovlarni tiklash (Tizim > To'lovlar jadvali) Click va karta "
            "to'lovlarining yo'qolib qolgan (nosozlik, navbat uzilishi) fiskal chekini va mijozga \"to'lov "
            "tasdiqlandi\" xabarini qayta yuboradi. U shuncha kun ichida qilingan to'lovlarni ko'rib chiqadi.",
        },
        "ru": {
            "label": "Восстанавливать потерянные чеки и подтверждения за",
            "description": "Восстановление завершённых платежей («Система» > «Расписание: платежи») заново "
            "отправляет фискальный чек и сообщение клиенту «оплата "
            "подтверждена» для платежей Click и картой, у которых они потерялись (сбой, перебой очереди). Она "
            "смотрит платежи, сделанные за это число дней.",
        },
    },
    "PAYMENT_FISCALIZATION_STALE_MINUTES": {
        "uz": {
            "label": "Tugallanmagan fiskal chek qayta yuboriladi",
            "description": "To'lovning hali rasmiylashtirilmagan va shuncha vaqt davomida o'zgarmagan fiskal cheki "
            "yuqoridagi tiklash tekshiruvi tomonidan qayta yuboriladi. Xodimlar ko'rib chiqishi kerak bo'lgan "
            "cheklarga (barcha urinishlar tugagan) tegilmaydi.",
        },
        "ru": {
            "label": "Незавершённый фискальный чек отправляется снова через",
            "description": "Фискальный чек платежа, который ещё не оформлен и не менялся столько времени, "
            "отправляется снова проверкой восстановления выше. Чеки, которые должны проверить сотрудники (все "
            "попытки использованы), не трогаются.",
        },
    },
    "COD_ACTIVE_DEBT_LIMIT": {
        "uz": {
            "label": "Naqd to'lov o'chirilishigacha to'lanmagan naqd buyurtmalar",
            "description": "Mijozda (bog'langan telefonlari bilan birga) yoki umumiy manzilda shuncha yetkazilgan, "
            "lekin to'liq to'lanmagan naqd buyurtma bo'lsa VA bu qarzlar jami quyidagi summadan oshsa, yetkazib "
            "berishda naqd to'lov o'chiriladi. Ikkalasi ham bajarilishi kerak. Karta orqali to'lov ochiq qoladi; "
            "naqd to'lov chegarasidan ozod qilingan mijozlar va do'konlar uchun naqd to'lov hech qachon "
            "o'chirilmaydi.",
        },
        "ru": {
            "label": "Неоплаченных заказов за наличные до отключения наличных",
            "description": "Оплата наличными при получении отключается для клиента (вместе с его связанными "
            "телефонами) или общего адреса, когда у него столько доставленных, но не полностью оплаченных заказов за "
            "наличные И эти долги вместе превышают сумму ниже. Нужны оба условия. Оплата картой остаётся доступной; "
            "клиентам, освобождённым от лимита наличных, и магазинам наличные никогда не отключаются.",
        },
    },
    "COD_DEBT_AMOUNT_THRESHOLD": {
        "uz": {
            "label": "Naqd to'lov o'chirilishigacha to'lanmagan summa",
            "description": "Naqd buyurtmalar bo'yicha to'lanmagan qarz (oldindan to'lov chegirilgandan keyin) shu "
            "summadan oshsa va yuqoridagi buyurtmalar soni ham yetsa, yetkazib berishda naqd to'lov o'chiriladi. "
            "Mijozlar boti naqd to'lovni rad etganda shu summani ko'rsatadi.",
        },
        "ru": {
            "label": "Неоплаченная сумма до отключения наличных",
            "description": "Долг по заказам за наличные (за вычетом предоплаты), который должен быть превышен вместе "
            "с числом заказов выше, чтобы оплата наличными при получении отключилась. Бот для клиентов показывает "
            "эту сумму, когда отказывает в оплате наличными.",
        },
    },
    "COD_CASH_WARNING_THRESHOLD_UZS": {
        "uz": {
            "label": "Haydovchi qo'lidagi naqd uchun ogohlantirish chegarasi",
            "description": "Haydovchi qo'lidagi naqd pul shu summaga yetganda, uning naqd sessiyasi naqd pul "
            "ekranida va Yetkazib berish hisobotlarida \"Qo'ldagi naqd pul ogohlantirish chegarasidan yuqori\" deb "
            "belgilanadi. Shu sessiyalardagi takroriy naqd pul farqi ogohlantirishi Savdo va xodimlar > "
            "Haydovchilar bo'limida sozlanadi.",
        },
        "ru": {
            "label": "Предупреждение о наличных на руках у водителя от",
            "description": "Когда наличные на руках у водителя достигают этой суммы, его сессия наличных "
            "помечается «Наличные на руках выше порога предупреждения» на его экране наличных и в отчётах по "
            "доставке. Предупреждение о повторных расхождениях наличных на тех же сессиях настраивается в разделе "
            "«Продажи и сотрудники» > «Водители».",
        },
    },
    "COD_CASH_ESCALATION_THRESHOLD_UZS": {
        "uz": {
            "label": "Haydovchi qo'lidagi naqd uchun eskalatsiya chegarasi",
            "description": "Haydovchi qo'lidagi naqd pul shu summaga yetganda, uning naqd sessiyasi ogohlantirish "
            "o'rniga \"Qo'ldagi naqd pul eskalatsiya chegarasidan yuqori\" deb belgilanadi.",
        },
        "ru": {
            "label": "Эскалация по наличным на руках у водителя от",
            "description": "Когда наличные на руках у водителя достигают этой суммы, его сессия наличных "
            "помечается «Наличные на руках выше порога эскалации» вместо предупреждения.",
        },
    },
    "COD_RECONCILIATION_WARNING_DAYS": {
        "uz": {
            "label": "Haydovchi naqd sessiyasi muddati o'tguncha kunlar",
            "description": "Haydovchining naqd sessiyasi ochilganidan necha kun o'tib muddati o'tgan hisoblanadi: "
            "u menejerlar uchun belgilanadi va haydovchiga naqdni topshirish haqida eslatmalar yuborila boshlaydi. "
            "O'zgartirishdan keyin ochilgan sessiyalarga qo'llanadi; ochiq sessiya o'ziga berilgan muddatni "
            "saqlaydi.",
        },
        "ru": {
            "label": "Дней до просрочки сессии наличных водителя",
            "description": "Через сколько дней после открытия сессия наличных водителя считается просроченной: она "
            "отмечается для менеджеров, а водителю начинают приходить напоминания сдать наличные. Действует для "
            "сессий, открытых после изменения; открытая сессия сохраняет назначенный ей срок.",
        },
    },
    "COD_REMINDER_INTERVAL_MINUTES": {
        "uz": {
            "label": "Haydovchiga naqd haqida eslatma oralig'i",
            "description": "Naqd sessiyasi muddati o'tgan haydovchiga naqdni topshirish haqida qanchalik tez-tez "
            "eslatiladi. 60 dan kam bo'lsa, tekshiruv har shuncha daqiqada ishlaydi; 60 va undan ko'p bo'lsa, "
            "soatiga bir marta ishlaydi va oxirgi eslatmadan beri shuncha vaqt o'tgandagina eslatadi.",
        },
        "ru": {
            "label": "Напоминание водителю о наличных каждые",
            "description": "Как часто водителю с просроченной сессией наличных напоминают сдать наличные. Если "
            "меньше 60, проверка идёт каждые столько минут; при 60 и больше она идёт раз в час и напоминает, "
            "только когда с последнего напоминания прошло столько времени.",
        },
    },
    "CASH_EDIT_WINDOW_HOURS": {
        "uz": {
            "label": "Yig'ilgan naqdni tuzatish muddati",
            "description": "Yetkazib berilgandan keyin necha soat davomida admin haydovchi naqd to'lovli buyurtmada "
            "yig'gan naqd summani hali tuzatishi mumkin.",
        },
        "ru": {
            "label": "Исправить собранные наличные в течение",
            "description": "Сколько часов после доставки администратор ещё может исправить сумму наличных, которую "
            "водитель собрал по заказу с оплатой при получении.",
        },
    },
    "MAX_PAY_AMOUNT": {
        "uz": {
            "label": "Savdo agenti to'lovining eng katta summasi",
            "description": "Savdo agenti to'loviga oid bitta yozuv ko'tara oladigan eng katta summa: to'lov tuzatishi "
            "(ikki tomonga ham), asosiy maosh, jarima yoki jarima turining standart summasi, to'lov rejasining bonus "
            "summasi yoki chegarasi. Bundan katta summa saqlashda xato yozilgan deb rad etiladi.",
            "warning": "Juda baland chegara xato yozilgan summani o'tkazib yuboradi, bitta juda katta yozuv esa "
            "barcha agentlar uchun oylik to'lovni yopishni to'xtatib qo'yishi mumkin.",
        },
        "ru": {
            "label": "Наибольшая сумма в оплате торгового агента",
            "description": "Наибольшая сумма, которую может содержать одна запись оплаты торгового агента: "
            "корректировка (в любую сторону), базовый оклад, штраф или сумма типа штрафа по умолчанию, сумма или "
            "порог бонуса в плане оплаты. Большая сумма отклоняется при сохранении как опечатка.",
            "warning": "Слишком высокий предел пропускает опечатку, а одна огромная запись может остановить "
            "закрытие месяца по оплате для всех агентов.",
        },
    },
}
