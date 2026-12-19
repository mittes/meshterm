
from textual import on
from textual.app import ComposeResult
from textual.widgets import RichLog, Label, Input, TabbedContent
from textual.containers import VerticalScroll
from meshcore import EventType

from utils import sanitize_id


class Contact_chat(VerticalScroll):

    def __init__(self, client, public_key, contact_name):
        super().__init__()
        self.client = client
        self.subscription = None
        self.public_key = public_key
        self.pubkey_prefix = public_key[:12].lower()
        self.contact_name = contact_name
        self.contact_clean_name = sanitize_id(contact_name)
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
        self.debug("Contact chat started")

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

        self.debug("Subscribing to CONTACTS_MSG_RECV")

        self.subscription = self.client.mc.subscribe(
            EventType.CONTACT_MSG_RECV,
            self.contact_handler,
            attribute_filters={"pubkey_prefix": self.pubkey_prefix}
        )

        for msg in self.client.pop_contact_messages(self.pubkey_prefix):
            await self.mount_message(Label(f"{self.contact_name}: {msg.get('text', '')}"))

        self.debug(f"Subscription: {self.subscription}")

        if self.timer is not None:
            self.timer.stop()
            self.timer = None

    async def contact_handler(self, event):
        msg = event.payload

        # CLI replies (txt_type=CLI_DATA) belong to the repeater console, not the chat
        if msg.get("txt_type") == 1:
            return

        mc = self.client.mc
        contact = mc.get_contact_by_key_prefix(msg.get("pubkey_prefix", "")) if mc else None

        text = msg.get("text", "")
        name = contact.get("adv_name") if contact else self.contact_name
        tabbed_content = self.app.query_one(TabbedContent)

        if tabbed_content.active != self.parent.id:
            # Tab is hidden: leave the message in storage, it will be
            # mounted when the tab is shown again (see on_show).
            self.unread_count += 1
            tabbed_content.get_tab(f"{self.contact_clean_name}").label = (
                                f"{self.contact_name}[red]({self.unread_count})[/red]"
                                f"[@click=app.close_tab('{self.contact_clean_name}')]×[/]"
                                )
        else:
            self.unread_count = 0
            self.client.pop_contact_messages(self.pubkey_prefix)
            self.debug(name)
            await self.mount_message(Label(f"{name}: {text}"))

    @on(Input.Submitted, "#input")
    async def send_message(self, event: Input.Submitted) -> None:

        result = await self.client.send_message_contact(self.public_key,event.value)

        send_status = "✓" if result else "⊘"
        input = self.query_one("#input",Input)
        input.value = ""  

        await self.mount_message(
            Label(f"{event.value} {send_status}",classes="chat_own")
        )

    def compose(self) -> ComposeResult:

        with VerticalScroll(id="messages"):
            yield Label("Waiting for contact messages...", id="placeholder")
        yield Input(placeholder="Message", id="input",classes="chatinput", compact=True)

    async def on_show(self):
        """Tab became visible: mount any messages that arrived while hidden."""
        self.unread_count = 0
        self.app.query_one(TabbedContent).get_tab(f"{self.contact_clean_name}").label = (
                            f"{self.contact_name}"
                            f"[@click=app.close_tab('{self.contact_clean_name}')]×[/]"
                            )

        for msg in self.client.pop_contact_messages(self.pubkey_prefix):
            await self.mount_message(Label(f"{self.contact_name}: {msg.get('text', '')}"))

    def on_unmount(self):
        """Tab was closed: stop the subscription and timer."""
        if self.client.mc is not None and self.subscription is not None:
            self.client.mc.unsubscribe(self.subscription)
            self.subscription = None

        if self.timer is not None:
            self.timer.stop()
            self.timer = None