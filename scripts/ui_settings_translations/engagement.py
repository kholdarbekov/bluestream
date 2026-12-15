"""uz/ru copy of the Settings group `engagement` (English: the registry). See __init__.py for the shape."""

GROUP = {
    "uz": {
        "label": "Mijozlar bilan aloqa",
        "description": "Qayta buyurtma eslatmalari va kim ketib qolgan hisoblanishi, tugallanmagan ro'yxatdan o'tish, "
        "manzil va buyurtma eslatmalari (tizim va bot ichida yuboriladigan), mijoz segmentlari, Sodiqlik dasturlari "
        "sahifasida yo'q qoidalar, bildirishnoma kampaniyalari va ommaviy yuborish.",
    },
    "ru": {
        "label": "Вовлечение клиентов",
        "description": "Напоминания о повторном заказе и кто считается ушедшим, напоминания о незавершённой "
        "регистрации, адресе и оформлении заказа (от системы и внутри бота), сегменты клиентов, правила лояльности вне "
        "страницы программ, рассылки уведомлений и массовые отправки.",
    },
}

LINKS = {
    "loyalty_programs": {"uz": "Sodiqlik dasturlari", "ru": "Программы лояльности"},
    "lapsed_customers": {"uz": "Ketib qolgan mijozlar", "ru": "Ушедшие клиенты"},
    "onboarding_reminders": {"uz": "Ro'yxatdan o'tish eslatmalari", "ru": "Напоминания о регистрации"},
}

SECTIONS = {
    "reorder_reminders": {"uz": "Qayta buyurtma eslatmalari", "ru": "Напоминания о повторном заказе"},
    "lapse_detection": {"uz": "Kim ketib qolgan hisoblanadi", "ru": "Кто считается ушедшим"},
    "reorder_follow_up": {"uz": "Xodimlarning qayta aloqasi", "ru": "Работа сотрудников с ушедшими"},
    "reminder_unsubscribe": {"uz": "Eslatmalardan obunani bekor qilish", "ru": "Отписка от напоминаний"},
    "onboarding_reminders": {
        "uz": "Tugallanmagan ro'yxatdan o'tish, manzil va buyurtma eslatmalari",
        "ru": "Напоминания о незавершённой регистрации, адресе и заказе",
    },
    "reminders_in_the_bot": {"uz": "Bot ichidagi eslatmalar", "ru": "Напоминания в боте"},
    "reminder_hours_in_the_bot": {"uz": "Botdagi eslatmalar vaqti", "ru": "Время напоминаний в боте"},
    "customer_segments": {"uz": "Hisobotlardagi mijoz segmentlari", "ru": "Сегменты клиентов в отчётах"},
    "loyalty": {
        "uz": "Sodiqlik dasturi sahifasida yo'q qoidalar",
        "ru": "Правила лояльности вне страницы программ",
    },
    "notification_campaigns": {"uz": "Bildirishnoma kampaniyalari", "ru": "Рассылки уведомлений"},
    "bulk_notifications": {"uz": "Ommaviy bildirishnoma yuborish", "ru": "Массовая отправка уведомлений"},
}

SETTINGS = {
    "REORDER_REMINDERS_MODE": {
        "uz": {
            "label": "Qayta buyurtma eslatmalari",
            "description": "O'chiq — hech narsa yuborilmaydi. Sinov rejimi ketib qolgan mijozlarni topadi va "
            "\"Ketib qolgan mijozlar\" sahifasini to'ldiradi, lekin hech kimga xabar yubormaydi. Yoqilgan — "
            "eslatmalar Telegram yoki email orqali yuboriladi.",
            "warning": "Yoqilganda xabarlar haqiqiy mijozlarga boradi. Maxfiylik siyosatidagi eslatmalar haqidagi "
            "matn hali yuristlar tekshiruvidan o'tmagan.",
        },
        "ru": {
            "label": "Напоминания о повторном заказе",
            "description": "«Выкл.» — ничего не отправляется. Пробный режим находит ушедших клиентов и заполняет "
            "страницу «Ушедшие клиенты», никому не отправляя сообщений. «Вкл.» — напоминания уходят в Telegram "
            "или на email.",
            "warning": "Во включённом режиме сообщения получают реальные клиенты. Текст о напоминаниях в политике "
            "конфиденциальности ещё ждёт проверки юриста.",
        },
    },
    "REORDER_REMINDER_LOCAL_TIME": {
        "uz": {
            "label": "Eslatmalarning kunlik ishga tushish vaqti",
            "description": "Ketib qolgan mijozlarni topib, eslatma yuboradigan kunlik ishning Toshkent vaqti. "
            "09:00 dan 15:59 gacha bo'lishi mumkin, shunda barcha xabarlar 18:00 gacha yuborib bo'linadi.",
        },
        "ru": {
            "label": "Время ежедневного запуска напоминаний",
            "description": "Время (по Ташкенту) ежедневного запуска, который находит ушедших клиентов и отправляет "
            "напоминания. Допустимо с 09:00 до 15:59, чтобы все сообщения ушли до 18:00.",
        },
    },
    "REORDER_REMINDER_MAX_PER_EPISODE": {
        "uz": {
            "label": "Bir uzilishga eslatmalar soni",
            "description": "Mijoz buyurtma berishni to'xtatganda unga nechta eslatma boradi: 1 yoki 2. Ikkinchisi "
            "qisqa qo'shimcha eslatma.",
        },
        "ru": {
            "label": "Напоминаний на один перерыв",
            "description": "Сколько напоминаний получает клиент, переставший заказывать: 1 или 2. Второе — "
            "короткое повторное.",
        },
    },
    "REORDER_REMINDER_GAP_DAYS": {
        "uz": {
            "label": "Eslatmalar orasidagi kunlar",
            "description": "Bitta uzilishdagi birinchi va ikkinchi eslatma orasidagi kunlar soni.",
        },
        "ru": {
            "label": "Дней между напоминаниями",
            "description": "Сколько дней проходит между первым и вторым напоминанием.",
        },
    },
    "REORDER_REMINDER_SNOOZE_DAYS": {
        "uz": {
            "label": "\"Keyinroq eslatish\" kechiktirishi",
            "description": "Birinchi eslatmadagi \"Keyinroq eslatish\" tugmasi ikkinchi eslatmani necha kunga "
            "suradi. Tugma mijozga shu sonni aytadi.",
        },
        "ru": {
            "label": "Отсрочка «Напомнить позже»",
            "description": "На сколько дней кнопка «Напомнить позже» в первом напоминании откладывает второе. "
            "Кнопка называет клиенту это число.",
        },
    },
    "REORDER_REMINDER_MAX_ITEMS": {
        "uz": {
            "label": "Eslatmada ko'rsatiladigan buyurtma qatorlari",
            "description": "Eslatma mijozning oxirgi buyurtmasidan nechta qatorni nomlaydi (eng kattasidan "
            "boshlab), Telegramda ham, emailda ham.",
        },
        "ru": {
            "label": "Строк заказа в напоминании",
            "description": "Сколько строк последнего заказа клиента называет напоминание (начиная с самой "
            "крупной), в Telegram и в письме.",
        },
    },
    "REORDER_REMINDER_LATER_TAPS_PER_HOUR": {
        "uz": {
            "label": "Soatiga \"Keyinroq eslatish\" bosishlari",
            "description": "Bitta mijoz bir soatda \"Keyinroq eslatish\" tugmasini necha marta bosishi mumkin; "
            "ortiqchasi rad etiladi. Faqat nosoz mijoz dasturini to'xtatadi: odatda mijoz bir-ikki marta bosadi.",
        },
        "ru": {
            "label": "Нажатий «Напомнить позже» в час",
            "description": "Сколько раз один клиент может нажать «Напомнить позже» за час; лишние нажатия "
            "отклоняются. Защищает только от сбойного клиента: обычно нажимают один-два раза.",
        },
    },
    "REORDER_REMINDER_FALLBACK_DAYS": {
        "uz": {
            "label": "Tarixsiz uzilish chegarasi",
            "description": "Odatiy buyurtma oralig'ini bilish uchun yetkazishlari kam bo'lgan mijoz shuncha kun "
            "yetkazib berish bo'lmasa, ketib qolgan hisoblanadi.",
        },
        "ru": {
            "label": "Порог перерыва без истории",
            "description": "Клиент, у которого слишком мало доставок, чтобы знать его обычный ритм, считается "
            "ушедшим после стольких дней без доставки.",
        },
    },
    "REORDER_REMINDER_RATIO": {
        "uz": {
            "label": "Uzilish koeffitsienti",
            "description": "Oxirgi yetkazishdan beri o'tgan kunlar mijozning odatiy yetkazishlar oralig'ini shu "
            "songa ko'paytirilganidan oshsa, u ketib qolgan hisoblanadi. 1 dan katta bo'lishi kerak.",
        },
        "ru": {
            "label": "Множитель перерыва",
            "description": "Клиент считается ушедшим, когда дней с последней доставки становится больше, чем его "
            "обычный промежуток между доставками, умноженный на это число. Должно быть больше 1.",
        },
    },
    "REORDER_REMINDER_MIN_DELIVERIES": {
        "uz": {
            "label": "Shaxsiy ritm uchun kerakli yetkazishlar",
            "description": "Mijozning o'z odatiy oralig'i tarixsiz chegaraning o'rnini egallashi uchun kerak "
            "bo'lgan yetkazib berish kunlari soni.",
        },
        "ru": {
            "label": "Доставок для личного ритма",
            "description": "Сколько дней с доставкой нужно клиенту, чтобы вместо порога без истории "
            "использовался его собственный обычный промежуток.",
        },
    },
    "REORDER_REMINDER_FRESH_DAYS": {
        "uz": {
            "label": "Eslatish kech bo'ladigan muddat",
            "description": "Muddati shundan ko'p kun oldin kelgan uzilish uchun xabar yuborilmaydi, faqat xodimlar "
            "uchun \"Ketib qolgan mijozlar\" sahifasida qator paydo bo'ladi.",
        },
        "ru": {
            "label": "Поздно напоминать через",
            "description": "Если перерыв наступил больше стольких дней назад, сообщение не отправляется — только "
            "строка для сотрудников на странице «Ушедшие клиенты».",
        },
    },
    "REORDER_REMINDER_LIVE_ORDER_GRACE_DAYS": {
        "uz": {
            "label": "Ochiq buyurtma yo'lda hisoblanadigan muddat",
            "description": "Shuncha kundan yosh (yoki bugungi yoki keyingi sanaga belgilangan) yetkazilmagan "
            "buyurtma mijoz allaqachon qayta buyurtma berganini bildiradi, eslatma yuborilmaydi. Eskisi "
            "xodimlarga tiqilib qolgan buyurtma sifatida ko'rsatiladi.",
        },
        "ru": {
            "label": "Открытый заказ считается в пути",
            "description": "Недоставленный заказ моложе стольких дней (или на сегодня и позже) означает, что "
            "клиент уже заказал снова, и напоминание не отправляется. Более старый показывается сотрудникам как "
            "застрявший.",
        },
    },
    "REORDER_REMINDER_ESCALATE_AFTER_DAYS": {
        "uz": {
            "label": "Xodimlarga topshirish muddati",
            "description": "Oxirgi eslatmadan keyin necha kun o'tib, qayta buyurtma bermagan mijoz \"Ketib qolgan "
            "mijozlar\" sahifasida va kunlik dayjest emailida xodimlarga topshiriladi.",
        },
        "ru": {
            "label": "Передать сотрудникам через",
            "description": "Через сколько дней после последнего напоминания клиент, не заказавший снова, "
            "передаётся сотрудникам на странице «Ушедшие клиенты» и в ежедневном письме-сводке.",
        },
    },
    "REORDER_REMINDER_DIGEST_TOP": {
        "uz": {
            "label": "Dayjest emailidagi mijozlar",
            "description": "Xodimlarga yuboriladigan dayjest emailida eng shoshilinchidan boshlab nechta mijoz "
            "nomi keltiriladi. Email har doim umumiy sonni ham ko'rsatadi.",
        },
        "ru": {
            "label": "Клиентов в письме-сводке",
            "description": "Сколько клиентов, начиная с самых срочных, называет письмо-сводка для сотрудников. "
            "Общее число в письме указывается всегда.",
        },
    },
    "REMINDERS_UNSUBSCRIBE_RATE_LIMIT": {
        "uz": {
            "label": "Obunani bekor qilish sahifasi cheklovi",
            "description": "Bitta internet manzil eslatmalardan obunani bekor qilish sahifalarining har biriga "
            "nechta so'rov yuborishi mumkin, masalan \"120/hour\". Kengroq qoldiring: pochta xizmatlari bu "
            "havolalarni ko'plab mijozlar uchun bir nechta manzildan ochadi.",
        },
        "ru": {
            "label": "Лимит страницы отписки",
            "description": "Сколько запросов один интернет-адрес может сделать к каждой странице отписки от "
            "напоминаний, например «120/hour». Оставьте с запасом: почтовые сервисы открывают эти ссылки для "
            "многих клиентов с немногих адресов.",
        },
    },
    "REMINDERS_UNSUBSCRIBE_UNDO_HOURS": {
        "uz": {
            "label": "Obunani bekor qilishni qaytarish muddati",
            "description": "\"Obuna bekor qilindi\" sahifasidagi \"Ortga qaytarish\" tugmasi qancha vaqt ishlaydi.",
        },
        "ru": {
            "label": "Срок отмены отписки",
            "description": "Сколько времени работает кнопка «Отменить» на странице «Вы отписались».",
        },
    },
    "NUDGE_REGISTRATION_CLOSED_MODE": {
        "uz": {
            "label": "Yopilgan ro'yxatdan o'tish eslatmasi",
            "description": "Botda ro'yxatdan o'tishi tugallanmay yopilgan mijozga, u quyida belgilangan vaqt "
            "davomida jim qolgach, bitta xabar. O'chiq — hech narsa yuborilmaydi. Sinov rejimi kimga borishini "
            "\"Ro'yxatdan o'tish eslatmalari\" sahifasida ko'rsatadi, lekin hech kimga yozmaydi. Yoqilgan — xabar "
            "yuboriladi.",
            "warning": "Yoqilganda xabarlar haqiqiy mijozlarga boradi. Avval maxfiylik sahifasida xizmat "
            "eslatmalari haqidagi qator e'lon qilingan bo'lishi kerak.",
        },
        "ru": {
            "label": "Напоминание о закрытой регистрации",
            "description": "Одно сообщение клиенту, чья регистрация в боте закрылась незавершённой, когда он молчит "
            "дольше заданного ниже времени. «Выкл.» — ничего не отправляется. Пробный режим показывает на странице "
            "«Напоминания о регистрации», кому бы оно ушло, никому не отправляя. «Вкл.» — сообщение отправляется.",
            "warning": "Во включённом режиме сообщения получают реальные клиенты. Сначала на странице "
            "конфиденциальности должна появиться строка о сервисных напоминаниях.",
        },
    },
    "NUDGE_ADDRESS_MODE": {
        "uz": {
            "label": "Manzil yo'qligi haqida eslatma",
            "description": "Ro'yxatdan o'tgan, lekin yetkazib berish manzilini saqlamagan mijozga quyida belgilangan "
            "vaqtlarda ko'pi bilan ikkita eslatma. O'chiq — hech narsa yuborilmaydi. Sinov rejimi kimga borishini "
            "\"Ro'yxatdan o'tish eslatmalari\" sahifasida ko'rsatadi, lekin hech kimga yozmaydi. Yoqilgan — "
            "eslatmalar Telegram yoki email orqali yuboriladi.",
            "warning": "Yoqilganda xabarlar haqiqiy mijozlarga boradi. Avval maxfiylik sahifasida xizmat "
            "eslatmalari haqidagi qator e'lon qilingan bo'lishi kerak.",
        },
        "ru": {
            "label": "Напоминание об адресе",
            "description": "До двух напоминаний, в заданное ниже время, клиенту, который зарегистрировался, "
            "но не сохранил адрес доставки. «Выкл.» — ничего не отправляется. Пробный режим показывает на странице "
            "«Напоминания о регистрации», кому бы они ушли, никому не отправляя. «Вкл.» — напоминания уходят в "
            "Telegram или на email.",
            "warning": "Во включённом режиме сообщения получают реальные клиенты. Сначала на странице "
            "конфиденциальности должна появиться строка о сервисных напоминаниях.",
        },
    },
    "NUDGE_CART_MODE": {
        "uz": {
            "label": "Tugallanmagan buyurtma eslatmasi",
            "description": "Buyurtma rasmiylashtirishni boshlab, buyurtma bermagan mijozga quyida belgilangan "
            "vaqtlarda ko'pi bilan ikkita eslatma. O'chiq — hech narsa yuborilmaydi. Sinov rejimi kimga borishini "
            "\"Ro'yxatdan o'tish eslatmalari\" sahifasida ko'rsatadi, lekin hech kimga yozmaydi. Yoqilgan — "
            "eslatmalar Telegram yoki email orqali yuboriladi.",
            "warning": "Yoqilganda xabarlar haqiqiy mijozlarga boradi. Avval maxfiylik sahifasida xizmat "
            "eslatmalari haqidagi qator e'lon qilingan bo'lishi kerak.",
        },
        "ru": {
            "label": "Напоминание о незавершённом заказе",
            "description": "До двух напоминаний, в заданное ниже время, клиенту, который начал оформлять "
            "заказ, но не оформил его. «Выкл.» — ничего не отправляется. Пробный режим показывает на странице "
            "«Напоминания о регистрации», кому бы они ушли, никому не отправляя. «Вкл.» — напоминания уходят в "
            "Telegram или на email.",
            "warning": "Во включённом режиме сообщения получают реальные клиенты. Сначала на странице "
            "конфиденциальности должна появиться строка о сервисных напоминаниях.",
        },
    },
    "NUDGE_CART_MAX_AGE_HOURS": {
        "uz": {
            "label": "Eslatiladigan eng eski savat",
            "description": "Bundan uzoqroq vaqt o'zgarmagan savat uchun buyurtma eslatmasi yuborilmaydi.",
        },
        "ru": {
            "label": "Самая старая корзина для напоминания",
            "description": "О корзине, которая не менялась дольше этого срока, напоминание о заказе не отправляется.",
        },
    },
    "NUDGE_HOLDOUT_PERCENT": {
        "uz": {
            "label": "Chetda qoldiriladigan mijozlar",
            "description": "Manzil va buyurtma eslatmalari yuborilmaydigan mijozlar ulushi: \"Ro'yxatdan o'tish "
            "eslatmalari\" sahifasi ularni eslatma olganlar bilan solishtiradi. 0 — hech kim chetda qolmaydi.",
            "warning": "Har bir mijoz uchun qaror bir marta, birinchi manzil yoki buyurtma eslatmasida qabul "
            "qilinadi: o'zgarish faqat hali qaror qilinmagan mijozlarga ta'sir qiladi.",
        },
        "ru": {
            "label": "Контрольная группа",
            "description": "Доля клиентов, которые не получают напоминаний об адресе и заказе, чтобы страница "
            "«Напоминания о регистрации» могла сравнить их с получившими. 0 — без контрольной группы.",
            "warning": "Для каждого клиента решение принимается один раз, при первом напоминании об адресе или "
            "заказе: изменение касается только клиентов, по которым решения ещё нет.",
        },
    },
    "NUDGE_HOLDOUT_UNTIL": {
        "uz": {
            "label": "Chetda qoldirish muddati",
            "description": "Mijozlar chetda qoldiriladigan oxirgi kun, YYYY-MM-DD ko'rinishida (Toshkent sanasi); "
            "undan keyin hamma eslatma oladi. Muddatsiz bo'lsa bo'sh qoldiring.",
        },
        "ru": {
            "label": "Контрольная группа до",
            "description": "Последний день, когда клиенты попадают в контрольную группу, в виде ГГГГ-ММ-ДД (дата "
            "по Ташкенту); после него напоминания получают все. Оставьте пустым, чтобы срока не было.",
        },
    },
    "REMINDER_LATER_FLOOR_HOURS": {
        "uz": {
            "label": "\"Keyinroq\" kamida kutadi",
            "description": "Mijoz manzil yoki buyurtma eslatmasida yoxud botdagi ro'yxatdan o'tish eslatmasida "
            "\"Keyinroq\" tugmasini bossa, keyingi eslatma kamida shuncha vaqt kutadi.",
        },
        "ru": {
            "label": "«Позже» откладывает минимум на",
            "description": "Если клиент нажал «Позже» в напоминании об адресе или заказе либо в напоминании о "
            "регистрации в боте, следующее напоминание придёт не раньше чем через это время.",
        },
    },
    "REGISTRATION_REMINDER_MODE": {
        "uz": {
            "label": "Botda ro'yxatdan o'tish eslatmalari",
            "description": "Botda ro'yxatdan o'tishni yarmida to'xtatgan mijozga quyidagi soatlarda eslatma "
            "yuboriladi. O'chiq — eslatma yuborilmaydi; tugallanmagan ro'yxatdan o'tish baribir shakl yopilish "
            "vaqtida jimgina yopiladi.",
        },
        "ru": {
            "label": "Напоминания о регистрации в боте",
            "description": "Клиенту, остановившемуся на середине регистрации в боте, приходят напоминания в часы "
            "ниже. «Выкл.» — напоминаний нет; незавершённая регистрация всё равно тихо закрывается в срок закрытия "
            "формы.",
        },
    },
    "ADDRESS_REMINDER_OFFSETS_HOURS": {
        "uz": {
            "label": "Eslatma vaqtlari",
            "description": "Botdagi manzil shakli va ro'yxatdan o'tishda mijozning oxirgi javobidan necha soat "
            "o'tib har bir eslatma yuboriladi, masalan 3, 24, 48. Har eslatma uchun bitta son, o'sib borsin, "
            "ko'pi bilan 5 ta; bo'sh bo'lsa eslatma yuborilmaydi.",
        },
        "ru": {
            "label": "Время напоминаний",
            "description": "Через сколько часов после последнего ответа клиента приходит каждое напоминание в "
            "форме адреса и регистрации в боте, например 3, 24, 48. Одно число на напоминание, по возрастанию, "
            "не больше 5; пусто — напоминаний нет.",
        },
    },
    "ADDRESS_FORM_CLOSE_HOURS": {
        "uz": {
            "label": "Tugallanmagan shaklni yopish",
            "description": "Mijozning oxirgi javobidan necha soat o'tib, barcha eslatmalar yuborilgach, "
            "tugallanmagan manzil shakli yoki ro'yxatdan o'tish jimgina yopiladi. Oxirgi eslatma vaqtidan keyin "
            "bo'lishi kerak.",
        },
        "ru": {
            "label": "Закрывать незавершённую форму через",
            "description": "Через сколько часов после последнего ответа клиента незавершённая форма адреса или "
            "регистрация тихо закрывается, когда все напоминания уже отправлены. Должно быть позже времени "
            "последнего напоминания.",
        },
    },
    "ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS": {
        "uz": {
            "label": "Oxirgi eslatmaga javob berish vaqti",
            "description": "Shakl oxirgi eslatma yuborilganidan keyin bundan oldin yopilmaydi, shunda mijoz unga "
            "javob berishga ulguradi.",
        },
        "ru": {
            "label": "Время на ответ на последнее напоминание",
            "description": "Форма не закрывается раньше этого срока после отправки последнего напоминания, чтобы "
            "клиент успел на него ответить.",
        },
    },
    "ADDRESS_REMINDER_MIN_GAP_HOURS": {
        "uz": {
            "label": "Eslatmalar orasidagi eng kam vaqt",
            "description": "Ikki eslatma hech qachon bundan yaqinroq yuborilmaydi, hatto biri tunda ushlab "
            "turilgan bo'lsa ham. Eslatma vaqtlari orasidagi eng kichik oraliqdan oshmasligi kerak.",
        },
        "ru": {
            "label": "Минимальный интервал между напоминаниями",
            "description": "Два напоминания никогда не приходят чаще, даже если одно было отложено на ночь. Не "
            "больше наименьшего промежутка между временами напоминаний.",
        },
    },
    "ADDRESS_REMINDER_WINDOW_START": {
        "uz": {
            "label": "Eslatmalarni yuborish boshlanishi",
            "description": "Botning ro'yxatdan o'tish va manzil eslatmalari faqat shu vaqtdan boshlab yuboriladi "
            "(Toshkent vaqti).",
        },
        "ru": {
            "label": "Отправлять напоминания с",
            "description": "Напоминания бота о регистрации и адресе отправляются только начиная с этого времени "
            "(по Ташкенту).",
        },
    },
    "ADDRESS_REMINDER_WINDOW_END": {
        "uz": {
            "label": "Eslatmalarni yuborish tugashi",
            "description": "...va faqat shu vaqtgacha (Toshkent vaqti); shu vaqtda va undan keyin eslatma "
            "yuborilmaydi.",
        },
        "ru": {
            "label": "Отправлять напоминания до",
            "description": "...и только до этого времени (по Ташкенту); в это время и позже напоминания не "
            "отправляются.",
        },
    },
    "ADDRESS_REMINDER_NIGHT_SEND": {
        "uz": {
            "label": "Tungi eslatmalar yuboriladigan vaqt",
            "description": "Shu soatlardan tashqarida vaqti kelgan eslatma o'rniga shu vaqtda yuboriladi (kechqurun "
            "vaqti kelgani — ertasi kuni ertalab). Yuborish soatlari ichida bo'lishi kerak.",
        },
        "ru": {
            "label": "Ночные напоминания отправлять в",
            "description": "Напоминание, срок которого пришёлся на время вне этих часов, отправляется в это время "
            "(если поздно вечером — на следующее утро). Должно попадать в часы отправки.",
        },
    },
    "CUSTOMER_SEGMENT_HIGH_VALUE_UZS": {
        "uz": {
            "label": "Yuqori qiymatli mijoz chegarasi",
            "description": "Hisobot davri ichidagi buyurtmalari jami kamida shu summaga yetgan mijoz kunlik va "
            "haftalik biznes hisobotlarida yuqori qiymatli hisoblanadi.",
        },
        "ru": {
            "label": "Ценный клиент — от",
            "description": "Клиент, чьи заказы за период отчёта в сумме составили не меньше этой суммы, считается "
            "ценным в ежедневных и еженедельных бизнес-отчётах.",
        },
    },
    "CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS": {
        "uz": {
            "label": "O'rta qiymatli mijoz chegarasi",
            "description": "Hisobot davri ichidagi buyurtmalari jami kamida shu summaga yetgan, lekin yuqori "
            "qiymat chegarasidan kam bo'lgan mijoz o'rta qiymatli hisoblanadi; undan kami — past qiymatli. Yuqori "
            "qiymat chegarasidan kichik bo'lishi kerak.",
        },
        "ru": {
            "label": "Клиент среднего уровня — от",
            "description": "Клиент, чьи заказы за период отчёта в сумме составили не меньше этой суммы, но меньше "
            "порога ценного клиента, относится к среднему уровню; ниже — к низкому. Должно быть меньше порога "
            "ценного клиента.",
        },
    },
    "LOYALTY_TIER_QUALIFYING_WINDOW_DAYS": {
        "uz": {
            "label": "Daraja davri",
            "description": "Shuncha kun ichida yig'ilgan AquaCoin'lar mijozning sodiqlik darajasiga hisoblanadi, "
            "erishilgan daraja esa shuncha muddat saqlanadi. Bu davr saytdagi sodiqlik qo'llanmasida, mijozning "
            "sodiqlik sahifasida va mijozlar botidagi sodiqlik ekranida ko'rsatiladi.",
            "warning": "O'zgarish har bir mijozning navbatdagi daraja tekshiruvida kuchga kiradi: qisqaroq davr "
            "daraja qulfi tugagach mijozlarni pastroq darajaga tushirishi mumkin.",
        },
        "ru": {
            "label": "Период уровня",
            "description": "AquaCoin, начисленные за это число дней, учитываются для уровня лояльности клиента, а "
            "достигнутый уровень сохраняется на этот же срок. Этот период показывают руководство по программе "
            "лояльности на сайте, страница лояльности клиента и экран лояльности в клиентском боте.",
            "warning": "Изменение вступает в силу при следующей проверке уровня каждого клиента: более короткий "
            "период может понизить клиентов после окончания закрепления уровня.",
        },
    },
    "LOYALTY_REFEREE_BONUS_PERCENT": {
        "uz": {
            "label": "Yangi mijozning taklif bonusidagi ulushi",
            "description": "Taklif havolasi orqali qo'shilgan mijoz \"Sodiqlik dasturlari\" sahifasida belgilangan "
            "taklif bonusining shuncha foizini oladi (pastga yaxlitlanadi); taklif qilgan mijoz esa bonusni "
            "to'liq oladi. Natija sodiqlik qo'llanmasida ko'rsatiladi.",
        },
        "ru": {
            "label": "Доля нового клиента в бонусе за приглашение",
            "description": "Клиент, пришедший по реферальной ссылке, получает эту долю бонуса за приглашение, "
            "заданного на странице «Программы лояльности», с округлением вниз; пригласивший получает бонус "
            "полностью. Результат показан в руководстве по программе лояльности.",
        },
    },
    "NUDGE_TOUCH_OFFSETS_HOURS": {
        "uz": {
            "label": "Manzil va buyurtma eslatmalari vaqti",
            "description": "Mijoz to'xtaganidan keyin birinchi va ikkinchi manzil yoki buyurtma eslatmasi necha "
            "soatdan so'ng yuborilishi, masalan 24, 72. Bitta yoki ikkita o'suvchi son; bitta son bitta eslatma "
            "yuboradi. 09:00-18:00 dan tashqariga tushgan vaqt keyingi 09:00 ga ko'chiriladi.",
            "warning": "Hali yuborilmagan eslatmalarga ta'sir qiladi: mijozning navbatdagi eslatmasi oldingisi "
            "yuborilganda belgilanadi.",
        },
        "ru": {
            "label": "Время напоминаний об адресе и заказе",
            "description": "Через сколько часов после того, как клиент остановился, приходит первое и второе "
            "напоминание об адресе или заказе, например 24, 72. Одно или два возрастающих числа; одно число — одно "
            "напоминание. Время вне 09:00-18:00 переносится на ближайшие 09:00.",
            "warning": "Действует на ещё не отправленные напоминания: следующее напоминание клиента назначается, "
            "когда уходит предыдущее.",
        },
    },
    "NUDGE_REGISTRATION_CLOSED_IDLE_HOURS": {
        "uz": {
            "label": "Yopilgan ro'yxatdan o'tish eslatmasi qachon",
            "description": "Ro'yxatdan o'tishi tugallanmagan mijoz yopilgan ro'yxatdan o'tish eslatmasini olishidan "
            "oldin botda shuncha soat jim turishi kerak.",
        },
        "ru": {
            "label": "Напоминание о закрытой регистрации через",
            "description": "Сколько часов клиент с незавершённой регистрацией должен молчать в боте, прежде чем ему "
            "уйдёт напоминание о закрытой регистрации.",
        },
    },
    "NUDGE_SPACING_HOURS": {
        "uz": {
            "label": "Bir mijozga eslatmalar orasidagi eng kam vaqt",
            "description": "Ro'yxatdan o'tish, manzil yoki buyurtma eslatmasi mijozga boshqa shunday eslatmadan keyin "
            "bundan tezroq yuborilmaydi; o'rniga kutadi.",
        },
        "ru": {
            "label": "Минимальный интервал между напоминаниями одному клиенту",
            "description": "Напоминание о регистрации, адресе или заказе никогда не уходит клиенту раньше этого срока "
            "после любого другого такого напоминания; вместо этого оно ждёт.",
        },
    },
    "NUDGE_ACTIVE_NOW_MINUTES": {
        "uz": {
            "label": "Mijoz botda bo'lsa kutish",
            "description": "Shuncha daqiqa ichida botdan foydalangan mijoz hozir botda: uning eslatmasi u shuncha vaqt "
            "jim turguncha kutadi. 0 — hech qachon kutmaydi.",
        },
        "ru": {
            "label": "Ждать, пока клиент в боте",
            "description": "Клиент, пользовавшийся ботом за это число минут, сейчас в боте: его напоминание ждёт, пока "
            "он не помолчит столько же. 0 — никогда не ждать.",
        },
    },
    "NUDGE_REASON_RETENTION_DAYS": {
        "uz": {
            "label": "\"Sizni nima to'xtatdi?\" javoblarini saqlash muddati",
            "description": "Mijozlarning \"Sizni nima to'xtatdi?\" savoliga bergan javoblari bundan eskirgach, "
            "kundalik tozalashda o'chiriladi. Eslatmalarning qolgan tarixi saqlanadi.",
            "warning": "Qisqaroq muddat eski javoblarni navbatdagi kundalik tozalashda o'chiradi; ularni tiklab "
            "bo'lmaydi.",
        },
        "ru": {
            "label": "Хранить ответы «Что вас остановило?»",
            "description": "Ответы клиентов на вопрос «Что вас остановило?» удаляются ежедневной очисткой, когда "
            "становятся старше этого срока. Остальная история напоминаний сохраняется.",
            "warning": "Более короткий срок удалит старые ответы при ближайшей ежедневной очистке; восстановить их "
            "нельзя.",
        },
    },
    "ADDRESS_REMINDER_MODE": {
        "uz": {
            "label": "Botdagi manzil formasi eslatmalari",
            "description": "Botda manzil qo'shishni yarmida to'xtatgan mijozga quyidagi soatlarda eslatish. O'chiq — "
            "eslatma yuborilmaydi; tugallanmagan forma baribir forma yopilish vaqtida jimgina yopiladi.",
        },
        "ru": {
            "label": "Напоминания о форме адреса в боте",
            "description": "Напоминать клиенту, который остановился на полпути при добавлении адреса в боте, в часы "
            "ниже. «Выкл.» — напоминания не отправляются; незавершённая форма всё равно тихо закрывается во время "
            "закрытия формы.",
        },
    },
    "CADENCE_SAMPLE_GAPS": {
        "uz": {
            "label": "Odatiy ritmni belgilovchi so'nggi oraliqlar",
            "description": "Mijozning yetkazishlar orasidagi odatiy oralig'i uning eng yangi yetkazish kunlari "
            "orasidagi shuncha oraliqning o'rta qiymati (mediana). Savdo nuqtasining odatiy ritmi uchun ham "
            "ishlatiladi.",
        },
        "ru": {
            "label": "Последние интервалы для обычного ритма",
            "description": "Обычный интервал клиента между доставками — среднее значение (медиана) этого числа "
            "интервалов между его последними днями доставки. Также используется для обычного ритма торговой точки.",
        },
    },
    "CADENCE_MIN_GAP_DAYS": {
        "uz": {
            "label": "Eng qisqa odatiy ritm",
            "description": "Yetkazishlar orasidagi odatiy oraliq hech qachon bundan qisqa olinmaydi, shuning uchun kun "
            "ora buyurtma beradigan mijoz bitta jim dam olish kunidan keyin ketib qolgan hisoblanmaydi. Savdo "
            "nuqtalarining xavf ostiga tushishi uchun ham ishlatiladi.",
        },
        "ru": {
            "label": "Самый короткий обычный ритм",
            "description": "Обычный интервал между доставками никогда не считается короче этого, чтобы клиент, "
            "заказывающий через день, не считался ушедшим после одних тихих выходных. Также используется, когда "
            "торговая точка попадает в зону риска.",
        },
    },
    "LOYALTY_POINTS_EXPIRING_SOON_DAYS": {
        "uz": {
            "label": "\"AquaCoin'lar tez orada kuyadi\" xabari muddati",
            "description": "AquaCoin'lar kuyishidan necha kun oldin mijozga xabar beriladi. Har bir coin'lar "
            "to'plami (bir kunda kuyadiganlari) bitta xabar oladi: u shu muddatga kirganda, haqiqiy qolgan kunlar "
            "soni bilan yuboriladi.",
        },
        "ru": {
            "label": "Окно уведомления «AquaCoin скоро сгорят»",
            "description": "За сколько дней до сгорания AquaCoin клиент получает уведомление. Каждая партия монет "
            "(сгорающих в один день) получает одно уведомление, когда попадает в это окно, с реальным числом "
            "оставшихся дней.",
        },
    },
    "LOYALTY_GUIDE_EXAMPLE_SPEND_UZS": {
        "uz": {
            "label": "Sodiqlik qo'llanmasidagi namuna xarid",
            "description": "Saytdagi sodiqlik qo'llanmasi buyurtma qancha AquaCoin keltirishini ko'rsatuvchi "
            "namunasida ishlatadigan xarid summasi.",
        },
        "ru": {
            "label": "Пример покупки в руководстве по лояльности",
            "description": "Сумма покупки, которую руководство по программе лояльности на сайте использует в примере "
            "расчёта, сколько AquaCoin приносит заказ.",
        },
    },
    "NOTIFICATION_CAMPAIGN_NEW_CUSTOMER_DAYS": {
        "uz": {
            "label": "\"Yangi mijozlar\" auditoriyasi",
            "description": "\"Yangi mijozlar\"ga yuborilgan kampaniya navbatga qo'yilishidan oldingi shuncha kun "
            "ichida ro'yxatdan o'tgan mijozlarga yetadi.",
        },
        "ru": {
            "label": "Аудитория «Новые клиенты»",
            "description": "Рассылка для аудитории «Новые клиенты» доходит до клиентов, зарегистрировавшихся за это "
            "число дней до постановки рассылки в очередь.",
        },
    },
    "NOTIFICATION_BULK_BATCH_SIZE": {
        "uz": {
            "label": "Ommaviy yuborish to'plami hajmi",
            "description": "Ommaviy bildirishnoma shuncha mijozdan iborat to'plamlarda yuboriladi, email va Telegram "
            "xizmatlari to'lib ketmasligi uchun to'plamlar orasida pauza qilinadi.",
        },
        "ru": {
            "label": "Размер пачки массовой отправки",
            "description": "Массовая отправка уведомлений идёт пачками по столько клиентов, с паузой между пачками, "
            "чтобы не перегружать сервисы email и Telegram.",
        },
    },
    "NOTIFICATION_BULK_BATCH_PAUSE_SECONDS": {
        "uz": {
            "label": "Ommaviy yuborish to'plamlari orasidagi pauza",
            "description": "Ommaviy bildirishnoma yuborishda ikki to'plam orasida necha soniya kutiladi. 0 — pauzasiz "
            "yuboriladi.",
        },
        "ru": {
            "label": "Пауза между пачками массовой отправки",
            "description": "Сколько секунд массовая отправка уведомлений ждёт между двумя пачками. 0 — без пауз.",
        },
    },
}
