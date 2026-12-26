"""Headless smoke test for the Settings device info table."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from textual.widgets import DataTable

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
        table = settings.query_one("#device_info_table", DataTable)
        refresh = settings.query_one("#refresh_device_info")
        assert table is not None and refresh is not None

        # Empty device_info -> placeholder row
        assert table.row_count == 1, f"expected 1 placeholder row, got {table.row_count}"
        cell = str(table.get_cell_at((0, 0)))
        assert "No device info" in cell, f"unexpected cell: {cell!r}"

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
        settings._update_device_info_table()
        await pilot.pause()

        # One row per field (9 fields in the test payload; header excluded)
        assert table.row_count == 9, f"expected 9 rows, got {table.row_count}"
        cells = {(str(table.get_cell_at((r, 0))), str(table.get_cell_at((r, 1))))
                 for r in range(table.row_count)}
        for expected in (
            ("Model", "T1000-E"),
            ("Max channels", "8"),
            ("Repeater mode", "yes"),
            ("BLE PIN", "123456"),
        ):
            assert expected in cells, f"missing {expected!r} in {cells!r}"

        # max_channels property
        assert client.max_channels == 8
        client.device_info = {}
        assert client.max_channels == 8  # fallback

        print("SETTINGS DEVICE INFO: ALL OK")


asyncio.run(main())
