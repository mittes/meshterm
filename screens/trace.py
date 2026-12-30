import asyncio

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, Label, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from interface.widgets import SafeOptionList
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
        # Diff cache for render_contacts: key -> prompt, plus last keys.
        self._contact_prompts: dict[str, str] = {}
        self._contact_keys: list[str] = []

    def compose(self) -> ComposeResult:
        with Horizontal(id="trace_row"):
            with Vertical(id="trace_left"):
                yield Input(placeholder="Search contacts...", id="trace_search", compact=True)
                with VerticalScroll(id="trace_contacts"):
                    yield SafeOptionList(id="trace_contact_list")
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
        container = self.query_one("#trace_contact_list", OptionList)
        search = self.query_one("#trace_search", Input).value.strip().lower()

        contacts = sorted(
            self.client.contacts.values(),
            key=lambda c: (c.get("adv_name") or "").lower(),
        )
        rows = []
        for contact in contacts:
            # Only repeaters (type 2) make sense as trace hops.
            if contact.get("type") != 2:
                continue
            name = contact.get("adv_name") or "(unknown)"
            pubkey = contact.get("public_key", "")
            if search and search not in name.lower() and search not in pubkey.lower():
                continue
            rows.append((pubkey, name))

        # Diff-based render: patch labels in place when the list membership
        # is unchanged, rebuild via set_options otherwise. Much cheaper than
        # mounting one Button per row on every keystroke.
        keys = [key for key, _ in rows]
        if keys == self._contact_keys:
            for key, prompt in rows:
                if self._contact_prompts.get(key) != prompt:
                    container.replace_option_prompt(key, prompt)
                    self._contact_prompts[key] = prompt
            return
        container.set_options([Option(prompt, id=key) for key, prompt in rows])
        self._contact_prompts = dict(rows)
        self._contact_keys = keys

    async def render_selected(self) -> None:
        container = self.query_one("#trace_selected", VerticalScroll)
        await container.remove_children()

        if not self.selected:
            await container.mount(Static("Click contacts on the left to build the path.", classes="trace_hint"))
            return

        rows = []
        for i, pubkey in enumerate(self.selected, start=1):
            row = Horizontal(classes="trace_sel_row")
            # Index-based id: the same repeater can appear several times.
            rm = Button("✕", id=f"trace_rm_{i - 1}", classes="trace_rm", compact=True)
            rm.index = i - 1
            rows.append((row, f"{i}. {self._contact_name(pubkey)}", rm))

        # Mount all rows in one batch, then fill them (a child can only be
        # mounted once its parent is in the DOM).
        await container.mount(*[row for row, _, _ in rows])
        await asyncio.gather(
            *[row.mount(Static(name)) for row, name, _ in rows],
            *[row.mount(rm) for row, _, rm in rows],
        )

    # --------------------------------------------------------------- events

    @on(OptionList.OptionSelected, "#trace_contact_list")
    async def pick_contact(self, event: OptionList.OptionSelected) -> None:
        # Don't leave the clicked option visually marked afterwards.
        event.option_list.highlighted = None
        # Always append — the same repeater may appear multiple times in
        # the path (e.g. A → B → A for a return path).
        self.selected.append(event.option.id)
        await self.render_selected()

    @on(Input.Submitted, "#trace_search")
    async def search_submitted(self, event: Input.Submitted) -> None:
        """Enter adds the sole remaining search match to the path.

        The search input keeps focus (Textual doesn't blur on submit),
        so the next query can be typed straight away.
        """
        if len(self._contact_keys) != 1:
            return
        self.selected.append(self._contact_keys[0])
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
            self.query_one("#trace_results", RichLog).write("[dim]Select at least one repeater first.[/dim]")
            return

        results = self.query_one("#trace_results", RichLog)
        results.clear()
        results.write(f"[dim]Tracing through {len(self.selected)} node(s)...[/dim]")

        ok, tag, suggested_timeout = await self.client.send_trace(self.selected)
        if not ok:
            results.write("[red]Trace failed — radio reported an error.[/red]")
            return

        self._pending_tag = tag
        wait_s = max(self._min_timeout_s, (suggested_timeout or 0) / 1000.0 + self._timeout_grace_s)
        self._schedule_timeout(wait_s)

    # ---------------------------------------------------------------- result

    def _schedule_timeout(self, seconds: float) -> None:
        if self._timeout_timer is not None:
            self._timeout_timer.stop()
        self._timeout_timer = self.set_interval(seconds, self._on_timeout, repeat=False)

    def _on_timeout(self) -> None:
        self._timeout_timer = None
        if self._pending_tag is None:
            return
        self._pending_tag = None
        self.query_one("#trace_results", RichLog).write(
            "[yellow]No response — the last repeater may be out of range.[/yellow]"
        )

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
            hop_hash = (
                (hop.get("hash") or b"").hex()
                if isinstance(hop.get("hash"), (bytes, bytearray))
                else str(hop.get("hash") or "")
            )
            name = self._name_for_hash(hop_hash)
            snr = hop.get("snr")
            snr_txt = f"{snr:+.1f} dB" if isinstance(snr, (int, float)) else "?"
            results.write(f"  {i}. {name}  [dim]{snr_txt}[/dim]")

        snr = final.get("snr")
        snr_txt = f"{snr:+.1f} dB" if isinstance(snr, (int, float)) else "?"
        results.write(f"  → us  [dim]{snr_txt}[/dim]")

    def _name_for_hash(self, hop_hash: str) -> str:
        """Map a path hash (pubkey prefix) to a known contact name."""
        for pubkey in self.client.contacts:
            if pubkey.lower().startswith(hop_hash.lower()):
                return self._contact_name(pubkey)
        return f"?({hop_hash})" if hop_hash else "?"
