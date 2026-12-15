"""Flask-Limiter counts in Redis outside tests (owner decision 2, 2026-12-14).

Every config class set RATELIMIT_STORAGE_URL, a name Flask-Limiter never reads (it reads RATELIMIT_STORAGE_URI), so the
general limit and the uploads, Telegram sign-in, unsubscribe and coverage-check limits counted in each gunicorn
worker's memory: with 2 workers a visitor got up to double the limit, and every restart reset it. The names are read
from Flask-Limiter itself (`ConfigVars`), not restated here.
"""

import pytest
from flask_limiter.constants import ConfigVars

from business_app.config.base import BaseConfig
from business_app.config.development import DevelopmentConfig
from business_app.config.production import ProductionConfig
from business_app.config.staging import StagingConfig
from business_app.config.testing import TestingConfig

PROD_REDIS = "redis://:pw@redis.internal:6379/0"


@pytest.mark.parametrize("config_class", [DevelopmentConfig, StagingConfig, ProductionConfig])
def test_every_deployed_environment_gives_flask_limiter_its_redis(monkeypatch, config_class):
    monkeypatch.setenv("REDIS_URL", PROD_REDIS)
    config = config_class()

    assert getattr(config, ConfigVars.STORAGE_URI) == config.REDIS_URL
    assert getattr(config, ConfigVars.STORAGE_URI).startswith("redis://")


def test_tests_keep_counting_in_memory():
    """Unchanged for the suite: the old misspelling meant memory, and a test that switches the limiter on must not
    share counts with another run on the same Redis."""
    assert getattr(TestingConfig(), ConfigVars.STORAGE_URI) == "memory://"


@pytest.mark.parametrize(
    "config_class", [BaseConfig, DevelopmentConfig, StagingConfig, ProductionConfig, TestingConfig]
)
def test_no_config_class_keeps_the_name_flask_limiter_ignores(config_class):
    assert not hasattr(config_class, "RATELIMIT_STORAGE_URL")


def test_a_redis_outage_lets_requests_through():
    """Fail open, like the custom `rate_limit` counters: an unreachable Redis is no reason to answer every page 500."""
    assert getattr(BaseConfig, ConfigVars.SWALLOW_ERRORS) is True
