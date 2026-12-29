"""Test: connection_loop — the auto-reconnect loop in ConnectionMixin.

Drives the real MeshCoreClient.connection_loop with a fake serial
transport (monkeypatched MeshCore.create_serial) and verifies:

1. connect: fake transport is created, "connected" is notified, and the
   loop completes the connect flow (drain, appstart, device info,
   contacts, channels) without hanging;
2. heartbeat: a connected radio gets periodic "checking"/heartbeat-OK
   notifications;
3. disconnect + reconnect: a DISCONNECTED event tears the transport
   down (disconnect() called, half-open state cleared) and the loop
   reconnects with a fresh transport, preserving unread message buffers
   but dropping stale channel/contact/ACK/echo state.
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore import EventType

import meshcore_client.connection as conn_mod
from meshcore_client.client import MeshCoreClient

ok = True


def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL") + " " + name)
    ok = ok and cond


class FakeEvent:
    def __init__(self, type_, payload=None):
        self.type = type_
        self.payload = payload


class FakeCommands:
    async def get_msg(self):
        return FakeEvent(EventType.NO_MORE_MSGS)

    async def send_appstart(self):
        return FakeEvent("appstart", {"name": "fake-node"})

    async def send_device_query(self):
        return FakeEvent("devinfo", {"max_channels": 2})

    async def get_bat(self):
        return FakeEvent("bat", {"level": 90})

    async def get_path_hash_mode(self):
        return FakeEvent("hash", 1)

    async def get_contacts(self):
        # Success with a fresh book so a stale cache cannot mask state loss.
        return FakeEvent("contacts", {"newkey": {}})

    async def get_channel(self, idx):
        return FakeEvent(EventType.ERROR, {})


class FakeMC:
    instances = []

    def __init__(self):
        self.commands = FakeCommands()
        self.is_connected = True
        self.disconnect_calls = 0
        self.handlers = {}

    @classmethod
    async def create_serial(cls, port, only_error=True):
        inst = cls()
        cls.instances.append(inst)
        return inst

    def subscribe(self, type_, handler):
        self.handlers.setdefault(type_, []).append(handler)

    def set_decrypt_channel_logs(self, value):
        pass

    async def start_auto_message_fetching(self):
        pass

    async def disconnect(self):
        self.disconnect_calls += 1
        self.is_connected = False


async def wait_for(predicate, timeout, what):
    """Poll until predicate() is true or fail after timeout seconds."""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            check(what, True)
            return True
        await asyncio.sleep(0.02)
    check(what, False)
    return False


async def test_connect_and_heartbeat():
    FakeMC.instances.clear()
    client = MeshCoreClient(retry_interval=0.01, heartbeat_interval=0.05, heartbeat_timeout=0.5)
    statuses = []
    client.on_status = lambda s, m: statuses.append((s, m))

    await client.start()
    try:
        await wait_for(lambda: any(s == "connected" for s, _ in statuses), 10, "connect: connected notified")
        check("connect: fake transport created", len(FakeMC.instances) == 1)
        check("connect: mc set and connected", client.mc is not None and client.connected)
        check("connect: drain+appstart completed", client.node_info.get("name") == "fake-node")

        await wait_for(lambda: any(s == "checking" for s, _ in statuses), 10, "heartbeat: checking notified")
        await wait_for(
            lambda: any(m == "Radio OK - Heartbeat OK" for _, m in statuses),
            10,
            "heartbeat: heartbeat OK notified",
        )
        check("heartbeat: radio stayed connected", client.connected)
    finally:
        await client.disconnect(shutdown=True)


async def test_disconnect_reconnect():
    FakeMC.instances.clear()
    client = MeshCoreClient(retry_interval=0.01, heartbeat_interval=30, heartbeat_timeout=0.5)
    statuses = []
    client.on_status = lambda s, m: statuses.append((s, m))

    await client.start()
    try:
        await wait_for(lambda: any(s == "connected" for s, _ in statuses), 10, "reconnect: first connect")
        first_mc = client.mc
        # Stale session state that must be dropped on teardown...
        client.channels = {0: {"channel_name": "old"}}
        client.contacts = {"old": {}}
        client._echo_trackers["hash1"] = {"chan": 0, "ts": 1, "count": 1, "deadline": 0}
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        client._ack_futures[42] = fut
        # ...while unread message buffers must survive.
        client.channels_messages[0] = ["unread"]
        client.contacts_messages["old"] = ["unread-contact"]

        # Simulate the radio dropping us.
        await first_mc.handlers[EventType.DISCONNECTED][0](FakeEvent(EventType.DISCONNECTED, {}))

        await wait_for(lambda: len(FakeMC.instances) == 2, 10, "reconnect: new transport created")
        check("reconnect: old transport disconnected", first_mc.disconnect_calls == 1)
        check("reconnect: mc replaced", client.mc is not first_mc)
        check("reconnect: channels cleared", client.channels == {})
        check("reconnect: contacts refreshed (stale dropped)", client.contacts == {"newkey": {}})
        check("reconnect: echo trackers cleared", client._echo_trackers == {})
        check("reconnect: pending ACK future cancelled", fut.cancelled())
        check("reconnect: unread channel messages preserved", client.channels_messages[0] == ["unread"])
        check("reconnect: unread contact messages preserved", client.contacts_messages.get("old") == ["unread-contact"])
    finally:
        await client.disconnect(shutdown=True)


async def main():
    # Patch the serial factory before anything connects.
    orig = conn_mod.MeshCore.create_serial
    # FakeMC.create_serial is already bound to FakeMC; assigning it as-is
    # keeps the (port, only_error) signature the client calls with.
    conn_mod.MeshCore.create_serial = FakeMC.create_serial
    try:
        await test_connect_and_heartbeat()
        await test_disconnect_reconnect()
    finally:
        conn_mod.MeshCore.create_serial = orig

    print("")
    print("ALL PASSED" if ok else "FAILURES PRESENT")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
