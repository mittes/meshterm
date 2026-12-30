"""Test: advert buttons in the header (zero-hop + flood) and the
MeshCoreClient.send_advert wrapper."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from meshcore import EventType

from interface.interface import MeshTerm
from meshcore_client import MeshCoreClient


def notif_text(app):
    notes = list(app._notifications)
    if not notes:
        return ""
    return str(notes[-1].message)


async def test_wrapper():
    """send_advert() forwards the flood flag and maps ERROR -> False."""
    calls = []

    class FakeEvent:
        def __init__(self, type):
            self.type = type

    class FakeCommands:
        async def send_advert(self, flood=False):
            calls.append(flood)
            return FakeEvent(EventType.OK)

    class FakeMc:
        commands = FakeCommands()

    client = MeshCoreClient(port="/dev/null")
    client.connected = True
    client.mc = FakeMc()

    assert await client.send_advert() is True
    assert await client.send_advert(flood=True) is True
    assert calls == [False, True], calls

    # Not connected -> no send, returns False.
    client.connected = False
    assert await client.send_advert() is False
    assert calls == [False, True], calls

    # ERROR event -> False.
    client.connected = True

    class ErrCommands:
        async def send_advert(self, flood=False):
            return FakeEvent(EventType.ERROR)

    client.mc = type("Mc", (), {"commands": ErrCommands()})()
    assert await client.send_advert() is False

    print("OK  send_advert wrapper")


async def test_buttons():
    """Header buttons exist, call the client with the right flag and
    notify the result; a disconnected client is rejected."""
    client = MeshCoreClient(port="/dev/null")
    client.connected = True
    client.mc = object()

    calls = []

    async def fake_send_advert(flood=False):
        calls.append(flood)
        return True

    client.send_advert = fake_send_advert

    async def no_start():
        pass

    async def no_load(*args, **kwargs):
        pass

    client.start = no_start
    client.load_contacts = no_load
    client.load_channels = no_load

    app = MeshTerm(client)
    async with app.run_test() as pilot:
        await pilot.pause()

        assert app.query_one("#Button_advert") is not None
        assert app.query_one("#Button_flood_advert") is not None

        app.query_one("#Button_advert").press()
        await pilot.pause()
        await pilot.pause()
        assert calls == [False], calls
        assert "sent" in notif_text(app), notif_text(app)

        app.query_one("#Button_flood_advert").press()
        await pilot.pause()
        await pilot.pause()
        assert calls == [False, True], calls
        assert "Flood advert sent" in notif_text(app), notif_text(app)

        # Disconnected: no send, error toast.
        client.connected = False
        app.query_one("#Button_advert").press()
        await pilot.pause()
        await pilot.pause()
        assert calls == [False, True], calls
        assert "Not connected" in notif_text(app), notif_text(app)

        # Send failure: error toast.
        client.connected = True

        async def fail_send_advert(flood=False):
            calls.append(flood)
            return False

        client.send_advert = fail_send_advert
        app.query_one("#Button_flood_advert").press()
        await pilot.pause()
        await pilot.pause()
        assert "Failed to send" in notif_text(app), notif_text(app)

    print("OK  advert buttons")


async def main():
    await test_wrapper()
    await test_buttons()
    print("ALL OK — advert buttons and send_advert wrapper")
    sys.exit(0)


asyncio.run(main())
