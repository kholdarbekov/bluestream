"""The one answer to "is this the task's last attempt?" for bound Celery tasks.

`task.retry(exc=exc)` re-raises `exc` itself once retries are spent (Celery 5.5), never
`MaxRetriesExceededError`, so an `except MaxRetriesExceededError` around it never runs. A task with a
"retries exhausted" branch asks this BEFORE it retries.
"""


def retries_exhausted(task) -> bool:
    """Whether the running attempt is the last one `task.max_retries` allows (a retry would be refused)."""
    return task.max_retries is not None and task.request.retries >= task.max_retries
