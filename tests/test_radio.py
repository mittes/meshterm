"""Test: Radio page — RX_LOG_DATA packet listener + radio UI."""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual.app import App, ComposeResult
from textual.widgets import RichLog, TabbedContent, TabPane

import screens.radio as rd
from meshcore_client import MeshCoreClient

ok = True


def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL") + " " + name)
    ok = ok and cond


class FakeEvent:
    def __init__(self, type_, payload=None):
        self.type = type_
        self.payload = payload


class FakeMC:
    def subscribe(self, etype, cb, attribute_filters=None):
        return ("sub", etype)

    def unsubscribe(self, sub):
        pass


def make_client():
    c = MeshCoreClient(store=None)
    c.mc = FakeMC()
    c.connected = True
    return c


def rx_log(payload):
    return FakeEvent("rx_log_data", payload)


async def test_client_unit():
    c = make_client()
    seen = []
    c.add_packet_listener(lambda p: seen.append(p))
    c.add_packet_listener(lambda p: seen.append(("second", p)))

    payload = {"recv_time": 1000, "snr": 5.0, "rssi": -42, "payload_typename": "GROUP"}
    c.handle_rx_log_event(rx_log(payload))
    check("client: both listeners got packet", seen == [payload, ("second", payload)])

    # Paket utan msg_hash (okrypterat) ska ändå levereras
    seen.clear()
    c.handle_rx_log_event(rx_log({"payload_typename": "ADC"}))
    check("client: undecrypted packet delivered", len(seen) == 2)

    # Icke-dict payload ignoreras
    seen.clear()
    c.handle_rx_log_event(rx_log("garbage"))
    check("client: non-dict payload ignored", seen == [])

    # Borttagen lyssnare får inga fler paket
    c.remove_packet_listener(c._packet_listeners[0])
    seen.clear()
    c.handle_rx_log_event(rx_log({"x": 1}))
    check("client: removed listener not called", seen == [("second", {"x": 1})])


asyncio.run(test_client_unit())
print("PART_A_" + ("OK" if ok else "FAILED"))


# ---------------------------------------------------------------- Part B
# UI-flöden: Radio-sidan.


class FakeRadioClient:
    def __init__(self):
        self.listeners = []

    def add_packet_listener(self, listener):
        if listener not in self.listeners:
            self.listeners.append(listener)

    def remove_packet_listener(self, listener):
        if listener in self.listeners:
            self.listeners.remove(listener)

    def deliver(self, payload):
        for listener in list(self.listeners):
            listener(payload)


class Host(App):
    CSS_PATH = [PROJECT + "/interface/css/base.tcss", PROJECT + "/interface/css/radio.tcss"]

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Radio", id="radio"):
                yield RADIO


RADIO = None


async def settle(pilot, n=6):
    for _ in range(n):
        await pilot.pause()


async def test_ui():
    global RADIO
    client = FakeRadioClient()
    RADIO = rd.Radio(client)
    radio = RADIO
    app = Host()

    # Snappa RichLog.write på klassnivån — hinten write:as redan vid mount.
    captured = []
    real_write = RichLog.write

    def spy(self, *a, **k):
        captured.append(a[0] if a else "")
        return real_write(self, *a, **k)

    RichLog.write = spy
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot)
            await settle(pilot)

            rl = radio.query_one("#radio_log", RichLog)

            # 1. Lyssnare registrerad vid mount
            check("ui: listener registered on mount", len(client.listeners) == 1)
            check("ui: waiting hint shown", any("Waiting for radio packets" in str(w) for w in captured))

            # 2. Paket renderas som en rad
            client.deliver({"recv_time": 1700000000, "snr": 5.5, "rssi": -80,
                            "payload_typename": "GROUP", "route_typename": "FLOAT",
                            "chan_name": "test", "message": "hello"})
            await settle(pilot)
            text = "\n".join(str(w) for w in captured)
            check("ui: type shown", "GROUP" in text)
            check("ui: route shown", "route FLOAT" in text)
            check("ui: chan shown", "chan test" in text)
            check("ui: snr shown", "snr +5.5" in text)
            check("ui: message shown", "hello" in text)

            # 3. Okrypterbart paket -> hex payload
            client.deliver({"recv_time": 1000, "payload_typename": "UNK",
                            "route_typename": "FLOOD", "pkt_payload": bytes.fromhex("aabb")})
            await settle(pilot)
            check("ui: raw hex fallback", "aabb" in "\n".join(str(w) for w in captured))

            # 4. Clear-knapp tömmer loggen
            radio.query_one("#radio_clear").press()
            await settle(pilot)
            check("ui: clear empties log", rl.lines == [])

            # 5. Unmount -> lyssnare borttagen
            await radio.on_unmount()
            check("ui: listener removed on unmount", client.listeners == [])
    finally:
        RichLog.write = real_write


asyncio.run(test_ui())
print("PART_B_" + ("OK" if ok else "FAILED"))
sys.exit(0 if ok else 1)
