"""uz/ru copy of the Settings group `sales_staff` (English: the registry). See __init__.py for the shape."""

GROUP = {
    "uz": {
        "label": "Savdo va xodimlar",
        "description": "Savdo agentlari, xodimlar boti cheklovlari, mashinadagi zaxira, haydovchi xarajatlari va "
        "idishlar.",
    },
    "ru": {
        "label": "Продажи и сотрудники",
        "description": "Торговые агенты, ограничения бота сотрудников, запас в машинах, расходы водителей и бутыли.",
    },
}

LINKS = {
    "sales_pay": {"uz": "Savdo agentlari maoshi", "ru": "Оплата торговых агентов"},
    "van_stock": {"uz": "Mashinadagi zaxira", "ru": "Запас в машинах"},
}

SECTIONS = {
    "sales_outlets": {"uz": "Savdo nuqtalari", "ru": "Торговые точки"},
    "sales_visits": {"uz": "Agent tashriflari", "ru": "Визиты агентов"},
    "sales_replenishment": {"uz": "Buyurtma tavsiyalari", "ru": "Рекомендуемые заказы"},
    "sales_orders": {"uz": "Agent buyurtmalari", "ru": "Заказы агентов"},
    "sales_reports": {"uz": "Savdo hisobotlari", "ru": "Отчёты по продажам"},
    "sales_pay": {"uz": "Agentlar maoshi", "ru": "Оплата агентов"},
    "van_stock": {"uz": "Mashinadagi zaxira (aksessuarlar)", "ru": "Запас в машинах (аксессуары)"},
    "drivers": {"uz": "Haydovchilar", "ru": "Водители"},
    "driver_expenses": {"uz": "Haydovchi xarajatlari", "ru": "Расходы водителей"},
    "bottles": {"uz": "Idishlar va sinov buyurtmalari", "ru": "Бутыли и пробные заказы"},
    "warehouse_stock": {"uz": "Ombordagi zaxira", "ru": "Складской запас"},
}

SETTINGS = {
    "SALES_DEDUPE_RADIUS_M": {
        "uz": {
            "label": "Takroriy savdo nuqtasi radiusi",
            "description": "Nomi o'xshash va bundan yaqinroq joylashgan ikki savdo nuqtasi agentga takroriy bo'lishi "
            "mumkin deb ko'rsatiladi. Yangi savdo nuqtasi mijozning shu masofadagi saqlangan manzilini ham o'ziga "
            "oladi.",
            "warning": "Bu yangi savdo nuqtasi uchun bonusni kim olishini ham belgilaydi: hisobiga belgisidan shu "
            "masofada avval yetkazib berilgan savdo nuqtasi yangi hisoblanmaydi.",
        },
        "ru": {
            "label": "Радиус поиска дублей торговых точек",
            "description": "Две торговые точки с похожими названиями ближе этого расстояния показываются агенту как "
            "возможный дубль. Новая точка также забирает сохранённый адрес клиента на этом расстоянии от своей метки.",
            "warning": "Это также решает, за какие новые точки начисляется бонус: точка, на чей аккаунт уже были "
            "доставки в пределах этого расстояния от её метки, не считается новой.",
        },
    },
    "SALES_CADENCE_DAYS_A": {
        "uz": {
            "label": "A toifadagi savdo nuqtalariga tashrif oralig'i",
            "description": "Agent A toifadagi savdo nuqtasiga qanchalik tez-tez borishi kerak. Keyingi tashrif "
            "oxirgisidan shuncha kun o'tib belgilanadi, tavsiya etilgan buyurtma shuncha kunga yetadi. Savdo "
            "nuqtasining o'z oralig'i belgilangan bo'lsa, o'shanisi ishlatiladi. Tashrif sanalari har kecha qayta "
            "hisoblanadi.",
        },
        "ru": {
            "label": "Интервал визитов для точек класса A",
            "description": "Как часто агент должен посещать точку класса A. Следующий визит назначается через "
            "столько дней после последнего, а рекомендуемый заказ рассчитан на столько же дней. Если у точки задан "
            "свой интервал, действует он. Даты визитов пересчитываются каждую ночь.",
        },
    },
    "SALES_CADENCE_DAYS_B": {
        "uz": {
            "label": "B toifadagi savdo nuqtalariga tashrif oralig'i",
            "description": "Agent B toifadagi savdo nuqtasiga qanchalik tez-tez borishi kerak. Keyingi tashrif "
            "oxirgisidan shuncha kun o'tib belgilanadi, tavsiya etilgan buyurtma shuncha kunga yetadi. Savdo "
            "nuqtasining o'z oralig'i belgilangan bo'lsa, o'shanisi ishlatiladi. Tashrif sanalari har kecha qayta "
            "hisoblanadi.",
        },
        "ru": {
            "label": "Интервал визитов для точек класса B",
            "description": "Как часто агент должен посещать точку класса B. Следующий визит назначается через "
            "столько дней после последнего, а рекомендуемый заказ рассчитан на столько же дней. Если у точки задан "
            "свой интервал, действует он. Даты визитов пересчитываются каждую ночь.",
        },
    },
    "SALES_CADENCE_DAYS_C": {
        "uz": {
            "label": "C toifadagi va toifasiz savdo nuqtalariga tashrif oralig'i",
            "description": "Agent C toifadagi va toifasi belgilanmagan savdo nuqtasiga qanchalik tez-tez borishi "
            "kerak. Keyingi tashrif oxirgisidan shuncha kun o'tib belgilanadi, tavsiya etilgan buyurtma shuncha kunga "
            "yetadi. Savdo nuqtasining o'z oralig'i belgilangan bo'lsa, o'shanisi ishlatiladi. Tashrif sanalari har "
            "kecha qayta hisoblanadi.",
        },
        "ru": {
            "label": "Интервал визитов для точек класса C и без класса",
            "description": "Как часто агент должен посещать точку класса C и любую точку без класса. Следующий визит "
            "назначается через столько дней после последнего, а рекомендуемый заказ рассчитан на столько же дней. "
            "Если у точки задан свой интервал, действует он. Даты визитов пересчитываются каждую ночь.",
        },
    },
    "SALES_AT_RISK_RATIO": {
        "uz": {
            "label": "Xavf ostidagi savdo nuqtasi koeffitsienti",
            "description": "Oxirgi yetkazib berishdan beri o'tgan vaqt odatdagi yetkazib berishlar oralig'idan shuncha "
            "marta uzoq bo'lsa, faol savdo nuqtasi xavf ostida deb belgilanadi. Har kecha tekshiriladi.",
        },
        "ru": {
            "label": "Коэффициент риска для торговой точки",
            "description": "Активная точка помечается как точка под риском, когда с последней доставки прошло больше "
            "времени, чем её обычный промежуток между доставками, умноженный на это число. Проверяется каждую ночь.",
        },
    },
    "SALES_DORMANT_DAYS": {
        "uz": {
            "label": "Savdo nuqtasi nofaol bo'lguncha xavf ostida turadigan kunlar",
            "description": "Xavf ostida deb belgilangan kundan boshlab shuncha kun davomida yetkazib berish bo'lmagan "
            "savdo nuqtasi nofaol deb belgilanadi. Har kecha tekshiriladi.",
        },
        "ru": {
            "label": "Дней под риском до перевода точки в неактивные",
            "description": "Точка под риском, в которую не было доставок столько дней, считая со дня, когда она "
            "попала под риск, помечается как неактивная. Проверяется каждую ночь.",
        },
    },
    "SALES_NEARBY_LIMIT": {
        "uz": {
            "label": "Agentga ko'rsatiladigan yaqin savdo nuqtalari",
            "description": "Agent joylashuvini yuborganda xodimlar boti eng yaqin savdo nuqtalaridan nechtasini "
            "ko'rsatishi. Har biri bitta Telegram xabaridagi tugma.",
        },
        "ru": {
            "label": "Ближайшие точки, показываемые агенту",
            "description": "Сколько ближайших торговых точек бот сотрудников показывает, когда агент отправляет своё "
            "местоположение. Каждая точка — кнопка в одном сообщении Telegram.",
        },
    },
    "SALES_GEOFENCE_RADIUS_M": {
        "uz": {
            "label": "Tashrifni qayd etish radiusi",
            "description": "Agentning joylashuvi savdo nuqtasi belgisidan shu masofa ichida bo'lsa, tashrif savdo "
            "nuqtasida qayd etilgan hisoblanadi. Uzoqroqdagi qaydlar masofadan tashqari deb ko'rsatiladi. Yangi "
            "qaydlarga qo'llanadi.",
            "warning": "Faqat shu radius ichidagi qayd tasdiqlangan tashrif bo'lishi mumkin, tasdiqlangan tashriflar "
            "esa agentning reja bajarilishini tashkil qiladi va u komissiya koeffitsientini belgilaydi.",
        },
        "ru": {
            "label": "Радиус отметки о визите",
            "description": "Отметка о визите считается сделанной в точке, если агент находится в пределах этого "
            "расстояния от её метки. Более дальние отметки попадают в список «вне зоны». Действует для новых отметок.",
            "warning": "Подтверждённым визитом может стать только отметка в пределах этого радиуса, а из подтверждённых "
            "визитов складывается выполнение плана агента, от которого зависит множитель его комиссии.",
        },
    },
    "SALES_SHORT_VISIT_SECONDS": {
        "uz": {
            "label": "Eng qisqa haqiqiy tashrif",
            "description": "Qayd etilgandan keyin bundan tezroq tugagan tashrif tasdiqlangan tashrif hisoblanmaydi va "
            "savdo istisnolarida qisqa tashrif sifatida ko'rsatiladi.",
            "warning": "Agentning reja bajarilishiga faqat tasdiqlangan tashriflar kiradi, u esa komissiya "
            "koeffitsientini belgilaydi. O'zgarish ochiq maosh oyida allaqachon qilingan tashriflarni ham qayta "
            "baholaydi.",
        },
        "ru": {
            "label": "Минимальная длительность настоящего визита",
            "description": "Визит, завершённый быстрее этого времени после отметки, не считается подтверждённым и "
            "попадает в исключения продаж как короткий визит.",
            "warning": "В выполнение плана агента идут только подтверждённые визиты, а от него зависит множитель его "
            "комиссии. Изменение также пересчитывает визиты, уже сделанные в открытом месяце оплаты.",
        },
    },
    "SALES_VISIT_AUTO_ABANDON_HOURS": {
        "uz": {
            "label": "Unutilgan tashriflarni yopish muddati",
            "description": "Boshlanganidan beri shuncha vaqt ochiq turgan tashrifni har soatlik tekshiruv tashlab "
            "ketilgan deb yopadi. Maosh oyini oy tugaganidan keyin shu vaqt va yana bir soat o'tgach yopish mumkin.",
        },
        "ru": {
            "label": "Закрывать забытые визиты через",
            "description": "Визит, открытый дольше этого времени с начала, закрывается ежечасной проверкой как "
            "брошенный. Расчётный месяц можно закрыть через час после того, как это время прошло после конца месяца.",
        },
    },
    "SALES_STOCK_QTY_MAX": {
        "uz": {
            "label": "Zaxirani sanashdagi eng katta son",
            "description": "Agent savdo nuqtasidagi zaxirani sanaganda kirita oladigan eng katta son. Agent "
            "buyurtmasining har bir qatori ham shu bilan, yoki mahsulot bo'yicha buyurtma cheklovi kichikroq bo'lsa, "
            "o'shanisi bilan cheklanadi.",
        },
        "ru": {
            "label": "Наибольшее значение при подсчёте остатков",
            "description": "Наибольшее число, которое агент может ввести при подсчёте остатков в точке. Строки заказа "
            "агента тоже ограничены этим числом или лимитом на товар в заказе, если он меньше.",
        },
    },
    "SALES_AGENT_VISIT_LOCAL_HOUR": {
        "uz": {
            "label": "Rejalashtirilgan tashrif kuni boshlanadigan soat",
            "description": "Agent keyingi tashrif sanasini tanlaganda, tashrif o'sha kuni mahalliy vaqt bilan shu "
            "soatda (0-23) belgilanadi.",
        },
        "ru": {
            "label": "Час начала запланированного дня визита",
            "description": "Когда агент выбирает дату следующего визита, визит назначается на этот местный час (0-23) "
            "того дня.",
        },
    },
    "SALES_UNVISITED_ALERT_DAYS": {
        "uz": {
            "label": "Tashrif buyurilmagan savdo nuqtasi haqida ogohlantirish",
            "description": "Shuncha kun hech kim bormagan faol savdo nuqtasi agentning ertalabki xulosasida va savdo "
            "istisnolarida ko'rsatiladi.",
        },
        "ru": {
            "label": "Оповещение о непосещённой точке",
            "description": "Активная точка, которую никто не посещал столько дней, появляется в утренней сводке "
            "агента и в исключениях продаж.",
        },
    },
    "SALES_DIGEST_LOCAL_TIME": {
        "uz": {
            "label": "Agentlarning ertalabki xulosasi vaqti",
            "description": "Har bir savdo agenti xodimlar botida kunlik xulosani oladigan mahalliy vaqt. "
            "Rejalashtiruvchi o'zgarishni bir necha daqiqada qabul qiladi.",
        },
        "ru": {
            "label": "Время утренней сводки агентов",
            "description": "Местное время, когда каждый торговый агент получает сводку на день в боте сотрудников. "
            "Планировщик применяет изменение в течение нескольких минут.",
        },
    },
    "SALES_SUGGEST_SAFETY_FACTOR": {
        "uz": {
            "label": "Tavsiya etilgan buyurtma uchun zaxira koeffitsienti",
            "description": "Tavsiya etilgan buyurtma savdo nuqtasining tashrif oralig'i va yetkazib berish muddati "
            "davomidagi kunlik savdosini shu koeffitsientga ko'paytirib, qo'ldagi zaxirani ayirib hisoblanadi.",
        },
        "ru": {
            "label": "Коэффициент запаса для рекомендуемого заказа",
            "description": "Рекомендуемый заказ покрывает дневные продажи точки за интервал визитов плюс срок "
            "доставки, умноженные на этот коэффициент, за вычетом остатка в точке.",
        },
    },
    "SALES_DELIVERY_LEAD_DAYS": {
        "uz": {
            "label": "Yetkazib berish muddati",
            "description": "Agent buyurtmasidan uni yetkazib berishgacha bo'lgan kunlar. Tavsiya etilgan buyurtma bu "
            "qo'shimcha kunlarni ham qoplaydi, keyingi tashrif esa savdo nuqtasida mahsulot tugashidan shuncha kun "
            "oldin belgilanadi.",
        },
        "ru": {
            "label": "Срок доставки",
            "description": "Дней от заказа агента до доставки. Рекомендуемый заказ покрывает и эти дни, а следующий "
            "визит назначается за столько дней до того, как у точки ожидается окончание товара.",
        },
    },
    "SALES_RATE_HISTORY_DAYS": {
        "uz": {
            "label": "Kunlik savdo uchun olinadigan tarix",
            "description": "Savdo nuqtasining kunlik savdosini hisoblash uchun necha kunlik yetkazilgan buyurtmalar "
            "olinadi. Shuncha kundan keyin ham yetkazilmagan buyurtma endi yo'lda deb hisoblanmaydi.",
        },
        "ru": {
            "label": "История продаж для дневного расхода",
            "description": "За сколько дней берутся доставленные заказы, чтобы рассчитать дневные продажи точки. "
            "Заказ, не доставленный за это время, больше не считается находящимся в пути.",
        },
    },
    "SALES_CONFIRMATION_TTL_HOURS": {
        "uz": {
            "label": "Do'kon agent buyurtmasini tasdiqlashi uchun vaqt",
            "description": "Agent do'kon uchun bergan buyurtma haqida mijozlar botidagi savolga do'kon qancha vaqt "
            "ichida javob berishi mumkin. Bu vaqtda mahsulot band qilib turiladi, vaqt tugagach buyurtma tasdiqlanadi. "
            "O'zgarish faqat yangi buyurtmalarga qo'llanadi.",
        },
        "ru": {
            "label": "Время на подтверждение заказа агента магазином",
            "description": "Сколько времени у магазина есть, чтобы ответить на вопрос клиентского бота о заказе, "
            "который агент оформил для него. Всё это время товар зарезервирован, а по истечении срока заказ "
            "подтверждается. Изменение действует только для новых заказов.",
        },
    },
    "SALES_STAFF_APPROVAL_HOLD_HOURS": {
        "uz": {
            "label": "Menejer tasdig'ini kutayotgan buyurtmalar uchun band qilish",
            "description": "Menejer tasdig'i kerak bo'lgan agent buyurtmasining mahsuloti qancha vaqt band qilib "
            "turiladi. Bu qaror muddati emas, faqat mahsulotni band qilish: muddat tugagach ham buyurtma menejerni "
            "kutadi.",
        },
        "ru": {
            "label": "Резерв товара для заказов, ожидающих менеджера",
            "description": "Сколько времени товар заказа агента, которому нужно одобрение менеджера, остаётся "
            "зарезервированным. Это резерв товара, а не срок решения: после его окончания заказ всё равно ждёт "
            "менеджера.",
        },
    },
    "SALES_METRICS_MAX_RANGE_DAYS": {
        "uz": {
            "label": "Savdo hisobotining eng uzun davri",
            "description": "Tashriflar, agentlar va istisnolar bo'yicha savdo hisobotlari hamda yetkazib berish vaqti "
            "aniqligi hisoboti qabul qiladigan eng uzun sana oralig'i. Uzunroq oraliq rad etiladi, qisqartirilmaydi. "
            "Kamida 90, chunki savdo nuqtasi sahifasi oxirgi 90 kunlik tashriflarni so'raydi.",
        },
        "ru": {
            "label": "Наибольший период отчётов по продажам",
            "description": "Самый длинный диапазон дат, который принимают отчёты по визитам, агентам и исключениям "
            "продаж, а также отчёт о точности времени доставки. Более длинный диапазон отклоняется, а не обрезается. "
            "Не меньше 90, потому что страница точки запрашивает визиты за последние 90 дней.",
        },
    },
    "WORKING_WEEKDAYS": {
        "uz": {
            "label": "Savdo agentlarining ish kunlari",
            "description": "Savdo agentlarining maoshi va reja bajarilishi uchun ish kuni hisoblanadigan hafta "
            "kunlari, raqamlarda: 0 dushanba, 1 seshanba, 2 chorshanba, 3 payshanba, 4 juma, 5 shanba, 6 yakshanba. "
            "Agentning asosiy maoshi oydagi ish kunlaridan u ishlagan ulush uchun to'lanadi, reja bajarilishi esa "
            "faqat ish kunlarini hisoblaydi. Bayram kunlari maosh sahifasida har oy uchun belgilanadi va faqat ish "
            "kuniga to'g'ri kelishi mumkin.",
            "warning": "Ochiq maosh oyiga darhol ta'sir qiladi: uning taxminiy asosiy maoshi va reja bajarilishi "
            "(barcha hisobotlarda, o'tgan sanalar ham) yangi hafta bo'yicha qayta hisoblanadi. Tasdiqlangan yoki "
            "to'langan oylarning hisobotlari muzlatilgan paytdagi kalendarini saqlab qoladi. Yopilgan, lekin hali "
            "tasdiqlanmagan oy qayta muzlatilsa yangi haftani oladi: \"Hozir sinxronlash\" yoki uning bayram kunlari, "
            "to'lanmaydigan kunlari, ishga qabul sanalari, tuzatishlari yoki jarimalari o'zgartirilganda. "
            "Olib tashlangan hafta kuniga allaqachon belgilangan bayram yoki to'lanmaydigan kun endi hisobga "
            "olinmaydi, bunday bayramning belgisini esa o'sha oyning bayramlarini qayta saqlashdan oldin olib "
            "tashlash kerak.",
        },
        "ru": {
            "label": "Рабочие дни торговых агентов",
            "description": "Дни недели, которые считаются рабочими для оплаты торговых агентов и выполнения плана, "
            "числами: 0 понедельник, 1 вторник, 2 среда, 3 четверг, 4 пятница, 5 суббота, 6 воскресенье. Базовый "
            "оклад агента платится за долю отработанных рабочих дней месяца, а выполнение плана учитывает только "
            "рабочие дни. Праздники задаются на каждый месяц на странице оплаты и могут приходиться только на рабочий "
            "день.",
            "warning": "Действует сразу для открытого месяца оплаты: его расчётный оклад и выполнение плана (во всех "
            "отчётах, включая прошлые даты) пересчитываются по новой неделе. Расчётные листы утверждённых или "
            "оплаченных месяцев сохраняют календарь, с которым они были зафиксированы. Закрытый, но ещё не "
            "утверждённый месяц получает новую неделю при повторной фиксации: «Синхронизировать» или "
            "изменение его праздников, неоплачиваемых дней, дат работы, корректировок или штрафов. Праздник или "
            "неоплачиваемый день, уже отмеченный на убранный день недели, больше не учитывается, а с такого "
            "праздника нужно снять отметку, прежде чем снова сохранить праздники этого месяца.",
        },
    },
    "SALES_PAY_SYNC_LOOKBACK_DAYS": {
        "uz": {
            "label": "Komissiya hisob-kitobi tekshiradigan buyurtmalar yoshi",
            "description": "Shuncha kun ichida berilgan agent buyurtmalari komissiya hisob-kitobida qayta "
            "tekshiriladi va yakunlanguncha maosh hisobotida kutilayotgan deb ko'rsatiladi.",
            "warning": "Bu keyingi hisob-kitobda qaysi buyurtmalar komissiya berishi yoki yo'qotishini o'zgartiradi. "
            "Juda qisqa muddat kechikkan yetkazib berishlar va qaytarishlarni agentlar maoshidan chetda qoldiradi.",
        },
        "ru": {
            "label": "Возраст заказов агентов, проверяемых при расчёте комиссии",
            "description": "Заказы агентов, оформленные за это число дней, перепроверяются при расчёте комиссии и "
            "показываются в расчётном листе как ожидающие, пока не будут завершены.",
            "warning": "Это меняет, какие заказы принесут или потеряют комиссию при следующем расчёте. Слишком "
            "короткий срок оставит поздние доставки и возвраты вне оплаты агентов.",
        },
    },
    "SALES_PAY_SYNC_TOUCH_DAYS": {
        "uz": {
            "label": "Komissiya hisob-kitobi tekshiradigan yaqinda o'zgargan buyurtmalar",
            "description": "Shuncha kun ichida o'zgargan eskiroq agent buyurtmalari ham komissiya hisob-kitobida "
            "qayta tekshiriladi.",
        },
        "ru": {
            "label": "Недавно изменённые заказы, проверяемые при расчёте комиссии",
            "description": "Более старые заказы агентов, изменённые за это число дней, тоже перепроверяются при "
            "расчёте комиссии.",
        },
    },
    "SALES_PAY_ONDEMAND_SYNC_SECONDS": {
        "uz": {
            "label": "Daromadni yangilash oralig'i",
            "description": "Agent daromadini ochish komissiya ko'rsatkichlarini har bir agent uchun shuncha soniyada "
            "ko'pi bilan bir marta yangilaydi.",
        },
        "ru": {
            "label": "Интервал обновления заработка",
            "description": "При открытии заработка агента комиссионные данные обновляются не чаще одного раза за "
            "это число секунд для каждого агента.",
        },
    },
    "STOCK_TRANSFER_ALERT_HOURS": {
        "uz": {
            "label": "Javobsiz qolgan mashinadan mashinaga o'tkazma haqida ogohlantirish",
            "description": "Qabul qiluvchi haydovchi yuborilganidan keyin shuncha vaqt ichida javob bermagan ikki "
            "mashina orasidagi o'tkazma Slack'ga bir marta yuboriladi, ikkala haydovchiga esa xodimlar botida eslatma "
            "keladi. Tekshiruv qanchalik tez-tez ishlashi Tizim sozlamalarida.",
        },
        "ru": {
            "label": "Оповещение о передаче между машинами без ответа",
            "description": "Если принимающий водитель не ответил на передачу товара между двумя машинами за это "
            "время после отправки, в Slack один раз уходит сообщение, а оба водителя получают напоминание в боте "
            "сотрудников. Как часто идёт проверка, задаётся в настройках Системы.",
        },
    },
    "STOCK_UNANSWERED_DIGEST_HOURS": {
        "uz": {
            "label": "Haydovchining sanoq yoki yuklashga javob berish muddati",
            "description": "Haydovchi qayd etilganidan keyin shuncha vaqt ichida javob bermagan sanoq, yuklash, "
            "qaytarish yoki o'tkazma mashinadagi zaxira bo'yicha kunlik hisobotga kiritiladi. Shundan keyin menejer "
            "javobsiz sanoqning holatlarini haydovchining javobisiz ham hal qila oladi.",
            "warning": "Qisqaroq muddat menejerga haydovchi sanoqqa rozi yoki norozi ekanini aytishga ulgurmasidan "
            "kamomadni undan undirish imkonini beradi.",
        },
        "ru": {
            "label": "Срок ответа водителя на пересчёт или загрузку",
            "description": "Пересчёт, загрузка, возврат или передача, на которые водитель не ответил за это время "
            "после записи, попадают в ежедневную сводку по запасу в машинах. С этого момента менеджер может решать "
            "случаи по пересчёту без ответа водителя.",
            "warning": "Более короткий срок позволит менеджеру удержать недостачу с водителя раньше, чем тот успеет "
            "согласиться с пересчётом или оспорить его.",
        },
    },
    "VAN_COUNT_STALE_DAYS": {
        "uz": {
            "label": "Mashina sanog'i kechikdi deb hisoblanadigan muddat",
            "description": "Ichida aksessuarlar bor va shuncha kun davomida hech kim sanamagan mashina mashinadagi "
            "zaxira bo'yicha kunlik hisobotda ko'rsatiladi.",
        },
        "ru": {
            "label": "Пересчёт машины просрочен через",
            "description": "Машина с аксессуарами, которую никто не пересчитывал столько дней, попадает в ежедневную "
            "сводку по запасу в машинах.",
        },
    },
    "WAREHOUSE_COUNT_STALE_DAYS": {
        "uz": {
            "label": "Ombor sanog'i kechikdi deb hisoblanadigan muddat",
            "description": "Omborda aksessuarlar bo'lsa va uni shuncha kun davomida hech kim sanamagan bo'lsa, "
            "mashinadagi zaxira bo'yicha kunlik hisobot buni ko'rsatadi.",
        },
        "ru": {
            "label": "Пересчёт склада просрочен через",
            "description": "Если на складе есть аксессуары и его никто не пересчитывал столько дней, ежедневная "
            "сводка по запасу в машинах сообщает об этом.",
        },
    },
    "STOCK_CHARGE_DEADLINE_MONTHS": {
        "uz": {
            "label": "Mashinadagi kamomadni haydovchidan undirish muddati",
            "description": "Mashina sanog'ida aniqlangan kamomadni aniqlangan kundan boshlab shuncha kalendar oy "
            "ichida haydovchidan undirish mumkin. Muddat holat ochilganda belgilanadi, shuning uchun o'zgarish faqat "
            "yangi holatlarga taalluqli.",
            "warning": "Bu haydovchidan yetishmayotgan tovar uchun qancha vaqt undirish mumkinligini belgilaydi; "
            "muddat o'tgach, holat bo'yicha undirib bo'lmaydi. Oshirishdan oldin xodimdan kamomadni undirishning "
            "qonuniy muddatini tekshiring.",
        },
        "ru": {
            "label": "Срок удержания недостачи в машине с водителя",
            "description": "Недостачу, найденную при пересчёте машины, можно удержать с водителя в течение стольких "
            "календарных месяцев со дня её обнаружения. Срок фиксируется в случае при его открытии, поэтому "
            "изменение касается только новых случаев.",
            "warning": "Это решает, как долго с водителя можно удержать стоимость недостающего товара; после срока "
            "удержание по случаю невозможно. Перед увеличением проверьте установленный законом срок взыскания "
            "недостачи с работника.",
        },
    },
    "BASKET_ITEMS_MAX": {
        "uz": {
            "label": "To'lov menyusiga yuboriladigan savatdagi eng ko'p qatorlar",
            "description": "Har bir to'lov usullari menyusi (mijoz, operator, admin va savdo agenti) buyurtma "
            "qilinadigan savat bilan so'ralishi mumkin, shuning uchun faqat naqd pulga sotiladigan mahsulot bor savat "
            "faqat shu mahsulot ruxsat bergan usullarni taklif qiladi. Bundan ko'p qatorli savat rad etiladi. Ikki "
            "marta yozilgan mahsulot ikki qator hisoblanadi. Bitta buyurtmadagi eng ko'p mahsulot turidan kam "
            "bo'lmasligi kerak.",
        },
        "ru": {
            "label": "Максимум строк в корзине для меню оплаты",
            "description": "Любое меню способов оплаты (клиента, оператора, администратора и торгового агента) можно "
            "запросить с корзиной, которую собираются заказать, поэтому корзина с товаром только за наличные "
            "предлагает лишь способы, разрешённые для этого товара. Корзина с большим числом строк отклоняется. "
            "Товар, указанный дважды, считается двумя строками. Не может быть меньше максимума товаров в одном "
            "заказе.",
        },
    },
    "DRIVER_CASH_MISMATCH_WINDOW_DAYS": {
        "uz": {
            "label": "Naqd pul nomuvofiqligi takrorlanishini hisoblash davri",
            "description": "Haydovchining shuncha kun ichida boshlangan reyslaridan yetarlicha qismi naqd pul mos "
            "kelmasdan yakunlangan bo'lsa, uning reysiga 'takroriy nomuvofiqliklar' ogohlantirishi qo'yiladi. "
            "Ogohlantirish reysning naqd pul ko'rsatkichlari har safar yangilanganda qayta hisoblanadi. Shu "
            "reyslardagi qo'ldagi naqd pul uchun ogohlantirish va eskalatsiya chegaralari To'lovlar > "
            "Haydovchilardagi naqd pul bo'limida sozlanadi.",
        },
        "ru": {
            "label": "Период для повторяющихся расхождений по наличным",
            "description": "Рейс водителя получает предупреждение «повторяющиеся расхождения», если достаточно его "
            "рейсов, начатых за это число дней, завершились с несовпадением наличных. Предупреждение "
            "пересчитывается при каждом обновлении денежных показателей рейса. Суммы предупреждения и эскалации "
            "по наличным на руках на тех же рейсах настраиваются в разделе «Платежи» > «Наличные у водителей».",
        },
    },
    "DRIVER_CASH_MISMATCH_MIN_SESSIONS": {
        "uz": {
            "label": "Takroriy hisoblanadigan naqd pul nomuvofiqliklari soni",
            "description": "Nomuvofiqliklarni hisoblash davri ichida naqd pul mos kelmagan nechta reys haydovchi "
            "reysiga 'takroriy nomuvofiqliklar' ogohlantirishini beradi.",
        },
        "ru": {
            "label": "Сколько расхождений по наличным считаются повторяющимися",
            "description": "Сколько рейсов с несовпадением наличных в пределах периода повторяющихся расхождений "
            "дают рейсу водителя предупреждение «повторяющиеся расхождения».",
        },
    },
    "DRIVER_EXPENSE_DIGEST_AFTER_HOURS": {
        "uz": {
            "label": "Kundalik Slack ro'yxatidagi kutilayotgan xarajat so'rovlari",
            "description": "Haydovchining yuborilganidan buyon shuncha vaqt qaror kutayotgan xarajat so'rovi "
            "kutilayotgan so'rovlar haqidagi kundalik Slack xabarida ko'rsatiladi.",
        },
        "ru": {
            "label": "Ожидающие заявки на расходы в ежедневном списке Slack",
            "description": "Заявка водителя на расходы, которая ждёт решения столько времени после отправки, "
            "попадает в ежедневное сообщение Slack об ожидающих заявках.",
        },
    },
    "DRIVER_EXPENSE_DECIDED_SHOWN": {
        "uz": {
            "label": "Haydovchining «Mening xarajatlarim» ekranidagi yakunlangan so'rovlar",
            "description": "Xodimlar botining «Mening xarajatlarim» ekranida, barcha kutilayotgan so'rovlar ostida, "
            "haydovchi o'zining tasdiqlangan, rad etilgan yoki qaytarib olingan oxirgi nechta xarajat so'rovini "
            "ko'radi.",
        },
        "ru": {
            "label": "Завершённые заявки на экране водителя «Мои расходы»",
            "description": "Сколько своих последних одобренных, отклонённых или отозванных заявок на расходы "
            "водитель видит на экране «Мои расходы» в боте сотрудников, под всеми ожидающими заявками.",
        },
    },
    "DRIVER_EXPENSE_RECENT_CLOSED_TRIPS": {
        "uz": {
            "label": "So'rov bo'yicha qaror qabul qilishda ko'rsatiladigan oldingi reyslar",
            "description": "Menejer so'rov bo'yicha qaror qabul qilayotganda Haydovchi xarajatlari sahifasi "
            "haydovchining nechta oxirgi yakunlangan reysini naqd pul tekshiruvi natijasi bilan ko'rsatadi.",
        },
        "ru": {
            "label": "Прошлые рейсы при решении по заявке",
            "description": "Сколько последних завершённых рейсов водителя с результатом проверки наличных "
            "показывает страница «Расходы водителей», когда менеджер принимает решение по заявке.",
        },
    },
    "BOTTLE_SESSION_ENFORCEMENT_STRICT": {
        "uz": {
            "label": "Idish reyslarini qat'iy tekshirish",
            "description": "Yoqilgan: ochiq idish reysi bo'lmagan haydovchi qaytariladigan idishlar yoki "
            "hisoblanadigan suv bor yetkazib berishni «Tayinlangan» holatidan keyin (Olib ketildi, Yo'lda, Yetib keldi, Yetkazildi) "
            "o'tkaza olmaydi; xodimlar boti unga avval mashinani yuklashni aytadi. O'chirilgan: holat o'zgaradi, "
            "reys yo'qligi faqat jurnalga yoziladi.",
            "warning": "Yoqish haydovchilarni yo'l o'rtasida to'xtatib qo'yishi mumkin: haydovchi idishlarni yuklab, "
            "reys ochmaguncha har bir shunday manzil rad etiladi.",
        },
        "ru": {
            "label": "Строгая проверка рейсов с бутылями",
            "description": "Включено: водитель без открытого рейса с бутылями не может перевести доставку с "
            "возвратными бутылями или учитываемой водой дальше статуса «Назначена» (Забрал, В пути, Прибыл, "
            "Доставлено); бот сотрудников просит его сначала загрузить машину. Выключено: статус меняется, а "
            "отсутствие рейса только записывается в журнал.",
            "warning": "Включение может остановить водителей посреди маршрута: каждая такая точка отклоняется, пока "
            "водитель не загрузит бутыли и не откроет рейс.",
        },
    },
    "TRYOUT_RETURN_DUE_DAYS": {
        "uz": {
            "label": "Sinov buyurtmasi idishlarini qaytarish muddati",
            "description": "O'z qaytarish sanasi bo'lmagan sinov buyurtmasi mijozga topshirilganda, uning idishlari "
            "shuncha kundan keyin qaytarilishi kerak. Sana topshirilganda belgilanadi, shuning uchun o'zgarish faqat "
            "yangi topshiriqlarga taalluqli.",
        },
        "ru": {
            "label": "Срок возврата бутылей пробного заказа",
            "description": "Когда пробный заказ без собственной даты возврата передаётся клиенту, его бутыли должны "
            "вернуться через столько дней. Дата фиксируется при передаче, поэтому изменение касается только новых "
            "передач.",
        },
    },
    "TRYOUT_DUE_SOON_DAYS": {
        "uz": {
            "label": "Sinov buyurtmasi qaytarilishi «muddati yaqin» deb ko'rsatiladi",
            "description": "Idishlari shuncha kun ichida qaytarilishi kerak bo'lgan sinov buyurtmasi «Sinov "
            "buyurtmalari» sahifasida muddati yaqin deb ko'rsatiladi va «Muddati yaqin» jamiga qo'shiladi.",
        },
        "ru": {
            "label": "Когда возврат по пробному заказу помечается «скоро срок»",
            "description": "Пробный заказ, бутыли которого нужно вернуть в течение стольких дней, показывается на "
            "странице «Пробные заказы» как «скоро срок» и учитывается в итоге «Скоро срок».",
        },
    },
    "SALES_APPROVALS_SHOWN": {
        "uz": {
            "label": "Xodimlar botida ko'rsatiladigan faollashtirish so'rovlari",
            "description": "Xodimlar botining «Faollashtirish so'rovlari» ekrani faollashtirishni kutayotgan nechta "
            "savdo nuqtasini ro'yxatda ko'rsatadi, har biri alohida tugma. Ko'proq kutayotgan bo'lsa, ekran jami "
            "qanchadan nechtasini ko'rsatayotganini aytadi.",
        },
        "ru": {
            "label": "Заявки на активацию в боте сотрудников",
            "description": "Сколько точек, ожидающих активации, показывает экран «Заявки на активацию» в боте "
            "сотрудников, по кнопке на каждую. Если ожидают больше, экран сообщает, сколько показано из общего числа.",
        },
    },
    "SALES_STOCK_QTY_CHOICES": {
        "uz": {
            "label": "Zaxirani sanash va buyurtma miqdori tugmalari",
            "description": "Agent javondagi mahsulotni sanaganda va agent buyurtmasida miqdorni belgilaganda "
            "xodimlar boti tugma sifatida taklif qiladigan sonlar (u ekranda mahsulotning eng kam buyurtma miqdori "
            "ham taklif qilinadi). 0 dan boshlanadi, har bir son oldingisidan katta.",
        },
        "ru": {
            "label": "Кнопки подсчёта запаса и количества в заказе",
            "description": "Числа, которые бот сотрудников предлагает кнопками, когда агент считает товар на полке "
            "и когда задаёт количество в заказе агента (на этом экране также предлагается минимальный заказ товара). "
            "Начинается с 0, каждое число больше предыдущего.",
        },
    },
    "SALES_EMPTIES_QTY_CHOICES": {
        "uz": {
            "label": "Bo'sh idishlarni sanash tugmalari",
            "description": "Agent tashrif paytida savdo nuqtasidagi bo'sh qaytariladigan idishlarni sanaganda "
            "xodimlar boti tugma sifatida taklif qiladigan sonlar. 0 dan boshlanadi, har bir son oldingisidan katta.",
        },
        "ru": {
            "label": "Кнопки подсчёта пустых бутылей",
            "description": "Числа, которые бот сотрудников предлагает кнопками, когда агент на визите считает пустые "
            "возвратные бутыли точки. Начинается с 0, каждое число больше предыдущего.",
        },
    },
    "SALES_TRYOUT_QTY_CHOICES": {
        "uz": {
            "label": "Sinov buyurtmasi miqdori tugmalari",
            "description": "Agent sinov buyurtmasiga mahsulotdan nechta kirishini belgilaganda xodimlar boti tugma "
            "sifatida taklif qiladigan sonlar. 0 dan boshlanadi: 0 mahsulotni sinov buyurtmasidan olib tashlaydi.",
        },
        "ru": {
            "label": "Кнопки количества в пробном заказе",
            "description": "Числа, которые бот сотрудников предлагает кнопками, когда агент задаёт, сколько товара "
            "входит в пробный заказ. Начинается с 0: 0 убирает товар из пробного заказа.",
        },
    },
    "SALES_REPORT_DEFAULT_DAYS": {
        "uz": {
            "label": "Savdo hisobotining standart davri",
            "description": "«Tashriflar» sahifasi bugun bilan tugaydigan shuncha kun bilan ochiladi. Sanalarsiz "
            "so'ralgan savdo tashriflari, agentlar yoki istisnolar hisoboti ham shu kunlarni qamraydi.",
        },
        "ru": {
            "label": "Период отчёта по продажам по умолчанию",
            "description": "Страница «Визиты» открывается на столько дней, заканчивая сегодняшним. Отчёт по визитам, "
            "агентам или исключениям, запрошенный без дат, охватывает те же дни.",
        },
    },
    "SALES_OUTLET_VISITS_WINDOW_DAYS": {
        "uz": {
            "label": "Savdo nuqtasi tashriflari tarixi davri",
            "description": "«Savdo nuqtalari» sahifasidagi nuqtaning «Tashriflar» yorlig'i bugun bilan tugaydigan "
            "shuncha kun ichidagi nuqtaning oxirgi tashriflarini ko'rsatadi.",
        },
        "ru": {
            "label": "Период истории визитов точки",
            "description": "Вкладка «Визиты» точки на странице «Точки» показывает последние визиты точки за столько "
            "дней, заканчивая сегодняшним.",
        },
    },
    "SALES_PAY_LIST_SHOWN": {
        "uz": {
            "label": "Agent daromadida ko'rsatiladigan buyurtmalar va jarimalar",
            "description": "Xodimlar botidagi agent daromadi komissiya kutayotgan eng yangi buyurtmalardan va eng "
            "yangi jarimalardan nechtasini ro'yxatda ko'rsatadi. Kutilayotgan jami baribir barcha kutayotgan "
            "buyurtmalarni hisoblaydi.",
        },
        "ru": {
            "label": "Заказы и штрафы в заработке агента",
            "description": "Сколько самых новых заказов, ожидающих комиссии, и самых новых штрафов показывает "
            "заработок агента в боте сотрудников. Итог ожидания по-прежнему учитывает все ожидающие заказы.",
        },
    },
    "SALES_PAY_ADJUSTMENTS_SHOWN": {
        "uz": {
            "label": "Agent hisobotida ko'rsatiladigan tuzatish sabablari",
            "description": "Xodimlar botidagi agent hisobotida maosh tuzatishlarining nechta sababi to'liq "
            "yoziladi; qolganlari «va yana N ta» degan bitta qatorda sanaladi.",
        },
        "ru": {
            "label": "Причины корректировок в расчётном листе агента",
            "description": "Сколько причин корректировок оплаты расписывает расчётный лист агента в боте "
            "сотрудников; остальные считаются одной строкой «и ещё N».",
        },
    },
    "PRODUCT_DEFAULT_MAX_STOCK_LEVEL": {
        "uz": {
            "label": "Yangi mahsulot uchun to'ldiriladigan zaxira",
            "description": "Yangi mahsulotning to'liq zaxira darajasi sifatida yoziladi. Suv mahsuloti kamayib "
            "qolganda, menejerlarga kunlik qayta buyurtma tavsiyasi uning zaxirasini shu darajagacha qaytarish uchun "
            "yetarli miqdorni taklif qiladi. Avval qo'shilgan mahsulotlar o'z darajasini saqlaydi.",
        },
        "ru": {
            "label": "Запас, до которого пополнять новый товар",
            "description": "Записывается как полный уровень запаса нового товара. Когда запас воды подходит к концу, "
            "ежедневная рекомендация менеджерам по дозаказу предлагает столько, чтобы вернуть запас к этому уровню. "
            "Уже добавленные товары сохраняют свой уровень.",
        },
    },
}
