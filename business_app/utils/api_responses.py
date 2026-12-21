"""
Standardized API Response Helpers
Provides type-safe, consistent response formats for all API endpoints
"""

from typing import Any, Callable, Dict, List, Optional, Union
from flask import jsonify
from pydantic import BaseModel, Field, ConfigDict

from business_app.utils.exceptions import STATE_CHANGED_MESSAGE_KEY, StateChangedError


class APIResponse(BaseModel):
    """Standard API response model"""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    success: bool = Field(..., description="Whether the request was successful")
    message: Optional[str] = Field(None, description="Human-readable message")
    data: Optional[Any] = Field(None, description="Response data payload")
    errors: Optional[List[str]] = Field(None, description="List of error messages")
    meta: Optional[Dict[str, Any]] = Field(None, description="Metadata (pagination, etc.)")


class PaginationMeta(BaseModel):
    """Pagination metadata"""

    page: int = Field(..., ge=1, description="Current page number")
    per_page: int = Field(..., ge=1, le=100, description="Items per page")
    total: int = Field(..., ge=0, description="Total number of items")
    pages: int = Field(..., ge=0, description="Total number of pages")
    has_next: bool = Field(..., description="Whether there is a next page")
    has_prev: bool = Field(..., description="Whether there is a previous page")


def success_response(data: Any = None, message: str = None, meta: Dict[str, Any] = None, status_code: int = 200):
    """
    Create a successful API response

    Args:
        data: Response data payload
        message: Optional success message
        meta: Optional metadata (pagination, etc.)
        status_code: HTTP status code (default: 200)

    Returns:
        Flask response tuple (json, status_code)

    Example:
        return success_response(
            data={'order': order_data},
            message='Order created successfully',
            status_code=201
        )
    """
    response = APIResponse(success=True, message=message, data=data, meta=meta)
    return jsonify(response.model_dump(exclude_none=True)), status_code


def error_response(
    message: str, errors: Union[List[str], Dict[str, Any], str, None] = None, status_code: int = 400, data: Any = None
):
    """
    Create an error API response

    Args:
        message: Main error message
        errors: Additional error details (can be string, list, or dict)
        status_code: HTTP status code (default: 400)
        data: Optional data to include with error

    Returns:
        Flask response tuple (json, status_code)

    Example:
        return error_response(
            message='Validation failed',
            errors=['Email is required', 'Phone number invalid'],
            status_code=400
        )
    """
    # Convert errors to list format
    error_list = None
    if errors is not None:
        if isinstance(errors, str):
            error_list = [errors]
        elif isinstance(errors, dict):
            # Convert dict to list of "field: error" strings
            error_list = []
            for field, field_errors in errors.items():
                if isinstance(field_errors, list):
                    for err in field_errors:
                        error_list.append(f"{field}: {err}")
                else:
                    error_list.append(f"{field}: {field_errors}")
        elif isinstance(errors, list):
            error_list = errors

    response = APIResponse(success=False, message=message, errors=error_list, data=data)
    return jsonify(response.model_dump(exclude_none=True)), status_code


def pagination_meta(page: int, per_page: int, total: int) -> Dict[str, Any]:
    """The pagination block as a plain dict.

    `paginated_response` publishes it as the response's TOP-LEVEL `meta`. A route whose data
    envelope carries its own `meta` — the sales Visits feed, which publishes the resolved date
    window beside the rows so the page never re-derives the period it asked for — builds it from
    HERE instead of restating `pages`/`has_next`, so every list in the estate pages the same way.
    """
    import math

    pages = math.ceil(total / per_page) if per_page > 0 else 0
    return PaginationMeta(
        page=page, per_page=per_page, total=total, pages=pages, has_next=page < pages, has_prev=page > 1
    ).model_dump()


def paginated_response(
    items: List[Any], page: int, per_page: int, total: int, message: str = None, additional_meta: Dict[str, Any] = None
):
    """
    Create a paginated API response

    Args:
        items: List of items for current page
        page: Current page number
        per_page: Items per page
        total: Total number of items
        message: Optional message
        additional_meta: Additional metadata to include

    Returns:
        Flask response tuple (json, status_code)

    Example:
        return paginated_response(
            items=orders,
            page=1,
            per_page=20,
            total=150,
            message='Orders retrieved successfully'
        )
    """
    meta = pagination_meta(page=page, per_page=per_page, total=total)

    # Add any additional metadata
    if additional_meta:
        meta.update(additional_meta)

    return success_response(data={"items": items}, message=message, meta=meta, status_code=200)


def created_response(data: Any = None, message: str = "Resource created successfully"):
    """
    Create a 201 Created response

    Args:
        data: Created resource data
        message: Success message

    Returns:
        Flask response tuple (json, 201)
    """
    return success_response(data=data, message=message, status_code=201)


def no_content_response():
    """
    Create a 204 No Content response

    Returns:
        Flask response tuple ('', 204)
    """
    return "", 204


def not_found_response(message: str = "Resource not found", resource_type: str = None):
    """
    Create a 404 Not Found response

    Args:
        message: Error message
        resource_type: Type of resource that wasn't found

    Returns:
        Flask response tuple (json, 404)
    """
    if resource_type:
        message = f"{resource_type} not found"

    return error_response(message=message, status_code=404)


def unauthorized_response(message: str = "Authentication required"):
    """
    Create a 401 Unauthorized response

    Args:
        message: Error message

    Returns:
        Flask response tuple (json, 401)
    """
    return error_response(message=message, status_code=401)


def forbidden_response(message: str = "Access forbidden"):
    """
    Create a 403 Forbidden response

    Args:
        message: Error message

    Returns:
        Flask response tuple (json, 403)
    """
    return error_response(message=message, status_code=403)


def validation_error_response(*args, **kwargs):
    """
    Create a 400 Bad Request response for validation errors

    Args:
        errors: Validation error details. Accepts legacy positional or keyword forms.
        error_code: Optional machine-readable code (e.g. "PLACE_GROUP_MIN_ADDRESSES").
            Surfaced as ``data.error_code`` — the same envelope the rest of the API
            already uses for machine-readable codes (see api/orders.py's
            ASL_BELGISI_UNAVAILABLE and api/auth.py's ACCOUNT_MATCH_FOUND) — so UI
            clients can branch on the code instead of matching on prose. Omitted
            entirely when None, keeping legacy responses byte-identical.
        details: Optional refusal details (e.g. the ``product_id`` a page points at), surfaced as
            ``data.details`` beside the code. Omitted when empty.

    Returns:
        Flask response tuple (json, 400)

    Example:
        # From Pydantic ValidationError
        try:
            data = CreateOrderRequest(**request.get_json())
        except ValidationError as e:
            return validation_error_response(e.errors())

        # Propagating a service-layer fence code to the client
        except ValidationError as e:
            return validation_error_response(e.message, error_code=e.error_code)
    """
    errors = kwargs.pop("errors", None)
    error_code = kwargs.pop("error_code", None)
    details = kwargs.pop("details", None)
    if args:
        if errors is None:
            errors = args[0]
        elif not errors:
            errors = args[0]
    if errors is None:
        errors = "Validation failed"

    error_list = []

    if isinstance(errors, list):
        # Handle Pydantic validation errors
        for error in errors:
            if isinstance(error, dict):
                field = " -> ".join(str(loc) for loc in error.get("loc", []))
                msg = error.get("msg", "Validation error")
                error_list.append(f"{field}: {msg}" if field else msg)
            else:
                error_list.append(str(error))
    elif isinstance(errors, dict):
        # Handle dictionary of field errors
        for field, msg in errors.items():
            error_list.append(f"{field}: {msg}")
    else:
        error_list = [str(errors)]

    data = {"error_code": error_code} if error_code else {}
    if details:
        data["details"] = details
    return error_response(
        message="Validation failed",
        errors=error_list,
        status_code=400,
        data=data or None,
    )


def conflict_response(
    message: str = "Resource already exists",
    *,
    error_code: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
):
    """
    Create a 409 Conflict response

    Args:
        message: Error message
        error_code: Optional machine-readable code, surfaced as ``data.error_code`` (the envelope
            ``validation_error_response`` uses). Omitted when None.
        details: Optional facts behind the code, surfaced as ``data.details``. Omitted when empty.

    Returns:
        Flask response tuple (json, 409)
    """
    data: Dict[str, Any] = {"error_code": error_code} if error_code else {}
    if details:
        data["details"] = details
    return error_response(message=message, status_code=409, data=data or None)


def state_changed_response(details: Optional[Dict[str, Any]] = None):
    """409 for a customer write whose screen is stale (`exceptions.StateChangedError`, spec 2026-10-27 §16 M2):
    "This changed. Refresh to see the latest." in the request's language, and `data.reason_code` STATE_CHANGED for
    the clients to branch on. `details` (the error's `reason`, a `quote`) joins `data` beside it."""
    from business_app.utils.translations import get_translation

    return error_response(
        message=get_translation(STATE_CHANGED_MESSAGE_KEY),
        status_code=409,
        data={"reason_code": "STATE_CHANGED", **(details or {})},
    )


def staff_state_changed_body(details: Dict[str, Any]):
    """409 `exceptions.StateChangedError` in the top-level envelope the staff clients parse (`error_code`
    STATE_CHANGED, `details` as given, "This changed. Refresh to see the latest." in the request's language).

    Rolls nothing back: each caller rolls its refused write back itself, before it draws anything it adds to
    `details` (the price change's quote). `handle_api_exception` cannot answer it, since it maps by exact type."""
    from business_app.utils.error_handlers import ErrorResponse
    from business_app.utils.translations import get_translation

    body, status = ErrorResponse.build_error_response(
        "CONFLICT",
        get_translation(STATE_CHANGED_MESSAGE_KEY),
        details=details,
        error_code="STATE_CHANGED",
        status_code=409,
    )
    return jsonify(body), status


def staff_state_changed_response(exc: StateChangedError):
    """A staff write refused because the screen it was drawn from no longer holds (the Cash screen's hand-in
    button): rolls the refused write back, then answers `staff_state_changed_body` with the error's details. For
    the staff routes, which never touch the session themselves."""
    from business_app import db

    db.session.rollback()
    return staff_state_changed_body(exc.details)


def price_changed_response(exc: StateChangedError, requote: Callable[[], Dict[str, Any]], *, envelope: str):
    """409 for a create whose shown total no longer holds: the refusal plus the quote the screen must show now.

    Rolls the session back FIRST (the refused write must leave nothing behind, not even the courtesy claim), then
    asks `requote` for the estimate of the same checkout; a quote that cannot be drawn (`ValidationError`) is `None`.
    `envelope` is the shape the caller's clients parse: "customer" is the data envelope (`data.reason_code`,
    `data.reason`, `data.quote`), "staff" the top-level one (`staff_state_changed_body`)."""
    from business_app import db
    from business_app.utils.exceptions import ValidationError

    db.session.rollback()
    try:
        quote = requote()
    except ValidationError:
        quote = None
    details = {**(exc.details or {}), "quote": quote}
    if envelope == "customer":
        return state_changed_response(details)
    return staff_state_changed_body(details)


def internal_error_response(message: str = "Internal server error", error_id: str = None):
    """
    Create a 500 Internal Server Error response

    Args:
        message: Error message
        error_id: Optional error tracking ID

    Returns:
        Flask response tuple (json, 500)
    """
    meta = {"error_id": error_id} if error_id else None

    response = APIResponse(success=False, message=message, meta=meta)
    return jsonify(response.model_dump(exclude_none=True)), 500


# Export all response functions
__all__ = [
    "APIResponse",
    "PaginationMeta",
    "success_response",
    "error_response",
    "paginated_response",
    "pagination_meta",
    "created_response",
    "no_content_response",
    "not_found_response",
    "unauthorized_response",
    "forbidden_response",
    "validation_error_response",
    "conflict_response",
    "state_changed_response",
    "staff_state_changed_body",
    "staff_state_changed_response",
    "price_changed_response",
    "internal_error_response",
]
