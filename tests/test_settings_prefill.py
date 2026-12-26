"""Headless tests for Settings pre-filling from the radio.

Covers both halves of the advert-interval pre-fill feature:
  1. MeshCoreClient.get_current_settings() parses the firmware CLI
     'get ...' replies (via _get_cli_value) into a plain dict.
  2. The Settings screen fills its input fields from that dict when it
     mounts with a connected client ('empty = unchanged' semantics).
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from meshcore import EventType
from meshcore_client import MeshCoreClient
from interface import MeshTerm
from screens.Settings import Settings as SettingsScreen
from textual.widgets import Input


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


async def test_client_parsing():
    """get_current_settings() turns '> value' CLI replies into a dict."""
    client = MeshCoreClient(port="/dev/null")
    client.connected = True
    replies = {
        "get flood.advert.interval": FakeRes(EventType.CLI_REPLY, {"text": "> 24"}),
        "get advert.interval": FakeRes(EventType.CLI_REPLY, {"text": "> 180"}),
        "get advert.loc": FakeRes(EventType.CLI_REPLY, {"text": "> share"}),
        "get lat": FakeRes(EventType.CLI_REPLY, {"text": "> 59.329300"}),
        "get lon": FakeRes(EventType.CLI_REPLY, {"text": "> 18.068500"}),
    }
    client.mc = type("MC", (), {"commands": FakeCommands(replies)})()

    vals = await client.get_current_settings()
    assert vals["flood_advert_interval"] == 24, vals
    assert vals["zero_hop_interval"] == 180, vals
    assert vals["advert_loc_share"] is True, vals
    assert abs(vals["lat"] - 59.3293) < 1e-9 and abs(vals["lon"] - 18.0685) < 1e-9, vals

    # Unknown commands answer without the '> ' prefix and must be absent,
    # so the screen keeps its 'empty = unchanged' semantics.
    client.mc = type("MC", (), {"commands": FakeCommands({})})()
    vals = await client.get_current_settings()
    assert "flood_advert_interval" not in vals, vals
    assert "zero_hop_interval" not in vals, vals

    # Garbage values are dropped instead of crashing the reader.
    replies = {
        "get flood.advert.interval": FakeRes(EventType.CLI_REPLY, {"text": "> not-a-number"}),
        "get advert.interval": FakeRes(EventType.CLI_REPLY, {"text": "> 12"}),
    }
    client.mc = type("MC", (), {"commands": FakeCommands(replies)})()
    vals = await client.get_current_settings()
    assert "flood_advert_interval" not in vals, vals
    assert vals["zero_hop_interval"] == 12, vals

    # Offline clients report nothing.
    client.connected = False
    vals = await client.get_current_settings()
    assert vals == {}, vals


async def test_screen_prefill():
    """The Settings screen fills its fields from get_current_settings()."""
    client = MeshCoreClient(port="/dev/null")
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

    async def fake_get_current_settings():
        return {
            "flood_advert_interval": 48,
            "zero_hop_interval": 120,
            "flood_scope": "EU",
            "advert_loc_share": False,
        }

    client.get_current_settings = fake_get_current_settings

    # Stub out the connection loop and sidebar polling like the other
    # Settings tests do; the fake mc = object() has no .commands.
    async def noop(*args, **kwargs):
        pass

    client.start = noop
    client.load_contacts = noop
    client.load_channels = noop

    app = MeshTerm(client)
    async with app.run_test() as pilot:
        app.query_one("#Button_settings").press()
        await pilot.pause()
        await pilot.pause()

        settings = app.query_one(SettingsScreen)

        # The pre-fill runs in a background worker started on mount; wait
        # for it to land instead of assuming a fixed number of pauses.
        adv = settings.query_one("#adv_interval", Input)
        for _ in range(200):
            if adv.value == "48":
                break
            await pilot.pause()
            await asyncio.sleep(0.01)
        else:
            raise TimeoutError("advert interval was not pre-filled")

        assert adv.value == "48"
        assert settings.query_one("#zero_hop_interval", Input).value == "120"
        assert settings.query_one("#region_scope", Input).value == "EU"
        # advert_loc_share False must flip the checkbox off its node_info
        # default (adv_loc_policy 1 -> checked).
        from textual.widgets import Checkbox
        assert settings.query_one("#pos_share", Checkbox).value is False
        # Fields absent from the reply keep their defaults.
        assert settings.query_one("#pos_lat", Input).value == ""
        assert settings.query_one("#pos_lon", Input).value == ""


async def main():
    await test_client_parsing()
    await test_screen_prefill()
    print("SETTINGS PREFILL: ALL OK")


asyncio.run(main())