"""Read what one logger emits, whatever earlier tests in the same process did to it."""

import logging
from contextlib import contextmanager


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


@contextmanager
def captured_records(logger):
    """Every record `logger` emits during the block, DEBUG and up (a handler on the logger itself: the app's logging
    config may stop propagation to the root handler caplog reads).

    The level goes through `setLevel`, never a patched `logger.level`: only `setLevel` drops the cached `isEnabledFor`
    answers, and an INFO cached as off by an earlier test would hide the lines the block is there to read.
    """
    handler = _Records()
    level, disabled = logger.level, logger.disabled
    logger.disabled = False
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        yield handler.records
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
        logger.disabled = disabled
