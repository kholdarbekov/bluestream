"""The one Redis run lock behind the scheduled reminder runs (`reminders.run_daily`, `onboarding.run_hourly`).

SET NX EX with a per-run token. A held lock or an unreachable Redis skips the run (fail closed, TIER_RELIABILITY);
the release drops the lock only while it is still the run's own, so a run that outlived its TTL never drops the
next run's lock.
"""

import logging
import uuid
from contextlib import contextmanager
from typing import Iterator, Optional


@contextmanager
def run_lock(client, key: str, *, ttl: int, logger: logging.Logger, log_prefix: str) -> Iterator[Optional[dict]]:
    """Hold `key` for the block. Yields None while the lock is held, else the run's skip summary:
    `{"skipped": "locked"}` (another run holds it) or `{"skipped": "lock_unavailable"}` (Redis failed).

    `client` and `logger` are the calling task module's, so its tests' Redis fakes and log captures still apply.
    """
    token = uuid.uuid4().hex
    skipped = None
    try:
        if not client.set(key, token, nx=True, ex=ttl):
            logger.warning("%s: another run holds the lock; run skipped", log_prefix)
            skipped = {"skipped": "locked"}
    except Exception:  # noqa: BLE001 - a lock we cannot take is a run we do not start
        logger.exception("%s: the run lock is unavailable; run skipped", log_prefix)
        skipped = {"skipped": "lock_unavailable"}
    if skipped is not None:
        yield skipped
        return
    try:
        yield None
    finally:
        _release(client, key, token, logger, log_prefix)


def _release(client, key: str, token: str, logger: logging.Logger, log_prefix: str) -> None:
    """Delete the lock only while it is still ours: a run that outlived its TTL must not drop the next run's lock."""
    try:
        if client.get(key) == token.encode():
            client.delete(key)
    except Exception:  # noqa: BLE001 - the TTL frees it anyway
        logger.warning("%s: could not release the run lock", log_prefix, exc_info=True)
