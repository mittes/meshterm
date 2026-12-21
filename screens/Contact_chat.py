
import time
from datetime import datetime

from textual import on, events
from textual.app import ComposeResult
from textual.widgets import RichLog, Label, Input, TabbedContent
from textual.containers import VerticalScroll, HorizontalGroup
from meshcore import EventType

from screens.confirm_dialog import ConfirmDialog
from interface_modules.sidebar import MeshSidebar
from storage import KIND_CONTACT


class Contact_chat(VerticalScroll):

    # Messages arriving within this many seconds of the previous one
    # are grouped under the same timestamp header.
    TS_GAP = 120

    def __init__(self, client, public_key, contact_name):
        super().__init__()
        self.client = client
        self.subscription = None
        self.public_key = public_key
        self.pubkey_prefix = public_key[:12].lower()
        self.contact_name = contact_name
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
        self.debug("Contact chat started")

        # Wait until MeshCore is connected
        self.timer = self.set_interval(
            2.0,
            self.subscribe
        )

        store = self.client.store
        if store and store.is_favorite(KIND_CONTACT, self.pubkey_prefix):
            self.query_one("#actionFavorite", Label).update("[yellow]★[/yellow]")

        self._update_save_toggle()
        await self._load_history()

    async def _load_history(self) -> None:
        """Mount stored messages for this contact, oldest first."""
        store = self.client.store
        if store is None:
            return
        for m in store.load_history(KIND_CONTACT, self.pubkey_prefix):
            if m.get("dir") == "out":
                label = Label(m.get("text", ""), classes="chat_own")
            else:
                label = Label(f"[b]{self.contact_name}:[/b] {m.get('text', '')}")
            await self.mount_message(label, ts=m.get("ts"))

    def _update_save_toggle(self) -> None:
        store = self.client.store
        if store is None:
            return
        enabled = store.history_enabled(KIND_CONTACT, self.pubkey_prefix)
        save = self.query_one("#actionSaveHistory", Label)
        save.update("💾 PÅ" if enabled else "💾 AV")
        save.tooltip = (
            "Historik sparas — klicka för att avaktivera"
            if enabled
            else "Historik sparas inte — klicka för att aktivera"
        )

    @on(events.Click, "#actionSaveHistory")
    def toggle_save_history(self) -> None:
        store = self.client.store
        if store is None:
            return
        enabled = not store.history_enabled(KIND_CONTACT, self.pubkey_prefix)
        store.set_history_enabled(KIND_CONTACT, self.pubkey_prefix, enabled)
        save = self.query_one("#actionSaveHistory", Label)
        save.update("💾 PÅ" if enabled else "💾 AV")
        save.tooltip = (
            "Historik sparas — klicka för att avaktivera"
            if enabled
            else "Historik sparas inte — klicka för att aktivera"
        )
        self.app.notify(
            "Historik sparas" if enabled else "Historik sparas inte",
            timeout=3,
        )

    @on(events.Click, "#actionDelete")
    def delete_contact(self) -> None:
        """Ask for confirmation, then delete the contact and close the tab."""
        # push_screen_wait requires a worker context
        self.run_worker(self._delete_contact_flow(), exclusive=True)

    async def _delete_contact_flow(self) -> None:
        result = await self.app.push_screen_wait(
            ConfirmDialog(
                f"Radera kontakten \"{self.contact_name}\"?",
                checkbox_label="Radera även kontaktens historik",
            )
        )
        if not result or not result[0]:
            return
        confirmed, delete_history = result

        ok = await self.client.delete_contact(self.public_key)
        self.debug(f"delete_contact({self.pubkey_prefix}): {ok}")
        if not ok:
            self.app.notify(
                "Kontakten kunde inte raderas.",
                title="Radering misslyckades",
                timeout=5,
            )
            return

        # Optionally wipe stored history and favorite entry for this contact.
        store = self.client.store
        if delete_history and store is not None:
            store.delete_history(KIND_CONTACT, self.pubkey_prefix)
            store.remove_favorite(KIND_CONTACT, self.pubkey_prefix)

        # Close this tab and refresh the sidebar list right away.
        await self.app.action_close_tab(self.parent.id)
        try:
            await self.app.query_one(MeshSidebar).render_contacts_and_repeaters()
        except Exception:
            pass  # sidebar not mounted; its timer will refresh anyway

    @on(events.Click, "#actionFavorite")
    def toggle_favorite(self) -> None:
        store = self.client.store
        if store is None:
            return
        now = store.toggle_favorite(KIND_CONTACT, self.pubkey_prefix)
        star = self.query_one("#actionFavorite", Label)
        star.update("[yellow]★[/yellow]" if now else "[yellow]☆[/yellow]")
        star.tooltip = "Ta bort ur favoriter" if now else "Lägg till i favoriter"
        self.app.notify(
            "Tillagd i favoriter" if now else "Borttagen ur favoriter",
            timeout=3,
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
            await self.mount_message(
                Label(f"{self.contact_name}: {msg.get('text', '')}"),
                ts=msg.get("sender_timestamp"),
            )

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
            tabbed_content.get_tab(self.parent.id).label = (
                                f"{self.contact_name}[red]({self.unread_count})[/red]"
                                f"[@click=app.close_tab('{self.parent.id}')]×[/]"
                                )
        else:
            self.unread_count = 0
            self.client.pop_contact_messages(self.pubkey_prefix)
            self.debug(name)
            await self.mount_message(
                Label(f"[b]{name}:[/b] {text}"), 
                ts=msg.get("sender_timestamp")
            )

    @on(Input.Submitted, "#input")
    async def send_message(self, event: Input.Submitted) -> None:

        result = await self.client.send_message_contact(self.public_key,event.value)

        send_status = "✓" if result else "⊘"
        input = self.query_one("#input",Input)
        input.value = ""  

        await self.mount_message(
            Label(f"{event.value} {send_status}",classes="chat_own"),
            ts=time.time(),  # own messages have no sender_timestamp
        )

    def compose(self) -> ComposeResult:

        with HorizontalGroup():
            if self.client.store is not None:
                fav = Label("[yellow]☆[/yellow]", id="actionFavorite")
                fav.tooltip = "Lägg till i favoriter"
                yield fav
                save = Label("💾 PÅ", id="actionSaveHistory")
                save.tooltip = "Historik sparas — klicka för att avaktivera"
                yield save
            delete = Label("[red]🗑️[/red]", id="actionDelete")
            delete.tooltip = "Ta bort kontakten"
            yield delete
        with VerticalScroll(id="messages"):
            yield Label("Waiting for contact messages...", id="placeholder")
        yield Input(placeholder="Message", id="input",classes="chatinput", compact=True)

    async def on_show(self):
        """Tab became visible: mount any messages that arrived while hidden."""
        self.unread_count = 0
        self.app.query_one(TabbedContent).get_tab(self.parent.id).label = (
                            f"{self.contact_name}"
                            f"[@click=app.close_tab('{self.parent.id}')]×[/]"
                            )

        for msg in self.client.pop_contact_messages(self.pubkey_prefix):
            await self.mount_message(
                Label(f"[b]{self.contact_name}:[/b] {msg.get('text', '')}"),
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