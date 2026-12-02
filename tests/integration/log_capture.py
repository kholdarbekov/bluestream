"""The lines production's log handlers would write during a test: `log_lines`, a fixture (import it into the test
module, `# noqa: F401`). Moved from tests/integration/test_telegram_login_route.py (spec 2026-11-23 §4.5, Task 14)."""

import logging

import pytest

from business_app.utils.logging_config import SecuritySensitiveFilter, StructuredFormatter


class _Lines(logging.Handler):
    """The lines a production handler writes: the security filter, then the structured formatter."""

    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.addFilter(SecuritySensitiveFilter())
        self.setFormatter(StructuredFormatter())
        self.lines = []

    def emit(self, record):
        self.lines.append(self.format(record))


@pytest.fixture
def log_lines(app):
    handler = _Lines()
    loggers = [logging.getLogger(), app.logger]
    levels = [logger.level for logger in loggers]
    for logger in loggers:
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
    try:
        yield handler.lines
    finally:
        for logger, level in zip(loggers, levels):
            logger.removeHandler(handler)
            logger.setLevel(level)
