"""E2E test: clicking the '×' in a tab label closes the tab cleanly.

Textual posts a ``Tab.Clicked`` event when a tab label is clicked. The
markup close action (``[@click=app.close_tab('<id>')]``) runs in the same
click dispatch, so if the pane is removed before the already-queued
``Tab.Clicked`` is handled, Textual tries to activate a tab that no
longer exists and raises ``ValueError: No Tab with id ...``.

The fix guards ``ContentTabs._activate_tab`` so activations of tabs that are
no longer in the DOM are ignored. This test clicks the '×' position of two
different tab types and asserts no exception escapes and the tabs are gone.
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual.app import App, ComposeResult
from textual.widgets import Static, TabbedContent, TabPane
from textual.widgets._tabbed_content import ContentTabs

from interface.interface import MeshTerm


class TabApp(App):
    """Minimal app reusing the real close action from ``MeshTerm``."""

    # Reuse the production implementation without constructing MeshTerm
    # (which would require a MeshCoreClient and a serial connection).
    action_close_tab = MeshTerm.action_close_tab

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield Static("debug content")

    async def on_mount(self):
        tabs = self.query_one(TabbedContent)
        await tabs.add_pane(
            TabPane("Settings[@click=app.close_tab('settings')]×[/]", Static("settings"), id="settings")
        )
        await tabs.add_pane(TabPane("Trace[@click=app.close_tab('trace')]×[/]", Static("trace"), id="trace"))
        tabs.active = "settings"


async def click_close_x(pilot, app: App, pane_id: str):
    """Click the '×' glyph rendered at the end of a tab label."""
    content_tabs = app.query_one(TabbedContent).query_one(ContentTabs)
    label = content_tabs.query_one(f"#tabs-list > #--content-tab-{pane_id}")
    region = label.region
    # Tab has ``padding: 0 1``; the '×' sits right after the label text.
    x = region.x + 1 + len(pane_id.capitalize())
    await pilot.click(offset=(x, region.y))


async def main():
    failures = []

    def check(name, cond):
        print(("PASS" if cond else "FAIL"), name)
        if not cond:
            failures.append(name)

    app = TabApp()
    error = None
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.pause()

            tabs = app.query_one(TabbedContent)
            check("settings tab active before click", tabs.active == "settings")

            # Close the active tab by clicking its '×'.
            await click_close_x(pilot, app, "settings")
            for _ in range(5):
                await pilot.pause()

            remaining = [t.id for t in app.query_one(TabbedContent).query_one(ContentTabs).query("#tabs-list > Tab")]
            check("settings tab gone after × click", "--content-tab-settings" not in remaining)
            check("other tab still present", "--content-tab-trace" in remaining)
            check("active tab is valid", tabs.active in ("", "debug", "trace"))

            # Close the remaining (now active) tab as well.
            await click_close_x(pilot, app, "trace")
            for _ in range(5):
                await pilot.pause()

            remaining = [t.id for t in app.query_one(TabbedContent).query_one(ContentTabs).query("#tabs-list > Tab")]
            check("trace tab gone after × click", "--content-tab-trace" not in remaining)
            check("debug tab still present", "--content-tab-debug" in remaining)
    except Exception as exc:  # noqa: BLE001 - test harness reports the failure
        error = exc

    check("no exception during tab close", error is None)
    if error is not None:
        print(f"  exception: {type(error).__name__}: {error}")

    if failures:
        print(f"\n{len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("\nAll tab-close-click tests passed")


if __name__ == "__main__":
    asyncio.run(main())
