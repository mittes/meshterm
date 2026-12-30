"""Test: Trace page — client send_trace/TRACE_DATA + trace UI."""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore import EventType
from meshcore.events import Event
from textual.app import App, ComposeResult
from textual.widgets import Input, OptionList, RichLog, TabbedContent, TabPane

import screens.trace as tr
from meshcore_client import MeshCoreClient

KEY_A = "aabbccdd" + "11" * 28
KEY_B = "99eeff00" + "22" * 28
KEY_C = "1234abcd" + "33" * 28  # chat-kontakt — ska inte listas i Trace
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
    def __init__(self, results):
        self.results = list(results)
        self.sent = []

    async def send_trace(self, tag=None, path=None, **kw):
        self.sent.append((tag, path))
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


def make_client(results):
    c = MeshCoreClient(store=None)
    c.mc = FakeMC(results)
    c.connected = True
    return c


async def test_client_unit():
    # Lyckat send_trace -> (True, tag, suggested_timeout), 1-byte prefix-path
    c = make_client([FakeEvent(EventType.OK, {"suggested_timeout": 500})])
    ok_, tag, to = await c.send_trace([KEY_A, KEY_B])
    sent_tag, sent_path = c.mc.commands.sent[0]
    check("client: send_trace ok", ok_ is True)
    check("client: tag returned", tag == sent_tag and isinstance(tag, int))
    check("client: suggested_timeout", to == 500)
    check("client: path = pubkey prefixes", sent_path == "aa,99")

    # Tom/ogiltig lista -> (False, None, 0), inget skickat
    c2 = make_client([])
    res = await c2.send_trace(["", "x"])
    check("client: empty path fails", res == (False, None, 0))
    check("client: nothing sent on empty", c2.mc.commands.sent == [])

    # ERROR -> (False, tag, 0)
    c3 = make_client([FakeEvent(EventType.ERROR, {})])
    ok_, tag3, to3 = await c3.send_trace([KEY_A])
    check("client: ERROR returns (False, tag, 0)", ok_ is False and tag3 is not None and to3 == 0)

    # Not connected -> fail
    c4 = make_client([])
    c4.connected = False
    check("client: disconnected fails", await c4.send_trace([KEY_A]) == (False, None, 0))

    # Hashstorlek följer path-hash-läget (mode + 1 byte, snap till 1/2/4/8)
    c6 = make_client([FakeEvent(EventType.OK, {})])
    c6.node_hashSize = 1  # mode 1 -> 2 bytes per hop
    await c6.send_trace([KEY_A, KEY_B])
    _, sent_path6 = c6.mc.commands.sent[0]
    check("client: mode 1 -> 2-byte hops", sent_path6 == "aabb,99ee")

    c7 = make_client([FakeEvent(EventType.OK, {})])
    c7.node_hashSize = 2  # mode 2 -> 3 bytes, men 3 saknas i flaggorna -> 2
    await c7.send_trace([KEY_A])
    _, sent_path7 = c7.mc.commands.sent[0]
    check("client: mode 2 snaps to 2-byte hops", sent_path7 == "aabb")

    c8 = make_client([FakeEvent(EventType.OK, {})])
    # node_hashSize är {} innan connect (init) -> fallback mode 0 -> 1 byte
    c8.node_hashSize = {}
    await c8.send_trace([KEY_A])
    _, sent_path8 = c8.mc.commands.sent[0]
    check("client: dict node_hashSize falls back to 1 byte", sent_path8 == "aa")

    # TRACE_DATA dispatch till listeners; endast markeringar vi själv
    # startat (send_trace) släpps igenom — gamla/okända kastas.
    c5 = make_client([])
    seen = []
    c5.add_trace_listener(lambda tag, res: seen.append((tag, res)))
    c5.add_trace_listener(lambda tag, res: seen.append(("second", tag)))
    _, tag_a, _ = await c5.send_trace([KEY_A])
    _, tag_b, _ = await c5.send_trace([KEY_B])
    payload = {"tag": tag_a, "path": [{"hash": b"\xaa", "snr": 5.0}, {"snr": 7.25}]}
    c5.handle_trace_event(Event(EventType.TRACE_DATA, payload, {}))
    check("client: listener got tag+result", seen[0] == (tag_a, payload))
    check("client: second listener called", seen[1][0] == "second")
    # Samma tagg igen -> kastad (leverans dedupas)
    c5.handle_trace_event(Event(EventType.TRACE_DATA, payload, {}))
    check("client: re-delivered tag dropped", len(seen) == 2)
    # Tagg vi aldrig startade -> kastad
    c5.handle_trace_event(Event(EventType.TRACE_DATA, {"tag": 999999}, {}))
    check("client: unknown tag dropped", len(seen) == 2)
    # Ta bort första lyssnaren; andra taggen når bara kvarvarande
    c5.remove_trace_listener(c5._trace_listeners[0])
    c5.handle_trace_event(Event(EventType.TRACE_DATA, {"tag": tag_b, "path": []}, {}))
    check("client: removed listener not called", len(seen) == 3 and seen[2] == ("second", tag_b))

    # Icke-dict payload ignoreras
    c6 = make_client([])
    hits = []
    c6.add_trace_listener(lambda t, r: hits.append(t))
    c6.handle_trace_event(Event(EventType.TRACE_DATA, "garbage", {}))
    check("client: non-dict payload ignored", hits == [])


asyncio.run(test_client_unit())
print("PART_A_" + ("OK" if ok else "FAILED"))


# ---------------------------------------------------------------- Part B
# UI-flöden: Trace-sidan.


class FakeTraceClient:
    def __init__(self):
        self.contacts = {
            KEY_A: {"public_key": KEY_A, "adv_name": "Alpha", "type": 2},
            KEY_B: {"public_key": KEY_B, "adv_name": "Bravo", "type": 2},
            KEY_C: {"public_key": KEY_C, "adv_name": "Charlie", "type": 1},
        }
        self.listeners = []
        self.send_results = []
        self.last_pubkeys = None

    async def send_trace(self, pubkeys):
        self.last_pubkeys = list(pubkeys)
        if self.send_results:
            return self.send_results.pop(0)
        return (True, 1234, 0)

    def add_trace_listener(self, listener):
        if listener not in self.listeners:
            self.listeners.append(listener)

    def remove_trace_listener(self, listener):
        if listener in self.listeners:
            self.listeners.remove(listener)

    def deliver(self, tag, result):
        for listener in list(self.listeners):
            listener(tag, result)


class Host(App):
    CSS_PATH = [PROJECT + "/interface/css/base.tcss", PROJECT + "/interface/css/trace.tcss"]

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Debug", id="debug"):
                yield RichLog(id="debug_log")
            with TabPane("Trace", id="trace"):
                yield TRACE


TRACE = None


def writes_text(rl):
    """All text written to a RichLog (via captured write calls)."""
    return "\n".join(str(w) for w in rl._captured)


def option_ids(trace):
    """Pubkey-IDn på varje rad i trace-OptionListen, i renderingsordning."""
    olist = trace.query_one("#trace_contact_list", OptionList)
    return [o.id for o in olist.options]


def select_contact(trace, option_id):
    """Simulera ett klick på en repeater i trace-OptionListen."""
    olist = trace.query_one("#trace_contact_list", OptionList)
    index = [o.id for o in olist.options].index(option_id)
    olist.post_message(OptionList.OptionSelected(olist, olist.options[index], index))


async def settle(pilot, n=6):
    """Pump the app enough for async handler chains to complete."""
    for _ in range(n):
        await pilot.pause()  # raw pause on purpose


async def test_ui():
    global TRACE
    client = FakeTraceClient()
    TRACE = tr.Trace(client)
    trace = TRACE
    app = Host()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await settle(pilot)

        # Snappa RichLog.write för att läsa ut results-text
        rl = trace.query_one("#trace_results", RichLog)
        rl._captured = []
        real_write = rl.write
        rl.write = lambda *a, **k: (rl._captured.append(a[0] if a else ""), real_write(*a, **k))[1]

        # 1. Kontakter renderade
        check("ui: only repeaters rendered", option_ids(trace) == [KEY_A, KEY_B])
        check("ui: chat contact filtered out", KEY_C not in option_ids(trace))

        # 2. Sökfilter (programmatic value + Changed event, som riktig input)
        search = trace.query_one("#trace_search", Input)
        search.value = "alp"
        search.post_message(Input.Changed(search, "alp"))
        await settle(pilot)
        check("ui: search filters", len(option_ids(trace)) == 1)
        search.value = ""
        search.post_message(Input.Changed(search, ""))
        await settle(pilot)
        check("ui: search cleared", len(option_ids(trace)) == 2)

        # 3. Klick på kontakt -> vald; klick igen -> lägggs till igen
        # (samma repeater får förekomma flera gånger, t.ex. A → B → A)
        # (Använd färska queries — DOMQuery cache:ar nodes vid första
        #  utvärderingen, så en gammal query pekar på borttagna knappar.)
        select_contact(trace, KEY_A)
        await settle(pilot)
        check("ui: contact selected", trace.selected == [KEY_A])
        rows = trace.query(".trace_sel_row")
        check("ui: selected row mounted", len(rows) == 1)
        select_contact(trace, KEY_A)
        await settle(pilot)
        check("ui: second click adds duplicate", trace.selected == [KEY_A, KEY_A])
        trace.query_one("#trace_clear").press()
        await settle(pilot)
        check("ui: hint shown when empty", len(trace.query(".trace_hint")) == 1)

        # 4. Ordning + ta bort via ✕ (index-baserat)
        select_contact(trace, KEY_A)
        select_contact(trace, KEY_B)
        await settle(pilot)
        check("ui: order preserved", trace.selected == [KEY_A, KEY_B])
        trace.query_one("#trace_rm_0").press()
        await settle(pilot)
        check("ui: remove via X", trace.selected == [KEY_B])

        # 5. Start trace utan val -> varning
        trace.query_one("#trace_clear").press()
        await settle(pilot)
        trace.query_one("#trace_start").press()
        await settle(pilot)
        check("ui: empty selection warns", "at least one repeater" in writes_text(rl))

        # 6. Start trace -> pending, tag sparat
        client.send_results.append((True, 777, 0))
        select_contact(trace, KEY_A)
        await settle(pilot)
        trace.query_one("#trace_start").press()
        for _ in range(5):
            await settle(pilot)
        check("ui: send_trace called with selection", client.last_pubkeys == [KEY_A])
        check("ui: pending tag stored", trace._pending_tag == 777)
        check("ui: tracing message shown", "Tracing through" in writes_text(rl))

        # 7. Felaktig tag ignoreras
        client.deliver(999, {"tag": 999, "path": []})
        await settle(pilot)
        check("ui: wrong tag ignored", trace._pending_tag == 777)

        # 8. Rätt tag -> resultat med SNR per hop
        result = {"tag": 777, "path": [{"hash": bytes.fromhex("aabb"), "snr": 5.5}, {"snr": -3.25}]}
        client.deliver(777, result)
        for _ in range(5):
            await settle(pilot)
        text = writes_text(rl)
        check("ui: pending cleared", trace._pending_tag is None)
        check("ui: trace complete shown", "Trace complete" in text)
        check("ui: hop name mapped", "Alpha" in text)
        check("ui: hop snr shown", "+5.5 dB" in text)
        check("ui: final snr shown", "-3.2 dB" in text or "-3.3 dB" in text)
        check("ui: own hop shown", "→ us" in text)

        # 9. Andra tracen -> pending (normal timeout så timern inte
        #    fire:ar under settle; 0.05s är kortare än en settle-loop)
        client.send_results.append((True, 888, 0))
        trace.query_one("#trace_start").press()
        for _ in range(5):
            await settle(pilot)
        check("ui: second trace pending", trace._pending_tag == 888)

        # Timeout: schemalägg en kort timer via riktiga set_interval och
        # invänta att den fire:ar.
        trace._schedule_timeout(0.05)
        await asyncio.sleep(0.3)
        for _ in range(5):
            await settle(pilot)
        check("ui: timeout message", "No response" in writes_text(rl))
        check("ui: pending cleared after timeout", trace._pending_tag is None)

        # 9b. Enter in the search field: exactly one match -> add to the
        #     selection, focus stays in the input; several matches -> no-op
        search.value = "alp"
        search.post_message(Input.Changed(search, "alp"))
        await settle(pilot)
        trace.selected.clear()
        search.focus()
        await pilot.pause()
        search.post_message(Input.Submitted(search, "alp"))
        await settle(pilot)
        check("ui: enter adds sole match", trace.selected == [KEY_A])
        check("ui: focus kept in search input", search.has_focus)
        search.value = ""
        search.post_message(Input.Changed(search, ""))
        await settle(pilot)
        search.post_message(Input.Submitted(search, ""))
        await settle(pilot)
        check("ui: enter with two matches adds nothing", trace.selected == [KEY_A])

        # 10. Unmount -> lyssare borttagen
        check("ui: listener registered", len(client.listeners) == 1)
        await trace.on_unmount()
        check("ui: listener removed on unmount", client.listeners == [])


asyncio.run(test_ui())
print("PART_B_" + ("OK" if ok else "FAILED"))
sys.exit(0 if ok else 1)
