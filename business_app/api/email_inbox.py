"""Calls about email from outside services. Anyone can reach these URLs: the shared secret is the only gate."""

import hmac
from urllib.parse import unquote

import redis
from flask import Blueprint, current_app, jsonify, request
from werkzeug.exceptions import HTTPException

from business_app.utils.api_responses import error_response, internal_error_response, unauthorized_response
from business_app.utils.decorators import count_in_window
from business_app.utils.failure_logging import current_failure
from business_app.utils.rate_limiting import exempt_from_default_limit
from business_app.utils.service_factory import get_email_inbox_service
from shared.redis_keyspace import RedisKeyspace

email_inbox_bp = Blueprint("email_inbox", __name__)

# Calls a URL takes in one window. Each URL is counted on its own.
CALL_LIMIT = 300
LIMIT_WINDOW_SECONDS = 60


@email_inbox_bp.route("/brevo-events", methods=["POST"])
@exempt_from_default_limit  # every call comes from Brevo's few addresses
def receive_brevo_events():
    """Brevo's report on an email we sent: one event, or a list of them. A report on an email that is no reply of ours,
    or one that cannot be read, is answered 200: sending it again cures nothing."""
    refusal = _refuse_wrong_secret("BREVO_WEBHOOK_SECRET", _bearer_token())
    if refusal is None:
        refusal = _refuse_past_limit("brevo_events", status_code=429)
    if refusal is not None:
        return refusal
    try:
        _apply_brevo_events()
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        current_app.logger.error("Applying a Brevo event failed: %s", current_failure())
        # Not a 5xx: Brevo drops the event on one, and sends it again only after a 429.
        return _try_again_later("The event could not be applied", status_code=429, seconds=LIMIT_WINDOW_SECONDS)
    return jsonify({"received": True})


@email_inbox_bp.route("/inbound", methods=["POST"])
@exempt_from_default_limit  # every email comes from Cloudflare's addresses; the limit below answers 503, never 429
def receive_email():
    """Store one raw email posted by our Cloudflare Email Worker.

    A 5xx makes the sender's mail server send the email again, so it is only for what another try could cure.
    """
    # The secret first: a stranger must not use up the limit.
    refusal = _refuse_wrong_secret("EMAIL_INBOUND_SECRET", request.headers.get("X-Email-Secret", ""))
    if refusal is None:
        refusal = _refuse_past_limit("email_inbound")
    if refusal is not None:
        return refusal
    try:
        return _record_email()
    except HTTPException:  # 413, which tells the Worker to send the headers only
        raise
    except Exception:  # noqa: BLE001
        current_app.logger.error("Recording an inbound email failed: %s", current_failure())
        return internal_error_response("The email could not be stored")


def _refuse_wrong_secret(setting, sent):
    expected = current_app.config.get(setting)
    if not expected:
        current_app.logger.warning("Email call refused: %s is not set", setting)
        return error_response("This URL is not configured", status_code=503)
    # As bytes: compare_digest raises on a str that is not ASCII.
    if not hmac.compare_digest(sent.encode(), expected.encode()):
        return unauthorized_response("Invalid secret")
    return None


def _bearer_token():
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    return token if scheme.lower() == "bearer" else ""


def _refuse_past_limit(provider, *, status_code=503):
    try:
        count, ttl = count_in_window(
            redis.from_url(current_app.config["REDIS_URL"]),
            RedisKeyspace.webhook_provider_rate(provider),
            LIMIT_WINDOW_SECONDS,
        )
    except redis.RedisError as error:  # taking the call matters more than the limit
        current_app.logger.warning("Redis unavailable for the %s limit: %s", provider, error)
        return None
    if count <= CALL_LIMIT:
        return None
    current_app.logger.warning("The %s limit is reached (%d in %d s)", provider, count, LIMIT_WINDOW_SECONDS)
    seconds = ttl if ttl > 0 else LIMIT_WINDOW_SECONDS
    return _try_again_later("Too many calls, try again later", status_code=status_code, seconds=seconds)


def _try_again_later(message, *, status_code, seconds):
    response, status = error_response(message, status_code=status_code)
    return response, status, {"Retry-After": str(seconds)}


def _record_email():
    message, created = get_email_inbox_service().record_inbound(
        # Not parsed as a form, which would use the body up.
        request.get_data(cache=False, parse_form_data=False),
        envelope_from=unquote(request.headers.get("X-Email-From", "")),
        envelope_to=unquote(request.headers.get("X-Email-To", "")),
        gmail_copy=request.headers.get("X-Email-Forwarded") == "1",
        truncated=request.headers.get("X-Email-Truncated") == "1",
    )
    return jsonify({"message_id": message.id, "created": created})


def _apply_brevo_events():
    body = request.get_json(force=True, silent=True)
    service = get_email_inbox_service()
    for event in body if isinstance(body, list) else [body]:
        if isinstance(event, dict):
            service.apply_delivery_event(event)
