"""Test: ACK (delivery status) for Contact_chat."""
import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore import EventType
from meshcore.events import Event
from message_listener_stub import with_message_listeners
from textual.app import App, ComposeResult
from textual.widgets import Button, Input, Label, RichLog, TabbedContent, TabPane

import screens.Contact_chat as cc
from meshcore_client import MeshCoreClient

KEY = "aa" * 32
ok = True


def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL") + " " + name)
    ok = ok and cond


def ack_event(code, trip_time=None):
    payload = {} if trip_time is None else {"trip_time": trip_time}
    return Event(EventType.ACK, payload, {"code": code})


class FakeEvent:
    def __init__(self, type_, payload=None):
        self.type = type_
        self.payload = payload


class FakeCommands:
    def __init__(self, results):
        self.results = list(results)
        self.sent = []

    async def send_msg(self, key, message):
        self.sent.append((key, message))
        if self.results:
            return self.results.pop(0)
        return FakeEvent(EventType.OK, {})


class FakeMC:
    def __init__(self, results):
        self.commands = FakeCommands(results)

    def subscribe(self, etype, cb, attribute_filters=None):
        return ("sub", etype)

    def unsubscribe(self, sub):
        pass

    def get_contact_by_key_prefix(self, prefix):
        return None


def make_client(results):
    c = MeshCoreClient(store=None)
    c.mc = FakeMC(results)
    c.connected = True
    return c


async def test_client_unit():
    # Lyckat send -> (True, code, suggested_timeout)
    c = make_client([FakeEvent(EventType.OK, {
        "expected_ack": bytes.fromhex("aabbccdd"), "suggested_timeout": 200})])
    res = await c.send_message_contact(KEY, "hello")
    check("client: send returns (True, code, timeout)",
          res == (True, "aabbccdd", 200))
    check("client: future registered", "aabbccdd" in c._ack_futures)

    # Sen ACK lose future
    c.handle_ack_event(ack_event("aabbccdd", trip_time=350))
    await asyncio.sleep(0)
    check("client: late ACK resolves wait_for_ack",
          await c.wait_for_ack("aabbccdd", timeout_s=0.1) is not None)
    check("client: future removed after resolve", "aabbccdd" not in c._ack_futures)

    # Early ACK (before wait_for_ack) buffers and is consumed
    c.handle_ack_event(ack_event("11223344"))
    check("client: early ACK buffered", "11223344" in c._ack_early)
    ev = await c.wait_for_ack("11223344", timeout_s=0.1)
    check("client: early ACK returned by wait_for_ack", ev is not None)
    check("client: early buffer cleaned", "11223344" not in c._ack_early)

    # Timeout -> None
    c.handle_ack_event(ack_event("deadbeef"))  # buffered, never waited for
    ev = await c.wait_for_ack("cafe0000", timeout_s=0.1)
    check("client: timeout returns None", ev is None)

    # _register_ack skips code already in early buffer
    c.handle_ack_event(ack_event("55667788"))
    fut = c._register_ack("55667788")
    check("client: register skips early-buffered code", fut is None)

    # discard_ack cancels pending future
    c2 = make_client([])
    c2._register_ack("99aabbcc")
    c2.discard_ack("99aabbcc")
    check("client: discard removes future", "99aabbcc" not in c2._ack_futures)

    # ERROR -> (False, None, 0)
    c3 = make_client([FakeEvent(EventType.ERROR, {})])
    res = await c3.send_message_contact(KEY, "hello")
    check("client: ERROR returns (False, None, 0)", res == (False, None, 0))




asyncio.run(test_client_unit())
print("PART_A_" + ("OK" if ok else "FAILED"))


# ---------------------------------------------------------------- Part B
# UI-flöden: Contact_chat ACK-rader.

@with_message_listeners
class FakeAckClient:
    def __init__(self):
        self.store = None
        self.mc = None
        self.connected = True
        self.contacts_messages = {}
        self.send_results = []   # nästa sändning ger detta (ok, code, timeout)
        self.waits = {}          # code -> future som testet löser
        self.discarded = []

    async def send_message_contact(self, public_key, message):
        if self.send_results:
            return self.send_results.pop(0)
        return (True, None, 0)

    async def wait_for_ack(self, code, timeout):
        fut = asyncio.get_event_loop().create_future()
        self.waits[code] = fut
        try:
            return await fut
        except asyncio.CancelledError:
            return None

    def resolve(self, code, event):
        fut = self.waits.pop(code, None)
        if fut is not None and not fut.done():
            fut.set_result(event)

    def discard_ack(self, code):
        self.discarded.append(code)
        fut = self.waits.pop(code, None)
        if fut is not None and not fut.done():
            fut.cancel()

    def pop_contact_messages(self, prefix):
        return []


class Host(App):
    CSS_PATH = PROJECT + "/css/chat.tcss"

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield RichLog(id="debug_log")
            with TabPane("Test", id="contact_aa"):
                yield CHAT


CHAT = None


def ltext(w):
    """Plain text of a Label/Static widget."""
    return str(w.render())


async def test_ui():
    global CHAT
    client = FakeAckClient()
    CHAT = cc.Contact_chat(client, KEY, "Test")
    chat = CHAT
    app = Host()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()

        # 1. Sänd med ACK-kod -> pending-rad
        client.send_results.append((True, "aabbccdd", 200))
        inp = chat.query_one("#input", Input)
        inp.focus()
        inp.value = "hello"
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        check("ui: send_message_contact called", client.send_results == [])
        rows = chat.query(".chat_own_row")
        check("ui: ack row mounted", len(rows) == 1)
        status = chat.query_one(".chat_status", Label)
        check("ui: pending status", ltext(status) == "⋯")
        check("ui: pending class", "chat_status_pending" in status.classes)
        resend = chat.query_one(".chat_resend", Button)
        check("ui: resend hidden while pending", resend.styles.display == "none")
        check("ui: resend tooltip", resend.tooltip == "Resend")
        check("ui: worker waiting", "aabbccdd" in client.waits)

        # 2. ACK med trip_time -> ✓ + tooltip
        client.resolve("aabbccdd", ack_event("aabbccdd", trip_time=350))
        for _ in range(5):
            await pilot.pause()
        check("ui: acked status", ltext(status) == "✓")
        check("ui: acked class", "chat_status_ok" in status.classes)
        check("ui: trip_time tooltip", status.tooltip == "Delivered in 350 ms")

        # 3. Timeout -> ✗ + synlig resend-knapp
        client.send_results.append((True, "deadbeef", 200))
        inp.value = "failmsg"
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        statuses = chat.query(".chat_status")
        status2 = statuses[-1]
        client.resolve("deadbeef", None)  # simulerad timeout
        for _ in range(5):
            await pilot.pause()
        check("ui: failed status", ltext(status2) == "✗")
        check("ui: failed class", "chat_status_failed" in status2.classes)
        check("ui: failed tooltip", status2.tooltip == "Not delivered")
        resends = chat.query(".chat_resend")
        check("ui: resend visible after timeout", resends[-1].styles.display == "block")

        # 4. Resend -> ⋯ igen, nytt code, löser till ✓
        client.send_results.append((True, "cafe1234", 200))
        btn = resends[-1]
        class PressEv:
            pass
        pev = PressEv()
        pev.button = btn
        await chat.resend_message(pev)
        for _ in range(5):
            await pilot.pause()
        check("ui: resend back to pending", ltext(status2) == "⋯")
        check("ui: resend tracked new code", "cafe1234" in client.waits)
        client.resolve("cafe1234", ack_event("cafe1234"))
        for _ in range(5):
            await pilot.pause()
        check("ui: resend acked", ltext(status2) == "✓")
        check("ui: resend delivered tooltip (no trip)", status2.tooltip == "Delivered")

        # 5. Sändfel -> plain ⊘-label, ingen rad
        client.send_results.append((False, None, 0))
        inp.value = "broken"
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        labels = chat.query(".chat_own")
        texts = [ltext(lbl) for lbl in labels]
        check("ui: send failure shows ⊘", any("⊘" in t for t in texts))

        # 6. Ingen kod -> plain label
        client.send_results.append((True, None, 0))
        inp.value = "nocode"
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        labels = chat.query(".chat_own")
        texts = [ltext(lbl) for lbl in labels]
        check("ui: no-code plain label", "nocode" in texts)

        # 7. Stäng flik -> tasks avvikta och state släppt
        client.send_results.append((True, "ff00ff00", 200))
        inp.value = "closing"
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        check("ui: task tracked before unmount", "ff00ff00" in chat._ack_tasks)
        chat.on_unmount()
        check("ui: discard_ack called on unmount", "ff00ff00" in client.discarded)
        check("ui: tasks cleared", chat._ack_tasks == {})


asyncio.run(test_ui())
print("PART_B_" + ("OK" if ok else "FAILED"))
sys.exit(0 if ok else 1)

