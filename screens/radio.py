from datetime import datetime

from rich.markup import escape
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, RichLog

from meshcore_client import MeshCoreClient


class Radio(Vertical):
    """Radio page: streams every incoming radio packet (RX_LOG_DATA).

    One line per overheard packet: time, packet type, route, channel
    (when known), SNR/RSSI and the message text — or the raw payload
    hex when the packet is not decryptable by us.
    """

    def __init__(self, client: MeshCoreClient):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        with Vertical(id="radio_row"):
            yield RichLog(id="radio_log", markup=True)
        with Horizontal(id="radio_actions"):
            yield Button("Clear", id="radio_clear", compact=True)

    async def on_mount(self) -> None:
        self.client.add_packet_listener(self._on_packet)
        self.query_one("#radio_log", RichLog).write("[dim]Waiting for radio packets...[/dim]")

    async def on_unmount(self) -> None:
        self.client.remove_packet_listener(self._on_packet)

    @on(Button.Pressed, "#radio_clear")
    def clear_log(self, event: Button.Pressed) -> None:
        self.query_one("#radio_log", RichLog).clear()

    def _on_packet(self, payload) -> None:
        """Listener callback; runs in the same asyncio loop as the UI."""
        ts = payload.get("recv_time")
        when = datetime.fromtimestamp(ts).strftime("%H:%M:%S") if ts else "??:??:??"
        ptype = payload.get("payload_typename") or "UNK"
        route = payload.get("route_typename") or "?"
        snr = payload.get("snr")
        rssi = payload.get("rssi")

        body = payload.get("message")
        if body is None:
            raw = payload.get("pkt_payload")
            if isinstance(raw, (bytes, bytearray)):
                body = raw.hex()
            else:
                body = str(raw or "")

        parts = [f"[dim]{when}[/dim]", ptype, f"route {route}"]
        chan = payload.get("chan_name")
        if chan:
            parts.append(f"chan {escape(chan)}")
        if isinstance(snr, (int, float)):
            parts.append(f"snr {snr:+.1f}")
        if isinstance(rssi, (int, float)):
            parts.append(f"rssi {rssi}")
        parts.append(escape(body))
        self.query_one("#radio_log", RichLog).write("  ".join(parts))
