"""Files that arrive by email, on local disk in MAIL_FILES_FOLDER.

Anyone can email us a file, so this folder is not under the uploads folder, which nginx serves to the public.
"""

import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from flask import current_app

from business_app.utils.exceptions import NotFoundError
from business_app.utils.helpers import resolve_project_path

_FOLDER_MODE = 0o700


class MailFileStore:
    def __init__(self):
        self._root = resolve_project_path(current_app.config["MAIL_FILES_FOLDER"])

    def save(self, content: bytes) -> str:
        """Store the bytes and return their path relative to the store."""
        now = datetime.now(timezone.utc)
        relative = Path(f"{now:%Y}", f"{now:%m}", uuid4().hex)
        target = self._root / relative
        self._root.mkdir(mode=_FOLDER_MODE, parents=True, exist_ok=True)
        for folder in (target.parent.parent, target.parent):
            folder.mkdir(mode=_FOLDER_MODE, exist_ok=True)

        # Written under another name first, so that a half-written file never looks complete. mkstemp makes it 0600.
        descriptor, temporary = tempfile.mkstemp(dir=target.parent, suffix=".part")
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        return relative.as_posix()

    def open(self, storage_path: str) -> BinaryIO:
        path = self._resolve(storage_path)
        if not path.is_file():
            raise NotFoundError("Attachment file not found")
        return path.open("rb")

    def delete(self, storage_path: str) -> None:
        self._resolve(storage_path).unlink(missing_ok=True)

    def _resolve(self, storage_path: str) -> Path:
        path = (self._root / storage_path).resolve()
        if os.path.isabs(storage_path) or self._root not in path.parents:
            raise NotFoundError("Attachment file not found")
        return path
