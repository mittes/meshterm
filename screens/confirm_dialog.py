from textual import on
from textual.app import ComposeResult
from textual.screen import ModalScreen
from textual.containers import Vertical, Horizontal
from textual.widgets import Button, Static, Checkbox


class ConfirmDialog(ModalScreen):
    """Small modal asking the user to confirm a destructive action.

    Without ``checkbox_label`` it resolves to True/False (or None on escape).
    With ``checkbox_label`` it resolves to a ``(confirmed, checked)`` tuple,
    where ``checked`` is the state of the optional checkbox.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(
        self,
        message: str,
        confirm_label: str = "Bekräfta",
        checkbox_label: str | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.message = message
        self.confirm_label = confirm_label
        self.checkbox_label = checkbox_label

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-dialog"):
            yield Static(self.message, id="confirm-message")
            if self.checkbox_label is not None:
                yield Checkbox(self.checkbox_label, id="confirm-checkbox")
            with Horizontal(id="confirm-buttons"):
                yield Button(self.confirm_label, id="confirm", variant="error", compact=True)
                yield Button("Avbryt", id="cancel", compact=True)

    @on(Button.Pressed, "#confirm")
    def on_confirm(self) -> None:
        if self.checkbox_label is not None:
            checked = self.query_one("#confirm-checkbox", Checkbox).value
            self.dismiss((True, checked))
        else:
            self.dismiss(True)

    @on(Button.Pressed, "#cancel")
    def on_cancel(self) -> None:
        self._dismiss_cancel()

    def action_cancel(self) -> None:
        self._dismiss_cancel()

    def _dismiss_cancel(self) -> None:
        if self.checkbox_label is not None:
            self.dismiss((False, False))
        else:
            self.dismiss(False)
