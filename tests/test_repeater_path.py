"""E2E tests: manual routing path in the repeater path dialog.

Covers:
  - set_contact_path: contact-book names resolved and cut to the
    device's path-hash size, raw hex passed through, failure cases
  - RepeaterLogin: #login_path opens the dialog; Save stores the
    typed path, "Reset to flood"/"Reset to direct" set flood/direct,
    Cancel/escape does nothing
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore import EventType
from textual.app import App, ComposeResult
from textual.widgets import Input

from meshcore_client.device import DeviceMixin
from meshcore_client.settings import SettingsMixin
from screens.path_dialog import PathDialog
from screens.repeater import Repeater, RepeaterLogin

PK = "bb" * 32
HOME_PK = "11" + "ab" * 31
OTHER_PK = "cd" + "ef" * 31


class FakeResult:
    def __init__(self, kind):
        self.type = kind
        self.payload = {}


class FakeCommands:
    def __init__(self, mode=0, error=False, raise_mode=False):
        self.mode = mode
        self.error = error
        self.raise_mode = raise_mode
        self.calls = []  # (contact, path) pairs sent to the device
        self.modes = []  # path_hash_mode passed alongside each call

    async def get_path_hash_mode(self):
        if self.raise_mode:
            raise RuntimeError("no device query")
        return self.mode

    async def change_contact_path(self, contact, path, path_hash_mode=None):
        self.calls.append((contact, path))
        self.modes.append(path_hash_mode)
        return FakeResult(EventType.ERROR if self.error else EventType.OK)

    async def update_contact(self, contact, path=None, path_hash_mode=None, **kwargs):
        self.calls.append((contact, path))
        self.modes.append(path_hash_mode)
        return FakeResult(EventType.ERROR if self.error else EventType.OK)


class FakeMC:
    def __init__(self, commands, contacts=None):
        self.commands = commands
        self._contacts = contacts or {}

    def get_contact_by_key_prefix(self, prefix):
        prefix = (prefix or "").lower()
        for contact in self._contacts.values():
            if contact.get("public_key", "").lower().startswith(prefix):
                return contact
        return None

    def get_contact_by_name(self, name):
        for contact in self._contacts.values():
            if contact.get("adv_name", "").lower() == name.lower():
                return contact
        return None


class TestClient(SettingsMixin, DeviceMixin):
    def __init__(self, mc):
        self.mc = mc
        self.connected = True
        self.contacts = {}
        self.reloads = 0

    async def load_contacts(self):
        self.reloads += 1


def make_contacts():
    return {
        PK: {
            "adv_name": "Rep-Ö",
            "public_key": PK,
            "type": 2,
            "out_path": "11cd",
            "out_path_len": 2,
            "out_path_hash_mode": 0,
        },
        HOME_PK: {"adv_name": "Home", "public_key": HOME_PK, "type": 2},
        OTHER_PK: {"adv_name": "Other", "public_key": OTHER_PK, "type": 2},
    }


async def check_client(failures, check):
    contacts = make_contacts()

    # Names resolve to the device's hash size (mode 0 -> 1 byte/hop).
    cmds = FakeCommands(mode=0)
    client = TestClient(FakeMC(cmds, contacts))
    ok = await client.set_contact_path(PK, "Home, Other")
    check(
        "names resolve to hash prefixes",
        ok and cmds.calls == [(contacts[PK], "11cd")],
    )
    check("contacts reloaded after write", client.reloads == 1)

    # Mode 1 -> 2-byte hashes per hop.
    cmds = FakeCommands(mode=1)
    client = TestClient(FakeMC(cmds, contacts))
    ok = await client.set_contact_path(PK, "Home")
    check(
        "mode 1 uses 2-byte hashes and passes mode on",
        ok and cmds.calls[0][1] == "11ab" and cmds.modes[0] == 1,
    )

    # Raw hex passes through untouched (lowercased).
    cmds = FakeCommands(mode=0)
    client = TestClient(FakeMC(cmds, contacts))
    ok = await client.set_contact_path(PK, "AB, cd")
    check("raw hex passes through", ok and cmds.calls[0][1] == "abcd")

    # Failure cases never reach the device.
    for label, path, targets in [
        ("unknown hop name fails", "Nope", contacts),
        ("empty path fails", "", contacts),
        ("too many hops fail", ",".join(["Home"] * 64), contacts),
        ("unknown target fails", "Home", {}),
    ]:
        cmds = FakeCommands()
        client = TestClient(FakeMC(cmds, targets))
        ok = await client.set_contact_path(PK, path)
        check(label, not ok and not cmds.calls)

    # Device error and mode-query failure are handled.
    cmds = FakeCommands(mode=0, error=True)
    client = TestClient(FakeMC(cmds, contacts))
    check("device error fails", not await client.set_contact_path(PK, "Home"))

    cmds = FakeCommands(mode=0, raise_mode=True)
    client = TestClient(FakeMC(cmds, contacts))
    ok = await client.set_contact_path(PK, "Home")
    check("mode query failure falls back to mode 0", ok and cmds.calls[0][1] == "11")

    # set_contact_direct writes an empty path (0 hops) at the device mode.
    cmds = FakeCommands(mode=1)
    client = TestClient(FakeMC(cmds, contacts))
    ok = await client.set_contact_direct(PK)
    check(
        "direct writes empty path with device mode",
        ok and cmds.calls == [(contacts[PK], "")] and cmds.modes == [1],
    )
    check("direct reloads contacts after write", client.reloads == 1)

    cmds = FakeCommands(mode=0, error=True)
    client = TestClient(FakeMC(cmds, contacts))
    check("direct device error fails", not await client.set_contact_direct(PK))

    client = TestClient(FakeMC(FakeCommands(), {}))
    check("direct unknown target fails", not await client.set_contact_direct(PK))


class FakeRepeaterClient(DeviceMixin):
    """Client stub for Repeater: records path operations."""

    def __init__(self):
        self.mc = FakeMC(FakeCommands(), make_contacts())
        self.contacts = make_contacts()
        self.connected = True
        self.remembered_passwords = {}
        self.saved = []  # (public_key, path) passed to set_contact_path
        self.reset_calls = 0
        self.direct_calls = 0
        self.save_ok = True

    async def set_contact_path(self, public_key, path):
        self.saved.append((public_key, path))
        return self.save_ok

    async def reset_contact_path(self, public_key):
        self.reset_calls += 1
        return True

    async def set_contact_direct(self, public_key):
        self.direct_calls += 1
        return True


class Host(App):
    def __init__(self, client):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        yield Repeater(self.client, PK)


async def run_case(interact):
    """Opens the path dialog and calls interact(app, client, pilot)."""
    client = FakeRepeaterClient()
    app = Host(client)
    async with app.run_test(size=(100, 30)) as pilot:
        login = app.query_one(Repeater).query_one(RepeaterLogin)
        login.reset_path()  # same entry point as clicking #login_path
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

    client = await run_case(save)
    check("save stores typed path", client.saved == [(PK, "Other")])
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
        check("error toast on failed save", any("could not be saved" in t for t in toasts))

    await run_case(save_fails)


async def main():
    failures = []

    def check(name, cond):
        print(("PASS" if cond else "FAIL"), name)
        if not cond:
            failures.append(name)

    await check_client(failures, check)
    await check_ui(failures, check)

    print()
    if failures:
        print(f"{len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("All repeater-path checks passed.")


if __name__ == "__main__":
    asyncio.run(main())
