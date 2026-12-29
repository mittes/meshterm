from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, OptionList, Static

from ble_scan import scan_meshcore_devices
from meshcore_client.errors import log_exception


class BlePicker(ModalScreen[dict | None]):
    """Modal that scans for nearby MeshCore BLE devices.

    Scans on mount and dismisses with the chosen device dict
    ({"name": ..., "address": ...}), or None on cancel/escape.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, current: str = "", scan_timeout: float = 8.0, **kwargs):
        super().__init__(**kwargs)
        self.current = current
        self.scan_timeout = scan_timeout
        self.devices: list[dict] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="ble-picker"):
            yield Label("Select Bluetooth device", id="ble-picker-title")
            yield Static("[dim]Scanning...[/dim]", id="ble-status")
            yield OptionList(id="ble-options")
            yield Button("Cancel", id="ble-cancel", compact=True)

    def on_mount(self) -> None:
        self.run_worker(self._scan(), exclusive=True)

    async def _scan(self) -> None:
        try:
            self.devices = await scan_meshcore_devices(self.scan_timeout)
        except Exception as e:
            log_exception("ble_picker.BlePicker._scan", e)
            self.query_one("#ble-status", Static).update(
                f"[red]Scan failed: {e}[/red]"
            )
            return
        self._show_devices()

    def _show_devices(self) -> None:
        options = self.query_one("#ble-options", OptionList)
        self.query_one("#ble-status", Static).update("")
        if not self.devices:
            self.query_one("#ble-status", Static).update(
                "[dim]No MeshCore devices found.[/dim]"
            )
            return
        options.clear_options()
        options.add_options(f"{d['name']} ({d['address']})" for d in self.devices)
        if self.current:
            for i, d in enumerate(self.devices):
                if d["address"] == self.current:
                    options.highlighted = i
                    break
        options.focus()

    @on(OptionList.OptionSelected)
    def on_selected(self, event: OptionList.OptionSelected) -> None:
        i = event.option_index
        if 0 <= i < len(self.devices):
            self.dismiss(self.devices[i])

    @on(Button.Pressed, "#ble-cancel")
    def on_cancel(self) -> None:
        self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)
