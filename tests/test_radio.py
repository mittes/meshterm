"""Test: Radio page — RX_LOG_DATA packet listener + radio UI."""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual import events
from textual.app import App, ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Label, TabbedContent, TabPane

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
        self.contacts = {}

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

    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await settle(pilot)

        # 1. Lyssnare registrerad vid mount + väntande hint
        check("ui: listener registered on mount", len(client.listeners) == 1)
        check("ui: waiting hint shown", len(radio.query("#radio_hint")) == 1)

        # 2. Paket renderas som bubble, hint försvinner
        client.deliver(
            {
                "recv_time": 1700000000,
                "snr": 5.5,
                "rssi": -80,
                "payload_typename": "GROUP",
                "route_typename": "FLOAT",
                "chan_name": "test",
                "message": "hello",
            }
        )
        await settle(pilot)
        found = radio.query(rd.RadioBubble)
        check("ui: one bubble after packet", len(found) == 1)
        check("ui: bubble has type+chan", "GROUP" in found[0].content and "test" in found[0].content)
        check("ui: bubble has message", "hello" in found[0].content)
        check("ui: hint removed", len(radio.query("#radio_hint")) == 0)

        # 3. Detaljpanelen visar fält för det valda paketet
        body = radio.query_one("#radio_detail_body", VerticalScroll)
        texts = [
            (r.query_one(".detail_label", Label).content, r.query_one(".detail_value", Label).content)
            for r in body.query("Horizontal")
        ]
        check("ui: detail Type row", ("Type", "GROUP") in texts)
        check("ui: detail SNR row", ("SNR", "+5.5 dB") in texts)
        check("ui: detail title", radio.query_one("#radio_detail_title", Label).content.startswith("Packet 1"))

        # 4. Andra paketet -> ny bubble, detalj uppdateras
        client.deliver(
            {
                "recv_time": 1000,
                "payload_typename": "UNK",
                "route_typename": "FLOOD",
                "pkt_payload": bytes.fromhex("aabb"),
            }
        )
        await settle(pilot)
        found = radio.query(rd.RadioBubble)
        check("ui: two bubbles", len(found) == 2)
        check("ui: raw hex fallback", "aabb" in found[1].content)
        check("ui: detail updated", radio.query_one("#radio_detail_title", Label).content.startswith("Packet 2"))

        # 5. Klick på äldre bubble -> detaljen växlar till det paketet
        first = found[0]
        first.post_message(events.Click(first, 0, 0, 0, 0, 1, False, False, False))
        await settle(pilot)
        title = radio.query_one("#radio_detail_title", Label).content
        check("ui: click shows old packet", title.startswith("Packet 1"))

        # 5b. Öppet paket är låst: nya paket läggs till men tar inte
        #     bort markeringen eller uppdaterar detaljpanelen
        client.deliver(
            {
                "recv_time": 1500,
                "payload_typename": "GROUP",
                "message": "late",
            }
        )
        await settle(pilot)
        found = radio.query(rd.RadioBubble)
        check("ui: new bubble appended while pinned", len(found) == 3)
        check(
            "ui: pinned detail not refreshed",
            radio.query_one("#radio_detail_title", Label).content.startswith("Packet 1"),
        )

        # 6. Paket med path delas upp i en rad per repeater; varje hash
        #    mäpps mot kontakter: namn + hash i parantes, ambiguous i rött
        #    om flera kontakter matchar, frågetecken om ingen gör.
        #    Detaljpanelen följer inte med automatiskt (paketet är låst);
        #    klicka på den nya bubblan för att visa dess detaljer.
        client.contacts = {
            "deadbeef01": {"adv_name": "RelayA"},
            "deadbeef02": {"adv_name": "RelayB"},
            "cafe123456": {"adv_name": "So[lo]"},
        }
        client.deliver(
            {
                "recv_time": 2000,
                "payload_typename": "GROUP",
                "path": "deadbeefcafe123499887766",
                "path_len": 3,
                "path_hash_size": 4,
            }
        )
        await settle(pilot)
        check(
            "ui: pinned detail not hijacked by new packet",
            radio.query_one("#radio_detail_title", Label).content.startswith("Packet 1"),
        )
        path_bubble = radio.query(rd.RadioBubble)[-1]
        path_bubble.post_message(events.Click(path_bubble, 0, 0, 0, 0, 1, False, False, False))
        await settle(pilot)
        rows = {
            r.query_one(".detail_label", Label).content: r.query_one(".detail_value", Label).content
            for r in body.query("Horizontal")
        }
        check("ui: path hop 1 ambiguous", rows.get("Path 1") == "[red]ambiguous[/red] (deadbeef)")
        check("ui: path hop 2 escaped name", rows.get("Path 2") == "So\\[lo] (cafe1234)")
        check("ui: path hop 3 unknown", rows.get("Path 3") == "?(99887766)")
        check("ui: path len row kept", rows.get("Path len") == "3")

        # 6b. Utan path_hash_size fallen tillbaka till en rå path-rad
        client.deliver({"recv_time": 3000, "payload_typename": "GROUP", "path": "aabb"})
        await settle(pilot)
        raw_bubble = radio.query(rd.RadioBubble)[-1]
        raw_bubble.post_message(events.Click(raw_bubble, 0, 0, 0, 0, 1, False, False, False))
        await settle(pilot)
        rows = {
            r.query_one(".detail_label", Label).content: r.query_one(".detail_value", Label).content
            for r in body.query("Horizontal")
        }
        check("ui: raw path without hash size", rows.get("Path") == "aabb")
        check("ui: no hop rows without hash size", "Path 1" not in rows)

        # 6c. Samma pkt_hash -> ekot grupperas under första hörda, indenterat
        client.deliver(
            {
                "recv_time": 4000,
                "payload_typename": "GROUP",
                "pkt_hash": 0x11223344,
                "message": "first",
            }
        )
        await settle(pilot)
        client.deliver(
            {
                "recv_time": 4001,
                "payload_typename": "GROUP",
                "pkt_hash": 0x11223344,
                "message": "echo",
            }
        )
        await settle(pilot)
        groups = radio.query(".radio_group")
        check("ui: one group per pkt_hash", len(groups) == 6)
        kids = list(groups[-1].children)
        check("ui: echo grouped under first hearing", len(kids) == 2)
        check("ui: first in group is not echo", "radio_echo" not in kids[0].classes)
        check("ui: echo is indented", "radio_echo" in kids[1].classes)
        check("ui: echo shows its payload", "echo" in kids[1].content)
        check(
            "ui: echo does not hijack detail",
            radio.query_one("#radio_detail_title", Label).content.startswith("Packet 5"),
        )

        # 7. Clear-knapp tömmer listan och detaljpanelen
        radio.query_one("#radio_clear").press()
        await settle(pilot)
        check("ui: clear empties bubbles", len(radio.query(rd.RadioBubble)) == 0)
        check("ui: clear restores hint", len(radio.query("#radio_hint")) == 1)
        check("ui: clear resets detail", radio.query_one("#radio_detail_title", Label).content == "Select a packet")
        body = radio.query_one("#radio_detail_body", VerticalScroll)
        check("ui: clear empties detail body", len(body.query("Horizontal")) == 0)

        # 8. Unmount -> lyssnare borttagen
        await radio.on_unmount()
        check("ui: listener removed on unmount", client.listeners == [])


asyncio.run(test_ui())
print("PART_B_" + ("OK" if ok else "FAILED"))
sys.exit(0 if ok else 1)
