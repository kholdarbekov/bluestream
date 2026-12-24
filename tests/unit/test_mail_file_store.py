"""MailFileStore keeps emailed files on local disk, outside the public uploads folder."""

import importlib.util
import os
import re
import stat
from pathlib import Path
from unittest.mock import patch

import pytest

from business_app.config import base
from business_app.services.email_inbox.file_store import MailFileStore
from business_app.utils.exceptions import NotFoundError


@pytest.fixture
def store_root(app, tmp_path, monkeypatch):
    root = tmp_path / "mail_files"
    monkeypatch.setitem(app.config, "MAIL_FILES_FOLDER", str(root))
    with app.app_context():
        yield root


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_round_trip_and_delete(store_root):
    store = MailFileStore()

    path = store.save(b"%PDF-1.4 invoice")

    assert re.fullmatch(r"\d{4}/\d{2}/[0-9a-f]{32}", path)
    with store.open(path) as handle:
        assert handle.read() == b"%PDF-1.4 invoice"
    store.delete(path)
    assert not (store_root / path).exists()
    store.delete(path)  # a missing file is not an error
    with pytest.raises(NotFoundError):
        store.open(path)


def test_new_folders_and_files_are_for_the_owner_only(store_root):
    path = MailFileStore().save(b"x")

    year, month, _ = path.split("/")
    for folder in (store_root, store_root / year, store_root / year / month):
        assert _mode(folder) == 0o700
    assert _mode(store_root / path) == 0o600


def test_a_failed_write_leaves_no_file_behind(store_root):
    with patch("business_app.services.email_inbox.file_store.os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            MailFileStore().save(b"half")

    assert [name for _, _, names in os.walk(store_root) for name in names] == []


@pytest.mark.parametrize("path", ["../../etc/passwd", "/etc/passwd", "../outside.txt", "", "."])
def test_paths_outside_the_store_are_refused(store_root, path):
    store = MailFileStore()
    store.save(b"x")
    outside = store_root.parent / "outside.txt"
    outside.write_bytes(b"keep me")

    with pytest.raises(NotFoundError):
        store.open(path)
    with pytest.raises(NotFoundError):
        store.delete(path)

    assert outside.read_bytes() == b"keep me"


def test_an_absolute_path_is_refused_even_inside_the_store(store_root):
    store = MailFileStore()
    absolute = str(store_root / store.save(b"x"))

    with pytest.raises(NotFoundError):
        store.open(absolute)
    with pytest.raises(NotFoundError):
        store.delete(absolute)


def test_a_relative_folder_is_anchored_at_the_project_root(app, monkeypatch):
    monkeypatch.setitem(app.config, "MAIL_FILES_FOLDER", "mail_files/")
    with app.app_context():
        assert MailFileStore()._root == (Path(app.root_path).parent / "mail_files").resolve()


@pytest.mark.parametrize("value, folder", [("", "mail_files/"), ("/data/mail", "/data/mail")])
def test_an_empty_setting_is_not_the_project_root(monkeypatch, value, folder):
    monkeypatch.setenv("MAIL_FILES_FOLDER", value)
    spec = importlib.util.spec_from_file_location("config_read_again", base.__file__)
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    assert config.BaseConfig.MAIL_FILES_FOLDER == folder
