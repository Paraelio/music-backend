"""Library operations exposed through the backend JSON protocol."""

from __future__ import annotations

from typing import Any


def _required(args: dict[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value


async def dispatch_library(music: Any, command: str, args: dict[str, Any]) -> Any:
    """Return query results or mutation results, raising on failure."""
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
    if command in {"album", "artist"}:
        item_id = _required(args, "id")
        return await music._call(getattr(music.client, f"get_{command}"), item_id)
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
