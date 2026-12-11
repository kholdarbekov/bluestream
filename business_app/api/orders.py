"""
Orders API endpoints
This file should be placed in business_app/api/orders.py
"""

import math

from flasgger import swag_from
from flask import Blueprint, request, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from datetime import datetime, UTC, timedelta

from business_app.utils.service_factory import (
    get_order_service,
    get_delivery_service,
    get_notification_service,
    get_analytics_service,
    get_cart_service,
    get_payment_service,
)
from business_app.utils.translations import get_translation
from business_app.utils import display_labels
from business_app.services.customer_order_actions import (
    cancel_refusal_copy,
    cancel_refusal_message,
    pay_refusal_message,
)
from business_app.serializers.order_serializers import (
    serialize_order,
    serialize_reorder_info,
    serialize_order_delivery,
    serialize_delivery_slot,
    serialize_order_payment,
    CreateOrderRequest,
    OrderFeedbackRequest,
    CartEstimateRequest,
    RetryPaymentRequest,
    CustomerCancelOrderRequest,
)
from business_app.serializers.sales_serializers import AgentConfirmationPayload
from business_app.services.sales.agent_order_confirmation_service import AgentOrderConfirmationService
from business_app.utils.decorators import validate_json, rate_limit
from business_app.utils.delivery_window import schedule_date_bounds
from business_app.services.order_service import ADMIN_REASON_REQUIRED_STATUSES, OrderService
from business_app.utils.constants import NotificationType
from shared.enums import OrderStatus
from shared.status_transitions import order_transitions_as_strings
from business_app.utils.validation_helpers import validate_list_request_params
from business_app.utils.error_handlers import handle_api_exception
from business_app.utils.exceptions import (
    ValidationError,
    NotFoundError,
    ForbiddenError,
    ConflictError,
    PayRefusedError,
    StateChangedError,
    TaxCommitteeUnavailableError,
)
from business_app.utils.api_responses import (
    success_response,
    error_response,
    created_response,
    not_found_response,
    validation_error_response,
    forbidden_response,
    internal_error_response,
    state_changed_response,
    price_changed_response,
)
from business_app.tasks.delivery_tasks import auto_assign_delivery_task
from business_app import db
from pydantic import ValidationError as PydanticValidationError

orders_bp = Blueprint("orders", __name__)

# `AgentConfirmationPayload.channel` -> the `response_channel` the answer is recorded under: the bot's body names
# "bot" (or nothing), which the request row has always recorded as "telegram".
AGENT_CONFIRMATION_CHANNELS = {"bot": "telegram", "web": "web"}


def _customer_payment_restrictions(user_id, order):
    """The customer's cash-on-delivery state for `order`'s destination, as a customer may see it.

    Place-aware: reported against the address the order goes to, not just the customer's own cluster (spec 5.5).
    Customer-facing: the place-scope NET total is a coworker's money at a shared address, never this customer's,
    so it is stripped before it leaves the server (spec §7)."""
    from business_app.services.cash_collection_service import CashCollectionService
    from business_app.utils.cod_cap import strip_place_scope_money_for_customer

    return strip_place_scope_money_for_customer(
        CashCollectionService().get_cod_restriction_context(user_id, delivery_address_id=order.delivery_address_id)
    )


def _rollback_session():
    db.session.rollback()


def _cancel_unpayable_order(order_id: int, reason: str) -> None:
    """Cancel an order `create_order` already committed whose payment cannot be opened (the pre-utilisation
    refused it), so the customer told "no order" has none left open. Best effort, as the Tax Committee branch always
    was: a cancel that fails is rolled back and the refusal is still answered."""
    try:
        get_order_service().cancel_order(order_id, reason=reason)
    except Exception:
        _rollback_session()


def _refusal_response(e: ValidationError):
    """A service refusal on the customer's order routes: its sentence in `message` (the bot and the website show it),
    rolled back, and its code, when it has one, as `data.error_code` (PAYMENT_METHOD_NOT_OFFERED_FOR_ITEMS,
    ORDER_STOCK_UNAVAILABLE, ORDER_MIN_AMOUNT, ...), so a client tells one refusal from another. An uncoded refusal is
    answered as before. `error_response`, not `validation_error_response`, which would replace `message` with
    "Validation failed"."""
    _rollback_session()
    return error_response(
        message=e.message, status_code=400, data={"error_code": e.error_code} if e.error_code else None
    )


@orders_bp.route("/", methods=["GET"])
@jwt_required()
@handle_api_exception
def get_orders():
    """Get user orders with pagination and filtering"""
    params = validate_list_request_params(
        default_per_page=20,
        max_per_page=50,
        allow_status_filter=True,
        status_enum=OrderStatus,
        allow_date_filter=True,
        allow_future_dates=True,
    )

    status_value = params.get("status")
    if hasattr(status_value, "value"):
        status_value = status_value.value

    paginated = get_order_service().get_user_orders_paginated(
        user_id=params["user_id"],
        page=params["page"],
        per_page=params["per_page"],
        status=status_value,
        start_date=params.get("start_date"),
        end_date=params.get("end_date"),
    )

    pages = (paginated["total"] + params["per_page"] - 1) // params["per_page"] if params["per_page"] else 0
    pagination_data = {
        "page": params["page"],
        "pages": pages,
        "per_page": params["per_page"],
        "total": paginated["total"],
        "has_next": params["page"] < pages,
        "has_prev": params["page"] > 1,
    }

    return success_response(
        data={
            "orders": [
                serialize_order(order, include_items=True, include_payment=True) for order in paginated["items"]
            ],
            "pagination": pagination_data,
        },
        message=get_translation("api.orders.list_retrieved"),
    )


@orders_bp.route("/<int:order_id>", methods=["GET"])
@jwt_required()
def get_order(order_id):
    """Get specific order details"""
    try:
        current_user_id = get_jwt_identity()
        details = get_order_service().get_order_details_for_user(order_id, current_user_id)
        order = details["order"]
        delivery_info = serialize_order_delivery(details["delivery"]) if details["delivery"] else None
        from business_app.services.cash_collection_service import CashCollectionService

        cash_collection_service = CashCollectionService()
        payment_timeline = cash_collection_service.get_order_payment_timeline(
            order.id, viewer_user_id=int(current_user_id)
        )

        return success_response(
            data={
                "order": serialize_order(order, include_items=True, include_delivery=True, include_payment=True),
                "delivery": delivery_info,
                "timeline": details["timeline"],
                "payment_timeline": payment_timeline,
                # The website's order modal shows these as they are (spec 2026-10-26 §12).
                "labels": display_labels.order_detail(order),
            },
            message=get_translation("api.orders.retrieved"),
        )

    except NotFoundError:
        return not_found_response(message=get_translation("api.orders.not_found"))
    except Exception as e:
        current_app.logger.error(f"Get order error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/emergency", methods=["POST"])
@jwt_required()
@rate_limit(max_requests=3, window_seconds=3600, per="user")  # 3 emergency orders per hour per user
def create_emergency_order():
    """Create an emergency order with priority delivery"""
    try:
        current_user_id = get_jwt_identity()

        # Validate request with Pydantic
        try:
            request_data = CreateOrderRequest(**request.get_json())
        except PydanticValidationError as e:
            return validation_error_response(e.errors())

        context = get_order_service().validate_user_emergency_order_access(current_user_id)
        user = context["user"]
        _, address = get_order_service().get_user_and_address_for_order(
            current_user_id,
            request_data.delivery_address_id,
        )
        if not address:
            return error_response(
                message=get_translation("api.addresses.not_found"),
                status_code=400,
            )

        # Emergency orders may carry an additional fee (env-driven; 0 by default
        # since delivery is currently free).
        emergency_fee = current_app.config["EMERGENCY_DELIVERY_FEE"]

        # Create order with emergency flag.
        order_data = {
            "items": request_data.items,
            "delivery_address": {
                "delivery_address_id": address.id,
                "street": address.street_address,
                "latitude": address.latitude,
                "longitude": address.longitude,
            },
            "delivery_notes": request_data.delivery_notes,
            "is_urgent": True,
            "payment_method": request_data.payment_method,
            "order_source": request_data.source,
            "emergency_fee": emergency_fee,
        }

        # Set delivery for within 2 hours
        emergency_delivery_time = datetime.now(UTC) + timedelta(hours=2)
        # Deliberately NO delivery_date: an emergency order must reach drivers
        # immediately. Dating it today would put it through the release gate, and
        # an emergency placed at 06:00 would be HELD until the 08:00 shift opens —
        # the exact opposite of what "emergency" means. A dateless order releases
        # at once, which is precisely today's behaviour.
        order_data["delivery_date"] = None

        order = get_order_service().create_order(current_user_id, order_data)

        # Create priority delivery
        delivery = get_delivery_service().create_emergency_delivery(order)

        # Immediate driver assignment
        auto_assign_delivery_task.apply_async(args=[delivery.id], countdown=30)

        # Notification failures should not fail order creation.
        try:
            get_notification_service().send_notification(
                user.id,
                NotificationType.ORDER_UPDATE,
                template_data={
                    "order_number": order.order_number,
                    "estimated_delivery": emergency_delivery_time.strftime("%H:%M"),
                },
            )
        except Exception as notification_error:
            current_app.logger.error(f"Emergency order notification failed: {notification_error}")

        return created_response(
            data={
                "order": serialize_order(order, include_items=True),
                "emergency_fee": emergency_fee,
                "estimated_delivery_time": emergency_delivery_time.isoformat(),
            },
            message=get_translation("api.orders.created"),
        )

    except NotFoundError:
        return not_found_response(message=get_translation("error.not_found"))
    except ForbiddenError:
        return forbidden_response(message=get_translation("error.forbidden"))
    except ConflictError:
        return error_response(message=get_translation("error.forbidden"), status_code=429)
    except ValidationError as e:
        return _refusal_response(e)
    except PydanticValidationError as e:
        return validation_error_response(e.errors())
    except Exception as e:
        _rollback_session()
        current_app.logger.error(f"Create emergency order error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/quick-reorder", methods=["GET"])
@jwt_required()
def get_quick_reorder_suggestions():
    """Get quick reorder suggestions based on order history"""
    try:
        current_user_id = get_jwt_identity()
        limit = min(int(request.args.get("limit", 5)), 10)
        period_days = int(request.args.get("period_days", 90))

        # Use CartService to get quick reorder suggestions
        cart_service = get_cart_service()
        suggestions = cart_service.get_quick_reorder_suggestions(
            user_id=current_user_id, limit=limit, period_days=period_days
        )

        return success_response(
            data={"quick_reorder_suggestions": suggestions}, message=get_translation("success.saved")
        )

    except Exception as e:
        current_app.logger.error(f"Get quick reorder suggestions error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/reorder-info", methods=["GET"])
@jwt_required()
@handle_api_exception
@swag_from(
    {
        "tags": ["Orders"],
        "description": "The customer's reorder candidate and open order",
        "security": [{"Bearer": []}],
        "responses": {
            "200": {"description": "data: {candidate, open_order}"},
            "401": {"description": "Missing or invalid token"},
        },
    }
)
def get_reorder_info():
    user_id = int(get_jwt_identity())
    order_service = get_order_service()
    return success_response(
        data=serialize_reorder_info(order_service.reorder_candidate(user_id), order_service.open_order(user_id))
    )


@orders_bp.route("/statistics", methods=["GET"])
@jwt_required()
def get_order_statistics():
    """Get user's order statistics"""
    try:
        current_user_id = get_jwt_identity()
        period = request.args.get("period", "year")  # month, quarter, year, all
        result = get_order_service().get_user_order_statistics(current_user_id, period=period)
        return success_response(data=result, message=get_translation("success.saved"))

    except ValidationError as e:
        return error_response(message=e.message, status_code=400)
    except Exception as e:
        current_app.logger.error(f"Get order statistics error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/<int:order_id>/feedback", methods=["POST"])
@jwt_required()
def submit_order_feedback(order_id):
    """Submit feedback for a completed order"""
    try:
        current_user_id = get_jwt_identity()

        # Validate request with Pydantic
        try:
            feedback_data = OrderFeedbackRequest(**request.get_json())
        except PydanticValidationError as e:
            return validation_error_response(e.errors())

        get_order_service().submit_order_feedback_for_user(
            order_id=order_id,
            user_id=current_user_id,
            rating=feedback_data.rating,
            comment=feedback_data.comment,
        )

        # Track feedback for analytics
        get_analytics_service().track_order_feedback(order_id, feedback_data.rating, feedback_data.comment)

        return success_response(message=get_translation("success.saved"))

    except PydanticValidationError as e:
        return validation_error_response(e.errors())
    except NotFoundError:
        return not_found_response(message=get_translation("api.orders.not_found"))
    except (ValidationError, ConflictError) as e:
        return error_response(message=e.message, status_code=400)
    except Exception as e:
        _rollback_session()
        current_app.logger.error(f"Submit order feedback error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


def _judge_checkout_schedule(raw_date, raw_window_start, raw_window_end):
    """The day and window a customer's checkout asks for, parsed and judged by the one schedule rule
    (`delivery_window.parse_schedule` and `schedule_error_codes`, as the admin create path judges them), for both the
    checkout's quote and its order, so the quote never accepts a schedule the order then refuses.

    Returns `(date, start, end)`. Raises `ValidationError` with `error_code` `SCHEDULE_<code>` for the first thing the
    rule finds wrong (`SCHEDULE_MALFORMED` for a value that does not parse) and the English sentences in
    `validation_errors`; the page words the code."""
    from business_app.utils.delivery_window import (
        describe_schedule_errors,
        local_now,
        parse_schedule,
        schedule_error_codes,
    )

    try:
        delivery_date, window_start, window_end = parse_schedule(raw_date, raw_window_start, raw_window_end)
    except ValueError as exc:
        raise ValidationError(str(exc), validation_errors=[str(exc)], error_code="SCHEDULE_MALFORMED") from exc
    codes = schedule_error_codes(delivery_date, window_start, window_end, now_local=local_now())
    if codes:
        sentences = describe_schedule_errors(codes)
        raise ValidationError(sentences[0], validation_errors=sentences, error_code=f"SCHEDULE_{codes[0]}")
    return delivery_date, window_start, window_end


@orders_bp.route("/", methods=["POST"])
@jwt_required()
def create_order():
    """Create a new order"""
    try:
        current_user_id = get_jwt_identity()
        # A customer's own order needs a verified phone: the rule the checkout's phone step and the reminders publish
        # (`OrderService.self_service_phone_missing`), refused in the customer's language.
        OrderService.ensure_self_service_phone(current_user_id)

        # A body that is not a JSON object is the client's mistake, not a server fault
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return error_response(message=get_translation("api.orders.error.invalid_request_data"), status_code=400)

        # Validate request with Pydantic
        try:
            order_request = CreateOrderRequest(**payload)
        except PydanticValidationError as e:
            return validation_error_response(e.errors())

        _, address = get_order_service().get_user_and_address_for_order(
            current_user_id,
            order_request.delivery_address_id,
        )
        if not address:
            return error_response(message=get_translation("api.addresses.not_found"), status_code=400)

        # The web checkout posts a date and an open-ended window here, judged as its quote judges them
        # (`_judge_checkout_schedule`): a refusal keeps its sentences in `errors` and adds `data.error_code`.
        try:
            delivery_date, window_start, window_end = _judge_checkout_schedule(
                order_request.delivery_date,
                order_request.delivery_window_start,
                order_request.delivery_window_end,
            )
        except ValidationError as refusal:
            return validation_error_response(refusal.validation_errors, error_code=refusal.error_code)

        # Create order using service
        order_data = {
            "items": order_request.items,
            "delivery_address": {
                "delivery_address_id": order_request.delivery_address_id,
                "street": address.street_address,
                "longitude": address.longitude,
                "latitude": address.latitude,
            },
            "user_id": current_user_id,
            "delivery_date": delivery_date,
            "delivery_window_start": window_start,
            "delivery_window_end": window_end,
            "delivery_notes": order_request.delivery_notes,
            "is_urgent": order_request.is_urgent,
            "payment_method": order_request.payment_method,
            "loyalty_points_used": order_request.loyalty_points_used,
            "promo_code": order_request.promo_code,
            "reward_id": order_request.reward_id,
            "expected_total": order_request.expected_total,
            "order_source": order_request.source,
        }

        order = get_order_service().create_order(current_user_id, order_data)
        current_app.logger.info(f"CREATE ORDER API: Order created successfully: order={order}")

        # Cart clearing is deferred until after Asl belgisi (Tax Committee)
        # pre-utilisation succeeds for card/click orders — otherwise a 503 from
        # the Tax Committee would leave the user with a cancelled order AND an
        # empty cart, with no way to retry. See clear_cart call below the
        # pre-utilisation block.

        # No delivery row here: a freshly created order is PENDING (unpaid for
        # card/click), and neither the driver broadcast nor the pool-insertion
        # evaluator look at the order's own status — only the delivery's.
        # Delivery creation happens at the CONFIRMED transition, via
        # OrderService._handle_status_change_actions, which already routes
        # through OrderScheduleService.ensure_delivery_if_due. Do not re-add
        # a create-delivery call here.

        current_app.logger.info(
            "CREATE ORDER API: order_number=%s, type=%s, total_amount=%s, type=%s",
            order.order_number,
            type(order.order_number),
            order.total_amount,
            type(order.total_amount),
        )

        current_app.logger.info("CREATE ORDER API: send_notification finished")

        response_data = {"order": serialize_order(order, include_items=True, include_payment=True)}

        payment_method_value = (
            order.payment_method.value if hasattr(order.payment_method, "value") else order.payment_method
        )

        # Pre-utilise marking codes for card/click payments so the Tax Committee
        # utilisation request happens before the user sees (and uses) the payment link.
        # When the proactive pool covers the order, fast_path=True and we skip the wait.
        pre_utilization_at = None
        pre_utilization_fast_path = False
        if payment_method_value in {"click", "card"} and getattr(order, "payment", None):
            from business_app.services.payment_fiscalization_service import PaymentFiscalizationService

            try:
                pre_utilization_result = PaymentFiscalizationService().pre_utilise_marking_codes_for_payment(
                    order.payment
                )
                pre_utilization_at = pre_utilization_result.get("utilised_at")
                pre_utilization_fast_path = bool(pre_utilization_result.get("fast_path"))
            except TaxCommitteeUnavailableError as e:
                current_app.logger.error(f"CREATE ORDER API: Tax Committee unavailable for order {order.id}: {e}")
                # Cancel the order so inventory and marking codes are released cleanly.
                # Cart is intentionally NOT cleared here — the user can either retry
                # the card payment (uses cart again) or rescue with cash via
                # /api/v1/orders/<id>/retry-with-cash (uses this cancelled order_id).
                _cancel_unpayable_order(order.id, "tax_committee_unavailable")
                # Whether the cash rescue is open to this customer (the rescue applies the cash-debt limit).
                restrictions = _customer_payment_restrictions(current_user_id, order)
                # One published answer: a customer the limit keeps off cash is not told to "choose cash".
                message_key = (
                    "api.orders.tax_committee_unavailable_retry_only"
                    if restrictions.get("cod_restricted")
                    else "api.orders.tax_committee_unavailable"
                )
                return error_response(
                    message=get_translation(message_key),
                    status_code=503,
                    data={
                        "error_code": "ASL_BELGISI_UNAVAILABLE",
                        "cancelled_order_id": order.id,
                        "payment_restrictions": restrictions,
                    },
                )
            except ValidationError:
                # Too few marking codes left (another buyer drew the last ones after this order passed the stock
                # gate, O2): the order is already committed, so it is cancelled exactly as the Tax Committee branch
                # cancels it, after the refused draw is rolled back; the refusal then bubbles up to the outer
                # `except ValidationError` (400).
                _rollback_session()
                _cancel_unpayable_order(order.id, "marking_codes_unavailable")
                raise

        # All payment-path-specific failures (Asl belgisi) have passed.
        # Safe to clear the cart now. Cash orders skip the pre-utilisation
        # block entirely, so they reach this point directly.
        try:
            get_cart_service().clear_cart(current_user_id)
            current_app.logger.info(f"CREATE ORDER API: Cart cleared for user {current_user_id}")
        except Exception as e:
            current_app.logger.error(f"CREATE ORDER API: Failed to clear cart: {e}")

        if payment_method_value in {"click", "card", "payme"} and getattr(order, "payment", None):
            payment_link = get_payment_service().create_payment_link(order.payment.id)
            response_data["payment_link"] = payment_link
            response_data["payment_url"] = (
                payment_link.get("payment_url") if isinstance(payment_link, dict) else payment_link
            )

        if pre_utilization_at is not None:
            if pre_utilization_fast_path:
                # Pool covered the order — no wait, the bot delivers the link instantly.
                payment_ready_at = pre_utilization_at
            else:
                wait_seconds = int(current_app.config.get("PRE_PAYMENT_UTILISATION_WAIT_SECONDS", 45) or 45)
                payment_ready_at = pre_utilization_at + timedelta(seconds=wait_seconds)
            # The wait as the backend counts it, the one field the clients read: they keep it and never work it
            # out from an instant, so neither instant is published.
            if payment_ready_at.tzinfo is None:
                payment_ready_at = payment_ready_at.replace(tzinfo=UTC)
            response_data["payment_ready_in_seconds"] = max(
                0, math.ceil((payment_ready_at - datetime.now(UTC)).total_seconds())
            )

        if (order.payment_method.value if hasattr(order.payment_method, "value") else order.payment_method) == "cash":
            response_data["payment_restrictions"] = _customer_payment_restrictions(current_user_id, order)

        return created_response(data=response_data, message=get_translation("api.orders.created"))

    except NotFoundError:
        return not_found_response(message=get_translation("error.not_found"))
    except StateChangedError as e:
        # The total the screen showed has moved: the 409 carries the quote it must show now. The helper rolls back.
        return price_changed_response(
            e,
            lambda: get_cart_service().calculate_cart_estimate(
                user_id=current_user_id,
                items=order_request.items,
                delivery_address_id=order_request.delivery_address_id,
                delivery_date=order_request.delivery_date,
                payment_method=order_request.payment_method,
                reward_id=order_request.reward_id,
            ),
            envelope="customer",
        )
    except ValidationError as e:
        # The envelope this route's schedule refusal and ASL_BELGISI_UNAVAILABLE already use.
        return _refusal_response(e)
    except PydanticValidationError as e:
        _rollback_session()
        return validation_error_response(e.errors())
    except ValueError as e:
        _rollback_session()
        current_app.logger.warning(f"Create order validation error: {e}")
        return error_response(message=get_translation("api.orders.error.invalid_request_data"), status_code=400)
    except Exception as e:
        _rollback_session()
        current_app.logger.error(f"Create order error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/<int:order_id>/retry-payment", methods=["POST"])
@jwt_required()
def retry_order_payment(order_id):
    """The customer's Pay: a Click link for one of their unpaid orders (spec 2026-10-27 §4.2).

    The one route the bot and the website open a payment on an existing order with. The body is what the screen
    showed: `{"channel": "bot"|"web", "expected_amount": "30000.00"}`. `PaymentService.pay_order_as_customer`
    enforces the one Pay rule, then that amount. It answers 200 with the link, 409 `PAY_REFUSED` with the
    published refusal and its sentence, 409 `STATE_CHANGED` when the amount moved, 404 for someone else's order,
    and 400 for a malformed body or a payment that cannot be opened (its sentence in `message`, its `error_code`
    in `data`)."""
    try:
        body = RetryPaymentRequest.model_validate(request.get_json(silent=True) or {})
    except PydanticValidationError as e:
        return validation_error_response(e.errors())

    try:
        result = get_payment_service().pay_order_as_customer(
            order_id, int(get_jwt_identity()), channel=body.channel, expected_amount=body.expected_amount
        )
    except NotFoundError:
        _rollback_session()
        return not_found_response(message=get_translation("api.orders.not_found"))
    except PayRefusedError as e:
        _rollback_session()
        return error_response(
            message=pay_refusal_message(e.refusal),
            status_code=409,
            data={"reason_code": e.error_code, "refusal": e.refusal},
        )
    except StateChangedError:
        _rollback_session()
        return state_changed_response()
    except ValidationError as e:
        # The bot and the website both show `message` (MARKING_CODES_POOL_SHORT's sentence, say).
        return _refusal_response(e)
    except Exception as e:
        _rollback_session()
        current_app.logger.error(f"Retry order payment error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))

    return success_response(
        data={
            "payment": serialize_order_payment(result["payment"]),
            "payment_link": result["payment_link"],
            "payment_url": result["payment_url"],
        },
        message=get_translation("api.payments.initiated"),
    )


@orders_bp.route("/<int:order_id>/cancel", methods=["POST"])
@jwt_required()
def cancel_order(order_id):
    """The customer's removal of their order: skip, cancel or decline (spec 2026-10-27 §5.2).

    The one route the bot and the website remove an order with. The body is what the screen showed:
    `{"expected_via": "skip"|"cancel"|"decline"}`, plus for a skip an optional `reason_code` (and `reason_text`
    for "other"). `OrderService.remove_order_as_customer` checks the rule first, then that `via`. It answers 200
    with the order, the `via` taken and its sentence; 400 ORDER_NOT_CUSTOMER_CANCELLABLE with the refusal's
    `reason_code`; 409 STATE_CHANGED when the screen's `via` is stale or missing; 404 for someone else's order;
    and 400 for a malformed body."""
    try:
        body = CustomerCancelOrderRequest.model_validate(request.get_json(silent=True) or {})
    except PydanticValidationError:
        return error_response(message=get_translation("api.orders.error.invalid_request_data"), status_code=400)

    try:
        current_user_id = get_jwt_identity()
        removal = get_order_service().remove_order_as_customer(
            order_id,
            int(current_user_id),
            expected_via=body.expected_via,
            reason_code=body.reason_code,
            reason_text=body.reason_text,
        )

        if removal.notification is not None:
            kind, template_data = removal.notification
            get_notification_service().send_notification(current_user_id, kind, template_data=template_data)

        return success_response(
            data={"order": serialize_order(removal.order), "via": removal.via}, message=removal.message
        )

    except NotFoundError:
        return not_found_response(message=get_translation("api.orders.not_found"))
    except StateChangedError:
        _rollback_session()
        return state_changed_response()
    except ValidationError as e:
        _rollback_session()
        if e.error_code != "ORDER_NOT_CUSTOMER_CANCELLABLE":
            # Nothing else in the customer cancel raises one; keep today's 500 for it.
            current_app.logger.error(f"Cancel order error: {e}")
            return internal_error_response(message=get_translation("error.server_error"))
        # `error_response`, not `validation_error_response`, which would replace
        # `message`. The web shows `message`; the bot shows its own words for the same
        # `refusal_copy` (`telegram.orders.<id>`), so the backend never has to know which
        # client is calling, and both say what the button the customer pressed did.
        reason_code = e.details["reason_code"]
        refusal_copy = cancel_refusal_copy(reason_code, via=body.expected_via)
        return error_response(
            message=cancel_refusal_message(refusal_copy, bot_url=current_app.config["COMPANY_TELEGRAM_BOT_URL"]),
            status_code=400,
            data={"error_code": e.error_code, "reason_code": reason_code, "refusal_copy": refusal_copy},
        )
    except ConflictError:
        return error_response(message=get_translation("api.orders.cannot_cancel"), status_code=400)
    except Exception as e:
        _rollback_session()
        current_app.logger.error(f"Cancel order error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/<int:order_id>/agent-confirmation", methods=["POST"])
@handle_api_exception
@jwt_required()
def agent_order_confirmation(order_id):
    """The store's answer to an order its sales agent placed on its behalf (D5).

    Confirm arms the delivery exactly like any other confirmation; decline cancels
    the order and tells the agent why. Ownership, the pending-request check and the
    agent push all live in `AgentOrderConfirmationService.respond` — this handler
    parses the body and nothing else. `handle_api_exception` turns the service's
    NotFoundError into 404, ConflictError into 409 and ValidationError into 400,
    each carrying its `error_code`.
    """
    try:
        payload = AgentConfirmationPayload(**(request.get_json(silent=True) or {}))
    except PydanticValidationError as e:
        return validation_error_response(e.errors())

    result = AgentOrderConfirmationService.respond(
        order_id,
        int(get_jwt_identity()),
        payload.action,
        payload.reason,
        channel=AGENT_CONFIRMATION_CHANNELS[payload.channel],
    )
    return success_response(data=result)


@orders_bp.route("/cart/estimate", methods=["POST"])
@handle_api_exception
@jwt_required()
def estimate_cart():
    """Estimate cart total with discounts and delivery fee.

    A service refusal (`ValidationError`) is answered by `handle_api_exception`, the envelope the
    twin route `POST /api/v1/cart/estimate` already speaks: top-level `error_code` and `details`.
    The bot's confirm screen branches on `ORDER_MIN_AMOUNT` and reads the shortfall off `details`.
    """
    try:
        current_user_id = get_jwt_identity()

        # Validate request with Pydantic
        try:
            cart_request = CartEstimateRequest(**request.get_json())
        except PydanticValidationError as e:
            return validation_error_response(e.errors())

        # The checkout's day and window, judged as its order will judge them (preview = apply). A refusal reaches
        # `handle_api_exception`: top-level `error_code` `SCHEDULE_<code>`. The bot sends neither, so nothing is judged.
        _judge_checkout_schedule(
            cart_request.delivery_date, cart_request.delivery_window_start, cart_request.delivery_window_end
        )

        # Use CartService to calculate cart estimate
        cart_service = get_cart_service()
        estimate = cart_service.calculate_cart_estimate(
            user_id=current_user_id,
            # `cart_request.items` is `List[Dict[str, Any]]` per
            # `CartEstimateRequest` — plain dicts, not Pydantic models. The
            # previous `item.dict() for item in ...` raised `AttributeError`
            # ('dict' object has no attribute 'dict') on every call; this route
            # was unreachable by any client, so nothing surfaced it until this
            # task's tests exercised it over HTTP.
            items=cart_request.items,
            delivery_address_id=cart_request.delivery_address_id,
            delivery_date=cart_request.delivery_date,
            loyalty_points_used=cart_request.loyalty_points_used,
            # promo_code deliberately not threaded (F3, 2026-08-27): removed
            # from CartEstimateRequest -- see the field's comment there.
            payment_method=cart_request.payment_method,
            reward_id=cart_request.reward_id,
            add_on=cart_request.add_on,
        )

        return success_response(data=estimate, message=get_translation("success.saved"))

    except PydanticValidationError as e:
        return validation_error_response(e.errors())
    except NotFoundError:
        return not_found_response(message=get_translation("error.not_found"))
    except ValidationError:
        raise
    except ValueError as e:
        current_app.logger.warning(f"Estimate cart validation error: {e}")
        return error_response(message=get_translation("api.orders.error.invalid_request_data"), status_code=400)
    except Exception as e:
        current_app.logger.error(f"Estimate cart error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/delivery-slots", methods=["GET"])
@jwt_required()
def get_delivery_slots():
    """Get available delivery time slots"""
    try:
        delivery_date = request.args.get("delivery_date")

        if not delivery_date:
            return error_response(message=get_translation("error.validation.required_field"), status_code=400)

        try:
            target_date = datetime.fromisoformat(delivery_date).date()
        except ValueError:
            return error_response(message=get_translation("error.validation.invalid_date"), status_code=400)

        # Get available time slots
        slots = get_delivery_service().get_available_time_slots(target_date)

        return success_response(
            data={
                "delivery_date": delivery_date,
                "available_slots": [serialize_delivery_slot(slot, target_date) for slot in slots],
            },
            message=get_translation("success.saved"),
        )

    except Exception as e:
        current_app.logger.error(f"Get delivery slots error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/promo-code/validate", methods=["POST"])
@jwt_required()
@validate_json(["promo_code"])
def validate_promo_code():
    """Validate promotional code"""
    try:
        current_user_id = get_jwt_identity()
        data = request.get_json()

        promo_code = data.get("promo_code").upper()
        cart_total = data.get("cart_total", 0)

        # Use CartService to validate promo code
        cart_service = get_cart_service()
        validation_result = cart_service.validate_promo_code(
            promo_code=promo_code, user_id=current_user_id, cart_total=cart_total
        )

        if not validation_result["valid"]:
            return error_response(message=validation_result["message"], status_code=400)

        return success_response(data=validation_result, message=get_translation("success.saved"))

    except ValidationError as e:
        return validation_error_response(errors=str(e))
    except Exception as e:
        current_app.logger.error(f"Validate promo code error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/<int:order_id>/retry-with-cash", methods=["POST"])
@jwt_required()
def retry_order_with_cash(order_id):
    """Switch a PSP-cancelled order to cash payment.

    Used when the Tax Committee (Asl belgisi) was unavailable during the
    initial card/click order creation, cancelling the order. The bot's and
    the checkout page's rescue UI call this endpoint so the customer can
    complete the same order via cash. The new order is an ordinary cash
    order: the COD active-debt limit APPLIES, and a customer over it is
    refused with 400 and the limit's message. The 503 that offered this
    rescue carries `payment_restrictions` so a client can leave the cash
    button out for such a customer.

    Implementation: clones the cancelled order's items into a fresh PENDING
    cash order via the canonical create_order pipeline, then mirrors the
    main create_order endpoint's downstream side-effects (cart clear) so the
    new order behaves identically to any other cash order from this point on.
    No delivery row is created here, for the same reason it isn't at the main
    create_order endpoint: the rescued order is PENDING, and delivery
    creation happens at the CONFIRMED transition via
    OrderService._handle_status_change_actions, which already routes through
    OrderScheduleService.ensure_delivery_if_due. Do not re-add a
    create-delivery call here.
    """
    try:
        current_user_id = get_jwt_identity()
        order = get_order_service().rescue_order_after_psp_failure(order_id, current_user_id)

        # Clear cart — cart was preserved by the original 503 path so the user
        # could retry. With a successful rescue, drop it so they don't see
        # stale items next time they open Products.
        try:
            get_cart_service().clear_cart(current_user_id)
        except Exception as e:
            current_app.logger.error(f"retry_order_with_cash: failed to clear cart: {e}")

        response_data = {"order": serialize_order(order, include_items=True, include_payment=True)}
        response_data["payment_restrictions"] = _customer_payment_restrictions(current_user_id, order)
        return created_response(data=response_data, message=get_translation("api.orders.created"))
    except NotFoundError:
        return not_found_response(message=get_translation("api.orders.not_found"))
    except ConflictError as e:
        _rollback_session()
        return error_response(message=e.message, status_code=409)
    except ValidationError as e:
        _rollback_session()
        return error_response(message=e.message, status_code=400)
    except Exception as e:
        _rollback_session()
        current_app.logger.exception(f"retry_order_with_cash failed for order {order_id}: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/repeat/<int:order_id>", methods=["POST"])
@jwt_required()
@handle_api_exception
def repeat_order(order_id):
    """Repeat a previous order. A 409 (the reorder rule's `reorder_refusal`, or any other conflict) is answered by
    `@handle_api_exception`, rolled back, in the body POST /cart/fill-from-order/<id> gives the same refusal."""
    try:
        current_user_id = get_jwt_identity()
        new_order = get_order_service().repeat_order_for_user(order_id, current_user_id)

        return created_response(
            data={"order": serialize_order(new_order, include_items=True)},
            message=get_translation("api.orders.created"),
        )

    except NotFoundError:
        return not_found_response(message=get_translation("api.orders.not_found"))
    except ConflictError:
        raise
    except ValidationError as e:
        current_app.logger.warning(f"Repeat order validation error: {e.message}")
        return _refusal_response(e)
    except ValueError as e:
        current_app.logger.warning(f"Repeat order validation error: {e}")
        return error_response(message=get_translation("api.orders.error.invalid_request_data"), status_code=400)
    except Exception as e:
        _rollback_session()
        current_app.logger.error(f"Repeat order error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/<int:order_id>/track", methods=["GET"])
@jwt_required()
def track_order(order_id):
    """Track order status and delivery"""
    try:
        current_user_id = get_jwt_identity()
        tracking = get_order_service().get_order_tracking_for_user(order_id, current_user_id)
        order = tracking["order"]
        delivery_info = serialize_order_delivery(tracking["delivery"]) if tracking["delivery"] else None
        from business_app.services.cash_collection_service import CashCollectionService

        cash_collection_service = CashCollectionService()

        return success_response(
            data={
                "order": {
                    "id": order.id,
                    "order_number": order.order_number,
                    "status": order.status.value,
                    "display_status": tracking["display_status"],
                    "total_amount": order.total_amount,
                    "created_at": order.created_at.isoformat(),
                    "payment_info": serialize_order_payment(order.payment) if getattr(order, "payment", None) else None,
                },
                "delivery": delivery_info,
                "timeline": tracking["timeline"],
                # The arrival fields, finished by the service (honest-ETA spec 2026-11-03 §4.8): eta_stage, eta_by,
                # eta_by_time, eta_minutes_left and eta_attribution. The clients only format them.
                **tracking["eta"],
                "payment_timeline": cash_collection_service.get_order_payment_timeline(
                    order.id, viewer_user_id=int(current_user_id)
                ),
            },
            message=get_translation("api.orders.retrieved"),
        )

    except NotFoundError:
        return not_found_response(message=get_translation("api.orders.not_found"))
    except Exception as e:
        current_app.logger.error(f"Track order error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/bulk-action", methods=["POST"])
@jwt_required()
@rate_limit(max_requests=5, window_seconds=300, per="user")  # 5 bulk actions per 5 minutes per user
def bulk_order_action():
    """Perform bulk action on multiple orders"""
    try:
        current_user_id = get_jwt_identity()
        data = request.get_json()

        action = data.get("action")
        order_ids = data.get("order_ids")

        if not isinstance(order_ids, list) or len(order_ids) > 100:
            return error_response(message=get_translation("error.forbidden"), status_code=400)

        valid_actions = ["confirm", "cancel", "mark_priority", "assign_delivery"]
        if action not in valid_actions:
            return error_response(message=get_translation("error.forbidden"), status_code=400)

        # Process bulk action
        results = get_order_service().perform_bulk_action(action, order_ids, current_user_id)

        return success_response(data={"results": results}, message=get_translation("success.updated"))

    except ForbiddenError:
        return forbidden_response(message=get_translation("error.forbidden"))
    except ValidationError as e:
        return error_response(message=e.message, status_code=400)
    except Exception as e:
        current_app.logger.error(f"Bulk order action error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/export", methods=["POST"])
@jwt_required()
@rate_limit(max_requests=3, window_seconds=600, per="user")  # 3 exports per 10 minutes per user
def export_orders():
    """Export orders to CSV/Excel"""
    try:
        current_user_id = get_jwt_identity()
        data = request.get_json()

        user = get_order_service().get_user_or_raise(current_user_id)

        # Regular users can only export their own orders
        if not user.is_admin:
            filters = {"user_id": current_user_id}
        else:
            filters = data.get("filters", {})

        format_type = data.get("format", "csv")  # csv, excel
        start_date = data.get("start_date")
        end_date = data.get("end_date")

        if format_type not in ["csv", "excel"]:
            return error_response(message=get_translation("error.forbidden"), status_code=400)

        # Generate export
        export_result = get_order_service().export_orders(
            format_type=format_type, filters=filters, start_date=start_date, end_date=end_date, user_id=current_user_id
        )

        return success_response(
            data={
                "download_url": export_result["download_url"],
                "file_size": export_result["file_size"],
                "expires_at": export_result["expires_at"].isoformat(),
            },
            message=get_translation("success.saved"),
        )

    except NotFoundError:
        return not_found_response(message=get_translation("error.not_found"))
    except ValidationError as e:
        return error_response(message=e.message, status_code=400)
    except Exception as e:
        current_app.logger.error(f"Export orders error: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@orders_bp.route("/statuses", methods=["GET"])
def get_order_statuses():
    """
    Get all available order statuses, the allowed transitions between them,
    and the range of days a delivery may be scheduled for.

    Single source of truth for the admin UI dropdown — sourced from
    `shared.status_transitions` so backend, bots, and UI stay in lockstep.

    `schedule_min_date` / `schedule_max_date` are Tashkent-local ISO dates from
    `delivery_window.schedule_date_bounds`, the same range `validate_schedule`
    checks. The admin date picker must read them fresh, never from a
    long-cached copy of this response, or an overnight tab offers yesterday.

    `reason_required_statuses` are the statuses whose admin PUT must carry a
    reason (F6), so the Orders page asks for one exactly when the route will.

    Response shape:
        {
          "statuses": [{"value": "pending", "label": "Pending"}, ...],
          "transitions": {"pending": ["confirmed", "cancelled"], ...},
          "schedule_min_date": "2026-09-24",
          "schedule_max_date": "2026-10-09",
          "reason_required_statuses": ["cancelled", "returned"]
        }
    """
    statuses = [{"value": status.value, "label": status.value.replace("_", " ").title()} for status in OrderStatus]
    schedule_min_date, schedule_max_date = schedule_date_bounds()
    return success_response(
        data={
            "statuses": statuses,
            "transitions": order_transitions_as_strings(),
            "schedule_min_date": schedule_min_date.isoformat(),
            "schedule_max_date": schedule_max_date.isoformat(),
            "reason_required_statuses": sorted(status.value for status in ADMIN_REASON_REQUIRED_STATUSES),
        },
        message=get_translation("api.orders.statuses_retrieved"),
    )


# ------------------------------------------------------------------
# Customer-facing bottle balance endpoints
# ------------------------------------------------------------------


@orders_bp.route("/bottles/my-balances", methods=["GET"])
@jwt_required()
@handle_api_exception
def get_my_bottle_balances():
    """Bottle overview for the customer: all linked accounts' addresses,
    place unions + member breakdowns for grouped addresses (spec §7)."""
    from business_app.services.bottle_tracking_service import BottleTrackingService

    user_id = get_jwt_identity()
    overview = BottleTrackingService().get_customer_bottle_overview(int(user_id))
    return success_response(data=overview)


@orders_bp.route("/bottles/my-ledger/<int:address_id>", methods=["GET"])
@jwt_required()
@handle_api_exception
def get_my_bottle_ledger(address_id):
    """Place ledger for an address the customer may see (three-arm gate,
    spec §7). 404 replaces the old silent-empty-200 for foreign addresses."""
    from business_app.serializers.bottle_serializers import serialize_customer_place_ledger_entry
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from business_app.services.customer_link_service import CustomerLinkService

    user_id = int(get_jwt_identity())
    if not CustomerLinkService().can_view_address_history(user_id, address_id):
        return not_found_response(message=get_translation("api.orders.not_found"))

    page = request.args.get("page", 1, type=int)
    per_page = min(request.args.get("per_page", 20, type=int), 50)
    result = BottleTrackingService.get_place_ledger(address_id, page=page, per_page=per_page)
    return success_response(
        data={
            "items": [serialize_customer_place_ledger_entry(e, viewer_user_id=user_id) for e in result["items"]],
            "total": result["total"],
            "page": result["page"],
            "per_page": result["per_page"],
        }
    )
