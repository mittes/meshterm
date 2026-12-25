"""E2E test: Settings port dropdown (▼) -> PortPicker -> selection persists.

Run standalone: python tests/test_settings_port.py
"""
import asyncio
import json
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

import storage
import serial.tools.list_ports as list_ports_mod

from screens.port_picker import PortPicker
from screens.Settings import Settings as SettingsScreen

from meshcore_client import MeshCoreClient
from interface import MeshTerm


class FakePort:
    def __init__(self, device):
        self.device = device


FAKE_PORTS = ["/dev/ttyACM0", "/dev/ttyS0", "/dev/ttyS1", "/dev/ttyUSB0"]


def fake_comports():
    return [FakePort(d) for d in FAKE_PORTS]


passed = 0


def check(name, cond):
    global passed
    assert cond, f"FAIL: {name}"
    passed += 1
    print(f"ok - {name}")


async def main():
    # Mock port enumeration and redirect config writes to a temp file so the
    # real config.json is never touched.
    list_ports_mod.comports = fake_comports
    tmp_config = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "_tmp_test_config.json"
    )
    if os.path.exists(tmp_config):
        os.unlink(tmp_config)
    storage.CONFIG_FILENAME = tmp_config

    try:
        client = MeshCoreClient(port="/dev/ttyACM0")
        app = MeshTerm(client)
        async with app.run_test() as pilot:
            # Open the settings tab
            app.query_one("#Button_settings").press()
            await pilot.pause()
            await pilot.pause()

            settings = app.query_one(SettingsScreen)
            port_input = settings.query_one("#port")
            check("port input exists", port_input is not None)
            check("dropdown button exists", settings.query_one("#port_list") is not None)

            # --- Open the picker ---
            settings.query_one("#port_list").press()
            await pilot.pause()
            await pilot.pause()
            await pilot.pause()
            check("PortPicker opened", isinstance(app.screen, PortPicker))

            from textual.widgets import OptionList
            options = app.screen.query_one("#port-options", OptionList)
            listed = [options.get_option_at_index(i).prompt
                      for i in range(options.option_count)]
            check("ttyS* filtered out",
                  listed == ["/dev/ttyACM0", "/dev/ttyUSB0"])
            check("current port listed first", listed[0] == "/dev/ttyACM0")
            check("current port highlighted",
                  options.highlighted == 0)

            # --- Select a different port (cursor down + enter) ---
            options.action_cursor_down()
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            await pilot.pause()
            await pilot.pause()
            check("picker closed after selection",
                  not isinstance(app.screen, PortPicker))
            check("input updated", port_input.value == "/dev/ttyUSB0")
            check("client.port updated", client.port == "/dev/ttyUSB0")
            check("config.json written", os.path.exists(tmp_config))
            with open(tmp_config) as f:
                cfg = json.load(f)
            check("config contains new port", cfg.get("port") == "/dev/ttyUSB0")

            # --- Undetected current port is still listed first ---
            client.port = "/dev/ttyUSB9"
            settings.query_one("#port_list").press()
            await pilot.pause()
            await pilot.pause()
            await pilot.pause()
            check("picker reopened", isinstance(app.screen, PortPicker))
            options = app.screen.query_one("#port-options", OptionList)
            listed = [options.get_option_at_index(i).prompt
                      for i in range(options.option_count)]
            check("undetected current port first",
                  listed == ["/dev/ttyUSB9", "/dev/ttyACM0", "/dev/ttyUSB0"])

            # --- Escape cancels without changes ---
            await pilot.press("escape")
            await pilot.pause()
            await pilot.pause()
            check("escape closes picker", not isinstance(app.screen, PortPicker))
            check("port unchanged after cancel", client.port == "/dev/ttyUSB9")
            check("input unchanged after cancel",
                  port_input.value == "/dev/ttyUSB0")

        print(f"\n{passed}/{passed} checks passed")
    finally:
        if os.path.exists(tmp_config):
            os.unlink(tmp_config)


if __name__ == "__main__":
    asyncio.run(main())