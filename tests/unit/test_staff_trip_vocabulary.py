"""The driver's trip copy says one word for the trip and for its bottles (Task 14).

uz reys / idish / bo'sh idish / joy bor; ru рейс / бутыль / пустые бутыли / свободно; en trip / bottle / empties /
free. A reworded key keeps exactly the placeholders the HEAD bot passes (str.format ignores extras and fails on
missing ones), so the old bot keeps working between the seed run and the staff_bot restart.
"""

import importlib.util
import re
from pathlib import Path

import pytest

from business_app.models.translation import Translation

ROOT = Path(__file__).resolve().parents[2]
SEED_SCRIPT = ROOT / "scripts" / "seed_staff_translations.py"
LANGUAGES = ("en", "uz", "ru")

# Every reworded key with the placeholders the HEAD bot passes to it. A key may use fewer, never another.
REWORDED = {
    "staff.menu.log_bottles_loaded": set(),
    "staff.menu.my_bottle_accountability": set(),
    "staff.menu.transfer_bottles_to_driver": set(),
    "staff.menu.bottle_collection": set(),
    "staff.error.api.bottle_session_required": set(),
    "staff.error.api.bottle_session_capacity_exceeded_unit_detail": {'available', 'product', 'required'},
    "staff.error.api.no_open_bottle_session": set(),
    "staff.error.api.bottle_session_gone": set(),
    "staff.error.api.bottle_session_closed": set(),
    "staff.error.api.joined_session_closed": set(),
    "staff.error.api.open_session_to_invite": set(),
    "staff.error.api.close_own_session_to_join": set(),
    "staff.error.api.invitee_has_session": set(),
    "staff.error.api.invitee_in_other_session": set(),
    "staff.error.api.join_request_already_member": set(),
    "staff.error.api.already_in_session": set(),
    "staff.error.api.not_in_session": set(),
    "staff.error.api.leave_has_promised_stops": set(),
    "staff.error.api.leave_has_promised_stops_detail": {'count'},
    "staff.error.api.transfer_exceeds_inventory": set(),
    "staff.error.api.trip_unit_not_counted": set(),
    "staff.delivery.bottle_session_already_open_close_first": set(),
    "staff.delivery.bottle_session_already_open_short": set(),
    "staff.delivery.no_active_bottle_session": set(),
    "staff.delivery.bottle_session_closed": {'count', 'disc_line', 'ref'},
    "staff.delivery.bottle_accountability_no_data": set(),
    "staff.delivery.session_ref_label": set(),
    "staff.delivery.select_transfer_receiver": set(),
    "staff.delivery.transfer_line_empty": {'n'},
    "staff.delivery.transfer_reject_confirm": {'sender'},
    "staff.bottles.session_required_to_accept": set(),
    "staff.bottles.start_session": set(),
    "staff.bottles.join_session": set(),
    "staff.bottles.leave_session": set(),
    "staff.bottles.no_open_sessions": set(),
    "staff.bottles.choose_session_to_join": set(),
    "staff.bottles.session_owner": set(),
    "staff.bottles.unit_on_truck": {'free', 'n', 'product'},
    "staff.bottles.join_session_confirm_title": set(),
    "staff.bottles.join_session_confirm_note": set(),
    "staff.bottles.join_request_approved_owner": {'name'},
    "staff.bottles.notify.join_requested": {'name'},
    "staff.bottles.notify.join_declined": {'name'},
    "staff.bottles.notify.trip_auto_closed": set(),
    "staff.bottles.joined_session": {'name'},
    "staff.bottles.joined_session_info": set(),
    "staff.bottles.left_session": set(),
    "staff.bottles.current_membership_title": set(),
    "staff.bottles.session_closed_membership_revoked": set(),
    "staff.bottles.no_active_membership": set(),
    "staff.bottles.session_not_found": set(),
    "staff.bottles.no_drivers_to_invite": set(),
    "staff.bottles.choose_driver_to_invite": set(),
    "staff.bottles.invite_codriver_confirm": set(),
    "staff.bottles.invite_codriver_confirm_note": set(),
    "staff.bottles.codriver_invited": {'name'},
    "staff.bottles.no_open_session_to_invite": set(),
    "staff.bottle_flow_cancelled": set(),
    "staff.notification.bottle_session_reopened": {'order_id', 'session_id'},
}
TRIP_COPY_KEYS = tuple(REWORDED)

# The try-out pickup copy is not trip copy, but its uz "butilka" is the same stray word.
TRYOUT_REWORDED = {
    "staff.tryout.outstanding": set(),
    "staff.tryout.pickup_prompt": set(),
    "staff.tryout.pickup_recorded": set(),
    "staff.tryout.pickup_select_quantity": {'product'},
    "staff.tryout.pickup_submit": set(),
    "staff.tryout.pickup_no_outstanding": set(),
    "staff.tryout.pickup_use_buttons": set(),
}

RETIRED_KEYS = (
    "staff.delivery.bottles_loaded_recorded",
    "staff.delivery.bottles_returned_wh_recorded",
)

# ru: the trip's bottle is "бутыль" (бутыли, бутылей); "бутылка" and "тара" are the customer's bottle balance, the
# door return and the try-out pickup (returnability, not the trip), so they may say it and nothing else may.
STRAY_RU_BOTTLE_WORDS = re.compile(r"(?i)бутылк|бутылок|(?<![а-яё])тар(а|ы|е|у|ой|ою)?(?![а-яё])")
RU_BOTTLE_BALANCE_KEYS = frozenset({
    # Collect empties and the customer's bottle balance by place.
    "staff.delivery.bottle_statement_title",
    "staff.delivery.no_bottle_balance",
    "staff.delivery.bottle_collection_search_prompt",
    "staff.delivery.view_bottle_balance",
    "staff.delivery.collect_bottles",
    "staff.delivery.enter_bottle_collection_qty",
    "staff.delivery.bottle_search_results_title",
    "staff.delivery.bottle_collection_recorded",
    "staff.delivery.enter_fine_bottle_qty",
    "staff.delivery.bottle_fine_created",
    "staff.error.api.maybe_recorded",
    # The door return (spec 2026-11-25 §10 keeps its wording).
    "staff.delivery.bottles_all_returned",
    "staff.delivery.bottles_none_returned",
    "staff.delivery.bottles_zero_returned",
    "staff.delivery.enter_bottle_count",
    "staff.delivery.bottles_return_prompt",
    "staff.delivery.bottles_return_prompt_no_balance",
    "staff.delivery.bottles_return_prompt_tryout",
    # The try-out pickup.
    "staff.tryout.no_active",
    "staff.tryout.outstanding",
    "staff.tryout.pickup_prompt",
    "staff.tryout.pickup_recorded",
    "staff.tryout.pickup_select_product",
    "staff.tryout.pickup_submit",
    "staff.tryout.pickup_no_outstanding",
    "staff.tryout.pickup_use_buttons",
    "staff.error.api.tryout_pickup_exceeds",
    # Pre-flight ruling 15: the HEAD bot's already-open screen, left as it is until the cleanup change.
    "staff.delivery.bottle_session_already_open",
})

STRAY_TRIP_WORDS = re.compile(r"(?i)sessiya|session|сесси|shisha|balon|butilka|ballon|\(18[.,]9 [lл]\)")
STRAY_UZ_BOTTLE_WORDS = re.compile(r"(?i)shisha|balon|butilka|ballon")
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _load_seed_script():
    spec = importlib.util.spec_from_file_location("seed_staff_translations", SEED_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _catalog(module):
    return {**module.STAFF_TRANSLATIONS, **module.EXTRA_TRANSLATIONS}


def _placeholders(value):
    return set(PLACEHOLDER.findall(value))


def _without_placeholders(value):
    return PLACEHOLDER.sub("", value)


@pytest.mark.unit
def test_reworded_keys_ask_only_for_what_the_old_bot_passes():
    catalog = _catalog(_load_seed_script())
    for key, allowed in {**REWORDED, **TRYOUT_REWORDED}.items():
        assert key in catalog, key
        for lang in LANGUAGES:
            asked = _placeholders(catalog[key][lang])
            assert asked <= allowed, f"{key}:{lang} asks for {asked - allowed}"


@pytest.mark.unit
def test_driver_trip_copy_uses_one_word():
    catalog = _catalog(_load_seed_script())
    trip_keys = list(TRIP_COPY_KEYS) + sorted(k for k in catalog if k.startswith("staff.trip."))
    for key in trip_keys:
        for lang in LANGUAGES:
            text = _without_placeholders(catalog[key][lang])
            assert not STRAY_TRIP_WORDS.search(text), f"{key}:{lang} says {text!r}"


@pytest.mark.unit
def test_no_staff_ru_trip_line_calls_a_bottle_butylka_or_tara():
    """Every staff ru value says бутыль; only the bottle-balance, door-return and try-out keys (and the one key
    pre-flight ruling 15 keeps for the HEAD bot) may say бутылка / тара."""
    catalog = _catalog(_load_seed_script())
    offenders = {
        key: value["ru"]
        for key, value in catalog.items()
        if key not in RU_BOTTLE_BALANCE_KEYS
        and STRAY_RU_BOTTLE_WORDS.search(_without_placeholders(value.get("ru", "")))
    }
    assert offenders == {}


@pytest.mark.unit
def test_the_ru_bottle_allowlist_names_only_keys_that_still_need_it():
    catalog = _catalog(_load_seed_script())
    assert {
        key for key in RU_BOTTLE_BALANCE_KEYS if not STRAY_RU_BOTTLE_WORDS.search(catalog[key]["ru"])
    } == set()


@pytest.mark.unit
def test_no_staff_uz_line_calls_a_bottle_shisha_balon_or_butilka():
    catalog = _catalog(_load_seed_script())
    offenders = {k: v["uz"] for k, v in catalog.items() if STRAY_UZ_BOTTLE_WORDS.search(v.get("uz", ""))}
    assert offenders == {}


@pytest.mark.unit
def test_the_menu_labels_read_as_the_design_words_in_every_language():
    catalog = _catalog(_load_seed_script())
    assert {lang: catalog["staff.menu.log_bottles_loaded"][lang] for lang in LANGUAGES} == {
        "en": "Load water", "uz": "Suv yuklash", "ru": "Загрузить воду"}
    assert {lang: catalog["staff.menu.my_bottle_accountability"][lang] for lang in LANGUAGES} == {
        "en": "My trip", "uz": "Mening reysim", "ru": "Мой рейс"}
    assert {lang: catalog["staff.menu.transfer_bottles_to_driver"][lang] for lang in LANGUAGES} == {
        "en": "Hand over to another driver", "uz": "Boshqa haydovchiga berish", "ru": "Передать другому водителю"}
    assert {lang: catalog["staff.menu.bottle_collection"][lang] for lang in LANGUAGES} == {
        "en": "Collect empties", "uz": "Bo'sh idish yig'ish", "ru": "Сбор пустых бутылей"}


@pytest.mark.unit
def test_the_capacity_sentence_and_the_trip_required_sentence_are_the_design_words():
    catalog = _catalog(_load_seed_script())
    assert catalog["staff.error.api.bottle_session_capacity_exceeded_unit_detail"]["uz"] == (
        "Reysingizda {product} yetarli emas: joy bor {available} ta, kerak {required} ta.")
    assert catalog["staff.error.api.bottle_session_capacity_exceeded_unit_detail"]["en"] == (
        "Not enough {product} on your trip: {available} free, {required} needed.")
    assert catalog["staff.bottles.session_required_to_accept"]["uz"] == (
        "Buyurtmani olish uchun reys kerak. O'z reysingizni oching yoki hamkasbingiz reysiga qo'shiling.")
    assert catalog["staff.bottles.start_session"]["uz"] == "▶️ Reys ochish"
    assert catalog["staff.bottles.join_session"]["uz"] == "🤝 Reysga qo'shilish"
    assert catalog["staff.bottles.notify.trip_auto_closed"]["uz"] == (
        "Reysingiz yopildi: mashinangizda hech narsa qolmadi.")
    assert catalog["staff.delivery.transfer_reject_confirm"]["uz"] == (
        "Rad etasizmi? Yuborilganlar {sender} reysiga qaytadi.")
    assert catalog["staff.notification.bottle_session_reopened"]["uz"] == (
        "🔓 #{session_id} reysingiz admin tomonidan qayta ochildi "
        "(buyurtma #{order_id} yetkazilgandan keyin tahrirlandi).")


@pytest.mark.unit
def test_the_new_already_open_header_is_a_new_key_and_the_old_key_keeps_its_load_figure():
    """Pre-flight 15: the HEAD bot puts the 18.9 L load only through {loaded} of the old key."""
    catalog = _catalog(_load_seed_script())
    header = catalog["staff.trip.already_open_header"]
    assert header["uz"] == "🚫 Yangi yuklash mumkin emas. Sizda {started} da ochilgan reys bor:"
    for lang in LANGUAGES:
        assert _placeholders(header[lang]) == {"started"}, lang
        assert "{loaded}" in catalog["staff.delivery.bottle_session_already_open"][lang], lang


@pytest.mark.unit
def test_the_door_prompt_keeps_its_returnable_size():
    catalog = _catalog(_load_seed_script())
    assert "(18,9 l)" in catalog["staff.delivery.bottles_return_prompt"]["uz"]


@pytest.mark.unit
def test_the_retired_keys_leave_the_catalog():
    catalog = _catalog(_load_seed_script())
    for key in RETIRED_KEYS:
        assert key not in catalog


@pytest.mark.unit
def test_the_retired_keys_are_deleted_and_logged(db, capsys):
    module = _load_seed_script()
    for key in RETIRED_KEYS:
        for lang in LANGUAGES:
            db.session.add(Translation(key=key, language=lang, value="old", category="staff_bot", is_active=True))
    db.session.add(Translation(key="staff.menu.title", language="en", value="keep", category="staff_bot", is_active=True))
    db.session.commit()

    removed = module._delete_retired_keys()

    assert removed == 6
    out = capsys.readouterr().out
    for key in RETIRED_KEYS:
        assert key in out
        assert Translation.query.filter_by(key=key).count() == 0
    assert Translation.query.filter_by(key="staff.menu.title", language="en").count() == 1
