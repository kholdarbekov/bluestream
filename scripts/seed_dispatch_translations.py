"""Seed admin-UI dispatch translations (namespace `delivery` / category ui_delivery).

Run it piped into the container — `scripts/` is NOT mounted into business_app:

    docker compose exec -T business_app python - < scripts/seed_dispatch_translations.py
"""

from business_app import create_app, db
from business_app.models.translation import Translation

KEYS = {
    "ui.nav.dispatch": ("Dispecher", "Диспетчер", "Dispatch"),
    "ui.dispatch.title": ("Dispecher", "Диспетчер", "Dispatch"),
    "ui.dispatch.layer_orders": ("Faol buyurtmalar", "Активные заказы", "Active orders"),
    "ui.dispatch.layer_drivers": ("Kuryerlar va marshrutlar", "Курьеры и маршруты", "Drivers & routes"),
    "ui.dispatch.stops": ("to'xtash", "остановок", "stops"),
    "ui.dispatch.metrics_stale_hint": (
        "Bu marshrut o'zgargandan beri masofa/vaqt qayta o'lchanmagan — ular joriy to'xtashlarga to'g'ri kelmasligi mumkin",
        "Маршрут изменился с момента последнего расчёта расстояния/времени — они могут не соответствовать текущим остановкам",
        "This route changed since these figures were last measured — they may not match the current stops",
    ),
    "ui.dispatch.duration_includes_service_time_hint": (
        "Har bir yetkazishdagi to'xtash vaqtini (yuklash/topshirish) ham o'z ichiga oladi, faqat yo'l vaqti emas",
        "Включает время на остановке (погрузка/передача) на каждой доставке, а не только время в пути",
        "Includes stop time (loading/handoff) at each delivery, not travel alone",
    ),
    "ui.dispatch.metrics_approximate_hint": (
        "Taxminiy, to'g'ri chiziq bo'yicha: marshrut o'lchanganda yo'l masofalari mavjud emas edi",
        "Оценка по прямой: при расчёте маршрута дорожные расстояния были недоступны",
        "Straight-line estimate: road distances were unavailable when this route was measured",
    ),
    "ui.dispatch.saved_figures": ("saqlangan tartib", "сохранённый порядок", "saved order"),
    "ui.dispatch.saved_figures_hint": (
        "Bu raqamlar saqlangan tartib uchun. Yangisini o'lchash uchun marshrutni saqlang.",
        "Эти цифры относятся к сохранённому порядку. Сохраните маршрут, чтобы рассчитать новый.",
        "These figures are for the saved order. Save the route to measure the new one.",
    ),
    "ui.dispatch.leg_save_to_measure": ("o'lchash uchun saqlang", "сохраните для расчёта", "save to measure"),
    "ui.dispatch.save_route": ("Marshrutni saqlash", "Сохранить маршрут", "Save route"),
    "ui.dispatch.discard": ("Bekor qilish", "Отменить", "Discard"),
    "ui.dispatch.reoptimize": ("Optimalga qaytarish", "Сбросить к оптимальному", "Reset to optimal"),
    "ui.dispatch.reoptimize_confirm": (
        "Qo'lda tartib o'chirilib, qayta optimallashtirilsinmi?",
        "Очистить ручной порядок и переоптимизировать?",
        "Clear the manual order and re-optimise?",
    ),
    "ui.dispatch.pin_hint": (
        "Qayta optimallashtirishda bu to'xtash shu o'rinda qoladi",
        "Эта остановка останется на своём месте при переоптимизации",
        "Keep this stop at this position when re-optimising",
    ),
    "ui.dispatch.pool_confirm": (
        "Bu to'xtash umumiy ro'yxatga qaytarilsinmi?",
        "Вернуть эту остановку в общий пул?",
        "Return this stop to the unassigned pool?",
    ),
    "ui.dispatch.locked_by": ("Belgilagan:", "Задал:", "Set by"),
    "ui.dispatch.in_progress": ("Jarayonda", "В процессе", "In progress"),
    "ui.dispatch.head_locked_hint": (
        "Kuryer shu manzilga yo'lda, shuning uchun u birinchi bo'lib qoladi",
        "Курьер уже едет по этому адресу, поэтому он остаётся первым",
        "The driver is on the way to this stop, so it stays first",
    ),
    "ui.dispatch.no_route_yet_hint": (
        "Bu kuryerda hali marshrut yo'q. U kuryer joylashuvini yuborgach yaratiladi.",
        "У этого курьера ещё нет маршрута. Он появится, когда курьер отправит своё местоположение.",
        "This driver has no route yet. It is created once they share their location.",
    ),
    "ui.dispatch.dispatch": ("dispecher", "диспетчер", "dispatch"),
    "ui.dispatch.saved": ("Marshrut saqlandi", "Маршрут сохранён", "Route saved"),
    "ui.dispatch.save_failed": ("Marshrutni saqlab bo'lmadi", "Не удалось сохранить маршрут", "Could not save the route"),
    "ui.dispatch.move_failed": ("To'xtashni ko'chirib bo'lmadi", "Не удалось перенести остановку", "Could not move this stop"),
    "ui.dispatch.pool_failed": (
        "To'xtashni umumiy ro'yxatga qaytarib bo'lmadi",
        "Не удалось вернуть остановку в пул",
        "Could not pool this stop",
    ),
    "ui.dispatch.reoptimize_failed": (
        "Qayta optimallashtirish muvaffaqiyatsiz",
        "Переоптимизация не удалась",
        "Re-optimisation failed",
    ),
    "ui.dispatch.polling_paused": (
        "Avto-yangilanish to'xtatildi — saqlanmagan o'zgarishlar",
        "Автообновление приостановлено — есть несохранённые изменения",
        "Auto-refresh paused — unsaved changes",
    ),
    # `unmapped` entries now cover two distinct reasons (`not_scheduled` /
    # `no_coordinates` — see DispatchService.get_snapshot); neither the
    # header badge label nor the card title may claim "no coordinates" as if
    # it were the only one.
    "ui.dispatch.unmapped": ("xaritada yo'q buyurtmalar", "заказы вне карты", "orders not on the map"),
    "ui.dispatch.unmapped_title": ("Xaritada yo'q", "Нет на карте", "Not on the map"),
    "ui.dispatch.reason_not_scheduled": ("Sana belgilanmagan", "Дата не назначена", "Not scheduled"),
    "ui.dispatch.reason_no_coordinates": ("Koordinata yo'q", "Нет координат", "No coordinates"),
    # Neutral fallback for a reason value that is neither of the two the
    # backend currently emits — never silently relabelled as one of them.
    "ui.dispatch.reason_unknown": ("Noma'lum sabab", "Неизвестная причина", "Unknown reason"),
    "ui.dispatch.no_routes": ("Bugun rejalashtirilgan marshrut yo'q", "На сегодня нет маршрутов", "No planned routes today"),
    "ui.dispatch.conflict_title": (
        "Siz tahrirlayotganda marshrut o'zgardi",
        "Маршрут изменился, пока вы его редактировали",
        "This route changed while you were editing it",
    ),
    "ui.dispatch.conflict_body": (
        "Qoralamani bekor qiling va yangilangan marshrutda qayta qo'llang.",
        "Отмените черновик и примените изменения к обновлённому маршруту.",
        "Discard your draft and re-apply it on the refreshed route.",
    ),
    "ui.dispatch.conflict_reload": ("Marshrutni yangilash", "Обновить маршрут", "Reload route"),
    "ui.dispatch.unassigned": ("Tayinlanmagan", "Не назначен", "Unassigned"),
    "ui.dispatch.overdue": ("Muddati o'tgan", "Просрочен", "Overdue"),
    "ui.dispatch.pinned": ("Mahkamlangan", "Закреплён", "Pinned"),
    "ui.dispatch.active_stops": ("faol to'xtash", "активных остановок", "active stops"),
    "ui.dispatch.pool_title": ("Umumiy ro'yxat", "Общий пул", "Unassigned pool"),
    "ui.dispatch.pool_empty": ("Kutayotgan narsa yo'q", "Ничего не ожидает", "Nothing waiting"),
    "ui.dispatch.assign": ("Tayinlash", "Назначить", "Assign"),
    "ui.dispatch.no_drivers_available": (
        "Kuryerlar mavjud emas",
        "Нет доступных курьеров",
        "No drivers available",
    ),
    "ui.dispatch.no_other_drivers": (
        "Boshqa kuryer yo'q",
        "Нет других курьеров",
        "No other drivers available",
    ),
    "ui.dispatch.collapse_map": ("Xaritani yig'ish", "Свернуть карту", "Collapse map"),
    "ui.dispatch.expand_map": ("Xaritani yoyish", "Развернуть карту", "Expand map"),
    # The delivery plan's estimates on the panel (owner decision D13): a per-stop "~13:30", a rolled stop's
    # "tomorrow" / "later" tag, the header's finish, and their tooltips.
    "ui.dispatch.finish_at": ("tugash ~{{time}}", "финиш ~{{time}}", "finish ~{{time}}"),
    "ui.dispatch.planned_estimate_hint": (
        "Taxminiy vaqt: yetkazish rejasi bo'yicha (yangilangan {{time}}), yo'l o'lchovi emas",
        "Ориентировочное время по плану доставки (обновлён в {{time}}), не замер по дорогам",
        "Estimate from the delivery plan (updated {{time}}), not a road measurement",
    ),
    "ui.dispatch.arrival_tomorrow": ("ertaga", "завтра", "tomorrow"),
    "ui.dispatch.arrival_later": ("keyinroq", "позже", "later"),
    "ui.dispatch.arrival_rolled_hint": (
        "Reja bu manzilni keyingi ish kuniga o'tkazdi: bugungi smenaga sig'maydi",
        "План перенёс эту остановку на следующий рабочий день: она не помещается в сегодняшнюю смену",
        "The delivery plan moves this stop to a later work day: it does not fit in today's shift",
    ),
    "ui.users.map.layer_orders": ("Faol buyurtmalar", "Активные заказы", "Active orders"),
    "ui.users.map.layer_drivers": ("Kuryerlar va marshrutlar", "Курьеры и маршруты", "Drivers & routes"),
    "ui.users.map.open_dispatch": ("Dispecherda ochish ↗", "Открыть в Диспетчере ↗", "Open in Dispatch ↗"),
}


def main():
    app = create_app()
    with app.app_context():
        delivery_payload = {"uz": {}, "ru": {}, "en": {}}
        users_payload = {"uz": {}, "ru": {}, "en": {}}
        for key, (uz, ru, en) in KEYS.items():
            target = users_payload if key.startswith("ui.users.") else delivery_payload
            target["uz"][key] = uz
            target["ru"][key] = ru
            target["en"][key] = en

        Translation.bulk_create_or_update(delivery_payload, category="ui_delivery")
        Translation.bulk_create_or_update(users_payload, category="ui_users")
        db.session.commit()
        print(f"Seeded {len(KEYS)} dispatch translation keys x3 languages")


if __name__ == "__main__":
    main()
