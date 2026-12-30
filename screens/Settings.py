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
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.widgets import Button, Checkbox, DataTable, Input, Label, Rule, Select, Static

from core.storage import KIND_CHANNEL, KIND_CONTACT, channel_fingerprint, update_config
from meshcore_client.errors import log_exception
from screens.ble_picker import BlePicker
from screens.confirm_dialog import ConfirmDialog
from screens.port_picker import PortPicker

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
    except Exception as exc:
        log_exception("Settings._fetch_presets", exc)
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
    except Exception as exc:
        log_exception("Settings._port_options", exc)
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
        pub = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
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
        yield Label("Transport")
        yield Select(
            [("Serial", "serial"), ("WiFi (TCP)", "tcp"), ("Bluetooth", "ble")],
            value=getattr(self.client, "transport", "serial"),
            id="transport",
            compact=True,
        )
        yield Horizontal(
            Input(self.client.port, placeholder="Serial port", id="port", compact=True),
            Button("▼", id="port_list", compact=True),
            id="serial_fields",
        )
        yield Horizontal(
            Input(getattr(self.client, "host", "") or "", placeholder="Host", id="tcp_host", compact=True),
            Input(str(getattr(self.client, "tcp_port", 4000)), placeholder="Port", id="tcp_port", compact=True),
            id="tcp_fields",
        )
        yield Horizontal(
            Input(
                getattr(self.client, "bt_address", "") or "", placeholder="MAC address", id="bt_address", compact=True
            ),
            Button("Scan…", id="ble_scan", compact=True),
            Input(getattr(self.client, "bt_pin", "") or "", placeholder="PIN (optional)", id="bt_pin", compact=True),
            id="ble_fields",
        )
        if self.client.connected:
            yield Button("Disconnect", id="disconnect", classes="button", compact=True)
        else:
            yield Button("Connect", id="disconnect", classes="button", compact=True)
        yield Label("")

        yield Label("[b]Identity[/b]")
        yield Rule()

        yield Label("Public Key")
        yield Horizontal(
            Input(
                self.client.node_info.get("public_key"),
                id="par_pubkey",
                classes="fullWidth",
                compact=True,
                disabled=True,
            ),
            Button("Copy", id="copy_pubkey", compact=True),
        )
        yield Label("Set Private Key")
        yield Input(placeholder="128-character hex private key", id="par_private", classes="fullWidth", compact=True)
        yield Label("")
        yield Button(
            "Set private and reboot",
            id="Save_private",
            classes="button",
            compact=True,
            disabled=not self.client.connected,
        )
        yield Button(
            "generate random private and reboot",
            id="generate_private",
            classes="button",
            compact=True,
            disabled=not self.client.connected,
        )
        yield Button(
            "export private key to clipboard",
            id="export_private",
            classes="button",
            compact=True,
            disabled=not self.client.connected,
        )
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
                        Input(
                            str(self.client.node_info.get("max_tx_power")), id="par_maxTX", compact=True, disabled=True
                        ),
                        Label(""),
                        classes="parameter_column",
                    ),
                    id="radio_parameters",
                ),
                Label("[b]Position[/b]"),
                Select(
                    [("GPS", "gps"), ("Manual", "manual")],
                    value="manual",
                    id="pos_source",
                    compact=True,
                ),
                Horizontal(
                    Input(placeholder="Latitude", id="pos_lat", compact=True),
                    Input(placeholder="Longitude", id="pos_lon", compact=True),
                    id="pos_container",
                ),
                Checkbox(
                    "Share position in adverts",
                    id="pos_share",
                    value=bool(self.client.node_info.get("adv_loc_policy")),
                    compact=True,
                ),
                Label(""),
                Label("Path hash size"),
                Select(
                    [("1 byte (legacy)", 0), ("2 bytes", 1), ("3 bytes", 2)],
                    prompt="Unchanged",
                    id="path_hash",
                    compact=True,
                    allow_blank=True,
                ),
                Label("Region scope"),
                Input(placeholder="e.g. EU (empty = keep current)", id="region_scope", compact=True),
                Label(""),
                Button("Save", id="save_settings", classes="button", compact=True, disabled=not self.client.connected),
                classes="settings_column",
                id="parameters",
            ),
            Vertical(
                Label("[b]Device Info[/b]"),
                Rule(),
                DataTable(id="device_info_table", cursor_type="none"),
                Label(""),
                Button(
                    "Refresh",
                    id="refresh_device_info",
                    classes="button",
                    compact=True,
                    disabled=not self.client.connected,
                ),
                classes="settings_column",
                id="device_info",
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
        self._update_device_info_table()
        self._apply_transport_visibility()
        # Settings can be opened before the radio has connected, so react to
        # status notifications instead of gating on client.connected at mount.
        self.client.add_status_listener(self._on_status)
        if self.client.connected and self.client.mc is not None:
            self._on_status("connected", "")

    def on_unmount(self) -> None:
        self.client.remove_status_listener(self._on_status)

    def _on_status(self, status, message) -> None:
        """Refresh radio-backed fields on connect or reconnect."""
        if status == "connected" and self.is_attached:
            self.run_worker(self._apply_radio_settings(), group="radio_settings", exclusive=True)

    async def _apply_radio_settings(self) -> None:
        """Fill path hash, region scope and position with the values the radio
        currently reports. Fields the radio cannot report are left untouched
        ('empty = keep current' semantics)."""
        try:
            vals = await self.client.get_current_settings()
        except Exception as exc:
            log_exception("Settings.Settings._apply_radio_settings", exc)
            return
        if not vals or not self.is_attached:
            return

        try:
            if "path_hash" in vals:
                try:
                    self.query_one("#path_hash", Select).value = int(vals["path_hash"])
                except Exception as exc:
                    log_exception("Settings.Settings._apply_radio_settings", exc)
                    pass

            if vals.get("flood_scope"):
                self.query_one("#region_scope", Input).value = vals["flood_scope"]

            if "advert_loc_share" in vals:
                self.query_one("#pos_share", Checkbox).value = vals["advert_loc_share"]

            if "lat" in vals and "lon" in vals:
                self.query_one("#pos_lat", Input).value = f"{vals['lat']:.6f}".rstrip("0").rstrip(".")
                self.query_one("#pos_lon", Input).value = f"{vals['lon']:.6f}".rstrip("0").rstrip(".")
        except NoMatches:
            pass  # Tab was closed while the CLI queries were running

    async def _load_presets(self) -> None:
        presets = await asyncio.to_thread(_fetch_presets)
        select = self.query_one("#presets", Select)
        if not presets:
            select.set_options([])
            select.prompt = "Presets unavailable"
            return
        options = [(f"{p['title']} — {p['description']}", i) for i, p in enumerate(presets)]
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

    def _update_device_info_table(self, message: str | None = None) -> None:
        """(Re)populate the device info table from the client's payload.

        Pass *message* to show a single status line (e.g. while querying)
        instead of the payload.
        """
        table = self.query_one("#device_info_table", DataTable)
        table.clear(columns=True)
        table.add_columns("Field", "Value")

        if message is not None:
            table.add_row(message, "")
            return

        info = self.client.device_info
        if not info:
            table.add_row("[dim]No device info available. Connect the device first.[/dim]", "")
            return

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
        rows = []
        for key, label in fields:
            value = info.get(key)
            if value is None or value == "":
                continue
            if isinstance(value, bool):
                value = "yes" if value else "no"
            rows.append((label, str(value)))

        if rows:
            for label, value in rows:
                table.add_row(label, value)
        else:
            table.add_row("[dim]No device info available.[/dim]", "")

    @on(Button.Pressed, "#disconnect")
    async def disconnect(self, event: Button.Pressed) -> None:
        if self.client.connected:
            await self.client.disconnect()
            if not (self.client.running):
                event.button.label = "Connect"
        else:
            await self.client.start()
            if self.client.running:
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
        # Serial port probing can block for seconds; keep the event loop free.
        ports = await asyncio.to_thread(_port_options)
        current = self.client.port
        # The current port is always listed first, even if not detected.
        if current and current not in ports:
            ports.insert(0, current)
        result = await self.app.push_screen_wait(PortPicker(ports, current))
        if result:
            self.query_one("#port", Input).value = result
            self.client.port = result
            update_config({"port": result})

    # --- Connection transport (serial / TCP / BLE) ---

    def _apply_transport_visibility(self) -> None:
        """Show only the fields belonging to the selected transport."""
        transport = getattr(self.client, "transport", "serial")
        for wid, name in (
            ("#serial_fields", "serial"),
            ("#tcp_fields", "tcp"),
            ("#ble_fields", "ble"),
        ):
            try:
                self.query_one(wid).display = transport == name
            except NoMatches:
                pass

    @on(Select.Changed, "#transport")
    def transport_changed(self, event: Select.Changed) -> None:
        value = event.value
        if value not in ("serial", "tcp", "ble"):
            return
        if value == getattr(self.client, "transport", "serial"):
            # Select fires Changed once on mount with the initial value;
            # nothing actually changed, so don't nag the user.
            return
        self.client.transport = value
        update_config({"transport": value})
        self._apply_transport_visibility()
        self.notify("Restart the app to apply the connection change.")

    @on(Input.Submitted, "#tcp_host")
    def save_tcp_host(self, event: Input.Submitted) -> None:
        self.client.host = event.value.strip()
        update_config({"host": self.client.host})

    @on(Input.Submitted, "#tcp_port")
    def save_tcp_port(self, event: Input.Submitted) -> None:
        try:
            port = int(event.value)
        except ValueError:
            self.notify("[red]TCP port must be a number[/red]")
            return
        self.client.tcp_port = port
        update_config({"tcp_port": port})

    @on(Input.Submitted, "#bt_pin")
    def save_bt_pin(self, event: Input.Submitted) -> None:
        pin = event.value.strip() or None
        self.client.bt_pin = pin
        update_config({"bt_pin": pin})

    @on(Button.Pressed, "#ble_scan")
    def open_ble_scan(self) -> None:
        # push_screen_wait requires a worker context
        self.run_worker(self._ble_scan_flow(), exclusive=True)

    async def _ble_scan_flow(self) -> None:
        """Scan for MeshCore BLE devices; selection updates config.json."""
        result = await self.app.push_screen_wait(BlePicker(self.client.bt_address or ""))
        if result:
            self.query_one("#bt_address", Input).value = result["address"]
            self.client.bt_address = result["address"]
            update_config({"bt_address": result["address"]})
            self.notify("Restart the app to apply the connection change.")

    @on(Button.Pressed, "#refresh_device_info")
    async def refresh_device_info(self) -> None:
        """Re-query the device for its info payload."""
        self.query_one("#refresh_device_info", Button).disabled = True
        self._update_device_info_table("[dim]Querying device...[/dim]")
        ok = await self.client.query_device_info()
        self.query_one("#refresh_device_info", Button).disabled = False
        if ok:
            self._update_device_info_table()
        else:
            self._update_device_info_table("[red]Device query failed.[/red]")

    @on(Button.Pressed, "#save_settings")
    async def save_settings(self, event: Button.Pressed) -> None:

        if not self.client.connected or self.client.mc is None:
            self.notify("[red]Not connected[/red]")
            return

        name = self.query_one("#par_name", Input).value.strip()
        name_len = len(name.encode("utf-8"))
        if not name or name_len > 31:
            self.notify(f"[red]Radio name must be 1-31 bytes (got {name_len})[/red]")
            return

        try:
            freq = float(self.query_one("#par_freq", Input).value)
            bw = float(self.query_one("#par_bw", Input).value)
            sf = int(self.query_one("#par_sf", Input).value)
            cr = int(self.query_one("#par_cr", Input).value)
            tx = int(self.query_one("#par_tx", Input).value)
        except ValueError:
            self.notify("[red]Radio parameters must be numbers[/red]")
            return

        if not 300 <= freq <= 1000:
            self.notify("[red]Frequency must be 300-1000 MHz[/red]")
            return
        if not 5 <= bw <= 1000:
            self.notify("[red]Bandwidth must be 5-1000 kHz[/red]")
            return
        if not 5 <= sf <= 12:
            self.notify("[red]Spreading factor must be 5-12[/red]")
            return
        if not 5 <= cr <= 8:
            self.notify("[red]Coding rate must be 5-8[/red]")
            return

        max_tx = self.client.node_info.get("max_tx_power")
        if tx < 0 or (max_tx is not None and tx > max_tx):
            limit = f"0-{max_tx}" if max_tx is not None else ">= 0"
            self.notify(f"[red]TX power must be {limit} dBm[/red]")
            return

        # --- Extra settings (all optional; applied after the radio params) ---
        pos_source = self.query_one("#pos_source", Select).value
        lat_raw = self.query_one("#pos_lat", Input).value.strip()
        lon_raw = self.query_one("#pos_lon", Input).value.strip()
        share = self.query_one("#pos_share", Checkbox).value
        path_hash = self.query_one("#path_hash", Select).value
        scope = self.query_one("#region_scope", Input).value.strip()

        lat = lon = None
        # Position is a pair: only validate/apply when both fields are
        # filled. An empty latitude means "keep current" even if a stale
        # longitude is still in the box.
        if pos_source == "manual" and lat_raw and lon_raw:
            try:
                lat = float(lat_raw)
                lon = float(lon_raw)
            except ValueError:
                self.notify("[red]Latitude/longitude must be numbers[/red]")
                return
            if not -90 <= lat <= 90 or not -180 <= lon <= 180:
                self.notify("[red]Latitude must be -90..90, longitude -180..180[/red]")
                return

        if scope and len(scope.encode("utf-8")) >= 31:
            self.notify("[red]Region scope must be under 31 bytes[/red]")
            return

        ok = await self.client.save_radio_settings(name, freq, bw, sf, cr, tx)
        if not ok:
            self.notify("[red]Save failed[/red]")
            return

        failures = []
        if pos_source == "gps":
            if not await self.client.sync_position_from_gps():
                failures.append("GPS position")
        elif lat is not None:
            if not await self.client.set_position(lat, lon):
                failures.append("position")
        if not await self.client.set_advert_location(share):
            failures.append("advert location sharing")
        # Select.BLANK is False, which isinstance(..., int) would accept.
        if isinstance(path_hash, int) and not isinstance(path_hash, bool):
            if not await self.client.set_path_hash_mode(path_hash):
                failures.append("path hash size")
        if scope:
            if not await self.client.set_default_flood_scope(scope):
                failures.append("region scope")

        if failures:
            self.notify(f"[red]Radio saved, but failed: {', '.join(failures)}[/red]")
        else:
            self.notify("[green]Saved[/green]")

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

        if not self.client.connected or self.client.mc is None:
            self.notify("[red]Not connected[/red]")
            return

        if generate:
            key = _generate_expanded_key()
        else:
            key = self.query_one("#par_private", Input).value.strip()
            try:
                if len(bytes.fromhex(key)) != 64:
                    raise ValueError
            except ValueError:
                self.notify("[red]Private key must be 128 hex characters[/red]")
                return

        # First click asks for confirmation, second click performs it
        if self._confirm_btn is None or self._confirm_btn[0] is not event.button:
            self._reset_confirm()
            self._confirm_btn = (event.button, event.button.label)
            event.button.label = "Sure?"
            self.notify("[yellow]Click again to set key and reboot[/yellow]")
            self.set_timer(3.0, self._reset_confirm)
            return

        self._reset_confirm()

        ok = await self.client.set_private_key(key)
        self.query_one("#par_private", Input).value = ""
        if ok:
            # Never echo the private key into a toast (visible in screenshots
            # and over textual-serve); offer it via the clipboard instead.
            self.app.copy_to_clipboard(key)
            self.notify("[green]Key set - rebooting. Private key copied to clipboard for backup[/green]")
        else:
            self.notify("[red]Failed to set key[/red]")

    @on(Button.Pressed, "#copy_pubkey")
    async def copy_public_key(self, event: Button.Pressed) -> None:

        pubkey = self.client.node_info.get("public_key")
        if not pubkey:
            self.notify("[red]No public key available[/red]")
            return

        self.app.copy_to_clipboard(pubkey)
        self.notify("[green]Public key copied to clipboard[/green]")

    @on(Button.Pressed, "#export_private")
    async def export_private(self, event: Button.Pressed) -> None:

        if not self.client.connected or self.client.mc is None:
            self.notify("[red]Not connected[/red]")
            return

        key = await self.client.export_private_key()
        if key:
            self.app.copy_to_clipboard(key)
            self.notify("[green]Private key copied to clipboard[/green]")
        else:
            self.notify("[red]Export not available on device[/red]")

    @on(Button.Pressed, "#cleanup_data")
    async def cleanup_data(self) -> None:
        """Delete history/favorites for channels and contacts that no longer exist."""
        store = self.client.store
        if store is None:
            self.notify("[red]Ingen lagring konfigurerad.[/red]")
            return

        # Without a connection the channel/contact tables are empty and every
        # stored item would look orphaned - refuse in that case.
        if not self.client.connected:
            self.notify("[red]Connect to the radio first.[/red]")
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
            self.notify("[green]No removed entries found.[/green]")
            return

        lines = [f"  • {'channel' if kind == KIND_CHANNEL else 'contact'} {key}" for kind, key in orphans]
        result = await self.app.push_screen_wait(
            ConfirmDialog(
                "These saved entries do not match any channels/contacts:\n\n" + "\n".join(lines) + "\n\nDelete them?"
            )
        )
        if not result:
            return

        for kind, key in orphans:
            store.delete_history(kind, key)
            store.remove_favorite(kind, key)
        self.notify(f"[green]Cleaned up {len(orphans)} entries.[/green]")
