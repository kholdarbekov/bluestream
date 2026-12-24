"""The one call to Brevo's transactional email API."""

import re
from typing import Any, Dict, Optional

import requests
from celery.utils.log import get_task_logger
from urllib3.exceptions import NewConnectionError

from shared.settings import get_setting

# What this logger reports goes to Sentry without variables (utils/sentry.py): every caller's hold the email.
logger = get_task_logger(__name__)

BREVO_SEND_URL = "https://api.brevo.com/v3/smtp/email"


def send_brevo_email(payload: Dict[str, Any], *, api_key: str) -> Dict[str, Any]:
    """Send one email. Never raises: `success` says what happened, and a failure's `status_code`
    is Brevo's HTTP status, or None when Brevo gave no answer. Then `never_connected` tells whether the email
    certainly stayed here; without it, it may have been sent."""
    headers = {"accept": "application/json", "api-key": api_key, "content-type": "application/json"}

    try:
        response = requests.post(
            BREVO_SEND_URL, headers=headers, json=payload, timeout=get_setting("EMAIL_API_TIMEOUT_SECONDS")
        )
        response.raise_for_status()
        return {"success": True, "message_id": _message_id(response), "status_code": response.status_code}
    except requests.exceptions.HTTPError as e:
        error_detail = ""
        try:
            # `is not None`: a requests Response is falsy for a 4xx/5xx, the very statuses here.
            error_detail = e.response.json() if e.response is not None else str(e)
        except:  # noqa: E722
            error_detail = str(e)
        # Never Brevo's own words, which can name the person written to.
        logger.error("Brevo API error: HTTP %s, %s", getattr(e.response, "status_code", None), _reason(error_detail))
        # Brevo's HTTP status lets a caller tell a provider outage (429/5xx) from a refusal
        # (4xx); the reorder reminder records it as `email_<status>` (spec 2026-10-09 §12).
        # `getattr`, never `if e.response`: a requests Response is falsy for an error status.
        return {
            "success": False,
            "error": f"Email API error: {error_detail}",
            "status_code": getattr(e.response, "status_code", None),
        }
    except Exception as e:
        logger.exception("Email sending failed")
        return {"success": False, "error": str(e), "status_code": None, "never_connected": _never_connected(e)}


def _never_connected(error: Exception) -> bool:
    if isinstance(error, requests.exceptions.ConnectTimeout):
        return True
    # requests puts urllib3's MaxRetryError inside its own, and that one names the reason.
    cause = error.args[0] if error.args else None
    return isinstance(getattr(cause, "reason", None), NewConnectionError)


def _message_id(response: requests.Response) -> Optional[str]:
    """None when it cannot be read: the email was accepted all the same, and a failure would invite a second send."""
    try:
        return response.json().get("messageId")
    except Exception:  # noqa: BLE001
        return None


def _reason(error_detail: Any) -> str:
    """Brevo's error code, a word such as `invalid_parameter`."""
    code = error_detail.get("code") if isinstance(error_detail, dict) else None
    return code if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_]{1,64}", code) else "no code"
