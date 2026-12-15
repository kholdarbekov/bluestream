"""uz/ru copy of the Settings group `delivery` (English: the registry). See __init__.py for the shape."""

GROUP = {
    "uz": {
        "label": "Yetkazib berish",
        "description": "Marshrut tizimi va taqsimlash, yetkazib berish vaqti taxminlari, haydovchi joylashuvi, "
        "ombor, xaritalar va manzil tekshiruvlari.",
    },
    "ru": {
        "label": "Доставка",
        "description": "Построение маршрутов и диспетчеризация, оценка времени доставки, местоположение водителя, "
        "склад, карты и проверки адресов.",
    },
}

LINKS = {
    "dispatch": {"uz": "Taqsimlash", "ru": "Диспетчерская"},
    "time_slots": {"uz": "Yetkazib berish vaqt oraliqlari", "ru": "Интервалы доставки"},
}

SECTIONS = {
    "dispatch": {"uz": "Taqsimlash", "ru": "Диспетчеризация"},
    "route_planning": {"uz": "Marshrut rejasi", "ru": "Планирование маршрута"},
    "driver_location": {"uz": "Haydovchi joylashuvi", "ru": "Местоположение водителя"},
    "warehouse": {"uz": "Ombor", "ru": "Склад"},
    "maps_and_road_engine": {"uz": "Xaritalar va yo'l tizimi", "ru": "Карты и дорожный движок"},
    "cached_road_times_and_map_lines": {
        "uz": "Saqlanadigan yo'l vaqtlari va xarita chiziqlari",
        "ru": "Сохранённое время в пути и линии на карте",
    },
    "delivery_zone_and_map": {"uz": "Yetkazib berish hududi va xarita", "ru": "Зона доставки и карта"},
    "addresses_and_places": {"uz": "Manzillar va joylar", "ru": "Адреса и места"},
    "on_the_way_estimate": {"uz": "\"Yo'lda\" vaqt taxmini", "ru": "Оценка «в пути»"},
    "delivery_time_plan": {"uz": "Yetkazib berish vaqti rejasi", "ru": "План времени доставки"},
    "driver_day_and_load": {"uz": "Haydovchi ish kuni va yuki", "ru": "Рабочий день и загрузка водителя"},
    "delivery_windows": {"uz": "Yetkazib berish vaqt oralig'i", "ru": "Окно доставки"},
    "eta_change_messages": {"uz": "Vaqt o'zgarishi haqida xabarlar", "ru": "Сообщения об изменении времени"},
    "eta_weekly_fit": {"uz": "Haftalik model yangilanishi", "ru": "Еженедельная подстройка модели"},
    "eta_accuracy_report": {
        "uz": "Yetkazib berish vaqti aniqligi sahifasi",
        "ru": "Страница точности времени доставки",
    },
}

SETTINGS = {
    "DELIVERY_PRIORITY_SOON_HOURS": {
        "uz": {
            "label": "Yetkazish ro'yxatida \"yaqinda\"",
            "description": "Admin panelning Yetkazishlar sahifasida hozirdan boshlab shuncha soat ichida "
            "rejalashtirilgan yetkazish o'rta ustuvorlik bilan belgilanadi (shoshilinch buyurtmalar doim yuqori). 0 "
            "faqat vaqti kelganlarini belgilaydi.",
        },
        "ru": {
            "label": "«Скоро» в списке доставок",
            "description": "На странице «Доставки» в панели администратора доставка, запланированная в пределах "
            "стольких часов от текущего момента, получает средний приоритет (срочные заказы всегда высокий). 0 "
            "отмечает только доставки, время которых уже наступило.",
        },
    },
    "DELIVERY_DELAY_ALERT_HOURS": {
        "uz": {
            "label": "Kechikkan yetkazish haqida ogohlantirish",
            "description": "Taxminiy yetkazish vaqtidan shuncha soat o'tib ham tayinlangan, olib ketilgan yoki yo'lda "
            "bo'lgan yetkazish haqida adminlar va menejerlar ogohlantiriladi. Tekshiruv Tizim guruhida "
            "belgilangan o'z jadvali bo'yicha ishlaydi.",
        },
        "ru": {
            "label": "Оповещение о просроченной доставке через",
            "description": "Администраторы и менеджеры получают оповещение о доставке, которая всё ещё назначена, "
            "забрана или в пути через столько часов после расчётного времени доставки. Проверка идёт по своему "
            "расписанию, заданному в группе «Система».",
        },
    },
    "DEFAULT_DISPATCH_OPEN_TIME": {
        "uz": {
            "label": "Rejalashtirilgan buyurtmalar haydovchilarga ochiladigan vaqt",
            "description": "Keyingi kunga belgilangan buyurtma o'sha kuni faol haydovchilar ish vaqtining eng erta "
            "boshlanishida haydovchilar navbatiga tushadi. Faqat hech bir faol haydovchining ish vaqti belgilanmagan "
            "bo'lsa, u shu vaqtda (Toshkent vaqti) ochiladi, shunda belgilangan buyurtma hech qachon cheksiz kutib "
            "qolmaydi.",
        },
        "ru": {
            "label": "Запланированные заказы открываются водителям в",
            "description": "Заказ на более поздний день попадает в общий список водителей в этот день во время самого "
            "раннего начала рабочих часов активных водителей. Только если ни у одного активного водителя рабочие часы "
            "не заданы, он открывается в это время (по Ташкенту), чтобы запланированный заказ не ждал бесконечно.",
        },
    },
    "AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS": {
        "uz": {
            "label": "Birinchi avtomatik tayinlash",
            "description": "Haydovchilar navbatiga tushgan yetkazish (yangi buyurtma, o'z kuni kelgan oldindan "
            "buyurtma, sanasi o'zgartirilgan buyurtma) haydovchi uni botda olishi uchun shuncha soniya kutadi, "
            "keyin avtomatik tayinlash unga birinchi marta haydovchi tanlaydi. Quyidagi navbat tekshiruvining "
            "kutish vaqtidan qisqa bo'lishi kerak.",
        },
        "ru": {
            "label": "Первое автоназначение через",
            "description": "Доставка, попавшая в общий список водителей (новый заказ, заранее оформленный заказ в "
            "свой день, перенесённый заказ), ждёт столько секунд, чтобы водитель взял её в боте, прежде чем "
            "автоназначение впервые выберет для неё водителя. Должно быть короче ожидания проверки общего списка "
            "ниже.",
        },
    },
    "AUTO_ASSIGN_NO_DRIVER_RETRY_MINUTES": {
        "uz": {
            "label": "Avtomatik tayinlashni qayta urinish",
            "description": "Avtomatik tayinlash yangi yetkazish uchun ish vaqtidagi haydovchi topmasa, shuncha "
            "daqiqadan keyin, ko'pi bilan 3 marta, qayta urinadi. Shundan keyin uni quyidagi navbat tekshiruvi yana taklif "
            "qiladi. Ish vaqtidagi hech bir haydovchi olib keta olmaydigan yetkazish bunday qayta urinilmaydi: "
            "haydovchida suv ko'payganda u yana taklif qilinadi.",
        },
        "ru": {
            "label": "Повторить автоназначение через",
            "description": "Если автоназначение не нашло водителя на смене для новой доставки, оно повторяет попытку "
            "через столько минут, не больше 3 раз. После этого её снова предлагает проверка общего списка ниже. "
            "Доставка, которую не может взять ни один водитель на смене, так не повторяется: она снова предлагается, "
            "когда у водителя прибавляется вода.",
        },
    },
    "STALE_POOL_REENQUEUE_MINUTES": {
        "uz": {
            "label": "Navbatda kutayotgan yetkazishni qayta taklif qilish",
            "description": "Haydovchisiz navbatda shuncha daqiqadan ko'proq kutgan yetkazish davriy navbat tekshiruvi "
            "tomonidan yana avtomatik tayinlashga beriladi. Tekshiruvning o'z jadvali Tizim guruhida.",
        },
        "ru": {
            "label": "Снова предложить ждущую доставку через",
            "description": "Доставка, которая ждёт в общем списке без водителя дольше стольких минут, снова передаётся "
            "автоназначению периодической проверкой списка. Расписание самой проверки — в группе «Система».",
        },
    },
    "ROUTE_RESEQUENCE_MIN_GAIN_MINUTES": {
        "uz": {
            "label": "E'lon qilingan marshrut tartibi faqat shuncha tejalsa o'zgaradi",
            "description": "Qayta rejalashtirish haydovchida bor manzillar tartibini faqat yangi tartib kamida shuncha "
            "daqiqa yo'l vaqtini va quyidagi ulushni tejasa o'zgartiradi. Aks holda tartib qoladi, yangi manzil esa eng "
            "arzon joyiga qo'shiladi. Haydovchi yoki dispetcher so'ragan qayta rejalashtirish doim qo'llanadi.",
        },
        "ru": {
            "label": "Менять порядок маршрута, только если экономия от",
            "description": "Перепланирование меняет порядок точек, который уже есть у водителя, только если новый "
            "порядок экономит не меньше стольких минут в пути, а также долю ниже. Иначе порядок остаётся, а новая "
            "точка встаёт на самое выгодное место. Перепланирование по запросу водителя или диспетчера применяется "
            "всегда.",
        },
    },
    "ROUTE_RESEQUENCE_MIN_GAIN_RATIO": {
        "uz": {
            "label": "Yangi tartib qo'shimcha tejashi kerak bo'lgan yo'l ulushi",
            "description": "Xuddi shu qoida, saqlanadigan tartibning yo'l vaqtiga nisbatan ulush sifatida (0.08 = 8%). "
            "Ikkalasi ham bajarilishi kerak.",
        },
        "ru": {
            "label": "Доля времени в пути, которую новый порядок тоже должен сэкономить",
            "description": "То же правило в виде доли времени в пути сохраняемого порядка (0.08 = 8%). Должны "
            "выполняться оба условия.",
        },
    },
    "ROUTE_OPTIMIZE_DEBOUNCE_SECONDS": {
        "uz": {
            "label": "Joylashuv yuborilganda qayta rejalashtirish oralig'i",
            "description": "Haydovchi joylashuvini yuborganda marshrut shuncha soniyada ko'pi bilan bir marta qayta "
            "rejalashtiriladi. 0 har bir yuborishda qayta rejalashtiradi (haydovchi yetarlicha uzoqlashgan bo'lsa, "
            "quyida).",
        },
        "ru": {
            "label": "Перепланировать по геопозиции не чаще раза в",
            "description": "Когда водитель отправляет геопозицию, маршрут перепланируется не чаще одного раза за "
            "столько секунд. 0 — при каждой отправке (если водитель отъехал достаточно далеко, см. ниже).",
        },
    },
    "ROUTE_OPTIMIZE_MIN_MOVE_METERS": {
        "uz": {
            "label": "Haydovchi kamida shuncha siljigan bo'lsin",
            "description": "Yuborilgan joylashuv marshrutni faqat haydovchi marshrut oxirgi marta rejalashtirilgan "
            "joydan kamida shuncha uzoqda bo'lsa qayta rejalashtiradi. Taqsimlash xaritasidagi yo'l chizig'i ham "
            "haydovchiga shu o'lchamdagi qadamlar bilan ergashadi.",
        },
        "ru": {
            "label": "Водитель должен отъехать на",
            "description": "Геопозиция перепланирует маршрут, только если водитель находится не ближе этого "
            "расстояния от точки, от которой маршрут строился в последний раз. Линия дороги на карте диспетчерской "
            "тоже следует за водителем шагами такого размера.",
        },
    },
    "ROUTE_DIVERSION_MIN_GAIN_MINUTES": {
        "uz": {
            "label": "\"Avval shu yerga\" taklifi uchun tejash",
            "description": "Navbatdagi yangi buyurtma haydovchiga \"joriy manzildan oldin avval shu yerga boring\" "
            "deb faqat bu kamida shuncha daqiqa yo'l vaqtini tejasa taklif qilinadi.",
        },
        "ru": {
            "label": "Предлагать «сначала сюда», если экономия от",
            "description": "Новый заказ из очереди предлагается водителю как «сначала сюда, до текущей точки», только "
            "если это экономит не меньше стольких минут в пути.",
        },
    },
    "ROUTE_SERVICE_TIME_MINUTES": {
        "uz": {
            "label": "Marshrut jamida har bir manzilga daqiqalar",
            "description": "Haydovchilarga va taqsimlash panelida ko'rsatiladigan marshrutning umumiy vaqtiga har bir "
            "manzil uchun qo'shiladigan daqiqalar (mashinani qo'yish, topshirish). Manzillar tartibini o'zgartirmaydi.",
        },
        "ru": {
            "label": "Минут на точку в итоге маршрута",
            "description": "Минуты на каждую точку (парковка, передача заказа), которые прибавляются к общему времени "
            "маршрута, видимому водителям и в диспетчерской. На порядок точек не влияет.",
        },
    },
    "COMMITTED_STOP_MAX_AGE_HOURS": {
        "uz": {
            "label": "Boshlangan manzil marshrut boshida turadi",
            "description": "Haydovchi yo'lga chiqqan manzil (\"Yo'lda\" yoki \"Yetib keldim\") o'sha bosishdan "
            "keyin shuncha soat marshrutida birinchi bo'lib turadi. Undan eski bo'lsa, u hali ham yetkaziladi va "
            "marshrutga kiradi, lekin birinchi o'rinda qotirilmaydi, shunda tugallanmagan yetkazish marshrutni abadiy "
            "ushlab turmaydi. Yetkazish vaqti rejasi ham shu qoidadan foydalanadi.",
        },
        "ru": {
            "label": "Начатая точка возглавляет маршрут",
            "description": "Точка, к которой водитель выехал («В пути» или «На месте»), остаётся первой в его "
            "маршруте столько часов после этой отметки. Позже она по-прежнему доставляется и входит в маршрут, но "
            "уже не закреплена первой, чтобы незавершённая доставка не держала маршрут вечно. План времени доставки "
            "использует то же правило.",
        },
    },
    "DRIVER_LOCATION_FRESH_SECONDS": {
        "uz": {
            "label": "Yuborilgan joylashuv dolzarb bo'lib qoladi",
            "description": "Haydovchining shuncha soniyadan eski oxirgi joylashuvi eskirgan hisoblanadi: marshrut "
            "uning oxirgi eshigidan yoki ombordan boshlanadi, optimallashtirishdan oldin yangisini yuborish so'raladi, "
            "taqsimlash xaritasida eski deb belgilanadi, yetkazish vaqti rejasi va \"yo'lda\" taxmini undan "
            "foydalanmaydi.",
        },
        "ru": {
            "label": "Отправленная геопозиция актуальна",
            "description": "Последняя геопозиция водителя старше стольких секунд считается устаревшей: маршрут "
            "строится от его последней двери или склада, перед оптимизацией у него просят новую, на карте "
            "диспетчерской она отмечена как старая, а план времени доставки и оценка «в пути» её не используют.",
        },
    },
    "DRIVER_LOCATION_NUDGE_SECONDS": {
        "uz": {
            "label": "Yangi joylashuvni so'rash",
            "description": "Ish vaqtidagi, bajarilayotgan manzili yo'q va oxirgi joylashuvi shuncha soniyadan eski "
            "haydovchidan xodimlar botida keyingi bosishida uni yuborish so'raladi. Ketma-ket e'tiborsiz qoldirilgan "
            "har bir eslatma keyingisigacha kutishni ikki baravar oshiradi, quyidagi chegaragacha.",
        },
        "ru": {
            "label": "Просить новую геопозицию через",
            "description": "Водителя на смене без начатой точки, чья последняя геопозиция старше стольких секунд, бот "
            "сотрудников при следующем нажатии просит её отправить. Каждое проигнорированное подряд напоминание "
            "удваивает ожидание до следующего, в пределах ограничения ниже.",
        },
    },
    "DRIVER_LOCATION_MAX_ACCURACY_METERS": {
        "uz": {
            "label": "Qabul qilinadigan eng qo'pol joylashuv",
            "description": "Telefon ko'rsatgan aniqligi shuncha metrdan yomon bo'lgan joylashuv rad etiladi va "
            "avvalgisi saqlanadi: shunchalik noaniq nuqta atrofida tuzilgan marshrut eskiroq, lekin aniq joylashuvdan "
            "tuzilganidan yomonroq. Aniqligi ko'rsatilmagan joylashuv qabul qilinadi.",
        },
        "ru": {
            "label": "Самая грубая принимаемая геопозиция",
            "description": "Геопозиция, у которой точность по данным телефона хуже стольких метров, отклоняется, и "
            "остаётся прежняя: маршрут вокруг настолько неточной точки хуже, чем от более старой, но точной. "
            "Геопозиция без указанной точности принимается.",
        },
    },
    "DRIVER_LOCATION_NUDGE_MAX_DOUBLINGS": {
        "uz": {
            "label": "Joylashuv eslatmalari orasidagi eng uzoq kutish",
            "description": "Haydovchi ketma-ket e'tiborsiz qoldirgan har bir joylashuv eslatmasi keyingisigacha "
            "kutishni ikki baravar oshiradi, ko'pi bilan shuncha marta: 2 — yuqoridagi eslatma oralig'ining 1, 2, "
            "keyin 4 baravari (20 daqiqa uchun 20, 40, 80 daqiqa). 0 kutishni oraliqda qoldiradi. Joylashuv "
            "yuborilsa, u qaytadan boshlanadi.",
        },
        "ru": {
            "label": "Самое долгое ожидание между напоминаниями о геопозиции",
            "description": "Каждое напоминание о геопозиции, проигнорированное водителем подряд, удваивает ожидание до "
            "следующего, но не больше стольких раз: 2 — это 1, 2, затем 4 интервала напоминания выше (20, 40, 80 "
            "минут для 20). 0 оставляет ожидание равным интервалу. Отправка геопозиции сбрасывает счёт.",
        },
    },
    "AUTO_ARRIVAL_RADIUS_METERS": {
        "uz": {
            "label": "Manzilga yetib keldi deb belgilash masofasi",
            "description": "Haydovchi yuborgan joylashuv uning yo'ldagi manzillaridan biriga shunchalik yaqin bo'lsa, "
            "u manzil \"Yetib keldi\" bosilgandek belgilanadi: mijoz odatdagi yetib kelish xabarini oladi. Faqat eng "
            "yaqin manzil.",
        },
        "ru": {
            "label": "Отмечать прибытие в пределах",
            "description": "Если отправленная водителем геопозиция так близко к одной из его точек в пути, точка "
            "отмечается «Прибыл», как будто он нажал «Прибыл»: клиент получает обычное сообщение о прибытии. Только "
            "ближайшая точка.",
        },
    },
    "AUTO_ARRIVAL_MAX_ACCURACY_METERS": {
        "uz": {
            "label": "Avtomatik yetib kelish uchun aniqlik",
            "description": "Telefon ko'rsatgan aniqligi shuncha metrdan yomon yoki umuman ko'rsatilmagan joylashuv "
            "hech qachon manzilni yetib keldi deb belgilamaydi.",
        },
        "ru": {
            "label": "Автоприбытие только при точности не хуже",
            "description": "Геопозиция, чья точность по данным телефона хуже стольких метров или не указана вовсе, "
            "никогда не отмечает прибытие на точку.",
        },
    },
    "WAREHOUSE_LATITUDE": {
        "uz": {
            "label": "Ombor kengligi",
            "description": "Ombor qayerda: haydovchi haqida yangiroq ma'lumot bo'lmaganda marshrut boshlanishi, "
            "haydovchi idish yuklaganda yoki qaytarganda belgilanadigan joylashuv va yetkazish vaqti rejasi har bir "
            "mashinani boshlaydigan joy. Hech qachon yetkazish manzili emas va yetkazish masofasi o'lchanadigan nuqta "
            "ham emas.",
            "warning": "Ombordan boshlanadigan har bir marshrut va har bir rejalashtirilgan yetkazish vaqti siljiydi. "
            "Oxirgi marta eski omborda belgilangan haydovchi idish yuklaguncha yoki qaytarguncha mijoz eshigida deb "
            "hisoblanadi.",
        },
        "ru": {
            "label": "Широта склада",
            "description": "Где находится склад: начало маршрута, когда о водителе нет более свежих данных, "
            "геопозиция, которая ставится при загрузке или возврате бутылей, и точка, откуда план времени доставки "
            "начинает каждую машину. Никогда не точка доставки и не точка, от которой меряется расстояние доставки.",
            "warning": "Сдвигает каждый маршрут, начинающийся со склада, и каждое плановое время доставки. Водитель, "
            "последний раз отмеченный на старом складе, считается у двери клиента, пока снова не загрузит или не "
            "вернёт бутыли.",
        },
    },
    "WAREHOUSE_LONGITUDE": {
        "uz": {
            "label": "Ombor uzunligi",
            "description": "Omborning uzunligi; kenglikka qarang.",
            "warning": "Ombordan boshlanadigan har bir marshrut va har bir rejalashtirilgan yetkazish vaqti siljiydi.",
        },
        "ru": {
            "label": "Долгота склада",
            "description": "Долгота склада; см. широту.",
            "warning": "Сдвигает каждый маршрут, начинающийся со склада, и каждое плановое время доставки.",
        },
    },
    "MAPS_PROVIDER": {
        "uz": {
            "label": "Manzil qidirish xizmati",
            "description": "Yozilgan manzilni xaritadagi nuqtaga va nuqtani manzilga aylantiradigan (sayt, ikkala bot, "
            "admin sahifalari) hamda yaqin joylarni topadigan xarita xizmati. google = Google Maps, yandex = Yandex "
            "Xaritalar, osm = OpenStreetMap. Marshrutlar uchun yo'l vaqtlari va taqsimlash xaritasidagi yo'l chizig'i "
            "bu yerda nima tanlanganidan qat'i nazar o'zimizning yo'l tizimimizdan olinadi.",
            "warning": "Google va Yandex uchun serverning .env faylida API kaliti bo'lishi kerak (OpenStreetMap'ga "
            "kerak emas). Kalitsiz har bir manzil qidiruvi xato beradi. Google va Yandex qidiruvlari har bir so'rov "
            "uchun pullik bo'lishi mumkin.",
        },
        "ru": {
            "label": "Сервис поиска адресов",
            "description": "Картографический сервис, который превращает введённый адрес в точку на карте, а точку — в "
            "адрес (сайт, оба бота, страницы администратора), и ищет места поблизости. google = Google Maps, yandex = "
            "Яндекс Карты, osm = OpenStreetMap. Время в пути для маршрутов и линия дороги на карте диспетчеризации "
            "всегда берутся из нашего собственного дорожного движка, что бы здесь ни было выбрано.",
            "warning": "Для Google и Яндекса в файле .env сервера нужен API-ключ (OpenStreetMap он не нужен). Без "
            "него любой поиск адреса завершится ошибкой. Запросы к Google и Яндексу могут оплачиваться поштучно.",
        },
    },
    "OSRM_PUBLIC_FALLBACK_ENABLED": {
        "uz": {
            "label": "Bizniki ishlamasa, ommaviy OSRM serverdan foydalanish",
            "description": "Yoqilgan: o'zimizning yo'l tizimimiz javob bermasa, marshrut yo'l vaqtlari va taqsimlash "
            "xaritasidagi yo'l chizig'i ommaviy OSRM demo serveridan olinadi. O'chiq: marshrut vaqtlari to'g'ri chiziq "
            "bo'yicha taxmin qilinadi, xaritada esa to'g'ri uzuq-uzuq chiziqlar chiziladi.",
            "warning": "Ommaviy serverning foydalanish qoidalari uni ishlab chiqarishda ishlatishni taqiqlaydi va u "
            "uzluksiz ishlashni va'da qilmaydi. Uni faqat bizning tizimimiz ishlamay qolganda yoqing va tiklangach "
            "yana o'chiring.",
        },
        "ru": {
            "label": "Публичный сервер OSRM, когда наш недоступен",
            "description": "Вкл.: когда наш дорожный движок не отвечает, время в пути для маршрутов и линия дороги "
            "на карте диспетчеризации берутся с публичного демо-сервера OSRM. Выкл.: время маршрута оценивается по "
            "прямой, а на карте рисуются прямые пунктирные отрезки.",
            "warning": "Правила публичного сервера запрещают использовать его в рабочей системе, и он не обещает "
            "бесперебойной работы. Включайте только на время сбоя нашего движка и выключайте, когда он восстановится.",
        },
    },
    "LEGACY_MATRIX_PROVIDERS_ENABLED": {
        "uz": {
            "label": "Bizniki ishlamasa, yo'l vaqtlarini Yandex'dan so'rash",
            "description": "Yoqilgan: o'zimizning yo'l tizimimiz javob bermasa, marshrut yo'l vaqtlari avval "
            "Yandex'dan so'raladi. Faqat manzil qidirish xizmati yandex bo'lsa va Yandex kaliti o'rnatilgan bo'lsa.",
            "warning": "Bizning Yandex kalitimizda hozir yo'l vaqtlari tarifi yo'q: har bir so'rov xato beradi va har "
            "bir marshrut optimallashtirishga taxminan 1,5 soniya qo'shadi.",
        },
        "ru": {
            "label": "Запрашивать время в пути у Яндекса, когда наш недоступен",
            "description": "Вкл.: когда наш дорожный движок не отвечает, время в пути для маршрутов сначала "
            "запрашивается у Яндекса. Только если сервис поиска адресов — yandex и задан ключ Яндекса.",
            "warning": "У нашего ключа Яндекса сейчас нет тарифа на время в пути: каждый запрос завершается ошибкой "
            "и добавляет около 1,5 секунды к каждой оптимизации маршрута.",
        },
    },
    "AVG_CITY_SPEED_KMH": {
        "uz": {
            "label": "To'g'ri chiziqli taxmin uchun tezlik",
            "description": "Biror qatnov uchun hech bir yo'l tizimi javob bermasa, uning daqiqalari shu tezlikda "
            "to'g'ri chiziq bo'yicha masofa hisoblanadi. Tizim yeta olmaydigan alohida manzil uchun ham qo'llanadi.",
        },
        "ru": {
            "label": "Скорость для оценки по прямой",
            "description": "Если для поездки не отвечает ни один дорожный движок, её минуты считаются как расстояние "
            "по прямой, пройденное с этой скоростью. Так же считается отдельная точка, до которой движок не "
            "проложил путь.",
        },
    },
    "MATRIX_CACHE_TTL_STATIC_SECONDS": {
        "uz": {
            "label": "Manzillar orasidagi yo'l vaqtlarini saqlash muddati",
            "description": "Ikki manzil orasidagi yo'l vaqtlari shuncha soniya saqlanib, qayta ishlatiladi, shuning "
            "uchun haydovchi siljisa yoki manzillar tartibi o'zgarsa, yangi so'rov kerak bo'lmaydi. O'zgarishdan keyin "
            "saqlangan vaqtlarga qo'llanadi.",
        },
        "ru": {
            "label": "Хранить время в пути между точками",
            "description": "Время в пути между двумя точками хранится столько секунд и используется повторно, "
            "поэтому, если водитель сместился или порядок точек изменился, новый запрос не нужен. Действует для "
            "времени, сохранённого после изменения.",
        },
    },
    "MATRIX_CACHE_TTL_TRAFFIC_SECONDS": {
        "uz": {
            "label": "Tirbandlikni hisobga olgan yo'l vaqtlarini saqlash muddati",
            "description": "Xuddi shunday, lekin jonli tirbandlik bilan kelgan manzillar orasidagi vaqtlar uchun. "
            "Bularni faqat Yandex beradi (yuqorida so'rash yoqilgan bo'lsa) va ular tezroq eskiradi.",
        },
        "ru": {
            "label": "Хранить время в пути с учётом пробок",
            "description": "То же для времени между точками, полученного с учётом текущих пробок. Его даёт только "
            "Яндекс (если запрос к нему включён выше), и оно устаревает быстрее.",
        },
    },
    "MATRIX_LIVE_ORIGIN_TTL_SECONDS": {
        "uz": {
            "label": "Haydovchi turgan joydan yo'l vaqtlarini saqlash muddati",
            "description": "Haydovchi turgan joydan uning har bir manziligacha bo'lgan yo'l vaqtlari shuncha soniya "
            "qayta ishlatiladi: bu bitta marshrut optimallashtirishdagi takroriy so'rovlarni qoplaydi. Siljigan "
            "haydovchi baribir yangilarini oladi.",
        },
        "ru": {
            "label": "Хранить время в пути от места водителя",
            "description": "Время в пути от места, где находится водитель, до каждой его точки используется повторно "
            "столько секунд — это покрывает повторные запросы одной оптимизации маршрута. Сместившийся водитель всё "
            "равно получает новое.",
        },
    },
    "GEOMETRY_CACHE_TTL_SECONDS": {
        "uz": {
            "label": "Marshrutning xaritadagi chizig'ini saqlash muddati",
            "description": "Taqsimlash xaritasi haydovchi marshruti uchun chizgan yo'l chizig'i shuncha soniya qayta "
            "ishlatiladi. Manzillari o'zgargan yoki boshlanish nuqtasi siljigan marshrut darhol yangi chiziq oladi.",
        },
        "ru": {
            "label": "Хранить линию маршрута на карте",
            "description": "Линия дороги, которую карта диспетчеризации рисует для маршрута водителя, используется "
            "повторно столько секунд. Маршрут, у которого изменились точки или сместилось начало, сразу получает "
            "новую линию.",
        },
    },
    "GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS": {
        "uz": {
            "label": "Chizilmagan xarita chizig'ini qayta so'rash",
            "description": "Yo'l tizimi marshrutni chiziqsiz qaytarsa, taqsimlash xaritasi to'g'ri uzuq-uzuq "
            "chiziqlar chizadi va shuncha soniyadan keyin yana so'raydi.",
        },
        "ru": {
            "label": "Повторить запрос недостающей линии через",
            "description": "Если дорожный движок вернул маршрут без линии, карта диспетчеризации рисует прямые "
            "пунктирные отрезки и запрашивает её снова через столько секунд.",
        },
    },
    "ETA_POSITION_MAX_AGE_SECONDS": {
        "uz": {
            "label": "Google so'raladigan eng eski joylashuv",
            "description": "Google'ning jonli tirbandligi \"yo'lda\" va'dasini faqat bosish paytida ko'pi bilan "
            "shuncha soniya eski haydovchi joylashuvidan hisoblaydi. Eskirog'i, hali dolzarb bo'lsa (Haydovchi "
            "joylashuvi), o'zimizning tizim vaqti va quyidagi qo'shimcha vaqtni oladi, Google so'rovi sarflanmaydi.",
        },
        "ru": {
            "label": "Самая старая геопозиция для запроса к Google",
            "description": "Пробки Google рассчитывают обещание «в пути» только от геопозиции водителя, которой в "
            "момент нажатия не больше стольких секунд. Более старая, пока она ещё актуальна (Местоположение "
            "водителя), получает время нашей системы плюс надбавку ниже, и запрос к Google не тратится.",
        },
    },
    "SHARED_PLACE_DRIVER_NOTE_MAX_CHARS": {
        "uz": {
            "label": "Haydovchining bo'sh idishlar haqidagi eng uzun izohi",
            "description": "Haydovchi birinchi buyurtmadagi mijozning bo'sh idishlari qayerdan kelgani haqida javob "
            "berayotganda yozishi mumkin bo'lgan eng uzun izoh. Xodimlar boti qisqaroq izoh so'raydi; server uzunroq "
            "izohni rad etadi.",
        },
        "ru": {
            "label": "Самая длинная заметка водителя о пустых бутылях",
            "description": "Самая длинная заметка, которую водитель может написать, отвечая, откуда пустые бутыли "
            "клиента с первым заказом. Бот сотрудников просит покороче; сервер отклоняет более длинную.",
        },
    },
    "CUSTOMER_LINK_SUGGESTION_RADIUS_KM": {
        "uz": {
            "label": "Manzillari shunchalik yaqin mijozlarni bog'lashni taklif qilish",
            "description": "Mijoz sahifasida manzili uning manzillaridan biriga shunchalik yaqin bo'lgan boshqa "
            "jismoniy shaxs mijozlar boshqa telefon raqamli o'sha odam bo'lishi mumkin deb taklif qilinadi (0,05 km = 50 m). "
            "Yaqinroq bo'lsa, yuqoriroq turadi. Faqat taklif: har bir bog'lashni admin tasdiqlaydi.",
        },
        "ru": {
            "label": "Предлагать связать клиентов с адресами в пределах",
            "description": "На странице клиента другие клиенты-физлица, у которых адрес так близко к одному из его "
            "адресов, предлагаются как, возможно, тот же человек с другим номером телефона (0,05 км = 50 м). Чем "
            "ближе, тем выше. Это только предложение: каждую связь подтверждает администратор.",
        },
    },
    "CUSTOMER_LINK_SHARED_GEO_DAMPEN_CUTOFF": {
        "uz": {
            "label": "Bundan ko'p mijoz bo'lishgan nuqta — bino",
            "description": "Shundan ko'p turli mijozning manzili bir nuqtada bo'lsa, u ofis yoki ko'p qavatli uy deb "
            "hisoblanadi va u yerdagi bog'lash takliflari nuqtani bo'lishgan mijozlar qancha ko'p bo'lsa, shuncha "
            "pastroq turadi.",
        },
        "ru": {
            "label": "Точка, общая для большего числа клиентов, — это здание",
            "description": "Если больше чем у стольких разных клиентов адрес в одной точке, она считается офисом или "
            "многоквартирным домом, и предложения связи там стоят тем ниже, чем больше клиентов её делят.",
        },
    },
    "GOOGLE_ROUTES_DAILY_CAP": {
        "uz": {
            "label": "Kuniga Google Routes so'rovlari",
            "description": "Bir Toshkent kunida Google'ga yuboriladigan jonli tirbandlik so'rovlarining eng ko'p soni. "
            "Har biri mijozning \"haydovchi yo'lda\" vaqt taxminini hisoblaydi; kunlik son tugagach, mijoz yarim "
            "tungacha vaqtsiz \"Yo'lda\" yozuvini ko'radi. 0 Google'ni o'chiradi.",
            "warning": "Google'ning bepul limiti oyiga 5 000 ta so'rov: kuniga taxminan 160 tadan oshsa, 31 kunlik "
            "oyda to'lov boshlanadi.",
        },
        "ru": {
            "label": "Запросов Google Routes в день",
            "description": "Максимум запросов к Google с учётом пробок за один ташкентский день. Каждый рассчитывает "
            "клиенту оценку «водитель в пути»; когда лимит дня исчерпан, клиент до полуночи видит «В пути» без "
            "времени. 0 отключает Google.",
            "warning": "Бесплатный лимит Google — 5 000 запросов в месяц: больше примерно 160 в день, и в месяце из "
            "31 дня начнётся оплата.",
        },
    },
    "ETA_OFF_ROAD_MINUTES": {
        "uz": {
            "label": "Eshik oldidagi daqiqalar",
            "description": "Mijozga \"yo'lda, HH:MM gacha\" deb va'da berilganda yo'l vaqtiga qo'shiladigan daqiqalar: "
            "mashinani qo'yish, piyoda yurish va zinapoya uchun.",
        },
        "ru": {
            "label": "Минуты у двери",
            "description": "Минуты, которые прибавляются ко времени в пути на парковку, дорогу пешком и лестницу, "
            "когда клиенту обещают «в пути, до ЧЧ:ММ».",
        },
    },
    "ETA_HEADROOM_SEED": {
        "uz": {
            "label": "Google vaqtiga boshlang'ich zaxira",
            "description": "Yetarlicha haqiqiy qatnovlar yozilib, koeffitsiyent ulardan o'rganilgunga qadar \"yo'lda\" "
            "va'dasida Google'ning yo'l vaqti shu koeffitsiyentga ko'paytiriladi (1.3 = 30% qo'shimcha).",
        },
        "ru": {
            "label": "Начальный запас ко времени Google",
            "description": "Время в пути от Google умножается на этот коэффициент в обещании «в пути», пока не "
            "накопится достаточно реальных поездок, чтобы вычислить его по ним (1.3 = 30% сверху).",
        },
    },
    "ETA_HEADROOM_MIN_LEGS": {
        "uz": {
            "label": "Zaxirani o'rganish uchun kerakli qatnovlar",
            "description": "Zaxira boshlang'ich qiymat o'rniga yozilgan qatnovlardan o'rganilishi uchun kerak "
            "bo'lgan qatnovlar soni (\"yo'lda\" bosilgandan yetkazilgungacha, oxirgi to'rt hafta).",
        },
        "ru": {
            "label": "Поездок для вычисления запаса",
            "description": "Сколько записанных поездок (от отметки «в пути» до доставки, за последние четыре недели) "
            "нужно, чтобы запас вычислялся по ним, а не брался начальный.",
        },
    },
    "ETA_HEADROOM_PRIOR_LEGS": {
        "uz": {
            "label": "Boshlang'ich zaxiraning vazni",
            "description": "Zaxira o'rganilgandan keyin ham boshlang'ich zaxira shuncha qatnov o'rnida hisoblanadi, "
            "shunda bir necha g'alati kun va'dani o'zgartirib yubormaydi. 0 faqat yozilgan qatnovlarga tayanadi.",
        },
        "ru": {
            "label": "Вес начального запаса",
            "description": "После вычисления запаса начальный запас всё ещё учитывается как столько поездок, чтобы "
            "несколько необычных дней не сдвинули обещание. 0 — доверять только записанным поездкам.",
        },
    },
    "ETA_STALE_DOOR_ALLOWANCE_MINUTES": {
        "uz": {
            "label": "Eshikdagi eski joylashuvdan qo'shimcha vaqt",
            "description": "Haydovchining oxirgi joylashuvi Google uchun juda eski bo'lsa va u mijoz eshigida yoki "
            "belgilangan nuqtada bo'lgan bo'lsa, va'da o'zimizning tizim hisoblagan yo'l vaqti va shu daqiqalardan "
            "iborat bo'ladi.",
        },
        "ru": {
            "label": "Запас от старой позиции у двери",
            "description": "Когда последняя позиция водителя слишком старая для Google и была у двери клиента или на "
            "метке, обещание — время в пути по нашему расчёту плюс эти минуты.",
        },
    },
    "ETA_STALE_DEPOT_ALLOWANCE_MINUTES": {
        "uz": {
            "label": "Ombordagi eski joylashuvdan qo'shimcha vaqt",
            "description": "Xuddi shu qo'shimcha vaqt, haydovchining oxirgi joylashuvi ombor bo'lganda (idishlar "
            "yuklanganda yoki qaytarilganda belgilanadi).",
        },
        "ru": {
            "label": "Запас от старой позиции на складе",
            "description": "Тот же запас, когда последняя позиция водителя — склад (отмечается при загрузке или "
            "возврате бутылей).",
        },
    },
    "ETA_SHADOW_ENGINE_ENABLED": {
        "uz": {
            "label": "Yetkazib berish vaqti rejasi",
            "description": "Har bir o'zgarishda va Tizim > Yetkazib berish jadvali bo'limidagi qayta hisoblash "
            "jadvali bo'yicha kutayotgan barcha buyurtmalarni kunning mashinalariga taqsimlaydi. Undan taqsimlash panelida va xodimlar botida ko'rinadigan har bir manzilga "
            "yetib borish vaqti, yashirin va'da yozuvlari va haftalik model moslashuvi olinadi.",
            "warning": "O'chirilsa reja darhol to'xtaydi: xodimlar manzillarga yetib borish vaqtini ko'rmay qo'yadi, "
            "va'dalar yozilmaydi va haftalik moslashuv o'tkazilmaydi.",
        },
        "ru": {
            "label": "План времени доставки",
            "description": "При каждом изменении и по расписанию пересчёта из раздела «Система > Расписание: "
            "доставка» распределяет все ожидающие заказы по машинам дня. Из него берутся время прибытия на каждую точку на панели диспетчера и в боте сотрудников, скрытые "
            "записи обещаний и еженедельная подгонка модели.",
            "warning": "Выключение сразу останавливает план: сотрудники перестают видеть время прибытия на точки, "
            "обещания не записываются, еженедельная подгонка пропускается.",
        },
    },
    "ETA_PLAN_SNAPSHOT_TTL_SECONDS": {
        "uz": {
            "label": "Xodimlar oxirgi rejani qancha ko'radi",
            "description": "Reja hisoblanishi to'xtab qolsa, xodimlar oxirgi rejadagi yetib borish vaqtlarini shuncha "
            "vaqt ko'rib turadi, keyin eskilari o'rniga hech narsa ko'rsatilmaydi. Reja Tizim > Yetkazib berish "
            "jadvali bo'limidagi qayta hisoblash jadvali bo'yicha ham hisoblanadi.",
            "warning": "Uni ikki qayta hisoblash orasidagi vaqtdan (Tizim > Yetkazib berish jadvali) taxminan 2 "
            "daqiqa ko'proq qiling, aks holda ikki sog'lom hisoblash orasida xodimlar yetib borish vaqtlarini "
            "ko'rmay qoladi.",
        },
        "ru": {
            "label": "Сколько сотрудники видят последний план",
            "description": "Если расчёты плана остановятся, сотрудники ещё столько времени видят время прибытия из "
            "последнего плана, а затем не видят ничего вместо устаревшего. План также рассчитывается по расписанию "
            "пересчёта из раздела «Система > Расписание: доставка».",
            "warning": "Держите значение больше интервала между двумя пересчётами («Система > Расписание: доставка») "
            "примерно на 2 минуты, иначе между двумя нормальными пересчётами сотрудники не увидят время прибытия.",
        },
    },
    "ETA_UNCONFIRMED_HORIZON_DAYS": {
        "uz": {
            "label": "Oldindan rejalashtiriladigan kunlar",
            "description": "Bugundan keyingi nechta reja kuni to'ldiriladi. Shu kunlarda hech bir mashina ola "
            "olmaydigan manzil tasdiqlanmagan hisoblanadi: unga vaqt ham, oraliq ham berilmaydi. Har bir qo'shimcha "
            "kun har hisoblashga ish qo'shadi.",
        },
        "ru": {
            "label": "Дней планирования вперёд",
            "description": "Сколько плановых дней после сегодняшнего заполняет план. Точка, которую ни одна машина не "
            "может взять за эти дни, считается неподтверждённой: у неё нет ни времени, ни интервала. Каждый "
            "дополнительный день добавляет работы каждому расчёту.",
        },
    },
    "ETA_NOT_STARTED_EXTRA_HI_MINUTES": {
        "uz": {
            "label": "Hali chiqmagan mashina uchun qo'shimcha oraliq",
            "description": "Mashina hali yo'lga chiqmagan va oraliq boshlang'ich modeldan olingan bo'lsa, manzil "
            "oralig'ining oxiriga qo'shiladigan daqiqalar (moslashtirilgan oraliqda bu farq allaqachon bor).",
        },
        "ru": {
            "label": "Доп. интервал для ещё не выехавшей машины",
            "description": "Минуты, добавляемые к концу интервала точки, когда её машина ещё не выехала, а интервал "
            "взят из начальной модели (в подогнанном интервале этот разброс уже учтён).",
        },
    },
    "ETA_RECORD_MOVE_MINUTES": {
        "uz": {
            "label": "Yozib qo'yiladigan oraliq siljishi",
            "description": "Manzil oralig'ining oxiri kamida shuncha siljiganda (va bosqich yoki kun o'zgarganda) "
            "yangi yashirin va'da yozuvi qo'shiladi.",
        },
        "ru": {
            "label": "Сдвиг интервала для новой записи",
            "description": "Новая скрытая запись обещания создаётся, когда конец интервала точки сдвигается хотя бы на "
            "столько (и при любой смене этапа или дня).",
        },
    },
    "ETA_UNKNOWN_LEG_KM": {
        "uz": {
            "label": "Nuqtasiz manzil uchun taxminiy masofa",
            "description": "Manzilida koordinatalar bo'lmagan to'xtash joyigacha oldingi nuqtadan reja hisoblaydigan "
            "to'g'ri chiziqli kilometrlar.",
        },
        "ru": {
            "label": "Расстояние до точки без метки",
            "description": "Сколько километров по прямой план закладывает от предыдущей точки до точки, у адреса "
            "которой нет координат.",
        },
    },
    "ETA_SESSION_ACTIVITY_HOURS": {
        "uz": {
            "label": "Ochiq idish sessiyasi ishlayotgan deb hisoblanadigan muddat",
            "description": "Haydovchining ochiq idish sessiyasi shu soatlar ichida ochilgan, buyurtma yetkazgan yoki "
            "idish o'tkazgan bo'lsagina bugun ishlayotgan mashina hisoblanadi.",
        },
        "ru": {
            "label": "Открытая сессия бутылей считается рабочей",
            "description": "Открытая сессия бутылей водителя считается работающей сегодня машиной, только если за "
            "столько часов она была открыта, доставила заказ или в ней была передача бутылей.",
        },
    },
    "ETA_HISTORY_WORK_DAYS": {
        "uz": {
            "label": "Haydovchining odatiy ish vaqti olinadigan kunlar",
            "description": "Haydovchining odatiy boshlash vaqti (mediana) va tugatish vaqti (75-persentil) uning "
            "yetkazishlar bo'lgan oxirgi shuncha ish kunidan olinadi.",
        },
        "ru": {
            "label": "Рабочих дней для обычных часов водителя",
            "description": "Обычное начало (медиана) и конец (75-й перцентиль) дня водителя берутся из его последних "
            "стольких дней с доставками.",
        },
    },
    "ETA_HISTORY_LOOKBACK_DAYS": {
        "uz": {
            "label": "O'sha ish kunlari qidiriladigan muddat",
            "description": "Yuqoridagi ish kunlari qancha orqaga qarab qidiriladi.",
        },
        "ru": {
            "label": "За сколько дней искать эти рабочие дни",
            "description": "Насколько далеко в прошлое ищутся рабочие дни выше.",
        },
    },
    "ETA_MIN_DRIVER_DAYS": {
        "uz": {
            "label": "Haydovchining o'z vaqti uchun kerakli ish kunlari",
            "description": "Ish kunlari bundan kam bo'lsa, haydovchi o'rniga butun parkning odatiy boshlash va "
            "tugatish vaqti olinadi.",
        },
        "ru": {
            "label": "Рабочих дней до своих часов водителя",
            "description": "Если рабочих дней меньше, вместо часов водителя берутся обычные начало и конец дня всего "
            "автопарка.",
        },
    },
    "ETA_FLEET_START_SEED_MINUTES": {
        "uz": {
            "label": "Tarix bo'lmaganda parkning ish boshlanishi",
            "description": "Hali hech bir haydovchining tarixi bo'lmasa, mashinalar yarim tundan shuncha daqiqa o'tib "
            "ishni boshlaydi deb hisoblanadi (700 = 11:40). Hech qachon haydovchining jadvaldagi boshlanishidan "
            "oldin emas.",
        },
        "ru": {
            "label": "Начало работы парка без истории",
            "description": "Пока ни у одного водителя нет истории, считается, что машины начинают через столько минут "
            "после полуночи (700 = 11:40). Никогда не раньше начала смены водителя по графику.",
        },
    },
    "ETA_FLEET_END_SEED_MINUTES": {
        "uz": {
            "label": "Tarix bo'lmaganda parkning ish tugashi",
            "description": "Hali hech bir haydovchining tarixi bo'lmasa, mashinalar yarim tundan shuncha daqiqa o'tib "
            "ishni tugatadi deb hisoblanadi (1200 = 20:00; reja kuni soat 05:00 gacha davom etadi, shuning uchun "
            "1740 gacha). Hech qachon haydovchining jadvaldagi tugashidan keyin emas.",
        },
        "ru": {
            "label": "Конец работы парка без истории",
            "description": "Пока ни у одного водителя нет истории, считается, что машины заканчивают через столько "
            "минут после полуночи (1200 = 20:00; плановый день длится до 05:00, поэтому до 1740). Никогда не позже "
            "конца смены водителя по графику.",
        },
    },
    "ETA_START_GRACE_MINUTES": {
        "uz": {
            "label": "Kech chiqish uchun imtiyozli vaqt",
            "description": "Odatiy boshlash vaqti va shu daqiqalar o'tguncha yuk olmagan ham, buyurtma olib ketmagan "
            "ham mashina kechikkan hisoblanadi.",
        },
        "ru": {
            "label": "Допуск на поздний выезд",
            "description": "Машина, которая к обычному началу плюс эти минуты не загрузилась и не забрала заказ, "
            "считается опаздывающей.",
        },
    },
    "ETA_START_ROLL_MINUTES": {
        "uz": {
            "label": "Kechikkan mashina chiqishi",
            "description": "Har hisoblashda kechikkan mashinaning boshlash vaqti hozirgi vaqtga shu daqiqalar qo'shib "
            "suriladi.",
        },
        "ru": {
            "label": "Опаздывающая машина выезжает через",
            "description": "При каждом расчёте плана начало опаздывающей машины переносится на текущее время плюс эти "
            "минуты.",
        },
    },
    "ETA_LOADING_ALLOWANCE_MINUTES": {
        "uz": {
            "label": "Omborda yuklash vaqti",
            "description": "Mashina birinchi manzilga jo'nashdan oldin omborda yuklanishga sarflaydigan daqiqalar.",
        },
        "ru": {
            "label": "Время загрузки на складе",
            "description": "Сколько минут машина грузится на складе, прежде чем выехать к первой точке.",
        },
    },
    "ETA_FULL_LOAD_SESSIONS": {
        "uz": {
            "label": "To'liq yuk olinadigan sessiyalar",
            "description": "Haydovchining to'liq yuki uning oxirgi shuncha yopilgan idish sessiyasida yuklangan "
            "idishlar medianasidir (sessiyasi bo'lmasa, park medianasi).",
        },
        "ru": {
            "label": "Сессий для полной загрузки",
            "description": "Полная загрузка водителя — медиана загруженных бутылей за его последние столько закрытых "
            "сессий (если их нет — медиана по автопарку).",
        },
    },
    "ETA_RELOAD_FULL_BOTTLES_DEFAULT": {
        "uz": {
            "label": "Tarix bo'lmaganda to'liq yuk",
            "description": "Hali hech bir yopilgan sessiyada yuk bo'lmasa, to'liq mashina shuncha idish olib yuradi "
            "deb hisoblanadi. Reja mashinani kuniga ko'pi bilan bir marta qayta yuklashga yuboradi.",
        },
        "ru": {
            "label": "Полная загрузка без истории",
            "description": "Сколько бутылей везёт полная машина, пока ни в одной закрытой сессии нет загрузки. План "
            "отправляет машину на догрузку не чаще раза в день.",
        },
    },
    "ETA_WINDOW_MIN_PROMISES": {
        "uz": {
            "label": "Oraliq o'lchami uchun kerakli va'dalar",
            "description": "Oraliq o'lchami (oldindagi manzillar soni va mashina yo'lga chiqqan-chiqmaganiga qarab) "
            "haftalik moslashuvda kamida shuncha yetkazilgan va'dadan o'rganiladi; kam bo'lsa, keyingi kattaroq "
            "o'lcham olinadi. Kichikroq son keyingi haftalik moslashuv o'rganadigan o'lchamlarga ta'sir qiladi.",
        },
        "ru": {
            "label": "Обещаний для размера окна",
            "description": "Размер окна (по числу точек впереди и тому, выехала ли машина) еженедельная подстройка "
            "вычисляет только по не менее чем стольким доставленным обещаниям; если их меньше, берётся следующий, "
            "больший размер. Меньшее число действует для размеров, которые вычислит следующая подстройка.",
        },
    },
    "ETA_WINDOW_ROUND_MINUTES": {
        "uz": {
            "label": "Oraliqlarni yaxlitlash",
            "description": "Manzil vaqt oralig'i Toshkent vaqti bo'yicha shu daqiqalik butun qadamlargacha "
            "kengaytiriladi (30 = 14:00-16:30, hech qachon 14:07-16:22 emas).",
        },
        "ru": {
            "label": "Округлять окна до",
            "description": "Окно точки расширяется до целых шагов в столько минут по ташкентскому времени (30 = "
            "14:00-16:30, а не 14:07-16:22).",
        },
    },
    "ETA_WINDOW_BY_ONLY_HOURS": {
        "uz": {
            "label": "Boshlanishi ko'rsatiladigan eng keng oraliq",
            "description": "Shu soatdan kengroq oraliq faqat oxiri bilan, \"HH:MM gacha\" deb ko'rsatiladi.",
        },
        "ru": {
            "label": "Самое широкое окно с началом",
            "description": "Окно шире стольких часов показывается только концом: «до ЧЧ:ММ».",
        },
    },
    "ETA_CHANGE_LATER_MINUTES": {
        "uz": {
            "label": "Kechroqqa surilsa",
            "description": "Va'da qilingan oraliq oxiri shuncha daqiqa yoki undan ko'proq kechroqqa surilsa, mijozga "
            "xabar yuborishga arziydi. Hozircha bunday xabarlar faqat yetkazib berish vaqti aniqligi sahifasida "
            "sanaladi.",
        },
        "ru": {
            "label": "Сдвиг позже на",
            "description": "Если конец обещанного окна сдвинулся на столько минут позже или больше, клиенту стоит "
            "написать. Пока такие сообщения только подсчитываются на странице точности времени доставки.",
        },
    },
    "ETA_CHANGE_EARLIER_MINUTES": {
        "uz": {
            "label": "Ertaroqqa surilsa",
            "description": "Va'da qilingan oraliq oxiri shuncha daqiqa yoki undan ko'proq ertaroqqa surilsa, xabar "
            "yuborishga arziydi (yaxshi yangilik).",
        },
        "ru": {
            "label": "Сдвиг раньше на",
            "description": "Если конец обещанного окна сдвинулся на столько минут раньше или больше, стоит написать "
            "(хорошая новость).",
        },
    },
    "ETA_CHANGE_MIN_GAP_MINUTES": {
        "uz": {
            "label": "Ikki xabar orasidagi eng kam vaqt",
            "description": "Oxirgi xabardan keyin shu daqiqalar ichidagi o'zgarish bu vaqt o'tguncha kutadi va "
            "o'shanda hali ham to'g'ri bo'lsa yuboriladi. 0 xabarlarni ketma-ket yuborishga ruxsat beradi.",
        },
        "ru": {
            "label": "Минимальный перерыв между сообщениями",
            "description": "Изменение в пределах стольких минут после прошлого сообщения ждёт, пока перерыв не "
            "пройдёт, и уходит тогда, если ещё актуально. 0 разрешает сообщения подряд.",
        },
    },
    "ETA_CHANGE_MAX_PER_ORDER": {
        "uz": {
            "label": "Bir buyurtmaga xabarlar",
            "description": "Bir buyurtma oladigan o'zgarish xabarlarining eng ko'p soni. 0 bo'lsa, hech biri "
            "yuborilmaydi.",
        },
        "ru": {
            "label": "Сообщений на заказ",
            "description": "Максимум сообщений об изменении для одного заказа. 0 — не отправлять ни одного.",
        },
    },
    "ETA_QUIET_START_MINUTES": {
        "uz": {
            "label": "Sokin soatlar boshlanishi",
            "description": "Yarim tundan keyin shuncha daqiqadan (1320 = 22:00) sokin soatlar tugaguncha o'zgarish "
            "xabari yuborilmaydi; kutib turgan o'zgarish, agar hali to'g'ri bo'lsa, ular tugaganda yuboriladi. Oraliq "
            "yarim tundan o'tishi mumkin. Boshlanish va tugash bir xil bo'lsa, sokin soatlar yo'q.",
        },
        "ru": {
            "label": "Начало тихих часов",
            "description": "С этой минуты после полуночи (1320 = 22:00) и до конца тихих часов сообщения об изменении "
            "не отправляются; отложенное изменение уходит в их конце, если ещё актуально. Промежуток может "
            "переходить через полночь. Одинаковые начало и конец — тихих часов нет.",
        },
    },
    "ETA_QUIET_END_MINUTES": {
        "uz": {
            "label": "Sokin soatlar tugashi",
            "description": "Sokin soatlar yarim tundan keyin necha daqiqada tugaydi (480 = 08:00).",
        },
        "ru": {
            "label": "Конец тихих часов",
            "description": "Через сколько минут после полуночи заканчиваются тихие часы (480 = 08:00).",
        },
    },
    "ETA_FIT_WINDOW_DAYS": {
        "uz": {
            "label": "Haftalik moslashuv o'qiydigan kunlar",
            "description": "Dushanba kungi moslashuv manzildan manzilgacha vaqtni, ombordan yo'lni va oraliq "
            "o'lchamlarini ishga tushgan kunidan oldingi shuncha reja kunidan o'rganadi.",
        },
        "ru": {
            "label": "Дней для еженедельной подстройки",
            "description": "Подстройка по понедельникам вычисляет время от точки до точки, дорогу от склада и размеры "
            "окон по стольким плановым дням до дня запуска.",
        },
    },
    "ETA_FIT_MIN_LEGS_PER_BIN": {
        "uz": {
            "label": "Masofa oralig'i uchun kerakli qatnovlar",
            "description": "Manzildan manzilgacha egri chizig'ining masofa oralig'i kamida shuncha qatnovdan qayta "
            "o'rganiladi; kam bo'lsa, avvalgi qiymati qoladi.",
        },
        "ru": {
            "label": "Поездок на диапазон расстояний",
            "description": "Диапазон расстояний кривой «от точки до точки» пересчитывается только по не менее чем "
            "стольким поездкам; если их меньше, остаётся прежнее значение.",
        },
    },
    "ETA_FIT_MIN_DEPOT_PAIRS": {
        "uz": {
            "label": "Ombordan yo'l uchun kerakli haydovchi kunlari",
            "description": "Ombordan birinchi manzilgacha yo'l kamida shuncha haydovchi kunidan qayta o'rganiladi "
            "(har biri: birinchi olib ketishdan o'sha kunning birinchi yetkazishigacha); kam bo'lsa, avvalgisi qoladi.",
        },
        "ru": {
            "label": "Дней водителей для дороги от склада",
            "description": "Дорога от склада до первой точки пересчитывается только по не менее чем стольким дням "
            "водителей (каждый: от первого забора до первой доставки этого дня); если их меньше, остаётся прежняя.",
        },
    },
    "ETA_FIT_MAX_KMH": {
        "uz": {
            "label": "Ishonarli eng yuqori tezlik",
            "description": "1 km va undan uzun, shu to'g'ri chiziqli tezlikdan tezroq qatnov noto'g'ri bosish "
            "hisoblanib, chiqarib tashlanadi; oxiri bundan tezroq bo'lgan o'rganilgan egri chiziq rad etiladi va "
            "avvalgisi qoladi.",
        },
        "ru": {
            "label": "Максимальная правдоподобная скорость",
            "description": "Поездка от 1 км быстрее этой скорости по прямой считается ошибочной отметкой и "
            "отбрасывается; вычисленная кривая, которая в конце быстрее неё, отклоняется, и остаётся прежняя.",
        },
    },
    "ETA_FIT_MIN_PICKUP_TO_DELIVERED_MINUTES": {
        "uz": {
            "label": "Olib ketishdan yetkazishgacha eng kam ishonarli vaqt",
            "description": "\"Olib ketildi\" va \"Yetkazildi\" bosilishlari orasi shu daqiqadan kam bo'lgan manzil "
            "birga bosilgan, shuning uchun moslashuv uni hisobga olmaydi.",
        },
        "ru": {
            "label": "Минимальное правдоподобное время от забора до доставки",
            "description": "Точка, у которой отметки «Забрал» и «Доставлено» разделяет меньше стольких минут, отмечена "
            "разом, поэтому подстройка её не учитывает.",
        },
    },
    "ETA_GATE_KEPT_SHARE": {
        "uz": {
            "label": "Ishga tushirish maqsadi",
            "description": "Birinchi va'da qilingan oraliq oxirigacha yetkazilgan buyurtmalar ulushi: aniqlik "
            "sahifasidagi ishga tushirish tekshiruvi buni umumiy va 11:00 gacha berilgan buyurtmalar uchun talab "
            "qiladi (0.90 = 90%).",
        },
        "ru": {
            "label": "Цель для запуска",
            "description": "Доля заказов, доставленных до конца первого обещанного окна, которую требует проверка "
            "готовности на странице точности — в целом и для заказов, оформленных до 11:00 (0.90 = 90%).",
        },
    },
    "ETA_REPORT_DEFAULT_DAYS": {
        "uz": {
            "label": "Aniqlik sahifasi ko'rsatadigan kunlar",
            "description": "Sanalar tanlanmaganda aniqlik sahifasi bugun bilan tugaydigan shuncha kunni ko'rsatadi.",
        },
        "ru": {
            "label": "Дней на странице точности",
            "description": "Если даты не выбраны, страница точности показывает столько дней, заканчивая сегодняшним.",
        },
    },
    "TASHKENT_POLYGON": {
        "uz": {
            "label": "Yetkazib berish hududi",
            "description": "Biz yetkazib beradigan hudud: chegarasi bo'ylab tartib bilan [kenglik, uzunlik] burchak "
            "nuqtalari ro'yxati. Har bir manzil belgisi u bilan tekshiriladi: sayt, ikkala bot, admin sahifalari va "
            "server undan tashqaridagi belgini qabul qilmaydi. Buyurtma haydovchilarga faqat manzili shu hudud "
            "ichida bo'lsa beriladi (alohida masofa chegarasi yo'q). Saytdagi qamrov sahifasi va manzil xaritalari "
            "hududni chizadi.",
            "warning": "Kichraytirilgan hududdan tashqaridagi saqlangan manzillar o'zgartirilmaydi va o'chirilmaydi, "
            "lekin endi hech bir belgini undan tashqariga qo'yib yoki surib bo'lmaydi, bunday manzilga buyurtma esa "
            "haydovchilarga berilmaydi. Saytdagi qamrov matni (\"Butun Toshkent shahri va qo'shni hududlar\") hudud "
            "bilan birga o'zgarmaydi.",
        },
        "ru": {
            "label": "Зона доставки",
            "description": "Область, куда мы доставляем: список угловых точек [широта, долгота] по порядку вдоль её "
            "границы. По ней проверяется каждая метка адреса: сайт, оба бота, страницы администратора и сервер не "
            "принимают метку за её пределами. Заказ передаётся водителям, только если его адрес внутри зоны "
            "(отдельного ограничения по расстоянию нет). Зону рисуют страница зоны доставки на сайте и карты адресов.",
            "warning": "Сохранённые адреса за пределами уменьшенной зоны не меняются и не удаляются, но ни одну метку "
            "больше нельзя поставить или передвинуть за её пределы, а заказ на такой адрес не передаётся водителям. "
            "Текст о зоне на сайте («Весь город Ташкент и прилегающие районы») вместе с зоной не меняется.",
        },
    },
    "MAP_CENTER_LATITUDE": {
        "uz": {
            "label": "Xarita markazi kengligi",
            "description": "Belgi tanlanmaguncha xaritalar shu yerda ochiladi: saytdagi manzil va qamrov xaritalari "
            "hamda admin panelidagi yetkazish va operatsiyalar xaritalari. Faqat ko'rinishni suradi: yetkazib berish "
            "hududini ham, omborni ham o'zgartirmaydi. U yetkazib berish hududi ichida bo'lishi kerak.",
        },
        "ru": {
            "label": "Широта центра карты",
            "description": "Где открываются карты, пока метка не выбрана: карты адреса и зоны доставки на сайте и "
            "карты доставок и операций в панели администратора. Сдвигает только вид: зону доставки и склад не "
            "меняет. Центр должен находиться внутри зоны доставки.",
        },
    },
    "MAP_CENTER_LONGITUDE": {
        "uz": {
            "label": "Xarita markazi uzunligi",
            "description": "Xarita markazining uzunligi; kenglikka qarang.",
        },
        "ru": {
            "label": "Долгота центра карты",
            "description": "Долгота центра карты; см. широту.",
        },
    },
    "ADDRESS_DUPLICATE_RADIUS_M": {
        "uz": {
            "label": "Ehtimoliy takroriy manzil masofasi",
            "description": "Mijoz manzilni o'zining boshqa manziliga shuncha yaqin joyda saqlasa yoki unga sursa, "
            "undan bu o'sha joymi deb so'raladi (hech qachon rad etilmaydi). Kvartira raqamlari har xil bo'lgan ikki "
            "manzil hech qachon takroriy emas.",
        },
        "ru": {
            "label": "Возможный дубль адреса в пределах",
            "description": "Когда клиент сохраняет или передвигает адрес так близко к другому своему адресу, его "
            "спрашивают, то же ли это место (никогда не отказывают). Два адреса с разными номерами квартир никогда "
            "не считаются дублем.",
        },
    },
    "ADDRESS_MOVE_MAX_M": {
        "uz": {
            "label": "Yetkazilgan manzil belgisi surilishi mumkin bo'lgan eng uzoq masofa",
            "description": "Yetkazish bo'lgan manzil belgisini mijoz yetkazilgan joydan (yoki xodim oxirgi marta "
            "tuzatgan joydan) ko'pi bilan shuncha masofaga sura oladi. Kattaroq surish uchun yangi manzil kerak.",
        },
        "ru": {
            "label": "Насколько далеко можно сдвинуть метку адреса с доставками",
            "description": "Метку адреса, по которому уже была доставка, клиент может сдвинуть не дальше этого "
            "расстояния от места доставки (или последней правки сотрудника). Для большего сдвига нужен новый адрес.",
        },
    },
    "PLACE_SUGGESTION_RADIUS_M": {
        "uz": {
            "label": "Shu masofadagi manzillarni bitta joy deb taklif qilish",
            "description": "Turli mijozlarning bir-biriga shuncha yaqin manzillari adminlarga bitta joy (ofis yoki "
            "do'kon) sifatida taklif qilinadi. Bu faqat taklif: har bir joyni admin tasdiqlaydi.",
        },
        "ru": {
            "label": "Предлагать одно место для адресов в пределах",
            "description": "Адреса разных клиентов, расположенные так близко, предлагаются администраторам как одно "
            "место (офис или магазин). Это только предложение: каждое место подтверждает администратор.",
        },
    },
    "SHARED_PLACE_CANDIDATE_RADIUS_M": {
        "uz": {
            "label": "Haydovchidan so'raladigan qo'shnilar masofasi",
            "description": "Mijoz birinchi buyurtmasida bo'sh idishlarni qaytarsa, belgisi shuncha yaqin bo'lgan va "
            "idishi bor mijozlar haydovchiga bo'sh idishlar kelgan ehtimoliy joy sifatida taklif qilinadi.",
        },
        "ru": {
            "label": "Соседи, о которых спрашивают водителя, в пределах",
            "description": "Когда клиент при первом заказе сдаёт пустые бутыли, клиенты с бутылями, чьи метки так "
            "близко, предлагаются водителю как место, откуда могли быть эти пустые бутыли.",
        },
    },
    "SHARED_PLACE_DRIVER_ANSWER_WINDOW_S": {
        "uz": {
            "label": "Haydovchining bo'sh idishlar haqida javob berish vaqti",
            "description": "Haydovchi shuncha soniya ichida javob bermasa, adminlarga bunday holat haqida xabar "
            "beriladi. O'zgarish undan keyin ochilgan holatlar xabarlariga qo'llanadi; admin holatlar ro'yxati "
            "\"haydovchi kutilmoqda\"ni darhol yangi qiymat bo'yicha ko'rsatadi.",
        },
        "ru": {
            "label": "Время водителя на ответ о пустых бутылях",
            "description": "Администраторы получают оповещение о таком случае, если водитель не ответил за столько "
            "секунд. Изменение действует на оповещения случаев, открытых после него; список случаев у "
            "администратора сразу показывает «ждём водителя» по новому значению.",
        },
    },
    "PLACE_COD_COLLECTION_ENABLED": {
        "uz": {
            "label": "Joyning butun naqd qarzini yig'ish",
            "description": "Yoqilgan: joyga (admin yaratgan guruhga) tegishli manzilda haydovchi joyning to'lanmagan "
            "butun naqd qarzini to'g'ridan-to'g'ri yig'adi, xodimlar qarzdorlar ro'yxati har bir qarzdorning joy "
            "qarzini ko'rsatadi va admin naqd yig'imi joy hisobiga yoziladi. O'chirilgan: har bir yig'im faqat "
            "mijozning o'z qarzi.",
            "warning": "Buni yig'im vaqtidan tashqarida almashtiring: xodimlar boti taxminan 10 soniyada ergashadi, "
            "shuning uchun yig'imning yarmidagi haydovchiga bir summa taklif qilinib, boshqasi yozilishi mumkin.",
        },
        "ru": {
            "label": "Собирать весь наличный долг места",
            "description": "Включено: по адресу, входящему в место (группу, созданную администратором), водитель "
            "напрямую собирает весь неоплаченный долг места за оплату при получении, список должников у сотрудников "
            "показывает долг места каждого должника, а сбор наличных администратором проводится по месту. "
            "Выключено: каждый сбор — только собственный долг клиента.",
            "warning": "Переключайте вне времени сбора: бот сотрудников подхватывает изменение примерно за 10 "
            "секунд, поэтому водителю посреди сбора может быть предложена одна сумма, а проведена другая.",
        },
    },
}
