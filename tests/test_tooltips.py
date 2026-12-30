"""Snabbtest: tooltips på action-knappar (favorit, spara, radera)."""

import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from message_listener_stub import with_message_listeners
from textual import events
from textual.app import App, ComposeResult
from textual.widgets import Label, RichLog, TabbedContent, TabPane

import screens.Channel_chat as ch
import screens.Contact_chat as cc
from core.storage import Store
from screens.repeater import Repeater, RepeaterDashboard

SECRET = b"\x11" * 16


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
                "channel_secret": SECRET,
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
            1: {"channel_idx": 1, "channel_name": "TestKanalen", "channel_secret": SECRET},
        }
        self.channels_messages = {1: []}
        self.contacts = {}
        self.remembered_passwords = {}
        self.secret = SECRET
        self.public_key = "aa" * 32
        self.name = "Test"

    def set_channel(self, *a, **k):
        pass

    def send_dm(self, *a, **k):
        pass

    def add_echo_listener(self, listener):
        pass

    def remove_echo_listener(self, listener):
        pass


class Host(App):
    CSS_PATH = PROJECT + "/interface/css/chat.tcss"

    def __init__(self, client, widget, pane_id):
        super().__init__()
        self.client = client
        self._widget = widget
        self._pane_id = pane_id

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield RichLog(id="debug_log")
            with TabPane("Test", id=self._pane_id):
                yield self._widget

    async def action_close_tab(self, pane_id: str) -> None:
        pass


async def click(pilot, widget):
    widget.post_message(events.Click(widget, 0, 0, 0, 0, 1, False, False, False))
    await pilot.pause()


async def main():
    tmp = Path(tempfile.mkdtemp(prefix="meshterm-tt-"))
    store = Store(tmp)
    client = FakeClient(store)
    ok = True

    def check(name, cond):
        nonlocal ok
        print(("OK  " if cond else "FAIL") + " " + name)
        ok = ok and cond

    # --- Channel_chat ---
    chat = ch.Channel_chat(client, 1)
    app = Host(client, chat, "channel_1")
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()
        star = chat.query_one("#actionFavorite", Label)
        save = chat.query_one("#actionSaveHistory", Label)
        dele = chat.query_one("#actionDelete", Label)
        check("ch: star tooltip", star.tooltip == "Add to favorites")
        check("ch: save tooltip", "disable" in save.tooltip)
        check("ch: delete tooltip", dele.tooltip == "Delete channel")
        await click(pilot, star)
        check("ch: star tooltip after toggle", star.tooltip == "Remove from favorites")
        await click(pilot, save)
        check("ch: save tooltip after toggle", "enable" in save.tooltip and "disable" not in save.tooltip)

    # --- Contact_chat ---
    chat2 = cc.Contact_chat(client, client.public_key, "Test")
    app2 = Host(client, chat2, "contact_aa")
    async with app2.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()
        star = chat2.query_one("#actionFavorite", Label)
        save = chat2.query_one("#actionSaveHistory", Label)
        check("ct: star tooltip", star.tooltip == "Add to favorites")
        check("ct: save tooltip", "disable" in save.tooltip)
        await click(pilot, star)
        check("ct: star tooltip after toggle", star.tooltip == "Remove from favorites")

    # --- repeater (egen nyckel, men delat store — men ej favoriserad) ---
    rep = Repeater(client, "bb" * 32)
    rep.repeater_name = "Rep"
    rep.permissions = 0
    dashboard = RepeaterDashboard(rep)
    app3 = Host(client, dashboard, "rep_aa")
    async with app3.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        star = app3.query_one("#rep_favorite", Label)
        print("DEBUG rep tooltip:", repr(star.tooltip))
        check("rep: star tooltip", star.tooltip == "Add to favorites")
        await click(pilot, star)
        check("rep: star tooltip after toggle", star.tooltip == "Remove from favorites")

    shutil.rmtree(tmp)
    print("=== " + ("ALL OK" if ok else "FAIL") + " ===")
    sys.exit(0 if ok else 1)


asyncio.run(main())
