"""Radio-section rendering and CLI fetch for the repeater dashboard.

Kept separate from the other pure renderers because it is the only
section that talks to the radio itself (a CLI fetch) instead of just
formatting data already collected elsewhere.
"""

from rich.text import Text
from textual.widgets import DataTable

from widgets.full_width_table import FullWidthDataTable

from .constants import RADIO_CLI_COMMANDS
from .formatting import _clean_cli_reply


class RadioMixin:
    """Fetch and render the radio section for RepeaterDashboard."""

    def _radio_table(self):
        """Returns the cleared #rep_radio table with its columns set up."""
        table = self.query_one("#rep_radio", FullWidthDataTable)
        table.clear(columns=True)
        table.add_column("Setting")
        table.add_column("Value", key="value")
        table.add_column(Text("", justify="center"), key="fetch", width=1)
        return table

    def init_radio_table(self):
        """Pre-fills the table with placeholder rows (no radio traffic), so
        the section is visible on page load; each row's ⟳-cell fetches its
        value on demand (see on_radio_fetch_pressed)."""
        table = self._radio_table()
        for label, _command in RADIO_CLI_COMMANDS:
            table.add_row(label, "-", Text("⟳", justify="center"))

    async def _fetch_radio_cli(self):
        """Runs every command in RADIO_CLI_COMMANDS against the repeater
        and returns a list of (label, reply) pairs. A reply is None when
        the repeater did not answer (timeout, offline or no ACL)."""
        client = self.repeater.client
        results = []
        for label, command in RADIO_CLI_COMMANDS:
            reply = await client.repeater_cli(self.repeater.public_key, command)
            results.append((label, _clean_cli_reply(reply)))
        return results

    def _render_radio(self, data):
        table = self._radio_table()
        for label, reply in data:
            if reply is None:
                value = Text.from_markup("[red]no response[/red]")
            else:
                value = reply
            table.add_row(label, value, Text("⟳", justify="center"))

    async def on_radio_fetch_pressed(self, event: DataTable.CellSelected) -> None:
        """Re-fetches just the value of the row whose ⟳-cell was clicked."""
        if event.cell_key.column_key != "fetch" or self._radio_busy:
            return
        index = event.coordinate.row
        if not (0 <= index < len(RADIO_CLI_COMMANDS)):
            return
        _label, command = RADIO_CLI_COMMANDS[index]
        self._radio_busy = True
        table = self.query_one("#rep_radio", FullWidthDataTable)
        row_key = list(table.rows)[index]
        table.update_cell(row_key, "value", "…")
        try:
            reply = await self.repeater.client.repeater_cli(self.repeater.public_key, command)
            reply = _clean_cli_reply(reply)
            if reply is None:
                reply = Text.from_markup("[red]no response[/red]")
            table.update_cell(row_key, "value", reply)
        finally:
            self._radio_busy = False
