
from textual import on
from textual.app import ComposeResult
from textual.widgets import RichLog, Label, Input, TabbedContent
from textual.containers import VerticalScroll
from meshcore import EventType

from utils import sanitize_id


class Channel_chat(VerticalScroll):

    def __init__(self, client, channel_idx,channel_name):
        super().__init__()
        self.client = client
        self.subscription = None
        self.channel_idx = channel_idx
        self.channel_name = channel_name
        self.channel_clean_name = sanitize_id(channel_name)
        self.unread_count = 0
        self.timer = None

    def debug(self, message):
        log = self.app.query_one("#debug_log", RichLog)
        log.write(str(message))

    async def mount_message(self, label: Label):
        """Mount a message label, removing the placeholder on first use."""
        messages = self.query_one("#messages", VerticalScroll)
        if self.query("#placeholder"):
            await self.query_one("#placeholder").remove()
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
            await self.mount_message(Label(msg.get("text", "")))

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
            tabbed_content.get_tab(f"{self.channel_clean_name}").label = (
                                f"{self.channel_name}[red]({self.unread_count})[/red]"
                                f"[@click=app.close_tab('{self.channel_clean_name}')]×[/]"
                                )
        else:
            self.unread_count = 0
            self.client.pop_channel_messages(self.channel_idx)
            await self.mount_message(Label(f"{text}"))

    @on(Input.Submitted, "#input")
    async def send_message(self, event: Input.Submitted) -> None:

        result = await self.client.send_message_channel(self.channel_idx,event.value)

        send_status = "✓" if result else "⊘"
        input = self.query_one("#input",Input)
        input.value = ""  

        await self.mount_message(
            Label(f"{event.value} {send_status}",classes="chat_own")
        )

    def compose(self) -> ComposeResult:

        with VerticalScroll(id="messages"):
            yield Label("Waiting for channel messages...", id="placeholder")
        yield Input(placeholder="Message", id="input", classes="chatinput", compact=True)

    async def on_show(self):
        """Tab became visible: mount any messages that arrived while hidden."""
        self.unread_count = 0
        self.app.query_one(TabbedContent).get_tab(f"{self.channel_clean_name}").label = (
                            f"{self.channel_name}"
                            f"[@click=app.close_tab('{self.channel_clean_name}')]×[/]"
                            )

        for msg in self.client.pop_channel_messages(self.channel_idx):
            await self.mount_message(Label(msg.get("text", "")))

    def on_unmount(self):
        """Tab was closed: stop the subscription and timer."""
        if self.client.mc is not None and self.subscription is not None:
            self.client.mc.unsubscribe(self.subscription)
            self.subscription = None

        if self.timer is not None:
            self.timer.stop()
            self.timer = None