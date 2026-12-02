"""The staff bot's Bot; the answered-tap record itself lives in
``shared.telegram_answered_callbacks`` (one record for both bots)."""
from shared.telegram_answered_callbacks import AnsweredCallbacksBot


def build_staff_bot(token: str, *, request, get_updates_request) -> AnsweredCallbacksBot:
    """The staff bot's Bot, for production and for the test harness alike."""
    return AnsweredCallbacksBot(token=token, request=request, get_updates_request=get_updates_request)
