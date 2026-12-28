"""E2E test: the "Radio settings" section reads its values over the CLI.

The companion protocol has no readback for radio settings, so the
section renders every RADIO_CLI_COMMANDS row immediately (placeholder
values) and then fills the replies in one by one from the background.
Each row also has a ⟳-cell that re-fetches just that one value.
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


class GatedClient(FakeClient):
    """Blocks every repeater_cli until the test releases it."""

    def __init__(self):
        super().__init__()
        self.gate = asyncio.Event()

    async def repeater_cli(self, public_key, command, timeout=30):
        self.cli_calls.append((public_key, command))
        await self.gate.wait()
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

        # The values are fetched by a background task; wait for it
        if dashboard._radio_task:
            await dashboard._radio_task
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
        check("fetch column present", "⟳" in joined)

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

        # Rows appear immediately, values stay placeholders while the
        # repeater has not answered yet
        client2 = GatedClient()
        app2 = Host()
        async with app2.run_test(size=(120, 40)) as pilot2:
            rep2 = Repeater(client2, PK)
            rep2.repeater_name = "Rep-Å"
            rep2.permissions = 0
            dashboard2 = RepeaterDashboard(rep2)
            await app2.screen.mount(dashboard2)
            await pilot2.pause()

            await dashboard2._load_section("radio")
            await pilot2.pause()

            table2 = dashboard2.query_one("#rep_radio")
            check(
                "skeleton: one row per setting before values",
                len(table2.rows) == len(RADIO_CLI_COMMANDS),
            )
            cells2 = []
            for key in table2.rows:
                cells2 += [str(c) for c in table2.get_row(key)]
            joined2 = " ".join(cells2)
            check(
                "skeleton: placeholders shown, no values yet",
                "…" in joined2 and "freq=869.525000" not in joined2,
            )
            check(
                "skeleton: first cli call already sent",
                len(client2.cli_calls) >= 1,
            )

            client2.gate.set()
            if dashboard2._radio_task:
                await dashboard2._radio_task
            await pilot2.pause()
            cells2 = []
            for key in table2.rows:
                cells2 += [str(c) for c in table2.get_row(key)]
            joined2 = " ".join(cells2)
            check(
                "skeleton: values filled in after replies",
                "freq=869.525000" in joined2 and "…" not in joined2,
            )

        print()
        if failures:
            print(f"{len(failures)} FAILURES: {failures}")
            sys.exit(1)
        print("All radio-settings tests passed")


if __name__ == "__main__":
    asyncio.run(main())