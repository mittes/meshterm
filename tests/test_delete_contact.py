"""Test: radera-knappar för kontakt och repeater (client + UI-flöden)."""

import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore import EventType
from message_listener_stub import with_message_listeners
from textual import events
from textual.app import App, ComposeResult
from textual.widgets import Label, RichLog, TabbedContent, TabPane

import screens.Contact_chat as cc
from core.storage import KIND_CONTACT, Store
from meshcore_client import MeshCoreClient
from screens.repeater import Repeater, RepeaterDashboard

KEY = "aa" * 32
PREFIX = KEY[:12].lower()
REP_KEY = "bb" * 32
REP_PREFIX = REP_KEY[:12].lower()

ok = True


def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL") + " " + name)
    ok = ok and cond


# ---------------------------------------------------------------- Part A
# Enhets test av MeshCoreClient.delete_contact med fejk-meshcore.


class FakeEvent:
    def __init__(self, type_, payload=None):
        self.type = type_
        self.payload = payload


class FakeCommands:
    def __init__(self, book, result_type=EventType.OK):
        self.book = book
        self.result_type = result_type
        self.removed = []

    async def remove_contact(self, key):
        self.removed.append(key)
        return FakeEvent(self.result_type)

    async def get_contacts(self):
        return FakeEvent(EventType.OK, self.book)


class FakeMC:
    def __init__(self, commands):
        self.commands = commands


def make_client(book, result_type=EventType.OK, connected=True):
    c = MeshCoreClient()
    c.mc = FakeMC(FakeCommands(book, result_type))
    c.connected = connected
    c.contacts = {PREFIX: {"public_key": KEY, "adv_name": "Test"}}
    c.contacts_messages = {PREFIX: [{"text": "glob"}]}
    return c


async def test_client_unit():
    book_after = {}

    # Lyckad radering
    c = make_client(book_after)
    res = await c.delete_contact(KEY)
    check("client: delete returns True", res is True)
    check(
        "client: remove_contact got full 32-byte key",
        c.mc.commands.removed == [bytes.fromhex(KEY)],
    )
    check("client: buffered messages dropped", c.contacts_messages == {})
    check("client: book reloaded from device", c.contacts == {})

    # Okänd nyckel → False, inget skickat
    c2 = make_client(book_after)
    res = await c2.delete_contact("cc" * 32)
    check("client: unknown key returns False", res is False)
    check("client: unknown key sends nothing", c2.mc.commands.removed == [])

    # Ej ansluten → False
    c3 = make_client(book_after, connected=False)
    res = await c3.delete_contact(KEY)
    check("client: not connected returns False", res is False)
    check("client: not connected sends nothing", c3.mc.commands.removed == [])

    # Fel-svar från firmware → False
    c4 = make_client(book_after, result_type=EventType.ERROR)
    res = await c4.delete_contact(KEY)
    check("client: ERROR response returns False", res is False)
    check("client: ERROR keeps buffered messages", PREFIX in c4.contacts_messages)


# ---------------------------------------------------------------- Part B
# UI-flöden: Contact_chat och RepeaterDashboard.


@with_message_listeners
class FakeClient:
    def __init__(self, store):
        self.store = store
        self.mc = None
        self.connected = True
        self.contacts = {}
        self.remembered_passwords = {}
        self.deleted = []

    async def delete_contact(self, public_key_hex):
        self.deleted.append(public_key_hex)
        return True


class Host(App):
    CSS_PATH = PROJECT + "/interface/css/chat.tcss"

    def __init__(self, client, widget, pane_id, dialog_result):
        super().__init__()
        self.client = client
        self._widget = widget
        self._pane_id = pane_id
        self._dialog_result = dialog_result
        self.closed_tabs = []

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield RichLog(id="debug_log")
            with TabPane("Test", id=self._pane_id):
                yield self._widget

    async def push_screen_wait(self, screen):
        return self._dialog_result

    async def action_close_tab(self, pane_id: str) -> None:
        self.closed_tabs.append(pane_id)


async def click(pilot, widget):
    widget.post_message(events.Click(widget, 0, 0, 0, 0, 1, False, False, False))
    await pilot.pause()
    await pilot.pause()
    await pilot.pause()


def seed(store, key):
    store.append_history(KIND_CONTACT, key, [{"ts": 1, "dir": "in", "text": "hej"}])
    store.toggle_favorite(KIND_CONTACT, key)


async def test_contact_chat_ui(tmp):
    store = Store(tmp)
    client = FakeClient(store)
    seed(store, PREFIX)

    chat = cc.Contact_chat(client, KEY, "Test")
    app = Host(client, chat, "contact_aa", (True, True))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()
        dele = chat.query_one("#actionDelete", Label)
        check("ct: delete button exists", dele is not None)
        check("ct: delete tooltip", dele.tooltip == "Delete contact")
        await click(pilot, dele)
        check("ct: client.delete_contact called", client.deleted == [KEY])
        check("ct: history deleted", store.load_history(KIND_CONTACT, PREFIX) == [])
        check("ct: favorite removed", not store.is_favorite(KIND_CONTACT, PREFIX))
        check("ct: tab closed", app.closed_tabs == ["contact_aa"])

    # Avbryt-dialogen → inget raderas
    store2 = Store(tmp)
    client2 = FakeClient(store2)
    seed(store2, PREFIX)
    chat2 = cc.Contact_chat(client2, KEY, "Test")
    app2 = Host(client2, chat2, "contact_aa", False)
    async with app2.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()
        await click(pilot, chat2.query_one("#actionDelete", Label))
        check("ct cancel: nothing deleted", client2.deleted == [])
        check("ct cancel: history kept", len(store2.load_history(KIND_CONTACT, PREFIX)) == 1)
        check("ct cancel: favorite kept", store2.is_favorite(KIND_CONTACT, PREFIX))
        check("ct cancel: tab stays open", app2.closed_tabs == [])


async def test_repeater_ui(tmp):
    store = Store(tmp)
    client = FakeClient(store)
    client.remembered_passwords[REP_KEY] = "hemligt"
    seed(store, REP_PREFIX)

    rep = Repeater(client, REP_KEY)
    rep.repeater_name = "Rep"
    rep.permissions = 0
    dashboard = RepeaterDashboard(rep)
    app = Host(client, dashboard, "repeater_bb", (True, True))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()
        dele = app.query_one("#rep_delete", Label)
        check("rep: delete button exists", dele is not None)
        check("rep: delete tooltip", dele.tooltip == "Delete repeater")
        await click(pilot, dele)
        check("rep: client.delete_contact called", client.deleted == [REP_KEY])
        check("rep: history deleted", store.load_history(KIND_CONTACT, REP_PREFIX) == [])
        check("rep: favorite removed", not store.is_favorite(KIND_CONTACT, REP_PREFIX))
        check("rep: password forgotten", client.remembered_passwords == {})
        check("rep: tab closed", app.closed_tabs == [f"repeater_{REP_KEY}"])

    # Avbryt → allt finns kvar
    store2 = Store(tmp)
    client2 = FakeClient(store2)
    client2.remembered_passwords[REP_KEY] = "hemligt"
    seed(store2, REP_PREFIX)
    rep2 = Repeater(client2, REP_KEY)
    rep2.repeater_name = "Rep"
    rep2.permissions = 0
    dashboard2 = RepeaterDashboard(rep2)
    app2 = Host(client2, dashboard2, "repeater_bb", (False, False))
    async with app2.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()
        await click(pilot, app2.query_one("#rep_delete", Label))
        check("rep cancel: nothing deleted", client2.deleted == [])
        check("rep cancel: password kept", client2.remembered_passwords == {REP_KEY: "hemligt"})
        check("rep cancel: tab stays open", app2.closed_tabs == [])


async def main():
    await test_client_unit()

    tmp = Path(tempfile.mkdtemp(prefix="meshterm-dc-"))
    try:
        await test_contact_chat_ui(tmp)
        await test_repeater_ui(tmp)
    finally:
        shutil.rmtree(tmp)

    print("=== " + ("ALL OK" if ok else "FAIL") + " ===")
    sys.exit(0 if ok else 1)


asyncio.run(main())
