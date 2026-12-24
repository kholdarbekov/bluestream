"""uz/ru copy of the Settings group `security` (English: the registry). See __init__.py for the shape."""

GROUP = {
    "uz": {
        "label": "Xavfsizlik",
        "description": "Parol talablari, kirish urinishlari va bloklash, sessiya muddatlari, bir martalik kodlar, "
        "telefon raqami qoidalari, so'rovlar chegarasi va yuklanadigan fayllar hajmi.",
    },
    "ru": {
        "label": "Безопасность",
        "description": "Требования к паролю, попытки входа и блокировка, время жизни сессий, одноразовые коды, "
        "правила номеров телефонов, ограничения частоты запросов и размеры загружаемых файлов.",
    },
}

LINKS = {}

SECTIONS = {
    "passwords": {"uz": "Parollar", "ru": "Пароли"},
    "sign_in": {"uz": "Kirish", "ru": "Вход"},
    "codes": {"uz": "Bir martalik kodlar", "ru": "Одноразовые коды"},
    "links": {"uz": "Havolalar va kutilayotgan so'rovlar", "ru": "Ссылки и ожидающие запросы"},
    "tokens": {"uz": "Kirish muddatlari", "ru": "Сроки действия входа"},
    "sessions": {"uz": "Sessiyalar", "ru": "Сессии"},
    "cleanup": {"uz": "Tozalash", "ru": "Очистка"},
    "uploads": {"uz": "Yuklanadigan fayllar", "ru": "Загружаемые файлы"},
    "rate_limits": {"uz": "So'rovlar chegarasi", "ru": "Ограничения частоты запросов"},
    "payment_rate_limits": {"uz": "To'lov so'rovlari chegarasi", "ru": "Ограничения платёжных запросов"},
    "admin_rate_limits": {
        "uz": "Admin va xodimlar so'rovlari chegarasi",
        "ru": "Ограничения запросов администраторов и сотрудников",
    },
    "general_rate_limits": {"uz": "Boshqa so'rovlar chegarasi", "ru": "Прочие ограничения запросов"},
    "background_task_rates": {"uz": "Fon vazifalari sur'ati", "ru": "Темп фоновых задач"},
    "request_sizes": {"uz": "So'rovlar hajmi", "ru": "Размер запросов"},
}

_MORE_SMS = {
    "uz": "Kattaroq son bir kishiga ko'proq pullik SMS yubortirishga imkon beradi.",
    "ru": "Большее число позволяет одному человеку вызвать больше платных SMS.",
}

# The two sentences every `background_task_rates` description ends with (`_task_rate` in the security defs).
_RATE_TAIL = {
    "uz": ' Soniya, daqiqa yoki soat uchun ishga tushirishlar soni sifatida yozing, masalan "10/s", "30/m" yoki '
    '"100/h". Har bir ishchi alohida sanaydi, ishchilar bo\'yicha umumiy emas. Fon ishchisi qayta ishga tushganda '
    "kuchga kiradi.",
    "ru": ' Укажите число запусков в секунду, минуту или час, например "10/s", "30/m" или "100/h". Каждый '
    "обработчик считает отдельно, а не все вместе. Вступает в силу после перезапуска фонового обработчика.",
}

SETTINGS = {
    "PASSWORD_MIN_LENGTH": {
        "uz": {
            "label": "Parolning eng kam uzunligi",
            "description": "Ro'yxatdan o'tishda, parolni almashtirishda va tiklashda yangi parolda bo'lishi kerak "
            "bo'lgan eng kam belgilar soni. Saytdagi parol talablari ro'yxati shuni ko'rsatadi. Mavjud parollar "
            "ishlashda davom etadi.",
        },
        "ru": {
            "label": "Минимальная длина пароля",
            "description": "Наименьшее число символов в новом пароле при регистрации, смене и восстановлении пароля. "
            "Его показывают списки требований к паролю на сайте. Уже существующие пароли продолжают работать.",
        },
    },
    "PASSWORD_BLOCKLIST": {
        "uz": {
            "label": "Rad etiladigan oddiy parollar",
            "description": "Ro'yxatdan o'tishda, parolni almashtirishda va tiklashda juda oddiy deb rad etiladigan "
            "parollar. Parol katta-kichik harflardan qat'i nazar shu so'zlardan biriga aynan teng bo'lsagina rad "
            "etiladi.",
        },
        "ru": {
            "label": "Запрещённые простые пароли",
            "description": "Пароли, которые отклоняются как слишком простые при регистрации, смене и восстановлении "
            "пароля. Пароль отклоняется, только если он в точности совпадает с одним из этих слов без учёта регистра.",
        },
    },
    "MAX_LOGIN_ATTEMPTS": {
        "uz": {
            "label": "Hisob bloklanguncha noto'g'ri parollar",
            "description": "Nechta noto'g'ri parol hisobning sayt va ilova orqali kirishini bloklaydi. Har bir "
            "noto'g'ri parol undan keyin hisob bloklanish muddati davomida hisobga olinadi. Qurilma bo'yicha emas, "
            "hisob bo'yicha sanaladi.",
        },
        "ru": {
            "label": "Неверных паролей до блокировки аккаунта",
            "description": "Сколько неверных паролей блокируют вход в аккаунт на сайте и в приложении. Каждый неверный "
            "пароль учитывается в течение срока блокировки аккаунта после него. Считается по аккаунту, а не по "
            "устройству.",
        },
    },
    "LOCKOUT_DURATION": {
        "uz": {
            "label": "Hisob bloklanish muddati",
            "description": "Bloklangan hisob qancha vaqt kira olmaydi va noto'g'ri parol bloklashga qancha vaqt "
            "hisobga olinadi. O'zgarish undan keyin qo'yilgan bloklarga qo'llanadi.",
        },
        "ru": {
            "label": "Срок блокировки аккаунта",
            "description": "Сколько времени заблокированный аккаунт не может войти и сколько времени неверный пароль "
            "учитывается для блокировки. Изменение действует на блокировки, установленные после него.",
        },
    },
    "OTP_EXPIRY_SECONDS": {
        "uz": {
            "label": "Tasdiqlash kodining amal qilish muddati",
            "description": "Tizimga kirgan mijoz telefon raqamini tasdiqlaganda yoki almashtirganda, yoki bot mijozi "
            "sayt hisobini bog'laganda SMS kod qancha vaqt amal qiladi. Shu raqamga yangi kod shuncha vaqtdan keyin "
            "yuboriladi, mijozlar boti esa kod shu yoshga yetgach uni so'rashni to'xtatadi.",
        },
        "ru": {
            "label": "Срок действия кода подтверждения",
            "description": "Сколько действует SMS-код, когда вошедший клиент подтверждает или меняет номер телефона "
            "либо клиент бота привязывает аккаунт сайта. Новый код на тот же номер можно отправить только через это "
            "время, а клиентский бот перестаёт ждать код, когда он столько прожил.",
        },
    },
    "PHONE_OTP_EXPIRY": {
        "uz": {
            "label": "Ro'yxatdan o'tish kodining muddati",
            "description": "Telefon raqami bilan ro'yxatdan o'tishdagi SMS kod qancha vaqt amal qiladi.",
        },
        "ru": {
            "label": "Срок действия кода регистрации",
            "description": "Сколько действует SMS-код при регистрации по номеру телефона.",
        },
    },
    "PHONE_OTP_RESEND_COOLDOWN": {
        "uz": {
            "label": "Ro'yxatdan o'tish kodini qayta yuborishgacha kutish",
            "description": "Telefon raqami bilan ro'yxatdan o'tishda yana bir kod yuborishdan oldin qancha kutish "
            "kerak. Ro'yxatdan o'tish kodining muddatidan uzun emas.",
            "warning": "Kutish qisqarsa, bir kishi ko'proq pullik SMS yubortira oladi.",
        },
        "ru": {
            "label": "Ожидание перед повторной отправкой кода регистрации",
            "description": "Сколько нужно подождать при регистрации по номеру телефона, прежде чем можно отправить "
            "ещё один код. Не дольше срока действия кода регистрации.",
            "warning": "Чем короче ожидание, тем больше платных SMS может вызвать один человек.",
        },
    },
    "PHONE_OTP_MAX_ATTEMPTS": {
        "uz": {
            "label": "Bloklanguncha noto'g'ri ro'yxatdan o'tish kodlari",
            "description": "Nechta noto'g'ri kod telefon raqami bilan ro'yxatdan o'tishni ro'yxatdan o'tish kodi "
            "bloklanish muddatiga bloklaydi.",
        },
        "ru": {
            "label": "Неверных кодов регистрации до блокировки",
            "description": "Сколько неверных кодов блокируют регистрацию по номеру телефона на срок блокировки кода "
            "регистрации.",
        },
    },
    "PHONE_OTP_LOCKOUT_DURATION": {
        "uz": {
            "label": "Ro'yxatdan o'tish kodi bloklanish muddati",
            "description": "Juda ko'p noto'g'ri koddan keyin telefon raqami qancha vaqt ro'yxatdan o'tishni yakunlay "
            "olmaydi va noto'g'ri kod shu blokka qancha vaqt hisobga olinadi.",
        },
        "ru": {
            "label": "Срок блокировки кода регистрации",
            "description": "Сколько времени номер телефона не может завершить регистрацию после слишком многих "
            "неверных кодов и сколько времени неверный код учитывается для этой блокировки.",
        },
    },
    "ESKIZ_FROM": {
        "uz": {
            "label": "SMS yuboruvchi nomi",
            "description": "Eskiz orqali yuboriladigan kodli SMS'larda ko'rinadigan yuboruvchi. SMS faqat bir "
            "martalik kodlar uchun ishlatiladi.",
            "warning": "Bu Eskiz shu hisob uchun tasdiqlagan yuboruvchi nomi bo'lishi shart, aks holda kodli SMS'lar "
            "yuborilmaydi.",
        },
        "ru": {
            "label": "Имя отправителя SMS",
            "description": "Отправитель, которого видят в SMS с кодами, отправленных через Eskiz. SMS используются "
            "только для одноразовых кодов.",
            "warning": "Это должно быть имя отправителя, одобренное Eskiz для этого аккаунта, иначе ни одно SMS с "
            "кодом не будет отправлено.",
        },
    },
    "VERIFICATION_LINK_TTL_HOURS": {
        "uz": {
            "label": "Email havolasining amal qilish muddati",
            "description": "Email'ni tasdiqlash havolasi yoki parolni tiklash havolasi qancha vaqt ishlaydi. Xatlar "
            "mijozga aynan shu raqamni aytadi.",
        },
        "ru": {
            "label": "Срок действия ссылки из письма",
            "description": "Сколько работает ссылка подтверждения email или ссылка для восстановления пароля. Письма "
            "называют клиенту именно это число.",
        },
    },
    "PENDING_PHONE_TTL_SECONDS": {
        "uz": {
            "label": "Yangi telefon raqamini kutish",
            "description": "Tizimga kirgan mijoz qo'shayotgan yoki almashtirayotgan telefon raqami kodini qancha "
            "kutadi, shundan keyin mijoz qaytadan boshlashi kerak. Tasdiqlash kodining muddatidan kam emas.",
        },
        "ru": {
            "label": "Ожидание нового номера телефона",
            "description": "Сколько номер телефона, который вошедший клиент добавляет или на который меняет номер, "
            "ждёт свой код, прежде чем клиенту придётся начать заново. Не меньше срока действия кода подтверждения.",
        },
    },
    "PHONE_LINK_TTL_SECONDS": {
        "uz": {
            "label": "Botda hisob bog'lashni kutish",
            "description": "Bot mijozining sayt hisobini bog'lash so'rovi SMS kodini qancha kutadi. Tasdiqlash "
            "kodining muddatidan kam emas.",
        },
        "ru": {
            "label": "Ожидание привязки аккаунта в боте",
            "description": "Сколько запрос клиента бота на привязку аккаунта сайта ждёт свой SMS-код. Не меньше срока "
            "действия кода подтверждения.",
        },
    },
    "SESSION_RECORD_ACTIVE_HOURS": {
        "uz": {
            "label": "Kirish yozuvining faol vaqti",
            "description": "Yangi kirish sessiyalar ro'yxatida va sessiyalarni tozalashda qancha vaqt faol "
            "hisoblanadi. U hech kimni tizimdan chiqarmaydi: kirish qancha davom etishini tokenlar muddati belgilaydi.",
        },
        "ru": {
            "label": "Время активности записи о входе",
            "description": "Сколько новый вход считается активным в списках сессий и при очистке сессий. Он никого не "
            "выводит из системы: сколько длится вход, задают сроки действия токенов.",
        },
    },
    "SESSION_RECORD_MIN_LIFETIME_DAYS": {
        "uz": {
            "label": "Kirish sessiyasini kamida saqlash",
            "description": "Server kirish sessiyasini saqlaydigan eng qisqa muddat; u kirishni yangilash va odamning "
            "tizimga kirgan qurilmalari ro'yxati uchun kerak. Kirishi uzoqroq davom etadigan sessiya kirish "
            "tugaguncha saqlanadi. Kunlik tozalash bundan eski va kirishi tugagan sessiyalarni o'chiradi.",
        },
        "ru": {
            "label": "Хранить сессию входа не меньше",
            "description": "Наименьший срок, в течение которого сервер хранит сессию входа: она нужна для продления "
            "входа и списка устройств, с которых человек вошёл. Сессия входа, который длится дольше, хранится до его "
            "окончания. Ежедневная очистка удаляет сессии старше этого срока, вход которых закончился.",
        },
    },
    "JWT_ACCESS_TOKEN_EXPIRES": {
        "uz": {
            "label": "Kirish tokenining amal qilish muddati",
            "description": "Bitta kirish tokeni saytda, admin panelda va botlarda qancha vaqt ishlaydi. Kirish davom "
            "etar ekan, ular uni kirish tokeni yordamida o'zlari yangilaydi, shuning uchun muddat tugaganda hech kim "
            "tizimdan chiqib ketmaydi; muddat qisqarsa, yangilash ko'payadi. O'zgarishdan keyin berilgan tokenlarga "
            "qo'llanadi.",
        },
        "ru": {
            "label": "Срок действия токена доступа",
            "description": "Сколько работает один токен доступа на сайте, в админ-панели и в ботах. Пока вход "
            "действует, они сами обновляют его с помощью токена входа, поэтому окончание срока никого не выводит из "
            "системы; чем короче срок, тем чаще обновления. Действует для токенов, выданных после изменения.",
        },
    },
    "JWT_REFRESH_TOKEN_EXPIRES": {
        "uz": {
            "label": "Kirishning amal qilish muddati",
            "description": "Saytda va admin panelda kirish qancha vaqt davom etadi, shundan keyin qaytadan kirish "
            "kerak; botlar o'zlari qaytadan kiradi. O'zgarish undan keyingi kirishlarga qo'llanadi: mavjud kirishlar "
            "o'zlariga berilgan tugash vaqtini saqlab qoladi.",
        },
        "ru": {
            "label": "Срок действия входа",
            "description": "Сколько длится вход на сайте и в админ-панели, прежде чем нужно войти снова; боты входят "
            "заново сами. Изменение действует для входов после него: уже существующие входы сохраняют выданный им "
            "срок окончания.",
        },
    },
    "TOKEN_REFRESH_BUFFER_SECONDS": {
        "uz": {
            "label": "Botlarning tokenni oldindan yangilashi",
            "description": "Kirish tokeni tugashidan qancha oldin mijozlar boti va xodimlar boti uni yangilaydi, toki "
            "tugma bosilganda muddati o'tgan tokenga duch kelinmasin. Kirish tokenining muddatidan qisqa.",
        },
        "ru": {
            "label": "Досрочное обновление токена ботами",
            "description": "За сколько до окончания токена доступа клиентский бот и бот сотрудников обновляют его, "
            "чтобы нажатие кнопки не наткнулось на просроченный токен. Короче срока действия токена доступа.",
        },
    },
    "SESSION_RECORD_RETENTION_DAYS": {
        "uz": {
            "label": "Tugagan kirish yozuvlarini saqlash",
            "description": "Tugagan kirish yozuvlari (sessiyalar ro'yxati) muddati o'tganidan shuncha kun keyin "
            "kundalik sessiyalarni tozalashda o'chiriladi.",
        },
        "ru": {
            "label": "Хранить завершённые записи о входе",
            "description": "Завершённые записи о входе (списки сессий) удаляются ежедневной очисткой сессий через "
            "столько дней после истечения их срока.",
        },
    },
    "INACTIVE_USER_AFTER_DAYS": {
        "uz": {
            "label": "Hisoblarni nofaol qilish muddati",
            "description": "Shuncha kun davomida kirmagan va undan oldinroq yaratilgan hisob haftalik nofaol "
            "hisoblarni tozalashda nofaol qilinadi va uning ochiq kirishlari tugatiladi. Nofaol hisob admin uni "
            "qayta faol qilmaguncha tizimga kira olmaydi. Xodimlar hisoblari o'tkazib yuboriladi.",
            "warning": "Kichikroq son keyingi haftalik tozalashda haqiqiy mijozlarni nofaol qiladi; nofaol hisob admin "
            "uni qayta faol qilmaguncha tizimga kira olmaydi.",
        },
        "ru": {
            "label": "Делать аккаунты неактивными через",
            "description": "Аккаунт, в который не входили столько дней и который создан раньше этого срока, "
            "еженедельная очистка неактивных аккаунтов делает неактивным и завершает его открытые входы. Неактивный "
            "аккаунт не может войти, пока администратор снова не сделает его активным. Аккаунты сотрудников "
            "пропускаются.",
            "warning": "Меньшее число сделает неактивными реальных клиентов при следующей еженедельной очистке; "
            "неактивный аккаунт не может войти, пока администратор снова не сделает его активным.",
        },
    },
    "BOT_STATE_RETENTION_DAYS": {
        "uz": {
            "label": "Botning saqlangan holatini tozalash muddati",
            "description": "Mijozlar botini bloklagan yoki to'xtatgan va undan shuncha kun foydalanmagan mijozning "
            "botdagi saqlangan suhbat holati haftalik nofaol hisoblarni tozalashda o'chiriladi.",
        },
        "ru": {
            "label": "Очищать сохранённое состояние бота через",
            "description": "У клиента, который заблокировал или остановил клиентского бота и не пользовался им "
            "столько дней, еженедельная очистка неактивных аккаунтов стирает сохранённое состояние диалога с ботом.",
        },
    },
    "EMAIL_VERIFICATION_TOKEN_RETENTION_DAYS": {
        "uz": {
            "label": "Ishlatilmagan email tasdiqlash tokenlarini tozalash muddati",
            "description": "Email'ini tasdiqlamagan hisobdagi ishlatilmagan tasdiqlash tokeni ro'yxatdan o'tgandan "
            "shuncha kun keyin kundalik tozalashda o'chiriladi. Bu faqat tartib saqlash: xatdagi havola qancha "
            "ishlashini email havolasining muddati belgilaydi.",
        },
        "ru": {
            "label": "Очищать неиспользованные токены подтверждения email через",
            "description": "У аккаунта, который не подтвердил email, неиспользованный токен подтверждения стирается "
            "ежедневной очисткой через столько дней после регистрации. Это лишь уборка: сколько работает ссылка из "
            "письма, задаёт срок действия ссылки из письма.",
        },
    },
    "MAX_CONTENT_LENGTH": {
        "uz": {
            "label": "Eng katta yuklama",
            "description": "Backend qabul qiladigan eng katta so'rov, baytlarda (1048576 bayt = 1 MB): undan katta "
            "rasm, hujjat yoki qo'llab-quvvatlash ilovasi rad etiladi. Admin panelda mahsulot rasmini tanlash oynasi "
            "undan katta rasmni yuklashdan oldin rad etadi (o'zgarishdan keyin admin panelni qayta yuklang). nginx "
            "50 MB dan kattasini backendga yetib kelmasdan rad etadi, shuning uchun undan katta qiymat ta'sir "
            "qilmaydi.",
        },
        "ru": {
            "label": "Максимальный размер загрузки",
            "description": "Самый большой запрос, который принимает backend, в байтах (1048576 байт = 1 МБ): фото, "
            "документ или вложение поддержки больше этого отклоняются. Выбор фото товара в панели администратора "
            "отклоняет изображение больше этого ещё до загрузки (после изменения перезагрузите панель). nginx "
            "отклоняет всё больше 50 МБ ещё до backend, поэтому большее значение ни на что не влияет.",
        },
    },
    "ALLOWED_EXTENSIONS": {
        "uz": {
            "label": "Ruxsat etilgan fayl turlari",
            "description": "Yuklashlar va xodimlar qo'llab-quvvatlash qutisining Telegram bo'limidan mijozlarga "
            "yuboradigan ilovalar uchun qabul qilinadigan fayl turlari, kengaytma bo'yicha. Faqat rasm va hujjat "
            "turlarini tanlash mumkin.",
        },
        "ru": {
            "label": "Разрешённые типы файлов",
            "description": "Типы файлов по расширению, которые принимаются при загрузке и во вложениях, которые "
            "сотрудники отправляют клиентам с вкладки Telegram во входящих поддержки. Можно выбрать только типы "
            "изображений и документов.",
        },
    },
    "SUPPORT_EMAIL_ATTACHMENT_EXTENSIONS": {
        "uz": {
            "label": "Email javoblaridagi fayl turlari",
            "description": "Xodimlar qo'llab-quvvatlash qutisining Email bo'limida javobga ilova qila oladigan fayl "
            "turlari, kengaytma bo'yicha. Boshqa barcha yuklashlar yuqoridagi ruxsat etilgan fayl turlariga amal "
            "qiladi.",
        },
        "ru": {
            "label": "Типы файлов в ответах по email",
            "description": "Типы файлов по расширению, которые сотрудники могут приложить к ответу на вкладке Email "
            "во входящих поддержки. Для всех остальных загрузок действуют разрешённые типы файлов выше.",
        },
    },
    "REGISTER_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan soatiga email orqali ro'yxatdan o'tishlar",
            "description": "Bitta internet manzil bir soatda saytda email orqali nechta ro'yxatdan o'tish yubora "
            "olishi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha soat tugaguncha rad etiladi. Bitta manzildan "
            "ko'p odam foydalanishi mumkin, masalan ofis yoki mobil tarmoq.",
        },
        "ru": {
            "label": "Регистраций по email в час с одного адреса",
            "description": "Сколько регистраций на сайте по email один интернет-адрес может отправить за час, считая "
            "с первой. Остальные отклоняются, пока этот час не закончится. Одним адресом могут пользоваться многие "
            "люди, например офис или мобильная сеть.",
        },
    },
    "LOGIN_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan soatiga kirish urinishlari",
            "description": "Bitta internet manzil bir soatda saytga va admin panelga nechta kirish urinishi, to'g'ri "
            "yoki noto'g'ri, qila olishi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha soat tugaguncha rad "
            "etiladi. Noto'g'ri parollardan keyingi hisob bloklanishi alohida va hisob bo'yicha sanaladi.",
        },
        "ru": {
            "label": "Попыток входа в час с одного адреса",
            "description": "Сколько попыток входа на сайт и в панель администратора, верных или нет, один "
            "интернет-адрес может сделать за час, считая с первой. Остальные отклоняются, пока этот час не "
            "закончится. Блокировка аккаунта после неверных паролей отдельная и считается по аккаунту.",
        },
    },
    "PHONE_SIGNUP_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan 10 daqiqada telefon orqali ro'yxatdan o'tishlar",
            "description": "Bitta internet manzil 10 daqiqada telefon raqami orqali nechta ro'yxatdan o'tishni "
            "boshlay olishi (har biri SMS kod yuboradi), birinchisidan boshlab sanaladi. Ortiqchasi o'sha 10 daqiqa "
            "tugaguncha rad etiladi.",
            "warning": _MORE_SMS["uz"],
        },
        "ru": {
            "label": "Регистраций по телефону за 10 минут с одного адреса",
            "description": "Сколько регистраций по номеру телефона, каждая из которых отправляет SMS-код, один "
            "интернет-адрес может начать за 10 минут, считая с первой. Остальные отклоняются, пока эти 10 минут не "
            "закончатся.",
            "warning": _MORE_SMS["ru"],
        },
    },
    "PHONE_SIGNUP_VERIFY_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan 10 daqiqada ro'yxatdan o'tish kodini tekshirishlar",
            "description": "Bitta internet manzil 10 daqiqada nechta ro'yxatdan o'tish kodini, to'g'ri yoki "
            "noto'g'ri, yubora olishi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha 10 daqiqa tugaguncha rad "
            "etiladi. Noto'g'ri kodlardan keyingi bloklash alohida va telefon raqami bo'yicha sanaladi.",
        },
        "ru": {
            "label": "Проверок кода регистрации за 10 минут с одного адреса",
            "description": "Сколько кодов регистрации, верных или нет, один интернет-адрес может отправить за 10 "
            "минут, считая с первого. Остальные отклоняются, пока эти 10 минут не закончатся. Блокировка после "
            "неверных кодов отдельная и считается по номеру телефона.",
        },
    },
    "PHONE_SIGNUP_RESEND_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan 5 daqiqada ro'yxatdan o'tish kodini qayta yuborish",
            "description": "Bitta internet manzil 5 daqiqada necha marta yangi ro'yxatdan o'tish kodini so'ray "
            "olishi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha 5 daqiqa tugaguncha rad etiladi. Har bir "
            "raqam uchun kodni qayta yuborishdan oldingi kutish baribir amal qiladi.",
            "warning": _MORE_SMS["uz"],
        },
        "ru": {
            "label": "Повторных кодов регистрации за 5 минут с одного адреса",
            "description": "Сколько раз один интернет-адрес может запросить новый код регистрации за 5 минут, считая "
            "с первого. Остальные отклоняются, пока эти 5 минут не закончатся. Ожидание перед повторной отправкой "
            "кода для каждого номера по-прежнему действует.",
            "warning": _MORE_SMS["ru"],
        },
    },
    "SMS_CODE_RATE_LIMIT": {
        "uz": {
            "label": "Hisob uchun daqiqasiga telefonni tasdiqlash kodlari",
            "description": "Tizimga kirgan bitta mijoz saytda yoki mijozlar botida telefon raqamini tasdiqlash yoki "
            "qo'shish uchun bir daqiqada nechta SMS kod so'ray olishi, birinchisidan boshlab sanaladi. Ortiqchasi "
            "o'sha daqiqa tugaguncha rad etiladi. Hisob bo'yicha sanaladi, shuning uchun bitta internet manzildan "
            "foydalanadigan mijozlar (mijozlar botining barcha so'rovlari botning bitta manzilidan keladi) bir-"
            "birining sonini sarflamaydi.",
            "warning": "Kattaroq son bir kishiga ko'proq pullik SMS yubortirishga imkon beradi.",
        },
        "ru": {
            "label": "Кодов подтверждения телефона в минуту на аккаунт",
            "description": "Сколько SMS-кодов один вошедший клиент может запросить за минуту, считая с первого, "
            "чтобы подтвердить или добавить номер телефона на сайте или в клиентском боте. Остальные отклоняются, "
            "пока эта минута не закончится. Считается по аккаунту, поэтому клиенты с общим интернет-адресом (все "
            "запросы клиентского бота идут с одного адреса бота) не расходуют лимит друг друга.",
            "warning": "Большее число позволяет одному человеку вызвать больше платных SMS.",
        },
    },
    "PHONE_VERIFY_RATE_LIMIT": {
        "uz": {
            "label": "Hisob uchun soatiga telefonni tasdiqlash kodini tekshirishlar",
            "description": "Tizimga kirgan bitta mijoz saytda yoki mijozlar botida bir soatda nechta telefonni "
            "tasdiqlash kodini, to'g'ri yoki noto'g'ri, yubora olishi, birinchisidan boshlab sanaladi. Ortiqchasi "
            "o'sha soat tugaguncha rad etiladi. Hisob bo'yicha sanaladi, shuning uchun bitta internet manzildan "
            "foydalanadigan mijozlar bir-birining sonini sarflamaydi.",
        },
        "ru": {
            "label": "Проверок кода подтверждения телефона в час на аккаунт",
            "description": "Сколько кодов подтверждения телефона, верных или нет, один вошедший клиент может "
            "отправить за час, считая с первого, на сайте или в клиентском боте. Остальные отклоняются, пока этот "
            "час не закончится. Считается по аккаунту, поэтому клиенты с общим интернет-адресом не расходуют лимит "
            "друг друга.",
        },
    },
    "VERIFICATION_RESEND_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan soatiga tasdiqlashni qayta yuborish",
            "description": "Bitta internet manzil bir soatda necha marta yangi email tasdiqlash xatini va, alohida "
            "sanab, yangi SMS tasdiqlash kodini so'ray olishi; har biri birinchisidan boshlab sanaladi. Ortiqchasi "
            "o'sha soat tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Повторных подтверждений в час с одного адреса",
            "description": "Сколько раз один интернет-адрес может запросить за час новое письмо для подтверждения "
            "email и, отдельно, новый SMS-код подтверждения; каждое считается с первого. Остальные отклоняются, пока "
            "этот час не закончится.",
        },
    },
    "PASSWORD_RESET_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan soatiga parolni tiklash so'rovlari",
            "description": "Bitta internet manzil bir soatda nechta “parolni unutdim” so'rovini yubora olishi, "
            "birinchisidan boshlab sanaladi. Ortiqchasi o'sha soat tugaguncha rad etiladi, shunda hech kim pochta "
            "qutisini tiklash xatlari bilan to'ldira olmaydi.",
        },
        "ru": {
            "label": "Запросов восстановления пароля в час с одного адреса",
            "description": "Сколько запросов «забыли пароль» один интернет-адрес может отправить за час, считая с "
            "первого. Остальные отклоняются, пока этот час не закончится, чтобы никто не мог завалить почтовый ящик "
            "письмами для сброса.",
        },
    },
    "PHONE_CHANGE_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan soatiga telefon raqamini almashtirishlar",
            "description": "Bitta internet manzil bir soatda telefon raqamini almashtirish bo'yicha nechta so'rov "
            "yubora olishi (har biri yangi raqamga SMS kod yuboradi), birinchisidan boshlab sanaladi. Ortiqchasi "
            "o'sha soat tugaguncha rad etiladi.",
            "warning": _MORE_SMS["uz"],
        },
        "ru": {
            "label": "Смен номера телефона в час с одного адреса",
            "description": "Сколько запросов на смену номера телефона, каждый из которых отправляет SMS-код на новый "
            "номер, один интернет-адрес может отправить за час, считая с первого. Остальные отклоняются, пока этот "
            "час не закончится.",
            "warning": _MORE_SMS["ru"],
        },
    },
    "TELEGRAM_LINK_RATE_LIMIT": {
        "uz": {
            "label": "Hisob bo'yicha 10 daqiqada Telegram havolasi so'rovlari",
            "description": "Saytga kirgan mijoz 10 daqiqada necha marta hisobini Telegramga ulaydigan havola so'ray "
            "olishi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha 10 daqiqa tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Запросов ссылки на Telegram за 10 минут на аккаунт",
            "description": "Сколько раз вошедший на сайт клиент может запросить ссылку, которая привязывает его "
            "аккаунт к Telegram, за 10 минут, считая с первого. Остальные отклоняются, пока эти 10 минут не "
            "закончатся.",
        },
    },
    "BOT_LOGIN_RATE_LIMIT": {
        "uz": {
            "label": "Telegram foydalanuvchisi uchun soatiga mijozlar boti kirishlari",
            "description": "Mijozlar boti bir soatda bitta Telegram foydalanuvchisini serverga necha marta kirita "
            "olishi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha soat tugaguncha rad etiladi. Bot kirish "
            "muddati tugaganda o'zi qayta kiradi.",
            "warning": "Juda kichik son faol mijoz uchun botni o'sha soat tugaguncha ishlamay qoldiradi.",
        },
        "ru": {
            "label": "Входов клиентского бота в час на пользователя Telegram",
            "description": "Сколько раз клиентский бот может войти на сервер за одного пользователя Telegram за час, "
            "считая с первого. Остальные отклоняются, пока этот час не закончится. Бот входит сам, когда срок его "
            "входа заканчивается.",
            "warning": "Слишком малое число останавливает бот для активного клиента до конца этого часа.",
        },
    },
    "BOT_SIGNUP_RATE_LIMIT": {
        "uz": {
            "label": "Telegram foydalanuvchisi uchun soatiga mijozlar boti ro'yxatdan o'tish so'rovlari",
            "description": "Mijozlar boti bitta Telegram foydalanuvchisi uchun bir soatda nechta ro'yxatdan o'tish "
            "so'rovini yubora olishi: hisob yaratish va, alohida sanab, telefon raqami bandligini tekshirish; har "
            "biri birinchisidan boshlab sanaladi. Ortiqchasi o'sha soat tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Запросов регистрации клиентского бота в час на пользователя Telegram",
            "description": "Сколько запросов регистрации клиентский бот может отправить за одного пользователя "
            "Telegram за час: создание аккаунта и, отдельно, проверка, свободен ли номер телефона; каждое считается "
            "с первого. Остальные отклоняются, пока этот час не закончится.",
        },
    },
    "BOT_PHONE_LINK_CODE_RATE_LIMIT": {
        "uz": {
            "label": "Telegram foydalanuvchisi uchun soatiga botda hisobni ulash kodlari",
            "description": "Mijozlar boti foydalanuvchisi botni mavjud sayt hisobiga ulash uchun bir soatda nechta "
            "SMS kod so'ray olishi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha soat tugaguncha rad etiladi.",
            "warning": _MORE_SMS["uz"],
        },
        "ru": {
            "label": "Кодов привязки аккаунта в боте в час на пользователя Telegram",
            "description": "Сколько SMS-кодов пользователь клиентского бота может запросить за час, считая с первого, "
            "чтобы привязать бот к существующему аккаунту на сайте. Остальные отклоняются, пока этот час не "
            "закончится.",
            "warning": _MORE_SMS["ru"],
        },
    },
    "BOT_PHONE_LINK_VERIFY_RATE_LIMIT": {
        "uz": {
            "label": "Telegram foydalanuvchisi uchun soatiga botda hisobni ulash kodini tekshirishlar",
            "description": "Mijozlar boti foydalanuvchisi bir soatda nechta hisobni ulash kodini, to'g'ri yoki "
            "noto'g'ri, yubora olishi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha soat tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Проверок кода привязки аккаунта в боте в час на пользователя Telegram",
            "description": "Сколько кодов привязки аккаунта, верных или нет, пользователь клиентского бота может "
            "отправить за час, считая с первого. Остальные отклоняются, пока этот час не закончится.",
        },
    },
    "STAFF_CREATE_USER_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan soatiga adminlar yaratadigan hisoblar",
            "description": "Adminlar serverning “foydalanuvchi yaratish” API'si orqali bitta internet manzildan "
            "bir soatda nechta hisob yarata olishi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha soat "
            "tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Аккаунтов, создаваемых администраторами, в час с одного адреса",
            "description": "Сколько аккаунтов администраторы могут создать через API сервера «создать пользователя» "
            "с одного интернет-адреса за час, считая с первого. Остальные отклоняются, пока этот час не закончится.",
        },
    },
    "ACCOUNT_EXPORT_RATE_LIMIT": {
        "uz": {
            "label": "Hisob bo'yicha soatiga hisob ma'lumotlarini yuklab olish",
            "description": "Tizimga kirgan mijoz saytdagi hisob sahifasidan bir soatda necha marta hisobining "
            "barcha ma'lumotlarini yuklab olishi mumkin, birinchisidan boshlab sanaladi. Ortiqchasi o'sha soat "
            "tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Выгрузок данных аккаунта в час на аккаунт",
            "description": "Сколько раз вошедший клиент может скачать все данные своего аккаунта со страницы "
            "аккаунта на сайте за час, считая с первого. Остальные отклоняются, пока этот час не закончится.",
        },
    },
    "BOT_WEB_LINK_RATE_LIMIT": {
        "uz": {
            "label": "Telegram foydalanuvchisi uchun soatiga botda sayt havolasini tekshirishlar",
            "description": "Mijozlar boti bitta Telegram foydalanuvchisi uchun bir soatda necha marta sayt hisobini "
            "mijozning Telegramiga ulaydigan havolani tekshira va, alohida sanab, ishlata olishi; har biri "
            "birinchisidan boshlab sanaladi. Ortiqchasi o'sha soat tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Проверок ссылки на сайт в боте в час на пользователя Telegram",
            "description": "Сколько раз клиентский бот может проверить и, отдельно, использовать ссылку, которая "
            "привязывает аккаунт на сайте к Telegram клиента, за одного пользователя Telegram за час; каждое "
            "считается с первого. Остальные отклоняются, пока этот час не закончится.",
        },
    },
    # ── Payment request limits ──
    "CARD_TOKENIZE_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan daqiqasiga karta tekshiruvlari",
            "description": "Tizimga kirgan mijozlar bitta internet manzildan bir daqiqada bank kartasini Payme "
            "orqali tekshirishga necha marta yubora olishi, birinchisidan boshlab sanaladi. Har bir tekshiruv karta "
            "egasiga SMS kod yuborishi mumkin. Ortiqchasi daqiqa tugaguncha rad etiladi.",
            "warning": _MORE_SMS["uz"],
        },
        "ru": {
            "label": "Проверок карты в минуту с одного адреса",
            "description": "Сколько раз вошедшие клиенты могут отправить банковскую карту на проверку в Payme с "
            "одного интернет-адреса за минуту, считая с первой. Каждая проверка может отправить владельцу карты "
            "SMS-код. Остальные отклоняются, пока минута не закончится.",
            "warning": _MORE_SMS["ru"],
        },
    },
    "CARD_SAVE_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan daqiqasiga karta saqlashlar",
            "description": "Tizimga kirgan mijozlar bitta internet manzildan bir daqiqada bank kartasini necha "
            "marta saqlay va, alohida sanab, karta tokenini yarata olishi; har biri birinchisidan boshlab "
            "sanaladi. Ortiqchasi daqiqa tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Сохранений карты в минуту с одного адреса",
            "description": "Сколько раз вошедшие клиенты могут сохранить банковскую карту и, отдельно, создать "
            "токен карты с одного интернет-адреса за минуту; каждое считается с первого. Остальные отклоняются, "
            "пока минута не закончится.",
        },
    },
    "CARD_CODE_SEND_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan daqiqasiga karta SMS kodlari",
            "description": "Tizimga kirgan mijozlar bitta internet manzildan bir daqiqada nechta kartani tasdiqlash "
            "SMS kodini so'ray olishi: birinchi kod va, alohida sanab, qayta yuborilgan kod; har biri "
            "birinchisidan boshlab sanaladi. Ortiqchasi daqiqa tugaguncha rad etiladi.",
            "warning": _MORE_SMS["uz"],
        },
        "ru": {
            "label": "SMS-кодов для карты в минуту с одного адреса",
            "description": "Сколько SMS-кодов подтверждения карты вошедшие клиенты могут запросить с одного "
            "интернет-адреса за минуту: первый код и, отдельно, повторный; каждое считается с первого. Остальные "
            "отклоняются, пока минута не закончится.",
            "warning": _MORE_SMS["ru"],
        },
    },
    "CARD_CODE_VERIFY_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan daqiqasiga karta kodini tekshirishlar",
            "description": "Tizimga kirgan mijozlar bitta internet manzildan bir daqiqada nechta kartani tasdiqlash "
            "kodini, to'g'ri yoki noto'g'ri, yubora olishi, birinchisidan boshlab sanaladi. Ortiqchasi daqiqa "
            "tugaguncha rad etiladi. Payme baribir har bir karta uchun bir nechta noto'g'ri kodgagina ruxsat "
            "beradi.",
        },
        "ru": {
            "label": "Проверок кода карты в минуту с одного адреса",
            "description": "Сколько кодов подтверждения карты, верных или неверных, вошедшие клиенты могут "
            "отправить с одного интернет-адреса за минуту, считая с первого. Остальные отклоняются, пока минута не "
            "закончится. Payme всё равно допускает лишь несколько неверных кодов на карту.",
        },
    },
    "PAYMENT_WEBHOOK_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan daqiqasiga to'lov provayderi xabarlari",
            "description": "Server bitta internet manzildan bir daqiqada nechta to'lov xabarini (Payme, Click) "
            "qabul qilishi, birinchisidan boshlab sanaladi. Undan oshsa, server daqiqa tugaguncha \"band, keyinroq "
            "qayta urinib ko'ring\" deb javob beradi va provayder o'sha xabarlarni qayta yuboradi. To'lov "
            "provayderlari bir nechta manzildan yuboradi, shuning uchun bu ularning deyarli barcha xabarlarini "
            "sanaydi. To'lovlar > To'lov tizimlaridan xabarlar bo'limida har bir provayder uchun alohida chegara bor.",
            "warning": "Juda kichik son gavjum paytlarda Click va Payme to'lov tasdiqlarini kechiktiradi.",
        },
        "ru": {
            "label": "Сообщений платёжных систем в минуту с одного адреса",
            "description": "Сколько платёжных сообщений (Payme, Click) сервер принимает с одного интернет-адреса "
            "за минуту, считая с первого. Сверх него сервер до конца минуты отвечает «занят, повторите позже», и "
            "платёжная система присылает эти сообщения снова. Платёжные системы отправляют с немногих адресов, "
            "поэтому здесь считаются почти все их сообщения. В разделе Платежи > Уведомления платёжных систем есть "
            "отдельное ограничение на каждую платёжную систему.",
            "warning": "Слишком малое число задерживает подтверждения оплат Click и Payme в часы нагрузки.",
        },
    },
    # ── Admin and staff request limits ──
    "REPORT_EXPORT_RATE_LIMIT": {
        "uz": {
            "label": "Hisob uchun 30 daqiqada hisobot yuklab olishlar",
            "description": "Bitta admin 30 daqiqada Hisobotlar sahifasida nechta hisobot va, alohida sanab, nechta "
            "tahlil eksportini yarata olishi; har biri birinchisidan boshlab sanaladi. Ortiqchasi o'sha 30 daqiqa "
            "tugaguncha rad etiladi. Katta hisobotlar serverni yuklaydi.",
        },
        "ru": {
            "label": "Выгрузок отчётов за 30 минут на аккаунт",
            "description": "Сколько отчётов один администратор может сформировать на странице Отчёты за 30 минут "
            "и, отдельно, сколько выгрузок аналитики; каждое считается с первого. Остальные отклоняются, пока эти "
            "30 минут не закончатся. Большие отчёты нагружают сервер.",
        },
    },
    "CUSTOM_REPORT_RATE_LIMIT": {
        "uz": {
            "label": "Hisob uchun soatiga maxsus tahlil hisobotlari",
            "description": "Bitta admin yoki menejer bir soatda nechta maxsus tahlil hisobotini tuza olishi, "
            "birinchisidan boshlab sanaladi. Ortiqchasi soat tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Пользовательских отчётов аналитики в час на аккаунт",
            "description": "Сколько пользовательских отчётов аналитики один администратор или менеджер может "
            "построить за час, считая с первого. Остальные отклоняются, пока час не закончится.",
        },
    },
    "ADMIN_BULK_ACTION_RATE_LIMIT": {
        "uz": {
            "label": "Hisob uchun 10 daqiqada ommaviy amallar",
            "description": "Bitta admin admin panelida 10 daqiqada nechta ommaviy amalni (bir vaqtda ko'plab "
            "foydalanuvchi, buyurtma yoki mahsulot ustida) bajara olishi, birinchisidan boshlab sanaladi. "
            "Ortiqchasi o'sha 10 daqiqa tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Массовых действий за 10 минут на аккаунт",
            "description": "Сколько массовых действий (над многими пользователями, заказами или товарами сразу) "
            "один администратор может выполнить в админ-панели за 10 минут, считая с первого. Остальные "
            "отклоняются, пока эти 10 минут не закончатся.",
        },
    },
    "ORDER_BULK_ACTION_RATE_LIMIT": {
        "uz": {
            "label": "Hisob uchun 5 daqiqada buyurtmalar ustida ommaviy amallar",
            "description": "Bitta hisob buyurtmalar API orqali 5 daqiqada nechta ommaviy buyurtma amalini "
            "(bir vaqtda ko'plab buyurtmani tasdiqlash, bekor qilish, shoshilinch deb belgilash, haydovchiga "
            "biriktirish) bajara olishi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha 5 daqiqa tugaguncha rad "
            "etiladi.",
        },
        "ru": {
            "label": "Массовых действий с заказами за 5 минут на аккаунт",
            "description": "Сколько массовых действий с заказами (подтвердить, отменить, отметить срочными, "
            "назначить водителя многим заказам сразу) один аккаунт может выполнить через API заказов за 5 минут, "
            "считая с первого. Остальные отклоняются, пока эти 5 минут не закончатся.",
        },
    },
    "ORDER_EXPORT_RATE_LIMIT": {
        "uz": {
            "label": "Hisob uchun 10 daqiqada buyurtmalar eksporti",
            "description": "Bitta admin buyurtmalar API orqali 10 daqiqada nechta buyurtmalar eksportini qila "
            "olishi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha 10 daqiqa tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Выгрузок заказов за 10 минут на аккаунт",
            "description": "Сколько выгрузок заказов один администратор может сделать через API заказов за 10 "
            "минут, считая с первой. Остальные отклоняются, пока эти 10 минут не закончатся.",
        },
    },
    "ANNOUNCEMENT_RATE_LIMIT": {
        "uz": {
            "label": "Hisob uchun soatiga e'lonlar",
            "description": "Bitta menejer yoki admin admin panelidan bir soatda mijozlarga nechta e'lon yubora "
            "olishi, birinchisidan boshlab sanaladi. Ortiqchasi soat tugaguncha rad etiladi.",
            "warning": "Kattaroq son bitta hisobga barcha mijozlarga tez-tez xabar yuborishga imkon beradi.",
        },
        "ru": {
            "label": "Объявлений в час на аккаунт",
            "description": "Сколько объявлений клиентам один менеджер или администратор может отправить из "
            "админ-панели за час, считая с первого. Остальные отклоняются, пока час не закончится.",
            "warning": "Большее число позволяет одному аккаунту чаще писать всем клиентам.",
        },
    },
    "BULK_NOTIFICATION_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan soatiga ommaviy bildirishnomalar",
            "description": "Bildirishnomalar API orqali bitta internet manzildan bir soatda nechta ommaviy "
            "bildirishnoma (ko'plab foydalanuvchiga bitta xabar) yuborish mumkinligi, birinchisidan boshlab "
            "sanaladi. Ortiqchasi soat tugaguncha rad etiladi.",
            "warning": "Kattaroq son bir kishiga ko'plab mijozlarga tez-tez xabar yuborishga imkon beradi.",
        },
        "ru": {
            "label": "Массовых уведомлений в час с одного адреса",
            "description": "Сколько массовых уведомлений (одно сообщение многим пользователям) можно отправить "
            "через API уведомлений с одного интернет-адреса за час, считая с первого. Остальные отклоняются, пока "
            "час не закончится.",
            "warning": "Большее число позволяет одному человеку чаще писать многим клиентам.",
        },
    },
    "TEST_NOTIFICATION_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan 5 daqiqada sinov bildirishnomalari",
            "description": "Bitta internet manzildan 5 daqiqada nechta sinov bildirishnomasi (o'zingizga "
            "yuboriladigan xabar shabloni) yuborish mumkinligi, birinchisidan boshlab sanaladi. Ortiqchasi o'sha "
            "5 daqiqa tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Тестовых уведомлений за 5 минут с одного адреса",
            "description": "Сколько тестовых уведомлений (шаблон сообщения, отправленный себе) можно отправить с "
            "одного интернет-адреса за 5 минут, считая с первого. Остальные отклоняются, пока эти 5 минут не "
            "закончатся.",
        },
    },
    "BACKUP_RATE_LIMIT": {
        "uz": {
            "label": "Hisob uchun soatiga qo'lda zaxira nusxalar",
            "description": "Bitta super admin admin panelidan bir soatda nechta zaxira nusxani boshlay olishi, "
            "birinchisidan boshlab sanaladi. Ortiqchasi soat tugaguncha rad etiladi. Har bir zaxira nusxa server "
            "protsessori va diskidan foydalanadi.",
        },
        "ru": {
            "label": "Ручных резервных копий в час на аккаунт",
            "description": "Сколько резервных копий один суперадминистратор может запустить из админ-панели за "
            "час, считая с первой. Остальные отклоняются, пока час не закончится. Каждая копия нагружает процессор "
            "и диск сервера.",
        },
    },
    "SESSION_STATS_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan soatiga sessiya statistikasini ko'rishlar",
            "description": "Adminlar bitta internet manzildan bir soatda kirish sessiyalari statistikasini necha "
            "marta ocha olishi, birinchisidan boshlab sanaladi. Ortiqchasi soat tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Просмотров статистики сессий в час с одного адреса",
            "description": "Сколько раз администраторы могут открыть статистику сессий входа с одного "
            "интернет-адреса за час, считая с первого. Остальные отклоняются, пока час не закончится.",
        },
    },
    "SESSION_CLEANUP_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan soatiga sessiyalarni qo'lda tozalash",
            "description": "Adminlar bitta internet manzildan bir soatda kirish sessiyalarini qo'lda tozalashni "
            "necha marta boshlay olishi, birinchisidan boshlab sanaladi. Ortiqchasi soat tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Ручных очисток сессий в час с одного адреса",
            "description": "Сколько ручных очисток сессий входа администраторы могут запустить с одного "
            "интернет-адреса за час, считая с первой. Остальные отклоняются, пока час не закончится.",
        },
    },
    # ── Other request limits ──
    "RATELIMIT_DEFAULT": {
        "uz": {
            "label": "Boshqa har bir so'rov uchun chegara",
            "description": "Bitta internet manzil serverning har bir manziliga ma'lum vaqt ichida nechta so'rov "
            'yubora olishi, masalan "1000/hour" yoki "20/minute;1000/hour". Ortiqchasi o\'sha vaqt tugaguncha rad '
            "etiladi. Yuklangan fayllar kabi bir nechta manzilning o'z chegarasi bor; bu sahifadagi boshqa so'rov "
            "chegaralari bunga qo'shimcha ravishda sanaladi. Admin panelining o'zi yangilanadigan ro'yxatlari "
            "(qo'llab-quvvatlash xabarlari, dispetcherlik, yetkazib berish xaritasi, boshqaruv paneli, menyu "
            "hisoblagichlari, markirovka kodlari, tarjima ko'rsatkichlari) va to'lov provayderlarining xabarlari bu "
            "chegaraga bo'ysunmaydi. Veb-server oldinda o'zining alohida chegaralarini qo'llaydi: API uchun soniyasiga 10 so'rov, admin paneli uchun soniyasiga 40 va kirish hamda ro'yxatdan "
            "o'tish uchun daqiqasiga 5. Har bir chegara soatiga kamida 100 so'rovga ruxsat berishi kerak.",
            "warning": "Juda kichik chegara oddiy sahifalar va ilova so'rovlarini rad etadi; bitta manzildan "
            "ko'plab odamlar foydalanishi mumkin, masalan ofis yoki mobil tarmoq.",
        },
        "ru": {
            "label": "Ограничение для всех прочих запросов",
            "description": "Сколько запросов один интернет-адрес может сделать за период к любому одному адресу "
            'сервера, например "1000/hour" или "20/minute;1000/hour". Остальные отклоняются, пока период не '
            "закончится. У некоторых адресов, например у загруженных файлов, своё ограничение; прочие ограничения "
            "запросов на этой странице считаются дополнительно к этому. Самообновляющиеся списки админ-панели "
            "(обращения в поддержку, диспетчерская, карта доставки, панель управления, счётчики меню, коды "
            "маркировки, показатели переводов) и сообщения платёжных систем этим ограничением не охватываются. "
            "Веб-сервер впереди применяет свои, "
            "отдельные ограничения: 10 запросов в секунду для API, 40 в секунду для админ-панели и 5 в минуту для "
            "входа и регистрации. Каждое ограничение должно допускать не меньше 100 запросов в час.",
            "warning": "Слишком малое ограничение отклоняет обычные страницы и запросы приложения; одним адресом "
            "могут пользоваться многие люди, например офис или мобильная сеть.",
        },
    },
    "UPLOADS_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan yuklangan fayllarni ochishlar",
            "description": "Bitta internet manzil ma'lum vaqt ichida nechta yuklangan faylni (mahsulot rasmlari, "
            'yetkazib berish suratlari, ilovalar) ocha olishi, masalan "5000/hour". Ortiqchasi o\'sha vaqt '
            "tugaguncha rad etiladi. Do'konning bitta sahifasi ko'plab rasmlarni ko'rsatishi mumkin. Har bir chegara "
            "soatiga kamida 1000 ta ochishga ruxsat berishi kerak.",
            "warning": "Juda kichik chegara do'kon va admin panelida rasmlarni ko'rinmay qoldiradi.",
        },
        "ru": {
            "label": "Открытий загруженных файлов с одного адреса",
            "description": "Сколько загруженных файлов (фото товаров, фото доставок, вложения) один "
            'интернет-адрес может открыть за период, например "5000/hour". Остальные отклоняются, пока период не '
            "закончится. Одна страница магазина может показывать много изображений. Каждое ограничение должно "
            "допускать не меньше 1000 открытий в час.",
            "warning": "Слишком малое ограничение оставляет магазин и админ-панель без изображений.",
        },
    },
    "SESSION_LIST_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan soatiga sessiyalar ro'yxatini ko'rishlar",
            "description": "Tizimga kirganlar bitta internet manzildan bir soatda o'z kirish sessiyalari "
            "ro'yxatini va, alohida sanab, adminlar hammaning ro'yxatini necha marta ko'ra olishi; har biri "
            "birinchisidan boshlab sanaladi. Ortiqchasi soat tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Просмотров списка сессий в час с одного адреса",
            "description": "Сколько раз вошедшие пользователи могут посмотреть список своих сессий входа и, "
            "отдельно, администраторы — список всех, с одного интернет-адреса за час; каждое считается с первого. "
            "Остальные отклоняются, пока час не закончится.",
        },
    },
    "SESSION_REVOKE_RATE_LIMIT": {
        "uz": {
            "label": "Bir manzildan soatiga sessiyadan chiqishlar",
            "description": "Tizimga kirganlar bitta internet manzildan bir soatda nechta alohida kirish sessiyasini "
            "tugata olishi, birinchisidan boshlab sanaladi. Ortiqchasi soat tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Завершений сессий в час с одного адреса",
            "description": "Сколько отдельных сессий входа вошедшие пользователи могут завершить с одного "
            "интернет-адреса за час, считая с первой. Остальные отклоняются, пока час не закончится.",
        },
    },
    "BULK_NOTIFICATION_TASK_RATE": {
        "uz": {
            "label": "Ommaviy bildirishnomalar sur'ati",
            "description": "Fon ishchisi ma'lum vaqt ichida nechta ommaviy bildirishnomani (adminning ko'plab "
            "mijozlarga bitta yuborishi) boshlashi. Ortiqchasi navbat kutadi, hech biri tashlab yuborilmaydi."
            + _RATE_TAIL["uz"],
            "warning": "Tezroq sur'at bir vaqtda ko'plab mijoz xabarlarini yuboradi va SMS, email yoki Telegram "
            "provayderi chegaralariga yetishi mumkin.",
        },
        "ru": {
            "label": "Темп массовых уведомлений",
            "description": "Сколько массовых уведомлений (одна отправка администратора многим клиентам) фоновый "
            "обработчик запускает за период. Остальные ждут своей очереди, ни одно не теряется." + _RATE_TAIL["ru"],
            "warning": "Более быстрый темп отправляет много сообщений клиентам сразу и может упереться в "
            "ограничения провайдера SMS, email или Telegram.",
        },
    },
    "VERIFICATION_MESSAGE_TASK_RATE": {
        "uz": {
            "label": "Tasdiqlash kodlari va email yuborish sur'ati",
            "description": "Fon ishchisi ma'lum vaqt ichida nechta tasdiqlash SMS kodi, ro'yxatdan o'tish kodi va "
            "email manzilini tekshirish xatini yuborishi. Ortiqchasi navbat kutadi, hech biri tashlab "
            "yuborilmaydi." + _RATE_TAIL["uz"],
            "warning": "Sekinroq sur'at odamlarni kodni uzoqroq kutishga majbur qiladi; tezrog'i esa so'rovlar "
            "to'lqini bir vaqtda ko'proq pullik SMS yuborishiga imkon beradi.",
        },
        "ru": {
            "label": "Темп отправки кодов подтверждения и писем",
            "description": "Сколько SMS-кодов подтверждения, кодов регистрации и писем для проверки email фоновый "
            "обработчик отправляет за период. Остальные ждут своей очереди, ни одно не теряется." + _RATE_TAIL["ru"],
            "warning": "Более медленный темп заставляет людей дольше ждать код; более быстрый позволяет всплеску "
            "запросов отправить сразу больше платных SMS.",
        },
    },
    "PASSWORD_RESET_EMAIL_TASK_RATE": {
        "uz": {
            "label": "Parolni tiklash xatlari sur'ati",
            "description": "Fon ishchisi ma'lum vaqt ichida nechta parolni tiklash xatini yuborishi. Ortiqchasi "
            "navbat kutadi, hech biri tashlab yuborilmaydi." + _RATE_TAIL["uz"],
            "warning": "Sekinroq sur'at odamlarni parolni tiklash xatini uzoqroq kutishga majbur qiladi.",
        },
        "ru": {
            "label": "Темп писем для сброса пароля",
            "description": "Сколько писем для сброса пароля фоновый обработчик отправляет за период. Остальные "
            "ждут своей очереди, ни одно не теряется." + _RATE_TAIL["ru"],
            "warning": "Более медленный темп заставляет людей дольше ждать письмо для сброса пароля.",
        },
    },
    "TRANSACTIONAL_NOTIFICATION_TASK_RATE": {
        "uz": {
            "label": "Buyurtma va yetkazib berish xabarlari sur'ati",
            "description": "Fon ishchisi ma'lum vaqt ichida nechta yetkazib berish holati, yetkazib berish "
            "ko'chirilgani, buyurtma o'zgargani va to'lov tasdiqlangani haqidagi xabarni yuborishi. Ortiqchasi "
            "navbat kutadi, hech biri tashlab yuborilmaydi." + _RATE_TAIL["uz"],
            "warning": "Sekinroq sur'at serqatnov kunlarda buyurtma va yetkazib berish xabarlarini kechiktiradi.",
        },
        "ru": {
            "label": "Темп сообщений о заказах и доставке",
            "description": "Сколько сообщений об изменении статуса доставки, переносе доставки, изменении заказа и "
            "подтверждении оплаты фоновый обработчик отправляет за период. Остальные ждут своей очереди, ни одно "
            "не теряется." + _RATE_TAIL["ru"],
            "warning": "Более медленный темп задерживает сообщения о заказах и доставке в загруженные дни.",
        },
    },
    "TELEGRAM_BROADCAST_TASK_RATE": {
        "uz": {
            "label": "Telegram eslatmalari va e'lonlari sur'ati",
            "description": "Fon ishchisi ma'lum vaqt ichida Telegram orqali nechta qayta buyurtma eslatmasi, narx "
            "o'zgarishi e'loni va tugallanmagan ro'yxatdan o'tish, manzil yoki buyurtma rasmiylashtirish "
            "eslatmasini yuborishi. Ortiqchasi navbat kutadi, hech biri tashlab yuborilmaydi." + _RATE_TAIL["uz"],
            "warning": "Telegram butun bot uchun, uning boshqa xabarlari bilan birga, soniyasiga taxminan 30 ta "
            "xabarga ruxsat beradi; tezroq sur'atda Telegram xabarlarni rad etadi.",
        },
        "ru": {
            "label": "Темп напоминаний и объявлений в Telegram",
            "description": "Сколько напоминаний о повторном заказе, объявлений об изменении цен и напоминаний о "
            "незавершённой регистрации, адресе или оформлении заказа фоновый обработчик отправляет через Telegram "
            "за период. Остальные ждут своей очереди, ни одно не теряется." + _RATE_TAIL["ru"],
            "warning": "Telegram разрешает около 30 сообщений в секунду на весь бот, включая его другие сообщения; "
            "при более быстром темпе Telegram отклоняет сообщения.",
        },
    },
    # ── Links, codes and the form security token ──
    "WEB_TELEGRAM_LINK_TTL_SECONDS": {
        "uz": {
            "label": "Saytdan Telegramga ulash havolasining muddati",
            "description": "Sayt mijozi hisob sahifasidagi «Telegram’ni ulash» orqali oladigan bir martalik havola "
            "qancha vaqt ishlashi. Yangi bosish oldingi havolani almashtiradi. O'zgarish undan keyin yaratilgan "
            "havolalarga qo'llanadi.",
        },
        "ru": {
            "label": "Срок ссылки для подключения Telegram с сайта",
            "description": "Сколько действует одноразовая ссылка, которую клиент сайта получает по кнопке «Подключить "
            "Telegram» на странице аккаунта. Новое нажатие заменяет прежнюю ссылку. Изменение действует для ссылок, "
            "созданных после него.",
        },
    },
    "STAFF_INVITE_LINK_TTL_SECONDS": {
        "uz": {
            "label": "Xodimlar boti taklif havolasining muddati",
            "description": "Admin panelda yaratilgan bir martalik xodimlar boti taklif havolasi qancha vaqt ishlashi; "
            "shundan keyin xodimga yangisini yuborish kerak. O'zgarish undan keyin yaratilgan havolalarga "
            "qo'llanadi.",
            "warning": "Uzoqroq muddat boshqaga yuborilgan yoki tarqalib ketgan taklifni uzoqroq ishlatishga imkon "
            "beradi.",
        },
        "ru": {
            "label": "Срок ссылки-приглашения в бот сотрудников",
            "description": "Сколько действует одноразовая ссылка-приглашение в бот сотрудников, созданная в панели "
            "администратора, после чего сотруднику нужно отправить новую. Изменение действует для ссылок, "
            "созданных после него.",
            "warning": "Более долгий срок оставляет пересланное или утёкшее приглашение рабочим дольше.",
        },
    },
    "TELEGRAM_LOGIN_MAX_AGE_SECONDS": {
        "uz": {
            "label": "«Saytda ochish» tugmasining muddati",
            "description": "Mijoz botdagi «Saytda ochish» tugmasini bosgandan keyin sayt uni shu bosish orqali "
            "qancha vaqt ichida tizimga kiritadi. Har bir bosish bir marta ishlaydi; eskiroq bosish muddati tugagan "
            "havola sahifasini ko'rsatadi.",
            "warning": "Uzoqroq muddat boshqaga yuborilgan kirish havolasini uzoqroq ishlatishga imkon beradi.",
        },
        "ru": {
            "label": "Срок действия кнопки «Открыть на сайте»",
            "description": "Сколько времени после нажатия кнопки «Открыть на сайте» в боте сайт ещё выполняет по ней "
            "вход клиента. Каждое нажатие срабатывает один раз; более старое показывает страницу истёкшей ссылки.",
            "warning": "Более долгий срок оставляет пересланную ссылку для входа рабочей дольше.",
        },
    },
    "CARD_CODE_MAX_ATTEMPTS": {
        "uz": {
            "label": "Yangi kod kerak bo'lgunicha noto'g'ri karta kodlari",
            "description": "To'lovlar API orqali bank kartasi saqlanayotganda nechta noto'g'ri SMS kod kiritish "
            "mumkin. Shundan keyin mijoz yangi kod so'rashi kerak.",
        },
        "ru": {
            "label": "Неверных кодов карты до запроса нового",
            "description": "Сколько неверных SMS-кодов можно ввести при сохранении банковской карты через API "
            "платежей. После этого клиент должен запросить новый код.",
        },
    },
    "CARD_CODE_ATTEMPTS_TTL_SECONDS": {
        "uz": {
            "label": "Noto'g'ri karta kodlari hisobda turadi",
            "description": "Oxirgi noto'g'ri karta kodidan keyin noto'g'ri kodlar chegaraga qancha vaqt hisoblanib "
            "turadi. Yangi kod so'ralganda hisob qaytadan boshlanadi.",
        },
        "ru": {
            "label": "Неверные коды карты учитываются",
            "description": "Сколько времени после последнего неверного кода карты неверные коды учитываются в "
            "ограничении. Запрос нового кода начинает счёт заново.",
        },
    },
    "WTF_CSRF_TIME_LIMIT": {
        "uz": {
            "label": "Forma xavfsizlik tokenining muddati",
            "description": "Saytdagi forma (kirish, ro'yxatdan o'tish, parolni tiklash, hisob sahifalari) yuborilishi "
            "rad etilib, sahifani qayta yuklash kerak bo'lgunicha qancha vaqt ochiq turishi mumkin.",
            "warning": "Juda qisqa muddat sekin to'ldirilgan formalarni rad etadi.",
        },
        "ru": {
            "label": "Срок токена защиты форм",
            "description": "Сколько форма на сайте (вход, регистрация, сброс пароля, страницы аккаунта) может "
            "оставаться открытой, прежде чем её отправка будет отклонена и страницу придётся перезагрузить.",
            "warning": "Слишком короткий срок отклоняет формы, которые заполняли медленно.",
        },
    },
    # ── Upload sizes ──
    "DELIVERY_PHOTO_MAX_BYTES": {
        "uz": {
            "label": "Yetkazib berish fotosuratining eng katta hajmi",
            "description": "Haydovchilarning foto yuklash API'si qabul qiladigan yetkazib berishni tasdiqlovchi "
            "fotosuratning eng katta hajmi, baytlarda (1048576 bayt = 1 MB). Avval eng katta yuklama chegarasi "
            "qo'llanadi.",
        },
        "ru": {
            "label": "Наибольшее фото доставки",
            "description": "Наибольший размер фото, подтверждающего доставку, в байтах (1048576 байт = 1 МБ), "
            "которое принимает API загрузки фото водителей. Сначала действует наибольший размер загрузки.",
        },
    },
    # ── Session health check ──
    "SESSION_HEALTH_MAX_SESSIONS": {
        "uz": {
            "label": "Sog'liq tekshiruvi: ogohlantirishgacha kirish yozuvlari",
            "description": "Kunlik sessiyalar sog'liq tekshiruvi saqlangan kirish yozuvlari bundan ko'p bo'lsa, "
            "jurnalga ogohlantirish yozadi. Faqat jurnalga yozadi; hech narsa o'chirilmaydi, hech kim tizimdan "
            "chiqarilmaydi.",
        },
        "ru": {
            "label": "Проверка состояния: записей о входе до предупреждения",
            "description": "Ежедневная проверка состояния сессий пишет в журнал предупреждение, если хранится больше "
            "записей о входе, чем это число. Только пишет в журнал; ничего не удаляется, никто не выходит из системы.",
        },
    },
    "SESSION_HEALTH_MAX_EXPIRED_SESSIONS": {
        "uz": {
            "label": "Sog'liq tekshiruvi: ogohlantirishgacha muddati o'tgan ochiq kirishlar",
            "description": "Kunlik sessiyalar sog'liq tekshiruvi muddati o'tgan, lekin hali ochiq deb belgilangan "
            "kirish yozuvlari bundan ko'p bo'lsa, jurnalga ogohlantirish yozadi. Faqat jurnalga yozadi.",
        },
        "ru": {
            "label": "Проверка состояния: истёкших открытых входов до предупреждения",
            "description": "Ежедневная проверка состояния сессий пишет в журнал предупреждение, если записей о входе, "
            "которые истекли, но всё ещё отмечены открытыми, больше этого числа. Только пишет в журнал.",
        },
    },
    "SESSION_HEALTH_MAX_OLD_EXPIRED_SESSIONS": {
        "uz": {
            "label": "Sog'liq tekshiruvi: xatogacha tozalanmagan tugagan kirishlar",
            "description": "Kunlik sessiyalar sog'liq tekshiruvi tozalash allaqachon o'chirishi kerak bo'lgan tugagan "
            "kirish yozuvlari bundan ko'p bo'lsa, jurnalga xato yozadi. Faqat jurnalga yozadi.",
        },
        "ru": {
            "label": "Проверка состояния: неочищенных завершённых входов до ошибки",
            "description": "Ежедневная проверка состояния сессий пишет в журнал ошибку, если завершённых записей о "
            "входе, которые очистка уже должна была удалить, больше этого числа. Только пишет в журнал.",
        },
    },
    "SESSION_HEALTH_MAX_USERS_NEEDING_CLEANUP": {
        "uz": {
            "label": "Sog'liq tekshiruvi: ogohlantirishgacha nofaol bo'lishi kerak hisoblar",
            "description": "Kunlik sessiyalar sog'liq tekshiruvi nofaol qilish muddati davomida tizimga kirmagan "
            "faol mijoz hisoblari bundan ko'p bo'lsa, jurnalga ogohlantirish yozadi. Xodimlar hisoblari sanalmaydi. "
            "Faqat jurnalga yozadi.",  # NATIVE-READ
        },
        "ru": {
            "label": "Проверка состояния: аккаунтов к отключению до предупреждения",
            "description": "Ежедневная проверка состояния сессий пишет в журнал предупреждение, если активных "
            "аккаунтов клиентов без входа в течение срока до отключения больше этого числа. Аккаунты сотрудников не "
            "считаются. Только пишет в журнал.",  # NATIVE-READ
        },
    },
    # ── Request sizes ──
    "ADMIN_BULK_ACTION_MAX_ITEMS": {
        "uz": {
            "label": "Bitta admin ommaviy amalidagi eng ko'p elementlar",
            "description": "Admin paneldagi bitta ommaviy amal bir vaqtda nechta foydalanuvchi, buyurtma, mahsulot, "
            "sharh yoki obunani o'zgartira olishi. Kattaroq tanlov rad etiladi.",
        },
        "ru": {
            "label": "Больше всего элементов в одном массовом действии",
            "description": "Сколько пользователей, заказов, товаров, отзывов или подписок одно массовое действие в "
            "панели администратора может изменить за раз. Больший выбор отклоняется.",
        },
    },
    "ORDER_BULK_ACTION_MAX_ORDERS": {
        "uz": {
            "label": "Buyurtmalar API ommaviy amalidagi eng ko'p buyurtmalar",
            "description": "Buyurtmalar API'sining bitta ommaviy tasdiqlash, bekor qilish, ustuvorlik yoki "
            "biriktirish so'rovi bir vaqtda nechta buyurtmani o'zgartira olishi. Kattaroq so'rov rad etiladi.",
        },
        "ru": {
            "label": "Больше всего заказов в одном массовом действии API заказов",
            "description": "Сколько заказов один массовый запрос API заказов на подтверждение, отмену, приоритет или "
            "назначение может изменить за раз. Больший запрос отклоняется.",
        },
    },
    "BULK_NOTIFICATION_MAX_RECIPIENTS": {
        "uz": {
            "label": "Bitta ommaviy bildirishnomaning eng ko'p qabul qiluvchilari",
            "description": "Bildirishnomalar API'sining bitta ommaviy bildirishnoma so'rovi nechta kishiga "
            "yuborilishi mumkin. Uzunroq ro'yxat rad etiladi.",
            "warning": "Uzunroq ro'yxat bir vaqtda ko'p xabar yuboradi va SMS, email yoki Telegram provayderining "
            "chegaralariga yetishi mumkin.",
        },
        "ru": {
            "label": "Больше всего получателей одного массового уведомления",
            "description": "Скольким людям может быть отправлен один запрос массового уведомления API уведомлений. "
            "Более длинный список отклоняется.",
            "warning": "Более длинный список отправляет много сообщений сразу и может упереться в ограничения "
            "SMS-, email- или Telegram-провайдера.",
        },
    },
    # ── Website request limits ──
    "TELEGRAM_LOGIN_IP_RATE_LIMIT": {
        "uz": {
            "label": "Bitta manzildan «Saytda ochish» orqali kirishlar",
            "description": "Bitta internet manzil ma'lum vaqt ichida mijozlar botidagi «Saytda ochish» tugmasi "
            'orqali nechta kirish qila olishi, masalan "20/hour". Ortiqchasi vaqt tugaguncha rad etiladi.',
        },
        "ru": {
            "label": "Входы через «Открыть на сайте» с одного адреса",
            "description": "Сколько входов через кнопку «Открыть на сайте» клиентского бота один интернет-адрес может "
            'сделать за период, например "20/hour". Остальные отклоняются до конца периода.',
        },
    },
    "TELEGRAM_LOGIN_ACCOUNT_RATE_LIMIT": {
        "uz": {
            "label": "Bir mijozning soatiga «Saytda ochish» orqali kirishlari",
            "description": "Bitta Telegram hisobi bir soatda mijozlar botidagi «Saytda ochish» tugmasi orqali nechta "
            "kirish qila olishi, birinchisidan hisoblab. Ortiqchasi soat tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Входы через «Открыть на сайте» в час на клиента",
            "description": "Сколько входов через кнопку «Открыть на сайте» клиентского бота один аккаунт Telegram "
            "может сделать за час, считая с первого. Остальные отклоняются до конца часа.",
        },
    },
    "CHECK_DELIVERY_ADDRESS_RATE_LIMIT": {
        "uz": {
            "label": "Bitta manzildan yetkazib berish hududini manzil bo'yicha tekshirishlar",
            "description": "Bitta internet manzil ma'lum vaqt ichida nechta «shu manzilga yetkazib berasizmi?» "
            'tekshiruvini (qamrov sahifasi va ochiq tekshiruv API\'si) bajara olishi, masalan "60/hour". Har biri '
            "manzilni topish uchun xarita xizmatiga murojaat qiladi. Ortiqchasi vaqt tugaguncha rad etiladi.",
            "warning": "Yuqoriroq chegara bitta tashrifchiga ko'proq pullik xarita so'rovlarini sarflashga imkon "
            "beradi.",
        },
        "ru": {
            "label": "Проверки зоны доставки по адресу с одного адреса",
            "description": "Сколько проверок «доставляете ли вы по этому адресу?» (страница зоны покрытия и открытый "
            'API проверки) один интернет-адрес может сделать за период, например "60/hour". Каждая обращается к '
            "картографическому сервису, чтобы найти адрес. Остальные отклоняются до конца периода.",
            "warning": "Более высокий предел позволяет одному посетителю потратить больше платных запросов к картам.",
        },
    },
    "CHECK_DELIVERY_COORDINATES_RATE_LIMIT": {
        "uz": {
            "label": "Bitta manzildan yetkazib berish hududini xaritadagi belgi bo'yicha tekshirishlar",
            "description": "Bitta internet manzil ma'lum vaqt ichida xaritaga qo'yilgan belgining yetkazib berish "
            'hududini (qamrov sahifasi xaritasi) nechta marta tekshira olishi, masalan "600/hour". Manzil '
            "tekshiruvlaridan alohida hisoblanadi, shuning uchun ikki chegara farq qilishi kerak. Ortiqchasi vaqt "
            "tugaguncha rad etiladi.",
        },
        "ru": {
            "label": "Проверки зоны доставки по метке на карте с одного адреса",
            "description": "Сколько проверок зоны доставки для метки на карте (карта страницы зоны покрытия) один "
            'интернет-адрес может сделать за период, например "600/hour". Считаются отдельно от проверок по '
            "адресу, поэтому два предела должны различаться. Остальные отклоняются до конца периода.",
        },
    },
    "ONBOARDING_NUDGE_TAPS_PER_HOUR": {
        "uz": {
            "label": "Bir mijozning soatiga eslatma tugmalarini bosishlari",
            "description": "Bitta mijoz bir soatda botning tugallanmagan ro'yxatdan o'tish, manzil va buyurtma "
            "rasmiylashtirish eslatmalaridagi nechta tugmani bosa olishi, birinchisidan hisoblab. Ortiqchasi soat "
            "tugaguncha rad etiladi; odatdagi foydalanish bundan ancha past.",
        },
        "ru": {
            "label": "Нажатия кнопок напоминаний в час на клиента",
            "description": "Сколько кнопок один клиент может нажать за час в напоминаниях бота о незавершённой "
            "регистрации, адресе и оформлении заказа, считая с первого. Остальные отклоняются до конца часа; обычное "
            "использование намного ниже.",
        },
    },
}
