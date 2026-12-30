"""E2E test: quick-command buttons in the repeater dashboard.

Covers:
  - The "Quick commands" section exists above the console section
  - One button per entry in QUICK_COMMANDS, laid out in rows of
    QUICK_ROWS_PER_ROW
  - Clicking a button sends its command via repeater_cli (with
    {epoch} replaced by the current epoch seconds) and logs the
    reply in the console transcript
"""

import asyncio
import os
import re
import sys
import time

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual.app import App, ComposeResult
from textual.widgets import Button, RichLog

from screens.repeater import QUICK_COMMANDS, QUICK_ROWS_PER_ROW, Repeater, RepeaterDashboard

PK = "cc" * 32


class FakeClient:
    def __init__(self):
        self.mc = object()  # non-None: the send guard checks client.mc
        self.store = None
        self.connected = True
        self.cli_calls = []

    async def repeater_cli(self, public_key, command, timeout=30):
        self.cli_calls.append((public_key, command))
        # The remote CLI echoes its prompt before the result line
        return f"> ok: {command}"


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

        # Section exists and sits above the console section
        quick = dashboard.query_one("#rep_sec_quick")
        console = dashboard.query_one("#rep_sec_console")
        check("quick section mounted", quick is not None)
        col_right = dashboard.query_one("#rep_col_right")
        check(
            "quick section before console",
            list(col_right.children).index(quick) < list(col_right.children).index(console),
        )

        # One button per command, correct ids, correct row grouping
        buttons = quick.query("Button")
        check(
            f"one button per QUICK_COMMANDS entry ({len(QUICK_COMMANDS)})",
            len(buttons) == len(QUICK_COMMANDS),
        )
        rows = quick.query(".rep_quick_row")
        check(
            f"rows of at most {QUICK_ROWS_PER_ROW}",
            all(len(r.query("Button")) <= QUICK_ROWS_PER_ROW for r in rows)
            and len(rows) == -(-len(QUICK_COMMANDS) // QUICK_ROWS_PER_ROW),
        )
        check(
            "button ids match indices",
            [b.id for b in buttons] == [f"rep_quick_{i}" for i in range(len(QUICK_COMMANDS))],
        )

        # Click the first button → command sent, reply logged
        before = time.time()
        buttons[0].post_message(Button.Pressed(buttons[0]))
        await pilot.pause()
        check("one cli call after click", len(client.cli_calls) == 1)
        if client.cli_calls:
            pubkey, command = client.cli_calls[0]
            check("cli call targets repeater pubkey", pubkey == PK)
            check("command matches QUICK_COMMANDS[0]", command == QUICK_COMMANDS[0][1])

        # Click the "Time" button → {epoch} replaced by a recent timestamp
        time_idx = next(i for i, (_l, c) in enumerate(QUICK_COMMANDS) if "{epoch}" in c)
        btn = quick.query_one(f"#rep_quick_{time_idx}")
        btn.post_message(Button.Pressed(btn))
        await pilot.pause()
        check("two cli calls after second click", len(client.cli_calls) == 2)
        if len(client.cli_calls) == 2:
            _pubkey, command = client.cli_calls[1]
            m = re.search(r"(\d+)", command)
            check(
                "epoch argument present and recent",
                m is not None and before - 1 <= int(m.group(1)) <= time.time() + 1,
            )

        # Console transcript contains the sent command and the reply
        log = dashboard.query_one("#rep_console_log")
        text = "\n".join(line.text for line in log.lines if hasattr(line, "text"))
        check("transcript shows sent command", QUICK_COMMANDS[0][1] in text)
        check("transcript shows reply", "ok:" in text)
        check("echoed prompt '>' filtered from transcript", "> ok:" not in text)

    print()
    if failures:
        print(f"{len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("All quick-command tests passed")


if __name__ == "__main__":
    asyncio.run(main())
