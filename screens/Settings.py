
import asyncio
import hashlib
import json
import secrets
import urllib.request

import serial.tools.list_ports
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from textual import on
from textual.app import ComposeResult
from textual.widgets import Label,Input,Button,Rule,Pretty,Select,Static
from textual.containers import VerticalScroll,Horizontal,Vertical

from screens.confirm_dialog import ConfirmDialog
from screens.port_picker import PortPicker
from storage import channel_fingerprint, KIND_CHANNEL, KIND_CONTACT, update_config

PRESETS_URL = "https://api.meshcore.nz/api/v1/config"

def _fetch_presets() -> list[dict]:
    """Community-suggested regional radio presets, fetched live from the
    MeshCore API. Returns [] on any error so the UI degrades gracefully."""
    try:
        req = urllib.request.Request(PRESETS_URL, headers={"User-Agent": "meshterm"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        entries = data["config"]["suggested_radio_settings"]["entries"]
        return [
            {
                "title": e["title"],
                "description": e.get("description", ""),
                "frequency": e["frequency"],
                "spreading_factor": e["spreading_factor"],
                "bandwidth": e["bandwidth"],
                "coding_rate": e["coding_rate"],
            }
            for e in entries
        ]
    except Exception:
        return []

def _port_options() -> list[str]:
    """Detected serial ports, excluding virtual /dev/ttyS* ports."""
    ports = []
    try:
        for info in serial.tools.list_ports.comports():
            device = info.device
            if device.startswith("/dev/ttyS"):
                continue
            ports.append(device)
    except Exception:
        pass
    return sorted(ports)

def _generate_expanded_key() -> str:
    """Generates a private key in MeshCore's expanded format (128 hex chars).
    The format is orlp/ed25519: SHA-512(seed) with clamping of the scalar
    half (h[0] &= 248, h[31] &= 127, h[31] |= 64). The firmware's
    validatePrivateKey rejects keys whose public key starts with 0x00 or
    0xFF, so a new seed is drawn in such cases.
    """
    for _ in range(10):
        seed = secrets.token_bytes(32)
        pub = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(
            Encoding.Raw, PublicFormat.Raw
        )
        if pub[0] in (0x00, 0xFF):
            continue
        h = bytearray(hashlib.sha512(seed).digest())
        h[0] &= 248
        h[31] &= 127
        h[31] |= 64
        return bytes(h).hex()
    raise RuntimeError("could not generate a valid private key")

class Settings(VerticalScroll):

    def __init__(self, client):
        super().__init__()
        self.client = client
        self._confirm_btn = None
        self._presets: list[dict] = []

    def compose(self) -> ComposeResult:

        yield Label("[b]Connection[/b]")
        yield Rule()
        yield Label("Port")
        yield Horizontal(
            Input(self.client.port, id="port", compact=True),
            Button("▼", id="port_list", compact=True),
        )
        if(self.client.connected):
            yield Button("Disconnect", id="disconnect", classes="button", compact=True)
        else:
            yield Button("Connect", id="disconnect", classes="button", compact=True)
        yield Label("")

        yield Label("[b]Identity[/b]")
        yield Rule()
        
        yield Label("Public Key")
        yield Horizontal(
            Input(self.client.node_info.get("public_key"), id="par_pubkey", classes="fullWidth", compact=True, disabled=True),
            Button("Copy", id="copy_pubkey", compact=True),
        )
        yield Label("Set Private Key")
        yield Input(placeholder="128-character hex private key", id="par_private", classes="fullWidth", compact=True)
        yield Label("")
        yield Button("Set private and reboot", id="Save_private", classes="button", compact=True, disabled=not self.client.connected)
        yield Label("")
        yield Button("generate random private and reboot", id="generate_private", classes="button", compact=True, disabled=not self.client.connected)
        yield Label("")
        yield Button("export private key to clipboard", id="export_private", classes="button", compact=True, disabled=not self.client.connected)
        yield Static("", id="private_status")
        yield Label("")

        # Radio Parameters and Device Info sit side by side.
        yield Horizontal(
            Vertical(
                Label("[b]Radio Parameters[/b]"),
                Rule(),
                Label("Radio Name"),
                Input(self.client.node_info.get("name"), id="par_name", compact=True),
                Label(""),
                Label("Presets"),
                Select([], prompt="Loading presets…", id="presets", compact=True, allow_blank=True),
                Horizontal(
                    Vertical(
                        Label("Frequency (MHz)"),
                        Input(str(self.client.node_info.get("radio_freq")), id="par_freq", compact=True),
                        Label(""),
                        Label("Spreading Factor"),
                        Input(str(self.client.node_info.get("radio_sf")), id="par_sf", compact=True),
                        Label(""),
                        Label("TX Power (dBm)"),
                        Input(str(self.client.node_info.get("tx_power")), id="par_tx", compact=True),
                        Label(""),
                        classes="parameter_column",
                    ),
                    Vertical(
                        Label("Bandwidth (kHz)"),
                        Input(str(self.client.node_info.get("radio_bw")), id="par_bw", compact=True),
                        Label(""),
                        Label("Coding Rate"),
                        Input(str(self.client.node_info.get("radio_cr")), id="par_cr", compact=True),
                        Label(""),
                        Label("Max TX Power"),
                        Input(str(self.client.node_info.get("max_tx_power")), id="par_maxTX", compact=True, disabled=True),
                        Label(""),
                        classes="parameter_column",
                    ),
                    id="radio_parameters",
                ),
                Button("Save", id="save_settings", classes="button", compact=True, disabled=not self.client.connected),
                Static("", id="save_status"),
                classes="settings_column",
            ),
            Vertical(
                Label("[b]Device Info[/b]"),
                Rule(),
                Static(self._device_info_text(), id="device_info"),
                Button("Refresh", id="refresh_device_info", classes="button", compact=True, disabled=not self.client.connected),
                classes="settings_column",
            ),
            id="settings_columns",
        )
        yield Label("")

        yield Label("[b]Data[/b]")
        yield Rule()
        yield Label("Saved history and favorites for channels and contacts.")
        yield Button("Clean up orphaned data", id="cleanup_data", classes="button", compact=True)
        yield Static("", id="cleanup_status")
        yield Label("")

    def on_mount(self) -> None:
        # Fetch community presets in the background so the UI never blocks.
        self.run_worker(self._load_presets(), exclusive=True)

    async def _load_presets(self) -> None:
        presets = await asyncio.to_thread(_fetch_presets)
        select = self.query_one("#presets", Select)
        if not presets:
            select.set_options([])
            select.prompt = "Presets unavailable"
            return
        options = [
            (f"{p['title']} — {p['description']}", i)
            for i, p in enumerate(presets)
        ]
        self._presets = presets
        select.set_options(options)
        select.prompt = "Choose a preset"

    @on(Select.Changed, "#presets")
    def apply_preset(self, event: Select.Changed) -> None:
        """Fill the radio parameter fields with the selected preset's values."""
        # Preset values are ints; blank/placeholder selections arrive as
        # Select.NULL (NoSelection) or Select.BLANK ('') and must be ignored.
        if not isinstance(event.value, int):
            return
        preset = self._presets[event.value]
        self.query_one("#par_freq", Input).value = str(preset["frequency"])
        self.query_one("#par_sf", Input).value = str(preset["spreading_factor"])
        self.query_one("#par_bw", Input).value = str(preset["bandwidth"])
        self.query_one("#par_cr", Input).value = str(preset["coding_rate"])

    def _device_info_text(self) -> str:
        """Render the device info payload (queried on connect) as text."""
        info = self.client.device_info
        if not info:
            return "[dim]No device info available. Connect the device first.[/dim]"

        fields = [
            ("model", "Model"),
            ("ver", "Version"),
            ("fw_build", "Build"),
            ("fw ver", "Firmware version"),
            ("max_contacts", "Max contacts"),
            ("max_channels", "Max channels"),
            ("ble_pin", "BLE PIN"),
            ("repeat", "Repeater mode"),
            ("path_hash_mode", "Path hash mode"),
        ]
        lines = []
        for key, label in fields:
            value = info.get(key)
            if value is None or value == "":
                continue
            if isinstance(value, bool):
                value = "yes" if value else "no"
            lines.append(f"{label}: {value}")
        return "\n".join(lines) if lines else "[dim]No device info available.[/dim]"

    @on(Button.Pressed, "#disconnect")
    async def disconnect(self, event: Button.Pressed) -> None:
        if(self.client.connected):
            await self.client.disconnect()
            if not (self.client.running):
                event.button.label = "Connect"
        else:
            await self.client.start()
            if(self.client.running):
                event.button.label = "disconnect"

    @on(Input.Submitted, "#port")
    def save_port(self, event: Input.Submitted) -> None:
        self.client.port = event.value

    @on(Button.Pressed, "#port_list")
    def open_port_list(self) -> None:
        # push_screen_wait requires a worker context
        self.run_worker(self._port_picker_flow(), exclusive=True)

    async def _port_picker_flow(self) -> None:
        """Open the port picker; selection updates client.port and config.json."""
        ports = _port_options()
        current = self.client.port
        # The current port is always listed first, even if not detected.
        if current and current not in ports:
            ports.insert(0, current)
        result = await self.app.push_screen_wait(PortPicker(ports, current))
        if result:
            self.query_one("#port", Input).value = result
            self.client.port = result
            update_config({"port": result})

    @on(Button.Pressed, "#refresh_device_info")
    async def refresh_device_info(self) -> None:
        """Re-query the device for its info payload."""
        self.query_one("#refresh_device_info", Button).disabled = True
        self.query_one("#device_info", Static).update("[dim]Querying device...[/dim]")
        ok = await self.client.query_device_info()
        self.query_one("#refresh_device_info", Button).disabled = False
        if ok:
            self.query_one("#device_info", Static).update(self._device_info_text())
        else:
            self.query_one("#device_info", Static).update("[red]Device query failed.[/red]")

    @on(Button.Pressed, "#save_settings")
    async def save_settings(self, event: Button.Pressed) -> None:
        status = self.query_one("#save_status", Static)

        if not self.client.connected or self.client.mc is None:
            status.update("[red]Not connected[/red]")
            return

        name = self.query_one("#par_name", Input).value.strip()
        name_len = len(name.encode("utf-8"))
        if not name or name_len > 31:
            status.update(f"[red]Radio name must be 1-31 bytes (got {name_len})[/red]")
            return

        try:
            freq = float(self.query_one("#par_freq", Input).value)
            bw = float(self.query_one("#par_bw", Input).value)
            sf = int(self.query_one("#par_sf", Input).value)
            cr = int(self.query_one("#par_cr", Input).value)
            tx = int(self.query_one("#par_tx", Input).value)
        except ValueError:
            status.update("[red]Radio parameters must be numbers[/red]")
            return

        if not 300 <= freq <= 1000:
            status.update("[red]Frequency must be 300-1000 MHz[/red]")
            return
        if not 5 <= bw <= 1000:
            status.update("[red]Bandwidth must be 5-1000 kHz[/red]")
            return
        if not 5 <= sf <= 12:
            status.update("[red]Spreading factor must be 5-12[/red]")
            return
        if not 5 <= cr <= 8:
            status.update("[red]Coding rate must be 5-8[/red]")
            return

        max_tx = self.client.node_info.get("max_tx_power")
        if tx < 0 or (max_tx is not None and tx > max_tx):
            limit = f"0-{max_tx}" if max_tx is not None else ">= 0"
            status.update(f"[red]TX power must be {limit} dBm[/red]")
            return

        ok = await self.client.save_radio_settings(name, freq, bw, sf, cr, tx)
        status.update("[green]Saved[/green]" if ok else "[red]Save failed[/red]")

    def _reset_confirm(self) -> None:
        if self._confirm_btn is not None:
            button, label = self._confirm_btn
            button.label = label
            self._confirm_btn = None

    @on(Button.Pressed, "#Save_private")
    async def save_private(self, event: Button.Pressed) -> None:
        await self._handle_private(event, generate=False)

    @on(Button.Pressed, "#generate_private")
    async def generate_private(self, event: Button.Pressed) -> None:
        await self._handle_private(event, generate=True)

    async def _handle_private(self, event: Button.Pressed, generate: bool) -> None:
        status = self.query_one("#private_status", Static)

        if not self.client.connected or self.client.mc is None:
            status.update("[red]Not connected[/red]")
            return

        if generate:
            key = _generate_expanded_key()
        else:
            key = self.query_one("#par_private", Input).value.strip()
            try:
                if len(bytes.fromhex(key)) != 64:
                    raise ValueError
            except ValueError:
                status.update("[red]Private key must be 128 hex characters[/red]")
                return

        # First click asks for confirmation, second click performs it
        if self._confirm_btn is None or self._confirm_btn[0] is not event.button:
            self._reset_confirm()
            self._confirm_btn = (event.button, event.button.label)
            event.button.label = "Sure?"
            status.update("[yellow]Click again to set key and reboot[/yellow]")
            self.set_timer(3.0, self._reset_confirm)
            return

        self._reset_confirm()

        ok = await self.client.set_private_key(key)
        self.query_one("#par_private", Input).value = ""
        if ok:
            status.update(f"[green]Key set - rebooting. Backup: {key}[/green]")
        else:
            status.update("[red]Failed to set key[/red]")

    @on(Button.Pressed, "#copy_pubkey")
    async def copy_public_key(self, event: Button.Pressed) -> None:
        status = self.query_one("#private_status", Static)

        pubkey = self.client.node_info.get("public_key")
        if not pubkey:
            status.update("[red]No public key available[/red]")
            return

        self.app.copy_to_clipboard(pubkey)
        status.update("[green]Public key copied to clipboard[/green]")

    @on(Button.Pressed, "#export_private")
    async def export_private(self, event: Button.Pressed) -> None:
        status = self.query_one("#private_status", Static)

        if not self.client.connected or self.client.mc is None:
            status.update("[red]Not connected[/red]")
            return

        key = await self.client.export_private_key()
        if key:
            self.app.copy_to_clipboard(key)
            status.update("[green]Private key copied to clipboard[/green]")
        else:
            status.update("[red]Export not available on device[/red]")

    @on(Button.Pressed, "#cleanup_data")
    async def cleanup_data(self) -> None:
        """Delete history/favorites for channels and contacts that no longer exist."""
        status = self.query_one("#cleanup_status", Static)
        store = self.client.store
        if store is None:
            status.update("[red]Ingen lagring konfigurerad.[/red]")
            return

        # Without a connection the channel/contact tables are empty and every
        # stored item would look orphaned - refuse in that case.
        if not self.client.connected:
            status.update("[red]Connect to the radio first.[/red]")
            return

        valid = {KIND_CHANNEL: set(), KIND_CONTACT: set()}
        for channel in self.client.channels.values():
            secret = channel.get("channel_secret")
            if secret:
                valid[KIND_CHANNEL].add(channel_fingerprint(secret))
        for contact in self.client.contacts.values():
            pubkey = contact.get("public_key") or ""
            if pubkey:
                valid[KIND_CONTACT].add(pubkey[:12].lower())

        orphans = store.find_orphans(valid)
        if not orphans:
            status.update("[green]No removed entries found.[/green]")
            return

        lines = [
            f"  • {'channel' if kind == KIND_CHANNEL else 'contact'} {key}"
            for kind, key in orphans
        ]
        result = await self.app.push_screen_wait(
            ConfirmDialog(
                "These saved entries do not match any channels/contacts:\n\n"
                + "\n".join(lines)
                + "\n\nDelete them?"
            )
        )
        if not result:
            return

        for kind, key in orphans:
            store.delete_history(kind, key)
            store.remove_favorite(kind, key)
        status.update(f"[green]Cleaned up {len(orphans)} entries.[/green]")
