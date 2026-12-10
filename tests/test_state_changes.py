"""State revisions support multiple clients and restart detection."""

import asyncio
from unittest.mock import MagicMock

import pytest

from paraelio_backend.state_changes import StateChanges


async def test_waiters_wake_together_on_player_event():
    player = MagicMock()
    changes = StateChanges(player)
    waiters = [asyncio.create_task(changes.wait(0, changes.instance, 1)) for _ in range(2)]
    await asyncio.sleep(0)
    player.on.call_args_list[0].args[1]("payload")
    assert await asyncio.gather(*waiters) == [
        {"instance": changes.instance, "revision": 1},
        {"instance": changes.instance, "revision": 1},
    ]


async def test_old_instance_and_timeout_return_current_revision():
    changes = StateChanges(MagicMock())
    assert await changes.wait(100, "old-instance", 30) == {
        "instance": changes.instance,
        "revision": 0,
    }
    assert await changes.wait(0, changes.instance, 0) == {
        "instance": changes.instance,
        "revision": 0,
    }
    with pytest.raises(ValueError):
        await changes.wait(True, changes.instance, 0)
