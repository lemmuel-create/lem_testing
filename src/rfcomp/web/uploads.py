"""Uploaded files: size limit, accepted types, sanitised names, a staging folder per request."""

from __future__ import annotations

import re
import secrets
import shutil
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from starlette.datastructures import UploadFile
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from rfcomp.api.errors import InputError
from rfcomp.reports import run_outputs as ro

#: text formats the CLI parses, by kind of input
TRACE_EXTS = (".csv", ".txt", ".tsv", ".dat")
VNA_EXTS = (".csv", ".txt")
RADIO_EXTS = (".yaml", ".yml", ".csv", ".txt")
STAGING_PREFIX = f"{ro.TMP_PREFIX}upload-"
CHUNK = 1 << 16
#: request body allowance beyond the file limit (form fields, multipart framing)
BODY_SLACK = 1 << 20


class UploadTooLarge(Exception):
    pass


def sanitise_name(name: str, default: str = "upload") -> str:
    """A safe file name: last path part only, ASCII letters, digits, '.', '_' and '-'."""
    base = re.split(r"[\\/]", name or "")[-1]
    base = "".join(c for c in unicodedata.normalize("NFKD", base) if not unicodedata.combining(c))
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base)
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    ext = re.sub(r"[^A-Za-z0-9]", "", ext)[:10]
    stem = stem.strip("._-")[:100].strip("._-") or default
    return f"{stem}.{ext}" if ext else stem


@contextmanager
def staging(root: Path) -> Iterator[Path]:
    """A hidden per-request folder in the results root (the runs log skips it); always removed."""
    d = root / f"{STAGING_PREFIX}{secrets.token_hex(8)}"
    d.mkdir()
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


async def save_upload(
    up: UploadFile,
    folder: Path,
    *,
    label: str,
    exts: tuple[str, ...],
    max_bytes: int,
    utf8: bool,
    taken: set[str],
) -> Path:
    """Save one upload under `folder` with a sanitised, unique name; check type and size."""
    original = up.filename or ""
    name = sanitise_name(original)
    ext = Path(name).suffix.lower()
    if ext not in exts:
        raise InputError(
            f"{label}: {original or 'the file'} is not an accepted file type ({', '.join(exts)})."
        )
    stem = Path(name).stem
    k = 2
    while name.lower() in taken:
        name = f"{stem}_{k}{ext}"
        k += 1
    taken.add(name.lower())
    dest = folder / name
    size = 0
    with open(dest, "wb") as fh:
        while chunk := await up.read(CHUNK):
            size += len(chunk)
            if size > max_bytes:
                raise UploadTooLarge(f"{label}: {original} is larger than {mb(max_bytes)}.")
            fh.write(chunk)
    data = dest.read_bytes()
    if size == 0:
        raise InputError(f"{label}: {original} is empty.")
    if b"\x00" in data:
        raise InputError(f"{label}: {original} is not a text file.")
    if utf8:
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise InputError(f"{label}: {original} is not UTF-8 text.") from None
    return dest


def mb(n: int) -> str:
    return f"{n / (1024 * 1024):g} MB"


class BodyLimit:
    """ASGI middleware: refuse request bodies over `limit` bytes with 413 before parsing them."""

    def __init__(self, app: ASGIApp, limit: int) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        length = headers.get(b"content-length")
        if length is not None and length.isdigit() and int(length) > self.limit:
            await _too_large(send, self.limit)
            return
        seen = 0
        exceeded = False

        async def counted() -> Message:
            nonlocal seen, exceeded
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > self.limit:
                    exceeded = True
                    raise UploadTooLarge
            return msg

        async def guarded_send(msg: Message) -> None:
            if not exceeded:  # once over the limit, the app's own error response is dropped
                await send(msg)

        try:
            await self.app(scope, counted, guarded_send)
        except BaseException as e:  # noqa: BLE001 - re-raised unless it is the size limit
            if not (exceeded and _is_too_large(e)):
                raise
        if exceeded:
            await _too_large(send, self.limit)


def _is_too_large(e: BaseException) -> bool:
    """UploadTooLarge, possibly wrapped in an exception group by a middleware task group."""
    if isinstance(e, UploadTooLarge):
        return True
    if isinstance(e, BaseExceptionGroup):
        return all(_is_too_large(x) for x in e.exceptions)
    return False


async def _too_large(send: Send, limit: int) -> None:
    body = (
        f"<!doctype html><title>Upload too large</title><p>Upload too large: the limit is "
        f"{mb(limit - BODY_SLACK)} per request (rfcomp serve --max-upload-mb).</p>"
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"text/html; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
