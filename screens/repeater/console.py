import time

from rich.markup import escape
from textual.binding import Binding
from textual.containers import Horizontal
from textual.css.query import NoMatches
from textual.widgets import Button, Collapsible, Input, RichLog, Static

from .constants import QUICK_COMMANDS, QUICK_ROWS_PER_ROW
from .formatting import _clean_cli_reply
from .widgets import SectionCollapsible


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
        self.value = self._history[self._hist_pos] if self._hist_pos < len(self._history) else ""


class ConsoleMixin:
    """Console transcript + remote CLI commands for the dashboard."""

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
                    for i, (label, _command) in enumerate(QUICK_COMMANDS[row_start : row_start + QUICK_ROWS_PER_ROW]):
                        yield Button(
                            label,
                            compact=True,
                            id=f"rep_quick_{row_start + i}",
                            classes="rep_quick",
                        )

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
                yield ConsoleInput(placeholder="Command...", id="rep_console_input", compact=True)
                yield Button("Send", compact=True, id="rep_console_send")

    async def _quick_command_pressed(self, index):
        """Handles a quick command button press. Commands may contain
        "{epoch}", which is replaced with the current epoch seconds
        (used by the "time" command)."""
        if not (0 <= index < len(QUICK_COMMANDS)):
            return
        _label, command = QUICK_COMMANDS[index]
        await self._send_cli_command(command.replace("{epoch}", str(int(time.time()))))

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
        for widget in self.query("#rep_console_input, #rep_console_send, #rep_sec_quick Button"):
            widget.disabled = not enabled

    async def _console_send(self):
        try:
            inp = self.query_one("#rep_console_input", ConsoleInput)
        except NoMatches:
            return

        command = inp.value.strip()
        if not command:
            return

        # Sending disables the input (see _send_cli_command), which makes
        # Textual blur it. Remember the focus so it can be restored after
        # the reply arrives — typing more commands should feel seamless.
        had_focus = inp.has_focus

        # Clear the input before sending — the command goes into the
        # history either way.
        inp.push_history(command)
        inp.value = ""
        await self._send_cli_command(command)

        if had_focus:
            inp.focus()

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
                "[red]No reply — timeout. The session may have expired; log in again.[/red]",
            )
            self._set_hint("console", "[red]No reply[/red]")
        else:
            # Strip the remote CLI's echoed prompt ("> ") so the
            # transcript shows just the reply text, like the radio table.
            for line in _clean_cli_reply(reply).splitlines():
                self._console_line("<", escape(line))
            self._set_hint("console", f"[dim]Updated {time.strftime('%H:%M:%S')}[/dim]")
