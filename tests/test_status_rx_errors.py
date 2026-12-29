"""E2E test: RX errors row in the repeater status section.

The "RX errors" value gets a percentage of received packets
appended, e.g. "120 (12%)" when nb_recv=1000 and recv_errors=120.
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual.app import App, ComposeResult
from textual.widgets import RichLog

from screens.repeater import Repeater, RepeaterDashboard

PK = "cc" * 32

STATUS = {
    "bat": 4000,
    "uptime": 3600,
    "airtime": 0,
    "rx_airtime": 0,
    "noise_floor": -100,
    "last_rssi": -50,
    "last_snr": 8,
    "nb_recv": 1000,
    "nb_sent": 50,
    "recv_flood": 900,
    "sent_flood": 40,
    "recv_direct": 100,
    "sent_direct": 10,
    "direct_dups": 1,
    "flood_dups": 2,
}


class FakeClient:
    def __init__(self):
        self.mc = object()
        self.store = None
        self.connected = True


class Host(App):
    def compose(self) -> ComposeResult:
        yield RichLog(id="debug_log")


def row_values(table):
    """Map Field -> Value string for every data row."""
    out = {}
    for key in table.rows:
        cells = [str(c) for c in table.get_row(key)]
        if len(cells) == 2:
            out[cells[0]] = cells[1]
    return out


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

        table = dashboard.query_one("#rep_status")

        # With errors: percentage of received packets appended
        dashboard._render_status({**STATUS, "recv_errors": 120})
        values = row_values(table)
        check("RX errors row present", "RX errors" in values)
        check("RX errors shows 120 (12%)", values.get("RX errors") == "120 (12%)")
        check("Battery shown in volts", values.get("Battery") == "4.00 V")
        check("Last SNR has dB unit", values.get("Last SNR") == "8 dB")

        # Without errors key: row omitted
        dashboard._render_status(dict(STATUS))
        values = row_values(table)
        check("RX errors omitted when absent", "RX errors" not in values)

        # Zero received packets: no percentage (no division by zero)
        dashboard._render_status({**STATUS, "nb_recv": 0, "recv_errors": 5})
        values = row_values(table)
        check("RX errors without nb_recv shows plain value",
              values.get("RX errors") == "5")

        # Large counters are grouped for readability (100 000, 12 345)
        dashboard._render_status({
            **STATUS,
            "nb_recv": 100000,
            "nb_sent": 1234567,
            "recv_flood": 98765,
            "sent_flood": 4321,
            "recv_direct": 1234,
            "sent_direct": 123,
            "direct_dups": 12345,
            "flood_dups": 2,
            "recv_errors": 12345,
        })
        values = row_values(table)
        check("RX/TX grouped as 100 000 recv / 1 234 567 sent",
              values.get("RX/TX") == "100 000 recv / 1 234 567 sent")
        check("Flood RX/TX grouped",
              values.get("Flood RX/TX") == "98 765 / 4 321")
        check("Direct RX/TX grouped",
              values.get("Direct RX/TX") == "1 234 / 123")
        check("Dups grouped",
              values.get("Dups") == "12 345 direct / 2 flood")
        check("RX errors grouped with percentage",
              values.get("RX errors") == "12 345 (12%)")

        print()
        if failures:
            print(f"{len(failures)} FAILURES: {failures}")
            sys.exit(1)
        print("All RX-errors tests passed")


if __name__ == "__main__":
    asyncio.run(main())
