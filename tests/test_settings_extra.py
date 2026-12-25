"""Headless tests for the extra Settings fields: position, advert location
sharing, path hash size, region scope and advert intervals."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from meshcore_client import MeshCoreClient
from interface import MeshTerm
from screens.Settings import Settings as SettingsScreen
from textual.widgets import Input, Select, Checkbox


def install_recorders(client, calls):
    """Replace every setting-writing client method with a recorder."""
    def make(name):
        async def fake(*args):
            calls.append((name,) + args)
            return True
        return fake

    client.save_radio_settings = make("save_radio_settings")
    client.set_position = make("set_position")
    client.sync_position_from_gps = make("sync_position_from_gps")
    client.set_advert_location = make("set_advert_location")
    client.set_path_hash_mode = make("set_path_hash_mode")
    client.set_default_flood_scope = make("set_default_flood_scope")
    client.set_flood_advert_interval = make("set_flood_advert_interval")
    client.set_zero_hop_interval = make("set_zero_hop_interval")


def names(calls):
    return [c[0] for c in calls]


async def settle(pilot, calls, app, stable=5):
    """Wait until the save worker has finished.

    A fixed number of ``pilot.pause()`` calls is not enough: the handler
    awaits several client calls and each await yields to the event loop.
    Instead we poll until the recorded calls and the number of toast
    notifications have been unchanged for ``stable`` consecutive checks.
    """
    prev = (len(calls), len(app._notifications))
    same = 0
    for _ in range(400):
        await pilot.pause()
        await asyncio.sleep(0.01)
        cur = (len(calls), len(app._notifications))
        same = same + 1 if cur == prev else 0
        prev = cur
        if same >= stable:
            return
    raise TimeoutError("save worker did not settle")


def notif_text(app):
    """Markup text of the most recent toast notification ("" if none)."""
    notes = list(app._notifications)
    if not notes:
        return ""
    return str(notes[-1].message)


async def main():
    client = MeshCoreClient(port="/dev/null")
    # Pretend we are connected so the Save button is enabled and the
    # save_settings guard passes.
    client.connected = True
    client.mc = object()
    client.node_info = {
        "name": "TestNode",
        "public_key": "ab" * 32,
        "radio_freq": 869.525,
        "radio_bw": 62.5,
        "radio_sf": 9,
        "radio_cr": 5,
        "tx_power": 17,
        "max_tx_power": 20,
        "adv_loc_policy": 1,
    }

    calls = []
    install_recorders(client, calls)

    # MeshTerm.on_mount() calls client.start(), which would run the real
    # connection loop against /dev/null and race the fake connected state
    # (it sets connected=False when the serial open fails). Stub it out.
    async def no_start():
        pass

    client.start = no_start

    # The sidebar polls load_contacts()/load_channels() on a timer; the fake
    # mc = object() has no .commands, so stub those out as well.
    async def no_load(*args, **kwargs):
        pass

    client.load_contacts = no_load
    client.load_channels = no_load

    app = MeshTerm(client)
    async with app.run_test() as pilot:
        app.query_one("#Button_settings").press()
        await pilot.pause()
        await pilot.pause()

        settings = app.query_one(SettingsScreen)

        # --- 1. All new widgets exist ---
        for wid in ("#pos_source", "#pos_lat", "#pos_lon", "#pos_share",
                    "#path_hash", "#region_scope", "#adv_interval",
                    "#zero_hop_interval"):
            assert settings.query_one(wid) is not None, f"missing {wid}"

        # Checkbox reflects the current adv_loc_policy from SELF_INFO
        assert settings.query_one("#pos_share", Checkbox).value is True
        # Position source defaults to manual, path hash left unchanged
        assert settings.query_one("#pos_source", Select).value == "manual"
        assert settings.query_one("#path_hash", Select).value is Select.NULL

        # --- 2. Save with every field filled in ---
        settings.query_one("#pos_lat", Input).value = "59.3293"
        settings.query_one("#pos_lon", Input).value = "18.0686"
        settings.query_one("#path_hash", Select).value = 2
        settings.query_one("#region_scope", Input).value = "EU"
        settings.query_one("#adv_interval", Input).value = "48"
        settings.query_one("#zero_hop_interval", Input).value = "120"
        app.clear_notifications()
        settings.query_one("#save_settings").press()
        await settle(pilot, calls, app)

        assert names(calls) == [
            "save_radio_settings",
            "set_position",
            "set_advert_location",
            "set_path_hash_mode",
            "set_default_flood_scope",
            "set_flood_advert_interval",
            "set_zero_hop_interval",
        ], f"unexpected call order: {names(calls)}"
        assert calls[0] == ("save_radio_settings", "TestNode", 869.525, 62.5, 9, 5, 17)
        assert calls[1] == ("set_position", 59.3293, 18.0686)
        assert calls[2] == ("set_advert_location", True)
        assert calls[3] == ("set_path_hash_mode", 2)
        assert calls[4] == ("set_default_flood_scope", "EU")
        assert calls[5] == ("set_flood_advert_interval", 48)
        assert calls[6] == ("set_zero_hop_interval", 120)
        assert "Saved" in notif_text(app)

        # --- 3. GPS source syncs instead of writing manual coords ---
        calls.clear()
        settings.query_one("#pos_source", Select).value = "gps"
        app.clear_notifications()
        settings.query_one("#save_settings").press()
        await settle(pilot, calls, app)
        assert "sync_position_from_gps" in names(calls)
        assert "set_position" not in names(calls)

        # --- 4. Empty optional fields are skipped ---
        calls.clear()
        settings.query_one("#pos_source", Select).value = "manual"
        settings.query_one("#pos_lat", Input).value = ""
        settings.query_one("#pos_lon", Input).value = ""
        settings.query_one("#path_hash", Select).value = Select.NULL
        settings.query_one("#region_scope", Input).value = ""
        settings.query_one("#adv_interval", Input).value = ""
        settings.query_one("#zero_hop_interval", Input).value = ""
        app.clear_notifications()
        settings.query_one("#save_settings").press()
        await settle(pilot, calls, app)
        assert names(calls) == ["save_radio_settings", "set_advert_location"], \
            f"unexpected calls: {names(calls)}"

        # --- 5. Validation rejects bad input without touching the radio ---
        calls.clear()
        settings.query_one("#pos_lat", Input).value = "abc"
        settings.query_one("#pos_lon", Input).value = "18.0"
        app.clear_notifications()
        settings.query_one("#save_settings").press()
        await settle(pilot, calls, app)
        assert calls == [], f"no calls expected, got {calls}"
        assert "numbers" in notif_text(app)

        settings.query_one("#pos_lat", Input).value = "91"
        settings.query_one("#pos_lon", Input).value = "18.0"
        app.clear_notifications()
        settings.query_one("#save_settings").press()
        await settle(pilot, calls, app)
        assert calls == []
        assert "-90..90" in notif_text(app)

        settings.query_one("#pos_lat", Input).value = ""
        settings.query_one("#adv_interval", Input).value = "2"
        app.clear_notifications()
        settings.query_one("#save_settings").press()
        await settle(pilot, calls, app)
        assert calls == []
        assert "3-168" in notif_text(app)

        settings.query_one("#adv_interval", Input).value = ""
        settings.query_one("#zero_hop_interval", Input).value = "30"
        app.clear_notifications()
        settings.query_one("#save_settings").press()
        await settle(pilot, calls, app)
        assert calls == []
        assert "60-240" in notif_text(app)

        # --- 6. Partial failure is reported ---
        calls.clear()
        settings.query_one("#zero_hop_interval", Input).value = ""

        async def fail_position(*args):
            calls.append(("set_position",) + args)
            return False

        client.set_position = fail_position
        settings.query_one("#pos_lat", Input).value = "59.0"
        settings.query_one("#pos_lon", Input).value = "18.0"
        app.clear_notifications()
        settings.query_one("#save_settings").press()
        await settle(pilot, calls, app)
        assert "Radio saved, but failed" in notif_text(app)
        assert "position" in notif_text(app)

        print("SETTINGS EXTRA FIELDS: ALL OK")


asyncio.run(main())
