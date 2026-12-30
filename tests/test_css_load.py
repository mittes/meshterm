import asyncio
import os
import sys

PROJ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJ)

from textual.app import App, ComposeResult
from textual.widgets import Button, Tooltip


class T(App):
    CSS_PATH = [
        f"{PROJ}/interface/css/base.tcss",
        f"{PROJ}/interface/css/interface.tcss",
        f"{PROJ}/interface/css/sidebar.tcss",
        f"{PROJ}/interface/css/settings.tcss",
        f"{PROJ}/interface/css/chat.tcss",
        f"{PROJ}/interface/css/repeater.tcss",
        f"{PROJ}/interface/css/addContact.tcss",
    ]

    def compose(self) -> ComposeResult:
        yield Button("Hover", compact=True, id="c")

    def on_mount(self):
        self.query_one("#c", Button).tooltip = "Tight tooltip"


async def main():
    app = T()
    async with app.run_test(size=(60, 12), tooltips=True) as pilot:
        await pilot.pause()
        await pilot.hover("#c")
        for _ in range(15):
            await pilot.pause(0.1)
        tt = app.screen.query_one("#textual-tooltip", Tooltip)
        print("display:", tt.display, "| padding:", tt.styles.padding)
        assert tt.display and tt.styles.padding.top == 0
        print("ALL OK — project CSS loads, tooltip tight and visible")


asyncio.run(main())
