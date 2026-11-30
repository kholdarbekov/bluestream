"""A signature-enforcing call spy shared by test modules."""

import inspect


def spy(monkeypatch, obj, attr, result=None):
    """Signature-enforcing spy: a wrong-arity or wrong-keyword call raises here
    instead of being silently accepted.

    For a Celery task's `.delay` the signature that carries the payload is the TASK's:
    `Task.delay(self, *args, **kwargs)` binds anything at all, so enforcing IT enforced
    nothing. `run` is the task's own function with `self` already bound on a `bind=True`
    task — which is what `push_sales_event` and `push_agent_order_confirmation` are.
    """
    real = getattr(obj, attr)
    signature = inspect.signature(obj.run if attr == "delay" else real)
    calls = []

    def fake(*args, **kwargs):
        signature.bind(*args, **kwargs)
        calls.append((args, kwargs))
        return result

    monkeypatch.setattr(obj, attr, fake)
    return calls
