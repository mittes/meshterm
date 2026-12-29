from textual import on
from textual.app import ComposeResult
from textual.screen import ModalScreen
from textual.containers import Vertical, Horizontal
from textual.widgets import Button, Input, Label


class PathDialog(ModalScreen):
    """Modal for editing a contact's routing path by hand.

    Resolves to one of:
      ``("save", text)``   — Save pressed; ``text`` is the raw input
      ``("flood", None)``  — clear the saved path (flood again)
      ``("direct", None)`` — set the path to direct (0 hops)
      ``None``             — dismissed via Cancel or escape
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, title: str = "Edit path", value: str = "", **kwargs):
        super().__init__(**kwargs)
        self.title_text = title
        self.value = value

    def compose(self) -> ComposeResult:
        with Vertical(id="path-dialog"):
            yield Label(self.title_text, id="path-dialog-title")
            yield Input(
                value=self.value,
                placeholder="Hop name, hop name, ...",
                id="path-input",
            )
            with Horizontal(id="path-dialog-buttons"):
                yield Button("Save path", id="path-save", variant="primary", compact=True)
                yield Button("Reset to flood", id="path-flood", compact=True)
                yield Button("Reset to direct", id="path-direct", compact=True)
                yield Button("Cancel", id="path-cancel", compact=True)

    @on(Input.Submitted, "#path-input")
    def on_submitted(self) -> None:
        self._save()

    @on(Button.Pressed, "#path-save")
    def on_save(self) -> None:
        self._save()

    def _save(self) -> None:
        self.dismiss(("save", self.query_one("#path-input", Input).value.strip()))

    @on(Button.Pressed, "#path-flood")
    def on_flood(self) -> None:
        self.dismiss(("flood", None))

    @on(Button.Pressed, "#path-direct")
    def on_direct(self) -> None:
        self.dismiss(("direct", None))

    @on(Button.Pressed, "#path-cancel")
    def on_cancel(self) -> None:
        self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)
