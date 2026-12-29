import asyncio
import re
import time

from rich.markup import escape
from rich.text import Text
from textual import on, events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import CenterMiddle, Container, Horizontal, HorizontalGroup, Vertical, VerticalScroll
from textual.css.query import NoMatches, WrongType
from textual.widgets import Label, Input, Checkbox, Button, Rule, Static, Collapsible, RichLog, DataTable

from screens.confirm_dialog import ConfirmDialog
from screens.path_dialog import PathDialog
from interface_modules.sidebar import MeshSidebar
from meshcore_client import format_contact_path
from storage import KIND_CONTACT
from widgets.full_width_table import FullWidthDataTable


# Dashboard sections in display order. Each section has stable ids:
#   #rep_<key>          content (Static)
#   #rep_sec_<key>      Collapsible
#   #rep_refresh_<key}  ⟳ button
#   #rep_hint_<key>     "last updated" label
# Section editing will later be built on these ids and on the
# _render_<key> methods.
# The console (#rep_sec_console) is interactive and is NOT part of SECTIONS —
# no ⟳/Refresh all, but a Clear button in the bar.
SECTIONS = ["status", "telemetry", "radio", "acl", "regions", "neighbors", "owner"]

# Two-column layout: main sections to the left, neighbors and owner info to the right.
# The column split only affects layout — SECTIONS (load order) is unchanged.
LEFT_SECTIONS = ["status", "telemetry", "radio", "acl", "regions"]
RIGHT_SECTIONS = ["neighbors", "owner"]

SECTION_TITLES = {
    "status": "Telemetry",
    "telemetry": "LPP Sensors",
    "radio": "Radio settings",
    "acl": "ACL",
    "regions": "Regions",
    "neighbors": "Neighbors",
    "owner": "Owner info",
}

# ACL role byte from LOGIN_SUCCESS ("acl_permissions" on newer firmware):
# the two lowest bits = role (PERM_ACL_GUEST/READ_ONLY/READWRITE/ADMIN in
# firmware). The legacy "permissions" byte is only a 0/1 is_admin flag.
PERM_ROLES = {0: "Guest", 1: "Read-only", 2: "Read/Write", 3: "Admin"}

# Remote CLI commands whose output is read into the "Radio settings"
# section. The companion protocol has no readback for radio settings,
# so the values are fetched one at a time over the repeater's CLI —
# like the quick commands below, except the replies are shown as
# labelled lines in the section instead of being logged to the console.
#
# To add a setting, append a (label, command) tuple here; the reply is
# rendered as one line ("label: reply"). A timeout shows "no response".
RADIO_CLI_COMMANDS = [
    ("Radio", "get radio"),
    ("Latitude", "get lat"),
    ("Longitude", "get lon"),
    ("TX power", "get tx"),
    ("RX gain", "get radio.rxgain"),
    ("FEM RX gain", "get radio.fem.rxgain"),
    ("FEM TX gain", "get radio.fem.txgain"),
    ("Duty cycle", "get dutycycle"),
    ("Powersaving", "powersaving"),
]

# Quick console commands — buttons in the "Quick commands" section of the
# repeater dashboard, right above the console. Clicking a button sends the
# command to the repeater's CLI; the reply is logged in the console
# transcript like any other command.
#
# To add your own button, append a (label, command) tuple here. The
# command string is sent as-is; "{epoch}" is replaced with the current
# epoch seconds when the button is clicked (that's how "time" gets its
# argument). Buttons are laid out in rows of QUICK_ROWS_PER_ROW.
QUICK_COMMANDS = [
    ("Advert", "advert"),
    ("Advert zero-hop", "advert.zerohop"),
    ("Reboot", "reboot"),
    ("Start OTA", "start ota"),
    ("Discover neighbors", "discover.neighbors"),
    ("Time", "time {epoch}"),
]

QUICK_ROWS_PER_ROW = 3


def _fmt_timeago(secs):
    """Formats uptime in seconds as e.g. '3d 4h 5m'."""
    if secs is None:
        return "?"
    secs = int(secs)
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d}d")
    if h or d:
        parts.append(f"{h}h")
    parts.append(f"{m}m")
    if not d and not h:
        parts.append(f"{s}s")
    return " ".join(parts)


def _fmt_value(value):
    """Formats an LPP value (scalar, list or dict) as a string."""
    if isinstance(value, dict):
        return ", ".join(f"{k}={_fmt_value(v)}" for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return ", ".join(_fmt_value(v) for v in value)
    return str(value)


# Units per Cayenne LPP sensor type (names as sent by the meshcore lib).
_LPP_UNITS = {
    "temperature": "°C",
    "humidity": "%",
    "illuminance": "lx",
    "barometer": "hPa",
    "voltage": "V",
    "current": "A",
    "frequency": "Hz",
    "percentage": "%",
    "altitude": "m",
    "concentration": "ppm",
    "power": "W",
    "distance": "m",
    "energy": "kWh",
    "direction": "°",
    "time": "s",
    "load": "N",
}

# Units for the individual keys of multi-field readings (gps, etc).
_LPP_KEY_UNITS = {
    "latitude": "°",
    "longitude": "°",
    "altitude": "m",
}


def _fmt_reading(sensor_type, value):
    """Formats an LPP value, appending the sensor's unit when known."""
    if isinstance(value, dict):
        parts = []
        for k, v in value.items():
            unit = _LPP_KEY_UNITS.get(k, "")
            parts.append(f"{k}={_fmt_value(v)}{unit}")
        return ", ".join(parts)
    # Small currents are easier to read in mA (e.g. 0.05 A -> 50 mA)
    if sensor_type == "current" and isinstance(value, (int, float)) \
            and value and abs(value) < 0.1:
        return f"{value * 1000:g} mA"
    text = _fmt_value(value)
    unit = _LPP_UNITS.get(sensor_type)
    return f"{text} {unit}" if unit else text


class ConsoleInput(Input):
    """Command input with ↑/↓ history (in-memory, per console).

    Input doesn't bind up/down itself, so bindings are safe to add here.
    """

    BINDINGS = [
        Binding("up", "hist_prev", show=False),
        Binding("down", "hist_next", show=False),
    ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._history = []
        self._hist_pos = 0

    def push_history(self, command):
        self._history.append(command)
        self._history = self._history[-50:]  # cap
        self._hist_pos = len(self._history)

    def action_hist_prev(self):
        if not self._history:
            return
        self._hist_pos = max(0, self._hist_pos - 1)
        self.value = self._history[self._hist_pos]

    def action_hist_next(self):
        if not self._history:
            return
        self._hist_pos = min(len(self._history), self._hist_pos + 1)
        self.value = (
            self._history[self._hist_pos]
            if self._hist_pos < len(self._history)
            else ""
        )


class Repeater(Container):
    """Repeater tab: shows the login form until the login is
    confirmed, then the dashboard. The login and dashboard views swap
    children via remove_children() + mount()."""

    def __init__(self, client, public_key):
        super().__init__()
        self.client = client
        self.public_key = public_key
        self.contact = None
        self.repeater_name = "Unknown"
        self.permissions = None  # ACL role byte from LOGIN_SUCCESS
        self.dashboard = None

    def compose(self) -> ComposeResult:
        if self.client.mc is not None:
            contact = self.client.mc.get_contact_by_key_prefix(self.public_key)
            if contact:
                self.contact = contact
                self.repeater_name = contact.get("adv_name") or "Unknown"

        yield RepeaterLogin(self)

    @property
    def role_name(self):
        if self.permissions is None:
            return "unknown role"
        return PERM_ROLES.get(self.permissions & 0x03, "unknown role")

    async def show_dashboard(self):
        self.remove_children()
        self.dashboard = RepeaterDashboard(self)
        await self.mount(self.dashboard)

    async def show_login(self):
        self.permissions = None
        self.dashboard = None
        self.remove_children()
        await self.mount(RepeaterLogin(self))


class RepeaterLogin(Container):
    """Login form for a repeater: password or guest/ACL."""

    def __init__(self, repeater):
        super().__init__()
        self.repeater = repeater
        self._busy = False

    def compose(self) -> ComposeResult:
        connected = self.repeater.client.connected
        has_saved = bool(self.repeater.client.remembered_passwords.get(self.repeater.public_key))

        # Header row (like Contact_chat's #messages_header): the radio's
        # saved routing path for this contact. Click it to reset the path
        # (see _reset_path_flow). A stale path (e.g. saved by another app)
        # can make login and CLI commands time out.
        with HorizontalGroup(id="login_header"):
            path = Label(self._path_markup(), id="login_path", markup=True)
            path.tooltip = "Path — click to edit or reset"
            yield path

        # CenterMiddle does NOT center multiple direct children
        # horizontally (its align: center middle only works for a single
        # child). The form is therefore wrapped in a single Vertical that
        # CenterMiddle centers as one block — both horizontally and
        # vertically.
        with CenterMiddle(id="Auth_Repeater"):
            with Vertical(id="login_form"):
                yield Label(self.repeater.repeater_name)
                yield Rule()
                yield Input(placeholder="Repeater password...", id="password", compact=True, password=True)
                yield Checkbox("Remember password", compact=True, id="remember")
                yield Button("Login with password", compact=True, id="login_password", disabled=not connected)
                yield Button("Login as Guest/ACLs", compact=True, id="login_guest", disabled=not connected)
                if has_saved:
                    yield Button("Login with saved password", compact=True, id="login_saved", disabled=not connected)
                yield Static("", id="login_status", markup=True)

    def _path_markup(self):
        contact = self.repeater.contact
        if not contact:
            return "[dim]No saved path info (contact not in book)[/dim]"
        return f"{format_contact_path(contact)}"

    def _refresh_path(self) -> None:
        try:
            self.query_one("#login_path", Static).update(self._path_markup())
        except NoMatches:
            pass

    @on(Button.Pressed)
    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if self._busy:
            return

        bid = event.button.id
        if bid == "login_password":
            await self._login(self.query_one("#password", Input).value)
        elif bid == "login_guest":
            await self._login("")
        elif bid == "login_saved":
            await self._login(self.repeater.client.remembered_passwords.get(self.repeater.public_key, ""))

    @on(events.Click, "#login_path")
    def reset_path(self) -> None:
        """Let the user reset to flood or type a new path manually."""
        # push_screen_wait requires a worker context
        self.run_worker(self._reset_path_flow(), exclusive=True)

    async def _reset_path_flow(self):
        choice = await self.app.push_screen_wait(
            PathDialog(
                title=f"Path to \"{self.repeater.repeater_name}\"",
                value=self._current_path_text(),
            )
        )
        if choice is None:  # dismissed — nothing chosen
            return

        action, value = choice
        if action == "direct":
            await self._reset_to_direct()
            return
        if action == "flood" or not value:
            await self._reset_to_flood()
            return

        ok = await self.repeater.client.set_contact_path(
            self.repeater.public_key, value
        )
        if ok:
            self._refresh_path()
            self.app.notify(
                "Path updated: " + value,
                timeout=3,
            )
        else:
            self.app.notify(
                "The path could not be saved.",
                title="Path failed",
                timeout=5,
            )

    async def _reset_to_direct(self):
        ok = await self.repeater.client.set_contact_direct(self.repeater.public_key)
        if ok:
            self._refresh_path()
            self.app.notify(
                "Routing path reset — direct",
                timeout=3,
            )
        else:
            self.app.notify(
                "The path could not be reset.",
                title="Reset failed",
                timeout=5,
            )

    async def _reset_to_flood(self):
        ok = await self.repeater.client.reset_contact_path(self.repeater.public_key)
        if ok:
            self._refresh_path()
            self.app.notify(
                "Routing path reset — flooding again",
                timeout=3,
            )
        else:
            self.app.notify(
                "The path could not be reset.",
                title="Reset failed",
                timeout=5,
            )

    def _current_path_text(self):
        """The saved path as comma-separated hops for the editor prefill.

        Each hop is shown as the contact name when its hash prefix
        matches a known public key, otherwise as the raw hex hash.
        """
        contact = self.repeater.contact or {}
        hops = contact.get("out_path_len", -1)
        path = contact.get("out_path") or ""
        if hops <= 0 or not path:
            return ""
        # Each hop is path-hash-mode + 1 bytes = 2*(mode+1) hex chars.
        size = 2 * (max(contact.get("out_path_hash_mode", 0), 0) + 1)
        chunks = [path[i : i + size] for i in range(0, min(len(path), hops * size), size)]
        return ", ".join(self._hop_label(c) for c in chunks)

    def _hop_label(self, hop_hash):
        """Contact name for a path hash, or the hash itself if unknown."""
        contacts = self.repeater.client.contacts
        for pubkey in contacts:
            if pubkey.lower().startswith(hop_hash.lower()):
                name = (contacts.get(pubkey) or {}).get("adv_name")
                if name:
                    return name
        return hop_hash

    def _status(self, message):
        try:
            self.query_one("#login_status", Static).update(message)
        except NoMatches:
            pass

    def _set_buttons(self, disabled):
        for button in self.query(Button):
            button.disabled = disabled

    async def _login(self, password):
        repeater = self.repeater
        client = repeater.client

        # Guard even if the button was forced active while offline
        if not client.connected or client.mc is None:
            self._status("[red]Radio not connected[/red]")
            return

        self._busy = True
        self._set_buttons(True)
        self._status("[dim]Logging in...[/dim]")

        ok, payload = await client.login_repeater(repeater.public_key, password)

        if not ok:
            self._busy = False
            self._set_buttons(not client.connected)
            self._status("[red]Login failed — wrong password, or key not in ACL (guest)[/red]")
            return

        # Remember password: in-memory only, never to disk. Empty
        # passwords (guest) are not stored; remember=False clears existing ones.
        key = repeater.public_key
        remember = self.query_one("#remember", Checkbox).value
        if password and remember:
            client.remembered_passwords[key] = password
        elif not remember:
            client.remembered_passwords.pop(key, None)

        # Newer firmware sends the real ACL role byte as "acl_permissions"
        # (role in the two lowest bits); the legacy "permissions" byte is
        # only a 0/1 is_admin flag. Prefer the new one, fall back to the
        # legacy byte on older repeaters.
        payload = payload or {}
        repeater.permissions = payload.get("acl_permissions")
        if repeater.permissions is None:
            repeater.permissions = payload.get("permissions")
        await repeater.show_dashboard()


class SectionCollapsible(Collapsible):
    """Collapsible that renders an extra widget row next to its title.

    Plain Collapsible only allows content below the title; this subclass
    puts `header` widgets on the same line as the title itself.
    """

    def __init__(self, *children, header=None, **kwargs):
        super().__init__(*children, **kwargs)
        if header is None:
            header = []
        elif not isinstance(header, (list, tuple)):
            header = [header]
        self._header = list(header)

    def compose(self) -> ComposeResult:
        with Horizontal(classes="rep_header_row"):
            yield self._title
            yield from self._header
        with self.Contents():
            yield from self._contents_list


class RepeaterDashboard(VerticalScroll):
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

    def _compose_quick_commands(self):
        """Quick commands section: buttons that send common CLI commands
        to the repeater; the replies are logged in the console transcript.
        The button list lives in QUICK_COMMANDS (module top) — adding a
        button is just appending a (label, command) tuple there."""
        with SectionCollapsible(
            title="Quick commands",
            id="rep_sec_quick",
            classes="section",
            collapsed=False,
        ):
            for row_start in range(0, len(QUICK_COMMANDS), QUICK_ROWS_PER_ROW):
                with Horizontal(classes="rep_quick_row"):
                    for i, (label, _command) in enumerate(
                        QUICK_COMMANDS[row_start : row_start + QUICK_ROWS_PER_ROW]
                    ):
                        yield Button(
                            label,
                            compact=True,
                            id=f"rep_quick_{row_start + i}",
                            classes="rep_quick",
                        )

    @on(events.Click, "#rep_delete")
    def delete_repeater(self) -> None:
        """Ask for confirmation, then delete the repeater and close the tab."""
        # push_screen_wait requires a worker context
        self.run_worker(self._delete_repeater_flow(), exclusive=True)

    async def _delete_repeater_flow(self) -> None:
        result = await self.app.push_screen_wait(
            ConfirmDialog(
                f"Delete repeater \"{self.repeater.repeater_name}\"?",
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
        self.repeater.client.remembered_passwords.pop(
            self.repeater.public_key, None
        )

        # Close this tab and refresh the sidebar list right away.
        await self.app.action_close_tab(f"repeater_{self.repeater.public_key}")
        try:
            await self.app.query_one(MeshSidebar).render_contacts_and_repeaters()
        except Exception:
            pass  # sidebar not mounted; its timer will refresh anyway

    # ---------- Trace to this repeater (result shown as a toast) ----------

    # Minimum wait for a trace result even if the radio suggests less,
    # and extra grace on top of the firmware-suggested round-trip time
    # (same values as the trace page in screens/trace.py).
    _trace_min_timeout_s = 15.0
    _trace_grace_s = 10.0

    def _trace_pubkeys(self):
        """Public keys for the full trace route: forward hops → repeater →
        return hops.

        Built from the repeater's stored contact path (the hops configured
        via the path dialog), e.g. a stored path "b, c" traces as
        us → b → c → repeater → c → b → us. Repeaters without a stored
        path (direct or flood) are traced directly.
        """
        client = self.repeater.client
        contact = None
        if client.mc is not None:
            contact = client.mc.get_contact_by_key_prefix(self.repeater.public_key)
        if contact is None:
            contact = self.repeater.contact
        contact = contact or {}
        hops = contact.get("out_path_len", -1)
        path = contact.get("out_path") or ""
        if hops <= 0 or not path:
            return [self.repeater.public_key]
        # Each hop is path-hash-mode + 1 bytes = 2*(mode+1) hex chars.
        size = 2 * (max(contact.get("out_path_hash_mode", 0), 0) + 1)
        stored = [path[i : i + size] for i in range(0, min(len(path), hops * size), size)]
        stored = [h for h in stored if h]
        return stored + [self.repeater.public_key] + stored[::-1]

    @on(events.Click, "#rep_trace")
    async def start_trace(self) -> None:
        """Send a trace route through this repeater and toast the result.

        The route follows the repeater's stored contact path (the hops
        configured via the path dialog), forward and back, so the trace
        tests the actual path to the repeater instead of a single direct
        hop.
        """
        client = self.repeater.client

        # One trace at a time; ignore clicks while it is in flight.
        if self._trace_tag is not None:
            return

        if not client.connected or client.mc is None:
            self.app.notify(
                "Radio not connected",
                title="Trace",
                severity="error",
            )
            return

        ok, tag, suggested_timeout = await client.send_trace(
            self._trace_pubkeys()
        )
        if not ok:
            self.app.notify(
                "Trace failed — radio reported an error.",
                title="Trace",
                severity="error",
            )
            return

        self._trace_tag = tag
        client.add_trace_listener(self._on_trace_result)

        wait_s = max(
            self._trace_min_timeout_s,
            (suggested_timeout or 0) / 1000.0 + self._trace_grace_s,
        )
        if self._trace_timer is not None:
            self._trace_timer.stop()
        self._trace_timer = self.set_interval(
            wait_s, self._on_trace_timeout, repeat=False
        )

        self.app.notify(
            f"Tracing to {self.repeater.repeater_name}...",
            title="Trace",
            timeout=wait_s,
        )

    def _stop_trace(self) -> None:
        """Drop the pending trace (used on unmount)."""
        if self._trace_tag is not None:
            self.repeater.client.remove_trace_listener(self._on_trace_result)
            self._trace_tag = None
        if self._trace_timer is not None:
            self._trace_timer.stop()
            self._trace_timer = None

    def _on_trace_result(self, tag, result) -> None:
        """Trace listener callback; runs in the same asyncio loop as the UI."""
        if tag != self._trace_tag:
            return
        self._trace_tag = None
        self.repeater.client.remove_trace_listener(self._on_trace_result)
        if self._trace_timer is not None:
            self._trace_timer.stop()
            self._trace_timer = None
        self.app.notify(
            self._format_trace(result),
            title=f"Trace → {self.repeater.repeater_name}",
            markup=True,
            timeout=15,
        )

    def _on_trace_timeout(self) -> None:
        self._trace_timer = None
        if self._trace_tag is None:
            return
        self._trace_tag = None
        self.repeater.client.remove_trace_listener(self._on_trace_result)
        self.app.notify(
            "No response — the repeater may be out of range.",
            title="Trace",
            severity="warning",
            timeout=10,
        )

    def _format_trace(self, result) -> str:
        """Formats a TRACE_DATA payload as a multi-line toast message."""
        path = result.get("path") or []
        # Last entry is our own hop: SNR to us only, no hash.
        hops = path[:-1] if len(path) > 1 else []
        final = path[-1] if path else {}

        lines = ["[green]Trace complete:[/green]"]
        for i, hop in enumerate(hops, start=1):
            hop_hash = hop.get("hash")
            hop_hash = (
                hop_hash.hex()
                if isinstance(hop_hash, (bytes, bytearray))
                else str(hop_hash or "")
            )
            name = self._name_for_hash(hop_hash)
            snr = hop.get("snr")
            snr_txt = f"{snr:+.1f} dB" if isinstance(snr, (int, float)) else "?"
            lines.append(f"  {i}. {name}  [dim]{snr_txt}[/dim]")

        snr = final.get("snr")
        snr_txt = f"{snr:+.1f} dB" if isinstance(snr, (int, float)) else "?"
        lines.append(f"  → us  [dim]{snr_txt}[/dim]")
        return "\n".join(lines)

    def _name_for_hash(self, hop_hash: str) -> str:
        """Map a path hash (pubkey prefix) to a known contact name."""
        contacts = self.repeater.client.contacts
        for pubkey in contacts:
            if pubkey.lower().startswith(hop_hash.lower()):
                contact = contacts.get(pubkey) or {}
                return contact.get("adv_name") or pubkey[:12]
        return f"?({hop_hash})" if hop_hash else "?"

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
            if key == "neighbors":
                yield FullWidthDataTable(id="rep_neighbors")
            elif key == "telemetry":
                yield FullWidthDataTable(id="rep_telemetry")
            elif key == "status":
                yield FullWidthDataTable(id="rep_status")
            elif key == "acl":
                yield FullWidthDataTable(id="rep_acl")
            elif key == "owner":
                yield FullWidthDataTable(id="rep_owner")
            elif key == "radio":
                yield FullWidthDataTable(id="rep_radio")
            else:
                yield Static("[dim]Not loaded yet[/dim]", id=f"rep_{key}", markup=True)

    def _compose_console(self):
        """Console section: transcript + input for remote CLI commands.

        The command is sent as a DM with txt_type=CLI_DATA and the reply
        comes back as a contact message with the same txt_type — see
        MeshCoreClient.repeater_cli. Interactive: no ⟳/Refresh-all.
        """
        with Collapsible(
            title="Console",
            id="rep_sec_console",
            classes="section",
            collapsed=False,
        ):
            with Horizontal(classes="rep_sec_bar"):
                yield Button("Clear", compact=True, id="rep_console_clear")
                yield Static("", id="rep_hint_console", markup=True)
            # min_width=0 + wrap: RichLog-default (78) orsakar
            # horisontell overflow i kolumnens 1fr-bredd
            yield RichLog(
                id="rep_console_log",
                markup=True,
                wrap=True,
                min_width=0,
            )
            with Horizontal(id="rep_console_row"):
                yield ConsoleInput(
                    placeholder="Command...", id="rep_console_input", compact=True
                )
                yield Button("Send", compact=True, id="rep_console_send")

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

    async def _quick_command_pressed(self, index):
        """Handles a quick command button press. Commands may contain
        "{epoch}", which is replaced with the current epoch seconds
        (used by the "time" command)."""
        if not (0 <= index < len(QUICK_COMMANDS)):
            return
        _label, command = QUICK_COMMANDS[index]
        await self._send_cli_command(command.replace("{epoch}", str(int(time.time()))))

    @on(Input.Submitted, "#rep_console_input")
    async def on_console_submitted(self, event: Input.Submitted) -> None:
        await self._console_send()

    async def _load_all(self):
        # The mesh lock serializes requests anyway; sequential loading
        # avoids piled-up timeouts. Ignored if a load is already running.
        if self._loading:
            return
        self._loading = True
        try:
            for key in SECTIONS:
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

        if key == "status":
            data = await client.repeater_status(self.repeater.public_key)
            self._set_content(key, self._render_status(data))
        elif key == "telemetry":
            data = await client.repeater_telemetry(self.repeater.public_key)
            self._set_content(key, self._render_telemetry(data))
        elif key == "radio":
            data = await self._fetch_radio_cli()
            self._render_radio(data)
        elif key == "acl":
            data = await client.repeater_acl(self.repeater.public_key)
            self._set_content(key, self._render_acl(data))
        elif key == "regions":
            # The binary regions request only returns a flat CSV of
            # flood-allowed names — no hierarchy, no flags. The remote
            # CLI "region" command returns the full indented tree with
            # F (flood-allowed) markers, so use that instead.
            data = await client.repeater_cli(self.repeater.public_key, "region")
            self._set_content(key, self._render_regions(data))
        elif key == "neighbors":
            data = await client.repeater_neighbours(self.repeater.public_key)
            self._render_neighbors(data)
        elif key == "owner":
            data = await client.repeater_owner_info(self.repeater.public_key)
            self._set_content(key, self._render_owner(data))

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

    # ---------- Renderers (one per section; editing will be built on them later) ----------

    @staticmethod
    def _sep_row():
        """Dim horizontal separator row for the status table."""
        return Text("─" * 10, style="dim")

    @staticmethod
    def _fmt_num(value):
        """Formats an integer counter with a space as thousands
        separator, e.g. 100000 -> '100 000'. Non-integers (and None)
        are passed through as-is."""
        if value is None:
            return "?"
        if isinstance(value, int):
            return f"{value:,}".replace(",", " ")
        return str(value)

    def _fmt_airtime(self, secs):
        """Formats airtime in seconds (as reported by the radio,
        which already divides milliseconds by 1000) as a
        human-readable duration, e.g. '1d 2h 3m 4s'."""
        if secs is None:
            return "?"
        try:
            secs = int(secs)
        except (TypeError, ValueError):
            return str(secs)
        d, rem = divmod(secs, 86400)
        h, rem = divmod(rem, 3600)
        m, s = divmod(rem, 60)
        parts = []
        if d:
            parts.append(f"{d}d")
        if h:
            parts.append(f"{h}h")
        if m:
            parts.append(f"{m}m")
        if s or not parts:
            parts.append(f"{s}s")
        return " ".join(parts)

    def _render_status(self, data):
        table = self.query_one("#rep_status", FullWidthDataTable)
        table.clear(columns=True)

        if not data:
            table.add_columns("Field", Text("Value", justify="right"))
            table.add_row("-", "No response from repeater")
            return

        sep = self._sep_row()
        rows = [
            ("Battery", f"{data.get('bat') / 1000:.2f} V"),
            ("Uptime", _fmt_timeago(data.get('uptime'))),
            ("Airtime TX", self._fmt_airtime(data.get('airtime'))),
            ("Airtime RX", self._fmt_airtime(data.get('rx_airtime'))),
            (sep, ""),
            ("Noise floor", f"{data.get('noise_floor')} dBm"),
            ("Last RSSI", f"{data.get('last_rssi')} dBm"),
            ("Last SNR", f"{data.get('last_snr')} dB"),
            (sep, ""),
            ("RX/TX", f"{self._fmt_num(data.get('nb_recv'))} recv / "
                      f"{self._fmt_num(data.get('nb_sent'))} sent"),
            ("Flood RX/TX", f"{self._fmt_num(data.get('recv_flood'))} / "
                            f"{self._fmt_num(data.get('sent_flood'))}"),
            ("Direct RX/TX", f"{self._fmt_num(data.get('recv_direct'))} / "
                             f"{self._fmt_num(data.get('sent_direct'))}"),
            ("Dups", f"{self._fmt_num(data.get('direct_dups'))} direct / "
                     f"{self._fmt_num(data.get('flood_dups'))} flood"),
        ]
        if data.get("recv_errors") is not None:
            errors = data.get('recv_errors')
            # Errors as a share of the received packets
            nb_recv = data.get('nb_recv') or 0
            pct = f" ({errors / nb_recv * 100:.0f}%)" if nb_recv else ""
            rows.append(("RX errors", f"{self._fmt_num(errors)}{pct}"))

        # Field-kolumnen anpassas till innehållet; Value tar resten
        field_w = max([len("Field"), *(len(str(f)) for f, _ in rows)])
        table.add_column("Field", width=field_w)
        table.add_column(Text("Value", justify="right"))

        for field, value in rows:
            table.add_row(field, Text(value, justify="right"))

    def _render_telemetry(self, data):
        table = self.query_one("#rep_telemetry", FullWidthDataTable)
        table.clear(columns=True)

        # req_telemetry_sync returns the readings list directly
        # (old dict format with "lpp" key kept as fallback)
        if isinstance(data, list):
            readings = data
        else:
            readings = (data or {}).get("lpp") or []
        if not readings:
            table.add_columns("Ch", "Sensor", "Value")
            table.add_row("-", "No telemetry readings", "-")
            return

        channels = [str(r.get("channel", "-")) for r in readings]
        # Ch-kolumnen anpassas till innehållet; Sensor/Value tar resten
        table.add_column("Ch", width=max(len("Ch"), *(len(c) for c in channels)))
        table.add_columns("Sensor", "Value")

        for r in readings:
            table.add_row(
                str(r.get("channel", "-")),
                str(r.get("type", "?")),
                _fmt_reading(r.get("type"), r.get("value")),
            )

    async def _fetch_radio_cli(self):
        """Runs every command in RADIO_CLI_COMMANDS against the repeater
        and returns a list of (label, reply) pairs. A reply is None when
        the repeater did not answer (timeout, offline or no ACL)."""
        client = self.repeater.client
        results = []
        for label, command in RADIO_CLI_COMMANDS:
            reply = await client.repeater_cli(self.repeater.public_key, command)
            results.append((label, self._clean_cli_reply(reply)))
        return results

    @staticmethod
    def _clean_cli_reply(reply):
        """Strips the remote CLI's echoed prompt ("> ") from each result
        line so the table shows just the value. None passes through."""
        if not isinstance(reply, str):
            return reply
        lines = (re.sub(r"^\s*>+\s?", "", line) for line in reply.splitlines())
        return "\n".join(lines).strip()

    def _render_radio(self, data):
        table = self.query_one("#rep_radio", FullWidthDataTable)
        table.clear(columns=True)
        table.add_column("Setting")
        table.add_column("Value", key="value")
        table.add_column(Text("", justify="center"), key="fetch", width=1)
        for label, reply in data:
            if reply is None:
                value = Text.from_markup("[red]no response[/red]")
            else:
                value = reply
            table.add_row(label, value, Text("⟳", justify="center"))

    @on(DataTable.CellSelected, "#rep_radio")
    async def on_radio_fetch_pressed(self, event: DataTable.CellSelected) -> None:
        """Re-fetches just the value of the row whose ⟳-cell was clicked."""
        if event.cell_key.column_key != "fetch" or self._radio_busy:
            return
        index = event.coordinate.row
        if not (0 <= index < len(RADIO_CLI_COMMANDS)):
            return
        _label, command = RADIO_CLI_COMMANDS[index]
        self._radio_busy = True
        table = self.query_one("#rep_radio", FullWidthDataTable)
        row_key = list(table.rows)[index]
        table.update_cell(row_key, "value", "…")
        try:
            reply = await self.repeater.client.repeater_cli(
                self.repeater.public_key, command
            )
            reply = self._clean_cli_reply(reply)
            if reply is None:
                reply = Text.from_markup("[red]no response[/red]")
            table.update_cell(row_key, "value", reply)
        finally:
            self._radio_busy = False

    def _render_acl(self, data):
        table = self.query_one("#rep_acl", FullWidthDataTable)
        table.clear(columns=True)
        table.add_columns("Node", "Role")

        # req_acl_sync returns the ACL list directly
        # (old dict format with "acl_data" key kept as fallback)
        if isinstance(data, list):
            entries = data
        else:
            entries = (data or {}).get("acl_data") or []
        if not entries:
            table.add_row("-", "ACL empty or no response")
            return

        client = self.repeater.client
        for entry in entries:
            key = entry.get("key", "")
            # ACL keys are prefixes (12 hex chars); the name is looked up
            # in the local contact book, otherwise fall back to the key
            name = client.contact_name(key) or key
            role = PERM_ROLES.get(entry.get("perm", 0) & 0x03, "?")
            table.add_row(name, role)

    def _render_regions(self, data):
        if not data:
            return "[dim]No response (the CLI requires a login)[/dim]"
        # The CLI "region" command returns an indented tree, one space
        # per level, with "F" marking flood-allowed regions and "^" the
        # home region, e.g.:
        #   * F
        #   cz
        #    cz-jmk F
        # Rebuild the tree from the indentation and render it with
        # box-drawing characters (├─ └─ │).
        entries = []
        for raw in str(data).splitlines():
            if not raw.strip():
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            line = raw.strip()
            # Firmware format is "name[^][ F]": strip the flood flag first,
            # then the home marker (region names can't contain ^ or spaces).
            flag = ""
            m = re.search(r"(?:\s|\[)F\]?$", line)
            if m:
                flag = line[m.start():].strip()  # "F" or "[F]"
                line = line[:m.start()].rstrip()
            home = ""
            if line.endswith("^"):
                home = "^"
                line = line[:-1].rstrip()
            label = escape(line)
            if home:
                label += " [yellow]^[/yellow]"
            if flag:
                label += " [green]F[/green]"
            entries.append((indent, {"label": label, "children": []}))

        if not entries:
            return "[dim]No regions configured[/dim]"

        # Normalize indentation to depth levels (robust vs indent width)
        depth_of = {ind: i for i, ind in enumerate(sorted({i for i, _ in entries}))}

        # Rebuild the parent/child structure
        roots = []
        stack = []  # (depth, node)
        for indent, node in entries:
            depth = depth_of[indent]
            while stack and stack[-1][0] >= depth:
                stack.pop()
            if stack:
                stack[-1][1]["children"].append(node)
            else:
                roots.append(node)
            stack.append((depth, node))

        def render(nodes, prefix):
            lines = []
            for i, node in enumerate(nodes):
                last = i == len(nodes) - 1
                lines.append(prefix + ("└─ " if last else "├─ ") + node["label"])
                lines.extend(
                    render(node["children"], prefix + ("   " if last else "│  "))
                )
            return lines

        out = []
        for node in roots:  # root (wildcard "*") printed without connector
            out.append(node["label"])
            out.extend(render(node["children"], ""))
        out.append("[dim]F = flood allowed · ^ = home region[/dim]")
        return "\n".join(out)

    def _render_neighbors(self, data):
        table = self.query_one("#rep_neighbors", FullWidthDataTable)

        # Clear previous content and columns
        table.clear(columns=True)

        table.add_columns("Neighbor", "SNR", Text("Last seen", justify="right"))

        if not data:
            table.add_row("No response", "-", Text("-", justify="right"))
            return

        client = self.repeater.client
        neighbours = data.get("neighbours") or []
        total = data.get("neighbours_count", len(neighbours))

        # Sortera på SNR, högst först; saknas SNR hamnar sist
        neighbours.sort(
            key=lambda n: n.get("snr") if isinstance(n.get("snr"), (int, float)) else float("-inf"),
            reverse=True,
        )

        for n in neighbours:
            key = n.get("pubkey", "")
            name = client.contact_name(key) or key

            snr = n.get("snr", "?")
            secs_ago = n.get("secs_ago", "?")

            table.add_row(
                name,
                str(snr),
                Text(_fmt_timeago(secs_ago), justify="right")
            )

        if not neighbours:
            table.add_row("No neighbors found", "-", Text("-", justify="right"))

    def _render_owner(self, data):
        table = self.query_one("#rep_owner", FullWidthDataTable)
        table.clear(columns=True)
        table.add_columns("Field", "Value")

        if not data:
            table.add_row("-", "No response (requires firmware ver. level 2+)")
            return

        table.add_row("Firmware", str(data.get("firmware_version", "?")))
        table.add_row("Name", str(data.get("name", "?")))
        table.add_row("Owner", str(data.get("owner", "?")))

    # ---------- Console (remote CLI) ----------

    def _console_line(self, kind, text):
        """Appends a line to the transcript. kind: > sent, < reply,
        ! error, * info. The text must be escaped by the caller
        (rich.markup) — only the kind prefix is our own markup."""
        try:
            log = self.query_one("#rep_console_log", RichLog)
        except NoMatches:
            return
        color = {">": "cyan", "<": "white", "!": "red", "*": "dim"}.get(kind, "white")
        log.write(f"[{color}]{kind}[/] {text}")

    def _console_clear(self):
        try:
            self.query_one("#rep_console_log", RichLog).clear()
        except NoMatches:
            pass

    def _set_console_enabled(self, enabled):
        for widget in self.query(
            "#rep_console_input, #rep_console_send, #rep_sec_quick Button"
        ):
            widget.disabled = not enabled

    async def _console_send(self):
        try:
            inp = self.query_one("#rep_console_input", ConsoleInput)
        except NoMatches:
            return

        command = inp.value.strip()
        if not command:
            return

        # Clear the input before sending — the command goes into the
        # history either way.
        inp.push_history(command)
        inp.value = ""
        await self._send_cli_command(command)

    async def _send_cli_command(self, command):
        """Sends a CLI command to the repeater and logs the reply in the
        console transcript. Shared by the console input and the quick
        command buttons."""
        client = self.repeater.client

        if self._console_busy:
            return

        # Guard even if the input was forced active while offline
        if not client.connected or client.mc is None:
            self._console_line("!", "[red]Radio not connected[/red]")
            return

        # TODO: confirmation dialog for dangerous commands (reboot, erase,
        # factory, set prv.key, start ota, ...) before they are sent —
        # MeshMonitor has a similar guard. Deliberately skipped in v1.

        self._console_busy = True
        self._set_console_enabled(False)
        self._console_line(">", escape(command))
        self._set_hint("console", "[dim]Sending...[/dim]")

        reply = await client.repeater_cli(self.repeater.public_key, command)

        self._console_busy = False
        self._set_console_enabled(True)

        if reply is None:
            self._console_line(
                "!",
                "[red]No reply — timeout. The session may have expired; "
                "log in again.[/red]",
            )
            self._set_hint("console", "[red]No reply[/red]")
        else:
            self._console_line("<", escape(reply))
            self._set_hint(
                "console", f"[dim]Updated {time.strftime('%H:%M:%S')}[/dim]"
            )
