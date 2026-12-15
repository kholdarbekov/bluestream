"""Both bots send Sentry the same share of performance traces and profiles (owner decision 40h): 5% and 1%, unless
SENTRY_TRACES_SAMPLE_RATE / SENTRY_PROFILES_SAMPLE_RATE say otherwise.

Each bot calls `sentry_sdk.init` at import time and only when SENTRY_DSN is set, which the test process blanks, so the
defaults are read from the call itself in each bot's source.
"""

import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _sample_rate_defaults(bot_module: str) -> dict:
    """`{keyword: (env var, default)}` of the bot's `sentry_sdk.init(traces_sample_rate=float(os.environ.get(...)))`."""
    tree = ast.parse((REPO / bot_module).read_text(encoding="utf-8"))
    [init] = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "init"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "sentry_sdk"
    ]
    rates = {}
    for keyword in init.keywords:
        if keyword.arg in ("traces_sample_rate", "profiles_sample_rate"):
            [environ_get] = keyword.value.args  # float(os.environ.get(NAME, DEFAULT))
            name, default = (argument.value for argument in environ_get.args)
            rates[keyword.arg] = (name, default)
    return rates


@pytest.mark.unit
@pytest.mark.parametrize("bot_module", ["staff_bot/bot.py", "telegram_bot/bot.py"])
def test_each_bot_samples_five_percent_of_traces_and_one_percent_of_profiles(bot_module):
    assert _sample_rate_defaults(bot_module) == {
        "traces_sample_rate": ("SENTRY_TRACES_SAMPLE_RATE", "0.05"),
        "profiles_sample_rate": ("SENTRY_PROFILES_SAMPLE_RATE", "0.01"),
    }
