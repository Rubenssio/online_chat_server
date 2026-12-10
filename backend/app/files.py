"""File storage for attachments on the local file system (requirement 3.4, ADR 0005).

Files are stored flat in `UPLOAD_DIR` under a random hex key; user-supplied names never touch the file
system. Writing happens before the database insert, deleting after the commit, so a crash can leave a file
without a row but never a row without a file. `sweep_orphans` (run at startup) removes such files.
"""

import logging
import secrets
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from starlette.concurrency import run_in_threadpool

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 20 * 1024 * 1024  # 3.4
MAX_IMAGE_BYTES = 3 * 1024 * 1024  # 3.4
MAX_FILENAME_CHARS = 255
_CHUNK = 1024 * 1024
_KEY_CHARS = frozenset("0123456789abcdef")


class EmptyFile(Exception):
    pass


class TooLarge(Exception):
    def __init__(self, image: bool) -> None:
        super().__init__("image too large" if image else "file too large")
        self.image = image


@dataclass(frozen=True)
class Stored:
    key: str
    size: int
    content_type: str
    is_image: bool


def sniff_image(head: bytes) -> str | None:
    """The image type of these leading bytes (PNG, JPEG, GIF, WebP), else None. Content, not name, decides."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(head) >= 12 and head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def clean_filename(raw: str | None) -> str:
    """The original name (2.6.3) without any path, control characters or surrounding whitespace."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch) != "Cc").strip()
    return name[:MAX_FILENAME_CHARS] or "file"


class FileStore:
    def __init__(self, directory: str) -> None:
        self.root = Path(directory)

    def path(self, key: str) -> Path:
        if len(key) != 32 or not set(key) <= _KEY_CHARS:
            raise ValueError("bad storage key")
        return self.root / key

    def _save(self, source: BinaryIO) -> Stored:
        self.root.mkdir(parents=True, exist_ok=True)
        key = secrets.token_hex(16)
        target = self.path(key)
        source.seek(0)
        head = source.read(16)
        image_type = sniff_image(head)
        limit = MAX_IMAGE_BYTES if image_type else MAX_FILE_BYTES
        size = 0
        try:
            with target.open("xb") as out:
                chunk = head
                while chunk:
                    size += len(chunk)
                    if size > limit:
                        raise TooLarge(image=image_type is not None)
                    out.write(chunk)
                    chunk = source.read(_CHUNK)
            if size == 0:
                raise EmptyFile
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return Stored(
            key=key,
            size=size,
            content_type=image_type or "application/octet-stream",
            is_image=image_type is not None,
        )

    async def save(self, source: BinaryIO) -> Stored:
        """Copy an upload into the store, checking emptiness and size limits (raises EmptyFile, TooLarge)."""
        return await run_in_threadpool(self._save, source)

    def _delete(self, keys: list[str]) -> None:
        for key in keys:
            try:
                self.path(key).unlink(missing_ok=True)
            except OSError:
                # Left behind; the next startup sweep removes it.
                log.exception("could not delete stored file")

    def discard(self, key: str) -> None:
        """Remove one file at once (synchronous, so it also runs when the request is being cancelled)."""
        self._delete([key])

    async def delete(self, keys: list[str]) -> None:
        if keys:
            await run_in_threadpool(self._delete, keys)

    def sweep_orphans(self, known: set[str]) -> int:
        """Delete stored files that no attachment row refers to. Run only when no upload is in flight.

        Only names this store creates (32 hex characters) are touched; anything else in the directory stays.
        """
        if not self.root.is_dir():
            return 0
        removed = 0
        for entry in self.root.iterdir():
            ours = len(entry.name) == 32 and set(entry.name) <= _KEY_CHARS
            if ours and entry.is_file() and entry.name not in known:
                entry.unlink(missing_ok=True)
                removed += 1
        return removed
