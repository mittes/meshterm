"""Test: repeater echo counting for Channel_chat (⟳ N indicator)."""
import asyncio
import os
import sys
from hashlib import sha256

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore import EventType
from message_listener_stub import with_message_listeners
from textual.app import App, ComposeResult
from textual.widgets import Input, Label, RichLog, TabbedContent, TabPane

import screens.Channel_chat as chchat
from meshcore_client import MeshCoreClient

ok = True


def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL") + " " + name)
    ok = ok and cond


def firmware_hash(ts, message, node_name=""):
    """Reference implementation of the real firmware+parser formula.

    The firmware prepends "{node_name}: " to the text before encryption
    (BaseChatMesh.cpp sendGroupMessage), and the parser hashes that full
    string: SHA256(timestamp_le + text)[:4] LE.
    """
    text = f"{node_name}: {message}" if node_name else message
    digest = sha256(ts.to_bytes(4, "little") + text.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "little")


class FakeEvent:
    def __init__(self, type_, payload=None):
        self.type = type_
        self.payload = payload


class FakeCommands:
    def __init__(self, results):
        self.results = list(results)
        self.sent = []  # (chan, message, timestamp)
        self.scopes = []  # every set_flood_scope() call, in order

    async def send_chan_msg(self, chan, message, timestamp=None):
        self.sent.append((chan, message, timestamp))
        if self.results:
            return self.results.pop(0)
        return FakeEvent(EventType.OK, {})

    async def set_flood_scope(self, scope):
        self.scopes.append(scope)
        return FakeEvent(EventType.OK, {})


class FakeMC:
    def __init__(self, results, self_info=None):
        self.commands = FakeCommands(results)
        self.self_info = self_info or {}


def make_client(results, node_name=None, self_info=None):
    c = MeshCoreClient(store=None)
    c.mc = FakeMC(results, self_info)
    c.connected = True
    if node_name is not None:
        c.node_info = {"name": node_name}
    return c


def rx_log(msg_hash=None, **extra):
    payload = dict(extra)
    if msg_hash is not None:
        payload["msg_hash"] = msg_hash
    return FakeEvent(EventType.RX_LOG_DATA, payload)


async def test_client_unit():
    # Controlled clock so deadlines are deterministic
    import unittest.mock as mock
    NOW = [1700000100.0]
    with mock.patch("time.time", side_effect=lambda: NOW[0]):
        await _client_unit_checks(NOW)


async def _client_unit_checks(NOW):
    # Hash matches the firmware/parser formula (node-name prefix included)
    c = make_client([FakeEvent(EventType.OK, {})], node_name="TestNode")
    ts = 1700000000
    check("client: hash matches firmware formula",
          c._echo_msg_hash(ts, "hello") == firmware_hash(ts, "hello", "TestNode"))

    # Name fallback: node_info empty -> mc.self_info["name"]
    c_fb = make_client([], self_info={"name": "SelfNode"})
    check("client: name falls back to self_info",
          c_fb._echo_msg_hash(ts, "hi") == firmware_hash(ts, "hi", "SelfNode"))

    # No name anywhere -> bare message (graceful degradation)
    c_none = make_client([])
    check("client: no name -> bare message hash",
          c_none._echo_msg_hash(ts, "hi") == firmware_hash(ts, "hi"))

    # Successful send -> msg_hash returned, tracker registered, ts passed on
    c = make_client([FakeEvent(EventType.OK, {})], node_name="TestNode")
    result = await c.send_message_channel(2, "hello")
    check("client: send returns msg_hash",
          result == firmware_hash(c.mc.commands.sent[0][2], "hello", "TestNode"))
    check("client: send_chan_msg got timestamp",
          c.mc.commands.sent[0][2] is not None)
    check("client: tracker registered", result in c._echo_trackers)
    tr = c._echo_trackers.get(result)
    check("client: tracker fields",
          tr is not None and tr["chan"] == 2 and tr["count"] == 0
          and tr["deadline"] > NOW[0])

    # ERROR -> False, no tracker
    c2 = make_client([FakeEvent(EventType.ERROR, {})])
    res = await c2.send_message_channel(0, "boom")
    check("client: ERROR returns False", res is False)
    check("client: ERROR registers no tracker", c2._echo_trackers == {})

    # No scope override -> set_flood_scope is never called
    check("client: no scope -> no set_flood_scope", c.mc.commands.scopes == [])

    # Scope override -> set before send, reset (None) after
    c6 = make_client([FakeEvent(EventType.OK, {})])
    await c6.send_message_channel(1, "scoped", scope="region#1")
    check("client: scope set before send",
          c6.mc.commands.scopes == ["region#1", None])

    # Even when the send fails, the scope is reset
    c7 = make_client([FakeEvent(EventType.ERROR, {})])
    await c7.send_message_channel(1, "x", scope="region#1")
    check("client: scope reset on error",
          c7.mc.commands.scopes == ["region#1", None])

    # Echo event with matching hash -> count up + listener notified
    calls = []
    c.add_echo_listener(lambda chan, h, n: calls.append((chan, h, n)))
    c.handle_rx_log_event(rx_log(msg_hash=result, message="hello"))
    check("client: echo counted", c._echo_trackers[result]["count"] == 1)
    check("client: listener called", calls == [(2, result, 1)])
    c.handle_rx_log_event(rx_log(msg_hash=result))
    check("client: second echo counted", c._echo_trackers[result]["count"] == 2)
    check("client: listener called twice", calls[-1] == (2, result, 2))

    # Non-matching / malformed events ignored
    n_before = len(calls)
    c.handle_rx_log_event(rx_log(msg_hash=0xdeadbeef))       # unknown hash
    c.handle_rx_log_event(rx_log())                          # no msg_hash
    c.handle_rx_log_event(FakeEvent(EventType.RX_LOG_DATA, "not a dict"))
    check("client: irrelevant events ignored", len(calls) == n_before)

    # Deadline exceeded -> tracker dropped, no notification
    c._echo_trackers[result]["deadline"] = NOW[0] - 1
    c.handle_rx_log_event(rx_log(msg_hash=result))
    check("client: expired tracker dropped", result not in c._echo_trackers)
    check("client: expired echo not counted", len(calls) == n_before)

    # Cap: max 50 trackers, oldest dropped
    c3 = make_client([])
    hashes = []
    for i in range(51):
        hashes.append(c3._register_echo_tracker(0, 1700000000 + i, f"msg{i}"))
    check("client: tracker cap enforced", len(c3._echo_trackers) == 50)
    check("client: oldest tracker dropped", hashes[0] not in c3._echo_trackers)
    check("client: newest tracker kept", hashes[-1] in c3._echo_trackers)

    # Expired trackers pruned on registration
    c4 = make_client([])
    old = c4._register_echo_tracker(0, 1, "old")
    c4._echo_trackers[old]["deadline"] = NOW[0] - 1
    new = c4._register_echo_tracker(0, 2, "new")
    check("client: expired pruned on register",
          old not in c4._echo_trackers and new in c4._echo_trackers)

    # Expiry with 0 echoes is logged at DEBUG (mismatch diagnosable)
    import logging
    records = []

    class _Cap(logging.Handler):
        def emit(self, record):
            records.append(record)

    mlog = logging.getLogger("meshterm")
    cap = _Cap()
    mlog.addHandler(cap)
    old_level = mlog.level
    mlog.setLevel(logging.DEBUG)
    try:
        c6 = make_client([])
        h6 = c6._register_echo_tracker(0, 3, "gone")
        c6._echo_trackers[h6]["deadline"] = NOW[0] - 1
        c6._register_echo_tracker(0, 4, "fresh")
    finally:
        mlog.removeHandler(cap)
        mlog.setLevel(old_level)
    check("client: 0-echo expiry logged at DEBUG",
          any(r.levelno == logging.DEBUG and "echo.expired" in r.getMessage()
              for r in records))

    # Listener list: no duplicates, removal works
    c5 = make_client([])
    def listener(*a):
        pass
    c5.add_echo_listener(listener)
    c5.add_echo_listener(listener)
    check("client: listener not duplicated", len(c5._echo_listeners) == 1)
    c5.remove_echo_listener(listener)
    check("client: listener removed", c5._echo_listeners == [])
    c5.remove_echo_listener(listener)  # no error on double remove
    check("client: double remove safe", c5._echo_listeners == [])


asyncio.run(test_client_unit())
print("PART_A_" + ("OK" if ok else "FAILED"))


# ---------------------------------------------------------------- Part B
# UI-flöden: Channel_chat echo-rader.

@with_message_listeners
class FakeEchoClient:
    def __init__(self):
        self.store = None
        self.connected = True
        self.listeners = []
        self.send_results = []   # nästa sändning ger detta (msg_hash eller False)
        self.send_calls = []

        class Cmds:
            async def get_channel(self, idx):
                return FakeEvent(EventType.ERROR, {})

        class MC:
            commands = Cmds()

        self.mc = MC()

    async def send_message_channel(self, channel_idx, message, scope=None):
        self.send_calls.append((channel_idx, message, scope))
        if self.send_results:
            return self.send_results.pop(0)
        return 0

    def add_echo_listener(self, listener):
        if listener not in self.listeners:
            self.listeners.append(listener)

    def remove_echo_listener(self, listener):
        if listener in self.listeners:
            self.listeners.remove(listener)

    def fire_echo(self, chan, msg_hash, count):
        for listener in list(self.listeners):
            listener(chan, msg_hash, count)

    def pop_channel_messages(self, idx):
        return []


class Host(App):
    CSS_PATH = PROJECT + "/css/chat.tcss"

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield RichLog(id="debug_log")
            with TabPane("Chan", id="chan_0"):
                yield CHAT


CHAT = None


def ltext(w):
    return str(w.render())


async def test_ui():
    global CHAT
    client = FakeEchoClient()
    CHAT = chchat.Channel_chat(client, 0)
    chat = CHAT
    app = Host()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()

        # 1. Lyckad sändning -> rad med dold räknare
        client.send_results.append(12345)
        inp = chat.query_one("#input", Input)
        inp.focus()
        inp.value = "hello"
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        check("ui: send_message_channel called", client.send_calls == [(0, "hello", None)])
        rows = chat.query(".chat_own_row")
        check("ui: echo row mounted", len(rows) == 1)
        texts = [ltext(lbl) for lbl in chat.query(".chat_own_text")]
        check("ui: own text", texts and texts[0] == "hello")
        checks = [ltext(lbl) for lbl in chat.query(".chat_status_ok")]
        check("ui: green check", checks and checks[0] == "✓")
        check("ui: hash mapped to label", 12345 in chat._echo_labels)
        echo = chat.query_one(".chat_echo", Label)
        check("ui: counter hidden initially", echo.styles.display == "none")

        # 2. Första ekot -> synlig ⟳ 1, singular-tooltip
        client.fire_echo(0, 12345, 1)
        for _ in range(5):
            await pilot.pause()
        check("ui: counter shown", echo.styles.display == "block")
        check("ui: counter text", ltext(echo) == "⟳(1)")
        check("ui: singular tooltip", echo.tooltip == "1 repeater echo heard")

        # 3. Andra eko -> ⟳ 3, plural-tooltip
        client.fire_echo(0, 12345, 3)
        for _ in range(5):
            await pilot.pause()
        check("ui: counter updated", ltext(echo) == "⟳(3)")
        check("ui: plural tooltip", echo.tooltip == "3 repeater echoes heard")

        # 4. Eko för annan kanal / okänt hash ignoreras
        client.fire_echo(1, 12345, 9)
        client.fire_echo(0, 99999, 9)
        for _ in range(5):
            await pilot.pause()
        check("ui: other channel ignored", ltext(echo) == "⟳(3)")

        # 5. Sändfel -> plain ⊘-label, ingen ny echo-rad.
        # Samtidigt: region scope från headern når clienten.
        client.send_results.append(False)
        chat.query_one("#regionScope", Input).value = "region#1"
        inp.value = "broken"
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        check("ui: scope passed to send",
              client.send_calls[-1] == (0, "broken", "region#1"))
        rows = chat.query(".chat_own_row")
        check("ui: no echo row on failure", len(rows) == 1)
        texts = [ltext(lbl) for lbl in chat.query(".chat_own")]
        check("ui: failure shows ⊘", any("⊘" in t for t in texts))

        # 6. Stäng flik -> lyssnare borttagen
        check("ui: listener registered on mount", chat._echo_listener in client.listeners)
        chat.on_unmount()
        check("ui: listener removed on unmount", client.listeners == [])


asyncio.run(test_ui())
print("PART_B_" + ("OK" if ok else "FAILED"))
sys.exit(0 if ok else 1)
