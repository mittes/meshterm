"""E2E test: 🗑️ click -> ConfirmDialog -> delete -> tab closed -> sidebar refreshed."""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from message_listener_stub import with_message_listeners
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.widgets import OptionList, RichLog, TabbedContent, TabPane

from interface.sidebar import MeshSidebar
from screens.Channel_chat import Channel_chat
from screens.confirm_dialog import ConfirmDialog


class FakeResponse:
    def __init__(self, payload):
        self.type = "ok"
        self.payload = payload


class FakeCommands:
    async def get_channel(self, idx):
        return FakeResponse(
            {
                "channel_idx": idx,
                "channel_name": "TestKanalen",
                "channel_secret": b"\x01" * 16,
            }
        )


class FakeMC:
    def __init__(self):
        self.commands = FakeCommands()

    def subscribe(self, *args, **kwargs):
        return "fake-subscription"

    def unsubscribe(self, *args, **kwargs):
        return None


@with_message_listeners
class FakeClient:
    def __init__(self):
        self.mc = FakeMC()
        self.store = None
        self.connected = True
        self.channels = {3: {"channel_idx": 3, "channel_name": "TestKanalen"}}
        self.channels_messages = {3: []}
        self.contacts = {}
        self.deleted = []
        self.node_info = {"name": "fake"}
        self.node_bat = {"level": 3000}

    def pop_channel_messages(self, idx):
        return self.channels_messages.pop(idx, [])

    def add_echo_listener(self, listener):
        pass

    def remove_echo_listener(self, listener):
        pass

    async def delete_channel(self, idx):
        if idx == 0:  # mirrors the real client's Public-channel guard
            return False
        self.deleted.append(idx)
        self.channels.pop(idx, None)
        return True

    async def load_contacts(self):
        pass


class TestSidebar(MeshSidebar):
    """Real sidebar, but no startup timers; records explicit renders."""

    def on_mount(self):
        self.render_calls = 0

    async def render_channels(self):
        self.render_calls += 1
        await super().render_channels()


class Host(App):
    CSS_PATH = PROJECT + "/interface/css/chat.tcss"

    def __init__(self, client):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield TestSidebar(self.client)
            with TabbedContent():
                with TabPane("Debug", id="debug"):
                    yield RichLog(id="debug_log")
                with TabPane("Public", id="channel_0"):
                    yield Channel_chat(self.client, 0)
                with TabPane("TestKanalen", id="channel_3"):
                    yield Channel_chat(self.client, 3)

    async def action_close_tab(self, pane_id: str) -> None:
        tabs = self.query_one(TabbedContent)
        self.set_timer(0.05, lambda: tabs.remove_pane(pane_id))


async def main():
    client = FakeClient()
    app = Host(client)
    failures = []

    def check(name, cond):
        print(("PASS" if cond else "FAIL"), name)
        if not cond:
            failures.append(name)

    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.pause()

        sidebar = app.query_one(TestSidebar)
        tabs = app.query_one(TabbedContent)
        tabs.active = "channel_3"  # Debug pane is active by default; channel panes aren't laid out
        await pilot.pause()

        # --- 0. Public channel (idx 0) is protected ---
        tabs.active = "channel_0"
        await pilot.pause()
        await pilot.click("#channel_0 #actionDelete")
        await pilot.pause()
        check("public: no dialog on trash click", not isinstance(app.screen, ConfirmDialog))
        check("public: nothing deleted", client.deleted == [])
        check("public: tab kept", tabs.query("#channel_0"))
        check("public: toast shown", len(app._notifications) > 0)
        tabs.active = "channel_3"
        await pilot.pause()

        # --- 1. Cancel via "Avbryt" ---
        await pilot.click("#channel_3 #actionDelete")
        await pilot.pause()
        check(
            "dialog opens on trash click",
            app.screen.__class__ is ConfirmDialog or isinstance(app.screen, ConfirmDialog),
        )
        await pilot.click("#cancel")
        await pilot.pause()
        check("cancel closes dialog", not isinstance(app.screen, ConfirmDialog))
        check("cancel does not delete", client.deleted == [])
        check("cancel keeps tab", tabs.query("#channel_3"))

        # --- 2. Cancel via escape ---
        await pilot.click("#channel_3 #actionDelete")
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        check("escape closes dialog", not isinstance(app.screen, ConfirmDialog))
        check("escape does not delete", client.deleted == [])

        # --- 3. Confirm ---
        await pilot.click("#channel_3 #actionDelete")
        await pilot.pause()
        await pilot.click("#confirm")
        await pilot.pause()
        await pilot.pause()  # let the 0.05s close-tab timer fire
        check("confirm deletes channel", client.deleted == [3])
        check("tab removed", not tabs.query("#channel_3"))
        check("sidebar refreshed", sidebar.render_calls >= 1)
        check(
            "sidebar list no longer shows channel",
            all(o.id != "channel:3" for o in sidebar.query_one("#channel-list", OptionList).options),
        )

    print("ALL OK" if not failures else f"FAILURES: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
