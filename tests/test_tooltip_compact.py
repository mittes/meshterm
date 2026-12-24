import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from textual.app import App, ComposeResult
from textual.widgets import Button, Tooltip


class T(App):
    def compose(self) -> ComposeResult:
        yield Button("Compact", compact=True, id="c")
        yield Button("Normal", id="n")

    def on_mount(self):
        self.query_one("#c", Button).tooltip = "Tooltip on compact"
        self.query_one("#n", Button).tooltip = "Tooltip on normal"


async def main():
    app = T()
    async with app.run_test(size=(60, 12), tooltips=True) as pilot:
        await pilot.pause()

        # property is settable and stored on compact buttons
        c = app.query_one("#c", Button)
        assert c.tooltip == "Tooltip on compact", c.tooltip
        assert c.compact

        tt = app.screen.query_one("#textual-tooltip", Tooltip)

        # hover the compact button; tooltips need TOOLTIP_DELAY (0.5s)
        await pilot.hover("#c")
        for _ in range(12):
            await pilot.pause(0.1)
            if tt.display:
                break
        assert tt.display, "compact button tooltip not shown"
        assert "Tooltip on compact" in str(tt.render()), str(tt.render())
        print("compact tooltip:", str(tt.render()))

        # move the mouse to a neutral corner so the tooltip hides before the
        # next hover (the tooltip for #c would otherwise cover #n and swallow
        # the mouse move)
        await pilot.hover(None, offset=(59, 11))
        for _ in range(10):
            await pilot.pause(0.1)
            if not tt.display:
                break
        assert not tt.display, "tooltip did not hide when mouse left the button"

        # and a normal button too, for comparison
        await pilot.hover("#n")
        for _ in range(12):
            await pilot.pause(0.1)
            if tt.display:
                break
        assert tt.display, "normal button tooltip not shown"
        assert "Tooltip on normal" in str(tt.render()), str(tt.render())
        print("normal tooltip:", str(tt.render()))

        print("tooltip property OK on compact button")
        print("ALL OK")


asyncio.run(main())
