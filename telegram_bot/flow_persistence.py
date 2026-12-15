"""Where the customer bot keeps its open flows across a deploy (spec 2026-12-08 §1).

`RedisFlowPersistence` is PTB's `BasePersistence` over Redis for two things only: `user_data` (each flow's answers
so far, plus its timer record, `flow_conversation.FLOW_TIMERS_KEY`) and the conversation states. Chat data, bot data
and callback data are not stored.

* JSON, never pickle — and exact: `dumps`/`loads` round-trip tuples (`flow_exit._MENU_TAP_PENDING`) and dict keys
  that are not strings (`user_data['checkout_addresses']` is keyed by int address id). A value JSON cannot hold is
  refused with `UnencodableValue`, which names where it sits but never what it is; that user's entry is skipped for
  that write and everyone else's is saved.
* Keys come from `shared.redis_keyspace.RedisKeyspace` (tier CACHE). Each value also carries its own id (the user
  id, the conversation key), so loading reads ids from values and never parses a key back. Every write refreshes
  the key's TTL (the `USER_DATA_TTL_SECONDS` setting, bound when the persistence is built, i.e. at the bot's
  start after the settings snapshot: it moves together with the sign-up backstop, REGISTRATION_BACKSTOP_S, which
  must never outlive it), so abandoned entries clean themselves up. `namespace` prefixes every key; only tests set it.
* Fail-open. Redis down at startup: the bot starts empty. A failed write: a WARNING, the shared throttled alert
  (`shared.redis_failure.report_redis_failure`, tier cache), and
  the bot keeps serving — only restart survival is lost. Nothing here raises into PTB.

PTB writes on its own clock (`update_interval`, 5 s here) and once more in `Application.shutdown()`; it saves the
`user_data` only of users who had an update, or were marked (`Application.mark_data_for_update_persistence`), since
its last write.
"""
import json
import logging
from typing import Any, Optional

import redis.asyncio as aioredis
from telegram.ext import BasePersistence, PersistenceInput

from shared.redis_failure import report_redis_failure
from shared.redis_keyspace import RedisKeyspace
from shared.settings import get_setting

logger = logging.getLogger('bot')

_TUPLE = "__tuple__"
_DICT = "__dict__"  # a dict whose keys are not all plain strings (or one that uses a tag as a key)
_TAGS = frozenset({_TUPLE, _DICT})
_SCALARS = (str, int, float, bool, type(None))

class UnencodableValue(TypeError):
    """A value the codec cannot store. The message names its place (key names) and its type, never the value."""


def dumps(value: object) -> str:
    """JSON text that `loads` turns back into an equal value of the same types, tuples and non-str keys included."""
    return json.dumps(_encode(value, "value"), ensure_ascii=False, separators=(",", ":"))


def loads(text: str) -> object:
    return json.loads(text, object_hook=_decode)


def _encode(value: Any, path: str) -> Any:
    kind = type(value)
    if kind in _SCALARS:
        return value
    if kind is list:
        return [_encode(item, f"{path}[{index}]") for index, item in enumerate(value)]
    if kind is tuple:
        return {_TUPLE: [_encode(item, f"{path}[{index}]") for index, item in enumerate(value)]}
    if kind is dict:
        if all(type(key) is str for key in value) and not _TAGS.intersection(value):
            return {key: _encode(item, f"{path}[{key!r}]") for key, item in value.items()}
        return {_DICT: [
            [_encode(key, f"{path}<key {key!r}>"), _encode(item, f"{path}[{key!r}]")] for key, item in value.items()
        ]}
    raise UnencodableValue(f"{path}: a {kind.__name__} cannot be stored")


def _decode(obj: dict) -> Any:
    # A plain dict never carries a tag key (`_encode` turns one that does into a `_DICT`), so a tag means a tag.
    if len(obj) == 1:
        if _TUPLE in obj:
            return tuple(obj[_TUPLE])
        if _DICT in obj:
            return {key: item for key, item in obj[_DICT]}
    return obj


class RedisFlowPersistence(BasePersistence[dict, dict, dict]):
    """PTB persistence for the customer bot's `user_data` and conversations, in Redis, fail-open."""

    _SCAN_BATCH = 500
    _COMPONENT = "bot_flow_persistence"  # the shared Redis-failure reporter's throttle and Sentry tag

    def __init__(
        self,
        redis_url: str,
        *,
        namespace: str = "",
        update_interval: float = 5,
    ):
        super().__init__(
            store_data=PersistenceInput(user_data=True, chat_data=False, bot_data=False, callback_data=False),
            update_interval=update_interval,
        )
        self._redis_url = redis_url
        self._prefix = f"{namespace}:" if namespace else ""
        # Bound once, like the conversation timeouts built in the same `initialize()`; read live, a shorter life would
        # apply before the restart that shortens the sign-up backstop it must cover.
        self._ttl_seconds = get_setting("USER_DATA_TTL_SECONDS")
        self._client: Optional[aioredis.Redis] = None

    # -- Redis ----------------------------------------------------------------

    def _redis(self) -> aioredis.Redis:
        """Built on first use, inside the running loop; a bounded pool, so a shutdown write of many users waits."""
        if self._client is None:
            pool = aioredis.BlockingConnectionPool.from_url(
                self._redis_url,
                max_connections=8,
                timeout=5,
                socket_connect_timeout=5,
                socket_timeout=5,
                decode_responses=True,
            )
            self._client = aioredis.Redis.from_pool(pool)
        return self._client

    def _key(self, keyspace_key: str) -> str:
        return f"{self._prefix}{keyspace_key}"

    def _report_failure(self, operation: str, error: Exception, subject: str = "") -> None:
        """A WARNING naming what failed (`subject`: the Redis key, if any), then the shared throttled alert.
        `operation` is generic ("saving user_data"), so the alert text does not vary per user."""
        logger.warning("Flow persistence: %s failed%s, serving on without it (%s: %s)",
                       operation, f" for {subject}" if subject else "", type(error).__name__, error)
        report_redis_failure(self._COMPONENT, f"{operation}: {error}", tier="cache")

    async def _load(self, pattern: str) -> list[object]:
        """Every decodable value under `pattern` (SCAN, then MGET in batches); a value that will not decode is
        dropped with an error. Raises on a Redis failure, for the caller to fail open."""
        client = self._redis()
        keys = [key async for key in client.scan_iter(match=self._key(pattern), count=self._SCAN_BATCH)]
        values = []
        for start in range(0, len(keys), self._SCAN_BATCH):
            batch = keys[start:start + self._SCAN_BATCH]
            for key, text in zip(batch, await client.mget(batch)):
                if text is None:
                    continue  # expired between SCAN and MGET
                try:
                    values.append(loads(text))
                except (ValueError, TypeError) as error:  # not JSON, or a malformed tag (`{"__dict__": 5}`)
                    logger.error("Flow persistence: %s is not readable, ignored (%s)", key, error)
        return values

    async def _write(self, operation: str, keyspace_key: str, text: Optional[str]) -> None:
        """SET with a fresh TTL, or DEL for `None`; a failure is reported, never raised."""
        key = self._key(keyspace_key)
        try:
            if text is None:
                await self._redis().delete(key)
            else:
                await self._redis().set(key, text, ex=self._ttl_seconds)
        except Exception as error:
            self._report_failure(operation, error, subject=key)

    # -- user_data ------------------------------------------------------------

    async def get_user_data(self) -> dict[int, dict]:
        try:
            entries = await self._load(RedisKeyspace.bot_flow_user_data_pattern())
        except Exception as error:
            self._report_failure("loading user_data", error)
            return {}
        restored = {}
        for entry in entries:
            if isinstance(entry, dict) and type(entry.get("user_id")) is int and isinstance(entry.get("data"), dict):
                restored[entry["user_id"]] = entry["data"]
        return restored

    async def update_user_data(self, user_id: int, data: dict) -> None:
        if not data:
            await self.drop_user_data(user_id)
            return
        try:
            text = dumps({"user_id": user_id, "data": data})
        except UnencodableValue as refused:
            logger.error("Flow persistence: user_data of %s not saved this time: %s", user_id, refused)
            return
        await self._write("saving user_data", RedisKeyspace.bot_flow_user_data(user_id), text)

    async def drop_user_data(self, user_id: int) -> None:
        await self._write("dropping user_data", RedisKeyspace.bot_flow_user_data(user_id), None)

    async def refresh_user_data(self, user_id: int, user_data: dict) -> None:
        return None  # one process owns the data; nothing to merge in

    # -- conversations --------------------------------------------------------

    async def get_conversations(self, name: str) -> dict:
        try:
            entries = await self._load(RedisKeyspace.bot_flow_conversation_pattern(name))
        except Exception as error:
            self._report_failure("loading conversations", error, subject=name)
            return {}
        restored = {}
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("key"), tuple) and "state" in entry:
                restored[entry["key"]] = entry["state"]
        return restored

    async def update_conversation(self, name: str, key: tuple, new_state: Optional[object]) -> None:
        if len(key) != 2:
            logger.error("Flow persistence: conversation %s has a key of %d parts; only (chat, user) is stored",
                         name, len(key))
            return
        chat_id, user_id = key
        text = None
        if new_state is not None:
            try:
                text = dumps({"key": tuple(key), "state": new_state})
            except UnencodableValue as refused:
                logger.error("Flow persistence: conversation %s for %s not saved: %s", name, key, refused)
                return
        await self._write(
            "saving a conversation", RedisKeyspace.bot_flow_conversation(name, chat_id, user_id), text,
        )

    # -- not stored -----------------------------------------------------------

    async def get_chat_data(self) -> dict[int, dict]:
        return {}

    async def get_bot_data(self) -> dict:
        return {}

    async def get_callback_data(self) -> None:
        return None

    async def update_chat_data(self, chat_id: int, data: dict) -> None:
        return None

    async def update_bot_data(self, data: dict) -> None:
        return None

    async def update_callback_data(self, data) -> None:
        return None

    async def drop_chat_data(self, chat_id: int) -> None:
        return None

    async def refresh_chat_data(self, chat_id: int, chat_data: dict) -> None:
        return None

    async def refresh_bot_data(self, bot_data: dict) -> None:
        return None

    async def flush(self) -> None:
        """PTB's last call, after the final write (`Application.shutdown`): close the connections."""
        client, self._client = self._client, None
        if client is not None:
            try:
                await client.aclose()
            except Exception as error:
                logger.warning("Flow persistence: closing Redis failed (%s)", error)


def build_flow_persistence(redis_url: str) -> RedisFlowPersistence:
    """The persistence production gives the customer bot's Application."""
    return RedisFlowPersistence(redis_url)
