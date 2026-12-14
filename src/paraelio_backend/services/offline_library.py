"""Persistent, single-process management of explicitly authorized downloads."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import tempfile
from collections import OrderedDict
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Callable

from paraelio_backend.file_security import replace_file, unlink_file
from paraelio_backend.services import commons_audio
from paraelio_backend.services.commons_audio import DownloadError

logger = logging.getLogger(__name__)

LOCAL_PREFIX = "local:"
_MAX_BYTES = 2 * 1024**3
_MAX_JOBS = 8
_MAX_ITEMS = 500
_PREVIEW_TTL = 300
_PENDING = {"queued", "downloading"}
_IDENTIFIER = re.compile(r"[a-f0-9]{32}")


class OfflineLibrary:
    def __init__(self, root: Path, changed: Callable[[], None]) -> None:
        self._root = root
        self._changed = changed
        self._previews: OrderedDict[str, tuple[float, dict]] = OrderedDict()
        self._jobs: dict[str, dict] = {}
        self._tasks: dict[str, tuple[asyncio.Task, Event]] = {}
        self._slots = asyncio.Semaphore(2)
        self._preview_slots = asyncio.Semaphore(2)
        self._closed = False

    def load(self) -> None:
        for data in self._root.glob("*/record.json"):
            item_id = data.parent.name
            if _IDENTIFIER.fullmatch(item_id) is None or data.parent.is_symlink():
                continue
            try:
                record = json.loads(data.read_text(encoding="utf-8"))
                if record.get("id") != item_id or record.get("state") not in (
                    _PENDING | {"complete", "failed", "cancelled"}
                ):
                    raise ValueError("invalid record")
                if type(record.get("size")) is not int or not 0 < record["size"] <= commons_audio.MAX_FILE_SIZE:
                    raise ValueError("invalid size")
            except (ValueError, OSError, AttributeError):
                logger.warning("Ignoring an unreadable offline audio record")
                continue
            self._jobs[item_id] = record
            audio = self._audio(item_id)
            audio.with_suffix(".part").unlink(missing_ok=True)
            if record["state"] in _PENDING:
                audio.unlink(missing_ok=True)
                self._update(item_id, state="failed", error="Download was interrupted")
            elif record["state"] == "complete" and not audio.is_file():
                self._update(item_id, state="failed", error="Saved audio file is missing")

    def _audio(self, item_id: str) -> Path:
        return self._root / item_id / "audio"

    def _save(self, item_id: str, record: dict) -> None:
        directory = self._audio(item_id).parent
        temp = None
        try:
            self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
            directory.mkdir(mode=0o700, exist_ok=True)
            if directory.is_symlink():
                raise DownloadError("Offline directory is invalid")
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=directory, prefix=".record-", delete=False
            ) as output:
                temp = Path(output.name)
                json.dump(record, output, ensure_ascii=False)
            # Close the handle before replacement: Windows cannot replace an
            # open file.
            replace_file(temp, directory / "record.json")
        except OSError as error:
            raise DownloadError("Could not save the offline library record") from error
        finally:
            if temp is not None:
                try:
                    unlink_file(temp, missing_ok=True)
                except OSError:
                    pass
        self._jobs[item_id] = record

    def _update(self, item_id: str, **fields: object) -> None:
        self._save(item_id, self._jobs[item_id] | fields)
        self._changed()

    @staticmethod
    def _public(record: dict) -> dict:
        return {key: value for key, value in record.items() if key not in {"media_url", "sha1"}}

    async def preview(self, url: object) -> dict:
        commons_audio.file_title(url)
        if self._preview_slots.locked():
            raise DownloadError("Too many source previews in progress")
        async with self._preview_slots:
            record = await asyncio.to_thread(commons_audio.preview, url)
        key = hashlib.sha256(record["source_url"].encode()).hexdigest()[:32]
        self._previews[key] = (monotonic() + _PREVIEW_TTL, record)
        self._previews.move_to_end(key)
        if len(self._previews) > 32:
            self._previews.popitem(last=False)
        return {"id": key, **self._public(record)}

    def snapshot(self) -> dict:
        tracks = []
        jobs = []
        for record in reversed(self._jobs.values()):
            (tracks if record["state"] == "complete" else jobs).append(self._public(record))
        return {"tracks": tracks, "jobs": jobs, "storage_limit": _MAX_BYTES}

    def _record(self, item_id: object) -> dict:
        if not isinstance(item_id, str) or item_id not in self._jobs:
            raise DownloadError("Unknown offline recording")
        return self._jobs[item_id]

    def start(self, item_id: object) -> dict:
        if not isinstance(item_id, str):
            raise DownloadError("Download requires a preview ID")
        if item_id in self._jobs:
            return self._public(self._jobs[item_id])
        preview = self._previews.get(item_id)
        if preview is None or monotonic() >= preview[0]:
            raise DownloadError("Preview expired; check the file link again")
        return self._launch(item_id, preview[1])

    def retry(self, item_id: object) -> dict:
        record = self._record(item_id)
        if record["state"] not in {"failed", "cancelled"}:
            return self._public(record)
        return self._launch(record["id"], record)

    def _launch(self, item_id: str, record: dict) -> dict:
        if self._closed or len(self._tasks) >= _MAX_JOBS:
            raise DownloadError("The download queue is busy")
        if len(self._jobs) >= _MAX_ITEMS and item_id not in self._jobs:
            raise DownloadError("The offline library is full")
        reserved = sum(
            job["size"] for job in self._jobs.values()
            if job["state"] in _PENDING | {"complete"} and job["id"] != item_id
        )
        if reserved + record["size"] > _MAX_BYTES:
            raise DownloadError("The offline library storage limit has been reached")
        job = record | {"id": item_id, "state": "queued", "received": 0,
                        "total": record["size"], "error": None}
        self._save(item_id, job)
        cancel = Event()
        self._tasks[item_id] = (asyncio.create_task(self._run(item_id, cancel)), cancel)
        self._changed()
        return self._public(job)

    def cancel(self, item_id: object) -> dict:
        record = self._record(item_id)
        job = self._tasks.get(record["id"])
        if job is not None:
            job[1].set()
        return self._public(record)

    def remove(self, item_id: object) -> None:
        record = self._record(item_id)
        key = record["id"]
        if key in self._tasks:
            raise DownloadError("Cancel the transfer before removing it")
        audio = self._audio(key)
        try:
            unlink_file(audio, missing_ok=True)
            unlink_file(audio.parent / "record.json", missing_ok=True)
        except OSError as error:
            raise DownloadError("Saved audio is currently in use") from error
        try:
            audio.parent.rmdir()
        except OSError:
            pass
        del self._jobs[key]
        self._changed()

    def track(self, item_id: object) -> dict:
        record = self._record(item_id)
        self.path_for(LOCAL_PREFIX + record["id"])
        return {
            "video_id": LOCAL_PREFIX + record["id"], "source": "local",
            "title": record["title"], "artist": record["artist"],
        }

    def path_for(self, video_id: str) -> Path:
        item_id = video_id.removeprefix(LOCAL_PREFIX)
        record = self._record(item_id)
        path = self._audio(item_id)
        if record["state"] != "complete" or path.is_symlink() or not path.is_file():
            raise DownloadError("Saved audio file is missing or incomplete")
        return path

    def _progress(self, item_id: str, received: int, total: int | None) -> None:
        record = self._jobs.get(item_id)
        if record is not None and record["state"] == "downloading":
            record.update(received=received, total=total)
            self._changed()

    async def _run(self, item_id: str, cancelled: Event) -> None:
        audio = self._audio(item_id)
        temp = audio.with_suffix(".part")
        loop = asyncio.get_running_loop()
        try:
            async with self._slots:
                if not cancelled.is_set():
                    self._update(item_id, state="downloading")
                    record = dict(self._jobs[item_id])

                    def progress(received: int, total: int | None) -> None:
                        loop.call_soon_threadsafe(self._progress, item_id, received, total)

                    await asyncio.to_thread(commons_audio.transfer, record, temp, cancelled, progress)
                if cancelled.is_set():
                    self._update(item_id, state="cancelled")
                else:
                    await asyncio.to_thread(replace_file, temp, audio)
                    self._update(item_id, state="complete", received=record["size"], total=record["size"])
        except (DownloadError, OSError) as error:
            if self._jobs[item_id]["state"] != "complete":
                audio.unlink(missing_ok=True)
            message = str(error) if isinstance(error, DownloadError) else "Could not store the audio"
            try:
                self._update(item_id, state="failed", error=message)
            except DownloadError:
                self._jobs[item_id].update(state="failed", error=message)
                self._changed()
                logger.warning("Could not save the failed download state")
        finally:
            self._tasks.pop(item_id, None)
            try:
                unlink_file(temp, missing_ok=True)
            except OSError:
                pass

    async def close(self) -> None:
        self._closed = True
        jobs = list(self._tasks.values())
        for _, cancel in jobs:
            cancel.set()
        await asyncio.gather(*(task for task, _ in jobs), return_exceptions=True)
