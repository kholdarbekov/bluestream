"""The persistence codec: JSON, never pickle, and every `user_data` value comes back exactly as it went in.

Plain JSON does not round-trip two shapes the bot really stores: `flow_exit._MENU_TAP_PENDING` is a TUPLE and
`user_data['checkout_addresses']` is keyed by INT address id (`handlers/orders.py`, read back by that int id). After a
plain JSON round trip the restored checkout would miss every address. Spec 2026-12-08 §1.
"""

import json

import pytest

from flow_persistence import UnencodableValue, dumps, loads
from shared.redis_keyspace import KEYSPACE_TIERS, RedisKeyspace, RedisUsageTier


def assert_round_trips(value):
    restored = loads(dumps(value))
    assert restored == value
    assert _shape(restored) == _shape(value), "equal but not the same types"


def _shape(value):
    """The value's type tree: `==` calls (1, 2) and [1, 2] different, but not {1: x} and {1.0: x}, nor True and 1."""
    if isinstance(value, dict):
        return ("dict", sorted((repr(type(k)), repr(k), _shape(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return (type(value).__name__, [_shape(v) for v in value])
    return type(value).__name__


def test_int_keyed_address_map_keeps_its_int_keys():
    value = {"checkout_addresses": {12: {"title": "Uy", "full_address": "Chilonzor 15"}, 13: {"title": "Ish"}}}

    assert_round_trips(value)
    assert loads(dumps(value))["checkout_addresses"][12]["title"] == "Uy"


def test_tuple_stays_a_tuple():
    assert_round_trips(("menu", 3))
    assert_round_trips({"_menu_tap_pending": (10_001, "telegram.menu.orders")})


def test_nested_lists_dicts_none_and_bools():
    assert_round_trips({
        "temp_address_data": {"region": "tashkent_city", "district": "chilanzar", "apartment": None},
        "subscription_creation": {"items": [{"product_id": 7, "quantity": 2}], "frequency": "weekly"},
        "flags": [True, False, None, 0, 1, 1.5, "1"],
        "nested": [[1, (2, 3)], {"a": [(4,)]}],
        "_flow_timers": {"registration": {"chat_id": 1, "user_id": 1, "deadline": None, "update": {"update_id": 5}}},
        "mixed_keys": {1: "int", "1": "str", (1, 2): "tuple", None: "none", 2.5: "float"},
    })


def test_a_plain_dict_that_looks_like_a_tag_is_not_mistaken_for_one():
    assert_round_trips({"__tuple__": [1, 2]})
    assert_round_trips({"__dict__": [[1, 2]], "other": 1})


def test_the_stored_text_is_json():
    json.loads(dumps({"checkout_addresses": {12: {"title": "Uy"}}, "pending": ("a", 1)}))


@pytest.mark.parametrize("value", [{1, 2}, {"seen": frozenset({1})}, {"at": object()}, [b"bytes"]])
def test_a_value_json_cannot_hold_is_refused(value):
    with pytest.raises(UnencodableValue):
        dumps(value)


def test_the_refusal_names_the_key_but_never_the_value():
    with pytest.raises(UnencodableValue) as refused:
        dumps({"selected": {"secret-value-1", "secret-value-2"}})

    assert "selected" in str(refused.value)
    assert "secret-value" not in str(refused.value)


def test_the_flow_keys_are_registered_cache_tier():
    assert RedisKeyspace.bot_flow_user_data(42) == "bot:flow:user_data:42"
    assert RedisKeyspace.bot_flow_conversation("registration", 7, 42) == "bot:flow:conv:registration:7:42"
    assert RedisKeyspace.bot_flow_user_data_pattern() == "bot:flow:user_data:*"
    assert RedisKeyspace.bot_flow_conversation_pattern("registration") == "bot:flow:conv:registration:*"
    assert KEYSPACE_TIERS["bot_flow_user_data"] is RedisUsageTier.TIER_CACHE
    assert KEYSPACE_TIERS["bot_flow_conversation"] is RedisUsageTier.TIER_CACHE
