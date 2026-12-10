"""Library protocol returns data and reports validation and service errors."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from paraelio_backend.library_ipc import dispatch_library


async def test_library_query_propagates_service_errors():
    music = MagicMock()
    music._call = AsyncMock(side_effect=RuntimeError("connection failed"))
    with pytest.raises(RuntimeError, match="connection failed"):
        await dispatch_library(music, "library_albums", {"limit": 10})
    music._call.assert_awaited_once_with(music.client.get_library_albums, limit=10)


async def test_query_limit_caps_oversized_first_page():
    music = MagicMock()
    music._call = AsyncMock(return_value=[{"id": 1}, {"id": 2}])
    assert await dispatch_library(music, "search", {"query": "song", "limit": 1}) == [{"id": 1}]
    assert await dispatch_library(music, "library_albums", {"limit": 1}) == [{"id": 1}]
    assert len(await dispatch_library(music, "library_albums", {"limit": None})) == 2


async def test_album_command_inherits_the_album_cover():
    music = MagicMock()
    cover = [{"url": "http://img/cover"}]
    music._call = AsyncMock(
        return_value={"thumbnails": cover, "tracks": [{"videoId": "v", "thumbnails": None}]}
    )

    result = await dispatch_library(music, "album", {"id": "MPREb_x"})

    assert result["tracks"][0]["thumbnails"] == cover
    music._call.assert_awaited_once_with(music.client.get_album, "MPREb_x")


async def test_album_command_propagates_service_errors():
    music = MagicMock()
    music._call = AsyncMock(side_effect=RuntimeError("connection failed"))

    with pytest.raises(RuntimeError, match="connection failed"):
        await dispatch_library(music, "album", {"id": "MPREb_x"})


async def test_artist_command_keeps_the_existing_lookup():
    music = MagicMock()
    music._call = AsyncMock(return_value={"name": "Artist"})

    assert await dispatch_library(music, "artist", {"id": "UCartist"}) == {"name": "Artist"}
    music._call.assert_awaited_once_with(music.client.get_artist, "UCartist")


async def test_playlist_creation_returns_id_and_checks_errors():
    music = MagicMock()
    music.create_playlist = AsyncMock(return_value=("success", "PL123"))
    assert await dispatch_library(music, "playlist_create", {"title": "Test"}) == {
        "playlist_id": "PL123"
    }
    music.create_playlist.return_value = ("auth_expired", "")
    with pytest.raises(RuntimeError, match="auth_expired"):
        await dispatch_library(music, "playlist_create", {"title": "Test"})


async def test_playlist_remove_requires_occurrence_id():
    music = MagicMock()
    music.remove_playlist_items = AsyncMock(return_value="success")
    args = {"playlist_id": "PL", "videos": [{"videoId": "v"}]}
    with pytest.raises(ValueError, match="setVideoId"):
        await dispatch_library(music, "playlist_remove", args)
    args["videos"][0]["setVideoId"] = "occurrence"
    assert await dispatch_library(music, "playlist_remove", args) == {"result": "success"}
    music.remove_playlist_items.assert_awaited_once_with("PL", args["videos"])


async def test_playlist_limit_can_request_all_tracks():
    music = MagicMock()
    music._call = AsyncMock(return_value={"tracks": []})
    assert await dispatch_library(music, "playlist", {"id": "PL", "limit": None}) == {"tracks": []}
    music._call.assert_awaited_once_with(music.client.get_playlist, "PL", limit=None, timeout=110)
    with pytest.raises(ValueError, match="limit"):
        await dispatch_library(music, "playlist", {"id": "PL", "limit": True})


async def test_playlist_limit_caps_oversized_first_page():
    music = MagicMock()
    music._call = AsyncMock(return_value={"tracks": [{"videoId": "a"}, {"videoId": "b"}]})
    result = await dispatch_library(music, "playlist", {"id": "PL", "limit": 1})
    assert result["tracks"] == [{"videoId": "a"}]
