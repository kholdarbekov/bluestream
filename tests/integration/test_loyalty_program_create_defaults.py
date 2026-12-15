"""The Loyalty programs page's "Create Program" form starts from the backend's column defaults.

`GET /api/v1/admin/loyalty/programs` publishes `meta.new_program_defaults`, read off the `LoyaltyProgram` columns
(`LoyaltyProgram.new_program_defaults`); the page fills the form from it (admin_ui LoyaltyPrograms.js) and
`POST /api/v1/admin/loyalty/programs` fills a field the request leaves out from the same columns. The form used to
carry its own copy (250 / 100 / 50 / 25 / 365 / 100 and the surprise 5 % / "50,100,200" / 7 days / cap 5); those
values are pinned here so the move changes nothing.
"""

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.loyalty import LoyaltyProgram

pytestmark = pytest.mark.integration

PROGRAMS = "/api/v1/admin/loyalty/programs"

# What the form started from before this change, field for field.
BEFORE = {
    "is_active": True,
    "is_default": False,
    "uzs_per_point": 250,
    "signup_bonus": 100,
    "referral_bonus": 50,
    "birthday_bonus": 25,
    "points_expiry_days": 365,
    "min_redemption_points": 100,
    "surprise_enabled": True,
    "surprise_chance_percent": 5,
    "surprise_amounts": "50,100,200",
    "surprise_cooldown_days": 7,
    "surprise_daily_cap": 5,
}


def _headers(app, user):
    with app.app_context():
        token = create_access_token(identity=str(user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _published_defaults(client, headers):
    response = client.get(PROGRAMS, query_string={"page": 1, "per_page": 20}, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["meta"]["new_program_defaults"]


def _stored(program_id):
    program = LoyaltyProgram.query.get(program_id)
    return {field: getattr(program, field) for field in BEFORE}


def test_the_list_publishes_the_column_defaults_the_form_used_to_copy(app, db, client, admin_user):
    assert _published_defaults(client, _headers(app, admin_user)) == BEFORE == LoyaltyProgram.new_program_defaults()


def test_a_program_created_from_the_form_as_it_opens_stores_the_published_defaults(app, db, client, admin_user):
    """The body LoyaltyPrograms.js posts when the admin types a name and saves: the form's values (the published
    defaults) plus the name and its `en` translation."""
    headers = _headers(app, admin_user)
    defaults = _published_defaults(client, headers)

    response = client.post(
        PROGRAMS,
        json={**defaults, "name": "Aqua Club", "translations": {"name": {"en": "Aqua Club"}}},
        headers=headers,
    )

    assert response.status_code == 201, response.get_data(as_text=True)
    assert _stored(response.get_json()["data"]["program"]["id"]) == BEFORE


def test_a_field_the_request_leaves_out_takes_the_same_default(app, db, client, admin_user):
    headers = _headers(app, admin_user)

    response = client.post(PROGRAMS, json={"name": "Bare", "signup_bonus": 150}, headers=headers)

    assert response.status_code == 201, response.get_data(as_text=True)
    assert _stored(response.get_json()["data"]["program"]["id"]) == {**BEFORE, "signup_bonus": 150}
