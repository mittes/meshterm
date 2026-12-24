import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from textual.app import App, ComposeResult
from textual.widgets import Button, Tooltip


class T(App):
    CSS = """
    Tooltip {
        padding: 0;
        margin: 0;
    }
    """

    def compose(self) -> ComposeResult:
        yield Button("Hover me", compact=True, id="c")

    def on_mount(self):
        self.query_one("#c", Button).tooltip = "No padding tooltip"


async def main():
    app = T()
    async with app.run_test(size=(60, 12), tooltips=True) as pilot:
        await pilot.pause()
        await pilot.hover("#c")
        for _ in range(12):
            await pilot.pause(0.1)

        tt = app.screen.query_one("#textual-tooltip", Tooltip)
        print("tooltip display:", tt.display)
        print("tooltip padding:", tt.styles.padding)
        print("tooltip margin:", tt.styles.margin)

        pad = tt.styles.padding
        assert pad.top == 0 and pad.right == 0 and pad.bottom == 0 and pad.left == 0, f"padding not zeroed: {pad}"
        print("ALL OK — app CSS overrides Tooltip padding")


asyncio.run(main())
