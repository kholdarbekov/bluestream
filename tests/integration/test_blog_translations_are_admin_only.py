"""Only an admin writes a blog article's text, through the translations routes as through the blog's own
(owner, 2026-12-16).

The article page prints its text as HTML, and that text is a row of the translations table, which a manager may edit:
a manager could put a script there that ran with the rights of any signed-in admin who read the article.
"""

import pytest

from business_app.models.translation import Translation

pytestmark = pytest.mark.integration

ROUTE = "/api/v1/admin/translations"
REFUSED = "BLOG_TRANSLATION_ADMIN_ONLY"
KEY = "BlogPost.content.7"


@pytest.fixture
def headers(manager_claim_headers, admin_claim_headers):
    return {"manager": manager_claim_headers, "admin": admin_claim_headers}


@pytest.fixture
def blog_row(db):
    """An article text, filed under another category: the category can be edited, so it must not decide."""
    row = Translation(key=KEY, language="uz", value="<p>Maqola</p>", category="general", is_active=True)
    db.session.add(row)
    db.session.commit()
    return row.id


def stored(db, key=KEY, language="uz"):
    db.session.expire_all()
    row = Translation.query.filter_by(key=key, language=language).first()
    return row.value if row else None


def assert_refused(response):
    assert response.status_code == 403, response.get_json()
    assert response.get_json()["error_code"] == REFUSED


BODIES = {
    "entity": {
        "entity_type": "BlogPost", "entity_id": 7, "field_name": "content", "language": "uz", "content": "<b>x</b>",
    },
    "by_key": {"key": KEY, "language": "uz", "value": "<b>x</b>"},
}


@pytest.mark.parametrize("body", BODIES.values(), ids=BODIES)
def test_creating(client, db, headers, body):
    assert_refused(client.post(ROUTE, json=body, headers=headers["manager"]))
    assert stored(db) is None

    created = client.post(ROUTE, json=body, headers=headers["admin"])
    assert created.status_code == 201, created.get_json()
    assert stored(db) == "<b>x</b>"


def test_changing(client, db, headers, blog_row):
    assert_refused(client.put(f"{ROUTE}/{blog_row}", json={"value": "<b>x</b>"}, headers=headers["manager"]))
    assert stored(db) == "<p>Maqola</p>"

    changed = client.put(f"{ROUTE}/{blog_row}", json={"value": "<b>x</b>"}, headers=headers["admin"])
    assert changed.status_code == 200, changed.get_json()
    assert stored(db) == "<b>x</b>"


def test_deleting(client, db, headers, blog_row):
    assert_refused(client.delete(f"{ROUTE}/{blog_row}", headers=headers["manager"]))
    assert stored(db) == "<p>Maqola</p>"

    deleted = client.delete(f"{ROUTE}/{blog_row}", headers=headers["admin"])
    assert deleted.status_code == 200, deleted.get_json()
    assert stored(db) is None


def test_a_manager_still_edits_every_other_text(client, db, headers):
    product = {"entity_type": "Product", "entity_id": 7, "field_name": "name", "language": "uz", "content": "Suv"}
    created = client.post(ROUTE, json=product, headers=headers["manager"])
    assert created.status_code == 201, created.get_json()
    row = Translation.query.filter_by(key="Product.name.7", language="uz").one().id

    changed = client.put(f"{ROUTE}/{row}", json={"value": "Toza suv"}, headers=headers["manager"])
    assert changed.status_code == 200, changed.get_json()
    assert stored(db, "Product.name.7") == "Toza suv"

    deleted = client.delete(f"{ROUTE}/{row}", headers=headers["manager"])
    assert deleted.status_code == 200, deleted.get_json()
