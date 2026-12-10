"""Tests for YouTubeMusicService.get_playlist_radio()."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from paraelio_backend.services.youtube_music import YouTubeMusicService
from tests.conftest import make_youtube_music_service


def _make_raw_track(video_id: str = "abc123", title: str = "Song") -> dict:
    return {
        "videoId": video_id,
        "title": title,
        "artists": [{"name": "Artist", "id": "UCxxx"}],
        "album": {"name": "Album", "id": "MPREb_xxx"},
        "duration_seconds": 180,
        "thumbnails": [{"url": "https://example.com/thumb.jpg"}],
        "isAvailable": True,
    }


@pytest.fixture
def service() -> YouTubeMusicService:
    return make_youtube_music_service()


async def test_get_playlist_radio_strips_vl_prefix(service: YouTubeMusicService) -> None:
    """VL-prefixed playlist IDs should be stripped before forming the RDAMPL key."""
    raw_tracks = [_make_raw_track()]
    result_dict = {"tracks": raw_tracks}

    with patch.object(service, "_call", new=AsyncMock(return_value=result_dict)) as mock_call:
        tracks = await service.get_playlist_radio("VLPLabc123")

    mock_call.assert_called_once_with(
        service.client.get_watch_playlist,
        playlistId="RDAMPLPLabc123",
        radio=True,
    )
    assert tracks == raw_tracks


async def test_get_playlist_radio_no_vl_prefix(service: YouTubeMusicService) -> None:
    """Playlist IDs without VL prefix should be used as-is."""
    raw_tracks = [_make_raw_track("vid1"), _make_raw_track("vid2")]
    result_dict = {"tracks": raw_tracks}

    with patch.object(service, "_call", new=AsyncMock(return_value=result_dict)) as mock_call:
        tracks = await service.get_playlist_radio("PLabc123")

    mock_call.assert_called_once_with(
        service.client.get_watch_playlist,
        playlistId="RDAMPLPLabc123",
        radio=True,
    )
    assert tracks == raw_tracks


async def test_get_playlist_radio_returns_tracks(service: YouTubeMusicService) -> None:
    """Returns the tracks list from the API response."""
    raw_tracks = [_make_raw_track("v1"), _make_raw_track("v2"), _make_raw_track("v3")]

    with patch.object(service, "_call", new=AsyncMock(return_value={"tracks": raw_tracks})):
        tracks = await service.get_playlist_radio("PLtest")

    assert tracks == raw_tracks
    assert len(tracks) == 3


async def test_get_playlist_radio_empty_response_logs_warning(
    service: YouTubeMusicService, caplog: pytest.LogCaptureFixture
) -> None:
    """An empty track list from the API should emit a warning log."""
    with patch.object(service, "_call", new=AsyncMock(return_value={"tracks": []})):
        import logging

        with caplog.at_level(logging.WARNING, logger="paraelio_backend.services.youtube_music"):
            tracks = await service.get_playlist_radio("PLempty")

    assert tracks == []
    assert any("no tracks" in record.message.lower() for record in caplog.records)


async def test_get_playlist_radio_exception_returns_empty(service: YouTubeMusicService) -> None:
    """On API failure, returns empty list without raising."""
    with patch.object(service, "_call", new=AsyncMock(side_effect=Exception("network error"))):
        tracks = await service.get_playlist_radio("PLfail")

    assert tracks == []


async def test_get_playlist_radio_non_dict_response_returns_empty(service: YouTubeMusicService) -> None:
    """If the API returns a non-dict, returns empty list."""
    with patch.object(service, "_call", new=AsyncMock(return_value=None)):
        tracks = await service.get_playlist_radio("PLnone")

    assert tracks == []
