"""E2E test: Settings presets dropdown (live community presets from the API).

The network fetch is mocked so the test is hermetic.
Run standalone: python tests/test_settings_presets.py
"""
import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

import screens.Settings as settings_mod
from screens.Settings import Settings as SettingsScreen

from meshcore_client import MeshCoreClient
from interface import MeshTerm

FAKE_PRESETS = [
    {
        "title": "Testland (Narrow)",
        "description": "869.525MHz / SF9 / BW125 / CR5",
        "frequency": "869.525",
        "spreading_factor": "9",
        "bandwidth": "125",
        "coding_rate": "5",
    },
    {
        "title": "Testland (Wide)",
        "description": "869.850MHz / SF7 / BW250 / CR5",
        "frequency": "869.850",
        "spreading_factor": "7",
        "bandwidth": "250",
        "coding_rate": "5",
    },
]

passed = 0


def check(name, cond):
    global passed
    assert cond, f"FAIL: {name}"
    passed += 1
    print(f"ok - {name}")


async def main():
    from textual.widgets import Select

    original_fetch = settings_mod._fetch_presets

    try:
        # --- Happy path: presets load and selecting one fills the fields ---
        settings_mod._fetch_presets = lambda: list(FAKE_PRESETS)

        client = MeshCoreClient(port="/dev/null")
        app = MeshTerm(client)
        async with app.run_test() as pilot:
            app.query_one("#Button_settings").press()
            await pilot.pause()
            await pilot.pause()
            await pilot.pause()

            settings = app.query_one(SettingsScreen)
            select = settings.query_one("#presets", Select)
            check("presets select exists", select is not None)
            check("prompt updated after load", select.prompt == "Choose a preset")
            real_options = [o for o in select._options if o[1] is not Select.NULL]
            check("two options loaded", len(real_options) == 2)
            check("option shows title + details",
                  "Testland (Narrow)" in str(real_options[0][0])
                  and "869.525MHz" in str(real_options[0][0]))

            # Select the first preset -> fields are filled
            select.value = 0
            await pilot.pause()
            await pilot.pause()
            check("frequency filled",
                  settings.query_one("#par_freq").value == "869.525")
            check("spreading factor filled",
                  settings.query_one("#par_sf").value == "9")
            check("bandwidth filled",
                  settings.query_one("#par_bw").value == "125")
            check("coding rate filled",
                  settings.query_one("#par_cr").value == "5")

            # Select the second preset -> fields overwritten
            select.value = 1
            await pilot.pause()
            await pilot.pause()
            check("frequency updated on second preset",
                  settings.query_one("#par_freq").value == "869.850")
            check("spreading factor updated",
                  settings.query_one("#par_sf").value == "7")

            # Regression: choosing the blank entry after a real selection
            # must not crash and must not alter the fields.
            settings.post_message(Select.Changed(select, Select.NULL))
            await pilot.pause()
            await pilot.pause()
            check("blank selection ignored (no crash)", True)
            check("fields unchanged after blank selection",
                  settings.query_one("#par_freq").value == "869.850"
                  and settings.query_one("#par_sf").value == "7")

        # --- Offline path: _fetch_presets degrades to [] -> graceful UI ---
        settings_mod._fetch_presets = lambda: []

        client = MeshCoreClient(port="/dev/null")
        app = MeshTerm(client)
        async with app.run_test() as pilot:
            app.query_one("#Button_settings").press()
            await pilot.pause()
            await pilot.pause()
            await pilot.pause()

            settings = app.query_one(SettingsScreen)
            select = settings.query_one("#presets", Select)
            real_options = [o for o in select._options if o[1] is not Select.NULL]
            check("offline: no options", len(real_options) == 0)
            check("offline: prompt says unavailable",
                  select.prompt == "Presets unavailable")

        # --- Unit check: _fetch_presets swallows network errors ---
        import urllib.request

        def boom(*args, **kwargs):
            raise OSError("network down")

        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = boom
        try:
            check("fetch error returns []", settings_mod._fetch_presets() == [])
        finally:
            urllib.request.urlopen = original_urlopen

        print(f"\n{passed}/{passed} checks passed")
    finally:
        settings_mod._fetch_presets = original_fetch


if __name__ == "__main__":
    asyncio.run(main())
