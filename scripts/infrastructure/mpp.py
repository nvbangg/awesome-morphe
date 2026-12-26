import base64
import contextlib
import hashlib
import io
import urllib.parse
import zipfile
import zlib
from concurrent.futures import Future
from email.message import Message
from http import HTTPStatus
from threading import Lock

import httpx2
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from infrastructure.http import request

MAX_MPP_BYTES = 512 * 1024 * 1024
MORPHE_SIGNATURE_MAGIC = b"MorpheSig1"
MORPHE_SIGNATURE_PARTS = 3
ZIP_EOCD_SIGNATURE = b"PK\x05\x06"
ZIP_EOCD_SIZE = 22
ZIP_MAX_COMMENT_SIZE = 0xFFFF
ZIP_COMMENT_LENGTH_BYTES = 2
SIGNING_KEY_HEX_LENGTH = 16
SIGNING_KEY_GROUP_SIZE = 4
MAX_MANIFEST_BYTES = 4 * 1024 * 1024


def verify_mpp_signature(mpp_file: bytes, expected_public_key: str | None = None) -> str | None:
    expected = expected_public_key.strip() if expected_public_key and expected_public_key.strip() else None
    length = len(mpp_file)
    comment_offset = None
    if length >= ZIP_EOCD_SIZE:
        tail_start = max(0, length - (ZIP_EOCD_SIZE + ZIP_MAX_COMMENT_SIZE))
        search_end = length - ZIP_EOCD_SIZE + len(ZIP_EOCD_SIGNATURE)
        while (position := mpp_file.rfind(ZIP_EOCD_SIGNATURE, tail_start, search_end)) != -1:
            comment_length = int.from_bytes(
                mpp_file[position + ZIP_EOCD_SIZE - ZIP_COMMENT_LENGTH_BYTES : position + ZIP_EOCD_SIZE],
                "little",
            )
            if position + ZIP_EOCD_SIZE + comment_length == length:
                comment_offset = position + ZIP_EOCD_SIZE
                break
            search_end = position + len(ZIP_EOCD_SIGNATURE) - 1
    if comment_offset is None or not mpp_file[comment_offset:].startswith(MORPHE_SIGNATURE_MAGIC + b" "):
        if expected:
            raise ValueError("Invalid bundle signature")
        return None
    try:
        parts = mpp_file[comment_offset:].decode("ascii").split(" ")
        if len(parts) != MORPHE_SIGNATURE_PARTS:
            raise ValueError("Invalid bundle signature")
        public_key_b64, signature_b64 = parts[1], parts[2]
        if expected and public_key_b64 != expected:
            raise ValueError("Invalid bundle signature")
        public_key_bytes = base64.b64decode(public_key_b64, validate=True)
        signature_bytes = base64.b64decode(signature_b64, validate=True)
        hasher = hashlib.sha256(memoryview(mpp_file)[: comment_offset - ZIP_COMMENT_LENGTH_BYTES])
        hasher.update(bytes(ZIP_COMMENT_LENGTH_BYTES))
        Ed25519PublicKey.from_public_bytes(public_key_bytes).verify(
            signature_bytes, MORPHE_SIGNATURE_MAGIC + hasher.digest()
        )
    except (UnicodeDecodeError, ValueError, InvalidSignature) as error:
        raise ValueError("Invalid bundle signature") from error
    hex_digest = hashlib.sha256(public_key_bytes).hexdigest()[:SIGNING_KEY_HEX_LENGTH]
    return " ".join(
        hex_digest[index : index + SIGNING_KEY_GROUP_SIZE]
        for index in range(0, SIGNING_KEY_HEX_LENGTH, SIGNING_KEY_GROUP_SIZE)
    )


def extract_mpp_name(mpp_file: bytes) -> str | None:
    with (
        contextlib.suppress(
            zipfile.BadZipFile,
            KeyError,
            UnicodeDecodeError,
            EOFError,
            OSError,
            RuntimeError,
            zlib.error,
        ),
        zipfile.ZipFile(io.BytesIO(mpp_file), "r") as zip_file,
    ):
        with zip_file.open("META-INF/MANIFEST.MF") as manifest_file:
            raw_manifest = manifest_file.read(MAX_MANIFEST_BYTES + 1)
        if len(raw_manifest) > MAX_MANIFEST_BYTES:
            return None
        manifest_text = raw_manifest.decode("utf-8")
        for line in manifest_text.splitlines():
            if line.startswith("Name:"):
                return line.split(":", 1)[1].strip()
    return None


def _check_mpp_filename(url: str, response: httpx2.Response) -> bool:
    message = Message()
    message["Content-Disposition"] = response.headers.get("Content-Disposition", "")
    filename = message.get_filename()
    if not filename:
        filename = urllib.parse.unquote(urllib.parse.urlsplit(str(response.url)).path.rsplit("/", 1)[-1])
        if "." not in filename:
            filename = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
    if "." not in filename:
        return False
    if not filename.lower().endswith(".mpp"):
        raise ValueError("Download filename must end with `.mpp`")
    return True


def _require_mpp_filename(url: str, response: httpx2.Response) -> None:
    if not _check_mpp_filename(url, response):
        raise ValueError("Could not determine an `.mpp` filename")


class BundleDownloads:
    def __init__(self) -> None:
        self.futures: dict[str, Future[bytes]] = {}
        self.lock = Lock()

    def clear(self) -> None:
        with self.lock:
            self.futures.clear()

    def download(self, url: str) -> bytes:
        with self.lock:
            future = self.futures.get(url)
            if future is None:
                future = Future()
                self.futures[url] = future
                owns_download = True
            else:
                owns_download = False
        if owns_download:
            try:
                response = request(
                    url,
                    max_bytes=MAX_MPP_BYTES,
                    validate_response=lambda response: _require_mpp_filename(url, response),
                )
                future.set_result(response.content)
            except BaseException as error:
                future.set_exception(error)
                raise
        return future.result()

    def verify(self, url: str) -> None:
        with self.lock:
            download = self.futures.get(url)
        if download is not None:
            download.result()
        else:
            try:
                response = request(url, method="HEAD")
                if not _check_mpp_filename(url, response):
                    self.download(url)
            except httpx2.HTTPStatusError as error:
                if error.response.status_code not in (HTTPStatus.METHOD_NOT_ALLOWED, HTTPStatus.NOT_IMPLEMENTED):
                    raise
                self.download(url)
