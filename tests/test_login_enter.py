"""E2E test: pressing Enter in the repeater login password field submits
the login attempt (same as clicking "Login with password"), and the
busy-guard prevents a second attempt while one is in flight.
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual.app import App, ComposeResult
from textual.widgets import Input

from screens.repeater import Repeater, RepeaterLogin

PK = "cc" * 32


class FakeClient:
    """login_repeater records the password and always fails (timeout-style)."""

    def __init__(self):
        self.mc = object()
        self.store = None
        self.connected = True
        self.remembered_passwords = {}
        self.logins = []

    def get_contact_by_key_prefix(self, public_key):
        return None

    async def login_repeater(self, public_key, password=""):
        self.logins.append((public_key, password))
        return False, {}


class Host(App):
    def __init__(self, client):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        yield Repeater(self.client, PK)


async def main():
    failures = []

    def check(name, cond):
        print(("PASS" if cond else "FAIL"), name)
        if not cond:
            failures.append(name)

    client = FakeClient()
    app = Host(client)
    async with app.run_test(size=(100, 30)) as pilot:
        rep = app.query_one(Repeater)
        login = rep.query_one(RepeaterLogin)
        inp = login.query_one("#password", Input)

        inp.value = "hunter2"
        inp.post_message(Input.Submitted(inp, "hunter2"))
        await pilot.pause()
        check(
            "enter in the password field triggers a login attempt",
            client.logins == [(PK, "hunter2")],
        )

        # While a login is in flight, further submits are ignored
        login._busy = True
        client.logins.clear()
        inp.post_message(Input.Submitted(inp, "again"))
        await pilot.pause()
        check("no second attempt while busy", client.logins == [])

    print()
    if failures:
        print(f"{len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("All login-enter tests passed")


if __name__ == "__main__":
    asyncio.run(main())
