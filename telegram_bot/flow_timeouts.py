"""Owner-decided idle windows for the customer bot's conversations.

A leaf module (stdlib only) so ``bot.py`` and the tests share one definition.
Each value is how long a customer may sit idle in the flow before it ends.
"""

# Registration's backstop: idle sign-up is reminded and closed by its reminder ladder (`registration_reminders.py`);
# this only ends a flow the ladder never closed. As long as a customer's persisted `user_data` lives
# (`flow_persistence.USER_DATA_TTL_SECONDS`), so a flow is never left open without the data its steps read.
REGISTRATION_BACKSTOP_S = 7 * 24 * 3600
# The "continue on the web" card's own life inside registration (`FlowConversationHandler.state_timeouts`).
WEB_LINK_CARD_TIMEOUT_S = 10 * 60
PHONE_VERIFICATION_TIMEOUT_S = 15 * 60
SUBSCRIPTION_CREATION_TIMEOUT_S = 60 * 60
ITEM_MANAGEMENT_TIMEOUT_S = 30 * 60
UPDATE_ITEM_TIMEOUT_S = 30 * 60
