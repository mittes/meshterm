from textual import events, on
from textual.app import ComposeResult
from textual.containers import CenterMiddle, Container, HorizontalGroup, Vertical
from textual.css.query import NoMatches
from textual.widgets import Button, Checkbox, Input, Label, Rule, Static

from meshcore_client import format_contact_path
from screens.path_dialog import PathDialog

from .constants import PERM_ROLES
from .dashboard import RepeaterDashboard
from .paths import hop_label, path_hops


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
        contact = self.client.get_contact_by_key_prefix(self.public_key)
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

    @on(Input.Submitted, "#password")
    async def on_password_submitted(self, event: Input.Submitted) -> None:
        """Enter in the password field submits the login attempt."""
        if self._busy:
            return
        await self._login(event.value)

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
                title=f'Path to "{self.repeater.repeater_name}"',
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

        ok = await self.repeater.client.set_contact_path(self.repeater.public_key, value)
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
        contacts = self.repeater.client.contacts
        return ", ".join(hop_label(contacts, h) for h in path_hops(contact))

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
