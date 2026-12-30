import time

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches, WrongType
from textual.widgets import Button, DataTable, Input, Label, Static

from core.storage import KIND_CONTACT
from interface.sidebar import MeshSidebar
from screens.confirm_dialog import ConfirmDialog
from widgets.full_width_table import FullWidthDataTable

from .console import ConsoleMixin
from .constants import LEFT_SECTIONS, MANUAL_SECTIONS, RIGHT_SECTIONS, SECTION_TITLES, SECTIONS
from .radio import RadioMixin
from .renderers import SectionRenderers
from .trace import TraceMixin
from .widgets import SectionCollapsible

# Per-section loading registry, keyed by the section ids from SECTIONS.
# Each entry is (kind, fetch, renderer):
#
#   kind     "table"  → the content widget is a FullWidthDataTable
#              (id #rep_<key>) that its renderer fills in place
#            "static" → the content widget is a Static placeholder and
#              the renderer returns a markup string shown via _set_content
#
#   fetch    (source, name), used by _fetch_and_render:
#            "client" → await client.<name>(public_key)
#            "cli"    → await client.repeater_cli(public_key, <name>)
#            "self"   → await self.<name>()
#
#   renderer dashboard method name that renders the fetched data
SECTION_SPECS = {
    "status": ("table", ("client", "repeater_status"), "_render_status"),
    "telemetry": ("table", ("client", "repeater_telemetry"), "_render_telemetry"),
    "radio": ("table", ("self", "_fetch_radio_cli"), "_render_radio"),
    "acl": ("table", ("client", "repeater_acl"), "_render_acl"),
    # The binary regions request only returns a flat CSV of flood-allowed
    # names — no hierarchy, no flags. The remote CLI "region" command
    # returns the full indented tree with F (flood-allowed) markers, so
    # use that instead.
    "regions": ("static", ("cli", "region"), "_render_regions"),
    "neighbors": ("table", ("client", "repeater_neighbours"), "_render_neighbors"),
    "owner": ("table", ("client", "repeater_owner_info"), "_render_owner"),
}


class RepeaterDashboard(SectionRenderers, RadioMixin, TraceMixin, ConsoleMixin, VerticalScroll):
    """Dashboard with the repeater's sections plus a console for remote CLI.
    Each section has stable ids and a ⟳-refresh button; editing will be
    built on top of this later. A single generic button-handler dispatches
    on button id."""

    def __init__(self, repeater):
        super().__init__()
        self.repeater = repeater
        self._loading = False
        self._load_task = None
        self._console_busy = False
        self._radio_busy = False
        # Trace-to-this-repeater state (see start_trace)
        self._trace_tag = None
        self._trace_timer = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="rep_header"):
            yield Static(
                f"[bold]{self.repeater.repeater_name}[/bold]  [dim]({self.repeater.role_name})[/dim]",
                id="rep_title",
                markup=True,
            )
            # NOTE: do NOT add the U+FE0F variation selector to these
            # emoji (🛰️/🗑️ instead of 🛰️/🗑️). With VS16, rich's
            # cell-width computation (U+FE0F counts as 0 cells) disagrees
            # with how terminals render the glyph (full-width emoji), so
            # Textual's layout jumps around when hovering widgets next
            # to the icons. Without VS16 both agree and the header is
            # stable.
            if self.repeater.client.store is not None:
                fav = Label("[yellow]☆[/yellow]", id="rep_favorite")
                fav.tooltip = "Add to favorites"
                yield fav
            trace = Label("🛰", id="rep_trace")
            trace.tooltip = "Trace route to this repeater"
            yield trace
            delete = Label("[red]🗑[/red]", id="rep_delete")
            delete.tooltip = "Delete repeater"
            yield delete
            yield Static("", id="rep_spacer")
            yield Button("Refresh all", compact=True, id="rep_refresh_all")
            yield Button("Logout", compact=True, id="rep_logout")

        with Horizontal(id="rep_columns"):
            with Vertical(id="rep_col_left"):
                for key in LEFT_SECTIONS:
                    yield from self._compose_section(key)
            with Vertical(id="rep_col_right"):
                for key in RIGHT_SECTIONS:
                    yield from self._compose_section(key)
                yield from self._compose_quick_commands()
                yield from self._compose_console()

    def on_mount(self):
        # Reflect the persisted favorite state on the header star.
        store = self.repeater.client.store
        if store is not None and store.is_favorite(KIND_CONTACT, self._fav_key()):
            star = self.query_one("#rep_favorite", Label)
            star.update("[yellow]★[/yellow]")
            star.tooltip = "Remove from favorites"

        # Sections excluded from "Refresh all" get their tables pre-filled
        # with placeholder rows so they are visible without radio traffic;
        # values are fetched individually via the row ⟳-cells.
        if "radio" in MANUAL_SECTIONS:
            self.init_radio_table()

        # No radio traffic: just shows that the console is ready and
        # which role the current login has.
        self._console_line(
            "*",
            f"Logged in ({self.repeater.role_name}) — type a command and press Enter",
        )

    def _fav_key(self):
        """Repeaters are contacts: favorites are keyed on the pubkey prefix."""
        return self.repeater.public_key[:12].lower()

    @on(events.Click, "#rep_favorite")
    def toggle_favorite(self) -> None:
        store = self.repeater.client.store
        if store is None:
            return
        now = store.toggle_favorite(KIND_CONTACT, self._fav_key())
        star = self.query_one("#rep_favorite", Label)
        star.update("[yellow]★[/yellow]" if now else "[yellow]☆[/yellow]")
        star.tooltip = "Remove from favorites" if now else "Add to favorites"
        self.app.notify(
            "Added to favorites" if now else "Removed from favorites",
            timeout=3,
        )

    @on(events.Click, "#rep_delete")
    def delete_repeater(self) -> None:
        """Ask for confirmation, then delete the repeater and close the tab."""
        # push_screen_wait requires a worker context
        self.run_worker(self._delete_repeater_flow(), exclusive=True)

    async def _delete_repeater_flow(self) -> None:
        result = await self.app.push_screen_wait(
            ConfirmDialog(
                f'Delete repeater "{self.repeater.repeater_name}"?',
                checkbox_label="Also delete repeater history",
            )
        )
        if not result or not result[0]:
            return
        confirmed, delete_history = result

        ok = await self.repeater.client.delete_contact(self.repeater.public_key)
        if not ok:
            self.app.notify(
                "The repeater could not be deleted.",
                title="Deletion failed",
                timeout=5,
            )
            return

        # Optionally wipe stored history and favorite entry, and drop the
        # remembered login password — the repeater is gone from the book.
        store = self.repeater.client.store
        if store is not None:
            key = self._fav_key()
            if delete_history:
                store.delete_history(KIND_CONTACT, key)
            store.remove_favorite(KIND_CONTACT, key)
        self.repeater.client.remembered_passwords.pop(self.repeater.public_key, None)

        # Close this tab and refresh the sidebar list right away.
        await self.app.action_close_tab(f"repeater_{self.repeater.public_key}")
        try:
            await self.app.query_one(MeshSidebar).render_contacts_and_repeaters()
        except Exception:
            pass  # sidebar not mounted; its timer will refresh anyway

    def _compose_section(self, key):
        """Builds a section (Collapsible with ⟳-button and hint in the
        title row, plus the content below).
        Used with `yield from` in compose for both columns."""
        bar = Horizontal(
            Button("⟳", compact=True, id=f"rep_refresh_{key}", classes="rep_refresh"),
            Static("", id=f"rep_hint_{key}", markup=True, classes="rep_hint"),
        )
        with SectionCollapsible(
            title=SECTION_TITLES[key],
            id=f"rep_sec_{key}",
            classes="section",
            collapsed=False,
            header=bar,
        ):
            if SECTION_SPECS[key][0] == "table":
                yield FullWidthDataTable(id=f"rep_{key}")
            else:
                yield Static("[dim]Not loaded yet[/dim]", id=f"rep_{key}", markup=True)

    def on_unmount(self):
        if self._load_task and not self._load_task.done():
            self._load_task.cancel()
        self._stop_trace()

    @on(Button.Pressed)
    async def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "rep_logout":
            await self.repeater.show_login()
        elif bid == "rep_refresh_all":
            await self._load_all()
        elif bid.startswith("rep_refresh_"):
            key = bid.removeprefix("rep_refresh_")
            if key in SECTIONS:
                await self._load_section(key)
        elif bid == "rep_console_send":
            await self._console_send()
        elif bid == "rep_console_clear":
            self._console_clear()
        elif bid.startswith("rep_quick_"):
            await self._quick_command_pressed(int(bid.removeprefix("rep_quick_")))

    # Textual only collects @on handlers defined on the widget class
    # itself, so the bindings for widgets handled by the mixins live here
    # and delegate to the mixin methods.
    @on(events.Click, "#rep_trace")
    async def _trace_clicked(self) -> None:
        await self.start_trace()

    @on(Input.Submitted, "#rep_console_input")
    async def _console_submitted(self, event: Input.Submitted) -> None:
        await self._console_send()

    @on(DataTable.CellSelected, "#rep_radio")
    async def _radio_cell_selected(self, event: DataTable.CellSelected) -> None:
        await self.on_radio_fetch_pressed(event)

    async def _load_all(self):
        # The mesh lock serializes requests anyway; sequential loading
        # avoids piled-up timeouts. Ignored if a load is already running.
        # MANUAL_SECTIONS are skipped — they are only fetched on demand
        # (per-row ⟳-cells, or the section's own ⟳-button).
        if self._loading:
            return
        self._loading = True
        try:
            for key in SECTIONS:
                if key in MANUAL_SECTIONS:
                    continue
                await self._load_section(key)
        finally:
            self._loading = False

    async def _load_section(self, key):
        self._set_hint(key, "[dim]Loading...[/dim]")

        try:
            await self._fetch_and_render(key)
        except Exception as e:
            # A broken section must not be able to kill _load_all — show
            # the error in the section instead.
            self._set_content(key, f"[red]Error: {e}[/red]")
            self._set_hint(key, "[red]Failed[/red]")
            return

        self._set_hint(key, f"[dim]Updated {time.strftime('%H:%M:%S')}[/dim]")

    async def _fetch_and_render(self, key):
        client = self.repeater.client
        kind, (source, name), renderer = SECTION_SPECS[key]

        if source == "client":
            data = await getattr(client, name)(self.repeater.public_key)
        elif source == "cli":
            data = await client.repeater_cli(self.repeater.public_key, name)
        else:  # "self"
            data = await getattr(self, name)()

        render = getattr(self, renderer)
        if kind == "table":
            render(data)  # fills the #rep_<key> table in place
        else:
            self._set_content(key, render(data))

    def _set_content(self, key, text):
        try:
            self.query_one(f"#rep_{key}", Static).update(text)
        except (NoMatches, WrongType):
            # DataTable sections (status, telemetry, acl) render
            # themselves — but error strings must still be visible.
            if isinstance(text, str):
                try:
                    table = self.query_one(f"#rep_{key}", FullWidthDataTable)
                    table.clear(columns=True)
                    table.add_columns("Error")
                    table.add_row(Text.from_markup(text))
                except NoMatches:
                    pass

    def _set_hint(self, key, text):
        try:
            self.query_one(f"#rep_hint_{key}", Static).update(text)
        except NoMatches:
            pass
