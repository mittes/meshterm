"""E2E test: favorite (★) support for repeaters.

Covers:
  - Sidebar repeater list: "★ " prefix + favorites-first sorting
  - RepeaterDashboard header star: ☆ → click → ★ (and back), persisted
  - Restart with a fresh Store: dashboard star restored as ★
"""

import asyncio
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from message_listener_stub import with_message_listeners
from textual import events
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.widgets import OptionList, RichLog

from interface_modules.sidebar import MeshSidebar
from screens.repeater import Repeater, RepeaterDashboard
from storage import KIND_CONTACT, Store

PK_A = "aa" * 32  # repeater A
PK_B = "bb" * 32  # repeater B
KEY_A = PK_A[:12].lower()
KEY_B = PK_B[:12].lower()


class FakeMC:
    def get_contact_by_key_prefix(self, prefix):
        return None


@with_message_listeners
class FakeClient:
    def __init__(self, store):
        self.mc = FakeMC()
        self.store = store
        self.connected = True
        self.channels = {}
        self.channels_messages = {}
        self.contacts_messages = {}
        self.contacts = {
            PK_A: {"adv_name": "Rep-Ö", "type": 2, "public_key": PK_A, "last_advert": 10},
            PK_B: {"adv_name": "Rep-Å", "type": 2, "public_key": PK_B, "last_advert": 20},
        }
        self.remembered_passwords = {}


class TestSidebar(MeshSidebar):
    """Real sidebar, but no startup timers; records explicit renders."""

    def on_mount(self):
        self.render_calls = 0


class Host(App):
    def __init__(self, client):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield TestSidebar(self.client)
            yield RichLog(id="debug_log")


def repeater_buttons(app):
    container = app.query_one("#repeater-list", OptionList)
    return [str(o.prompt) for o in container.options]


async def main():
    data_dir = Path(tempfile.mkdtemp(prefix="meshterm-repfav-"))
    atexit.register(shutil.rmtree, data_dir, ignore_errors=True)
    failures = []

    def check(name, cond):
        print(("PASS" if cond else "FAIL"), name)
        if not cond:
            failures.append(name)

    # ---- Phase 1: sidebar star + sorting --------------------------------
    store = Store(data_dir)
    client = FakeClient(store)
    app = Host(client)
    async with app.run_test(size=(120, 40)) as pilot:
        sidebar = app.query_one(TestSidebar)
        await sidebar.render_contacts_and_repeaters()
        check("no stars initially", all("★" not in t for t in repeater_buttons(app)))
        check("sorted by advert desc", repeater_buttons(app) == ["Rep-Å", "Rep-Ö"])

        store.toggle_favorite(KIND_CONTACT, KEY_A)  # favorite Rep-Ö (last_advert=10)
        await sidebar.render_contacts_and_repeaters()
        buttons = repeater_buttons(app)
        check("star prefix on favorited repeater", any("★" in t and "Rep-Ö" in t for t in buttons))
        check("favorited repeater sorted first", "Rep-Ö" in buttons[0] and "★" in buttons[0])

        # un-favorite again so the dashboard starts with an empty star
        store.toggle_favorite(KIND_CONTACT, KEY_A)

        # ---- Phase 2: dashboard star toggle ------------------------------
        rep = Repeater(client, PK_A)
        rep.repeater_name = "Rep-Ö"
        rep.permissions = 0
        dashboard = RepeaterDashboard(rep)
        await app.screen.mount(dashboard)
        await pilot.pause()

        star = app.query_one("#rep_favorite")
        check("dashboard star starts ☆", "☆" in str(star.render()))
        # Layout puts the star off the clickable region in this harness,
        # so post the Click message directly (handler + persistence tested).
        star.post_message(events.Click(star, 0, 0, 0, 0, 1, False, False, False))
        await pilot.pause()
        check("click → ★", "★" in str(star.render()))
        check("persisted as favorite", store.is_favorite(KIND_CONTACT, KEY_A))
        star.post_message(events.Click(star, 0, 0, 0, 0, 1, False, False, False))
        await pilot.pause()
        check("click again → ☆", "☆" in str(star.render()))
        check("un-favorite persisted", not store.is_favorite(KIND_CONTACT, KEY_A))

    # ---- Phase 3: restart with fresh Store ------------------------------
    store2 = Store(data_dir)
    store2.toggle_favorite(KIND_CONTACT, KEY_A)
    client2 = FakeClient(store2)
    app2 = Host(client2)
    async with app2.run_test(size=(120, 40)) as pilot2:
        rep2 = Repeater(client2, PK_A)
        rep2.repeater_name = "Rep-Ö"
        rep2.permissions = 0
        dashboard2 = RepeaterDashboard(rep2)
        await app2.screen.mount(dashboard2)
        await pilot2.pause()
        check("star restored ★ after restart", "★" in str(app2.query_one("#rep_favorite").render()))

    print()
    if failures:
        print(f"{len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("All repeater-favorite checks passed.")


if __name__ == "__main__":
    asyncio.run(main())
