"""Shared test fixtures for paraelio-backend."""

import asyncio
import os
import threading
import uuid
import weakref
from unittest.mock import MagicMock

import pytest


def make_youtube_music_service(**overrides):
    """Construct a ``YouTubeMusicService`` bypassing ``__init__`` for tests.

    Mirrors the real ``YouTubeMusicService.__init__`` attribute shape (real
    ``threading.Lock`` / ``asyncio.Lock`` / set ``asyncio.Event``s, a fake
    ``_music`` client) so unit tests don't hand-roll the boilerplate. Pass
    keyword ``overrides`` to deviate a single attribute, e.g.
    ``make_youtube_music_service(_music=None)`` to exercise the lazy client path.
    """
    from paraelio_backend.services.youtube_music import YouTubeMusicService

    svc = YouTubeMusicService.__new__(YouTubeMusicService)
    svc._auth_path = MagicMock()
    svc._auth_manager = None
    svc._user = None
    svc._on_auth_refresh = None
    svc._music = MagicMock(name="fake-music-client")
    svc._consecutive_api_failures = 0
    svc._client_init_lock = threading.Lock()
    svc._auth_refresh_lock = asyncio.Lock()
    svc._renewal_retry_after = 0.0
    svc._order_lock = asyncio.Lock()
    svc._no_patch = asyncio.Event()
    svc._no_patch.set()
    svc._inflight = 0
    svc._no_inflight = asyncio.Event()
    svc._no_inflight.set()
    svc._last_discovery_source = 0
    svc._last_chart_shelf = 0
    svc.last_added_set_video_ids = {}
    svc._client_identities = weakref.WeakKeyDictionary()
    for name, value in overrides.items():
        setattr(svc, name, value)
    svc._client_generation = svc.session_generation
    return svc


@pytest.fixture
def youtube_music_service():
    """A ``YouTubeMusicService`` with a fake client (bypasses ``__init__``)."""
    return make_youtube_music_service()


@pytest.fixture
def tmp_path(tmp_path_factory):
    """Return a private temporary directory.

    Windows storage validation rejects inherited or broad DACLs, so each test
    root is created with the same private-storage helper the application uses.
    POSIX keeps pytest's standard temporary directory factory.
    """
    if os.name != "nt":
        return tmp_path_factory.mktemp("test")
    from paraelio_backend.file_security import ensure_private_directory

    path = tmp_path_factory.getbasetemp() / f"case-{uuid.uuid4().hex}"
    ensure_private_directory(path)
    return path


@pytest.fixture
def tmp_config_dir(tmp_path):
    """Create a temporary private config directory."""
    from paraelio_backend.file_security import ensure_private_directory

    config_dir = tmp_path / "config"
    ensure_private_directory(config_dir)
    return config_dir


@pytest.fixture
def tmp_cache_dir(tmp_path):
    """Create a temporary private cache directory."""
    from paraelio_backend.file_security import ensure_private_directory

    cache_dir = tmp_path / "cache"
    ensure_private_directory(cache_dir)
    return cache_dir


def _make_track(
    video_id: str = "dQw4w9WgXcQ",
    title: str = "Never Gonna Give You Up",
    artist: str = "Rick Astley",
    duration: int = 213,
    album: str = "Whenever You Need Somebody",
) -> dict:
    return {
        "video_id": video_id,
        "title": title,
        "artist": artist,
        "artists": [{"name": artist, "id": "UC-9-kyTW8ZkZNDHQJ6FgpwQ"}],
        "album": album,
        "album_id": "MPREb_gTFcFi8OrIc",
        "duration": duration,
        "thumbnail_url": f"https://lh3.googleusercontent.com/video_id={video_id}",
        "is_video": False,
    }


@pytest.fixture
def sample_track() -> dict:
    return _make_track()


@pytest.fixture
def sample_tracks() -> list[dict]:
    return [
        _make_track("vid_01", "Track One", "Artist A", 180),
        _make_track("vid_02", "Track Two", "Artist B", 240),
        _make_track("vid_03", "Track Three", "Artist C", 120),
        _make_track("vid_04", "Track Four", "Artist D", 300),
        _make_track("vid_05", "Track Five", "Artist E", 200),
    ]


@pytest.fixture
def queue_manager():
    from paraelio_backend.services.queue import QueueManager

    return QueueManager()
