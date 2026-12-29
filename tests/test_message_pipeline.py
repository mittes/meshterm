"""Unit tests for the single client-owned inbound message pipeline."""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore import EventType

from meshcore_client.messages import MAX_BUFFERED_MESSAGES, MessageMixin

ok = True


def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL") + " " + name)
    ok = ok and cond


class FakeEvent:
    def __init__(self, type_, payload):
        self.type = type_
        self.payload = payload


class Client(MessageMixin):
    def __init__(self):
        self.store = None
        self.channels = {}
        self.channels_messages = {}
        self.contacts_messages = {}
        self._channel_message_listeners = {}
        self._contact_message_listeners = {}


async def test_pipeline():
    client = Client()
    seen_chan = []
    seen_contact = []

    async def on_chan(msg):
        seen_chan.append(msg["text"])

    async def on_contact(msg):
        seen_contact.append(msg["text"])

    client.add_channel_message_listener(0, on_chan)
    client.add_channel_message_listener(0, on_chan)  # duplicate ignored
    client.add_contact_message_listener("aabbccddeeff", on_contact)

    await client.handle_channel_message(FakeEvent(EventType.CHANNEL_MSG_RECV, {"channel_idx": 0, "text": "c1"}))
    await client.handle_channel_message(FakeEvent(EventType.CHANNEL_MSG_RECV, {"channel_idx": 0, "text": "c2"}))
    check("channel: buffered in order", [m["text"] for m in client.channels_messages[0]] == ["c1", "c2"])
    check("channel: dispatched once per message", seen_chan == ["c1", "c2"])

    await client.handle_contact_message(
        FakeEvent(
            EventType.CONTACT_MSG_RECV,
            {"pubkey_prefix": "aabbccddeeff", "text": "d1"},
        )
    )
    await client.handle_contact_message(
        FakeEvent(
            EventType.CONTACT_MSG_RECV,
            {"pubkey_prefix": "aabbccddeeff", "text": "cli", "txt_type": 1},
        )
    )
    check("contact: CLI_DATA excluded", [m["text"] for m in client.contacts_messages["aabbccddeeff"]] == ["d1"])
    check("contact: dispatched once", seen_contact == ["d1"])

    await client.handle_channel_message(FakeEvent(EventType.CHANNEL_MSG_RECV, {"channel_idx": 0, "text": "c3"}))
    check("pop drains buffer", [m["text"] for m in client.pop_channel_messages(0)] == ["c1", "c2", "c3"])
    check("pop empties buffer", client.pop_channel_messages(0) == [])

    client.remove_channel_message_listener(0, on_chan)
    await client.handle_channel_message(FakeEvent(EventType.CHANNEL_MSG_RECV, {"channel_idx": 0, "text": "c4"}))
    check("removed listener not called", seen_chan == ["c1", "c2", "c3"])

    # Cap: oldest unread messages are dropped, newest MAX_BUFFERED_MESSAGES kept.
    cap_client = Client()
    for i in range(MAX_BUFFERED_MESSAGES + 25):
        await cap_client.handle_channel_message(
            FakeEvent(EventType.CHANNEL_MSG_RECV, {"channel_idx": 1, "text": str(i)})
        )
    buf = cap_client.channels_messages[1]
    check("channel buffer capped", len(buf) == MAX_BUFFERED_MESSAGES)
    check(
        "channel buffer keeps newest",
        [m["text"] for m in buf[:2]] == ["25", "26"] and buf[-1]["text"] == str(MAX_BUFFERED_MESSAGES + 24),
    )

    for i in range(MAX_BUFFERED_MESSAGES + 25):
        await cap_client.handle_contact_message(
            FakeEvent(
                EventType.CONTACT_MSG_RECV,
                {"pubkey_prefix": "112233445566", "text": str(i)},
            )
        )
    cbuf = cap_client.contacts_messages["112233445566"]
    check("contact buffer capped", len(cbuf) == MAX_BUFFERED_MESSAGES)
    check("contact buffer keeps newest", cbuf[0]["text"] == "25")


asyncio.run(test_pipeline())
sys.exit(0 if ok else 1)
