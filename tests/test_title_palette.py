import asyncio
import os
import sys

PROJ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJ)

from textual.app import App, ComposeResult
from textual.command import CommandPalette

from interface.interface import MeshHeader


class T(App):
    def compose(self) -> ComposeResult:
        yield MeshHeader()


async def main():
    app = T()
    async with app.run_test(size=(80, 10)) as pilot:
        await pilot.pause()
        await pilot.click("#title")
        await pilot.pause()
        print("screen after click:", type(app.screen).__name__)
        assert isinstance(app.screen, CommandPalette), "command palette not open"

        # Escape closes it again.
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, CommandPalette), "palette did not close"
        print("ALL OK — title click opens command palette, escape closes")


asyncio.run(main())
