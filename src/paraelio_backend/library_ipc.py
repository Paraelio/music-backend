"""Library operations exposed through the backend JSON protocol."""

from __future__ import annotations

from typing import Any

from paraelio_backend.ipc import DISCOVERY_COMMANDS
from paraelio_backend.utils.formatting import VALID_VIDEO_ID, enrich_album_tracks


def _required(args: dict[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value


async def _discover(music: Any, command: str, args: dict[str, Any]) -> list[dict]:
    radio = command == "radio"
    limit = args.get("limit", 25 if radio else 3)
    maximum = 100 if radio else 10
    if type(limit) is not int or not 1 <= limit <= maximum:
        raise ValueError(f"limit must be an integer from 1 to {maximum}")
    video_id = _required(args, "video_id") if radio else None
    if video_id is not None and not VALID_VIDEO_ID.fullmatch(video_id):
        raise ValueError("video_id must be a valid YouTube video ID")

    message = "Could not load track radio" if radio else "Could not load home recommendations"
    try:
        if video_id is not None:
            result = await music.get_radio(video_id, limit=limit, raise_errors=True)
        else:
            result = await music.get_home(limit=limit, raise_errors=True)
    except TimeoutError:
        raise
    except Exception:
        # Upstream error text can include request details.
        raise RuntimeError(message) from None
    if not isinstance(result, list):
        raise RuntimeError(message)
    if radio:
        return result[:limit]

    shelves = []
    for shelf in result[:limit]:
        if not isinstance(shelf, dict) or not isinstance(shelf.get("contents"), list):
            continue
        contents = [item for item in shelf["contents"] if isinstance(item, dict)][:20]
        if contents:
            title = shelf.get("title")
            shelves.append({"title": title if isinstance(title, str) else "", "contents": contents})
    return shelves


async def dispatch_library(music: Any, command: str, args: dict[str, Any]) -> Any:
    """Return query results or mutation results, raising on failure."""
    if command in DISCOVERY_COMMANDS:
        return await _discover(music, command, args)
    queries = {
        "library_playlists": "get_library_playlists",
        "library_albums": "get_library_albums",
        "library_artists": "get_library_subscriptions",
        "library_songs": "get_library_songs",
    }
    if command in queries:
        limit = args.get("limit", 25)
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("limit must be a positive integer or null")
        results = await music._call(getattr(music.client, queries[command]), limit=limit)
        return results[:limit] if limit is not None else results
    if command == "playlist":
        item_id = _required(args, "id")
        limit = args.get("limit", 100)
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("limit must be a positive integer or null")
        result = await music._call(music.client.get_playlist, item_id, limit=limit, timeout=110)
        if (
            limit is not None
            and isinstance(result, dict)
            and isinstance(result.get("tracks"), list)
        ):
            result = {**result, "tracks": result["tracks"][:limit]}
        return result
    if command == "album":
        item_id = _required(args, "id")
        result = await music._call(music.client.get_album, item_id)
        return enrich_album_tracks(result)
    if command == "artist":
        item_id = _required(args, "id")
        return await music._call(music.client.get_artist, item_id)
    if command == "search":
        query = _required(args, "query")
        category = args.get("filter")
        if category not in (None, "songs", "videos", "albums", "artists", "playlists"):
            raise ValueError("invalid search filter")
        limit = args.get("limit", 20)
        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be a positive integer")
        results = await music._call(music.client.search, query, filter=category, limit=limit)
        return results[:limit]
    if command == "playlist_create":
        title = _required(args, "title")
        description = args.get("description", "")
        privacy = args.get("privacy", "PRIVATE")
        if not isinstance(description, str) or privacy not in ("PRIVATE", "PUBLIC", "UNLISTED"):
            raise ValueError("invalid description or privacy")
        result, playlist_id = await music.create_playlist(title, description, privacy)
        if result != "success":
            raise RuntimeError(result)
        return {"playlist_id": playlist_id}
    playlist_id = _required(args, "playlist_id")
    if command == "playlist_edit":
        fields = {
            key: args[key] for key in ("title", "description", "privacy_status") if key in args
        }
        if not fields or any(not isinstance(value, str) for value in fields.values()):
            raise ValueError("provide valid playlist fields")
        if "privacy_status" in fields and fields["privacy_status"] not in (
            "PRIVATE",
            "PUBLIC",
            "UNLISTED",
        ):
            raise ValueError("invalid privacy_status")
        result = await music.edit_playlist(playlist_id, **fields)
    elif command == "playlist_delete":
        result = await music.delete_playlist(playlist_id)
    elif command == "playlist_add":
        ids = args.get("video_ids")
        if (
            not isinstance(ids, list)
            or not ids
            or any(not isinstance(x, str) or not x.strip() for x in ids)
        ):
            raise ValueError("video_ids must be a non-empty array of strings")
        duplicates = args.get("duplicates", False)
        if type(duplicates) is not bool:
            raise ValueError("duplicates must be a boolean")
        result = await music.add_playlist_items(playlist_id, ids, duplicates=duplicates)
    elif command == "playlist_remove":
        videos = args.get("videos")
        if not isinstance(videos, list) or not videos:
            raise ValueError("videos must be a non-empty array")
        for video in videos:
            if not isinstance(video, dict):
                raise ValueError("each video must contain videoId and setVideoId")
            _required(video, "videoId")
            _required(video, "setVideoId")
        result = await music.remove_playlist_items(playlist_id, videos)
    else:
        raise ValueError(f"unknown command: {command}")
    if result != "success":
        raise RuntimeError(result)
    return {"result": "success"}
