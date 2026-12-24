"""Logging a failure where the exception's own text may hold somebody's personal data."""

import sys
import traceback
from functools import wraps

from flask import current_app
from werkzeug.exceptions import HTTPException

from business_app.utils.api_responses import internal_error_response, not_found_response
from business_app.utils.constants import MAX_DB_INT
from business_app.utils.exceptions import NotFoundError


def current_failure() -> str:
    """The exception being handled, without its text: a database error quotes the values it was given.

    Read here and not in the caller, because Sentry reports the variables of the function that logs.
    """
    error_type, _, trace = sys.exc_info()
    return f"{error_type.__name__}\n{''.join(traceback.format_tb(trace))}"


def answers_failures(view):
    """For a route: 404 for what does not exist, and a 500 whose log line holds no search term, address or name.
    The route's URL parameters are ids."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        if any(value > MAX_DB_INT for value in kwargs.values()):  # no row has it, and a database may choke on it
            return not_found_response()
        try:
            return view(*args, **kwargs)
        except NotFoundError as exc:
            return not_found_response(message=str(exc))
        except HTTPException:
            raise
        except Exception:  # noqa: BLE001
            current_app.logger.error("%s %s failed: %s", view.__name__, kwargs, current_failure())
            return internal_error_response("The request failed")

    return wrapper
