"""Pins every registered setting to the contract the Settings page and its readers rely on (spec 2026-12-13 §2).

Each check runs over the REAL registry, so a def added to any `shared/settings/defs/<group>.py` is held to it the
moment it lands: an operator-facing label and description, choices for an enum, the services to restart for a
restart-bound value, a beat-bound value actually read where beat builds its schedule, `depends_on` naming real keys,
and a default that evaluates (a Flask-config default inside an app context) to a value of the def's own type.
"""

import inspect
import re
import types

import pytest

from shared.settings import FLASK_CONFIG, REGISTRY, SettingDef, default_value
from shared.settings.registry import _assemble
from tests.unit.test_celery_task_wiring_cleanup import celery_app_module  # noqa: F401  (fixture)

DEFS = list(REGISTRY.values())
IDS = [definition.key for definition in DEFS]


@pytest.mark.parametrize("definition", DEFS, ids=IDS)
def test_every_def_has_an_operator_facing_label_and_description(definition):
    assert definition.label.strip() and definition.description.strip()


@pytest.mark.parametrize("definition", [d for d in DEFS if d.type == "enum"], ids=lambda d: d.key)
def test_every_enum_offers_its_choices(definition):
    assert definition.choices


@pytest.mark.parametrize("definition", [d for d in DEFS if d.apply == "restart"], ids=lambda d: d.key)
def test_every_restart_bound_def_names_the_services_to_restart(definition):
    assert definition.restart_services


@pytest.mark.parametrize("definition", [d for d in DEFS if d.depends_on], ids=lambda d: d.key)
def test_every_dependency_is_a_registered_key_read_by_a_rule(definition):
    assert definition.validate is not None
    assert set(definition.depends_on) <= set(REGISTRY)


def test_the_registry_refuses_a_dependency_on_an_unregistered_key():
    orphan = SettingDef(
        key="TEST_ORPHAN", group="orders", section="test", type="int", default=lambda: 1, label="L",
        description="D", validate=lambda value, effective: None, depends_on=("NO_SUCH_SETTING",),
    )
    with pytest.raises(ValueError, match="NO_SUCH_SETTING"):
        _assemble((types.SimpleNamespace(__name__="shared.settings.defs.orders", DEFS=[orphan]),))


@pytest.mark.parametrize(
    "extra",
    [{"depends_on": ("MIN_ORDER_AMOUNT",)},                                          # no rule reads it
     {"depends_on": ("TEST_X",), "validate": lambda value, effective: None},         # itself
     {"depends_on": "MIN_ORDER_AMOUNT", "validate": lambda value, effective: None}],  # a string, not a tuple
)
def test_a_def_refuses_a_meaningless_dependency(extra):
    with pytest.raises(ValueError, match="depends_on"):
        SettingDef(key="TEST_X", group="orders", section="test", type="int", default=lambda: 1, label="L",
                   description="D", **extra)


def test_every_beat_reload_def_is_read_where_beat_builds_its_schedule(celery_app_module):
    celery_app = celery_app_module
    beat_keys = {key for key, definition in REGISTRY.items() if definition.beat_reload}
    # make_celery() ran at import: the values the live schedule was built from.
    assert set(celery_app._beat_settings) == beat_keys
    source = inspect.getsource(celery_app.make_celery)
    unread = [
        key for key in sorted(beat_keys)
        if not re.search(rf"""beat_values(?:\[|\.get\()\s*["']{key}["']""", source)
    ]
    assert not unread, f"beat_reload settings make_celery never reads from beat_values: {unread}"


@pytest.mark.parametrize("definition", [d for d in DEFS if d.default is not FLASK_CONFIG], ids=lambda d: d.key)
def test_a_code_default_evaluates_to_a_value_of_its_type(definition):
    _assert_default_is_of_its_type(definition, definition.default())


@pytest.mark.parametrize("definition", [d for d in DEFS if d.default is FLASK_CONFIG], ids=lambda d: d.key)
def test_a_flask_config_default_evaluates_inside_the_app(app, definition):
    _assert_default_is_of_its_type(definition, default_value(definition))


def _assert_default_is_of_its_type(definition, value):
    # The default is what the page shows and what the readers get with no override: it must coerce as one.
    definition.coerce(definition.to_json(value))
