"""A body that is not JSON is the caller's mistake: a 400 VALIDATION_ERROR, never a 500.

`request.get_json()` raises werkzeug's `BadRequest` on a malformed body, and its 415 `UnsupportedMediaType` on a body
whose Content-Type is not JSON. `handle_api_exception` is the one place every decorated route turns an exception into
its answer (`ExceptionMapper.unreadable_body`), so it maps both there, for every route family alike: the driver's trip
(open, close), the transfers (send, count), the join requests and the office's trip and transfer routes (force-close,
resolve). Each is driven with the headers its client sends and a body cut off mid-object; one staff route is also sent
a plain-text body.
"""

import pytest

from tests.integration.trip_unit_builders import driver, staff_headers  # noqa: F401  (fixtures)

pytestmark = pytest.mark.integration

BROKEN = '{"lines": [{"product_id": 1, '

STAFF_ROUTES = [
    "/api/v1/staff/bottles/session/open",
    "/api/v1/staff/bottles/session/close",
    "/api/v1/staff/bottles/transfers",
    "/api/v1/staff/bottles/transfers/1/confirm",
    "/api/v1/staff/bottles/session/join-request",
]
ADMIN_ROUTES = [
    "/api/v1/admin/bottles/sessions/1/force-close",
    "/api/v1/admin/bottles/transfers/1/resolve",
]


def _assert_validation_400(response):
    assert response.status_code == 400, response.get_data(as_text=True)
    answer = response.get_json()
    assert (answer["error"], answer["status_code"], answer["message"]) == (
        "VALIDATION_ERROR",
        400,
        "The request body could not be read. Send it as valid JSON.",
    )


@pytest.mark.parametrize("url", STAFF_ROUTES)
def test_a_malformed_staff_body_is_a_400(client, db, driver, url):
    response = client.post(url, data=BROKEN, headers=staff_headers(driver))

    _assert_validation_400(response)


@pytest.mark.parametrize("url", ADMIN_ROUTES)
def test_a_malformed_admin_bottle_body_is_a_400(client, db, admin_claim_headers, url):
    response = client.post(
        url, data=BROKEN, headers={**admin_claim_headers, "Content-Type": "application/json"}
    )

    _assert_validation_400(response)


def test_a_body_sent_as_plain_text_is_a_400(client, db, driver):
    """A body whose Content-Type is not JSON: `request.get_json()` raises werkzeug's 415 UnsupportedMediaType, which
    reaches `handle_api_exception` like the malformed body above and is answered the same way."""
    response = client.post(
        "/api/v1/staff/bottles/session/close",
        data='{"bottles_returned_to_warehouse": 0}',
        headers={**staff_headers(driver), "Content-Type": "text/plain"},
    )

    _assert_validation_400(response)
