"""Test: every message uses the bubble style; mentions of our display
name are highlighted in the message text itself; consecutive messages
from the same sender stack flush (no gap) until someone else posts."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from textual.app import App, ComposeResult
from textual.widgets import RichLog, TabbedContent, TabPane

from screens.chat.channel import Channel_chat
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
    def __init__(self, history, chan_buffered, contact_buffered):
        self.node_info = {"name": NAME}
        self.store = Store(history)
        self.mc = None
        self.connected = False
        self._echo_listeners = []
        self._channel_message_listeners = {}
        self._contact_message_listeners = {}
        self._chan_buffered = chan_buffered
        self._contact_buffered = contact_buffered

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
        return self._chan_buffered

    def pop_contact_messages(self, prefix):
        return self._contact_buffered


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
    chan_buffered = [
        {"text": f"Bob: @{NAME.lower()} hi", "sender_timestamp": 4, "path_len": 3, "scope": "#EU"},
        {"text": "Bob: hej again", "sender_timestamp": 5, "path_len": 2},
    ]
    # Contact messages carry no "Name:" prefix — the pane adds the bold
    # contact-name header itself.
    contact_buffered = [
        {"text": "hej again", "sender_timestamp": 5},
        {"text": "till", "sender_timestamp": 6},
    ]
    client = Client(history, chan_buffered, contact_buffered)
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

        def content_text(widget):
            content = widget.content
            return content.plain if hasattr(content, "plain") else str(content)

        def mention_ranges(widget):
            """Spans styled as a mention (our display name in the text)."""
            spans = getattr(widget.content, "spans", [])
            return [(s.start, s.end) for s in spans if "39FF14" in str(s.style)]

        def bubbles(pane):
            return [w for w in pane.query("#messages > *") if "chat_ts" not in w.classes]

        # Every message gets the bubble style; own messages keep chat_own.
        chan_labels = bubbles(CHAN)
        contact_labels = bubbles(CONTACT)
        for labels in (chan_labels, contact_labels):
            assert labels and all("chat_msg" in w.classes or "chat_own" in w.classes for w in labels)
            assert sum("chat_own" in w.classes for w in labels) == 1

        # Consecutive same-sender messages stack flush (chat_compact),
        # any message from another sender (or a timestamp header) in
        # between keeps the normal gap. Check every neighbor pair in the
        # DOM directly.
        for pane in (CHAN, CONTACT):
            rows = [w for w in pane.query("#messages > *")]
            prev = None
            for w in rows:
                prev_sender = getattr(prev, "sender", None)
                same = prev_sender is not None and prev_sender == getattr(w, "sender", None)
                if same and "chat_ts" not in w.classes:
                    assert "chat_compact" in w.classes, (pane, w)
                elif "chat_compact" in w.classes:
                    raise AssertionError((pane, w))
                prev = w
        # The sender name is only shown above the first message of a group:
        # in the channel pane the first buffered Bob keeps its header (with
        # the hop count in parentheses), the compacted follow-up has none.
        assert "Bob (3) (#EU)" in content_text(chan_labels[-2]), content_text(chan_labels[-2])
        assert "chat_compact" in chan_labels[-1].classes
        assert "Bob" not in content_text(chan_labels[-1]), content_text(chan_labels[-1])

        # Inbound messages containing our display name (any case) highlight
        # exactly the name in the text; others have no highlight.
        for widget in [*chan_labels, *contact_labels]:
            if "chat_own" in widget.classes:
                assert not mention_ranges(widget)
                continue
            text = content_text(widget).lower()
            if NAME.lower() in text:
                ranges = mention_ranges(widget)
                assert len(ranges) == 1, content_text(widget)
                start, end = ranges[0]
                assert content_text(widget)[start:end].lower() == NAME.lower()
            else:
                assert not mention_ranges(widget)

        print("ALL OK — bubble style + display-name mention highlighting")


asyncio.run(main())
