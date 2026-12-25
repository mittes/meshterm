from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll, Horizontal
from textual.widgets import Static, Input, Button, Label, RichLog

from meshcore_client import MeshCoreClient


class Trace(Vertical):
    """Trace-route page: pick repeaters on the left, trace on the right.

    Left pane lists known repeaters with a search filter; clicking one adds
    it to the selected path on the right. The same repeater may be picked
    several times (e.g. A → B → A for a return path); remove individual
    entries with the ✕ button. "Start trace" sends a trace through the
    path and shows the result with per-hop SNR. Only the last repeater
    sends the trace back, so a timeout is handled explicitly (last
    repeater likely out of range).
    """

    # Minimum wait for a trace result even if the radio suggests less.
    _min_timeout_s = 15.0
    # Extra grace on top of the firmware-suggested round-trip time.
    _timeout_grace_s = 10.0

    def __init__(self, client: MeshCoreClient):
        super().__init__()
        self.client = client
        self.selected = []  # list of public keys, in trace order
        self._pending_tag = None
        self._timeout_timer = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="trace_row"):
            with Vertical(id="trace_left"):
                yield Input(placeholder="Search contacts...", id="trace_search", compact=True)
                with VerticalScroll(id="trace_contacts"):
                    pass
            with Vertical(id="trace_right"):
                yield Label("Selected nodes", id="trace_sel_title")
                with VerticalScroll(id="trace_selected"):
                    pass
                with Horizontal(id="trace_actions"):
                    yield Button("Start trace", id="trace_start", variant="primary", compact=True)
                    yield Button("Clear", id="trace_clear", compact=True)
                yield RichLog(id="trace_results", markup=True)

    async def on_mount(self) -> None:
        self.client.add_trace_listener(self._on_trace_result)
        await self.render_contacts()
        await self.render_selected()

    async def on_unmount(self) -> None:
        self.client.remove_trace_listener(self._on_trace_result)
        if self._timeout_timer is not None:
            self._timeout_timer.stop()
            self._timeout_timer = None

    # ------------------------------------------------------------------ list

    def _contact_name(self, pubkey):
        contact = self.client.contacts.get(pubkey) or {}
        return contact.get("adv_name") or pubkey[:12]

    async def render_contacts(self) -> None:
        container = self.query_one("#trace_contacts", VerticalScroll)
        await container.remove_children()
        search = self.query_one("#trace_search", Input).value.strip().lower()

        contacts = sorted(
            self.client.contacts.values(),
            key=lambda c: (c.get("adv_name") or "").lower(),
        )
        for contact in contacts:
            # Only repeaters (type 2) make sense as trace hops.
            if contact.get("type") != 2:
                continue
            name = contact.get("adv_name") or "(unknown)"
            pubkey = contact.get("public_key", "")
            if search and search not in name.lower() and search not in pubkey.lower():
                continue
            btn = Button(f"{name}", id=f"trace_contact_{pubkey}",
                         classes="trace_pick",
                         compact=True)
            btn.public_key = pubkey
            await container.mount(btn)

    async def render_selected(self) -> None:
        container = self.query_one("#trace_selected", VerticalScroll)
        await container.remove_children()

        if not self.selected:
            await container.mount(
                Static("Click contacts on the left to build the path.",
                       classes="trace_hint")
            )
            return

        for i, pubkey in enumerate(self.selected, start=1):
            row = Horizontal(classes="trace_sel_row")
            # Parent must be in the DOM before children can be mounted.
            await container.mount(row)
            await row.mount(Static(f"{i}. {self._contact_name(pubkey)}"))
            # Index-based id: the same repeater can appear several times.
            rm = Button("✕", id=f"trace_rm_{i - 1}", classes="trace_rm", compact=True)
            rm.index = i - 1
            await row.mount(rm)

    # --------------------------------------------------------------- events

    @on(Button.Pressed, ".trace_pick")
    async def pick_contact(self, event: Button.Pressed) -> None:
        # Always append — the same repeater may appear multiple times in
        # the path (e.g. A → B → A for a return path).
        self.selected.append(event.button.public_key)
        await self.render_selected()

    @on(Button.Pressed, ".trace_rm")
    async def remove_selected(self, event: Button.Pressed) -> None:
        idx = event.button.index
        if 0 <= idx < len(self.selected):
            del self.selected[idx]
        await self.render_selected()

    @on(Input.Changed, "#trace_search")
    async def search_changed(self, event: Input.Changed) -> None:
        await self.render_contacts()

    @on(Button.Pressed, "#trace_clear")
    async def clear_selected(self, event: Button.Pressed) -> None:
        self.selected.clear()
        await self.render_selected()

    @on(Button.Pressed, "#trace_start")
    async def start_trace(self, event: Button.Pressed) -> None:
        if not self.selected:
            self.query_one("#trace_results", RichLog).write(
                "[dim]Select at least one repeater first.[/dim]")
            return

        results = self.query_one("#trace_results", RichLog)
        results.clear()
        results.write(f"[dim]Tracing through {len(self.selected)} node(s)...[/dim]")

        ok, tag, suggested_timeout = await self.client.send_trace(self.selected)
        if not ok:
            results.write("[red]Trace failed — radio reported an error.[/red]")
            return

        self._pending_tag = tag
        wait_s = max(self._min_timeout_s,
                     (suggested_timeout or 0) / 1000.0 + self._timeout_grace_s)
        self._schedule_timeout(wait_s)

    # ---------------------------------------------------------------- result

    def _schedule_timeout(self, seconds: float) -> None:
        if self._timeout_timer is not None:
            self._timeout_timer.stop()
        self._timeout_timer = self.set_interval(
            seconds, self._on_timeout, repeat=False)

    def _on_timeout(self) -> None:
        self._timeout_timer = None
        if self._pending_tag is None:
            return
        self._pending_tag = None
        self.query_one("#trace_results", RichLog).write(
            "[yellow]No response — the last repeater may be out of range.[/yellow]")

    def _on_trace_result(self, tag, result) -> None:
        """Listener callback; runs in the same asyncio loop as the UI."""
        if tag != self._pending_tag:
            return
        self._pending_tag = None
        if self._timeout_timer is not None:
            self._timeout_timer.stop()
            self._timeout_timer = None
        self._show_result(result)

    def _show_result(self, result) -> None:
        results = self.query_one("#trace_results", RichLog)
        results.write("[green]Trace complete:[/green]")

        path = result.get("path") or []
        # Last entry is our own hop: SNR to us only, no hash.
        hops = path[:-1] if len(path) > 1 else []
        final = path[-1] if path else {}

        for i, hop in enumerate(hops, start=1):
            hop_hash = (hop.get("hash") or b"").hex() if isinstance(
                hop.get("hash"), (bytes, bytearray)) else str(hop.get("hash") or "")
            name = self._name_for_hash(hop_hash)
            snr = hop.get("snr")
            snr_txt = f"{snr:+.1f} dB" if isinstance(snr, (int, float)) else "?"
            results.write(f"  {i}. {name}  [dim]{snr_txt}[/dim]")

        snr = final.get("snr")
        snr_txt = f"{snr:+.1f} dB" if isinstance(snr, (int, float)) else "?"
        results.write(f"  → us  [dim]{snr_txt}[/dim]")

    def _name_for_hash(self, hop_hash: str) -> str:
        """Map a 1-byte path hash (pubkey prefix) to a known contact name."""
        for pubkey in self.client.contacts:
            if pubkey.lower().startswith(hop_hash.lower()):
                return self._contact_name(pubkey)
        return f"?({hop_hash})" if hop_hash else "?"
