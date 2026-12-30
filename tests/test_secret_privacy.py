"""Regression tests for P1 privacy: hidden channel secret and private-key toast."""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from message_listener_stub import with_message_listeners
from textual import events
from textual.app import App, ComposeResult
from textual.widgets import Button, Label, RichLog, TabbedContent, TabPane

from screens.Channel_chat import Channel_chat
from screens.Settings import Settings

SECRET = b"\x11" * 16
SECRET_HEX = SECRET.hex()
PRIV_KEY = "ab" * 64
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
    class Cmds:
        async def get_channel(self, idx):
            return FakeEvent(
                "ok",
                {
                    "channel_idx": idx,
                    "channel_name": "Test",
                    "channel_secret": SECRET,
                },
            )

    commands = Cmds()


@with_message_listeners
class FakeClient:
    def __init__(self):
        self.mc = FakeMC()
        self.connected = True
        self.store = None
        self.port = "/dev/null"
        self.transport = "serial"
        self.host = ""
        self.tcp_port = 4000
        self.bt_address = None
        self.bt_pin = None
        self.node_info = {"name": "Test"}
        self.node_bat = {}
        self.device_info = {}
        self.channels = {}
        self.contacts = {}
        self.channels_messages = {}
        self.contacts_messages = {}
        self._echo_listeners = []
        self.set_private_calls = []

    def add_echo_listener(self, listener):
        self._echo_listeners.append(listener)

    def remove_echo_listener(self, listener):
        if listener in self._echo_listeners:
            self._echo_listeners.remove(listener)

    def pop_channel_messages(self, idx):
        return self.channels_messages.pop(idx, [])

    def pop_contact_messages(self, prefix):
        return self.contacts_messages.pop(prefix, [])

    async def set_private_key(self, key):
        self.set_private_calls.append(key)
        return True

    async def get_current_settings(self):
        return {}


class ChatHost(App):
    CSS_PATH = PROJECT + "/interface/css/chat.tcss"

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield RichLog(id="debug_log")
            with TabPane("Chan", id="chan_0"):
                yield CHAN


class QuietSettings(Settings):
    """Settings without network preset fetch or radio-settings polling."""

    async def _load_presets(self):
        pass

    async def _fetch_radio_settings(self):
        pass


class SettingsHost(App):
    CSS_PATH = PROJECT + "/interface/css/settings.tcss"

    def __init__(self, client):
        super().__init__()
        self.client = client
        self.notices = []
        self.copied = []

    def compose(self) -> ComposeResult:
        yield QuietSettings(self.client)

    def notify(self, message, **kwargs):
        self.notices.append(str(message))

    def copy_to_clipboard(self, text) -> bool:
        self.copied.append(text)
        return True


CHAN = None


async def test_channel_secret():
    global CHAN
    client = FakeClient()
    CHAN = Channel_chat(client, 0)
    app = ChatHost()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()
        header = CHAN.query_one("#header", Label)
        check("secret hidden by default", str(header.render()) == "secret: *--*")
        check("full secret not shown", SECRET_HEX not in str(header.render()))
        check("click hint in tooltip", "reveal" in (header.tooltip or "").lower())

        header.post_message(events.Click(header, 0, 0, 0, 0, 1, False, False, False))
        await pilot.pause()
        check("secret shown on click", SECRET_HEX in str(header.render()))
        check("hide timer scheduled", CHAN._secret_timer is not None)

        # Clicking again hides immediately and cancels the timer.
        header.post_message(events.Click(header, 0, 0, 0, 0, 1, False, False, False))
        await pilot.pause()
        check("secret hidden on second click", str(header.render()) == "secret: *--*")
        check("hide timer cancelled", CHAN._secret_timer is None)

        # Simulate the 5 s timeout expiry.
        header.post_message(events.Click(header, 0, 0, 0, 0, 1, False, False, False))
        await pilot.pause()
        CHAN._show_secret_hidden()
        await pilot.pause()
        check("secret hidden after timeout", str(header.render()) == "secret: *--*")

        CHAN.on_unmount()
        check("unmount stops hide timer", CHAN._secret_timer is None)


async def test_private_key_notification():
    client = FakeClient()
    app = SettingsHost(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()
        settings = app.query_one(QuietSettings)
        settings.query_one("#par_private").value = PRIV_KEY
        btn = settings.query_one("#Save_private", Button)
        btn.press()
        await pilot.pause()
        btn.press()  # confirm
        for _ in range(5):
            await pilot.pause()
        check("private key set on radio", client.set_private_calls == [PRIV_KEY])
        check("private key copied to clipboard", app.copied == [PRIV_KEY])
        check("private key not in notifications", all(PRIV_KEY not in n for n in app.notices))
        check("backup hint shown", any("clipboard" in n.lower() for n in app.notices))


asyncio.run(test_channel_secret())
asyncio.run(test_private_key_notification())
sys.exit(0 if ok else 1)
