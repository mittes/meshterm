"""Regression tests for P1: client-owned status listeners.

Verifies that notify() reaches both the legacy on_status callback and all
registered listeners, and that Settings/sidebar react to status notifications
instead of polling client.connected.
"""
import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual.widgets import Input, OptionList

from interface import MeshTerm
from interface_modules.sidebar import MeshSidebar
from meshcore_client import MeshCoreClient
from screens.Settings import Settings as SettingsScreen

ok = True


def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL") + " " + name)
    ok = ok and cond


class QuietClient(MeshCoreClient):
    """Real listener/notify implementation without radio I/O."""

    def __init__(self):
        super().__init__(port="/dev/null")
        self.settings_reply = {}

    async def start(self):
        pass

    async def disconnect(self, shutdown=False):
        pass

    async def get_current_settings(self):
        return self.settings_reply


async def test_registry():
    client = QuietClient()
    seen_legacy = []
    seen_a = []
    seen_b = []
    client.on_status = lambda s, m: seen_legacy.append((s, m))
    def a(s, m):
        seen_a.append((s, m))

    def b(s, m):
        seen_b.append((s, m))
    client.add_status_listener(a)
    client.add_status_listener(a)  # duplicate ignored
    client.add_status_listener(b)

    client.notify("connecting", "Connecting...")
    check("legacy on_status called", seen_legacy == [("connecting", "Connecting...")])
    check("listeners called once each", len(seen_a) == 1 and len(seen_b) == 1)
    check("listeners ordered", seen_a == seen_b == seen_legacy)

    client.remove_status_listener(a)
    client.notify("connected", "Radio connected")
    check("removed listener not called", len(seen_a) == 1 and len(seen_b) == 2)
    check("legacy callback still called", len(seen_legacy) == 2)
    client.remove_status_listener(b)
    client.notify("disconnected", "Bye")
    check("no listeners left", client._status_listeners == [] and len(seen_legacy) == 3)


async def test_ui_status_reaction():
    client = QuietClient()
    client.channels = {1: {"channel_idx": 1, "channel_name": "First"}}
    client.contacts = {}
    client.channels_messages = {}
    client.contacts_messages = {}

    app = MeshTerm(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        sidebar = app.query_one(MeshSidebar)
        sidebar_cb = sidebar._on_status
        check("sidebar registered listener", sidebar_cb in client._status_listeners)
        check("sidebar initial render",
              "channel:1" in [o.id for o in app.query_one("#channel-list", OptionList).options])

        # Late channel arrives with the connect notification: sidebar must
        # refresh immediately (no 3 s polling wait).
        client.channels[2] = {"channel_idx": 2, "channel_name": "Second"}
        client.notify("connected", "Radio connected")
        for _ in range(5):
            await pilot.pause()
        check("sidebar refreshed on connected",
              "channel:2" in [o.id for o in app.query_one("#channel-list", OptionList).options])

        # Open Settings while disconnected; pre-fill must be driven by status,
        # not by a polling loop.
        app.query_one("#Button_settings").press()
        await pilot.pause()
        await pilot.pause()
        settings = app.query_one(SettingsScreen)
        settings_cb = settings._on_status
        check("settings registered listener", settings_cb in client._status_listeners)
        check("no radio_settings polling worker",
              not any(w.group == "radio_settings" for w in app.workers))
        check("region scope empty while disconnected",
              settings.query_one("#region_scope", Input).value == "")

        client.settings_reply = {"flood_scope": "EU", "path_hash": 1}
        client.connected = True
        client.notify("connected", "Radio connected")
        for _ in range(200):
            await pilot.pause()
            if settings.query_one("#region_scope", Input).value == "EU":
                break
            await asyncio.sleep(0.01)
        check("settings pre-filled from status notification",
              settings.query_one("#region_scope", Input).value == "EU")

        await app.action_close_tab("settings")
        for _ in range(5):
            await pilot.pause()
        check("settings listener removed on unmount",
              settings_cb not in client._status_listeners)

    check("sidebar listener removed on app exit", sidebar_cb not in client._status_listeners)


asyncio.run(test_registry())
asyncio.run(test_ui_status_reaction())
sys.exit(0 if ok else 1)
