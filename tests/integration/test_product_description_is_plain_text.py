"""A product description is shown as plain text on the public product page (owner, 2026-12-16).

It was printed as raw HTML. A manager may edit it, and the shop shares its sign-in cookies with the admin panel, so a
script saved in a description ran with the rights of any signed-in admin who opened the page.
"""

import pytest

from tests.integration.public_page_builders import offer_skus, page  # noqa: F401  (a fixture)

pytestmark = pytest.mark.integration

SCRIPTED = "Toza suv <img src=x onerror=\"alert(1)\"><script>alert(2)</script> <b>19 L</b>\nYetkazib beramiz & \"tez\""


def save_description(client, headers, product_id, description):
    """The admin panel's product save."""
    response = client.put(f"/api/v1/admin/products/{product_id}", json={"description": description}, headers=headers)
    assert response.status_code == 200, response.get_json()


@pytest.mark.parametrize("lang", ["uz", "ru", "en"])
def test_markup_a_manager_saves_is_shown_as_text(
    app, client, db, manager_claim_headers, offer_skus, lang  # noqa: F811
):
    save_description(client, manager_claim_headers, offer_skus.p19.id, SCRIPTED)

    soup = page(app, db, f"/product/{offer_skus.p19.id}", lang)

    shown = soup.select_one(".shop-pd__about .ae-prose")
    assert shown.find_all(True) == [], "the description must bring no element of its own"
    assert shown.get_text() == SCRIPTED
    assert soup.find(onerror=True) is None
    assert not [script for script in soup.find_all("script") if (script.string or "").strip() == "alert(2)"]


def test_line_breaks_are_kept(app, client, db, manager_claim_headers, offer_skus):  # noqa: F811
    """The style sheet keeps the line breaks of a description; the page marks it for that rule."""
    save_description(client, manager_claim_headers, offer_skus.p19.id, "Birinchi qator\nIkkinchi qator")

    shown = page(app, db, f"/product/{offer_skus.p19.id}", "uz").select_one(".shop-pd__about .ae-prose")

    assert shown.get_text() == "Birinchi qator\nIkkinchi qator"
    assert "ae-prose--plain" in shown["class"]
    with app.open_resource("static/css/ae-ui.css", "r") as sheet:
        assert ".ae-prose--plain { white-space: pre-line; }" in sheet.read()
