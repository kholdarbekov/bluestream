"""`tests/sentry_event_capture.reported` closes the Sentry client it made, also when the block under test raises."""

import pytest
import sentry_sdk

from tests.sentry_event_capture import reported


def test_reported_closes_its_client_when_the_block_raises(monkeypatch):
    closed = []
    real_close = sentry_sdk.Client.close

    def close(self, timeout=None, callback=None):
        closed.append(self)
        return real_close(self, timeout=timeout, callback=callback)

    monkeypatch.setattr(sentry_sdk.Client, "close", close)

    with pytest.raises(RuntimeError, match="the block failed"), reported(lambda event, hint: event):
        raise RuntimeError("the block failed")

    assert len(closed) == 1
