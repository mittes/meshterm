from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical, Horizontal
from textual.widgets import Static, Input, Button, Label, RadioButton, RadioSet

from meshcore_client import MeshCoreClient


class AddContact(Vertical):
    """Form for manually adding a channel or a contact."""

    def __init__(self, client: MeshCoreClient):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        with Vertical(id="add-form"):
            yield Label("Add Channel/Contact", id="add-title")

            yield RadioSet(
                RadioButton("Channel", id="type-channel", value=True),
                RadioButton("Contact", id="type-contact"),
                id="add-type",
            )

            yield Label("Name", id="add-name-label")
            yield Input(placeholder="Name", id="add-name", classes="input")

            yield Label("Public key (hex, 64 chars)", id="add-pubkey-label")
            yield Input(placeholder="Public key", id="add-pubkey", classes="input")

            with Horizontal(id="add-loc-row"):
                with Vertical(classes="add-loc-col"):
                    yield Label("Latitude (optional)", id="add-lat-label")
                    yield Input(placeholder="e.g. 59.3293", id="add-lat", classes="input")
                with Vertical(classes="add-loc-col"):
                    yield Label("Longitude (optional)", id="add-lon-label")
                    yield Input(placeholder="e.g. 18.0686", id="add-lon", classes="input")

            with Horizontal(id="add-buttons"):
                yield Button("Add", id="add-submit", variant="primary", disabled=not self.client.connected)
                yield Button("Cancel", id="add-cancel")

            yield Static("", id="add-status")

    def _is_channel(self) -> bool:
        return self.query_one("#type-channel", RadioButton).value

    def on_mount(self) -> None:
        self._type_changed()

    def _set_visible(self, widget_id: str, visible: bool) -> None:
        widget = self.query_one(widget_id)
        widget.display = visible

    @on(RadioSet.Changed, "#add-type")
    def _type_changed(self) -> None:
        is_channel = self._is_channel()
        # Channels only need a name; contacts need a public key.
        self._set_visible("#add-pubkey", not is_channel)
        self._set_visible("#add-pubkey-label", not is_channel)
        self._set_visible("#add-loc-row", not is_channel)
        self._set_visible("#add-lat-label", not is_channel)
        self._set_visible("#add-lon-label", not is_channel)

    @on(Button.Pressed, "#add-cancel")
    async def _cancel(self) -> None:
        await self.app.action_close_tab(self.parent.id)

    @on(Button.Pressed, "#add-submit")
    async def _submit(self) -> None:
        status = self.query_one("#add-status", Static)
        name = self.query_one("#add-name", Input).value.strip()
        if not name:
            status.update("[red]Name is required.[/red]")
            return

        if self._is_channel():
            await self._add_channel(name, status)
        else:
            await self._add_contact(name, status)

    async def _add_channel(self, name: str, status: Static) -> None:
        # Use the first free channel slot (0-7), else append at the end.
        used = set(self.client.channels.keys())
        idx = next((i for i in range(8) if i not in used), None)
        if idx is None:
            status.update("[red]All 8 channel slots are in use.[/red]")
            return
        ok = await self.client.add_channel(idx, name)
        if ok:
            status.update(f"[green]Channel '{name}' added (slot {idx}).[/green]")
        else:
            status.update("[red]Failed to add channel.[/red]")

    async def _add_contact(self, name: str, status: Static) -> None:
        pubkey = self.query_one("#add-pubkey", Input).value.strip()
        if len(pubkey) != 64:
            status.update("[red]Public key must be 64 hex characters.[/red]")
            return
        try:
            int(pubkey, 16)
        except ValueError:
            status.update("[red]Public key is not valid hex.[/red]")
            return

        lat = lon = None
        try:
            lat_str = self.query_one("#add-lat", Input).value.strip()
            lon_str = self.query_one("#add-lon", Input).value.strip()
            if lat_str:
                lat = float(lat_str)
            if lon_str:
                lon = float(lon_str)
        except ValueError:
            status.update("[red]Latitude/longitude must be numbers.[/red]")
            return

        ok = await self.client.add_contact(pubkey, name, lat=lat, lon=lon)
        if ok:
            status.update(f"[green]Contact '{name}' added.[/green]")
        else:
            status.update("[red]Failed to add contact.[/red]")
