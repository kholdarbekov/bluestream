"""Every Celery task parameter that can carry personal data or a secret declares the mask Celery and Sentry show it
through (`business_app/tasks/secret_arguments.py`; spec 2026-11-23 §4.5, Q9).

Celery prints a task's arguments on the worker's "received" and failure lines and in the task-sent event Flower keeps,
and Sentry's Celery integration attaches them raw to every event raised while the task runs. A parameter is flagged
when its name is hidden (`shared.secret_scrub.names_hidden`), when it is named like a body (`payload`, `order_info`,
`details`, `*_data`), or when it is annotated as a mapping or a list of mappings. Every task the worker registers is
read: the modules of the `include` list, as a production worker imports them.
"""

import collections.abc
import importlib
import inspect
import sys
import typing
from unittest import mock

import pytest

from business_app.tasks.secret_arguments import hidden, personal
from shared.secret_scrub import names_hidden
from shared.validators import mask_phone_number

pytestmark = pytest.mark.unit

_BODY_NAMES = frozenset({"payload", "order_info", "details"})
_MAPPINGS = (dict, collections.abc.Mapping, collections.abc.MutableMapping)
_SEQUENCES = (list, tuple, collections.abc.Sequence)

# Task name -> {parameter: mask}. Personal data goes through `personal`; secrets through `hidden` or a phone mask.
DECLARED = {
    "staff.notify_new_order": {"order_info": personal},
    "staff.notify_order_assigned": {"order_info": personal},
    "staff.notify_order_reassigned": {"order_info": personal},
    "staff.notify_order_cancelled": {"order_info": personal},
    "staff.notify_order_unassigned": {"order_info": personal},
    "staff.push_bottle_event": {"payload": personal},
    "staff.push_expense_event": {"payload": personal},
    "staff.push_stock_event": {"payload": personal},
    "staff.push_delivery_failed": {"payload": personal},
    "staff.notify_order_address_changed": {"payload": personal},
    "sales.push_sales_event": {"payload": personal},
    "business_app.tasks.delivery_tasks.process_delivery_confirmation_task": {"confirmation_data": personal},
    "business_app.tasks.delivery_tasks.handle_delivery_exception_task": {"details": personal},
    "business_app.tasks.notification_tasks.send_loyalty_notification_task": {"data": personal},
    "business_app.tasks.notification_tasks.send_bulk_notification_task": {"template_data": personal},
    "business_app.tasks.payment_tasks.process_payment_verification": {"verification_data": personal},
    "business_app.tasks.order_tasks.process_bulk_order_updates": {"order_updates": personal},
    # Secrets, declared before Q9
    "business_app.tasks.notification_tasks.send_verification_email_task": {"verification_token": hidden},
    "business_app.tasks.notification_tasks.send_registration_otp_task": {
        "otp_code": hidden,
        "phone": mask_phone_number,
    },
    "business_app.tasks.notification_tasks.send_verification_sms_task": {
        "otp_code": hidden,
        "phone_number": mask_phone_number,
    },
    "business_app.tasks.notification_tasks.send_password_reset_email_task": {"reset_token": hidden},
    "business_app.tasks.payment_tasks.process_payment_webhook": {"webhook_data": hidden},
    "business_app.tasks.payment_tasks.handle_payment_webhook": {"webhook_metadata": hidden},
    # A `token` by name: the dedupe key a cash collection's confirmation is sent under
    "business_app.tasks.notification_tasks.send_payment_confirmation_task": {"collection_state_token": hidden},
}


@pytest.fixture(scope="module")
def registered_tasks(app):
    """Every task a production worker registers: `make_celery()` (handed the pytest app, the guard of
    tests/unit/test_sales_beat_entries.py), then each module of its `include` list."""
    module_name = "business_app.tasks.celery_app"
    if module_name not in sys.modules:
        with mock.patch("business_app.create_app", return_value=app):
            import business_app.tasks.celery_app  # noqa: F401
    celery = sys.modules[module_name].celery
    for included in celery.conf.include:
        importlib.import_module(included)
    return {name: task for name, task in celery.tasks.items() if not name.startswith("celery.")}


def _a_mapping(annotation) -> bool:
    """A mapping, an optional one, or a list of mappings."""
    origin = typing.get_origin(annotation)
    if annotation in (dict, typing.Dict, typing.Mapping) or origin in _MAPPINGS:
        return True
    if origin is typing.Union:
        return any(_a_mapping(arg) for arg in typing.get_args(annotation))
    return origin in _SEQUENCES and any(_a_mapping(arg) for arg in typing.get_args(annotation))


def _flagged(task) -> set:
    hints = typing.get_type_hints(task.run)
    return {
        name
        for name in inspect.signature(task.run).parameters
        if names_hidden(name)
        or name in _BODY_NAMES
        or name.endswith("_data")
        or _a_mapping(hints.get(name))
    }


def test_every_task_carrying_personal_data_declares_a_mask(registered_tasks):
    flagged = {
        (name, parameter): getattr(task, "secret_arguments", {}).get(parameter)
        for name, task in registered_tasks.items()
        for parameter in _flagged(task)
    }

    assert flagged == {
        (name, parameter): mask for name, masks in DECLARED.items() for parameter, mask in masks.items()
    }


def test_nothing_is_declared_that_the_task_does_not_take(registered_tasks):
    for name, task in registered_tasks.items():
        declared = set(getattr(task, "secret_arguments", {}) or {})
        assert declared <= set(inspect.signature(task.run).parameters), name
