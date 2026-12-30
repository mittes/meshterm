"""E2E test: the console input keeps focus after sending a command.

Sending a command disables the input while the reply is in flight,
which makes Textual blur it. The focus must be restored afterwards so
the user can type the next command without clicking the input again.
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual.app import App, ComposeResult
from textual.widgets import RichLog

from screens.repeater import Repeater, RepeaterDashboard
from screens.repeater.console import ConsoleInput

PK = "cc" * 32


class FakeClient:
    def __init__(self):
        self.mc = object()  # non-None: the send guard checks client.mc
        self.store = None
        self.connected = True
        self.cli_calls = []

    async def repeater_cli(self, public_key, command, timeout=30):
        self.cli_calls.append((public_key, command))
        return "ok"


class Host(App):
    def compose(self) -> ComposeResult:
        yield RichLog(id="debug_log")


async def main():
    failures = []

    def check(name, cond):
        print(("PASS" if cond else "FAIL"), name)
        if not cond:
            failures.append(name)

    client = FakeClient()
    app = Host()
    async with app.run_test(size=(120, 40)) as pilot:
        rep = Repeater(client, PK)
        rep.repeater_name = "Rep-Å"
        rep.permissions = 0
        dashboard = RepeaterDashboard(rep)
        await app.screen.mount(dashboard)
        await pilot.pause()

        inp = dashboard.query_one("#rep_console_input", ConsoleInput)
        inp.focus()
        await pilot.pause()
        check("input focused before send", inp.has_focus)

        inp.value = "get radio"
        inp.post_message(ConsoleInput.Submitted(inp, inp.value))
        await pilot.pause()
        await pilot.pause()

        check("cli call sent", client.cli_calls == [(PK, "get radio")])
        check("input cleared after send", inp.value == "")
        check("input keeps focus after send", inp.has_focus)

    print()
    if failures:
        print(f"{len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("All console-focus tests passed")


if __name__ == "__main__":
    asyncio.run(main())
