"""Tests for YouTubeMusicService._call() error handling and client thread-safety.

These tests cover Tasks 4.1 + 4.2 of the audit-driven cleanup:

- 4.1: ``_call()`` narrows its outer ``except`` so that programming-error
  exceptions (TypeError, AttributeError, etc.) propagate without bumping the
  consecutive-failure counter or triggering a spurious client reinit.
- 4.2: ``YouTubeMusicService.client`` lazy init is guarded by a ``threading.Lock``
  with double-checked locking so concurrent first-accesses from
  ``asyncio.to_thread`` workers don't both build a fresh ``YTMusic`` instance.
"""

from __future__ import annotations

import asyncio
import threading
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests

from tests.conftest import make_youtube_music_service


class TestCallNarrowedCatch:
    """Task 4.1: ``_call()`` outer except is narrowed to expected types."""

    async def test_call_propagates_unexpected_exceptions_unmasked(self, youtube_music_service):
        """A TypeError (programming bug) must propagate without bumping the
        failure counter or clearing _music.
        """

        def boom(*_args, **_kwargs):
            raise TypeError("expected str, got None")

        original_client = youtube_music_service._music

        with pytest.raises(TypeError, match="expected str"):
            await youtube_music_service._call(boom)

        assert youtube_music_service._consecutive_api_failures == 0, (
            "Programming-error exceptions must NOT increment the failure counter."
        )
        assert youtube_music_service._music is original_client, (
            "Programming-error exceptions must NOT trigger a client reinit."
        )

    async def test_call_increments_counter_only_on_expected_api_errors(self, youtube_music_service):
        """A requests.ConnectionError IS expected — it bumps the counter, but
        below threshold the client is NOT cleared.
        """

        def network_failure(*_args, **_kwargs):
            raise requests.ConnectionError("network unreachable")

        original_client = youtube_music_service._music

        for _ in range(2):
            with pytest.raises(requests.ConnectionError):
                await youtube_music_service._call(network_failure)

        assert youtube_music_service._consecutive_api_failures == 2
        assert youtube_music_service._music is original_client, (
            "Below the reinit threshold, the client must not be cleared."
        )

    async def test_call_reinits_client_after_threshold(self, youtube_music_service):
        """After 3 consecutive expected failures, _music is cleared (reinit
        signal) and the counter is reset.
        """

        def timeout_failure(*_args, **_kwargs):
            raise asyncio.TimeoutError("api timed out")

        for _ in range(3):
            with pytest.raises(asyncio.TimeoutError):
                await youtube_music_service._call(timeout_failure)

        assert youtube_music_service._music is None, (
            "After the failure threshold, _music must be cleared so the next "
            ".client access rebuilds it."
        )
        assert youtube_music_service._consecutive_api_failures == 0, (
            "The failure counter must be reset after a reinit."
        )


_CHANNEL = "UCa1b2c3d4e5f6g7h8i9j0k1"


class TestAuthAutoRefresh:
    async def test_history_tracking_from_old_session_is_not_sent_to_new_account(self):
        auth_manager = MagicMock(session_generation=0)
        original = MagicMock()
        replacement = MagicMock()
        auth_manager.create_bound_client.return_value = (replacement, _CHANNEL)
        service = make_youtube_music_service(_music=original, _auth_manager=auth_manager)
        tracking_started, release = asyncio.Event(), asyncio.Event()
        call = service._call

        async def pause_tracking(func, *args, **kwargs):
            if func is original.get_song:
                tracking_started.set()
                await release.wait()
                return {"playbackTracking": {}}
            return await call(func, *args, **kwargs)

        with patch.object(service, "_call", side_effect=pause_tracking):
            report = asyncio.create_task(service.add_history_item("old"))
            await asyncio.wait_for(tracking_started.wait(), 5)
            auth_manager.session_generation += 1
            service.reset_client()
            release.set()
            assert await report is False
        assert service.client is replacement
        original.add_history_item.assert_not_called()
        replacement.add_history_item.assert_not_called()

    async def test_refreshes_browser_auth_and_retries_401(self):
        from ytmusicapi.exceptions import YTMusicServerError

        class ExpiredClient:
            def rate_song(self, *_args):
                raise YTMusicServerError("Server returned HTTP 401: Unauthorized.\n")

        fresh_client = MagicMock()
        fresh_client.rate_song.return_value = "ok"
        auth_manager = MagicMock()
        auth_manager.try_auto_refresh.return_value = True
        auth_manager.create_bound_client.return_value = (fresh_client, _CHANNEL)
        on_auth_refresh = AsyncMock()
        expired = ExpiredClient()
        service = make_youtube_music_service(
            _music=expired,
            _auth_manager=auth_manager,
            _on_auth_refresh=on_auth_refresh,
        )
        service._client_identities[expired] = _CHANNEL

        result = await service._call(service.client.rate_song, "abc", "LIKE")

        assert result == "ok"
        on_auth_refresh.assert_awaited_once_with()
        auth_manager.try_auto_refresh.assert_called_once_with(
            _CHANNEL, generation=service.session_generation
        )
        auth_manager.create_bound_client.assert_called_once_with(user=None)
        fresh_client.rate_song.assert_called_once_with("abc", "LIKE")

    async def test_failed_refresh_preserves_auth_expired_result(self):
        from ytmusicapi.exceptions import YTMusicServerError

        class ExpiredClient:
            def rate_song(self, *_args):
                raise YTMusicServerError("Server returned HTTP 401: Unauthorized.\n")

        auth_manager = MagicMock()
        auth_manager.try_auto_refresh.return_value = False
        expired = ExpiredClient()
        service = make_youtube_music_service(_music=expired, _auth_manager=auth_manager)
        service._client_identities[expired] = _CHANNEL

        assert await service.rate_song("abc", "LIKE") == "auth_expired"

    async def test_refreshes_auth_shaped_parser_failure(self):
        class ExpiredClient:
            def get_liked_songs(self):
                raise KeyError("response contains signInEndpoint: Sign in to continue")

        fresh_client = MagicMock()
        fresh_client.get_liked_songs.return_value = {"tracks": []}
        auth_manager = MagicMock()
        auth_manager.try_auto_refresh.return_value = True
        auth_manager.create_bound_client.return_value = (fresh_client, _CHANNEL)
        expired = ExpiredClient()
        service = make_youtube_music_service(_music=expired, _auth_manager=auth_manager)
        service._client_identities[expired] = _CHANNEL

        result = await service._call(service.client.get_liked_songs)

        assert result == {"tracks": []}
        auth_manager.try_auto_refresh.assert_called_once_with(
            _CHANNEL, generation=service.session_generation
        )


class TestClientThreadSafety:
    """Task 4.2: ``client`` property is thread-safe under concurrent first-access."""

    def test_client_property_is_thread_safe_under_concurrent_first_access(self, monkeypatch):
        """Four threads call ``service.client`` simultaneously when ``_music`` is
        ``None``. Only one ``YTMusic`` instance must be created and all four
        threads must see the same instance.
        """
        construction_count = 0
        construction_lock = threading.Lock()

        def fake_youtube_music_ctor(*_args, **_kwargs):
            nonlocal construction_count
            with construction_lock:
                construction_count += 1
            # Sleep briefly so a second thread is very likely to enter the
            # outer ``if self._music is None`` check while the first is still
            # constructing — this is exactly the race the lock prevents.
            import time

            time.sleep(0.05)
            return MagicMock(name=f"music-mock-{construction_count}")

        monkeypatch.setattr("paraelio_backend.services.youtube_music.YTMusic", fake_youtube_music_ctor)

        svc = make_youtube_music_service(_music=None)

        n_threads = 4
        barrier = threading.Barrier(n_threads)
        results: list[int] = []
        results_lock = threading.Lock()

        def worker():
            barrier.wait()  # all threads punch through together
            client = svc.client
            with results_lock:
                results.append(id(client))

        threads = [threading.Thread(target=worker) for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(results) == n_threads
        assert len(set(results)) == 1, (
            f"All {n_threads} threads must see the same client instance; "
            f"got {len(set(results))} distinct instances."
        )
        assert construction_count == 1, (
            f"YTMusic constructor must be called exactly once under the lock; "
            f"was called {construction_count} times."
        )


class TestMutationMethodsReturnTypedResult:
    """Tasks 4.3 + 4.11: rate_song / add_playlist_items / remove_playlist_items
    return a MutationResult Literal so callers can branch on the failure cause.

    Task 4.3 originally returned bool; Task 4.11 refined this to a typed
    Literal (``"success"`` | ``"auth_required"`` | ``"auth_expired"`` |
    ``"network"`` | ``"server_error"``) so the UI can show per-cause toasts.
    """

    async def test_rate_song_returns_success_on_ok(self, youtube_music_service, monkeypatch):
        async def fake_call(func, *_args, **_kwargs):
            return None  # ytmusicapi.rate_song's actual return is irrelevant

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.rate_song("abc123", "LIKE")
        assert result == "success"

    async def test_rate_song_returns_network_on_connection_error(
        self, youtube_music_service, monkeypatch
    ):
        async def fake_call(func, *_args, **_kwargs):
            raise requests.ConnectionError("network down")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.rate_song("abc123", "LIKE")
        assert result == "network"

    async def test_rate_song_returns_timeout_on_timeout(self, youtube_music_service, monkeypatch):
        async def fake_call(func, *_args, **_kwargs):
            raise asyncio.TimeoutError("api timed out")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.rate_song("abc123", "LIKE")
        assert result == "timeout"

    async def test_rate_song_returns_auth_expired_on_http_401(self, youtube_music_service, monkeypatch):
        from ytmusicapi.exceptions import YTMusicServerError

        async def fake_call(func, *_args, **_kwargs):
            raise YTMusicServerError(
                "Server returned HTTP 401: Unauthorized.\nRequest had invalid authentication credentials."
            )

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.rate_song("abc123", "LIKE")
        assert result == "auth_expired"

    async def test_rate_song_returns_auth_expired_on_http_403(self, youtube_music_service, monkeypatch):
        from ytmusicapi.exceptions import YTMusicServerError

        async def fake_call(func, *_args, **_kwargs):
            raise YTMusicServerError(
                "Server returned HTTP 403: Forbidden.\nThe request is missing a valid API key."
            )

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.rate_song("abc123", "LIKE")
        assert result == "auth_expired"

    async def test_rate_song_returns_server_error_on_http_500(self, youtube_music_service, monkeypatch):
        from ytmusicapi.exceptions import YTMusicServerError

        async def fake_call(func, *_args, **_kwargs):
            raise YTMusicServerError(
                "Server returned HTTP 500: Internal Server Error.\nbackend exploded"
            )

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.rate_song("abc123", "LIKE")
        assert result == "server_error"

    async def test_rate_song_returns_server_error_on_unparseable_message(
        self, youtube_music_service, monkeypatch
    ):
        """If ytmusicapi changes the message format, fall through to server_error."""
        from ytmusicapi.exceptions import YTMusicServerError

        async def fake_call(func, *_args, **_kwargs):
            raise YTMusicServerError("totally different format")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.rate_song("abc123", "LIKE")
        assert result == "server_error"

    async def test_rate_song_returns_auth_required_on_user_error(
        self, youtube_music_service, monkeypatch
    ):
        from ytmusicapi.exceptions import YTMusicUserError

        async def fake_call(func, *_args, **_kwargs):
            raise YTMusicUserError("Please provide authentication before using this function")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.rate_song("abc123", "LIKE")
        assert result == "auth_required"

    async def test_rate_song_propagates_unexpected_exceptions(self, youtube_music_service, monkeypatch):
        async def fake_call(func, *_args, **_kwargs):
            raise TypeError("programming bug")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        with pytest.raises(TypeError, match="programming bug"):
            await youtube_music_service.rate_song("abc123", "LIKE")

    async def test_add_playlist_items_returns_success_on_ok(self, youtube_music_service, monkeypatch):
        async def fake_call(func, *_args, **_kwargs):
            return None

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.add_playlist_items("PL_test", ["v1", "v2"])
        assert result == "success"

    async def test_add_playlist_items_returns_success_on_succeeded_dict(
        self, youtube_music_service, monkeypatch
    ):
        async def fake_call(func, *_args, **_kwargs):
            return {"status": "STATUS_SUCCEEDED", "playlistEditResults": []}

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.add_playlist_items("PL_test", ["v1"])
        assert result == "success"

    async def test_add_playlist_items_captures_set_video_ids(self, youtube_music_service, monkeypatch):
        async def fake_call(func, *_args, **_kwargs):
            return {
                "status": "STATUS_SUCCEEDED",
                "playlistEditResults": [
                    {"videoId": "v1", "setVideoId": "s1"},
                    {"videoId": "v2", "setVideoId": "s2"},
                ],
            }

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.add_playlist_items("PL_test", ["v1", "v2"])
        assert result == "success"
        assert youtube_music_service.last_added_set_video_ids == {"v1": "s1", "v2": "s2"}

    async def test_add_playlist_items_resets_set_video_ids_on_duplicate(
        self, youtube_music_service, monkeypatch
    ):
        youtube_music_service.last_added_set_video_ids = {"stale": "x"}

        async def fake_call(func, *_args, **_kwargs):
            return {"status": "STATUS_FAILED"}

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.add_playlist_items("PL_test", ["v1"])
        assert result == "duplicate"
        assert youtube_music_service.last_added_set_video_ids == {}

    async def test_add_playlist_items_returns_duplicate_on_failed_status(
        self, youtube_music_service, monkeypatch
    ):
        # MUSIC returns HTTP 200 + STATUS_FAILED when a duplicate add is rejected.
        async def fake_call(func, *_args, **_kwargs):
            return {"status": "STATUS_FAILED"}

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.add_playlist_items("PL_test", ["v1"])
        assert result == "duplicate"

    async def test_add_playlist_items_returns_server_error_on_unexpected_status(
        self, youtube_music_service, monkeypatch
    ):
        # An exotic non-success status must not be mislabeled as a duplicate.
        async def fake_call(func, *_args, **_kwargs):
            return {"status": "STATUS_SOMETHING_ELSE"}

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.add_playlist_items("PL_test", ["v1"])
        assert result == "server_error"

    async def test_add_playlist_items_forwards_duplicates_flag(self, youtube_music_service, monkeypatch):
        seen = {}

        async def fake_call(func, *_args, **kwargs):
            seen.update(kwargs)
            return None

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        await youtube_music_service.add_playlist_items("PL_test", ["v1"], duplicates=True)
        assert seen.get("duplicates") is True

    async def test_add_playlist_items_returns_network_on_connection_error(
        self, youtube_music_service, monkeypatch
    ):
        async def fake_call(func, *_args, **_kwargs):
            raise requests.ConnectionError("api down")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.add_playlist_items("PL_test", ["v1"])
        assert result == "network"

    async def test_add_playlist_items_returns_auth_expired_on_http_401(
        self, youtube_music_service, monkeypatch
    ):
        from ytmusicapi.exceptions import YTMusicServerError

        async def fake_call(func, *_args, **_kwargs):
            raise YTMusicServerError("Server returned HTTP 401: Unauthorized.\n")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.add_playlist_items("PL_test", ["v1"])
        assert result == "auth_expired"

    async def test_remove_playlist_items_returns_success_on_ok(self, youtube_music_service, monkeypatch):
        # ytmusicapi hands back the response's status string.
        async def fake_call(func, *_args, **_kwargs):
            return "STATUS_SUCCEEDED"

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.remove_playlist_items(
            "PL_test", [{"videoId": "v1", "setVideoId": "s1"}]
        )
        assert result == "success"

    async def test_remove_playlist_items_returns_rejected_on_failed_status(
        self, youtube_music_service, monkeypatch
    ):
        """A refused removal is HTTP 200 + ``STATUS_FAILED``, no exception:
        the row is no longer in the playlist, or the account can't edit it.
        """
        from paraelio_backend.services.youtube_music import mutation_failure_suffix

        async def fake_call(func, *_args, **_kwargs):
            return "STATUS_FAILED"

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.remove_playlist_items(
            "PL_test", [{"videoId": "v1", "setVideoId": "s1"}]
        )
        assert result == "rejected"
        assert "reload" in mutation_failure_suffix(result)

    async def test_remove_playlist_items_returns_server_error_on_missing_status(
        self, youtube_music_service, monkeypatch
    ):
        """No status at all (ytmusicapi returns the whole response then, or
        nothing) is a malformed answer, not a success."""
        for answer in ({"responseContext": {}}, None):

            async def fake_call(func, *_args, _answer=answer, **_kwargs):
                return _answer

            monkeypatch.setattr(youtube_music_service, "_call", fake_call)
            result = await youtube_music_service.remove_playlist_items(
                "PL_test", [{"videoId": "v1", "setVideoId": "s1"}]
            )
            assert result == "server_error", answer

    async def test_remove_playlist_items_only_recognises_the_exact_failed_status(
        self, youtube_music_service, monkeypatch
    ):
        """Only ``STATUS_FAILED`` is the server's refusal; any other string
        is an answer we don't understand."""

        async def fake_call(func, *_args, **_kwargs):
            return "SOMETHING_FAILED"

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.remove_playlist_items(
            "PL_test", [{"videoId": "v1", "setVideoId": "s1"}]
        )
        assert result == "server_error"

    async def test_remove_playlist_items_returns_timeout_on_timeout(
        self, youtube_music_service, monkeypatch
    ):
        async def fake_call(func, *_args, **_kwargs):
            raise asyncio.TimeoutError("timed out")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.remove_playlist_items(
            "PL_test", [{"videoId": "v1", "setVideoId": "s1"}]
        )
        assert result == "timeout"

    async def test_remove_playlist_items_returns_server_error_on_http_503(
        self, youtube_music_service, monkeypatch
    ):
        from ytmusicapi.exceptions import YTMusicServerError

        async def fake_call(func, *_args, **_kwargs):
            raise YTMusicServerError("Server returned HTTP 503: Service Unavailable.\n")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.remove_playlist_items(
            "PL_test", [{"videoId": "v1", "setVideoId": "s1"}]
        )
        assert result == "server_error"

    async def test_edit_playlist_returns_success_on_ok(self, youtube_music_service, monkeypatch):
        async def fake_call(func, *_args, **_kwargs):
            return "STATUS_SUCCEEDED"

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.edit_playlist("PL_test", title="New Name")
        assert result == "success"

    async def test_edit_playlist_returns_success_on_truthy_result(
        self, youtube_music_service, monkeypatch
    ):
        async def fake_call(func, *_args, **_kwargs):
            return True

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.edit_playlist("PL_test", description="desc")
        assert result == "success"

    async def test_edit_playlist_returns_server_error_on_non_success(
        self, youtube_music_service, monkeypatch
    ):
        async def fake_call(func, *_args, **_kwargs):
            return "SOME_OTHER_STATUS"

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.edit_playlist("PL_test", privacy_status="PUBLIC")
        assert result == "server_error"

    async def test_edit_playlist_returns_timeout_on_timeout(self, youtube_music_service, monkeypatch):
        async def fake_call(func, *_args, **_kwargs):
            raise asyncio.TimeoutError("timed out")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.edit_playlist("PL_test", title="Name")
        assert result == "timeout"

    async def test_edit_playlist_returns_auth_expired_on_http_401(
        self, youtube_music_service, monkeypatch
    ):
        from ytmusicapi.exceptions import YTMusicServerError

        async def fake_call(func, *_args, **_kwargs):
            raise YTMusicServerError("Server returned HTTP 401: Unauthorized.\n")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.edit_playlist("PL_test", title="Name")
        assert result == "auth_expired"

    async def test_edit_playlist_propagates_unexpected_exceptions(
        self, youtube_music_service, monkeypatch
    ):
        async def fake_call(func, *_args, **_kwargs):
            raise TypeError("programming bug")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        with pytest.raises(TypeError, match="programming bug"):
            await youtube_music_service.edit_playlist("PL_test", title="Name")

    async def test_edit_playlist_sends_all_kwargs(self, youtube_music_service, monkeypatch):
        calls = []

        async def fake_call(func, playlist_id, **kwargs):
            calls.append((func, playlist_id, kwargs))
            return "STATUS_SUCCEEDED"

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.edit_playlist(
            "PL_test", title="T", description="D", privacy_status="PUBLIC"
        )
        assert result == "success"
        assert len(calls) == 1
        _func, pid, kwargs = calls[0]
        assert pid == "PL_test"
        assert kwargs == {"title": "T", "description": "D", "privacyStatus": "PUBLIC"}

    async def test_edit_playlist_omits_none_kwargs(self, youtube_music_service, monkeypatch):
        calls = []

        async def fake_call(func, playlist_id, **kwargs):
            calls.append(kwargs)
            return "STATUS_SUCCEEDED"

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.edit_playlist("PL_test", title="T")
        assert result == "success"
        assert calls == [{"title": "T"}]

    async def test_create_playlist_returns_success_with_id(self, youtube_music_service, monkeypatch):
        async def fake_call(func, *_args, **_kwargs):
            return "PL_new_123"

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.create_playlist("My Playlist")
        assert result == ("success", "PL_new_123")

    async def test_create_playlist_returns_server_error_on_non_str(
        self, youtube_music_service, monkeypatch
    ):
        async def fake_call(func, *_args, **_kwargs):
            return {"unexpected": "shape"}

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.create_playlist("My Playlist")
        assert result == ("server_error", "")

    async def test_create_playlist_returns_timeout_on_timeout(self, youtube_music_service, monkeypatch):
        async def fake_call(func, *_args, **_kwargs):
            raise asyncio.TimeoutError("timed out")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.create_playlist("My Playlist")
        assert result == ("timeout", "")

    async def test_create_playlist_returns_auth_expired_on_http_401(
        self, youtube_music_service, monkeypatch
    ):
        from ytmusicapi.exceptions import YTMusicServerError

        async def fake_call(func, *_args, **_kwargs):
            raise YTMusicServerError("Server returned HTTP 401: Unauthorized.\n")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        result = await youtube_music_service.create_playlist("My Playlist")
        assert result == ("auth_expired", "")

    async def test_create_playlist_propagates_unexpected_exceptions(
        self, youtube_music_service, monkeypatch
    ):
        async def fake_call(func, *_args, **_kwargs):
            raise TypeError("programming bug")

        monkeypatch.setattr(youtube_music_service, "_call", fake_call)
        with pytest.raises(TypeError, match="programming bug"):
            await youtube_music_service.create_playlist("My Playlist")


class TestClassifyMutationFailure:
    """A mutation that got no answer in time is not a connectivity failure.

    ``_run`` is ``wait_for(to_thread(...))``: on timeout the thread is not
    cancelled and the server may still apply the change, so a timeout is
    its own kind with its own guidance. Only a read timeout (the request
    may have gone out) counts; failing to connect at all stays "network".
    """

    def test_wait_for_timeout_is_a_timeout(self):
        from paraelio_backend.services.youtube_music import _classify_mutation_failure

        assert _classify_mutation_failure(asyncio.TimeoutError()) == "timeout"

    def test_read_timeout_is_a_timeout(self):
        from paraelio_backend.services.youtube_music import _classify_mutation_failure

        assert _classify_mutation_failure(requests.exceptions.ReadTimeout()) == "timeout"

    def test_connect_timeout_and_connection_error_stay_network(self):
        from paraelio_backend.services.youtube_music import _classify_mutation_failure

        assert _classify_mutation_failure(requests.exceptions.ConnectTimeout()) == "network"
        assert _classify_mutation_failure(requests.exceptions.ConnectionError()) == "network"

    async def test_the_write_can_land_after_the_timeout_was_reported(self, youtube_music_service):
        """The mechanism behind the kind: the thread finishes the write."""
        gate = threading.Event()
        finished = threading.Event()
        mutations: list[str] = []

        def mutation():
            gate.wait(2)
            mutations.append("accepted")
            finished.set()

        with pytest.raises(asyncio.TimeoutError):
            await youtube_music_service._call(mutation, timeout=0.02)
        assert mutations == []
        gate.set()
        await asyncio.to_thread(finished.wait, 2)
        assert mutations == ["accepted"]


class TestMutationFailureSuffix:
    """Task 4.11: cascade sites compose toast text via mutation_failure_suffix."""

    def test_suffix_is_empty_for_success(self):
        from paraelio_backend.services.youtube_music import mutation_failure_suffix

        assert mutation_failure_suffix("success") == ""

    def test_suffix_distinct_per_kind(self):
        """Each non-success kind has a non-empty, distinct suffix so users
        can tell them apart in the UI.
        """
        from paraelio_backend.services.youtube_music import mutation_failure_suffix

        kinds = ("auth_required", "auth_expired", "network", "timeout", "rejected", "server_error")
        suffixes = [mutation_failure_suffix(k) for k in kinds]  # type: ignore[arg-type]
        assert all(s for s in suffixes), "every non-success kind needs text"
        assert len(set(suffixes)) == len(kinds), "suffixes must be distinct"

    def test_auth_suffixes_mention_setup(self):
        """Auth failures must point users at `paraelio-backend setup` so they know how
        to fix it.
        """
        from paraelio_backend.services.youtube_music import mutation_failure_suffix

        assert "setup" in mutation_failure_suffix("auth_required").lower()
        assert "setup" in mutation_failure_suffix("auth_expired").lower()

    def test_timeout_suffix_says_the_change_may_have_gone_through(self):
        """The agreed wording: no claim that the request reached the server,
        no claim that it didn't."""
        from paraelio_backend.services.youtube_music import mutation_failure_suffix

        assert mutation_failure_suffix("timeout") == (
            "No confirmation in time; the change may have gone through. "
            "Reload to check before retrying."
        )

    def test_rejected_suffix_says_to_reload_and_check_access(self):
        from paraelio_backend.services.youtube_music import mutation_failure_suffix

        suffix = mutation_failure_suffix("rejected")
        assert "reload" in suffix
        assert "edit" in suffix


class TestHistory:
    async def test_get_history_returns_none_on_failure(self, youtube_music_service):
        youtube_music_service._music.get_history = MagicMock(side_effect=RuntimeError("boom"))

        # None (not []) so callers can tell an error from a genuinely empty
        # history without relying on shared service state.
        assert await youtube_music_service.get_history() is None

    async def test_get_history_returns_rows_on_success(self, youtube_music_service):
        youtube_music_service._music.get_history = MagicMock(return_value=[{"videoId": "vid123"}])

        assert await youtube_music_service.get_history() == [{"videoId": "vid123"}]

    async def test_get_history_returns_empty_list_for_empty_history(self, youtube_music_service):
        youtube_music_service._music.get_history = MagicMock(return_value=[])

        assert await youtube_music_service.get_history() == []


class TestBrowseFetchers:
    async def test_get_home_returns_none_on_failure(self, youtube_music_service):
        youtube_music_service._music.get_home = MagicMock(side_effect=RuntimeError("boom"))

        # None (not []) so Browse can tell an outage from an account with
        # no recommendations — mirrors get_history.
        assert await youtube_music_service.get_home() is None

    async def test_get_charts_returns_none_on_failure(self, youtube_music_service):
        youtube_music_service._music.get_charts = MagicMock(side_effect=RuntimeError("boom"))

        assert await youtube_music_service.get_charts(country="GB") is None


class TestAddHistoryItem:
    """Piece 2: report TUI plays back to the YT Music account history."""

    async def test_returns_true_on_204(self, youtube_music_service):
        song = {"playbackTracking": {"videostatsPlaybackUrl": {"baseUrl": "u"}}}
        youtube_music_service._music.get_song = MagicMock(return_value=song)
        youtube_music_service._music.add_history_item = MagicMock(return_value=MagicMock(status_code=204))

        ok = await youtube_music_service.add_history_item("vid123")

        assert ok is True
        youtube_music_service._music.get_song.assert_called_once_with("vid123")
        youtube_music_service._music.add_history_item.assert_called_once_with(song)

    async def test_returns_false_on_non_204(self, youtube_music_service):
        youtube_music_service._music.get_song = MagicMock(return_value={"playbackTracking": {}})
        youtube_music_service._music.add_history_item = MagicMock(return_value=MagicMock(status_code=200))

        assert await youtube_music_service.add_history_item("vid123") is False

    async def test_empty_video_id_short_circuits(self, youtube_music_service):
        youtube_music_service._music.get_song = MagicMock()

        assert await youtube_music_service.add_history_item("") is False
        youtube_music_service._music.get_song.assert_not_called()

    async def test_swallows_errors_and_returns_false(self, youtube_music_service):
        youtube_music_service._music.get_song = MagicMock(side_effect=RuntimeError("boom"))

        assert await youtube_music_service.add_history_item("vid123") is False

    async def test_skips_when_playback_tracking_missing(self, youtube_music_service):
        # Unavailable tracks come back without playbackTracking; we must skip
        # explicitly rather than let a KeyError surface from add_history_item.
        youtube_music_service._music.get_song = MagicMock(return_value={"videoDetails": {}})
        youtube_music_service._music.add_history_item = MagicMock()

        assert await youtube_music_service.add_history_item("vid123") is False
        youtube_music_service._music.add_history_item.assert_not_called()

    async def test_returns_false_when_add_raises(self, youtube_music_service):
        song = {"playbackTracking": {"videostatsPlaybackUrl": {"baseUrl": "u"}}}
        youtube_music_service._music.get_song = MagicMock(return_value=song)
        youtube_music_service._music.add_history_item = MagicMock(side_effect=RuntimeError("boom"))

        assert await youtube_music_service.add_history_item("vid123") is False


class TestGetAlbum:
    async def test_tracks_inherit_the_album_cover(self):
        service = make_youtube_music_service()
        cover = [{"url": "http://img/cover"}]
        service._music.get_album = MagicMock(
            return_value={
                "title": "Album",
                "thumbnails": cover,
                "tracks": [{"videoId": "v", "thumbnails": None}],
            }
        )

        result = await service.get_album("MPREb_x")

        assert result["tracks"][0]["thumbnails"] == cover
        service._music.get_album.assert_called_once_with("MPREb_x")

    async def test_failure_returns_empty(self):
        service = make_youtube_music_service()
        service._music.get_album = MagicMock(side_effect=RuntimeError("boom"))

        assert await service.get_album("MPREb_x") == {}


class TestGetArtistAlbums:
    async def test_passes_limit_none_and_returns_list(self):
        service = make_youtube_music_service()
        service._music.get_artist_albums = MagicMock(return_value=[{"title": "A"}])

        result = await service.get_artist_albums("MPAD_x", "params")

        assert result == [{"title": "A"}]
        service._music.get_artist_albums.assert_called_once_with("MPAD_x", "params", limit=None)

    async def test_non_list_result_becomes_empty(self):
        service = make_youtube_music_service()
        service._music.get_artist_albums = MagicMock(return_value=None)

        assert await service.get_artist_albums("MPAD_x", "params") == []

    async def test_failure_returns_empty(self):
        service = make_youtube_music_service()
        service._music.get_artist_albums = MagicMock(side_effect=RuntimeError("boom"))

        assert await service.get_artist_albums("MPAD_x", "params") == []
