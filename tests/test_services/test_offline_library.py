"""Authorized audio lifecycle with a simulated source and real storage."""

import asyncio
import hashlib
import json
from threading import Event

import pytest

from paraelio_backend.services import commons_audio, offline_library
from paraelio_backend.services.commons_audio import DownloadError
from paraelio_backend.services.offline_library import OfflineLibrary

PAGE = "https://commons.wikimedia.org/wiki/File:Example.ogg"
MEDIA = "https://upload.wikimedia.org/wikipedia/commons/a/aa/Example.ogg"


def fixture_metadata():
    return {
        "descriptionurl": PAGE, "url": MEDIA, "size": 3,
        "mime": "application/ogg", "mediatype": "AUDIO",
        "sha1": hashlib.sha1(b"abc", usedforsecurity=False).hexdigest(),
        "extmetadata": {
            "Artist": {"value": "<a>Example Creator</a>"},
            "ObjectName": {"value": "Example"},
            "Credit": {"value": '<span class="int-own-work">Own work</span>'},
            "License": {"value": "cc0"},
            "Restrictions": {"value": ""},
        },
    }


@pytest.mark.parametrize("url", [
    "http://commons.wikimedia.org/wiki/File:Example.ogg",
    "https://commons.wikimedia.org.evil.example/wiki/File:Example.ogg",
    "https://user@commons.wikimedia.org/wiki/File:Example.ogg",
    "https://commons.wikimedia.org/wiki/File:One%7CFile:Two",
    "https://commons.wikimedia.org/wiki/Category:Audio",
])
def test_rejects_nonprovider_pages_before_request(url):
    with pytest.raises(DownloadError):
        commons_audio.file_title(url)


def test_requires_explicit_license_attribution_and_original_audio():
    data = fixture_metadata()
    record = commons_audio._record(data)
    assert record["artist"] == "Example Creator"
    assert record["license"] == "CC0 1.0"
    data["extmetadata"]["License"]["value"] = "pd"
    with pytest.raises(DownloadError, match="licensing"):
        commons_audio._record(data)
    data = fixture_metadata()
    data["mediatype"] = "VIDEO"
    with pytest.raises(DownloadError, match="format"):
        commons_audio._record(data)


async def wait_for_state(library, state):
    for _ in range(200):
        snapshot = library.snapshot()
        for job in snapshot["jobs"] + snapshot["tracks"]:
            if job["state"] == state:
                return job
        await asyncio.sleep(.01)
    pytest.fail(f"Download did not reach {state}")


async def test_download_dedup_cancel_retry_and_restart(tmp_path, monkeypatch):
    started = Event()
    finished = Event()
    attempts = []
    root = tmp_path / "data"
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(commons_audio, "preview", lambda _: commons_audio._record(fixture_metadata()))

    def transfer(record, temporary, cancel, progress):
        attempts.append(record)
        temporary.write_bytes(b"abc")
        progress(3, None)
        if len(attempts) == 1:
            started.set()
            finished.wait(timeout=5)

    monkeypatch.setattr(commons_audio, "transfer", transfer)
    notifications = []
    library = OfflineLibrary(root, lambda: notifications.append(1))
    preview = await library.preview(PAGE)
    assert "media_url" not in preview
    item_id = preview["id"]

    try:
        assert library.start(item_id)["state"] == "queued"
        assert library.start(item_id)["state"] in {"queued", "downloading"}
        assert await asyncio.to_thread(started.wait, 1)
        assert library.cancel(item_id)["state"] == "downloading"
        finished.set()
        await wait_for_state(library, "cancelled")
        assert not list(root.glob("*/audio.part"))
        assert len(attempts) == 1

        library.retry(item_id)
        completed = await wait_for_state(library, "complete")
        assert completed["received"] == 3
        assert len(notifications) >= 5
    finally:
        finished.set()
        await library.close()

    cache.rmdir()
    restored = OfflineLibrary(root, lambda: None)
    restored.load()
    track = restored.track(item_id)
    assert restored.path_for(track["video_id"]).read_bytes() == b"abc"
    restored.remove(item_id)
    assert restored.snapshot()["tracks"] == []


async def test_interrupt_recovery_and_storage_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(commons_audio, "preview", lambda _: commons_audio._record(fixture_metadata()))
    library = OfflineLibrary(tmp_path, lambda: None)
    preview = await library.preview(PAGE)
    item_id = preview["id"]

    monkeypatch.setattr(offline_library, "_MAX_BYTES", 2)
    with pytest.raises(DownloadError, match="storage"):
        library.start(item_id)

    path = tmp_path / item_id
    path.mkdir()
    (path / "record.json").write_text(json.dumps({
        "id": item_id, "state": "downloading", "size": 3
    }))
    (path / "audio.part").write_bytes(b"a")
    library.load()
    assert library.snapshot()["jobs"][0]["state"] == "failed"
    assert not (path / "audio.part").exists()
    with pytest.raises(DownloadError, match="missing or incomplete"):
        library.track(item_id)


def test_download_rejects_redirect_to_nonprovider_host(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    response = MagicMock(is_redirect=True, headers={"Location": "https://other.example/recording"})
    response.__enter__.return_value = response
    get = MagicMock(return_value=response)
    monkeypatch.setattr(commons_audio.requests, "get", get)

    with pytest.raises(DownloadError, match="host"):
        commons_audio.transfer(commons_audio._record(fixture_metadata()), tmp_path / "part",
                               Event(), lambda *_: None)
    assert get.call_count == 1
    assert get.call_args.kwargs["allow_redirects"] is False


def test_stream_rejects_audio_larger_than_verified_metadata(tmp_path):
    from unittest.mock import MagicMock

    response = MagicMock(headers={}, iter_content=MagicMock(return_value=[b"four"]))
    record = commons_audio._record(fixture_metadata())
    with pytest.raises(DownloadError, match="expected size"):
        commons_audio._write(response, record, tmp_path / "part", Event(),
                             lambda *_: None, float("inf"))


async def test_remove_keeps_record_when_audio_is_still_in_use(tmp_path, monkeypatch):
    monkeypatch.setattr(
        commons_audio, "preview", lambda _: commons_audio._record(fixture_metadata())
    )

    def transfer(_record, temporary, _cancel, _progress):
        temporary.write_bytes(b"abc")

    monkeypatch.setattr(commons_audio, "transfer", transfer)
    library = OfflineLibrary(tmp_path, lambda: None)
    preview = await library.preview(PAGE)
    item_id = preview["id"]
    library.start(item_id)
    await wait_for_state(library, "complete")

    def busy(*_args, **_kwargs):
        raise PermissionError(13, "file is in use")

    monkeypatch.setattr(offline_library, "unlink_file", busy)
    try:
        with pytest.raises(DownloadError, match="in use"):
            library.remove(item_id)
        assert any(item["id"] == item_id for item in library.snapshot()["tracks"])
    finally:
        await library.close()
