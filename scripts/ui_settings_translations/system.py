"""uz/ru copy of the Settings group `system` (English: the registry). See __init__.py for the shape."""

GROUP = {
    "uz": {
        "label": "Tizim",
        "description": "Rejalashtirilgan vazifalar vaqti, zaxira nusxalar va audit jurnalini saqlash muddati, "
        "jurnallash, tahliliy vazifalar, kesh muddati va admin panel sozlamalari.",
    },
    "ru": {
        "label": "Система",
        "description": "Время плановых задач, срок хранения резервных копий и журнала аудита, логирование, "
        "аналитические задачи, время жизни кэша и константы панели администратора.",
    },
}

LINKS = {}

SECTIONS = {
    "order_schedules": {"uz": "Buyurtmalar jadvali", "ru": "Расписание: заказы"},
    "payment_schedules": {"uz": "To'lovlar jadvali", "ru": "Расписание: платежи"},
    "delivery_schedules": {"uz": "Yetkazib berish jadvali", "ru": "Расписание: доставка"},
    "loyalty_schedules": {"uz": "Sodiqlik dasturi jadvali", "ru": "Расписание: программа лояльности"},
    "sales_and_staff_schedules": {
        "uz": "Savdo agentlari va xodimlar jadvali",
        "ru": "Расписание: торговые агенты и сотрудники",
    },
    "report_schedules": {"uz": "Hisobotlar jadvali", "ru": "Расписание: отчёты"},
    "cleanup_schedules": {"uz": "Tozalash jadvali", "ru": "Расписание: очистка"},
    "reminder_schedules": {"uz": "Mijozlarga eslatmalar jadvali", "ru": "Расписание: напоминания клиентам"},
    "inventory_schedules": {"uz": "Ombor va furgon zaxirasi jadvali", "ru": "Расписание: склад и запасы в машинах"},
    "backups": {"uz": "Zaxira nusxalar", "ru": "Резервные копии"},
    "system_schedules": {"uz": "Tizim nazorati jadvali", "ru": "Расписание: контроль системы"},
    "retention": {"uz": "Ma'lumotlarni saqlash muddati", "ru": "Срок хранения данных"},
    "monitoring": {"uz": "Tizim nazorati", "ru": "Мониторинг"},
    "logging": {"uz": "Jurnallash (loglar)", "ru": "Логирование"},
    "localisation": {"uz": "Til", "ru": "Язык"},
    "diagnostics": {"uz": "Diagnostika", "ru": "Диагностика"},
    "analytics": {"uz": "Tahlil va hisobotlar", "ru": "Аналитика и отчёты"},
    "caches": {"uz": "Kesh muddatlari", "ru": "Время жизни кэша"},
    "admin_panel": {"uz": "Admin panel", "ru": "Панель администратора"},
    "website": {"uz": "Veb-sayt", "ru": "Сайт"},
    "outbound_requests": {"uz": "Tashqi xizmatlar", "ru": "Внешние сервисы"},
}

SETTINGS = {
    "SCHEDULED_RELEASE_SWEEP_MINUTES": {
        "uz": {
            "label": "Rejalashtirilgan buyurtmalarni chiqarish tekshiruvi",
            "description": "Rejalashtiruvchi yetkazib berish kuni boshlangan, oldindan berilgan buyurtmalarni "
            "qanchalik tez-tez qidirib, ularni haydovchilarga chiqarishi.",
        },
        "ru": {
            "label": "Проверка выпуска запланированных заказов",
            "description": "Как часто планировщик ищет заказы на будущие даты, день доставки которых уже начался, и "
            "передаёт их водителям.",
        },
    },
    "SCHEDULE_SUBSCRIPTION_BILLING_TIME": {
        "uz": {
            "label": "Obuna buyurtmalarini yaratish vaqti",
            "description": "Yetkazib berish vaqti kelgan barcha obuna buyurtmalarini yaratadigan kundalik ishning "
            "boshlanish vaqti (Toshkent vaqti bilan).",
        },
        "ru": {
            "label": "Время создания заказов по подпискам",
            "description": "Время (по Ташкенту) ежедневного запуска, который создаёт все заказы по подпискам, у "
            "которых подошёл срок доставки.",
        },
    },
    "SCHEDULE_AUTO_CONFIRM_ORDERS_EVERY_MINUTES": {
        "uz": {
            "label": "Avtomatik tasdiqlash tekshiruvi",
            "description": "Rejalashtiruvchi avtomatik tasdiqlash muddatidan ortiq «Kutilmoqda» holatida qolgan "
            "buyurtmalarni qanchalik tez-tez tasdiqlashi. Savdo agenti do'kon uchun bergan buyurtmalar esa "
            "do'konning o'z tasdig'ini kutadi.",
        },
        "ru": {
            "label": "Проверка автоподтверждения",
            "description": "Как часто планировщик подтверждает заказы, которые пробыли в статусе «Ожидает» дольше "
            "срока автоподтверждения. Заказы, оформленные торговым агентом для магазина, ждут подтверждения самого "
            "магазина.",
        },
    },
    "SCHEDULE_PENDING_PAYMENT_RECONCILE_EVERY_MINUTES": {
        "uz": {
            "label": "Kutilayotgan to'lovlarni tekshirish",
            "description": "Rejalashtiruvchi hali kutilayotgan onlayn to'lovlar haqida to'lov tizimidan qanchalik "
            "tez-tez so'rashi va to'langan deb javob berilganlarini yakunlashi. U hech qachon to'lovni bekor "
            "qilmaydi.",
        },
        "ru": {
            "label": "Проверка ожидающих платежей",
            "description": "Как часто планировщик запрашивает у платёжной системы онлайн-платежи, которые ещё "
            "ожидают, и завершает те, что она называет оплаченными. Платежи он никогда не отменяет.",
        },
    },
    "SCHEDULE_PAYMENT_SIDE_EFFECTS_CRON": {
        "uz": {
            "label": "Yakunlangan to'lovlarni tiklash jadvali",
            "description": "Yakunlangan onlayn to'lovning yo'qolgan chekini yoki mijozga tasdiq xabarini qayta "
            "bajaradigan ishning cron jadvali (Toshkent vaqti bilan). Standart bo'yicha har 15 daqiqada :07, :22, "
            ":37 va :52 da, kutilayotgan to'lovlar tekshiruvidan alohida ishlaydi.",
        },
        "ru": {
            "label": "Расписание восстановления завершённых платежей",
            "description": "Cron-расписание (по Ташкенту) запуска, который заново выполняет потерянный чек или "
            "подтверждение клиенту по завершённому онлайн-платежу. По умолчанию — каждые 15 минут в :07, :22, :37 и "
            ":52, отдельно от проверки ожидающих платежей.",
        },
    },
    "SCHEDULE_OVERDUE_COD_SESSIONS_MINUTE": {
        "uz": {
            "label": "Muddati o'tgan naqd pul sessiyalarini tekshirish (soatning daqiqasi)",
            "description": "Har soatning qaysi daqiqasida haydovchilarning ogohlantirish muddatidan o'tgan naqd pul "
            "sessiyalari muddati o'tgan deb belgilanadi va menejerlarga xabar beriladi.",
        },
        "ru": {
            "label": "Проверка просроченных наличных сессий (минута часа)",
            "description": "Минута каждого часа, в которую наличные сессии водителей, вышедшие за срок "
            "предупреждения, отмечаются просроченными, а менеджеры получают уведомление.",
        },
    },
    "SCHEDULE_DELIVERY_DELAY_MONITOR_CRON": {
        "uz": {
            "label": "Kechikkan yetkazib berish ogohlantirishi jadvali",
            "description": "Taxminiy vaqtidan ancha kechikkan, jarayondagi yetkazib berishlar haqida adminlarni "
            "ogohlantiradigan tekshiruvning cron jadvali (Toshkent vaqti bilan). Standart bo'yicha 00:00 va 12:00 "
            "da ishlaydi.",
        },
        "ru": {
            "label": "Расписание оповещений о задержке доставки",
            "description": "Cron-расписание (по Ташкенту) проверки, которая оповещает администраторов о доставках в "
            "пути, сильно опаздывающих относительно оценки. По умолчанию — в 00:00 и 12:00.",
        },
    },
    "SCHEDULE_STRANDED_DELIVERY_MONITOR_EVERY_MINUTES": {
        "uz": {
            "label": "Tiqilib qolgan yetkazib berishlarni tekshirish",
            "description": "Rejalashtiruvchi haydovchiga biriktirilgan holda umumiy navbatga qaytgan yetkazib "
            "berishlarni qanchalik tez-tez qidirib, har biri uchun ogohlantirish yozishi.",
        },
        "ru": {
            "label": "Проверка зависших доставок",
            "description": "Как часто планировщик ищет доставки, вернувшиеся в общий пул, но всё ещё назначенные "
            "водителю, и записывает предупреждение по каждой.",
        },
    },
    "SCHEDULE_STALE_POOL_REENQUEUE_CRON": {
        "uz": {
            "label": "Biriktirilmagan yetkazib berishlarni qayta taklif qilish jadvali",
            "description": "Umumiy navbatda uzoq vaqt biriktirilmay qolgan yetkazib berishlarni avtomatik "
            "biriktirish uchun qayta taklif qiladigan ishning cron jadvali (Toshkent vaqti bilan). Standart "
            "bo'yicha har 10 daqiqada :05, :15 … :55 da, boshqa 10 daqiqalik ishlardan alohida ishlaydi.",
        },
        "ru": {
            "label": "Расписание повторного предложения неназначенных доставок",
            "description": "Cron-расписание (по Ташкенту) запуска, который снова предлагает для автоназначения "
            "доставки, долго остающиеся без водителя в общем пуле. По умолчанию — каждые 10 минут в :05, :15 … :55, "
            "отдельно от других 10-минутных задач.",
        },
    },
    "SCHEDULE_ETA_PLAN_RECOMPUTE_CRON": {
        "uz": {
            "label": "Yetkazib berish vaqti rejasini qayta hisoblash jadvali",
            "description": "Buyurtma o'zgarishlari ishga tushiradigan hisoblashlar orasida yetkazib berish vaqti "
            "rejasini qayta hisoblaydigan zaxira ishning cron jadvali (Toshkent vaqti bilan). Standart bo'yicha har "
            "10 daqiqada :03, :13 … :53 da ishlaydi. Vazifalar darhol bajariladigan ishlab chiqish muhitida u "
            "yagona ishga tushiruvchi.",
            "warning": "Har bir ishga tushirish pullik Google Routes so'rovini yuborishi mumkin: uni tez-tez "
            "ishlatish xarita xarajatini oshiradi.",
        },
        "ru": {
            "label": "Расписание пересчёта плана времени доставки",
            "description": "Cron-расписание (по Ташкенту) резервного запуска, который пересчитывает план времени "
            "доставки между пересчётами, вызванными изменениями заказов. По умолчанию — каждые 10 минут в :03, :13 "
            "… :53. В среде разработки, где задачи выполняются сразу, это единственный запуск.",
            "warning": "Каждый запуск может обращаться к Google Routes, который оплачивается за запрос: частые "
            "запуски увеличивают расходы на карты.",
        },
    },
    "SCHEDULE_ETA_MODEL_FIT_CRON": {
        "uz": {
            "label": "Yetkazib berish vaqti modelini moslash jadvali",
            "description": "Yetkazib berish vaqti modelini Yetkazib berish > Haftalik moslashuv o'qiydigan kunlar "
            "sozlamasidagi reja kunlari bo'yicha haftalik moslashning cron jadvali (Toshkent vaqti bilan). U dushanba kuni soat 05:00 da reja kuni yopilgandan keyin ishlashi "
            "kerak; standart qiymat — dushanba 05:30.",
        },
        "ru": {
            "label": "Расписание подгонки модели времени доставки",
            "description": "Cron-расписание (по Ташкенту) еженедельной подгонки модели времени доставки по дням плана "
            "из настройки «Доставка > Дней для еженедельной подстройки». Она должна запускаться после закрытия дня плана в 05:00 в понедельник; по умолчанию — "
            "понедельник 05:30.",
        },
    },
    "SCHEDULE_LOYALTY_POINTS_EXPIRY_TIME": {
        "uz": {
            "label": "Ballarni muddati o'tgan deb belgilash vaqti",
            "description": "Muddati o'tgan sodiqlik ballarini yo'qotadigan kundalik ishning boshlanish vaqti "
            "(Toshkent vaqti bilan).",
        },
        "ru": {
            "label": "Время сгорания баллов",
            "description": "Время (по Ташкенту) ежедневного запуска, который списывает баллы лояльности с истёкшим "
            "сроком.",
        },
    },
    "SCHEDULE_POINTS_EXPIRING_REMINDER_TIME": {
        "uz": {
            "label": "Ballar muddati tugashi haqida eslatma vaqti",
            "description": "Mijozlarga ballari tez orada kuyishini aytadigan kundalik ishning boshlanish vaqti "
            "(Toshkent vaqti bilan). U mijozlarga xabar yuboradi, shuning uchun 09:00 dan 17:59 gacha boshlanishi "
            "kerak.",
        },
        "ru": {
            "label": "Время напоминания о сгорании баллов",
            "description": "Время (по Ташкенту) ежедневного запуска, который сообщает клиентам, что их баллы скоро "
            "сгорят. Он отправляет сообщения клиентам, поэтому должен начинаться с 09:00 до 17:59.",
        },
    },
    "SCHEDULE_LOYALTY_TIERS_CRON": {
        "uz": {
            "label": "Sodiqlik darajalarini yangilash jadvali",
            "description": "Mijozlarning sodiqlik darajalarini qayta hisoblaydigan ishning cron jadvali (Toshkent "
            "vaqti bilan). Standart qiymat — har oyning 1-kuni soat 01:00.",
        },
        "ru": {
            "label": "Расписание обновления уровней лояльности",
            "description": "Cron-расписание (по Ташкенту) запуска, который пересчитывает уровни лояльности клиентов. "
            "По умолчанию — 1-го числа каждого месяца в 01:00.",
        },
    },
    "SCHEDULE_BIRTHDAY_BONUS_TIME": {
        "uz": {
            "label": "Tug'ilgan kun bonusi vaqti",
            "description": "Tug'ilgan kun bonus ballarini beradigan kundalik ishning boshlanish vaqti (Toshkent vaqti "
            "bilan).",
        },
        "ru": {
            "label": "Время бонусов ко дню рождения",
            "description": "Время (по Ташкенту) ежедневного запуска, который начисляет бонусные баллы ко дню "
            "рождения.",
        },
    },
    "SCHEDULE_REFERRAL_REWARDS_TIME": {
        "uz": {
            "label": "Taklif mukofotlari vaqti",
            "description": "Taklif qilingan mijozning birinchi buyurtmasi yetkazilgach taklif mukofotlarini "
            "beradigan kundalik ishning boshlanish vaqti (Toshkent vaqti bilan).",
        },
        "ru": {
            "label": "Время реферальных наград",
            "description": "Время (по Ташкенту) ежедневного запуска, который начисляет реферальные награды после "
            "доставки первого заказа приглашённого клиента.",
        },
    },
    "SCHEDULE_SURPRISE_REWARDS_TIME": {
        "uz": {
            "label": "Kutilmagan sovg'alar vaqti",
            "description": "Hozirgina tugagan ish kuni bo'yicha kutilmagan sovg'alarni ulashadigan kundalik ishning "
            "boshlanish vaqti (Toshkent vaqti bilan). Uni yarim tundan biroz keyin qoldiring.",
        },
        "ru": {
            "label": "Время сюрприз-наград",
            "description": "Время (по Ташкенту) ежедневного запуска, который распределяет сюрприз-награды за только "
            "что закончившийся рабочий день. Оставьте его вскоре после полуночи.",
        },
    },
    "SCHEDULE_DRIVER_EXPENSE_DIGEST_TIME": {
        "uz": {
            "label": "Haydovchi xarajatlari ro'yxati vaqti",
            "description": "Hali qaror kutayotgan haydovchi xarajat arizalarining Slack'dagi kundalik ro'yxati "
            "yuboriladigan vaqt (Toshkent vaqti bilan).",
        },
        "ru": {
            "label": "Время сводки расходов водителей",
            "description": "Время (по Ташкенту) ежедневного списка в Slack с заявками водителей на расходы, которые "
            "всё ещё ждут решения.",
        },
    },
    "SCHEDULE_AGENT_CONFIRMATION_EXPIRY_EVERY_MINUTES": {
        "uz": {
            "label": "Do'kon tasdig'i muddatini tekshirish",
            "description": "Rejalashtiruvchi savdo agenti bergan buyurtmalar bo'yicha do'kon javob bermagan tasdiq "
            "so'rovlarini qanchalik tez-tez yopib, o'sha buyurtmalarni tasdiqlashi.",
        },
        "ru": {
            "label": "Проверка истечения подтверждения магазином",
            "description": "Как часто планировщик закрывает запросы на подтверждение, на которые магазин не ответил, "
            "по заказам торгового агента, и подтверждает эти заказы.",
        },
    },
    "SCHEDULE_STALE_SALES_VISITS_MINUTE": {
        "uz": {
            "label": "Uzoq ochiq qolgan tashriflarni tekshirish (soatning daqiqasi)",
            "description": "Har soatning qaysi daqiqasida juda uzoq ochiq qolgan savdo tashriflari yopiladi, "
            "shunda agentning keyingi bosishi yangi tashrifni boshlaydi.",
        },
        "ru": {
            "label": "Проверка зависших визитов (минута часа)",
            "description": "Минута каждого часа, в которую закрываются слишком долго открытые торговые визиты, "
            "чтобы следующее нажатие агента начинало новый визит.",
        },
    },
    "SCHEDULE_SALES_OUTLET_RECOMPUTE_TIME": {
        "uz": {
            "label": "Savdo nuqtalari tashrif sanasini qayta hisoblash vaqti",
            "description": "Har bir savdo nuqtasiga keyingi tashrif qachon kerakligini qayta hisoblaydigan tungi "
            "ishning boshlanish vaqti (Toshkent vaqti bilan). U tungi savdo ishlarini boshlab beradi: undan keyin "
            "shu tartibda savdo nuqtasi bosqichlarini yangilash, kunlik reja surati va savdo ish haqini moslash "
            "keladi.",
        },
        "ru": {
            "label": "Время пересчёта дат визитов в точки",
            "description": "Время (по Ташкенту) ночного запуска, который пересчитывает, когда каждую точку нужно "
            "посетить в следующий раз. С него начинаются ночные задачи продаж: за ним в этом порядке идут "
            "обновление этапов точек, снимок дневного плана и сверка оплаты продаж.",
        },
    },
    "SCHEDULE_SALES_OUTLET_STAGES_TIME": {
        "uz": {
            "label": "Savdo nuqtasi bosqichlarini yangilash vaqti",
            "description": "Savdo nuqtalarini bosqichdan bosqichga o'tkazadigan tungi ishning boshlanish vaqti "
            "(Toshkent vaqti bilan). U tashrif sanasini qayta hisoblashdan keyin ishlashi kerak, shunda ikkalasi "
            "bir xil sanalarni qoldiradi.",
        },
        "ru": {
            "label": "Время обновления этапов точек",
            "description": "Время (по Ташкенту) ночного запуска, который переводит точки между этапами. Он должен "
            "идти после пересчёта дат визитов, чтобы оба оставляли одинаковые даты.",
        },
    },
    "SCHEDULE_SALES_DAY_PLAN_SNAPSHOT_TIME": {
        "uz": {
            "label": "Agentlarning kunlik reja surati vaqti",
            "description": "Har bir agentning shu kun uchun tashrif vaqti kelgan va muddati o'tgan savdo nuqtalari "
            "sonini saqlaydigan tungi ishning boshlanish vaqti (Toshkent vaqti bilan): reja va fakt shu reja bilan "
            "solishtiriladi. U savdo nuqtasi bosqichlarini yangilashdan keyin ishlashi kerak.",
        },
        "ru": {
            "label": "Время снимка дневного плана агентов",
            "description": "Время (по Ташкенту) ночного запуска, который сохраняет для каждого агента число точек к "
            "посещению и просроченных за день — план, с которым сравнивается факт. Он должен идти после обновления "
            "этапов точек.",
        },
    },
    "SCHEDULE_SALES_PAY_LEDGER_SYNC_TIME": {
        "uz": {
            "label": "Savdo ish haqini moslash vaqti",
            "description": "Kerak bo'lsa ish haqi oyini ochib, har bir agentning komissiya qatorlarini moslaydigan "
            "tungi ishning boshlanish vaqti (Toshkent vaqti bilan). U kunlik reja suratidan keyin ishlashi kerak: "
            "u bosqichlarni yangilash yozgan birinchi faollashtirish yozuvlarini o'qiydi.",
        },
        "ru": {
            "label": "Время сверки оплаты продаж",
            "description": "Время (по Ташкенту) ночного запуска, который при необходимости открывает месяц оплаты и "
            "сверяет строки комиссий каждого агента. Он должен идти после снимка дневного плана: он читает записи о "
            "первой активации, которые пишет обновление этапов.",
        },
    },
    "SCHEDULE_SALES_EXCEPTION_SUMMARY_TIME": {
        "uz": {
            "label": "Savdo istisnolari xulosasi vaqti",
            "description": "Har bir admin va menejerga o'tgan kunda nechta savdo istisnosi bo'lganini aytadigan "
            "ertalabki ilova ichidagi xabar vaqti (Toshkent vaqti bilan). Istisno bo'lmasa, hech narsa "
            "yuborilmaydi.",
        },
        "ru": {
            "label": "Время сводки исключений продаж",
            "description": "Время (по Ташкенту) утреннего сообщения в приложении, которое сообщает каждому "
            "администратору и менеджеру, сколько исключений продаж было за предыдущий день. Если их не было, "
            "ничего не отправляется.",
        },
    },
    "SCHEDULE_DAILY_ANALYTICS_REPORT_TIME": {
        "uz": {
            "label": "Kundalik tahliliy hisobot vaqti",
            "description": "Kundalik tahliliy hisobot vaqti (Toshkent vaqti bilan). Hisobot ishga tushishdan oldingi "
            "24 soatni qamraydi.",
        },
        "ru": {
            "label": "Время ежедневного аналитического отчёта",
            "description": "Время (по Ташкенту) ежедневного аналитического отчёта. Отчёт охватывает 24 часа до "
            "запуска.",
        },
    },
    "SCHEDULE_BUSINESS_KPI_MONITOR_TIME": {
        "uz": {
            "label": "Biznes ko'rsatkichlarini tekshirish vaqti",
            "description": "Bugungi buyurtmalar, tushum va yetkazib berilmaganlarni kechagi bilan solishtirib, keskin "
            "pasayishda adminlarni ogohlantiradigan kundalik tekshiruv vaqti (Toshkent vaqti bilan). Bugun deyarli "
            "tugashi uchun uni kechqurun kechroq qoldiring.",
        },
        "ru": {
            "label": "Время проверки бизнес-показателей",
            "description": "Время (по Ташкенту) ежедневной проверки, которая сравнивает сегодняшние заказы, выручку и "
            "неудачные доставки со вчерашними и оповещает администраторов о резком падении. Оставьте её поздно "
            "вечером, чтобы день почти закончился.",
        },
    },
    "SCHEDULE_NOTIFICATION_CLEANUP_CRON": {
        "uz": {
            "label": "Eski bildirishnomalarni tozalash jadvali",
            "description": "Eski bildirishnomalarni o'chiradigan ishning cron jadvali (Toshkent vaqti bilan). "
            "Standart qiymat — dushanba 02:00.",
        },
        "ru": {
            "label": "Расписание очистки старых уведомлений",
            "description": "Cron-расписание (по Ташкенту) запуска, который удаляет старые уведомления. По умолчанию — "
            "понедельник 02:00.",
        },
    },
    "SCHEDULE_ABANDONED_ORDERS_MINUTE": {
        "uz": {
            "label": "To'lanmagan onlayn buyurtmalarni bekor qilish tekshiruvi (soatning daqiqasi)",
            "description": "Har soatning shu daqiqasida to'lov muddati o'tgan to'lanmagan onlayn buyurtmalar "
            "bekor qilinadi. Naqd pulli buyurtmalar, pul to'langan buyurtmalar va haydovchi olgan "
            "buyurtmalar hech qachon bekor qilinmaydi.",
        },
        "ru": {
            "label": "Отмена неоплаченных онлайн-заказов (минута часа)",
            "description": "Минута каждого часа, в которую отменяются неоплаченные онлайн-заказы с истёкшим "
            "сроком оплаты. Заказы за наличные, заказы с внесёнными деньгами и заказы, которые "
            "уже у водителя, не отменяются никогда.",
        },
    },
    "SCHEDULE_ORDER_ANOMALY_MONITOR_MINUTE": {
        "uz": {
            "label": "G'ayrioddiy buyurtmalar tekshiruvi (soatning daqiqasi)",
            "description": "Har soatning shu daqiqasida oxirgi soatdagi buyurtmalar g'ayrioddiy holatlarga "
            "tekshiriladi (bitta mijozdan ko'p buyurtma, juda katta yoki bo'sh buyurtmalar); "
            "jiddiylari haqida adminlarga xabar beriladi.",
        },
        "ru": {
            "label": "Проверка необычных заказов (минута часа)",
            "description": "Минута каждого часа, в которую заказы за последний час проверяются на необычные "
            "признаки (много заказов от одного клиента, слишком большие или пустые заказы); о "
            "серьёзных случаях сообщается администраторам.",
        },
    },
    "SCHEDULE_NUDGES_MINUTE": {
        "uz": {
            "label": "Tugallanmagan ro'yxatdan o'tish va buyurtma eslatmalari (soatning daqiqasi)",
            "description": "Har soatning shu daqiqasida tugallanmagan ro'yxatdan o'tish, manzil yoki buyurtma "
            "rasmiylashtirish haqidagi eslatmalar tayyorlanadi va yuboriladi. Xabarlar faqat "
            "Toshkent vaqti bilan 09:00 dan 18:00 gacha yuboriladi; bu oraliqdan tashqaridagi "
            "ishga tushirishlar ularni faqat tayyorlaydi.",
        },
        "ru": {
            "label": "Напоминания о незавершённой регистрации и оформлении заказа (минута часа)",
            "description": "Минута каждого часа, в которую готовятся и отправляются напоминания о незавершённой "
            "регистрации, адресе или оформлении заказа. Сообщения уходят только с 09:00 до 18:00 "
            "по Ташкенту; запуски вне этого окна только готовят их.",
        },
    },
    "SCHEDULE_ROUTE_OPTIMIZATION_TIME": {
        "uz": {
            "label": "Ertalabki marshrutni optimallashtirish vaqti",
            "description": "Har bir haydovchining kunlik manzillari tartibini qayta tuzadigan va manzili "
            "qolmagan haydovchining saqlangan marshrutini tozalaydigan kundalik ishning vaqti "
            "(Toshkent vaqti bilan).",
        },
        "ru": {
            "label": "Время утренней оптимизации маршрутов",
            "description": "Время (по Ташкенту) ежедневного запуска, который заново упорядочивает остановки "
            "каждого водителя на день и очищает сохранённый маршрут водителя, у которого не "
            "осталось остановок.",
        },
    },
    "SCHEDULE_TRYOUT_REMINDERS_TIME": {
        "uz": {
            "label": "Sinov idishlarini qaytarish tekshiruvi vaqti",
            "description": "Qaytarish muddati yaqinlashgan yoki o'tib ketgan sinov idishlarini sanab, sonini "
            "jurnalga yozadigan kundalik tekshiruv vaqti (Toshkent vaqti bilan). Mijozlarga hech "
            "narsa yuborilmaydi.",
        },
        "ru": {
            "label": "Время проверки возврата пробных бутылей",
            "description": "Время (по Ташкенту) ежедневной проверки, которая считает пробные бутыли с близким "
            "или просроченным сроком возврата и пишет их число в журнал. Клиентам ничего не "
            "отправляется.",
        },
    },
    "SCHEDULE_WEEKLY_BUSINESS_REPORT_CRON": {
        "uz": {
            "label": "Haftalik biznes hisoboti jadvali",
            "description": "Adminlarga elektron pochta orqali yuboriladigan haftalik biznes hisobotining cron "
            "jadvali (Toshkent vaqti bilan). Standart qiymat — dushanba 08:00.",
        },
        "ru": {
            "label": "Расписание еженедельного бизнес-отчёта",
            "description": "Cron-расписание (по Ташкенту) еженедельного бизнес-отчёта, который отправляется "
            "администраторам по почте. По умолчанию — понедельник 08:00.",
        },
    },
    "SCHEDULE_WEEKLY_AGENT_REPORT_CRON": {
        "uz": {
            "label": "Savdo agentlari haftalik hisoboti jadvali",
            "description": "Adminlar va menejerlarga elektron pochta orqali yuboriladigan savdo agentlari "
            "haftalik hisobotining cron jadvali (Toshkent vaqti bilan). U har doim o'tgan "
            "dushanbadan yakshanbagacha bo'lgan haftani qamraydi. Standart qiymat — dushanba "
            "08:10, biznes hisobotidan alohida.",
        },
        "ru": {
            "label": "Расписание еженедельного отчёта по торговым агентам",
            "description": "Cron-расписание (по Ташкенту) еженедельного отчёта по торговым агентам, который "
            "отправляется администраторам и менеджерам по почте. Он всегда охватывает прошлую "
            "неделю с понедельника по воскресенье. По умолчанию — понедельник 08:10, отдельно от "
            "бизнес-отчёта.",
        },
    },
    "SCHEDULE_DEMAND_FORECAST_CRON": {
        "uz": {
            "label": "Haftalik talab prognozi jadvali",
            "description": "Zaxirani rejalashtirish uchun adminlarga elektron pochta orqali yuboriladigan "
            "haftalik buyurtmalar talabi prognozining cron jadvali (Toshkent vaqti bilan). "
            "Standart qiymat — dushanba 08:30.",
        },
        "ru": {
            "label": "Расписание еженедельного прогноза спроса",
            "description": "Cron-расписание (по Ташкенту) еженедельного прогноза спроса на заказы, который "
            "отправляется администраторам по почте для планирования запасов. По умолчанию — "
            "понедельник 08:30.",
        },
    },
    "SCHEDULE_INVENTORY_REPORT_TIME": {
        "uz": {
            "label": "Kundalik ombor hisoboti vaqti",
            "description": "Kam qolgan, tugagan mahsulotlar va umumiy zaxira qiymati haqida adminlarga elektron "
            "pochta orqali yuboriladigan kundalik hisobot vaqti (Toshkent vaqti bilan).",
        },
        "ru": {
            "label": "Время ежедневного отчёта по складу",
            "description": "Время (по Ташкенту) ежедневного отчёта о заканчивающихся и закончившихся товарах и "
            "общей стоимости запасов, который отправляется администраторам по почте.",
        },
    },
    "SCHEDULE_AUTO_REORDER_TIME": {
        "uz": {
            "label": "Qayta buyurtma takliflari vaqti",
            "description": "Minimal zaxiradan kam qolgan mahsulotlarni qayta buyurtma qilishni taklif qiladigan "
            "kundalik xat vaqti (Toshkent vaqti bilan). U hech qanday buyurtma bermaydi. Ikkalasi "
            "ham ertalabki bir xil zaxirani ko'rsatishi uchun uni kundalik ombor hisobotidan sal "
            "keyin qoldiring.",
        },
        "ru": {
            "label": "Время предложений по дозаказу",
            "description": "Время (по Ташкенту) ежедневного письма с предложениями дозаказать товары, которых "
            "меньше минимального запаса. Само оно ничего не заказывает. Оставьте его сразу после "
            "ежедневного отчёта по складу, чтобы оба описывали одни и те же утренние остатки.",
        },
    },
    "SCHEDULE_VAN_STOCK_TRANSFER_ALERTS_EVERY_MINUTES": {
        "uz": {
            "label": "Javobsiz furgon o'tkazmalari tekshiruvi",
            "description": "Rejalashtiruvchi uzoq vaqt javobsiz qolgan furgondan furgonga o'tkazmalarni "
            "qanchalik tez-tez qidirib, Slack'ga bir marta xabar berishi va ikkala haydovchiga "
            "eslatishi.",
        },
        "ru": {
            "label": "Проверка неотвеченных передач между машинами",
            "description": "Как часто планировщик ищет передачи из машины в машину, на которые долго нет ответа, "
            "один раз сообщает о них в Slack и напоминает обоим водителям.",
        },
    },
    "SCHEDULE_VAN_STOCK_DIGEST_TIME": {
        "uz": {
            "label": "Furgon zaxirasi kundalik xulosasi vaqti",
            "description": "Oldingi kundagi furgon zaxirasi hodisalarining Slack'ga yuboriladigan kundalik "
            "xulosasi vaqti (Toshkent vaqti bilan). Ko'rsatadigan narsa bo'lmasa, hech narsa "
            "yuborilmaydi.",
        },
        "ru": {
            "label": "Время ежедневной сводки по запасам в машинах",
            "description": "Время (по Ташкенту) ежедневной сводки в Slack о событиях с запасами в машинах за "
            "прошлый день. Если показывать нечего, ничего не публикуется.",
        },
    },
    "SCHEDULE_VAN_STOCK_INTEGRITY_TIME": {
        "uz": {
            "label": "Furgon zaxirasi daftarini tekshirish vaqti",
            "description": "Furgon zaxirasi daftari mos kelmaydigan mahsulotlarni Slack'ga yuboradigan tungi "
            "tekshiruv vaqti (Toshkent vaqti bilan). U hech narsani o'zgartirmaydi.",
        },
        "ru": {
            "label": "Время проверки учёта запасов в машинах",
            "description": "Время (по Ташкенту) ночной проверки, которая публикует в Slack товары, по которым "
            "учёт запасов в машинах не сходится. Она ничего не меняет.",
        },
    },
    "SCHEDULE_DATABASE_BACKUP_TIME": {
        "uz": {
            "label": "Ma'lumotlar bazasini zaxiralash vaqti",
            "description": "Ma'lumotlar bazasining tungi zaxira nusxasi (va uning tashqi nusxasi) vaqti "
            "(Toshkent vaqti bilan). Uni har kuni va kam yuklamali vaqtda qoldiring: oxirgi "
            "muvaffaqiyatli nusxa 26 soatdan eski bo'lsa, DatabaseBackupStale ogohlantirishi "
            "ishga tushadi.",
        },
        "ru": {
            "label": "Время резервного копирования базы данных",
            "description": "Время (по Ташкенту) ночного резервного копирования базы данных (и её внешней копии). "
            "Оставьте его ежедневным и в часы низкой нагрузки: оповещение DatabaseBackupStale "
            "срабатывает, если последней удачной копии больше 26 часов.",
        },
    },
    "SCHEDULE_UPLOADS_BACKUP_CRON": {
        "uz": {
            "label": "Yuklangan fayllarni zaxiralash jadvali",
            "description": "Yuklangan fayllar (rasmlar, cheklar) zaxira nusxasining cron jadvali (Toshkent vaqti "
            "bilan). Standart qiymat — yakshanba 03:00. Oxirgi muvaffaqiyatli nusxa 8 kundan eski "
            "bo'lsa, UploadsBackupStale ogohlantirishi ishga tushadi, shuning uchun uni kamida "
            "haftada bir marta ishlating.",
        },
        "ru": {
            "label": "Расписание резервного копирования загруженных файлов",
            "description": "Cron-расписание (по Ташкенту) резервного копирования загруженных файлов (фото, "
            "чеки). По умолчанию — воскресенье 03:00. Оповещение UploadsBackupStale срабатывает, "
            "если последней удачной копии больше 8 дней, поэтому запускайте его не реже раза в "
            "неделю.",
        },
    },
    "SCHEDULE_CELERY_HEARTBEAT_EVERY_MINUTES": {
        "uz": {
            "label": "Fon vazifalari yurak urishi",
            "description": "Rejalashtiruvchi fon vazifalari boshidan oxirigacha ishlayotganini isbotlaydigan "
            "yurak urishi vazifasini qanchalik tez-tez yuborishi.",
            "warning": "Worker holat tekshiruvi va CeleryHeartbeatStale ogohlantirishi 15 daqiqadan yangi yurak "
            "urishini kutadi: uzunroq oraliq worker'ni nosoz ko'rsatadi.",
        },
        "ru": {
            "label": "Пульс фоновых задач",
            "description": "Как часто планировщик отправляет задачу-пульс, которая подтверждает, что фоновые "
            "задачи выполняются от начала до конца.",
            "warning": "Проверка здоровья воркера и оповещение CeleryHeartbeatStale ждут пульс не старше 15 "
            "минут: более длинный интервал делает воркер «нездоровым».",
        },
    },
    "SCHEDULE_PRICE_CHANGE_TICK_EVERY_MINUTES": {
        "uz": {
            "label": "Narx o'zgarishi tekshiruvi",
            "description": "Rejalashtiruvchi boshlanish vaqti o'tgan e'lon qilingan narx o'zgarishlarini "
            "qanchalik tez-tez qo'llashi, ya'ni o'zgarish Toshkent vaqti bilan 00:00 dan keyin "
            "shuncha daqiqa ichida kuchga kiradi. Ko'pi bilan 10: vaqti kelgan o'zgarish 10 "
            "daqiqadan keyin ham qo'llanmagan bo'lsa, PriceChangeSwitchLate ogohlantirishi ishga "
            "tushadi.",
        },
        "ru": {
            "label": "Проверка смены цен",
            "description": "Как часто планировщик применяет объявленные смены цен, время начала которых уже "
            "наступило, то есть смена вступает в силу в пределах стольких минут после 00:00 по "
            "Ташкенту. Не больше 10: оповещение PriceChangeSwitchLate срабатывает, если "
            "наступившая смена не применена через 10 минут.",
        },
    },
    "SCHEDULE_CUSTOMER_LINK_INVARIANTS_TIME": {
        "uz": {
            "label": "Bog'langan mijozlarni tekshirish vaqti",
            "description": "Bog'langan mijozlarning balanslari va bog'lanishlarini faqat o'qib tekshiradigan "
            "tungi ish vaqti (Toshkent vaqti bilan). Topilganini jurnalga yozadi va hech narsani "
            "o'zgartirmaydi.",
        },
        "ru": {
            "label": "Время проверки связанных клиентов",
            "description": "Время (по Ташкенту) ночной проверки (только чтение) балансов и связей связанных "
            "клиентов. Она пишет найденное в журнал и ничего не меняет.",
        },
    },
    "SCHEDULE_PAYMENT_RECORDS_CLEANUP_CRON": {
        "uz": {
            "label": "Eski to'lov yozuvlarini tozalash jadvali",
            "description": "Eski to'lov tranzaksiyasi yozuvlarini o'chiradigan ishning cron jadvali (Toshkent "
            "vaqti bilan). Standart qiymat — yakshanba 03:20.",
        },
        "ru": {
            "label": "Расписание очистки старых записей о платежах",
            "description": "Cron-расписание (по Ташкенту) запуска, который удаляет старые записи о платёжных "
            "транзакциях. По умолчанию — воскресенье 03:20.",
        },
    },
    "SCHEDULE_AUDIT_LOG_CLEANUP_CRON": {
        "uz": {
            "label": "Audit jurnalini tozalash jadvali",
            "description": "Audit jurnalining saqlash muddatidan eski yozuvlarini o'chiradigan ishning cron "
            "jadvali (Toshkent vaqti bilan). Standart qiymat — yakshanba 03:00.",
        },
        "ru": {
            "label": "Расписание очистки журнала аудита",
            "description": "Cron-расписание (по Ташкенту) запуска, который удаляет записи журнала аудита старше "
            "срока его хранения. По умолчанию — воскресенье 03:00.",
        },
    },
    "SCHEDULE_AUDIT_LOG_STATS_CRON": {
        "uz": {
            "label": "Audit jurnali statistikasi jadvali",
            "description": "Audit jurnali hajmi haqidagi faqat o'qiladigan hisobotning cron jadvali (Toshkent "
            "vaqti bilan). Qisqartirilgan jadvalni ko'rsatishi uchun uni audit jurnalini "
            "tozalashdan keyin ishlating. Standart qiymat — yakshanba 03:30.",
        },
        "ru": {
            "label": "Расписание статистики журнала аудита",
            "description": "Cron-расписание (по Ташкенту) отчёта о размере журнала аудита (только чтение). "
            "Запускайте его после очистки журнала аудита, чтобы он показывал уже очищенную "
            "таблицу. По умолчанию — воскресенье 03:30.",
        },
    },
    "SCHEDULE_ORPHANED_DATA_CLEANUP_TIME": {
        "uz": {
            "label": "Egasiz ma'lumotlarni tozalash vaqti",
            "description": "O'chirilgan foydalanuvchilarning seanslarini hamda muddati o'tgan parolni tiklash va "
            "tasdiqlash tokenlarini o'chiradigan kundalik ish vaqti (Toshkent vaqti bilan).",
        },
        "ru": {
            "label": "Время очистки «осиротевших» данных",
            "description": "Время (по Ташкенту) ежедневного запуска, который удаляет сеансы удалённых "
            "пользователей и просроченные токены сброса пароля и подтверждения.",
        },
    },
    "SCHEDULE_INACTIVE_USERS_CLEANUP_CRON": {
        "uz": {
            "label": "Faol bo'lmagan foydalanuvchilarni tozalash jadvali",
            "description": "Xavfsizlik > Hisoblarni nofaol qilish muddati sozlamasidagi muddat davomida tizimga "
            "kirmagan foydalanuvchilarni nofaol deb belgilab, seanslarini yakunlaydigan ishning cron jadvali (Toshkent "
            "vaqti bilan). Standart qiymat — yakshanba 03:45.",
        },
        "ru": {
            "label": "Расписание очистки неактивных пользователей",
            "description": "Cron-расписание (по Ташкенту) запуска, который помечает неактивными пользователей, "
            "не входивших в течение срока из настройки «Безопасность > Делать аккаунты неактивными через», и "
            "завершает их сеансы. По умолчанию — воскресенье 03:45.",
        },
    },
    "SCHEDULE_EXPIRED_SESSIONS_CLEANUP_TIME": {
        "uz": {
            "label": "Muddati o'tgan seanslarni tozalash vaqti",
            "description": "Muddati o'tgan kirish seanslarini o'chiradigan kundalik ish vaqti (Toshkent vaqti "
            "bilan).",
        },
        "ru": {
            "label": "Время очистки просроченных сеансов",
            "description": "Время (по Ташкенту) ежедневного запуска, который удаляет просроченные сеансы входа.",
        },
    },
    "SCHEDULE_SESSION_HEALTH_CHECK_TIME": {
        "uz": {
            "label": "Seanslar tozalanishini tekshirish vaqti",
            "description": "Seanslarni tozalash ishlaridan keyin nima qolganini faqat o'qib tekshiradigan "
            "kundalik ish vaqti (Toshkent vaqti bilan). Yangi holatni ko'rsatishi uchun uni "
            "muddati o'tgan seanslarni tozalashdan keyin qoldiring.",
        },
        "ru": {
            "label": "Время проверки очистки сеансов",
            "description": "Время (по Ташкенту) ежедневной проверки (только чтение) того, что осталось после "
            "очистки сеансов. Оставьте её после очистки просроченных сеансов, чтобы она "
            "показывала свежую картину.",
        },
    },
    "SCHEDULE_INVENTORY_RESERVATION_CLEANUP_TIME": {
        "uz": {
            "label": "Muddati o'tgan zaxira bronlarini tozalash vaqti",
            "description": "O'z-o'zidan tugamagan mahsulot bronlarini tozalaydigan kundalik zaxira ish vaqti "
            "(Toshkent vaqti bilan).",
        },
        "ru": {
            "label": "Время очистки просроченных резервов товара",
            "description": "Время (по Ташкенту) ежедневного страховочного запуска, который снимает резервы "
            "товара, не истёкшие сами.",
        },
    },
    "SCHEDULE_NUDGE_REASONS_PURGE_TIME": {
        "uz": {
            "label": "Eski «Sizni nima to'xtatdi?» javoblarini tozalash vaqti",
            "description": "Mijozlarning «Sizni nima to'xtatdi?» savoliga bergan javoblarini saqlash muddati "
            "o'tgach o'chiradigan kundalik ish vaqti (Toshkent vaqti bilan).",
        },
        "ru": {
            "label": "Время очистки старых ответов «Что вас остановило?»",
            "description": "Время (по Ташкенту) ежедневного запуска, который удаляет ответы клиентов на вопрос "
            "«Что вас остановило?», когда истекает срок их хранения.",
        },
    },
    "AUDIT_LOG_RETENTION_DAYS": {
        "uz": {
            "label": "Audit jurnalini saqlash muddati",
            "description": "Audit jurnali yozuvlari qancha saqlanadi. Haftalik audit jurnalini tozalash undan "
            "eskilarini o'chiradi.",
        },
        "ru": {
            "label": "Срок хранения журнала аудита",
            "description": "Сколько хранятся записи журнала аудита. Еженедельная очистка журнала аудита удаляет "
            "более старые.",
        },
    },
    "AUDIT_LOG_BATCH_SIZE": {
        "uz": {
            "label": "Audit jurnalini tozalash partiyasi hajmi",
            "description": "Haftalik tozalash bitta ma'lumotlar bazasi tranzaksiyasida nechta audit jurnali "
            "yozuvini o'chiradi.",
        },
        "ru": {
            "label": "Размер пакета очистки журнала аудита",
            "description": "Сколько записей журнала аудита еженедельная очистка удаляет за одну транзакцию базы "
            "данных.",
        },
    },
    "AUDIT_LOG_PRESERVE_CRITICAL": {
        "uz": {
            "label": "Muhim audit hodisalarini saqlash",
            "description": "Yoqilgan bo'lsa, audit jurnalini tozalash muhim xavfsizlik hodisalarini yoshidan "
            "qat'i nazar saqlab qoladi.",
            "warning": "O'chirilsa, tozalash muhim xavfsizlik hodisalarini ham boshqalar bilan birga o'chiradi.",
        },
        "ru": {
            "label": "Сохранять критические события аудита",
            "description": "Если включено, очистка журнала аудита сохраняет критические события безопасности "
            "независимо от их возраста.",
            "warning": "Если выключить, очистка удалит критические события безопасности вместе с остальными.",
        },
    },
    "NOTIFICATION_RETENTION_DAYS": {
        "uz": {
            "label": "Bildirishnomalar tarixini saqlash muddati",
            "description": "Bildirishnoma yozuvlari (mijozlar va xodimlarga yuborilgan xabarlar) qancha saqlanadi. "
            "Haftalik bildirishnomalarni tozalash undan eskilarini o'chiradi.",
        },
        "ru": {
            "label": "Срок хранения истории уведомлений",
            "description": "Сколько хранятся записи уведомлений (сообщения, отправленные клиентам и сотрудникам). "
            "Еженедельная очистка уведомлений удаляет более старые.",
        },
    },
    "PAYMENT_TRANSACTION_RETENTION_DAYS": {
        "uz": {
            "label": "To'lov tranzaksiyalari jurnalini saqlash muddati",
            "description": "To'lov tranzaksiyalari jurnali (har bir to'lov, qaytarish va to'lov tizimi javobi) "
            "qancha saqlanadi. Haftalik to'lov yozuvlarini tozalash undan eski yozuvlarni o'chiradi; to'lovlarning "
            "o'zi hech qachon o'chirilmaydi.",
            "warning": "Qisqaroq muddat qaytarishlar va nizolar tekshiriladigan to'lovlar izini o'chiradi. Avval "
            "moliya va soliq hujjatlarini saqlash qoidalarini tekshiring.",
        },
        "ru": {
            "label": "Срок хранения журнала платёжных транзакций",
            "description": "Сколько хранится журнал платёжных транзакций (каждое списание, возврат и ответ "
            "платёжной системы). Еженедельная очистка платёжных записей удаляет более старые записи; сами платежи "
            "никогда не удаляются.",
            "warning": "Более короткий срок удалит платёжный след, по которому проверяют возвраты и споры. Сначала "
            "сверьтесь с правилами хранения финансовых и налоговых документов.",
        },
    },
    "BACKUP_LOCAL_RETENTION_DAYS": {
        "uz": {
            "label": "Serverdagi zaxira nusxalarni saqlash muddati",
            "description": "Ma'lumotlar bazasi va yuklangan fayllar zaxira nusxalari serverning o'z diskida qancha "
            "saqlanadi. Har bir zaxiralash undan eski mahalliy nusxalarni o'chiradi. «Zaxira eskirgan» "
            "ogohlantirishlari eng yangi nusxa qanchalik yangi ekanini kuzatadi, eskilari qancha saqlanishini emas.",
        },
        "ru": {
            "label": "Срок хранения резервных копий на сервере",
            "description": "Сколько резервные копии базы данных и загруженных файлов хранятся на диске самого "
            "сервера. Каждый запуск резервного копирования удаляет более старые локальные копии. Оповещения "
            "«резервная копия устарела» следят за свежестью последней копии, а не за сроком хранения старых.",
        },
    },
    "BACKUP_OFFSITE_RETENTION_DAYS_DB": {
        "uz": {
            "label": "Google Drive'dagi ma'lumotlar bazasi nusxalarini saqlash muddati",
            "description": "Ma'lumotlar bazasining zaxira nusxalari Google Drive'da qancha saqlanadi. Har kechagi "
            "zaxiralash undan eski nusxalarni o'chiradi; Google Drive o'zi hech narsani o'chirmaydi, shuning uchun u "
            "yerdagi yagona tozalash shu.",
        },
        "ru": {
            "label": "Срок хранения копий базы данных на Google Drive",
            "description": "Сколько резервные копии базы данных хранятся на Google Drive. Каждое ночное резервное "
            "копирование удаляет более старые копии; сам Google Drive ничего не удаляет, поэтому это единственная "
            "очистка там.",
        },
    },
    "BACKUP_OFFSITE_RETENTION_DAYS_UPLOADS": {
        "uz": {
            "label": "Google Drive'dagi yuklangan fayllar nusxalarini saqlash muddati",
            "description": "Yuklangan fayllar (mahsulot rasmlari, tashrif suratlari, ilovalar) zaxira nusxalari "
            "Google Drive'da qancha saqlanadi. Har haftalik fayllar zaxirasi undan eski nusxalarni o'chiradi.",
        },
        "ru": {
            "label": "Срок хранения копий загруженных файлов на Google Drive",
            "description": "Сколько резервные копии загруженных файлов (фото товаров, фото визитов, вложения) "
            "хранятся на Google Drive. Каждое еженедельное копирование файлов удаляет более старые копии.",
        },
    },
    "SCHEDULED_RELEASE_LATE_WARNING_MINUTES": {
        "uz": {
            "label": "Rejalashtirilgan buyurtma kech chiqarilgani haqida ogohlantirish",
            "description": "Chiqarish tekshiruvi oldindan berilgan buyurtmani yetkazib berish kuni boshlanganidan "
            "shuncha vaqtdan keyin haydovchilarga bersa, Celery beat'ni tekshirish haqida ogohlantirish yoziladi. "
            "Buni rejalashtirilgan buyurtmalarni chiqarish tekshiruvi oralig'idan katta qiling, aks holda o'z vaqtida "
            "chiqarilgan buyurtmalar ham kech deb yoziladi.",
        },
        "ru": {
            "label": "Предупреждение о позднем выпуске запланированного заказа",
            "description": "Если проверка выпуска передаёт водителям заказ на будущую дату позже, чем через это "
            "время после начала дня доставки, в журнал пишется предупреждение проверить Celery beat. Держите значение "
            "больше интервала проверки выпуска запланированных заказов, иначе вовремя выпущенные заказы будут "
            "записаны как поздние.",
        },
    },
    "HEALTH_RESOURCE_WARNING_PERCENT": {
        "uz": {
            "label": "Holat tekshiruvi: disk va xotira ogohlantirish darajasi",
            "description": "Disk yoki xotira bandligi shu darajaga yetsa, batafsil holat tekshiruvi "
            "(/health/detailed) serverni «degraded» deb ko'rsatadi (endpoint 503 qaytaradi). Standart qiymat, 85%, "
            "Prometheus'ning disk ogohlantirishi darajasi (monitoring/alert_rules.yml).",
        },
        "ru": {
            "label": "Проверка состояния: порог предупреждения по диску и памяти",
            "description": "Когда занятость диска или памяти достигает этого уровня, подробная проверка состояния "
            "(/health/detailed) показывает сервер как «degraded» (эндпоинт отвечает 503). Значение по умолчанию, "
            "85%, — порог оповещения Prometheus о диске (monitoring/alert_rules.yml).",
        },
    },
    "HEALTH_RESOURCE_CRITICAL_PERCENT": {
        "uz": {
            "label": "Holat tekshiruvi: disk va xotira kritik darajasi",
            "description": "Disk yoki xotira bandligi shu darajaga yetsa, batafsil holat tekshiruvi "
            "(/health/detailed) serverni «unhealthy» deb ko'rsatadi. Buni ogohlantirish darajasidan yuqori saqlang. "
            "Standart qiymat, 90%, Prometheus'ning xotira ogohlantirishi darajasi (monitoring/alert_rules.yml).",
        },
        "ru": {
            "label": "Проверка состояния: критический порог по диску и памяти",
            "description": "Когда занятость диска или памяти достигает этого уровня, подробная проверка состояния "
            "(/health/detailed) показывает сервер как «unhealthy». Держите значение выше порога предупреждения. "
            "Значение по умолчанию, 90%, — порог оповещения Prometheus о памяти (monitoring/alert_rules.yml).",
        },
    },
    "REDIS_FAILURE_ALERT_COOLDOWN_SECONDS": {
        "uz": {
            "label": "Botlarda Redis nosozligi haqida ogohlantirish oralig'i",
            "description": "Bot Redis'ga ulana olmaganda, bir xil nosozlik Sentry va xatolar jurnaliga ko'pi bilan "
            "shuncha soniyada bir marta yuboriladi, shunda uzilish ogohlantirishlarni to'ldirib yubormaydi. Ikkala "
            "botga, ularning so'rovlar cheklagichlariga ham tegishli.",
        },
        "ru": {
            "label": "Интервал оповещений о сбое Redis в ботах",
            "description": "Пока бот не может подключиться к Redis, один и тот же сбой отправляется в Sentry и журнал "
            "ошибок не чаще раза в указанное число секунд, чтобы сбой не завалил оповещения. Относится к обоим "
            "ботам, включая их ограничители запросов.",
        },
    },
    "LOG_LEVEL": {
        "uz": {
            "label": "Jurnal darajasi",
            "description": "Server va Celery jurnallarga yozadigan eng kam muhim xabarlar darajasi: DEBUG eng ko'p, "
            "CRITICAL eng kam yozadi. Ishlab chiqish serveri konsolga doim hammasini yozadi. Ikkala Telegram botning "
            "o'z sozlamasi bor — «Bot jurnal darajasi».",
        },
        "ru": {
            "label": "Уровень логирования",
            "description": "Наименее важные сообщения, которые сервер и Celery пишут в логи: DEBUG пишет больше "
            "всего, CRITICAL — меньше всего. Сервер разработки всегда пишет в консоль всё. У обоих Telegram-ботов "
            "своя настройка — «Уровень логирования ботов».",
        },
    },
    "LOG_MAX_BYTES": {
        "uz": {
            "label": "Jurnal fayli hajmi chegarasi",
            "description": "Server va Celery'ning har bir jurnal fayli (app, security, performance, business, "
            "database, errors) almashtirilishidan oldin qanchagacha o'sadi. 10485760 bayt — 10 MB.",
        },
        "ru": {
            "label": "Предельный размер файла лога",
            "description": "До какого размера растёт каждый файл лога сервера и Celery (app, security, performance, "
            "business, database, errors), прежде чем его заменит новый. 10485760 байт — это 10 МБ.",
        },
    },
    "LOG_BACKUP_COUNT": {
        "uz": {
            "label": "Saqlanadigan eski jurnal fayllari soni",
            "description": "Har bir jurnal faylining nechta eski nusxasi saqlanadi; undan eskilari o'chiriladi. "
            "Shunda har bir jurnal diskda (shu son + 1) karra jurnal fayli hajmi chegarasigacha joy egallaydi.",
        },
        "ru": {
            "label": "Сколько старых файлов лога хранить",
            "description": "Сколько старых копий каждого файла лога хранится; более старые удаляются. Тогда каждый "
            "лог занимает на диске до (это число + 1) × предельный размер файла лога.",
        },
    },
    "SLOW_QUERY_THRESHOLD_SECONDS": {
        "uz": {
            "label": "Sekin so'rov vaqti",
            "description": "Vaqti o'lchanadigan ma'lumotlar bazasi so'rovi (mahsulotlar ro'yxati, mahsulot sharhlari, "
            "qayta buyurtma takliflari) shundan uzoq davom etsa, ma'lumotlar bazasi jurnaliga SLOW ogohlantirishi "
            "sifatida yoziladi; tezroqlari faqat DEBUG darajasida.",
        },
        "ru": {
            "label": "Время медленного запроса",
            "description": "Измеряемый запрос к базе данных (списки товаров, отзывы о товарах, предложения повторного "
            "заказа), который длится дольше этого, пишется в журнал базы данных как предупреждение SLOW; более "
            "быстрые — только на уровне DEBUG.",
        },
    },
    "BOT_LOG_LEVEL": {
        "uz": {
            "label": "Bot jurnal darajasi",
            "description": "Mijozlar boti va xodimlar boti jurnallarga yozadigan eng kam muhim xabarlar darajasi: "
            "DEBUG eng ko'p, CRITICAL eng kam yozadi. Telegram kutubxonasining o'zi WARNING darajasida qoladi.",
        },
        "ru": {
            "label": "Уровень логирования ботов",
            "description": "Наименее важные сообщения, которые клиентский бот и бот сотрудников пишут в логи: DEBUG "
            "пишет больше всего, CRITICAL — меньше всего. Сама библиотека Telegram остаётся на уровне WARNING.",
        },
    },
    "DEFAULT_LANGUAGE": {
        "uz": {
            "label": "Asosiy til",
            "description": "Odamning o'z tili noma'lum bo'lganda ishlatiladigan til: til tanlamagan sayt "
            "tashrifchisi uchun (saytning ?lang= siz oddiy sahifa manzillari shu tilda), tili saqlanmagan mijoz yoki "
            "xodim uchun botlarda, qayta buyurtma eslatmalarida va biz yozmaydigan tilda so'zlashuvchi odamga "
            "yuboriladigan xatlarda. Mahsulot va boshqa narsalarning asosiy nomi "
            "maydoni shu tilda yozilgan deb hisoblanadi.",
            "warning": "O'zgartirilsa, saytning oddiy sahifa manzillari ko'rsatadigan til o'zgaradi va qidiruv "
            "tizimlari saytni qayta indekslaydi; har bir asosiy nom maydoni yangi tilda yozilgan deb hisoblanadi.",
        },
        "ru": {
            "label": "Язык по умолчанию",
            "description": "Язык, который используется, когда язык человека неизвестен: на сайте для посетителя, "
            "не выбравшего язык (простые адреса страниц сайта, без ?lang=, на этом языке), в ботах для клиента или "
            "сотрудника без сохранённого языка, в напоминаниях о повторном заказе и в письмах человеку, чей язык не "
            "входит в число тех, на которых мы пишем. Основное поле названия товара и "
            "других объектов считается написанным на этом языке.",
            "warning": "Изменение меняет язык простых адресов страниц сайта, поэтому поисковые системы заново "
            "индексируют сайт, а каждое основное поле названия будет считаться написанным на новом языке.",
        },
    },
    "LANGUAGE_DEBUG_HEADERS": {
        "uz": {
            "label": "Til diagnostikasi sarlavhalari",
            "description": "Yoqilgan bo'lsa, sayt va API'ning har bir javobida qaysi til va nima sababdan "
            "tanlanganini ko'rsatuvchi X-App-Language va X-App-Language-Source sarlavhalari bo'ladi. Noto'g'ri til "
            "haqidagi shikoyatni tekshirish uchun; boshqa paytda o'chiq qoldiring.",
        },
        "ru": {
            "label": "Диагностические заголовки языка",
            "description": "Если включено, каждый ответ сайта и API содержит заголовки X-App-Language и "
            "X-App-Language-Source: какой язык выбран и почему. Для разбора жалоб на неверный язык; в остальное "
            "время держите выключенным.",
        },
    },
    "CUSTOMER_KIND_SHADOW_ENABLED": {
        "uz": {
            "label": "Mijoz turi soya jurnali",
            "description": "Yoqilgan bo'lsa, Bank o'tkazmasi, shartnoma, yetkazishda naqd to'lovdan ozod qilish, "
            "daraja chegirmasi, AquaCoins, buyurtmani rad etish va hisoblarni bog'lash bo'yicha har bir qaror keyingi "
            "versiyada o'tiladigan manzil bo'yicha qoida bilan ham hisoblanadi va har bir qaror uchun bitta "
            "customer_kind_shadow qatori jurnalga yoziladi. Mijozlar va xodimlar hech qanday o'zgarishni ko'rmaydi. "
            "Manzil bo'yicha qoida ishga tushgach olib tashlanadi.",
        },
        "ru": {
            "label": "Теневой журнал типа клиента",
            "description": "Если включено, каждое решение о банковском переводе, договоре, освобождении от оплаты "
            "наличными при доставке, скидке уровня, AquaCoins, отказе в заказе и связывании аккаунтов также "
            "вычисляется по правилу «по адресу», на которое перейдёт следующий релиз, и в журнал пишется одна строка "
            "customer_kind_shadow на решение. Клиенты и сотрудники ничего не замечают. Удаляется, когда правило по "
            "адресу заработает.",
        },
    },
    "KPI_DROP_ALERT_PERCENT": {
        "uz": {
            "label": "Buyurtma va tushum pasayishi ogohlantirishi",
            "description": "Kundalik KPI tekshiruvi bugungi buyurtmalar soni yoki tushum kechagisining shu ulushidan "
            "kam bo'lsa, admin va menejerlarni ogohlantiradi. 50% — bugun kechagining yarmidan kam bo'lsa.",
        },
        "ru": {
            "label": "Оповещение о падении заказов и выручки",
            "description": "Ежедневная проверка KPI оповещает администраторов и менеджеров, если сегодняшнее число "
            "заказов или выручка ниже этой доли вчерашних. 50% — когда сегодня меньше половины вчерашнего.",
        },
    },
    "KPI_DELIVERY_FAILURE_ALERT_PERCENT": {
        "uz": {
            "label": "Muvaffaqiyatsiz yetkazishlar ogohlantirishi",
            "description": "Bugungi yetkazishlarning shu ulushidan ko'pi muvaffaqiyatsiz bo'lsa, kundalik KPI "
            "tekshiruvi admin va menejerlarni ogohlantiradi.",
        },
        "ru": {
            "label": "Оповещение о неудачных доставках",
            "description": "Ежедневная проверка KPI оповещает администраторов и менеджеров, если неудачными оказалось "
            "больше этой доли сегодняшних доставок.",
        },
    },
    "REPORT_REVENUE_GROWTH_STRONG_PERCENT": {
        "uz": {
            "label": "Hisobot: tushumning kuchli o'sishi",
            "description": "Tushum oldingi davrga nisbatan shundan ko'proq o'sgan bo'lsa, haftalik biznes hisoboti "
            "kuchli o'sishni qayd etadi.",
        },
        "ru": {
            "label": "Отчёт: сильный рост выручки",
            "description": "Еженедельный бизнес-отчёт отмечает сильный рост, если выручка выросла больше чем на это "
            "значение по сравнению с прошлым периодом.",
        },
    },
    "REPORT_REVENUE_DECLINE_PERCENT": {
        "uz": {
            "label": "Hisobot: tushum pasayishi",
            "description": "Tushum oldingi davrga nisbatan shundan ko'proq kamaygan bo'lsa, haftalik biznes hisoboti "
            "pasayishni belgilaydi.",
        },
        "ru": {
            "label": "Отчёт: снижение выручки",
            "description": "Еженедельный бизнес-отчёт отмечает снижение, если выручка упала больше чем на это "
            "значение по сравнению с прошлым периодом.",
        },
    },
    "REPORT_COMPLETION_TARGET_PERCENT": {
        "uz": {
            "label": "Hisobot: buyurtmalarni bajarish maqsadi",
            "description": "Buyurtmalarni bajarish darajasi shu maqsaddan past bo'lsa, haftalik biznes hisoboti uni "
            "belgilaydi.",
        },
        "ru": {
            "label": "Отчёт: цель по выполнению заказов",
            "description": "Еженедельный бизнес-отчёт отмечает долю выполненных заказов, если она ниже этой цели.",
        },
    },
    "REPORT_REPEAT_LOW_PERCENT": {
        "uz": {
            "label": "Hisobot: qayta buyurtma beruvchi mijozlarning past ulushi",
            "description": "Qayta buyurtma beruvchi mijozlar ulushi shundan past bo'lsa, haftalik biznes hisoboti "
            "mijozlarni ushlab qolish choralarini tavsiya qiladi.",
        },
        "ru": {
            "label": "Отчёт: низкая доля повторных клиентов",
            "description": "Еженедельный бизнес-отчёт советует заняться удержанием клиентов, если доля повторных "
            "клиентов ниже этого значения.",
        },
    },
    "REPORT_REPEAT_HIGH_PERCENT": {
        "uz": {
            "label": "Hisobot: qayta buyurtma beruvchi mijozlarning yuqori ulushi",
            "description": "Qayta buyurtma beruvchi mijozlar ulushi shundan yuqori bo'lsa, haftalik biznes hisoboti "
            "mijozlar sodiqligi kuchli ekanini qayd etadi. Past ulush chegarasidan yuqori bo'lsin.",
        },
        "ru": {
            "label": "Отчёт: высокая доля повторных клиентов",
            "description": "Еженедельный бизнес-отчёт отмечает высокую лояльность, если доля повторных клиентов выше "
            "этого значения. Должно быть выше порога низкой доли.",
        },
    },
    "REPORT_DELIVERY_SUCCESS_TARGET_PERCENT": {
        "uz": {
            "label": "Hisobot: muvaffaqiyatli yetkazish maqsadi",
            "description": "Muvaffaqiyatli yetkazishlar ulushi shu maqsaddan past bo'lsa, haftalik biznes hisoboti "
            "uni belgilaydi.",
        },
        "ru": {
            "label": "Отчёт: цель по успешным доставкам",
            "description": "Еженедельный бизнес-отчёт отмечает долю успешных доставок, если она ниже этой цели.",
        },
    },
    "REPORT_AVG_DELIVERY_HOURS_LIMIT": {
        "uz": {
            "label": "Hisobot: o'rtacha yetkazish vaqti chegarasi",
            "description": "O'rtacha yetkazish vaqti shundan uzoq bo'lsa, haftalik biznes hisoboti uni belgilaydi.",
        },
        "ru": {
            "label": "Отчёт: предел среднего времени доставки",
            "description": "Еженедельный бизнес-отчёт отмечает среднее время доставки, если оно дольше этого "
            "значения.",
        },
    },
    "DEMAND_FORECAST_DAYS": {
        "uz": {
            "label": "Talab prognozi muddati",
            "description": "Talab prognozi buyurtmalarni necha kun oldinga bashorat qilishi: haftalik prognoz "
            "vazifasi, oylik hisobot va o'z muddatini so'ramagan Tahlil sahifasi uchun.",
        },
        "ru": {
            "label": "Срок прогноза спроса",
            "description": "На сколько дней вперёд прогноз спроса предсказывает заказы: еженедельная задача "
            "прогноза, ежемесячный отчёт и страница аналитики, если она не запросила свой срок.",
        },
    },
    "REVENUE_FORECAST_DAYS": {
        "uz": {
            "label": "Tushum prognozi muddati",
            "description": "Tahlil sahifasidagi tushum prognozi kamida necha kun oldinni qamrashi. Keyingi chorak "
            "jami to'liq chorak bo'lishi uchun kamida 90.",
        },
        "ru": {
            "label": "Срок прогноза выручки",
            "description": "Минимальное число дней вперёд, которое охватывает прогноз выручки на странице "
            "аналитики. Не меньше 90, чтобы итог за следующий квартал был за полный квартал.",
        },
    },
    "FORECAST_HISTORY_DAYS": {
        "uz": {
            "label": "Prognoz tarixi",
            "description": "Talab va tushum prognozlari bugungacha necha kunlik buyurtmalar tarixini o'qishi. Prognoz "
            "uchun eng kam tarixdan kam bo'lmasin, aks holda prognozlarga bashorat qilish uchun hech qachon yetarli "
            "ma'lumot bo'lmaydi.",
        },
        "ru": {
            "label": "История для прогноза",
            "description": "Сколько дней истории заказов по сегодняшний день читают прогнозы спроса и выручки. Не "
            "меньше минимальной истории для прогноза, иначе прогнозам никогда не хватит данных.",
        },
    },
    "FORECAST_MIN_HISTORY_DAYS": {
        "uz": {
            "label": "Prognoz uchun eng kam tarix",
            "description": "Talab va tushum prognozlari biror narsa bashorat qilishi uchun necha kunlik buyurtmalar "
            "tarixi kerakligi. Ko'pi bilan prognoz tarixi, ya'ni ular o'qiydigan kunlar soni. Faqat kamida bitta "
            "buyurtma bo'lgan kunlar hisoblanadi, shuning uchun prognoz tarixidan biroz kamroq qo'ying.",
        },
        "ru": {
            "label": "Минимальная история для прогноза",
            "description": "Сколько дней истории заказов нужно прогнозам спроса и выручки, прежде чем они что-то "
            "предскажут. Не больше истории для прогноза — дней, которые они читают. Считаются только дни хотя бы с "
            "одним заказом, поэтому оставьте запас ниже истории для прогноза.",
        },
    },
    "ANALYTICS_INACTIVE_CUSTOMER_DAYS": {
        "uz": {
            "label": "Faol bo'lmagan mijoz muddati",
            "description": "Mijozlar tahlilida hamda haftalik va oylik hisobotlarda shuncha kun buyurtma bermagan "
            "faol mijoz ketgan hisoblanadi. Tahlil sahifasidagi Faol bo'lmagan mijozlar ro'yxatining boshlang'ich "
            "chegarasi ham shu. Uzoq vaqt buyurtma bermagan mijozlarga eslatmalarning o'z muddatlari "
            "bor (Mijozlar bilan aloqa bo'limi).",
        },
        "ru": {
            "label": "Срок неактивности клиента",
            "description": "В аналитике клиентов и в еженедельных и ежемесячных отчётах активный клиент без заказов "
            "за столько дней считается ушедшим. Это же начальный порог списка неактивных клиентов на странице "
            "аналитики. У напоминаний давно не заказывавшим клиентам свои сроки (раздел "
            "«Вовлечение клиентов»).",
        },
    },
    "ANALYTICS_OCCASIONAL_MAX_ORDERS": {
        "uz": {
            "label": "Hisobot: vaqti-vaqti bilan buyurtma beruvchi mijoz, eng ko'p buyurtma",
            "description": "Mijozlar tahlili mijozlarni davrdagi buyurtmalar soniga ko'ra guruhlaydi: bitta "
            "buyurtma — yagona, 2 tadan shu songacha — vaqti-vaqti bilan.",
        },
        "ru": {
            "label": "Отчёт: эпизодический клиент, максимум заказов",
            "description": "Аналитика клиентов делит клиентов по числу заказов за период: один заказ — разовый, от 2 "
            "до этого числа — эпизодический.",
        },
    },
    "ANALYTICS_REGULAR_MAX_ORDERS": {
        "uz": {
            "label": "Hisobot: doimiy mijoz, eng ko'p buyurtma",
            "description": "Vaqti-vaqti bilan guruhidan yuqori va davrda shu songacha buyurtma bergan mijoz — doimiy; "
            "undan ko'pi — tez-tez buyurtma beruvchi. Vaqti-vaqti bilan guruhi chegarasidan yuqori bo'lsin.",
        },
        "ru": {
            "label": "Отчёт: постоянный клиент, максимум заказов",
            "description": "Клиент выше эпизодической группы и до этого числа заказов за период — постоянный; больше "
            "— частый. Должно быть выше предела эпизодической группы.",
        },
    },
    "TRANSLATION_CACHE_TTL_LANDING_SECONDS": {
        "uz": {
            "label": "Sayt sahifalari tarjimalari kesh muddati",
            "description": "Server sayt sahifasi tarjimasining keshdagi nusxasini ('landing.' bilan boshlanadigan "
            "kalitlar) qancha vaqt saqlaydi. Tarjima tahrirlanganda kesh darhol tozalanadi, shuning uchun bu faqat "
            "eskirgan nusxa qancha yashashi mumkinligini cheklaydi. 259200 soniya — 3 kun.",
        },
        "ru": {
            "label": "Время кэша переводов страниц сайта",
            "description": "Сколько сервер хранит кэшированную копию перевода страницы сайта (ключи, начинающиеся с "
            "'landing.'). При правке перевода кэш сразу очищается, так что это лишь ограничивает, сколько может "
            "прожить устаревшая копия. 259200 секунд — 3 дня.",
        },
    },
    "TRANSLATION_CACHE_TTL_UI_SECONDS": {
        "uz": {
            "label": "Admin panel tarjimalari kesh muddati",
            "description": "Server admin panel tarjimasining keshdagi nusxasini ('ui.' bilan boshlanadigan "
            "kalitlar) qancha vaqt saqlaydi. Tarjima tahrirlanganda kesh darhol tozalanadi. 86400 soniya — 1 kun.",
        },
        "ru": {
            "label": "Время кэша переводов панели администратора",
            "description": "Сколько сервер хранит кэшированную копию перевода панели администратора (ключи, "
            "начинающиеся с 'ui.'). При правке перевода кэш сразу очищается. 86400 секунд — 1 день.",
        },
    },
    "TRANSLATION_CACHE_TTL_TELEGRAM_SECONDS": {
        "uz": {
            "label": "Bot xabarlari tarjimalari kesh muddati",
            "description": "Server bot xabari tarjimasining keshdagi nusxasini ('telegram.' bilan boshlanadigan "
            "kalitlar) qancha vaqt saqlaydi. Botlar o'z nusxasini saqlaydi va tarjimalar tahrirlanganda uni qayta "
            "yuklaydi. 3600 soniya — 1 soat.",
        },
        "ru": {
            "label": "Время кэша переводов сообщений бота",
            "description": "Сколько сервер хранит кэшированную копию перевода сообщения бота (ключи, начинающиеся с "
            "'telegram.'). Боты держат свою копию и перезагружают её при правке переводов. 3600 секунд — 1 час.",
        },
    },
    "TRANSLATION_CACHE_TTL_EMAIL_SECONDS": {
        "uz": {
            "label": "Email tarjimalari kesh muddati",
            "description": "Server email tarjimasining keshdagi nusxasini ('email.' bilan boshlanadigan kalitlar) "
            "qancha vaqt saqlaydi. Tarjima tahrirlanganda kesh darhol tozalanadi. 86400 soniya — 1 kun.",
        },
        "ru": {
            "label": "Время кэша переводов писем",
            "description": "Сколько сервер хранит кэшированную копию перевода письма (ключи, начинающиеся с "
            "'email.'). При правке перевода кэш сразу очищается. 86400 секунд — 1 день.",
        },
    },
    "TRANSLATION_CACHE_TTL_SMS_SECONDS": {
        "uz": {
            "label": "SMS tarjimalari kesh muddati",
            "description": "Server SMS tarjimasining keshdagi nusxasini ('sms.' bilan boshlanadigan kalitlar) "
            "qancha vaqt saqlaydi. Tarjima tahrirlanganda kesh darhol tozalanadi. 86400 soniya — 1 kun.",
        },
        "ru": {
            "label": "Время кэша переводов SMS",
            "description": "Сколько сервер хранит кэшированную копию перевода SMS (ключи, начинающиеся с 'sms.'). "
            "При правке перевода кэш сразу очищается. 86400 секунд — 1 день.",
        },
    },
    "TRANSLATION_CACHE_TTL_GENERAL_SECONDS": {
        "uz": {
            "label": "Boshqa tarjimalar kesh muddati",
            "description": "Server boshqa barcha tarjimalarning (boshqa turdagi kalitlar) keshdagi nusxasini qancha "
            "vaqt saqlaydi. Tarjima tahrirlanganda kesh darhol tozalanadi. 3600 soniya — 1 soat.",
        },
        "ru": {
            "label": "Время кэша остальных переводов",
            "description": "Сколько сервер хранит кэшированную копию всех остальных переводов (ключи любого другого "
            "вида). При правке перевода кэш сразу очищается. 3600 секунд — 1 час.",
        },
    },
    "API_CACHE_CATEGORIES_SECONDS": {
        "uz": {
            "label": "Mahsulot toifalari kesh muddati",
            "description": "Mahsulot toifalari ro'yxati va har bir toifa sahifasi botga, saytga va ilovalarga "
            "keshdan qancha vaqt beriladi. Mahsulot yoki toifa saqlanganda ro'yxat darhol tozalanadi. 0 keshni "
            "o'chiradi.",
        },
        "ru": {
            "label": "Время кэша категорий товаров",
            "description": "Сколько список категорий товаров и страница каждой категории отдаются боту, сайту и "
            "приложениям из кэша. При сохранении товара или категории список сразу очищается. 0 отключает кэш.",
        },
    },
    "API_CACHE_FEATURED_PRODUCTS_SECONDS": {
        "uz": {
            "label": "Tavsiya etilgan mahsulotlar kesh muddati",
            "description": "Tavsiya etilgan mahsulotlar ro'yxati keshdan qancha vaqt beriladi. Unda narxlar bor: "
            "rejalashtirilgan narx o'zgarishi uni darhol tozalaydi, mahsulotning boshqa o'zgarishlari esa shuncha "
            "kechikib ko'rinishi mumkin. 0 keshni o'chiradi.",
        },
        "ru": {
            "label": "Время кэша рекомендуемых товаров",
            "description": "Сколько список рекомендуемых товаров отдаётся из кэша. В нём есть цены: плановое "
            "изменение цен очищает его сразу, другие правки товара могут появиться там с такой задержкой. 0 "
            "отключает кэш.",
        },
    },
    "API_CACHE_POPULAR_PRODUCTS_SECONDS": {
        "uz": {
            "label": "Ommabop mahsulotlar kesh muddati",
            "description": "Ommabop mahsulotlar ro'yxati keshdan qancha vaqt beriladi. Unda narxlar bor: "
            "rejalashtirilgan narx o'zgarishi uni darhol tozalaydi, mahsulotning boshqa o'zgarishlari esa shuncha "
            "kechikib ko'rinishi mumkin. 0 keshni o'chiradi.",
        },
        "ru": {
            "label": "Время кэша популярных товаров",
            "description": "Сколько список популярных товаров отдаётся из кэша. В нём есть цены: плановое изменение "
            "цен очищает его сразу, другие правки товара могут появиться там с такой задержкой. 0 отключает кэш.",
        },
    },
    "API_CACHE_BLOG_LIST_SECONDS": {
        "uz": {
            "label": "Blog maqolalari ro'yxati kesh muddati",
            "description": "Blog maqolalari ro'yxati va tavsiya etilgan maqolalar keshdan qancha vaqt beriladi, "
            "ya'ni yangi maqola shuncha vaqtda paydo bo'lishi mumkin. 0 keshni o'chiradi.",
        },
        "ru": {
            "label": "Время кэша списков статей блога",
            "description": "Сколько список статей блога и рекомендуемые статьи отдаются из кэша, то есть новая "
            "статья может появиться с такой задержкой. 0 отключает кэш.",
        },
    },
    "API_CACHE_BLOG_POST_SECONDS": {
        "uz": {
            "label": "Blog maqolasi kesh muddati",
            "description": "Bitta blog maqolasi keshdan qancha vaqt beriladi, ya'ni tahrir shuncha vaqtda "
            "ko'rinishi mumkin. 0 keshni o'chiradi.",
        },
        "ru": {
            "label": "Время кэша статьи блога",
            "description": "Сколько отдельная статья блога отдаётся из кэша, то есть правка может появиться с такой "
            "задержкой. 0 отключает кэш.",
        },
    },
    "API_CACHE_LOYALTY_SECONDS": {
        "uz": {
            "label": "Sodiqlik darajalari va dasturlari kesh muddati",
            "description": "Sodiqlik darajalari va sodiqlik dasturlari ro'yxatlari keshdan qancha vaqt beriladi. "
            "Daraja saqlanganda darajalar ro'yxati darhol tozalanadi. 0 keshni o'chiradi.",
        },
        "ru": {
            "label": "Время кэша уровней и программ лояльности",
            "description": "Сколько списки уровней и программ лояльности отдаются из кэша. При сохранении уровня "
            "список уровней сразу очищается. 0 отключает кэш.",
        },
    },
    "API_CACHE_NOTIFICATION_TEMPLATES_SECONDS": {
        "uz": {
            "label": "Bildirishnoma shablonlari ro'yxati kesh muddati",
            "description": "Bildirishnoma shablonlari ro'yxati keshdan qancha vaqt beriladi. 0 keshni o'chiradi.",
        },
        "ru": {
            "label": "Время кэша списка шаблонов уведомлений",
            "description": "Сколько список шаблонов уведомлений отдаётся из кэша. 0 отключает кэш.",
        },
    },
    "WEB_API_CATALOG_CACHE_SECONDS": {
        "uz": {
            "label": "API katalogi brauzer kesh muddati",
            "description": "Brauzerlar, qidiruv robotlari va AI agentlar sayt API katalogini "
            "(/.well-known/api-catalog) qayta so'ramasdan qancha vaqt saqlashi mumkin. 0 bo'lsa, har safar "
            "so'rashadi.",
        },
        "ru": {
            "label": "Время кэша каталога API в браузере",
            "description": "Сколько браузеры, поисковые роботы и AI-агенты могут хранить каталог API сайта "
            "(/.well-known/api-catalog), прежде чем запросить снова. 0 — запрашивать каждый раз.",
        },
    },
    "WEB_CHECK_DELIVERY_CACHE_SECONDS": {
        "uz": {
            "label": "Yetkazib berish hududi tekshiruvi brauzer kesh muddati",
            "description": "Brauzerlar va AI agentlar ochiq «Bu yerga yetkazib berasizmi?» tekshiruvi javobini "
            "(/api/public/check-delivery) qayta so'ramasdan qancha vaqt saqlashi mumkin. 0 bo'lsa, har safar "
            "so'rashadi.",
        },
        "ru": {
            "label": "Время кэша проверки зоны доставки в браузере",
            "description": "Сколько браузеры и AI-агенты могут хранить ответ открытой проверки «Доставляете сюда?» "
            "(/api/public/check-delivery), прежде чем запросить снова. 0 — запрашивать каждый раз.",
        },
    },
    "WEB_LOYALTY_FEED_CACHE_SECONDS": {
        "uz": {
            "label": "Sodiqlik dasturi lentasi brauzer kesh muddati",
            "description": "Brauzerlar, qidiruv robotlari va AI agentlar ochiq sodiqlik dasturi lentasini "
            "(/api/public/loyalty.json) qayta so'ramasdan qancha vaqt saqlashi mumkin. 0 bo'lsa, har safar "
            "so'rashadi.",
        },
        "ru": {
            "label": "Время кэша ленты программы лояльности в браузере",
            "description": "Сколько браузеры, поисковые роботы и AI-агенты могут хранить открытую ленту программы "
            "лояльности (/api/public/loyalty.json), прежде чем запросить снова. 0 — запрашивать каждый раз.",
        },
    },
    "ATTACHMENT_BROWSER_CACHE_SECONDS": {
        "uz": {
            "label": "Yordam fayllari va tashrif rasmlarining brauzer kesh muddati",
            "description": "Admin brauzeri ochgan yordam suhbati faylini yoki savdo tashrifi rasmini Telegramdan "
            "qayta olmasdan qancha vaqt saqlashi mumkin. Uni faqat shu brauzer saqlaydi, umumiy kesh hech qachon. "
            "0 bo'lsa, har safar qayta oladi.",
        },
        "ru": {
            "label": "Время кэша файлов поддержки и фото визитов в браузере",
            "description": "Сколько браузер администратора может хранить открытый им файл из переписки поддержки "
            "или фото визита торгового агента, прежде чем снова загрузить его из Telegram. Хранит только этот "
            "браузер, никогда не общий кэш. 0 — загружать каждый раз.",
        },
    },
    "ADMIN_DEFAULT_PAGE_SIZE": {
        "uz": {
            "label": "Sahifadagi qatorlar soni",
            "description": "Admin paneldagi har bir ro'yxat (buyurtmalar, foydalanuvchilar, mahsulotlar, "
            "yetkazishlar, idishlar, furgon zaxirasi va boshqalar) ochilganda bir sahifada nechta qator "
            "ko'rsatishi. Ro'yxatda sahifa hajmini tanlash mumkin bo'lsa, tanlovingiz sahifadan chiqquningizcha "
            "amal qiladi.",
        },
        "ru": {
            "label": "Строк на странице",
            "description": "Сколько строк на странице показывает каждый список панели администратора при открытии "
            "(заказы, пользователи, товары, доставки, бутыли, запасы в машинах и остальные). Если в списке можно "
            "выбрать другой размер страницы, ваш выбор действует, пока вы не уйдёте со страницы.",
        },
    },
    "ADMIN_NAV_BADGE_POLL_SECONDS": {
        "uz": {
            "label": "Menyu hisoblagichlarini yangilash",
            "description": "Menyu bandlari yonidagi hisoblagichlar (tasdiq kutayotgan buyurtmalar, haydovchi "
            "xarajatlari, furgon zaxirasining ochiq holatlari, bog'lanish kerak bo'lgan to'xtagan mijozlar, umumiy "
            "manzil bo'yicha ochiq xabarlar) qanchalik tez-tez yangilanishi.",
        },
        "ru": {
            "label": "Обновление счётчиков меню",
            "description": "Как часто обновляются счётчики рядом с пунктами меню (заказы на подтверждении, расходы "
            "водителей, открытые случаи по запасам в машинах, ушедшие клиенты для связи, открытые сообщения об "
            "общих адресах).",
        },
    },
    "ADMIN_BACKGROUND_REFRESH_SECONDS": {
        "uz": {
            "label": "Ro'yxatlarni fonda yangilash",
            "description": "Server bilan jonli aloqa uzilganda ochiq ro'yxatlar (bosh sahifa, buyurtmalar, "
            "foydalanuvchilar, mahsulotlar, yetkazishlar, sodiqlik, savdo) eskirib qolmasligi uchun qanchalik "
            "tez-tez qayta yuklanishi.",
        },
        "ru": {
            "label": "Фоновое обновление списков",
            "description": "Пока живое соединение с сервером прервано, как часто перезагружаются открытые списки "
            "(главная панель, заказы, пользователи, товары, доставки, лояльность, продажи), чтобы они не "
            "устаревали.",
        },
    },
    "ADMIN_DASHBOARD_POLL_SECONDS": {
        "uz": {
            "label": "Bosh sahifani yangilash",
            "description": "Bosh sahifa ochilganda ko'rsatkichlarini qanchalik tez-tez qayta yuklashi: har 10, 30 "
            "yoki 60 soniyada, 0 bo'lsa hech qachon. Ochiq turganda sahifaning o'z yangilash tanlagichi uni "
            "o'zgartirishi mumkin.",
        },
        "ru": {
            "label": "Обновление главной панели",
            "description": "Как часто главная панель при открытии перезагружает показатели: каждые 10, 30 или 60 "
            "секунд, 0 — никогда. Пока она открыта, её собственный переключатель обновления может это изменить.",
        },
    },
    "ADMIN_DASHBOARD_DEFAULT_DAYS": {
        "uz": {
            "label": "Bosh sahifa davri",
            "description": "Bosh sahifa ochilganda bugungacha necha kunni qamrab olishi. Shuningdek, so'rovda sanalar "
            "yuborilmaganda admin tahlil API'sining (marshrutlar, to'lovlar, sharhlar, sodiqlik, hisobotlar) standart "
            "davri. Tahlil sahifasi o'zining 30 kunlik davri bilan ochiladi.",
        },
        "ru": {
            "label": "Период главной панели",
            "description": "Сколько дней по сегодняшний день охватывает главная панель при открытии. Также период по "
            "умолчанию для API аналитики админки (маршруты, платежи, отзывы, лояльность, отчёты), когда запрос не "
            "передаёт даты. Страница аналитики открывается со своим 30-дневным периодом.",
        },
    },
    "ADMIN_DISPATCH_POLL_SECONDS": {
        "uz": {
            "label": "Dispetcher panelini yangilash",
            "description": "Dispetcher paneli kunning buyurtmalari, haydovchilari va marshrutlarini qanchalik "
            "tez-tez qayta yuklashi. Marshrutda saqlanmagan o'zgarishlar bo'lsa, to'xtab turadi.",
        },
        "ru": {
            "label": "Обновление панели диспетчера",
            "description": "Как часто панель диспетчера перезагружает заказы, водителей и маршруты дня. Пока в "
            "маршруте есть несохранённые изменения, обновление приостановлено.",
        },
    },
    "ADMIN_DELIVERY_MAP_POLL_SECONDS": {
        "uz": {
            "label": "Yetkazish xaritasini yangilash",
            "description": "Yetkazish xaritasi faol haydovchilar qayerdaligini qanchalik tez-tez qayta yuklashi.",
        },
        "ru": {
            "label": "Обновление карты доставки",
            "description": "Как часто карта доставки перезагружает, где находятся активные водители.",
        },
    },
    "ADMIN_SUPPORT_INBOX_POLL_SECONDS": {
        "uz": {
            "label": "Qo'llab-quvvatlash qutisini yangilash",
            "description": "Qo'llab-quvvatlash qutisi suhbatlar ro'yxatini qanchalik tez-tez qayta yuklashi.",
        },
        "ru": {
            "label": "Обновление входящих поддержки",
            "description": "Как часто входящие поддержки перезагружают список разговоров.",
        },
    },
    "ADMIN_SUPPORT_THREAD_POLL_SECONDS": {
        "uz": {
            "label": "Ochiq suhbatni yangilash",
            "description": "Qo'llab-quvvatlash qutisida ochiq turgan suhbat mijozning yangi xabarlarini qanchalik "
            "tez-tez tekshirishi.",
        },
        "ru": {
            "label": "Обновление открытого разговора",
            "description": "Как часто открытый во входящих поддержки разговор проверяет новые сообщения клиента.",
        },
    },
    "ADMIN_MARKING_CODE_STATS_POLL_SECONDS": {
        "uz": {
            "label": "Markirovka kodlari xulosasini yangilash",
            "description": "Markirovka kodlari sahifasi umumiy ko'rsatkichlarini qanchalik tez-tez qayta yuklashi.",
        },
        "ru": {
            "label": "Обновление сводки кодов маркировки",
            "description": "Как часто страница кодов маркировки перезагружает сводные показатели.",
        },
    },
    "ADMIN_MARKING_CODE_RUNS_POLL_SECONDS": {
        "uz": {
            "label": "Markirovka kodi so'rovlarini yangilash",
            "description": "Markirovka kodlari sahifasi kod so'rovlari ro'yxati va ularning holatini qanchalik "
            "tez-tez qayta yuklashi.",
        },
        "ru": {
            "label": "Обновление запросов кодов маркировки",
            "description": "Как часто страница кодов маркировки перезагружает список запросов кодов и их статус.",
        },
    },
    "ADMIN_MARKING_CODE_POOL_POLL_SECONDS": {
        "uz": {
            "label": "Markirovka kodlari zaxirasini yangilash",
            "description": "Markirovka kodlari sahifasi har bir mahsulot bo'yicha ishlatilmagan kodlar zaxirasini "
            "qanchalik tez-tez qayta yuklashi.",
        },
        "ru": {
            "label": "Обновление запаса кодов маркировки",
            "description": "Как часто страница кодов маркировки перезагружает запас неиспользованных кодов по "
            "каждому товару.",
        },
    },
    "ADMIN_TRANSLATION_STATS_POLL_SECONDS": {
        "uz": {
            "label": "Tarjima holatini yangilash",
            "description": "Tarjimalar sahifasi har bir til qanchalik to'liq tarjima qilinganini qanchalik tez-tez "
            "qayta yuklashi. 3600 soniya — 1 soat.",
        },
        "ru": {
            "label": "Обновление прогресса переводов",
            "description": "Как часто страница переводов перезагружает, насколько полон каждый язык. 3600 секунд "
            "— 1 час.",
        },
    },
    "ADMIN_CUSTOMER_MAP_GREEN_DAYS": {
        "uz": {
            "label": "Mijozlar xaritasi: yaqinda buyurtma",
            "description": "Mijozlar xaritasida oxirgi buyurtmasi ko'pi bilan shuncha kun oldin bo'lgan mijoz yashil "
            "rangda; buyurtma eskirgani sari rang qizilga o'tadi. Har bir admin xaritada o'zinikini belgilashi "
            "mumkin; bu belgilamaganlar uchun boshlang'ich qiymat.",
        },
        "ru": {
            "label": "Карта клиентов: недавний заказ",
            "description": "На карте клиентов клиент, чей последний заказ был не более этого числа дней назад, — "
            "зелёный; по мере старения заказа цвет смещается к красному. Каждый администратор может задать своё "
            "значение на карте; это начальное значение для тех, кто не задал.",
        },
    },
    "ADMIN_CUSTOMER_MAP_RED_DAYS": {
        "uz": {
            "label": "Mijozlar xaritasi: uzoq vaqt buyurtma yo'q",
            "description": "Mijozlar xaritasida oxirgi buyurtmasi kamida shuncha kun oldin bo'lgan mijoz qizil "
            "rangda. Yaqinda buyurtma kunlaridan katta bo'lsin. Har bir admin xaritada o'zinikini belgilashi "
            "mumkin; bu belgilamaganlar uchun boshlang'ich qiymat.",
        },
        "ru": {
            "label": "Карта клиентов: давно нет заказа",
            "description": "На карте клиентов клиент, чей последний заказ был не менее этого числа дней назад, — "
            "красный. Должно быть больше дней недавнего заказа. Каждый администратор может задать своё значение "
            "на карте; это начальное значение для тех, кто не задал.",
        },
    },
    "WEB_PAYMENT_PENDING_POLL_SECONDS": {
        "uz": {
            "label": "To'lovni tekshirish oralig'i",
            "description": "Mijoz onlayn to'laganidan keyin kutish sahifasi har shuncha soniyada serverdan to'lov "
            "o'tgan-o'tmaganini so'raydi, so'ng buyurtmaga yoki to'lov o'tmagani haqidagi sahifaga o'tadi.",
        },
        "ru": {
            "label": "Интервал проверки оплаты",
            "description": "После онлайн-оплаты страница ожидания спрашивает сервер каждые столько секунд, прошла "
            "ли оплата, и затем переходит к заказу или к странице неудачной оплаты.",
        },
    },
    "WEB_PAYMENT_PENDING_POLL_ATTEMPTS": {
        "uz": {
            "label": "To'xtashdan oldingi to'lov tekshiruvlari soni",
            "description": "To'lov kutish sahifasi necha marta so'rab, keyin to'xtab, mijozga javob xabar orqali "
            "kelishini aytadi. Tekshirish oralig'i bilan birga bu sahifa qancha kutishini belgilaydi (20 x 6 "
            "soniya = 2 daqiqa).",
        },
        "ru": {
            "label": "Проверок оплаты до остановки",
            "description": "Сколько раз страница ожидания оплаты спрашивает, прежде чем остановиться и сообщить "
            "клиенту, что ответ придёт сообщением. Вместе с интервалом проверки это время ожидания страницы "
            "(20 x 6 секунд = 2 минуты).",
        },
    },
    "WEB_ORDER_TRACKING_REFRESH_SECONDS": {
        "uz": {
            "label": "Buyurtmani kuzatish sahifasini yangilash",
            "description": "Buyurtma yo'lda bo'lganda, uni kuzatish sahifasi har shuncha soniyada qayta yuklanadi, "
            "shunda holat va haydovchi joylashuvi dolzarb qoladi. Mijoz biror amalni bajarayotgan paytda kutadi.",
        },
        "ru": {
            "label": "Обновление страницы отслеживания заказа",
            "description": "Пока заказ в пути, страница его отслеживания перезагружается каждые столько секунд, "
            "чтобы статус и местоположение водителя были актуальны. Пока клиент выполняет действие, она ждёт.",
        },
    },
    "WEB_ORDERS_PAGE_SIZE": {
        "uz": {
            "label": "Mening buyurtmalarim: sahifadagi qatorlar",
            "description": "Mijozning «Mening buyurtmalarim» sahifasi har bir sahifada nechta buyurtma ko'rsatadi.",
        },
        "ru": {
            "label": "Мои заказы: строк на странице",
            "description": "Сколько заказов показывает на одной странице страница клиента «Мои заказы».",
        },
    },
    "WEB_LOYALTY_HISTORY_PAGE_SIZE": {
        "uz": {
            "label": "AquaCoins tarixi: bir yuklashdagi qatorlar",
            "description": "Mijozning sodiqlik sahifasi AquaCoins tarixidan avval va har bir «Yana ko'rsatish» "
            "bosilganda nechta qator yuklaydi.",
        },
        "ru": {
            "label": "История AquaCoins: строк за загрузку",
            "description": "Сколько строк истории AquaCoins страница лояльности клиента загружает сначала и при "
            "каждом нажатии «Показать ещё».",
        },
    },
    "WEB_SUBSCRIPTION_HISTORY_PAGE_SIZE": {
        "uz": {
            "label": "Obuna buyurtmalari: avval ko'rsatiladigan qatorlar",
            "description": "Mijozning obunalar sahifasi obunaning o'tgan buyurtmalari va o'tkazib yuborilgan "
            "yetkazishlaridan avval nechtasini ko'rsatadi. «Yana ko'rsatish» ikki baravar ko'p qo'shadi.",
        },
        "ru": {
            "label": "Заказы по подписке: строк сначала",
            "description": "Сколько прошлых заказов и пропущенных доставок подписки страница подписок клиента "
            "показывает сначала. «Показать ещё» добавляет вдвое больше.",
        },
    },
    "WEB_CATALOGUE_PAGE_SIZE": {
        "uz": {
            "label": "Do'kon: bir sahifadagi mahsulotlar",
            "description": "Do'kon sahifasi har bir sahifada nechta suv mahsulotini ko'rsatishi (aksessuarlar oxirgi "
            "sahifadan keyin keladi) va hech narsa topilmagan qidiruv ostida nechtasini ko'rsatishi.",
        },
        "ru": {
            "label": "Магазин: товаров на странице",
            "description": "Сколько товаров воды страница магазина показывает на одной странице (аксессуары идут "
            "после последней страницы) и сколько она показывает под поиском, который ничего не нашёл.",
        },
    },
    "WEB_BLOG_PAGE_SIZE": {
        "uz": {
            "label": "Blog: bir sahifadagi maqolalar",
            "description": "Blog sahifasi har bir sahifada nechta maqola ko'rsatishi.",
        },
        "ru": {
            "label": "Блог: статей на странице",
            "description": "Сколько статей страница блога показывает на одной странице.",
        },
    },
    "WEB_ACCOUNT_RECENT_ORDERS": {
        "uz": {
            "label": "Shaxsiy kabinet: ko'rsatiladigan oxirgi buyurtmalar",
            "description": "Saytdagi shaxsiy kabinet sahifasi mijozning eng yangi buyurtmalaridan nechtasini "
            "ko'rsatishi. Sahifa yuqorisidagi buyurtmalar soni doim to'liq son.",
        },
        "ru": {
            "label": "Личный кабинет: показываемые последние заказы",
            "description": "Сколько самых новых заказов клиента показывает страница личного кабинета на сайте. "
            "Число заказов вверху страницы всегда полное.",
        },
    },
    "WEB_ACCOUNT_ACTIVE_SUBSCRIPTIONS": {
        "uz": {
            "label": "Shaxsiy kabinet: ko'rsatiladigan faol obunalar",
            "description": "Saytdagi shaxsiy kabinet sahifasi mijozning faol obunalaridan nechtasini ko'rsatishi. "
            "Sahifa yuqorisidagi obunalar soni doim to'liq son.",
        },
        "ru": {
            "label": "Личный кабинет: показываемые активные подписки",
            "description": "Сколько активных подписок клиента показывает страница личного кабинета на сайте. Число "
            "подписок вверху страницы всегда полное.",
        },
    },
    "EMAIL_API_TIMEOUT_SECONDS": {
        "uz": {
            "label": "Email yuborishni kutish",
            "description": "Server email xizmati (Brevo) xatni qabul qilishini qancha kutadi, keyin yuborishni "
            "muvaffaqiyatsiz deb hisoblaydi.",
        },
        "ru": {
            "label": "Ожидание отправки email",
            "description": "Сколько сервер ждёт, пока почтовый сервис (Brevo) примет письмо, прежде чем считать "
            "отправку неудачной.",
        },
    },
    "TELEGRAM_API_TIMEOUT_SECONDS": {
        "uz": {
            "label": "Telegram xabarini kutish",
            "description": "Server mijozga xabar yoki xaritadagi nuqta yuborganda yoki yordam faylini yoxud "
            "tashrif rasmini qidirganda Telegramni qancha kutadi, keyin so'rovni muvaffaqiyatsiz deb hisoblaydi.",
        },
        "ru": {
            "label": "Ожидание сообщения Telegram",
            "description": "Сколько сервер ждёт Telegram, когда отправляет клиенту сообщение или точку на карте "
            "либо ищет файл поддержки или фото визита, прежде чем считать запрос неудачным.",
        },
    },
    "TELEGRAM_MEDIA_UPLOAD_TIMEOUT_SECONDS": {
        "uz": {
            "label": "Telegramga rasm va fayl yuklashni kutish",
            "description": "Admin yordam qutisidan mijozga yuborgan rasm, video yoki faylni Telegram qabul "
            "qilishini server qancha kutadi, keyin yuborishni muvaffaqiyatsiz deb hisoblaydi.",
        },
        "ru": {
            "label": "Ожидание загрузки фото и файлов в Telegram",
            "description": "Сколько сервер ждёт, пока Telegram примет фото, видео или файл, который администратор "
            "отправляет клиенту из входящих поддержки, прежде чем считать отправку неудачной.",
        },
    },
    "TELEGRAM_FILE_DOWNLOAD_TIMEOUT_SECONDS": {
        "uz": {
            "label": "Telegramdan fayl yuklab olishni kutish",
            "description": "Admin ochgan yordam fayli yoki tashrif rasmini Telegram yubora boshlashini server qancha "
            "kutadi.",
        },
        "ru": {
            "label": "Ожидание загрузки файла из Telegram",
            "description": "Сколько сервер ждёт, пока Telegram начнёт отдавать файл поддержки или фото визита, "
            "которое открывает администратор.",
        },
    },
    "INDEXNOW_TIMEOUT_SECONDS": {
        "uz": {
            "label": "IndexNow yuborishni kutish",
            "description": "Server IndexNow (Bing, Yandex) o'zgargan sayt sahifalari ro'yxatini qabul qilishini "
            "qancha kutadi. Vaqti o'tib ketgan yuborish qayta urinilmaydi.",
        },
        "ru": {
            "label": "Ожидание отправки в IndexNow",
            "description": "Сколько сервер ждёт, пока IndexNow (Bing, Яндекс) примет список изменившихся страниц "
            "сайта. Отправка, превысившая время, не повторяется.",
        },
    },
    "SLACK_ALERT_TIMEOUT_SECONDS": {
        "uz": {
            "label": "Slack ogohlantirishini kutish",
            "description": "Server Slack ogohlantirish xabarini qabul qilishini qancha kutadi. Ogohlantirishlar "
            "ularni yuborayotgan ishni bundan uzoqroq ushlab turmaydi.",
        },
        "ru": {
            "label": "Ожидание оповещения Slack",
            "description": "Сколько сервер ждёт, пока Slack примет оповещение. Оповещения никогда не задерживают "
            "отправляющую их работу дольше этого времени.",
        },
    },
}
