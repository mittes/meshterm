import hashlib
import os

from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Button, Input, Label, Rule, Select, Static, TabbedContent, TabPane

from meshcore_client import MeshCoreClient

contact_types = [
    ("Client", "client"),
    ("Repeater", "repeater"),
    ("Room server", "room"),
]

# MeshCore contact type numbers (NONE, CLI, REP, ROOM, SENS)
contact_type_codes = {
    "client": 1,
    "repeater": 2,
    "room": 3,
}


class AddContact(Vertical):
    """Form for manually adding a channel or a contact."""

    def __init__(self, client: MeshCoreClient):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        with Vertical(id="add_contact_form"):
            with TabbedContent():
                with TabPane("Add hashtag channel", id="add_hashtag_channel"):
                    yield Label("Name")
                    yield Input(placeholder="channel name", id="hashtag_name", classes="input", compact=True)
                    yield Rule()
                    yield Button(
                        "Add", id="hashtag_submit", variant="primary", compact=True, disabled=not self.client.connected
                    )
                    yield Button("Cancel", classes="cancel", compact=True)

                with TabPane("Add private channel", id="add_private_channel"):
                    yield Label("Name")
                    yield Input(placeholder="channel name", id="private_name", classes="input", compact=True)
                    yield Label("Channel key")
                    yield Input(
                        placeholder="32-character hex public key",
                        id="private_secret_key",
                        classes="input",
                        compact=True,
                    )
                    yield Button("Generate secret", id="private_generate", variant="primary", compact=True)
                    yield Rule()
                    yield Button(
                        "Add", id="private_submit", variant="primary", compact=True, disabled=not self.client.connected
                    )
                    yield Button("Cancel", classes="cancel", compact=True)

                with TabPane("Add contact", id="pane_add_contact"):
                    yield Label("Name")
                    yield Input(placeholder="Contact name", id="contact_name", classes="input", compact=True)
                    yield Label("Public key")
                    yield Input(
                        placeholder="64-character hex public key", id="contact_pubkey", classes="input", compact=True
                    )
                    yield Label("Type")
                    yield Select(contact_types, id="contact_type", classes="input", value="client", compact=True)
                    yield Rule()
                    yield Button(
                        "Add", id="contact_submit", variant="primary", compact=True, disabled=not self.client.connected
                    )
                    yield Button("Cancel", classes="cancel", compact=True)

            yield Static("", id="add-status")

    @on(Button.Pressed, ".cancel")
    async def _cancel(self) -> None:
        await self.app.action_close_tab(self.parent.id)

    @on(Button.Pressed, "#private_generate")
    async def _generate(self) -> None:
        self.query_one("#private_secret_key", Input).value = os.urandom(16).hex()

    @on(Button.Pressed, "#contact_submit")
    async def contact_submit(self) -> None:
        status = self.query_one("#add-status", Static)
        name = self.query_one("#contact_name", Input).value.strip()
        pubkey = self.query_one("#contact_pubkey", Input).value.strip()

        # todo check if contact already exist

        if not name:
            status.update("[red]Name is required.[/red]")
            return
        if not pubkey:
            status.update("[red]Public key is required.[/red]")
            return

        await self._add_contact(name, status)

    @on(Button.Pressed, "#hashtag_submit")
    async def hashtag_submit(self) -> None:
        status = self.query_one("#add-status", Static)
        name = self.query_one("#hashtag_name", Input).value.strip()

        # todo check if channel already exist

        if not name:
            status.update("[red]Name is required.[/red]")
            return

        if not name.startswith("#"):
            name = f"#{name}"

        secret = self.get_hashtag_secret(name)

        await self._add_channel(name, secret, status)

    @on(Button.Pressed, "#private_submit")
    async def private_submit(self) -> None:
        status = self.query_one("#add-status", Static)
        name = self.query_one("#private_name", Input).value.strip()
        secret_hex = self.query_one("#private_secret_key", Input).value.strip()

        # todo check if channel already exist

        if not name:
            status.update("[red]Name is required.[/red]")
            return
        if not secret_hex:
            status.update("[red]Secret key is required.[/red]")
            return
        try:
            secret = bytes.fromhex(secret_hex)
        except ValueError:
            status.update("[red]Secret key is not valid hex.[/red]")
            return
        if len(secret) != 16:
            status.update("[red]Secret key must be 32 hex long[/red]")
            return

        await self._add_channel(name, secret, status)

    def get_hashtag_secret(self, channel_name: str) -> bytes:
        if not channel_name.startswith("#"):
            channel_name = f"#{channel_name}"
        return hashlib.sha256(channel_name.encode("utf-8")).digest()[:16]

    async def _add_channel(self, name: str, secret: bytes, status: Static) -> None:
        # Use the first free channel slot (0..max_channels-1), else append at the end.
        max_channels = self.client.max_channels
        used = set(self.client.channels.keys())
        idx = next((i for i in range(max_channels) if i not in used), None)
        if idx is None:
            status.update(f"[red]All {max_channels} channel slots are in use.[/red]")
            return
        ok = await self.client.add_channel(idx, name, secret)
        if ok:
            status.update(f"[green]Channel '{name}' added (slot {idx}).[/green]")
        else:
            status.update("[red]Failed to add channel.[/red]")

    async def _add_contact(self, name: str, status: Static) -> None:
        pubkey = self.query_one("#contact_pubkey", Input).value.strip()
        if len(pubkey) != 64:
            status.update("[red]Public key must be 64 hex characters.[/red]")
            return
        try:
            int(pubkey, 16)
        except ValueError:
            status.update("[red]Public key is not valid hex.[/red]")
            return

        type_value = self.query_one("#contact_type", Select).value
        contact_type = contact_type_codes.get(type_value, 1)

        ok = await self.client.add_contact(pubkey, name, contact_type)
        if ok:
            status.update(f"[green]Contact '{name}' added.[/green]")
        else:
            status.update("[red]Failed to add contact.[/red]")
