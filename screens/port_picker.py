from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, OptionList


class PortPicker(ModalScreen[str | None]):
    """Modal listing detected serial ports.

    Dismisses with the chosen port string, or None on cancel/escape.
    The caller is responsible for ordering the list (current port first).
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, ports: list[str], current: str = "", **kwargs):
        super().__init__(**kwargs)
        self.ports = ports
        self.current = current

    def compose(self) -> ComposeResult:
        with Vertical(id="port-picker"):
            yield Label("Select serial port", id="port-picker-title")
            if self.ports:
                yield OptionList(*self.ports, id="port-options")
            else:
                yield Label("[dim]No serial ports detected.[/dim]", id="port-empty")
            yield Button("Cancel", id="port-cancel", compact=True)

    def on_mount(self) -> None:
        options = self.query_one("#port-options", OptionList)
        if self.ports:
            # Highlight the current port if it is in the list.
            if self.current in self.ports:
                options.highlighted = self.ports.index(self.current)
            options.focus()

    @on(OptionList.OptionSelected)
    def on_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(str(event.option.prompt))

    @on(Button.Pressed, "#port-cancel")
    def on_cancel(self) -> None:
        self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)
