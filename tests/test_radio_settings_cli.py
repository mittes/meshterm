"""E2E test: the "Radio settings" section reads its values over the CLI.

The companion protocol has no readback for radio settings, so the
section sends every command in RADIO_CLI_COMMANDS to the repeater and
renders the replies as labelled lines ("label: reply").
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual.app import App, ComposeResult
from textual.widgets import RichLog

from screens.repeater import Repeater, RepeaterDashboard, RADIO_CLI_COMMANDS

PK = "cc" * 32

REPLIES = {
    # The remote CLI echoes its prompt ("> ") before each result line
    "get radio": "> freq=869.525000 sf=9 bw=125.0 cr=5 txPower=17",
    "get tx": "> 17",
    "get radio.rxgain": "18",
    "get radio.fem.rxgain": "18",
    "get radio.fem.txgain": "18",
    "get lat": "59.3293",
    "get lon": None,  # timeout → "no response"
}


class FakeClient:
    def __init__(self):
        self.mc = object()
        self.store = None
        self.connected = True
        self.cli_calls = []

    async def repeater_cli(self, public_key, command, timeout=30):
        self.cli_calls.append((public_key, command))
        return REPLIES.get(command)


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

        await dashboard._load_section("radio")
        await pilot.pause()

        # Every command sent, in order, to the repeater
        check(
            "one cli call per RADIO_CLI_COMMANDS entry",
            [c for (_p, c) in client.cli_calls]
            == [cmd for (_l, cmd) in RADIO_CLI_COMMANDS],
        )
        check(
            "cli calls target repeater pubkey",
            all(p == PK for (p, _c) in client.cli_calls),
        )

        table = dashboard.query_one("#rep_radio")
        cells = []
        for key in table.rows:
            cells += [str(c) for c in table.get_row(key)]
        joined = " ".join(cells)
        check("one row per setting", len(table.rows) == len(RADIO_CLI_COMMANDS))
        for label, _cmd in RADIO_CLI_COMMANDS:
            check(f"section shows '{label}'", label in joined)
        check("radio reply rendered", "freq=869.525000" in joined)
        check("lat reply rendered", "59.3293" in joined)
        check("timeout shows 'no response'", "no response" in joined)
        check("prompt '>' stripped from results", ">" not in joined)

        print()
        if failures:
            print(f"{len(failures)} FAILURES: {failures}")
            sys.exit(1)
        print("All radio-settings tests passed")


if __name__ == "__main__":
    asyncio.run(main())
