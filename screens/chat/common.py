"""Shared chat UI helpers used by channel and contact chat panes."""

from __future__ import annotations

from datetime import datetime

from textual.containers import VerticalScroll
from textual.widgets import Label, RichLog

from screens.chat.formatting import SenderLabel


def format_timestamp(ts):
    """Format a unix timestamp: time only for today, date+time otherwise."""
    dt = datetime.fromtimestamp(ts)
    if dt.date() == datetime.now().date():
        return dt.strftime("%H:%M")
    return dt.strftime("%Y-%m-%d %H:%M")


class ChatPane(VerticalScroll):
    """Base for chat tabs.

    Subclasses provide: client, unread_count, _last_ts, and a compose() that
    includes a VerticalScroll with id ``messages``. Optional hook
    ``_on_tab_shown`` is called from ``on_show`` after the tab label reset.
    """

    # Messages arriving within this many seconds of the previous one
    # are grouped under the same timestamp header.
    TS_GAP = 300

    def debug(self, message):
        log = self.app.query_one("#debug_log", RichLog)
        log.write(str(message))

    async def mount_message(self, label: Label, ts=None):
        """Mount a message label, removing the placeholder on first use.

        If ts is given and the message is more than TS_GAP seconds after
        the previously mounted one, a timestamp header is mounted first.
        Labels carry a ``sender`` attribute; consecutive messages from the
        same sender stack flush (see _compact_with).
        """
        messages = self.query_one("#messages", VerticalScroll)
        if self.query("#placeholder"):
            await self.query_one("#placeholder").remove()

        if ts is not None:
            if self._last_ts is None or ts - self._last_ts >= self.TS_GAP:
                await messages.mount(Label(format_timestamp(ts), classes="chat_ts"))
            self._last_ts = ts

        self._compact_with(label, messages.children[-1] if messages.children else None)
        await messages.mount(label)
        self.scroll_to_bottom()

    @staticmethod
    def _compact_with(widget, prev):
        """Flag widget to stack flush against the previous message when
        both come from the same sender; the sender name is only shown
        above the first message of the group. Any other message (or a
        timestamp header) in between leaves the normal gap in place.
        """
        sender = getattr(widget, "sender", None)
        if sender is not None and getattr(prev, "sender", None) == sender:
            widget.add_class("chat_compact")
            if isinstance(widget, SenderLabel):
                widget.hide_sender()

    def _own_label(self, text: str) -> Label:
        """Own outgoing message label, tagged with our sender name."""
        label = Label(text, markup=False, classes="chat_own")
        label.sender = self._own_name()
        return label

    def scroll_to_bottom(self):
        """Scroll the messages pane to the newest message.

        Deferred to after the next layout pass: right after mounting (e.g.
        when a chat tab is opened) the container still has zero virtual
        size, so an immediate scroll_end would be a no-op.
        """
        messages = self.query_one("#messages", VerticalScroll)
        self.call_after_refresh(messages.scroll_end, animate=False)

    def _own_name(self) -> str:
        """Our node's display name, if known yet."""
        return (getattr(self.client, "node_info", None) or {}).get("name") or ""

    def _tab_title(self) -> str:
        raise NotImplementedError

    def _tabbed_content(self):
        from textual.widgets import TabbedContent

        return self.app.query_one(TabbedContent)

    def _set_tab_label(self, unread: bool = False) -> None:
        count = f"[red]({self.unread_count})[/red]" if unread and self.unread_count else ""
        self._tabbed_content().get_tab(
            self.parent.id
        ).label = f"{self._tab_title()}{count}[@click=app.close_tab('{self.parent.id}')]×[/]"

    async def _handle_incoming(self, drain):
        """Common unread/drain logic for inbound message callbacks."""
        if not self.is_mounted:
            return
        if self._tabbed_content().active != self.parent.id:
            # Leave messages in the client's buffer for on_show.
            self.unread_count += 1
            self._set_tab_label(unread=True)
        else:
            self.unread_count = 0
            await drain()

    async def on_show(self):
        """Tab became visible: reset unread label and drain buffered messages."""
        self.unread_count = 0
        hook = getattr(self, "_on_tab_shown", None)
        if hook is not None:
            hook()
        self._set_tab_label(unread=False)
        await self._drain_buffered()

    async def _send_input(self) -> None:
        """Send current input value (used by button press handlers)."""
        from textual.widgets import Input

        input_widget = self.query_one("#input", Input)
        if input_widget.value.strip():
            await self._send(input_widget.value)
