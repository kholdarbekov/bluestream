"""One count, case or transfer by id, through its own list (ruling for Tasks 40-42: the Slack deep links
`?count=<id>`, `?case=<id>`, `?transfer=<id>`).

Each list route takes an optional `id` and answers its usual page with that one item, or none: the same shape
everywhere (`{items, page, per_page, total}`, the Cases list's `charged_total` too), no detail route. `id` narrows
whatever else the query names. Driven through the routes the Van stock page calls, with an admin role-claim token.
"""

import pytest

from shared.enums import StockCaseKind, StockTransferStatus
from tests.integration._van_stock_helpers import (  # noqa: F401  (`aziz`, `bobur`, `pump`, `van`, `van_stock_clock`)
    CASES,
    COUNTS,
    VAN_STOCK,
    aziz,
    bobur,
    make_van,
    office_count,
    open_case,
    pending_transfer,
    pump,
    put_on_van,
    trip_on_van,
    van,
    van_stock_clock,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

TRANSFERS = VAN_STOCK + "/transfers"
MISSING_ID = 999999


def _page(client, headers, url, **query):
    r = client.get(url, query_string=query, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def _ids(page):
    return [row["id"] for row in page["items"]]


def test_the_count_list_answers_one_count_by_id(
    client, db, van_stock_clock, enqueued, aziz, pump, van, admin_claim_headers
):
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 3)
    on_van = office_count(client, admin_claim_headers, van, [(pump, 3)]).get_json()["data"]
    van_stock_clock.advance(minutes=5)
    warehouse = office_count(client, admin_claim_headers, None, [(pump, 0)]).get_json()["data"]

    hit = _page(client, admin_claim_headers, COUNTS, id=on_van["id"])
    assert hit == {"items": [on_van], "page": 1, "per_page": 20, "total": 1}

    miss = _page(client, admin_claim_headers, COUNTS, id=MISSING_ID)
    assert miss == {"items": [], "page": 1, "per_page": 20, "total": 0}

    # `id` narrows the other filters: the van's count is not a warehouse count; the warehouse's is.
    assert _ids(_page(client, admin_claim_headers, COUNTS, id=on_van["id"], place="warehouse")) == []
    assert _ids(_page(client, admin_claim_headers, COUNTS, id=warehouse["id"], place="warehouse")) == [warehouse["id"]]
    assert _ids(_page(client, admin_claim_headers, COUNTS, id=on_van["id"], vehicle_id=van.id)) == [on_van["id"]]


def test_the_case_list_answers_one_case_by_id(client, db, pump, van, admin_claim_headers):
    short = open_case(db, van, pump, kind=StockCaseKind.VAN_SHORT)
    other = open_case(db, van, pump, kind=StockCaseKind.VAN_OVER, quantity=2)

    hit = _page(client, admin_claim_headers, CASES, id=short.id)
    assert _ids(hit) == [short.id]
    assert {k: hit[k] for k in ("page", "per_page", "total", "charged_total")} == {
        "page": 1,
        "per_page": 20,
        "total": 1,
        "charged_total": None,
    }
    # The row is the list's own row for that case, not a detail shape.
    whole = _page(client, admin_claim_headers, CASES)
    assert hit["items"] == [row for row in whole["items"] if row["id"] == short.id]

    miss = _page(client, admin_claim_headers, CASES, id=MISSING_ID)
    assert miss["items"] == [] and miss["total"] == 0

    assert _ids(_page(client, admin_claim_headers, CASES, id=short.id, kind="van_over")) == []
    assert _ids(_page(client, admin_claim_headers, CASES, id=other.id, kind="van_over")) == [other.id]
    assert _ids(_page(client, admin_claim_headers, CASES, id=short.id, status="open")) == [short.id]


def test_the_transfer_list_answers_one_transfer_by_id(client, db, aziz, bobur, van, admin_claim_headers):
    other_van = make_van(db, name="Labo", plate="01B777AA")
    first = pending_transfer(db, van, aziz, bobur, receiver_van=other_van)
    second = pending_transfer(db, van, aziz, bobur)
    second.status = StockTransferStatus.CANCELLED.value
    db.session.commit()

    hit = _page(client, admin_claim_headers, TRANSFERS, id=first.id)
    assert _ids(hit) == [first.id]
    assert {k: hit[k] for k in ("page", "per_page", "total")} == {"page": 1, "per_page": 20, "total": 1}
    whole = _page(client, admin_claim_headers, TRANSFERS)
    assert hit["items"] == [row for row in whole["items"] if row["id"] == first.id]

    miss = _page(client, admin_claim_headers, TRANSFERS, id=MISSING_ID)
    assert miss == {"items": [], "page": 1, "per_page": 20, "total": 0}

    assert _ids(_page(client, admin_claim_headers, TRANSFERS, id=first.id, status="pending")) == [first.id]
    assert _ids(_page(client, admin_claim_headers, TRANSFERS, id=second.id, status="pending")) == []
    assert _ids(_page(client, admin_claim_headers, TRANSFERS, id=second.id, status="cancelled")) == [second.id]


@pytest.mark.parametrize("url", [COUNTS, CASES, TRANSFERS])
def test_an_id_that_is_not_a_number_is_a_400(client, db, admin_claim_headers, url):
    r = client.get(url, query_string={"id": "abc"}, headers=admin_claim_headers)
    assert r.status_code == 400, r.get_json()
