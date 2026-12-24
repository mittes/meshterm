"""Headless smoke test for the Settings device info section."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from meshcore_client import MeshCoreClient
from interface import MeshTerm


async def main():
    client = MeshCoreClient(port="/dev/null")
    app = MeshTerm(client)
    async with app.run_test() as pilot:
        # Open the settings tab via the sidebar button
        app.query_one("#Button_settings").press()
        await pilot.pause()
        await pilot.pause()

        # Locate the Settings screen
        from screens.Settings import Settings as SettingsScreen
        settings = app.query_one(SettingsScreen)
        assert settings is not None

        # Device info widgets exist
        info = settings.query_one("#device_info")
        refresh = settings.query_one("#refresh_device_info")
        assert info is not None and refresh is not None

        # Empty device_info -> placeholder text
        text = info.render().plain if hasattr(info.render(), "plain") else str(info.render())
        assert "No device info" in text, f"unexpected text: {text!r}"

        # Simulate populated device_info and re-render
        client.device_info = {
            "fw ver": 12,
            "max_contacts": 40,
            "max_channels": 8,
            "ble_pin": 123456,
            "fw_build": "abc123",
            "model": "T1000-E",
            "ver": "1.2",
            "repeat": True,
            "path_hash_mode": 0,
        }
        settings.query_one("#device_info").update(settings._device_info_text())
        await pilot.pause()
        text = info.render().plain if hasattr(info.render(), "plain") else str(info.render())
        for expected in ("Model: T1000-E", "Max channels: 8", "Repeater mode: yes", "BLE PIN: 123456"):
            assert expected in text, f"missing {expected!r} in {text!r}"

        # max_channels property
        assert client.max_channels == 8
        client.device_info = {}
        assert client.max_channels == 8  # fallback

        print("SETTINGS DEVICE INFO: ALL OK")


asyncio.run(main())
