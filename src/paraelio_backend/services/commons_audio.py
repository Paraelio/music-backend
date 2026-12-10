"""Resolve and transfer originals of explicitly licensed Commons recordings."""

from __future__ import annotations

import errno
import hashlib
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from threading import Event
from typing import Callable
from urllib.parse import unquote, urljoin, urlsplit

import requests

from paraelio_backend import __version__

_PAGE_HOST = "commons.wikimedia.org"
_FILE_HOST = "upload.wikimedia.org"
_HEADERS = {"User-Agent": f"paraelio-backend/{__version__} (https://github.com/Paraelio/paraelio-backend)"}
LICENSES = {
    "cc0": ("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"),
    "cc-by-3.0": ("CC BY 3.0", "https://creativecommons.org/licenses/by/3.0/"),
    "cc-by-4.0": ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"),
}
AUDIO_TYPES = frozenset({"application/ogg", "audio/ogg", "audio/mpeg", "audio/wav", "audio/flac",
                         "audio/x-wav", "audio/x-flac", "audio/opus"})
MAX_FILE_SIZE = 100 * 1024 * 1024
_TIMEOUT = (5, 5)


class DownloadError(Exception):
    """An expected provider or storage failure safe to return over IPC."""


class _PlainText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    parser = _PlainText()
    parser.feed(value[:8000])
    return " ".join(" ".join(parser.parts).split())[:512]


def _valid_url(url: object, host: str) -> bool:
    if not isinstance(url, str) or not 1 <= len(url) <= 4096 or any(
        character.isspace() or character == "\\" for character in url
    ):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc.lower() == host


def file_title(url: object) -> str:
    if not isinstance(url, str) or not _valid_url(url, _PAGE_HOST):
        raise DownloadError("Use an HTTPS Wikimedia Commons file page")
    path = unquote(urlsplit(url).path)
    if not path.startswith("/wiki/File:") or len(path) > 420:
        raise DownloadError("Use a Wikimedia Commons File: page")
    title = path.removeprefix("/wiki/")
    if not title.removeprefix("File:").strip() or any(
        char in title for char in "|\x00\r\n"
    ):
        raise DownloadError("Invalid Commons file title")
    return title


def preview(url: object) -> dict:
    title = file_title(url)
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "titles": title,
        "prop": "imageinfo",
        "iiprop": "url|size|mime|mediatype|sha1|extmetadata",
        "iiextmetadatafilter": "Artist|Credit|License|ObjectName|Restrictions",
    }
    try:
        with requests.get(f"https://{_PAGE_HOST}/w/api.php", params=params,
                          headers=_HEADERS, timeout=_TIMEOUT, allow_redirects=False) as response:
            if response.status_code != 200:
                raise DownloadError("Commons metadata is currently unavailable")
            pages = response.json().get("query", {}).get("pages", [])
            info = pages[0].get("imageinfo", []) if len(pages) == 1 else []
            if len(info) != 1:
                raise DownloadError("Commons file was not found")
            return _record(info[0])
    except (requests.RequestException, TypeError, ValueError, AttributeError) as error:
        raise DownloadError("Could not read Commons file metadata") from error


def _record(info: dict) -> dict:
    metadata = info.get("extmetadata", {})
    license_code = _text(metadata.get("License", {}).get("value"))
    author = _text(metadata.get("Artist", {}).get("value"))
    credit = metadata.get("Credit", {}).get("value")
    title = _text(metadata.get("ObjectName", {}).get("value"))
    restrictions = _text(metadata.get("Restrictions", {}).get("value"))
    if license_code not in LICENSES or not author or not title or restrictions or (
        not isinstance(credit, str) or "int-own-work" not in credit
    ):
        raise DownloadError("The recording needs clear CC0 or CC BY licensing and author credit")

    media, page = info.get("url"), info.get("descriptionurl")
    if not isinstance(page, str) or not _valid_url(page, _PAGE_HOST):
        raise DownloadError("Invalid Commons file page")
    file_title(page)
    if (not _valid_url(media, _FILE_HOST) or info.get("mediatype") != "AUDIO"
        or info.get("mime") not in AUDIO_TYPES):
        raise DownloadError("Unsupported Commons audio format")
    size = info.get("size")
    if type(size) is not int or not 0 < size <= MAX_FILE_SIZE:
        raise DownloadError("Recording exceeds the per-file download limit")
    digest = info.get("sha1")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{40}", digest):
        raise DownloadError("Commons did not supply a file checksum")
    license_name, license_url = LICENSES[license_code]
    return {
        "title": title, "artist": author, "source_url": page, "license": license_name,
        "license_url": license_url, "size": size, "sha1": digest, "media_url": media,
    }


def transfer(record: dict, temporary: Path, cancelled: Event, progress: Callable) -> None:
    url = record["media_url"]
    deadline = time.monotonic() + 300
    try:
        for _ in range(4):
            if cancelled.is_set():
                return
            if not _valid_url(url, _FILE_HOST):
                raise DownloadError("Invalid Commons file host")
            with requests.get(
                url, headers={**_HEADERS, "Accept-Encoding": "identity"}, stream=True,
                allow_redirects=False, timeout=_TIMEOUT
            ) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers["Location"])
                    continue
                response.raise_for_status()
                mime = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if response.status_code != 200 or mime not in AUDIO_TYPES:
                    raise DownloadError("Unexpected audio response from Commons")
                _write(response, record, temporary, cancelled, progress, deadline)
                return
        raise DownloadError("Too many audio redirects")
    except requests.RequestException as error:
        raise DownloadError("Could not download the recording from Commons") from error
    except OSError as error:
        message = "Download storage is full" if error.errno == errno.ENOSPC else "Could not write audio file"
        raise DownloadError(message) from error


def _write(response: requests.Response, record: dict, temporary: Path, cancelled: Event,
           progress: Callable, deadline: float) -> None:
    count = 0
    last_update = 0.0
    digest = hashlib.sha1(usedforsecurity=False)
    length = response.headers.get("Content-Length")
    if length is not None and length != str(record["size"]):
        raise DownloadError("Commons audio size changed before transfer")
    with temporary.open("xb") as output:
        temporary.chmod(0o600)
        for chunk in response.iter_content(64 * 1024):
            if cancelled.is_set():
                return
            if time.monotonic() >= deadline:
                raise DownloadError("Audio transfer timed out")
            count += len(chunk)
            if count > record["size"]:
                raise DownloadError("Audio exceeds the expected size")
            digest.update(chunk)
            output.write(chunk)
            now = time.monotonic()
            if now >= last_update + 0.5:
                progress(count, record["size"] if length is not None else None)
                last_update = now
    if count != record["size"] or digest.hexdigest() != record["sha1"]:
        raise DownloadError("Audio integrity check failed")
