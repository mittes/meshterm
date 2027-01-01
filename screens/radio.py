"""Radio screen: stream of all incoming radio packets (RX_LOG_DATA).

Diagnostics view replacing the old debug tab. Every packet the radio
module logs is shown as a chat-style bubble in the left column;
clicking one renders its full metadata in the right column.
"""

from datetime import datetime

from rich.markup import escape
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.message import Message
from textual.widgets import Button, Label

_MAX_BUBBLES = 500

# (label, payload key, formatter) for the detail pane; skipped when empty.
_DETAIL_FIELDS = (
    ("Type", "payload_typename", None),
    ("Route", "route_typename", None),
    ("Channel", "chan_name", None),
    ("SNR", "snr", lambda v: f"{v:+.1f} dB"),
    ("RSSI", "rssi", lambda v: f"{v} dBm"),
    ("Path len", "path_len", None),
    # Rendered as one row per repeater hop (see _path_rows).
    ("Path", "path", None),
    ("Pkt hash", "pkt_hash", lambda v: f"{v:08x}"),
    ("Message", "message", None),
    ("Sender time", "sender_timestamp", lambda v: datetime.fromtimestamp(v).strftime("%Y-%m-%d %H:%M:%S")),
    ("Adv name", "adv_name", None),
    ("Raw payload", "pkt_payload", lambda v: v.hex() if isinstance(v, (bytes, bytearray)) else str(v)),
)


def _fmt_time(ts) -> str:
    """Format a recv/send timestamp: time only for today, date+time otherwise."""
    dt = datetime.fromtimestamp(ts)
    if dt.date() == datetime.now().date():
        return dt.strftime("%H:%M:%S")
    return dt.strftime("%Y-%m-%d %H:%M:%S")


class Radio(Vertical):
    """Two-column packet view: bubble list left, packet details right."""

    CSS_PATH = None  # styled by interface css (radio.tcss)

    class PacketSelected(Message):
        """A bubble was clicked; the detail pane should show this packet."""

        def __init__(self, bubble: "RadioBubble") -> None:
            super().__init__()
            self.bubble = bubble

    def __init__(self, client) -> None:
        super().__init__()
        self.client = client
        self._packets: list[dict] = []
        self._selected: RadioBubble | None = None
        # pkt_hash -> group container. Repeated packets (repeater
        # echoes) stack as indented bubbles under the first hearing.
        self._groups: dict = {}
        # Once the user opens a packet, new packets must not steal
        # focus from it until the log is cleared.
        self._pinned = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="radio_row"):
            with Vertical(id="radio_list"):
                yield VerticalScroll(id="radio_bubbles")
            with Vertical(id="radio_detail"):
                yield Label("Select a packet", id="radio_detail_title")
                yield VerticalScroll(id="radio_detail_body")
        with Horizontal(id="radio_actions"):
            yield Button("Clear", id="radio_clear", compact=True)

    async def on_mount(self) -> None:
        self.client.add_packet_listener(self._on_packet)
        self.query_one("#radio_bubbles", VerticalScroll).mount(
            Label("Waiting for radio packets…", id="radio_hint", classes="radio_hint")
        )

    async def on_unmount(self) -> None:
        self.client.remove_packet_listener(self._on_packet)

    @on(Button.Pressed, "#radio_clear")
    async def clear_log(self, event: Button.Pressed) -> None:
        self._packets.clear()
        self._groups.clear()
        self._selected = None
        self._pinned = False
        bubbles = self.query_one("#radio_bubbles", VerticalScroll)
        await bubbles.remove_children()
        bubbles.mount(Label("Waiting for radio packets…", id="radio_hint", classes="radio_hint"))
        self.query_one("#radio_detail_title", Label).update("Select a packet")
        await self.query_one("#radio_detail_body", VerticalScroll).remove_children()

    def _on_packet(self, payload) -> None:
        """Listener callback; runs in the same asyncio loop as the UI."""
        if not isinstance(payload, dict):
            return
        self._packets.append(payload)
        if len(self._packets) > _MAX_BUBBLES:
            self._packets.pop(0)
        is_new = self._add_bubble(payload)
        if is_new and not self._pinned:
            self._refresh_detail()

    def _add_bubble(self, payload: dict) -> bool:
        """Mount a packet bubble; True if it is a new packet, not an echo."""
        bubbles = self.query_one("#radio_bubbles", VerticalScroll)
        try:
            self.query_one("#radio_hint", Label).remove()
        except NoMatches:
            pass
        # Repeats of an already-seen packet (same pkt_hash) stack as
        # indented echoes under the first hearing instead of starting
        # a new top-level bubble.
        key = payload.get("pkt_hash")
        group = self._groups.get(key) if key else None
        if group is None:
            group = Vertical(classes="radio_group")
            bubbles.mount(group)
            if key:
                self._groups[key] = group
        echo = bool(group.children)
        bubble = RadioBubble(payload, echo=echo)
        group.mount(bubble)
        if self._pinned:
            # A packet is open: append new packets without moving the
            # viewport or stealing the selection/detail pane from it.
            return not echo
        if echo:
            # Keep the repeat in view, but leave the selection and the
            # detail pane on the packet already being shown.
            self.call_after_refresh(bubble.scroll_visible, animate=False)
            return False
        self.call_after_refresh(bubbles.scroll_end, animate=False)
        self._select(bubble)
        return True

    def _select(self, bubble: "RadioBubble") -> None:
        if self._selected is not None:
            self._selected.remove_class("radio_selected")
        self._selected = bubble
        bubble.add_class("radio_selected")

    def _refresh_detail(self) -> None:
        """Show the newest (selected) packet in the detail pane."""
        if not self._packets:
            return
        self._show_detail(self._packets[-1], len(self._packets) - 1)

    def _show_detail(self, payload: dict, index: int) -> None:
        self.query_one("#radio_detail_title", Label).update(
            f"Packet {index + 1} · {_fmt_time(payload.get('recv_time', 0))}"
        )
        body = self.query_one("#radio_detail_body", VerticalScroll)
        body.remove_children()
        rows = []
        for label, key, fmt in _DETAIL_FIELDS:
            value = payload.get(key)
            if value is None or value == "" or value == b"":
                continue
            if key == "path":
                rows.extend(self._path_rows(payload))
                continue
            try:
                text = fmt(value) if fmt else str(value)
            except (TypeError, ValueError):
                text = str(value)
            rows.append(self._detail_row(label, text))
        body.mount(*rows)
        body.scroll_end(animate=False)

    @staticmethod
    def _detail_row(label: str, text: str) -> Horizontal:
        return Horizontal(
            Label(label, classes="detail_label"),
            Label(text, classes="detail_value"),
            classes="detail_row",
        )

    def _path_rows(self, payload: dict) -> list[Horizontal]:
        """One row per repeater hop: the raw path hex is a concatenation
        of hop hashes with no separator, cut to the per-hop size the
        packet reports as path_hash_size."""
        path = payload.get("path")
        if not isinstance(path, str) or not path:
            return []
        size = payload.get("path_hash_size")
        if not isinstance(size, int) or size <= 0:
            return [self._detail_row("Path", path)]
        chars = 2 * size  # hex chars per hop
        hops = payload.get("path_len")
        count = hops if isinstance(hops, int) and hops > 0 else len(path) // chars
        chunks = [path[i : i + chars] for i in range(0, min(len(path), count * chars), chars)]
        return [self._detail_row(f"Path {i}", self._hop_label(chunk)) for i, chunk in enumerate(chunks, start=1)]

    def _hop_label(self, hop: str) -> str:
        """Contact name for a hop hash, with the hash kept in parentheses.

        Several contacts can share a short hash prefix; when more than
        one matches the name is ambiguous and marked as such in red.
        """
        contacts = getattr(self.client, "contacts", None) or {}
        matches = [pk for pk in contacts if pk.lower().startswith(hop.lower())]
        if len(matches) > 1:
            return f"[red]ambiguous[/red] ({hop})"
        if matches:
            name = (contacts[matches[0]] or {}).get("adv_name") or matches[0][:12]
            return f"{escape(name)} ({hop})"
        return f"?({hop})"

    @on(PacketSelected)
    def _on_packet_selected(self, event: "Radio.PacketSelected") -> None:
        # The user opened a packet: pin it so new arrivals do not
        # steal the selection/detail pane (until the log is cleared).
        self._pinned = True
        self._select(event.bubble)
        try:
            index = self._packets.index(event.bubble.payload)
        except ValueError:
            index = len(self._packets) - 1
        self._show_detail(event.bubble.payload, index)


class RadioBubble(Label):
    """One inbound packet rendered as a chat-style bubble.

    Mirrors the inbound chat bubbles: accent bar on the left, dimmed
    header line (type · channel · time), body below. Selected bubbles
    get a highlight border. Echoes of an already-seen packet carry the
    ``radio_echo`` class and are indented under the first hearing.
    """

    def __init__(self, payload: dict, echo: bool = False) -> None:
        classes = "radio_bubble chat_msg"
        if echo:
            classes += " radio_echo"
        super().__init__(classes=classes)
        self.payload = payload
        ts = payload.get("recv_time")
        when = _fmt_time(ts) if isinstance(ts, (int, float)) else "--:--:--"
        ptype = str(payload.get("payload_typename") or payload.get("payload_type") or "?")
        chan = payload.get("chan_name")
        head = f"{ptype} · {chan} · {when}" if chan else f"{ptype} · {when}"
        body = payload.get("message")
        if body is None:
            raw = payload.get("pkt_payload")
            if isinstance(raw, (bytes, bytearray)):
                body = raw.hex()
            else:
                body = str(raw) if raw else "(no payload)"
        self.update(f"{head}\n{body}")

    def on_click(self, event) -> None:  # noqa: ARG002
        self.post_message(Radio.PacketSelected(self))
