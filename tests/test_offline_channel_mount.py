"""Regression test: opening a channel tab before the radio is connected.

Channel_chat.on_mount used to call self.client.mc.commands.get_channel(...)
unconditionally, which raised AttributeError when client.mc was None (the
sidebar allows opening a channel tab immediately at startup).
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore import EventType
from textual.app import App, ComposeResult
from textual.widgets import RichLog, TabbedContent, TabPane

from meshcore_client.messages import MessageMixin
from screens.Channel_chat import Channel_chat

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
    pass


class Client(MessageMixin):
    def __init__(self):
        self.mc = None
        self.connected = False
        self.store = None
        self.channels = {}
        self.channels_messages = {}
        self.contacts_messages = {}
        self._channel_message_listeners = {}
        self._contact_message_listeners = {}
        self._echo_listeners = []

    def add_echo_listener(self, listener):
        self._echo_listeners.append(listener)

    def remove_echo_listener(self, listener):
        if listener in self._echo_listeners:
            self._echo_listeners.remove(listener)


class Host(App):
    CSS_PATH = PROJECT + "/interface/css/chat.tcss"

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield RichLog(id="debug_log")
            with TabPane("Chan", id="chan_0"):
                yield CHAN


CHAN = None


async def test_offline_mount():
    global CHAN
    client = Client()
    CHAN = Channel_chat(client, 0)
    app = Host()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()

        check("app still running offline", app.is_running)
        check("mounted without AttributeError", CHAN.is_mounted)
        check("echo listener registered", len(client._echo_listeners) == 1)
        check("channel message listener registered", len(client._channel_message_listeners.get(0, [])) == 1)
        check("placeholder intact", CHAN.query("#placeholder"))

        # Radio connects later; the client's pipeline delivers to the tab.
        client.mc = FakeMC()
        client.connected = True
        app.query_one(TabbedContent).active = "chan_0"
        await pilot.pause()
        await client.handle_channel_message(
            FakeEvent(
                EventType.CHANNEL_MSG_RECV,
                {"channel_idx": 0, "text": "Bob: hi", "sender_timestamp": 1},
            )
        )
        for _ in range(5):
            await pilot.pause()
        texts = [str(lbl.render()) for lbl in CHAN.query("#messages > *")]
        # channel_message() renders "Name: message" as a MentionLabel with
        # the name and body on separate lines (no colon in rendered text).
        check("message rendered after late connect", any("Bob" in t and "hi" in t for t in texts))

        CHAN.on_unmount()
        check(
            "cleaned up on unmount", client._channel_message_listeners.get(0, []) == [] and client._echo_listeners == []
        )


asyncio.run(test_offline_mount())
sys.exit(0 if ok else 1)
