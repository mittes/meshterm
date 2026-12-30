"""Regression tests for P0.4: awaited mounts, ACK cleanup, tab closing."""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore import EventType
from meshcore.events import Event
from message_listener_stub import with_message_listeners
from textual.app import App, ComposeResult
from textual.widgets import Input, Label, RichLog, TabbedContent, TabPane

from interface.interface import MeshTerm
from screens.Channel_chat import Channel_chat
from screens.Contact_chat import Contact_chat

KEY = "aa" * 32
ok = True


def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL") + " " + name)
    ok = ok and cond


class FakeEvent:
    def __init__(self, type_, payload):
        self.type = type_
        self.payload = payload


def ack_event(code, trip_time=None):
    payload = {} if trip_time is None else {"trip_time": trip_time}
    return Event(EventType.ACK, payload, {"code": code})


class FakeMC:
    class Cmds:
        async def get_channel(self, idx):
            return FakeEvent(EventType.ERROR, {})

    commands = Cmds()

    def get_contact_by_key_prefix(self, prefix):
        return None


@with_message_listeners
class FakeClient:
    def __init__(self):
        self.mc = FakeMC()
        self.connected = True
        self.store = None
        self.channels = {}
        self.contacts = {}
        self.channels_messages = {}
        self.contacts_messages = {}
        self._echo_listeners = []
        self.send_results = []
        self.waits = {}
        self.discarded = []

    def add_echo_listener(self, listener):
        self._echo_listeners.append(listener)

    def remove_echo_listener(self, listener):
        if listener in self._echo_listeners:
            self._echo_listeners.remove(listener)

    def pop_channel_messages(self, idx):
        return self.channels_messages.pop(idx, [])

    def pop_contact_messages(self, prefix):
        return self.contacts_messages.pop(prefix, [])

    async def wait_for_ack(self, code, timeout):
        fut = asyncio.get_event_loop().create_future()
        self.waits[code] = fut
        try:
            return await fut
        except asyncio.CancelledError:
            return None

    def resolve(self, code, event):
        fut = self.waits.pop(code, None)
        if fut is not None and not fut.done():
            fut.set_result(event)

    def discard_ack(self, code):
        self.discarded.append(code)
        fut = self.waits.pop(code, None)
        if fut is not None and not fut.done():
            fut.cancel()

    async def send_message_contact(self, public_key, message):
        if self.send_results:
            return self.send_results.pop(0)
        return (True, None, 0)

    async def start(self):
        pass

    async def disconnect(self, shutdown=False):
        pass


class Host(App):
    CSS_PATH = PROJECT + "/interface/css/chat.tcss"

    def __init__(self, chans, contacts):
        super().__init__()
        self._chans = chans
        self._contacts = contacts

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield RichLog(id="debug_log")
            with TabPane("Chan", id="chan_0"):
                yield self._chans
            with TabPane("Contact", id="contact_aabb"):
                yield self._contacts


class PressEv:
    pass


CHAN = None
CONTACT = None


async def test_mounts_and_ack():
    global CHAN, CONTACT
    client = FakeClient()
    CHAN = Channel_chat(client, 0)
    CONTACT = Contact_chat(client, KEY, "Alice")

    app = Host(CHAN, CONTACT)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()

        # --- Awaited mounts: widgets are in the DOM immediately -----------
        await CHAN.mount_message(Label("Bob: first"), ts=1000)
        check("channel: ts + message mounted immediately", len(CHAN.query("#messages > *")) == 2)
        await CHAN._mount_own_with_echo("own channel", 42)
        check(
            "channel: echo row children mounted immediately",
            len(CHAN.query(".chat_own_text")) == 1
            and len(CHAN.query(".chat_status_ok")) == 1
            and len(CHAN.query(".chat_echo")) == 1,
        )

        await CONTACT.mount_message(Label("Alice: first"), ts=1000)
        check("contact: ts + message mounted immediately", len(CONTACT.query("#messages > *")) == 2)
        client.send_results.append((True, "code1", 200))
        inp = CONTACT.query_one("#input", Input)
        inp.focus()
        inp.value = "hello"
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        check(
            "contact: ack row children mounted immediately",
            len(CONTACT.query(".chat_own_text")) == 1
            and len(CONTACT.query(".chat_status")) == 1
            and len(CONTACT.query(".chat_resend")) == 1,
        )
        button = CONTACT.query_one(".chat_resend")
        check("contact: original ACK pending", "code1" in client.waits)

        # --- Resend cancels old worker and discards its ACK code ----------
        button.styles.display = "block"  # force resend while code1 is pending
        client.send_results.append((True, "code2", 200))
        pev = PressEv()
        pev.button = button
        await CONTACT.resend_message(pev)
        for _ in range(3):
            await pilot.pause()
        check("resend: old ACK code discarded", "code1" in client.discarded)
        check("resend: old task removed", "code1" not in CONTACT._ack_tasks)
        check("resend: new ACK pending", "code2" in client.waits)

        client.resolve("code2", ack_event("code2", trip_time=120))
        for _ in range(5):
            await pilot.pause()
        check("resend: delivered status", CONTACT.query_one(".chat_status").render().plain == "✓")
        check("resend: resend text freed", CONTACT._resend_texts == {})
        check("resend: completed ACK task removed", CONTACT._ack_tasks == {})

        # --- Unmount clears pending ACK state -----------------------------
        client.send_results.append((True, "code3", 200))
        inp.value = "closing"
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        check("unmount prep: code3 pending", "code3" in CONTACT._ack_tasks)
        CONTACT.on_unmount()
        check("unmount: code3 discarded", "code3" in client.discarded)
        check("unmount: ACK state cleared", CONTACT._ack_tasks == {} and CONTACT._resend_texts == {})


class CloseHost(MeshTerm):
    """MeshTerm with relative CSS paths resolved for this test file."""

    CSS_PATH = [
        PROJECT + "/interface/css/" + name
        for name in (
            "base.tcss",
            "interface.tcss",
            "sidebar.tcss",
            "settings.tcss",
            "chat.tcss",
            "repeater.tcss",
            "addContact.tcss",
            "trace.tcss",
        )
    ]


async def test_close_tab():
    client = FakeClient()
    chat = Channel_chat(client, 0)
    app = CloseHost(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        tabs = app.query_one(TabbedContent)
        await tabs.add_pane(TabPane("Chan", chat, id="chan_0"))
        await pilot.pause()
        check("close: pane added", bool(tabs.query("#chan_0")))
        check("close: listener registered", len(client._channel_message_listeners.get(0, [])) == 1)

        await app.action_close_tab("chan_0")
        for _ in range(5):
            await pilot.pause()
        check("close: pane removed without timer delay", not tabs.query("#chan_0"))
        check(
            "close: widget removed from DOM and cleaned up",
            chat.parent is None and client._channel_message_listeners.get(0, []) == [] and client._echo_listeners == [],
        )


asyncio.run(test_mounts_and_ack())
asyncio.run(test_close_tab())
sys.exit(0 if ok else 1)
