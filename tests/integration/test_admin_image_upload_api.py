"""`POST /admin/upload/image` as the product form sends it (`adminService.uploadImage`), with production's upload rules."""

import io
from urllib.parse import urlsplit

import pytest
from flask_jwt_extended import create_access_token
from PIL import Image

from business_app.models.user import User
from shared.enums import UserRole

pytestmark = pytest.mark.integration


@pytest.fixture
def upload(app, db, monkeypatch, tmp_path):
    monkeypatch.setitem(app.config, "ALLOWED_EXTENSIONS", ("png", "jpg", "jpeg", "pdf"))
    monkeypatch.setitem(app.config, "MAX_CONTENT_LENGTH", 10 * 1024 * 1024)
    monkeypatch.setitem(app.config, "UPLOAD_FOLDER", str(tmp_path))
    admin = User(
        email="photo_admin@example.com", password_hash="x", first_name="A", last_name="B", role=UserRole.ADMIN
    )
    db.session.add(admin)
    db.session.commit()
    token = create_access_token(identity=str(admin.id), additional_claims={"role": "admin"})
    client = app.test_client()

    def send(filename, size=(900, 700), fmt=None, content=None, box=(800, 800)):
        photo = io.BytesIO(content or b"")
        if content is None:
            Image.new("RGB", size, "blue").save(photo, fmt or ("PNG" if filename.endswith("png") else "JPEG"))
        photo.seek(0)
        return client.post(
            "/api/v1/admin/upload/image",
            data={
                "file": (photo, filename),
                "folder": "products",
                "resize": "true",
                "max_width": str(box[0]),
                "max_height": str(box[1]),
            },
            content_type="multipart/form-data",
            headers={"Authorization": f"Bearer {token}"},
        )

    return send


@pytest.mark.parametrize("filename", ["pump.jpg", "Помпа.jpg", "Снимок экрана 2026-12-15.png", "Pump USB white.png"])
def test_a_photo_is_stored_under_a_plain_url_whatever_its_name(upload, tmp_path, filename):
    """A Cyrillic name used to lose its extension in `secure_filename` and be refused as an unknown type. The stored
    name is plain ASCII, so the photo's link works wherever it is pasted."""
    response = upload(filename)

    assert response.status_code == 201, response.get_json()
    data = response.get_json()["data"]
    path = urlsplit(data["url"]).path
    assert path.isascii() and " " not in path
    assert path.endswith(filename[-4:])
    assert (tmp_path / data["file_path"]).is_file()


def test_a_script_with_a_cyrillic_name_is_still_refused(upload):
    assert upload("Помпа.php").status_code != 201


def _refusal(response):
    assert response.status_code == 400, response.get_json()
    data = response.get_json()["data"]
    return data["error_code"], data["details"]


@pytest.mark.parametrize("size", [(5712, 4284), (8064, 6048), (3024, 9000)])
def test_a_full_size_phone_photo_is_accepted_and_shrunk(upload, tmp_path, size):
    """24 MP and 48 MP iPhone photos and a tall panorama: over the old 5000 px side, within 50 megapixels."""
    response = upload("pump.jpg", size=size)

    assert response.status_code == 201, response.get_json()
    with Image.open(tmp_path / response.get_json()["data"]["file_path"]) as stored:
        assert max(stored.size) == 800


def test_too_many_pixels_is_refused_with_the_limit_of_its_format(upload):
    """Only a JPEG can be decoded at a reduced size, so the other formats keep the smaller limit."""
    assert _refusal(upload("pump.jpg", size=(8200, 6200))) == ("IMAGE_TOO_MANY_PIXELS", {"max_megapixels": 50})
    assert _refusal(upload("pump.png", size=(5100, 5000))) == ("IMAGE_TOO_MANY_PIXELS", {"max_megapixels": 25})
    assert upload("pump.png", size=(5000, 5000)).status_code == 201


def test_every_other_refusal_names_its_reason(app, upload, monkeypatch):
    assert _refusal(upload("pump.webp", fmt="WEBP")) == (
        "FILE_TYPE_NOT_ALLOWED",
        {"allowed_types": ["png", "jpg", "jpeg", "pdf"]},
    )
    # A photo saved from a website as .jpg that is really a webp.
    assert _refusal(upload("pump.jpg", fmt="WEBP")) == ("FILE_CONTENT_MISMATCH", {"extension": "jpg"})
    whole = io.BytesIO()
    Image.effect_noise((600, 600), 50).save(whole, "JPEG")
    assert _refusal(upload("pump.jpg", content=whole.getvalue()[:9000])) == ("IMAGE_UNREADABLE", {})
    monkeypatch.setitem(app.config, "MAX_CONTENT_LENGTH", 2 * 1024 * 1024)
    too_big = upload("pump.jpg", content=whole.getvalue() + b"0" * (3 * 1024 * 1024))
    assert too_big.status_code == 413
    assert too_big.get_json()["data"] == {"error_code": "FILE_TOO_LARGE", "details": {"max_mb": 2.0}}


def _phone_photo(orientation, size=(4032, 3024)):
    """What a phone writes: the sensor's landscape pixels, top half red and bottom half blue, and an EXIF orientation
    that says how to turn them for viewing."""
    raw = Image.new("RGB", size, "blue")
    raw.paste("red", (0, 0, size[0], size[1] // 2))
    exif = Image.Exif()
    exif[0x0112] = orientation
    photo = io.BytesIO()
    raw.save(photo, "JPEG", exif=exif)
    return photo.getvalue()


@pytest.mark.parametrize("box", [(800, 800), (1920, 1080)], ids=["product", "delivery"])
@pytest.mark.parametrize(
    "orientation, portrait, red_at",
    [(1, False, (0.5, 0.1)), (3, False, (0.5, 0.9)), (6, True, (0.9, 0.5)), (8, True, (0.1, 0.5))],
    ids=["upright", "upside-down", "turned-right", "turned-left"],
)
def test_a_phone_photo_is_stored_the_way_it_was_taken(upload, tmp_path, orientation, portrait, red_at, box):
    """The photo and every thumbnail stand upright and fit their box; no orientation mark is left to turn them again."""
    response = upload("pump.jpg", content=_phone_photo(orientation), box=box)

    assert response.status_code == 201, response.get_json()
    data = response.get_json()["data"]
    assert set(data["thumbnails"]) == {"small", "medium", "large"}
    paths = [data["file_path"]] + [urlsplit(url).path.removeprefix("/uploads/") for url in data["thumbnails"].values()]
    for index, path in enumerate(paths):
        with Image.open(tmp_path / path) as stored:
            assert (stored.height > stored.width) is portrait
            assert stored.getexif().get(0x0112, 1) == 1
            red, _green, blue = stored.getpixel((int(stored.width * red_at[0]), int(stored.height * red_at[1])))
            assert red > 200 and blue < 60
            if index == 0:
                assert stored.width <= box[0] and stored.height <= box[1]
                assert stored.width == box[0] or stored.height == box[1]
