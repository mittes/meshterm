"""E2E tests: manual routing path in the contact chat.

Covers:
  - Contact_chat: #chat_path opens the PathDialog prefilled with the
    saved path (hops named where the contact book knows the hash);
    Save stores the typed path via set_contact_path, "Reset to flood"
    and empty save clear it via reset_contact_path, "Reset to direct"
    sets a 0-hop path, Cancel/escape does nothing, a failed save shows
    an error toast.
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from message_listener_stub import with_message_listeners
from textual import events
from textual.app import App, ComposeResult
from textual.widgets import Input, Label, RichLog, TabbedContent, TabPane

import screens.Contact_chat as cc
from screens.path_dialog import PathDialog

KEY = "aa" * 32
HOME_PK = "11" + "ab" * 31  # prefix "11ab"
OTHER_PK = "cd" + "ef" * 31  # prefix "cdef"


def make_contacts():
    return {
        KEY: {
            "adv_name": "Chat-Ö",
            "public_key": KEY,
            "type": 2,
            "out_path": "11abcdef",
            "out_path_len": 2,
            "out_path_hash_mode": 1,
        },
        HOME_PK: {"adv_name": "Home", "public_key": HOME_PK, "type": 2},
        OTHER_PK: {"adv_name": "Other", "public_key": OTHER_PK, "type": 2},
    }


class FakeMC:
    def __init__(self, contacts):
        self.contacts = contacts

    def get_contact_by_key_prefix(self, prefix):
        for pk, contact in self.contacts.items():
            if pk.lower().startswith(prefix.lower()):
                return contact
        return None

    def subscribe(self, *args, **kwargs):
        pass

    def unsubscribe(self, *args, **kwargs):
        pass


@with_message_listeners
class FakeClient:
    """Client stub for Contact_chat: records path operations."""

    def __init__(self):
        self.store = None
        self.mc = FakeMC(make_contacts())
        self.contacts = make_contacts()
        self.connected = True
        self.remembered_passwords = {}
        self.saved = []  # (public_key, path) passed to set_contact_path
        self.reset_calls = 0
        self.direct_calls = 0
        self.save_ok = True

    async def set_contact_path(self, public_key, path):
        self.saved.append((public_key, path))
        if self.save_ok:
            hops = len([h for h in path.split(",") if h.strip()])
            contact = self.mc.contacts[public_key]
            contact["out_path"] = "cdef" * hops
            contact["out_path_len"] = hops
            contact["out_path_hash_mode"] = 1
        return self.save_ok

    async def reset_contact_path(self, public_key):
        self.reset_calls += 1
        self.mc.contacts[public_key]["out_path_len"] = -1
        return True

    async def set_contact_direct(self, public_key):
        self.direct_calls += 1
        self.mc.contacts[public_key]["out_path_len"] = 0
        self.mc.contacts[public_key]["out_path"] = ""
        return True

    def pop_contact_messages(self, prefix):
        return []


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


async def click(pilot, widget):
    widget.post_message(events.Click(widget, 0, 0, 0, 0, 1, False, False, False))
    await pilot.pause()
    await pilot.pause()
    await pilot.pause()


async def run_case(interact):
    """Opens the chat and clicks #chat_path, then calls interact(...)."""
    client = FakeClient()
    app = Host(client)
    async with app.run_test(size=(120, 40)) as pilot:
        chat = app.query_one(cc.Contact_chat)
        await click(pilot, chat.query_one("#chat_path", Label))
        await pilot.pause()
        await interact(app, client, pilot)
        await pilot.pause()
    return client


async def check_ui(failures, check):
    # Note: app.query_one() targets the default screen; the dialog is a
    # modal screen, so query app.screen for its widgets.

    # The dialog opens modally, prefilled with the saved path.
    async def open_dialog(app, client, pilot):
        check("dialog opens modally", isinstance(app.screen, PathDialog))
        check("dialog titled with contact name", app.screen.title_text == 'Path to "Test"')
        value = app.screen.query_one("#path-input", Input).value
        check("input prefilled with saved path", value == "Home, Other")
        app.screen.query_one("#path-cancel").press()

    client = await run_case(open_dialog)
    check("cancel: nothing saved, nothing reset", client.saved == [] and client.reset_calls == 0)

    # Saving a typed path stores it via set_contact_path.
    async def save(app, client, pilot):
        app.screen.query_one("#path-input", Input).value = "Other"
        app.screen.query_one("#path-save").press()
        await pilot.pause()
        check("dialog dismissed after save", not isinstance(app.screen, PathDialog))
        toasts = [str(n.message) for n in app._notifications]
        check("success toast after save", any("Path updated" in t for t in toasts))
        label = str(app.query_one(cc.Contact_chat).query_one("#chat_path").render())
        check("header refreshed after save", "1 hop" in label)

    client = await run_case(save)
    check("save stores typed path", client.saved == [(KEY, "Other")])
    check("save does not reset", client.reset_calls == 0)

    # Saving empty input clears the path (flood again).
    async def save_empty(app, client, pilot):
        app.screen.query_one("#path-input", Input).value = "   "
        app.screen.query_one("#path-save").press()

    client = await run_case(save_empty)
    check("empty save resets to flood", client.reset_calls == 1 and client.saved == [])

    # "Reset to flood" button clears without saving.
    async def flood(app, client, pilot):
        app.screen.query_one("#path-flood").press()

    client = await run_case(flood)
    check("reset-to-flood button resets", client.reset_calls == 1 and client.saved == [])

    # "Reset to direct" button sets the path to 0 hops.
    async def direct(app, client, pilot):
        app.screen.query_one("#path-direct").press()

    client = await run_case(direct)
    check(
        "reset-to-direct button sets direct",
        client.direct_calls == 1 and client.saved == [] and client.reset_calls == 0,
    )

    # Escape cancels like the Cancel button.
    async def escape(app, client, pilot):
        await pilot.press("escape")

    client = await run_case(escape)
    check("escape cancels", client.saved == [] and client.reset_calls == 0)

    # A failed save shows an error toast instead of crashing.
    async def save_fails(app, client, pilot):
        client.save_ok = False
        app.screen.query_one("#path-input", Input).value = "Home"
        app.screen.query_one("#path-save").press()
        await pilot.pause()
        toasts = [str(n.message) for n in app._notifications]
        check("error toast on save failure", any("could not be saved" in t for t in toasts))

    await run_case(save_fails)


async def main():
    failures = []

    def check(name, cond):
        print(("PASS" if cond else "FAIL"), name)
        if not cond:
            failures.append(name)

    await check_ui(failures, check)

    print()
    if failures:
        print(f"{len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("All contact-chat-path checks passed.")


if __name__ == "__main__":
    asyncio.run(main())
