"""E2E tests: the radio's PATH_UPDATE push refreshes the chat path label.

Covers:
  - DeviceMixin.handle_path_update_event re-fetches the contact book and
    notifies watchers of the changed contact with the fresh entry.
  - Watchers of other contacts are not notified; events without a public
    key are ignored; remove_contact_update_listener detaches a watcher.
  - Contact_chat registers a listener on mount and refreshes #chat_path
    from "(Flood)" to the learned fixed path when the push arrives.
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from message_listener_stub import with_message_listeners
from textual.app import App, ComposeResult
from textual.widgets import RichLog, Static, TabbedContent, TabPane

import screens.Contact_chat as cc
from meshcore_client.device import DeviceMixin

KEY = "aa" * 32
OTHER_KEY = "bb" * 32
PREFIX = KEY[:12].lower()


class FakeResult:
    """Stand-in for a meshcore command result (not an error)."""

    def __init__(self, payload):
        self.type = "contacts"
        self.payload = payload


class FakeEvent:
    def __init__(self, payload=None, attributes=None):
        self.payload = payload
        self.attributes = attributes


class FakeCommands:
    def __init__(self, book):
        self.book = book
        self.get_contacts_calls = 0

    async def get_contacts(self):
        self.get_contacts_calls += 1
        return FakeResult(self.book)


class FakeMC:
    def __init__(self, commands):
        self.commands = commands


class FakeDevice(DeviceMixin):
    """Minimal host for DeviceMixin's contact-book machinery."""

    def __init__(self, mc):
        self.mc = mc
        self.contacts = {}
        self._contact_update_listeners = {}


async def test_device_layer(check):
    book = {KEY: {"public_key": KEY, "out_path": "", "out_path_len": -1}}
    commands = FakeCommands(book)
    device = FakeDevice(FakeMC(commands))

    seen = []
    other_seen = []

    async def watch(contact):
        seen.append(contact)

    async def watch_other(contact):
        other_seen.append(contact)

    device.add_contact_update_listener(PREFIX, watch)
    device.add_contact_update_listener(OTHER_KEY[:12].lower(), watch_other)

    # Radio learned a route: the book now carries the fixed path.
    book[KEY].update({"out_path": "11ab22cd", "out_path_len": 2, "out_path_hash_mode": 1})
    await device.handle_path_update_event(FakeEvent(payload={"public_key": KEY}))

    check("path update re-fetches the book", commands.get_contacts_calls == 1)
    check("path update refreshes the cached book", device.contacts[KEY]["out_path_len"] == 2)
    check("watcher gets the fresh entry", len(seen) == 1 and seen[0]["out_path_len"] == 2)
    check("other contacts are not notified", other_seen == [])

    # An event without a public key must not trigger a refresh.
    await device.handle_path_update_event(FakeEvent(payload={}))
    check("keyless event is ignored", commands.get_contacts_calls == 1)

    # Detaching stops notifications.
    device.remove_contact_update_listener(PREFIX, watch)
    await device.handle_path_update_event(FakeEvent(payload={"public_key": KEY}))
    check("removed watcher is not called", len(seen) == 1)


class Host(App):
    CSS_PATH = PROJECT + "/interface/css/chat.tcss"

    def __init__(self, client):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield RichLog(id="debug_log")
            with TabPane("Test", id="contact_aa"):
                yield cc.Contact_chat(self.client, KEY, "Test")


@with_message_listeners
class FakeClient:
    """Client stub: contact book starts flood-routed."""

    def __init__(self):
        self.store = None
        self.mc = None
        self.contacts = {
            KEY: {
                "adv_name": "Chat-Ö",
                "public_key": KEY,
                "type": 2,
                "out_path": "",
                "out_path_len": -1,
                "out_path_hash_mode": 0,
            }
        }
        self.connected = True
        self.remembered_passwords = {}

    def pop_contact_messages(self, prefix):
        return []


async def test_chat_label(check):
    client = FakeClient()
    app = Host(client)
    async with app.run_test(size=(120, 40)) as pilot:
        chat = app.query_one(cc.Contact_chat)
        await pilot.pause()
        label = chat.query_one("#chat_path", Static)
        check("listener registered on mount", len(client._contact_update_listeners.get(PREFIX, [])) == 1)
        check("header shows flood", "(Flood)" in str(label.render()))

        # The radio learned a route: book updated, PATH_UPDATE push arrives.
        client.contacts[KEY].update({"out_path": "11ab22cd", "out_path_len": 2, "out_path_hash_mode": 1})
        await client.dispatch_contact_update(KEY)
        await pilot.pause()
        await pilot.pause()
        check("header shows learned path after push", "11ab" in str(label.render()))

        chat.on_unmount()
        check("listener removed on unmount", not client._contact_update_listeners.get(PREFIX))


async def main():
    failures = []

    def check(name, cond):
        print(("PASS" if cond else "FAIL"), name)
        if not cond:
            failures.append(name)

    await test_device_layer(check)
    await test_chat_label(check)

    print()
    if failures:
        print(f"{len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("All contact-chat-path-update checks passed.")


if __name__ == "__main__":
    asyncio.run(main())
