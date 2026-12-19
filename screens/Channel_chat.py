
import time
import re
from datetime import datetime

from textual import on
from textual.app import ComposeResult
from textual.widgets import RichLog, Label, Input, TabbedContent
from textual.containers import VerticalScroll
from meshcore import EventType


class Channel_chat(VerticalScroll):

    # Messages arriving within this many seconds of the previous one
    # are grouped under the same timestamp header.
    TS_GAP = 120

    def __init__(self, client, channel_idx,channel_name):
        super().__init__()
        self.client = client
        self.subscription = None
        self.channel_idx = channel_idx
        self.channel_name = channel_name
        self.unread_count = 0
        self.timer = None
        self._last_ts = None  # timestamp of the last mounted message

    def debug(self, message):
        log = self.app.query_one("#debug_log", RichLog)
        log.write(str(message))

    def _fmt_ts(self, ts):
        """Format a unix timestamp: time only for today, date+time otherwise."""
        dt = datetime.fromtimestamp(ts)
        if dt.date() == datetime.now().date():
            return dt.strftime("%H:%M")
        return dt.strftime("%Y-%m-%d %H:%M")

    async def mount_message(self, label: Label, ts=None):
        """Mount a message label, removing the placeholder on first use.

        If ts is given and the message is more than TS_GAP seconds after
        the previously mounted one, a timestamp header is mounted first.
        """
        messages = self.query_one("#messages", VerticalScroll)
        if self.query("#placeholder"):
            await self.query_one("#placeholder").remove()

        if ts is not None:
            if self._last_ts is None or ts - self._last_ts >= self.TS_GAP:
                messages.mount(Label(self._fmt_ts(ts), classes="chat_ts"))
            self._last_ts = ts

        messages.mount(label)
        messages.scroll_end(animate=False)

    async def on_mount(self):
        self.debug("Channel chat started")
        self.debug(f"MC: {self.client.mc}")
        self.debug(f"Connected: {self.client.connected}")

        # Wait until MeshCore is connected
        self.timer = self.set_interval(
            2.0,
            self.subscribe
        )

    async def subscribe(self):

        if self.client.mc is None:
            self.debug("Waiting for MC...")
            return

        if not self.client.connected:
            self.debug("Waiting for connection...")
            return

        if self.subscription is not None:
            return

        self.debug("Subscribing to CHANNEL_MSG_RECV")

        self.subscription = self.client.mc.subscribe(
            EventType.CHANNEL_MSG_RECV,
            self.channel_handler,
            attribute_filters={"channel_idx": self.channel_idx}
        )

        for msg in self.client.pop_channel_messages(self.channel_idx):
            await self.mount_message(
                Label(re.sub(r"^([^:]+:)", r"[b]\1[/b]",msg.get("text", ""))),
                ts=msg.get("sender_timestamp"),
            )

        self.debug(f"Subscription: {self.subscription}")

        if self.timer is not None:
            self.timer.stop()
            self.timer = None

    async def channel_handler(self, event):
        msg = event.payload

        text = msg.get("text", "")

        tabbed_content = self.app.query_one(TabbedContent)

        if tabbed_content.active != self.parent.id:
            self.unread_count += 1
            tabbed_content.get_tab(self.parent.id).label = (
                                f"{self.channel_name}[red]({self.unread_count})[/red]"
                                f"[@click=app.close_tab('{self.parent.id}')]×[/]"
                                )
        else:
            self.unread_count = 0
            self.client.pop_channel_messages(self.channel_idx)
            await self.mount_message(
                Label(re.sub(r"^([^:]+:)", r"[b]\1[/b]",text)),
                ts=msg.get("sender_timestamp")
            )

    @on(Input.Submitted, "#input")
    async def send_message(self, event: Input.Submitted) -> None:

        result = await self.client.send_message_channel(self.channel_idx,event.value)

        send_status = "✓" if result else "⊘"
        input = self.query_one("#input",Input)
        input.value = ""  

        await self.mount_message(
            Label(f"{event.value} {send_status}",classes="chat_own"),
            ts=time.time(),  # own messages have no sender_timestamp
        )

    def compose(self) -> ComposeResult:

        with VerticalScroll(id="messages"):
            yield Label("Waiting for channel messages...", id="placeholder")
        yield Input(placeholder="Message", id="input", classes="chatinput", compact=True)

    async def on_show(self):
        """Tab became visible: mount any messages that arrived while hidden."""
        self.unread_count = 0
        self.app.query_one(TabbedContent).get_tab(self.parent.id).label = (
                            f"{self.channel_name}"
                            f"[@click=app.close_tab('{self.parent.id}')]×[/]"
                            )

        for msg in self.client.pop_channel_messages(self.channel_idx):
            await self.mount_message(
                Label(re.sub(r"^([^:]+:)", r"[b]\1[/b]",msg.get("text", ""))),
                ts=msg.get("sender_timestamp"),
            )

    def on_unmount(self):
        """Tab was closed: stop the subscription and timer."""
        if self.client.mc is not None and self.subscription is not None:
            self.client.mc.unsubscribe(self.subscription)
            self.subscription = None

        if self.timer is not None:
            self.timer.stop()
            self.timer = None