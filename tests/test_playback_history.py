"""History counts listening, rather than resume positions or seeks."""

from unittest.mock import AsyncMock, MagicMock

from muse_backend.playback_history import PlaybackHistory


async def test_listening_is_recorded_once_and_finalized_after_track_end(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("muse_backend.playback_history.time.monotonic", lambda: now[0])
    history = MagicMock(
        log_play=AsyncMock(return_value=7), update_play_listened_seconds=AsyncMock()
    )
    music = MagicMock(add_history_item=AsyncMock(return_value=True))
    reporter = PlaybackHistory(MagicMock(), history, music, threshold=2, sync=True)
    reporter.track_changed({"video_id": "a", "title": "A"})
    reporter.position_changed(50)
    now[0] += 2
    reporter.position_changed(52)
    reporter.seeked(200)
    reporter.position_changed(200)
    now[0] += 2
    reporter.position_changed(202)
    reporter.ended()
    await reporter.close()
    history.log_play.assert_awaited_once()
    assert history.log_play.await_args.args[1] == 4
    history.update_play_listened_seconds.assert_awaited_once_with(7, 4)
    music.add_history_item.assert_awaited_once_with("a")


async def test_skips_and_resume_position_do_not_count(monkeypatch):
    monkeypatch.setattr("muse_backend.playback_history.time.monotonic", lambda: 0)
    history = MagicMock(log_play=AsyncMock())
    music = MagicMock(add_history_item=AsyncMock())
    reporter = PlaybackHistory(MagicMock(), history, music, threshold=5, sync=True)
    reporter.track_changed({"video_id": "a"})
    reporter.position_changed(100)
    await reporter.close()
    history.log_play.assert_not_awaited()
    music.add_history_item.assert_not_awaited()


async def test_old_end_event_does_not_end_new_track():
    player = MagicMock(current_attempt=2)
    reporter = PlaybackHistory(player, None, None, threshold=5, sync=False)
    reporter.track_changed({"video_id": "new"})
    reporter.ended({"attempt": 1})
    assert reporter.current.track["video_id"] == "new"
    await reporter.close()
