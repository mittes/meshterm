"""Test: inbound messages containing our display name get marked."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from textual.app import App, ComposeResult
from textual.widgets import RichLog, TabbedContent, TabPane

from screens.chat.channel import Channel_chat
from screens.chat.common import ChatPane
from screens.chat.contact import Contact_chat

NAME = "DK-2880-Holle"
KEY = "aa" * 32


class Store:
    def __init__(self, messages):
        self.messages = messages

    def load_history(self, kind, key):
        return self.messages

    def is_favorite(self, kind, key):
        return False

    def history_enabled(self, kind, key):
        return True

    def channel_scope(self, kind, key):
        return ""


class Client:
    def __init__(self, history, buffered):
        self.node_info = {"name": NAME}
        self.store = Store(history)
        self.mc = None
        self.connected = False
        self._echo_listeners = []
        self._channel_message_listeners = {}
        self._contact_message_listeners = {}
        self._buffered = buffered

    def add_echo_listener(self, listener):
        pass

    def remove_echo_listener(self, listener):
        pass

    def add_channel_message_listener(self, idx, cb):
        pass

    def remove_channel_message_listener(self, idx, cb):
        pass

    def add_contact_message_listener(self, prefix, cb):
        pass

    def remove_contact_message_listener(self, prefix, cb):
        pass

    def add_contact_update_listener(self, prefix, cb):
        pass

    def remove_contact_update_listener(self, prefix, cb):
        pass

    def get_contact_by_key_prefix(self, key):
        return None

    def pop_channel_messages(self, idx):
        return self._buffered

    def pop_contact_messages(self, prefix):
        return self._buffered


class Host(App):
    CSS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "interface", "css", "chat.tcss")

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield RichLog(id="debug_log")
            with TabPane("Chan", id="chan_0"):
                yield CHAN
            with TabPane("Contact", id="contact_0"):
                yield CONTACT


async def main():
    global CHAN, CONTACT
    history = [
        {"ts": 1, "dir": "out", "text": f"@{NAME} hello"},  # own message: not marked
        {"ts": 2, "dir": "in", "text": f"HAL: @[{NAME}] Modtaget"},
        {"ts": 3, "dir": "in", "text": "Ann: hello there"},
    ]
    buffered = [{"text": f"Bob: @{NAME.lower()} hi", "sender_timestamp": 4}]
    client = Client(history, buffered)
    CHAN = Channel_chat(client, 0)
    CONTACT = Contact_chat(client, KEY, "Bob")

    # The channel pane only loads history when connected (mc set); drive it
    # directly here since the fake client is offline.
    CHAN.channel_info["channel_secret"] = bytes(range(32))

    app = Host()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await CHAN._load_history()
        await CHAN._drain_buffered()
        await CONTACT._drain_buffered()
        await pilot.pause()

        pane = ChatPane()
        pane.client = client
        assert pane._mention_classes("Nothing here") == ""
        assert pane._mention_classes(f"Hi @[{NAME}]") == "chat_mention"
        assert pane._mention_classes(f"hi @[{NAME.lower()}]") == "chat_mention"

        chan_labels = list(CHAN.query("#messages > *"))
        assert sum("chat_mention" in w.classes for w in chan_labels) == 2
        assert not any("chat_mention" in w.classes and "chat_own" in w.classes for w in chan_labels)

        contact_labels = list(CONTACT.query("#messages > *"))
        assert sum("chat_mention" in w.classes for w in contact_labels) == 2
        assert not any("chat_mention" in w.classes and "chat_own" in w.classes for w in contact_labels)

    print("ALL OK — display-name mention highlighting")


asyncio.run(main())
