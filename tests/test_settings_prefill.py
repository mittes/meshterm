"""Headless tests for Settings pre-filling from the radio.

Covers both halves of the pre-fill feature:
  1. MeshCoreClient.get_current_settings() parses the firmware CLI
     'get ...' replies (via meshcore_client.cli.get_cli_value) into a
     plain dict.
  2. The Settings screen fills its remaining radio-backed fields from that
     dict, including when the radio connects after Settings was opened.
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from meshcore import EventType
from textual.widgets import Checkbox, Input, Select

from interface.interface import MeshTerm
from meshcore_client import MeshCoreClient
from meshcore_client.cli import run_cli
from screens.Settings import Settings as SettingsScreen


class FakeRes:
    """Minimal stand-in for a meshcore command response."""

    def __init__(self, type_, payload=None):
        self.type = type_
        self.payload = payload or {}


class FakeCommands:
    """Answers run_cli_command() from a canned mapping and records calls."""

    def __init__(self, replies):
        self.replies = replies
        self.seen = []

    async def run_cli_command(self, cmd):
        self.seen.append(cmd)
        return self.replies.get(cmd, FakeRes(EventType.ERROR))


def fake_client():
    client = MeshCoreClient(port="/dev/null")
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

    # Stub out the connection loop and sidebar polling; the fake mc = object()
    # has no .commands.
    async def noop(*args, **kwargs):
        pass

    client.start = noop
    client.load_contacts = noop
    client.load_channels = noop
    return client


async def test_client_parsing():
    """get_current_settings() turns '> value' CLI replies into a dict."""
    client = MeshCoreClient(port="/dev/null")
    client.connected = True
    replies = {
        "get advert.loc": FakeRes(EventType.CLI_REPLY, {"text": "> share"}),
        "get lat": FakeRes(EventType.CLI_REPLY, {"text": "> 59.329300"}),
        "get lon": FakeRes(EventType.CLI_REPLY, {"text": "> 18.068500"}),
    }
    client.mc = type("MC", (), {"commands": FakeCommands(replies)})()

    vals = await client.get_current_settings()
    assert vals["advert_loc_share"] is True, vals
    assert abs(vals["lat"] - 59.3293) < 1e-9 and abs(vals["lon"] - 18.0685) < 1e-9, vals

    # Unknown/error CLI replies leave values absent, so the screen keeps its
    # 'empty = unchanged' semantics.
    client.mc = type("MC", (), {"commands": FakeCommands({})})()
    vals = await client.get_current_settings()
    assert "advert_loc_share" not in vals and "lat" not in vals, vals

    # Error text returned as CLI_REPLY must also be recognised by run_cli.
    for text in ("Unknown command", "??: foo", "unknown config: foo", "xx|Unknown command", "Error: bad params"):
        commands = FakeCommands(
            {
                "gps setloc": FakeRes(EventType.CLI_REPLY, {"text": text}),
            }
        )
        client.mc = type("MC", (), {"commands": commands})()
        assert await run_cli(client.mc, "gps setloc") is False, text

    commands = FakeCommands(
        {
            "gps setloc": FakeRes(EventType.CLI_REPLY, {"text": "> OK"}),
        }
    )
    client.mc = type("MC", (), {"commands": commands})()
    assert await run_cli(client.mc, "gps setloc") is True

    # Offline clients report nothing.
    client.connected = False
    vals = await client.get_current_settings()
    assert vals == {}, vals


async def test_screen_prefill():
    """The Settings screen fills its fields from get_current_settings()."""
    client = fake_client()
    client.connected = True
    client.mc = object()

    async def fake_get_current_settings():
        return {
            "flood_scope": "EU",
            "advert_loc_share": False,
        }

    client.get_current_settings = fake_get_current_settings

    app = MeshTerm(client)
    async with app.run_test() as pilot:
        app.query_one("#Button_settings").press()
        await pilot.pause()
        await pilot.pause()

        settings = app.query_one(SettingsScreen)

        # The pre-fill runs in a background worker started on mount; wait
        # for it to land instead of assuming a fixed number of pauses.
        scope = settings.query_one("#region_scope", Input)
        for _ in range(200):
            if scope.value == "EU":
                break
            await pilot.pause()
            await asyncio.sleep(0.01)
        else:
            raise TimeoutError("region scope was not pre-filled")

        assert scope.value == "EU"
        # advert_loc_share False must flip the checkbox off its node_info
        # default (adv_loc_policy 1 -> checked).
        assert settings.query_one("#pos_share", Checkbox).value is False
        # Fields absent from the reply keep their defaults.
        assert settings.query_one("#pos_lat", Input).value == ""
        assert settings.query_one("#pos_lon", Input).value == ""


async def test_screen_late_connect():
    """Settings opened before connecting refreshes once the radio connects."""
    client = fake_client()
    client.connected = False
    settings_reply = [{"path_hash": 1, "flood_scope": "EU"}]

    async def fake_get_current_settings():
        return settings_reply[0]

    client.get_current_settings = fake_get_current_settings

    app = MeshTerm(client)
    async with app.run_test() as pilot:
        app.query_one("#Button_settings").press()
        await pilot.pause()
        await pilot.pause()

        settings = app.query_one(SettingsScreen)
        assert settings.query_one("#region_scope", Input).value == ""
        assert settings.query_one("#path_hash", Select).value is Select.NULL

        # Radio connects after Settings was already open (status notification
        # drives the pre-fill, not polling of client.connected).
        client.mc = object()
        client.connected = True
        client.notify("connected", "Radio connected")
        for _ in range(150):
            await pilot.pause()
            if settings.query_one("#path_hash", Select).value == 1:
                break
            await asyncio.sleep(0.01)
        else:
            raise TimeoutError("pre-fill did not run after late connect")

        assert settings.query_one("#path_hash", Select).value == 1
        assert settings.query_one("#region_scope", Input).value == "EU"


async def main():
    await test_client_parsing()
    await test_screen_prefill()
    await test_screen_late_connect()
    print("SETTINGS PREFILL: ALL OK")


asyncio.run(main())
