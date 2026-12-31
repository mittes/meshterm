"""Regression test: chat tabs keep receiving messages after reconnect,
with a single client-owned message pipeline (no duplicates or loss).
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore import EventType
from textual.app import App, ComposeResult
from textual.widgets import RichLog, TabbedContent, TabPane

from meshcore_client.device import DeviceMixin
from meshcore_client.messages import MessageMixin
from screens.Channel_chat import Channel_chat
from screens.Contact_chat import Contact_chat

KEY = "aa" * 32
PREFIX = KEY[:12].lower()
ok = True


def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL") + " " + name)
    ok = ok and cond


class FakeEvent:
    def __init__(self, type_, payload):
        self.type = type_
        self.payload = payload


class FakeMC:
    def __init__(self):
        class Cmds:
            async def get_channel(self, idx):
                return FakeEvent(EventType.ERROR, {})

        self.commands = Cmds()


class Client(MessageMixin, DeviceMixin):
    """Real message pipeline with a swappable mc, like MeshCoreClient."""

    def __init__(self, mc):
        self.mc = mc
        self.connected = True
        self.store = None
        self.channels = {}
        self.contacts = {}
        self.channels_messages = {}
        self.contacts_messages = {}
        self._channel_message_listeners = {}
        self._contact_message_listeners = {}
        self._contact_update_listeners = {}
        self._echo_listeners = []

    def add_echo_listener(self, listener):
        self._echo_listeners.append(listener)

    def remove_echo_listener(self, listener):
        if listener in self._echo_listeners:
            self._echo_listeners.remove(listener)

    async def chan_msg(self, text, idx=0):
        await self.handle_channel_message(
            FakeEvent(
                EventType.CHANNEL_MSG_RECV,
                {"channel_idx": idx, "text": text, "sender_timestamp": 1},
            )
        )

    async def contact_msg(self, text):
        await self.handle_contact_message(
            FakeEvent(
                EventType.CONTACT_MSG_RECV,
                {"pubkey_prefix": PREFIX, "text": text, "sender_timestamp": 1},
            )
        )


class Host(App):
    CSS_PATH = PROJECT + "/interface/css/chat.tcss"

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield RichLog(id="debug_log")
            with TabPane("Chan", id="chan_0"):
                yield CHAN
            with TabPane("Contact", id="contact_aabb"):
                yield CONTACT


def texts(widget):
    # MentionLabel renders "Name\nbody"; flatten whitespace so checks can
    # match "Name body" regardless of the name/body split.
    return [" ".join(str(lbl.render()).split()) for lbl in widget.query("#messages > *")]


CHAN = None
CONTACT = None


async def test_pipeline_ui():
    global CHAN, CONTACT
    client = Client(FakeMC())
    CHAN = Channel_chat(client, 0)
    CONTACT = Contact_chat(client, KEY, "Alice")

    app = Host()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()
        tabs = app.query_one(TabbedContent)

        # Listeners registered with the client (not directly on mc).
        check("channel listener registered", len(client._channel_message_listeners.get(0, [])) == 1)
        check("contact listener registered", len(client._contact_message_listeners.get(PREFIX, [])) == 1)

        # Active tab: messages arrive once, in order, no duplicates.
        tabs.active = "chan_0"
        await pilot.pause()
        await client.chan_msg("Bob: c1")
        await client.chan_msg("Bob: c2")
        for _ in range(5):
            await pilot.pause()
        # Follow-ups from the same sender hide the name header, so match
        # on the message body alone.
        check(
            "channel active: both rendered once",
            sum("c1" in t for t in texts(CHAN)) == 1 and sum("c2" in t for t in texts(CHAN)) == 1,
        )
        check("channel active: buffer drained", client.pop_channel_messages(0) == [])

        tabs.active = "contact_aabb"
        await pilot.pause()
        await client.contact_msg("d1")
        await client.contact_msg("d2")
        for _ in range(5):
            await pilot.pause()
        check(
            "contact active: both rendered once",
            sum("d1" in t for t in texts(CONTACT)) == 1 and sum("d2" in t for t in texts(CONTACT)) == 1,
        )

        # Hidden tab: messages are buffered and shown when the tab is selected.
        await client.chan_msg("Bob: hidden")
        check("hidden channel: buffered", len(client.channels_messages.get(0, [])) == 1)
        tabs.active = "chan_0"
        await pilot.pause()
        for _ in range(5):
            await pilot.pause()
        check("hidden channel: drained on show", sum("hidden" in t for t in texts(CHAN)) == 1)
        check("hidden channel: buffer empty", client.pop_channel_messages(0) == [])

        # Disconnect -> reconnect with a fresh mc; client listeners are intact.
        client.mc = None
        client.connected = False
        client.mc = FakeMC()
        client.connected = True
        await client.chan_msg("Bob: after reconnect")
        await client.contact_msg("d3")
        for _ in range(5):
            await pilot.pause()
        check("channel: delivered after reconnect", sum("after reconnect" in t for t in texts(CHAN)) == 1)
        tabs.active = "contact_aabb"
        await pilot.pause()
        for _ in range(5):
            await pilot.pause()
        check("contact: delivered after reconnect", sum("d3" in t for t in texts(CONTACT)) == 1)

        CHAN.on_unmount()
        CONTACT.on_unmount()
        check(
            "listeners removed on unmount",
            client._channel_message_listeners.get(0, []) == []
            and client._contact_message_listeners.get(PREFIX, []) == [],
        )


asyncio.run(test_pipeline_ui())
sys.exit(0 if ok else 1)
