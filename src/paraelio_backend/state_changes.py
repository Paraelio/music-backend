"""Long-poll notifications for clients observing backend state."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from paraelio_backend.services.player import PlayerEvent


class StateChanges:
    """Track state revisions without retaining an unbounded event history."""

    def __init__(self, player: Any) -> None:
        self.instance = uuid.uuid4().hex
        self.revision = 0
        self._changed = asyncio.Event()
        for event in PlayerEvent:
            player.on(event, self._player_changed)

    def _player_changed(self, *_args: Any) -> None:
        self.publish()

    def publish(self) -> None:
        self.revision += 1
        self._changed.set()
        self._changed = asyncio.Event()

    async def wait(self, after: Any, instance: Any, timeout: Any) -> dict[str, Any]:
        if type(after) is not int or after < 0:
            raise ValueError("after must be a non-negative integer")
        if instance is not None and not isinstance(instance, str):
            raise ValueError("instance must be a string or null")
        if type(timeout) not in (int, float) or not 0 <= timeout <= 30:
            raise ValueError("timeout must be between 0 and 30 seconds")
        if instance == self.instance and after == self.revision and timeout:
            try:
                await asyncio.wait_for(self._changed.wait(), timeout)
            except asyncio.TimeoutError:
                pass
        return {"instance": self.instance, "revision": self.revision}
