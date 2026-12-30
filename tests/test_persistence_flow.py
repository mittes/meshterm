"""E2E test: favorites + message history persist across app restarts.

Covers:
  - ★ toggle writes favorites.json, sidebar shows "★ name"
  - 💾 toggle writes settings, label flips ON/OFF
  - history appended + flushed lands in messages/ch_<fp>.json
  - restart with a fresh Store: star, history messages and toggle state restored
  - delete WITHOUT checkbox keeps history; delete WITH checkbox wipes it
"""

import asyncio
import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from message_listener_stub import with_message_listeners
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.widgets import Checkbox, Label, OptionList, RichLog, TabbedContent, TabPane

from core.storage import KIND_CHANNEL, Store, channel_fingerprint
from interface.sidebar import MeshSidebar
from screens.Channel_chat import Channel_chat

SECRET_3 = b"\x01" * 16
SECRET_4 = b"\x02" * 16
FP_3 = channel_fingerprint(SECRET_3)
FP_4 = channel_fingerprint(SECRET_4)


class FakeResponse:
    def __init__(self, payload):
        self.type = "ok"
        self.payload = payload


class FakeCommands:
    async def get_channel(self, idx):
        secret = {3: SECRET_3, 4: SECRET_4}.get(idx, b"")
        return FakeResponse(
            {
                "channel_idx": idx,
                "channel_name": {3: "TestKanalen", 4: "Annat"}.get(idx, "X"),
                "channel_secret": secret,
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
    def __init__(self, store):
        self.mc = FakeMC()
        self.store = store
        self.connected = True
        self.channels = {
            3: {"channel_idx": 3, "channel_name": "TestKanalen", "channel_secret": SECRET_3},
            4: {"channel_idx": 4, "channel_name": "Annat", "channel_secret": SECRET_4},
        }
        self.channels_messages = {3: [], 4: []}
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
                with TabPane("TestKanalen", id="channel_3"):
                    yield Channel_chat(self.client, 3)
                with TabPane("Annat", id="channel_4"):
                    yield Channel_chat(self.client, 4)

    async def action_close_tab(self, pane_id: str) -> None:
        tabs = self.query_one(TabbedContent)
        self.set_timer(0.05, lambda: tabs.remove_pane(pane_id))


def label_texts(widget) -> list[str]:
    """Plain text of every Label directly inside a messages container."""
    return [str(lbl.render()) for lbl in widget.query(Label)]


async def main():
    data_dir = Path(tempfile.mkdtemp(prefix="meshterm-e2e-"))
    atexit.register(shutil.rmtree, data_dir, ignore_errors=True)
    failures = []

    def check(name, cond):
        print(("PASS" if cond else "FAIL"), name)
        if not cond:
            failures.append(name)

    # ---- Phase 1: first run --------------------------------------------
    store = Store(data_dir)
    client = FakeClient(store)
    app = Host(client)

    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.pause()
        tabs = app.query_one(TabbedContent)
        tabs.active = "channel_3"
        await pilot.pause()

        # --- 1. Favorite toggle ---
        check("star starts empty", str(app.query_one("#channel_3 #actionFavorite").render()) == "☆")
        await pilot.click("#channel_3 #actionFavorite")
        await pilot.pause()
        check("star becomes ★", str(app.query_one("#channel_3 #actionFavorite").render()) == "★")
        check("store marks favorite", store.is_favorite(KIND_CHANNEL, FP_3))
        fav_file = json.loads((data_dir / "favorites.json").read_text())
        check("favorites.json on disk", FP_3 in fav_file["channel"])

        # --- 2. Sidebar shows the star ---
        sidebar = app.query_one(TestSidebar)
        await sidebar.render_channels()
        await pilot.pause()
        names = [str(o.prompt) for o in sidebar.query_one("#channel-list", OptionList).options]
        check("sidebar shows ★ TestKanalen", any("★" in n and "TestKanalen" in n for n in names))

        # --- 3. Save-history toggle ---
        check("save toggle starts ON", "ON" in str(app.query_one("#channel_3 #actionSaveHistory").render()))
        await pilot.click("#channel_3 #actionSaveHistory")
        await pilot.pause()
        check("save toggle becomes OFF", "OFF" in str(app.query_one("#channel_3 #actionSaveHistory").render()))
        check("store disables history", not store.history_enabled(KIND_CHANNEL, FP_3))
        settings = json.loads((data_dir / "settings.json").read_text())
        check("setting persisted", settings.get(f"history_enabled:{KIND_CHANNEL}:{FP_3}") is False)
        # turn it back on so phase 2 can save
        await pilot.click("#channel_3 #actionSaveHistory")
        await pilot.pause()
        check("save toggle back to ON", "ON" in str(app.query_one("#channel_3 #actionSaveHistory").render()))

        # --- 4. History appended (as the client hooks would) + flushed ---
        store.append_history(
            KIND_CHANNEL,
            FP_3,
            [
                {"ts": 1000, "dir": "in", "text": "Hej från phase 1"},
                {"ts": 1001, "dir": "out", "text": "Svar från phase 1"},
            ],
        )
        store.flush_history()
        hist_file = data_dir / "messages" / f"ch_{FP_3}.json"
        check("history file written", hist_file.exists())
        msgs = json.loads(hist_file.read_text())["messages"]
        check("history file has 2 msgs", len(msgs) == 2)

        # --- 5. Negative: channel 4 gets history + favorite, deleted WITHOUT checkbox ---
        store.append_history(KIND_CHANNEL, FP_4, [{"ts": 2000, "dir": "in", "text": "Behåll mig"}])
        store.flush_history()
        store.toggle_favorite(KIND_CHANNEL, FP_4)
        tabs.active = "channel_4"
        await pilot.pause()
        await pilot.click("#channel_4 #actionDelete")
        await pilot.pause()
        check("dialog has checkbox", app.screen.query("#confirm-checkbox"))
        await pilot.click("#confirm")  # leave checkbox unchecked
        await pilot.pause()
        await pilot.pause()
        check("channel 4 deleted", 4 in client.deleted)
        check("channel 4 history kept", (data_dir / "messages" / f"ch_{FP_4}.json").exists())
        check("channel 4 favorite kept", store.is_favorite(KIND_CHANNEL, FP_4))

    # ---- Phase 2: restart with a fresh Store ----------------------------
    store2 = Store(data_dir)
    client2 = FakeClient(store2)
    app2 = Host(client2)

    async with app2.run_test() as pilot:
        await pilot.pause()
        await pilot.pause()
        tabs = app2.query_one(TabbedContent)
        tabs.active = "channel_3"
        await pilot.pause()
        await pilot.pause()

        check("favorite restored", str(app2.query_one("#channel_3 #actionFavorite").render()) == "★")
        check("save toggle restored ON", "ON" in str(app2.query_one("#channel_3 #actionSaveHistory").render()))

        texts = label_texts(app2.query_one("#channel_3 #messages"))
        check("history msg 1 restored", any("Hej från phase 1" in t for t in texts))
        check("history msg 2 restored", any("Svar från phase 1" in t for t in texts))
        own = [
            lbl
            for lbl in app2.query_one("#channel_3 #messages").query(Label)
            if "chat_own" in lbl.classes and "Svar från phase 1" in str(lbl.render())
        ]
        check("own msg keeps chat_own class", len(own) == 1)

        # --- 6. Delete WITH checkbox wipes history + favorite ---
        await pilot.click("#channel_3 #actionDelete")
        await pilot.pause()
        await pilot.click("#confirm-checkbox")
        await pilot.pause()
        check("checkbox checked", app2.screen.query_one("#confirm-checkbox", Checkbox).value)
        await pilot.click("#confirm")
        await pilot.pause()
        await pilot.pause()
        check("channel 3 deleted", 3 in client2.deleted)
        check("tab closed", not tabs.query("#channel_3"))
        check("history file removed", not (data_dir / "messages" / f"ch_{FP_3}.json").exists())
        check("favorite removed", not store2.is_favorite(KIND_CHANNEL, FP_3))
        check("channel 4 history still there", (data_dir / "messages" / f"ch_{FP_4}.json").exists())

    print("ALL OK" if not failures else f"FAILURES: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
