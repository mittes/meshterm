"""Headless smoke test for the Add Channel/Contact tab.

Uses Button.press() (posts Button.Pressed directly) instead of pilot.click
so the test is deterministic and independent of hit-testing/timing.
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from interface.interface import MeshTerm
from meshcore_client import MeshCoreClient


async def main():
    client = MeshCoreClient(port="/dev/null")
    app = MeshTerm(client)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()

        # Open the add tab via the sidebar button
        add_btn = app.query_one("#add")
        add_btn.disabled = False
        add_btn.press()
        await pilot.pause()
        await pilot.pause()

        tabs = app.query_one("TabbedContent")
        assert tabs.query("#add_contact"), "add tab not mounted"

        form = app.screen.query_one("#add_contact_form")
        status = form.query_one("#add-status")

        # (submit buttons are disabled while disconnected; enable to test forms)
        hashtag_submit = form.query_one("#hashtag_submit")
        private_submit = form.query_one("#private_submit")
        contact_submit = form.query_one("#contact_submit")
        for btn in (hashtag_submit, private_submit, contact_submit):
            btn.disabled = False

        # --- Hashtag channel pane ---
        hashtag_name = form.query_one("#hashtag_name")

        # Step 1: empty name -> error
        hashtag_submit.press()
        await pilot.pause()
        assert "required" in status.render().plain.lower(), "no error for empty name"

        # Step 2: valid name but disconnected -> graceful failure
        hashtag_name.value = "test"
        await pilot.pause()
        hashtag_submit.press()
        await pilot.pause()
        assert "fail" in status.render().plain.lower(), "no failure message while disconnected"

        # --- Private channel pane ---
        private_name = form.query_one("#private_name")
        private_secret = form.query_one("#private_secret_key")

        # Generate secret fills 32 hex chars
        form.query_one("#private_generate").press()
        await pilot.pause()
        assert len(private_secret.value) == 32, "generate did not fill secret"

        # Invalid hex -> error
        private_name.value = "priv"
        private_secret.value = "zz"
        await pilot.pause()
        private_submit.press()
        await pilot.pause()
        assert "hex" in status.render().plain.lower(), "no error for bad hex secret"

        # Wrong length -> error
        private_secret.value = "ab" * 8
        await pilot.pause()
        private_submit.press()
        await pilot.pause()
        assert "32 hex" in status.render().plain.lower(), "no error for short secret"

        # Valid but disconnected -> graceful failure
        private_secret.value = "ab" * 16
        await pilot.pause()
        private_submit.press()
        await pilot.pause()
        assert "fail" in status.render().plain.lower(), "no failure message while disconnected"

        # --- Contact pane ---
        contact_name = form.query_one("#contact_name")
        pubkey_input = form.query_one("#contact_pubkey")
        contact_type = form.query_one("#contact_type")

        # Step 1: empty name -> error
        contact_submit.press()
        await pilot.pause()
        assert "required" in status.render().plain.lower(), "no error for empty name"

        # Step 2: invalid pubkey -> error
        contact_name.value = "Test"
        pubkey_input.value = "zzz"
        await pilot.pause()
        contact_submit.press()
        await pilot.pause()
        assert "64 hex" in status.render().plain.lower(), "no error for bad pubkey"

        # Step 3: valid pubkey but disconnected -> graceful failure
        pubkey_input.value = "ab" * 32
        await pilot.pause()
        contact_submit.press()
        await pilot.pause()
        assert "fail" in status.render().plain.lower(), "no failure message while disconnected"

        # Step 4: contact type select is wired (default client)
        assert contact_type.value == "client", "contact type select lost default"

        # Step 5: cancel closes the tab (action_close_tab defers removal)
        cancel = form.query_one(".cancel")
        cancel.press()
        await asyncio.sleep(0.2)
        await pilot.pause()
        # query() returns a DOMQuery (never None); it's falsy when empty
        assert not tabs.query("#add_contact"), "tab not closed after cancel"

        # Step 6: re-open works
        add_btn.press()
        await pilot.pause()
        await pilot.pause()
        assert app.screen.query_one("#add_contact_form") is not None, "re-open failed"

    print("ALL OK")


asyncio.run(main())
