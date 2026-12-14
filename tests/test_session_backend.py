"""Session compatibility without a user interface."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from paraelio_backend.services.queue import QueueManager, RepeatMode
from paraelio_backend.session import Session


async def test_restore_and_save_existing_session_without_playing(tmp_path):
    path = tmp_path / "session.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "queue_tracks": [
                    {"video_id": "one", "title": "One"},
                    {
                        "video_id": "two",
                        "title": "Two",
                        "thumbnail_url": "https://example.test/art",
                    },
                ],
                "queue_index": 1,
                "shuffle": True,
                "repeat": "all",
                "volume": 41,
                "resume": {"video_id": "two", "position": 23},
                "unrecognized_field": "preserved",
            }
        )
    )
    player = MagicMock(volume=41, current_track=None)
    player.set_volume = AsyncMock()
    queue = QueueManager()
    session = Session(path)

    await session.restore(queue, player, 80)
    assert queue.current_track["video_id"] == "two"
    assert queue.current_track["thumbnail_url"] == "https://example.test/art"
    assert queue.shuffle_enabled
    assert queue.repeat_mode == RepeatMode.ALL
    assert session.resume["position"] == 23
    player.set_volume.assert_awaited_once_with(41)
    player.play.assert_not_called()

    session.save(queue, player)
    saved = json.loads(path.read_text())
    assert saved["unrecognized_field"] == "preserved"
    assert saved["resume"]["position"] == 23
    assert saved["queue_tracks"][saved["queue_index"]]["video_id"] == "two"


def test_do_not_overwrite_session_after_failed_startup(tmp_path):
    path = tmp_path / "session.json"
    path.write_text("original")
    with pytest.raises(RuntimeError):
        Session(path).save(QueueManager(), MagicMock())
    assert path.read_text() == "original"


async def test_unsupported_session_is_never_overwritten(tmp_path):
    path = tmp_path / "session.json"
    path.write_text('{"schema_version": 99}')
    player = MagicMock(set_volume=AsyncMock())
    session = Session(path)
    with pytest.raises(RuntimeError, match="Unsupported"):
        await session.restore(QueueManager(), player, 80)
    with pytest.raises(RuntimeError):
        session.save(QueueManager(), player)
    assert json.loads(path.read_text())["schema_version"] == 99


async def test_shuffle_restores_visible_order_and_current_occurrence(tmp_path):
    path = tmp_path / "session.json"
    tracks = [{"video_id": "a"}, {"video_id": "b"}, {"video_id": "a"}, {"video_id": "c"}]
    path.write_text(
        json.dumps({"schema_version": 1, "queue_tracks": tracks, "queue_index": 2, "shuffle": True})
    )
    player = MagicMock(set_volume=AsyncMock())
    queue = QueueManager()
    await Session(path).restore(queue, player, 80)
    assert list(queue.tracks) == tracks
    assert queue.current_index == 2
    assert queue.next_track()["video_id"] == "c"
    queue.toggle_shuffle()
    assert queue.current_index == 3


def test_failed_replacement_keeps_previous_session_file(tmp_path, monkeypatch):
    path = tmp_path / "session.json"
    original = json.dumps({"schema_version": 1, "volume": 10})
    path.write_text(original, encoding="utf-8")
    session = Session(path)
    session.restored = True
    player = MagicMock(volume=80, current_track=None)

    def fail(_source, _destination):
        raise PermissionError(13, "sharing violation")

    monkeypatch.setattr("paraelio_backend.session.replace_file", fail)

    with pytest.raises(PermissionError):
        session.save(QueueManager(), player)

    assert path.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob(".*tmp-*"))
