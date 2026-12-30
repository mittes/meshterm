"""E2E test: the "Radio settings" section reads its values over the CLI.

The companion protocol has no readback for radio settings, so the section
is rendered with placeholder rows on page load (no radio traffic) and the
section's ⟳-button runs every RADIO_CLI_COMMANDS command over the remote
CLI and renders the replies in a table; a timeout shows "no response".
"Refresh all" skips this section. A row's ⟳-cell re-fetches just that one
value.
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual.app import App, ComposeResult
from textual.coordinate import Coordinate
from textual.widgets import DataTable, RichLog
from textual.widgets._data_table import CellKey

from screens.repeater import RADIO_CLI_COMMANDS, Repeater, RepeaterDashboard

PK = "cc" * 32

REPLIES = {
    # The remote CLI echoes its prompt ("> ") before each result line
    "get radio": "> freq=869.525000 sf=9 bw=125.0 cr=5 txPower=17",
    "get tx": "> 17",
    "get radio.rxgain": "18",
    "get radio.fem.rxgain": "18",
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

    def row_texts(table):
        cells = []
        for key in table.rows:
            cells += [str(c) for c in table.get_row(key)]
        return " ".join(cells)

    client = FakeClient()
    app = Host()
    async with app.run_test(size=(120, 40)) as pilot:
        rep = Repeater(client, PK)
        rep.repeater_name = "Rep-Å"
        rep.permissions = 0
        dashboard = RepeaterDashboard(rep)
        await app.screen.mount(dashboard)
        await pilot.pause()

        # On page load the table shows placeholder rows without radio traffic
        table = dashboard.query_one("#rep_radio")
        check(
            "table has one row per setting on load",
            len(table.rows) == len(RADIO_CLI_COMMANDS),
        )
        joined = row_texts(table)
        for label, _cmd in RADIO_CLI_COMMANDS:
            check(f"section shows '{label}' on load", label in joined)
        check("fetch column present on load", "⟳" in joined)
        check(
            "placeholder value in every row on load",
            all(str(table.get_cell(key, "value")) == "-" for key in table.rows),
        )
        check("no cli calls on page load", client.cli_calls == [])

        # "Refresh all" skips the radio section (fetched on demand instead)
        loaded = []
        original_load_section = dashboard._load_section

        async def record_load_section(key):
            loaded.append(key)

        dashboard._load_section = record_load_section
        await dashboard._load_all()
        dashboard._load_section = original_load_section
        check(
            "'refresh all' skips the radio section",
            "radio" not in loaded and "status" in loaded,
        )

        await dashboard._load_section("radio")
        await pilot.pause()

        # Loading the section itself fetches every value over the CLI
        check(
            "table still has one row per setting after load",
            len(table.rows) == len(RADIO_CLI_COMMANDS),
        )
        joined = row_texts(table)
        check(
            "loading the section sends one cli call per entry, in order",
            [c for (_p, c) in client.cli_calls] == [cmd for (_l, cmd) in RADIO_CLI_COMMANDS],
        )
        check(
            "cli calls target repeater pubkey",
            all(p == PK for (p, _c) in client.cli_calls),
        )
        check("radio reply rendered", "freq=869.525000" in joined)
        check("lat reply rendered", "59.3293" in joined)
        check("timeout shows 'no response'", "no response" in joined)
        check(
            "no placeholder values left after load",
            all(str(table.get_cell(key, "value")) != "-" for key in table.rows),
        )

        # Clicking a row's ⟳-cell re-fetches only that value
        calls_before = len(client.cli_calls)
        row_key = list(table.rows)[1]
        event = DataTable.CellSelected(
            data_table=table,
            value="⟳",
            coordinate=Coordinate(1, 2),
            cell_key=CellKey(row_key, "fetch"),
        )
        await dashboard.on_radio_fetch_pressed(event)
        await pilot.pause()

        new_calls = client.cli_calls[calls_before:]
        check(
            "⟳-click sends exactly one cli call",
            [c for (_p, c) in new_calls] == [RADIO_CLI_COMMANDS[1][1]],
        )
        value_cell = str(table.get_cell(row_key, "value"))
        check(
            "⟳-click updates the row's value",
            value_cell == REPLIES[RADIO_CLI_COMMANDS[1][1]].strip("> "),
        )

        # Clicking a non-⟳ cell does nothing
        calls_before = len(client.cli_calls)
        event = DataTable.CellSelected(
            data_table=table,
            value="x",
            coordinate=Coordinate(1, 1),
            cell_key=CellKey(row_key, "value"),
        )
        await dashboard.on_radio_fetch_pressed(event)
        await pilot.pause()
        check(
            "click on value column ignored",
            len(client.cli_calls) == calls_before,
        )

        print()
        if failures:
            print(f"{len(failures)} FAILURES: {failures}")
            sys.exit(1)
        print("All radio-settings tests passed")


if __name__ == "__main__":
    asyncio.run(main())
