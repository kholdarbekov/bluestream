"""
Pydantic schemas for bot state validation.

Bot state is stored as JSON in the users.bot_state column.
These schemas provide validation, IDE support, and clear documentation
of the expected state structure.
"""

from typing import Optional, Literal
from pydantic import BaseModel, Field, validator
from datetime import datetime


class BotState(BaseModel):
    """
    Schema for validating bot conversation state.

    The bot stores temporary conversation context in users.bot_state as JSON.
    This schema defines the valid structure and provides type safety.

    States are typically cleared after handler completion, cancel, or error.
    """

    # Input awaiting type - determines which handler processes user input
    awaiting_input: Optional[Literal[
        'profile_edit',           # Editing user profile
        'edit_profile_name',      # Editing profile first/last name
        'edit_profile_birthday',  # Editing profile birthday (DD-MM-YYYY text entry)
        'edit_address_title',     # Editing address name
        'edit_address_instructions',  # Editing delivery instructions
        'search_products',        # Product search query
        'support_message',        # Support message content
        # Answered by something CLIENT-side that outlives any restart: a code
        # the customer reads off an SMS. While this lived only in `user_data`, a
        # deploy in the gap sent their live OTP to the admin Support Inbox.
        # (The pin prompt's durable twin is `awaiting_location_at`, a PRESERVED
        # companion key — it routes a location update, not the next text, so it
        # must not occupy this single slot.)
        # tests/telegram_bot/test_armed_prompts_survive_a_restart.py
        'phone_otp',              # Awaiting the 6-digit phone-verification code
    ]] = None

    # When the code's SMS was sent; the prompt dies after OTP_EXPIRY_SECONDS.
    phone_otp_armed_at: Optional[str] = None

    # Address-related state
    address_id: Optional[int] = Field(None, description="ID of address being edited")

    # Which cart quantity screen a TYPED number answers:
    # {'product_id', 'message_id', 'shown_at'}. A routing hint that coexists
    # with any armed prompt, so it is a `_PRESERVED_KEYS` entry beside
    # `awaiting_input` rather than a value of it. Closed by anything else the
    # customer does, and after 30 minutes (handlers/quantity_screen.py).
    # tests/telegram_bot/test_typed_quantity_journeys.py
    quantity_screen: Optional[dict] = None

    # The bottom keyboard on the customer's screen: {'labels', 'language', 'loyalty'}.
    # Written by menu_keyboard.send_menu_keyboard after Telegram accepts the send.
    menu_keyboard: Optional[dict] = None

    class Config:
        extra = 'allow'  # Allow additional fields for forward compatibility


def validate_bot_state(state_dict: dict) -> Optional[BotState]:
    """
    Validate a bot state dictionary against the schema.

    Returns validated BotState or None if validation fails (with graceful fallback).
    Invalid states are logged but not rejected to prevent user disruption.

    Args:
        state_dict: Dictionary loaded from JSON bot_state

    Returns:
        BotState if valid, None if invalid/empty
    """
    if not state_dict:
        return None

    try:
        return BotState(**state_dict)
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(f"Invalid bot state schema: {e}. State: {state_dict}")
        # Return a minimal valid state to allow recovery
        return BotState()


def clear_bot_state() -> dict:
    """Return empty state dict for clearing bot state."""
    return {}
