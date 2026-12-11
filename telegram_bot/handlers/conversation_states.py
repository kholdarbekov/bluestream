"""PTB conversation-state constants shared across handler modules.

A leaf module with no imports of its own: several handler modules (address
flow, registration, phone verification, account linking) each need a subset
of these ints, and any one of them defining the full set would make the
others import from it, wiring in a dependency the constants have nothing to
do with. Kept here instead, with nothing importing it.
"""
# Conversation states.
# NOTE: these numbers are STORED. Open conversations are kept in Redis across
# a deploy (telegram_bot/flow_persistence.py), so renumbering, reordering or
# inserting a state sends every customer mid-flow to a different step after
# the deploy. Append new states at the end; never reuse a removed number.
(SELECT_LANGUAGE, PHONE, ADDRESS_LOCATION, ADDRESS_TITLE,
 ADDRESS_REGION, ADDRESS_DISTRICT, ADDRESS_STREET, ADDRESS_BUILDING,
 ADDRESS_APARTMENT, ADDRESS_FLOOR,
 ADDRESS_DELIVERY_INSTRUCTIONS, ADDRESS_GEOCODE_CONFIRM,
 PHONE_VERIFY_PHONE, PHONE_VERIFY_NAME,
 LINK_ACCOUNT_CONFIRM, LINK_ACCOUNT_OTP, REGISTER_OTP,
 PHONE_VERIFY_OTP, WEB_LINK_CONFIRM, ADDRESS_DUPLICATE) = range(20)
HELP_CAPTURE = 20
