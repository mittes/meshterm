"""Regression tests for P0.5: fresh channel/contact state and centralized lookups."""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore import EventType

from meshcore_client import MeshCoreClient

ok = True


def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL") + " " + name)
    ok = ok and cond


class FakeRes:
    def __init__(self, type_, payload=None):
        self.type = type_
        self.payload = payload or {}


class FakeCommands:
    def __init__(self, channels):
        self.channels = channels

    async def get_channel(self, idx):
        if idx not in self.channels:
            return FakeRes(EventType.ERROR)
        return FakeRes(EventType.OK, self.channels[idx])


class FakeMC:
    def __init__(self, commands, contacts=None):
        self.commands = commands
        self._contacts = contacts or {}

    def get_contact_by_key_prefix(self, prefix):
        for contact in self._contacts.values():
            if contact.get("public_key", "").lower().startswith(prefix.lower()):
                return contact
        return None

    def get_contact_by_name(self, name):
        for contact in self._contacts.values():
            if contact.get("adv_name", "").lower() == name.lower():
                return contact
        return None

    async def disconnect(self):
        pass


async def test_channel_cache_rebuild():
    client = MeshCoreClient(port="/dev/null")
    client.channels = {
        0: {"channel_idx": 0, "channel_name": "Old 0"},
        3: {"channel_idx": 3, "channel_name": "Stale 3"},
    }
    client.channels_messages = {3: [{"text": "unread"}]}
    client.node_info = {"name": "Radio1"}

    # Reconnect to a radio with a different channel layout.
    client.mc = FakeMC(
        FakeCommands(
            {
                0: {"channel_idx": 0, "channel_name": "New 0"},
                1: {"channel_idx": 1, "channel_name": "New 1"},
            }
        )
    )
    await client.load_channels()
    check("stale channels dropped", 3 not in client.channels)
    check(
        "new channels loaded",
        set(client.channels) == {0, 1}
        and client.channels[0]["channel_name"] == "New 0"
        and client.channels[1]["channel_name"] == "New 1",
    )
    check("unread buffers preserved", client.channels_messages[3] == [{"text": "unread"}])

    # Empty radio -> empty channel book.
    client.mc = FakeMC(FakeCommands({}))
    await client.load_channels()
    check("empty radio clears channels", client.channels == {})


async def test_disconnect_clears_state():
    client = MeshCoreClient(port="/dev/null")
    client.mc = FakeMC(FakeCommands({}))
    client.connected = True
    client.channels = {1: {"channel_idx": 1, "channel_name": "Chan"}}
    client.contacts = {"aa11": {"public_key": "aa" * 32, "adv_name": "Alice"}}
    client.channels_messages = {1: [{"text": "c1"}]}
    client.contacts_messages = {"aa11": [{"text": "d1"}]}

    seen = []
    client.on_status = lambda s, m: seen.append((s, m))
    await client.disconnect(shutdown=False)

    check("channels cleared on disconnect", client.channels == {})
    check("contacts cleared on disconnect", client.contacts == {})
    check("channel message buffer preserved", client.channels_messages == {1: [{"text": "c1"}]})
    check("contact message buffer preserved", client.contacts_messages == {"aa11": [{"text": "d1"}]})
    check("status notification still sent", seen == [("disconnected", "Manual disconnect")])


async def test_centralized_contact_lookup():
    client = MeshCoreClient(port="/dev/null")
    pk = "aa" * 32
    snapshot = {pk[:12]: {"public_key": pk, "adv_name": "Alice"}}
    client.contacts = snapshot
    live = {"public_key": "bb" * 32, "adv_name": "Live Bob"}
    client.mc = FakeMC(FakeCommands({}), {"bb" * 32: live})

    check("live mc book preferred", client.get_contact_by_key_prefix("bb" * 6) == live)
    check("live name lookup", client.get_contact_by_name("Live Bob") == live)
    check("contact_name uses centralized lookup", client.contact_name("bb" * 6) == "Live Bob")

    # Disconnected / no mc: fall back to the cached snapshot.
    client.mc = None
    check("fallback to cached prefix", client.get_contact_by_key_prefix(pk[:12]) == snapshot[pk[:12]])
    check("fallback to cached name", client.get_contact_by_name("Alice") == snapshot[pk[:12]])
    check("contact_name offline", client.contact_name(pk[:12]) == "Alice")
    check("unknown prefix returns None", client.get_contact_by_key_prefix("ffff") is None)
    check("empty prefix returns None", client.get_contact_by_key_prefix("") is None)


asyncio.run(test_channel_cache_rebuild())
asyncio.run(test_disconnect_clears_state())
asyncio.run(test_centralized_contact_lookup())
sys.exit(0 if ok else 1)
