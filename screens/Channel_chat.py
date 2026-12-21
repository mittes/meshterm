
import time
import re
from datetime import datetime

from textual import on, events
from textual.app import ComposeResult
from textual.widgets import RichLog, Label, Input, TabbedContent,Rule
from textual.containers import VerticalScroll, HorizontalGroup
from meshcore import EventType

from screens.confirm_dialog import ConfirmDialog
from interface_modules.sidebar import MeshSidebar
from storage import KIND_CHANNEL, channel_fingerprint


class Channel_chat(VerticalScroll):

    # Messages arriving within this many seconds of the previous one
    # are grouped under the same timestamp header.
    TS_GAP = 120

    def __init__(self, client, channel_idx):
        super().__init__()
        self.client = client
        self.subscription = None
        self.channel_idx = channel_idx
        self.channel_info = {"channel_idx": channel_idx}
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
        # Wait until MeshCore is connected
        self.timer = self.set_interval(
            2.0,
            self.subscribe
        )
        channel_info = await self.client.mc.commands.get_channel(self.channel_idx)

        if channel_info.type == EventType.ERROR:
            self.debug("kunde inte hämta channel_info")
        else:
            self.channel_info = channel_info.payload
            secret = (self.channel_info.get("channel_secret") or b"").hex()
            self.query_one("#header",Label).update(f"secret: {secret}")
            self._update_star()
            await self._load_history()

    async def _load_history(self) -> None:
        """Mount stored messages for this channel, oldest first."""
        store = self.client.store
        key = self._fav_key()
        if store is None or key is None:
            return
        self._update_save_toggle()
        for m in store.load_history(KIND_CHANNEL, key):
            classes = "chat_own" if m.get("dir") == "out" else None
            await self.mount_message(
                Label(re.sub(r"^([^:]+:)", r"[b]\1[/b]", m.get("text", "")), classes=classes),
                ts=m.get("ts"),
            )

    def _update_save_toggle(self) -> None:
        store = self.client.store
        key = self._fav_key()
        if store is None or key is None:
            return
        enabled = store.history_enabled(KIND_CHANNEL, key)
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
        key = self._fav_key()
        if store is None or key is None:
            self.app.notify("Kanalsekreten är inte hämtad ännu.", timeout=3)
            return
        enabled = not store.history_enabled(KIND_CHANNEL, key)
        store.set_history_enabled(KIND_CHANNEL, key, enabled)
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

    def _fav_key(self) -> str | None:
        """Fingerprint of the channel secret; None until it has been fetched."""
        secret = self.channel_info.get("channel_secret") or b""
        return channel_fingerprint(secret) if secret else None

    def _update_star(self) -> None:
        store = self.client.store
        key = self._fav_key()
        if store and key and store.is_favorite(KIND_CHANNEL, key):
            star = self.query_one("#actionFavorite", Label)
            star.update("[yellow]★[/yellow]")
            star.tooltip = "Ta bort ur favoriter"

    @on(events.Click, "#actionFavorite")
    def toggle_favorite(self) -> None:
        store = self.client.store
        if store is None:
            return
        key = self._fav_key()
        if key is None:
            self.app.notify("Kanalsekreten är inte hämtad ännu.", timeout=3)
            return
        now = store.toggle_favorite(KIND_CHANNEL, key)
        star = self.query_one("#actionFavorite", Label)
        star.update("[yellow]★[/yellow]" if now else "[yellow]☆[/yellow]")
        star.tooltip = "Ta bort ur favoriter" if now else "Lägg till i favoriter"
        self.app.notify(
            "Tillagd i favoriter" if now else "Borttagen ur favoriter",
            timeout=3,
        )

    async def subscribe(self):

        if self.client.mc is None:
            return

        if not self.client.connected:
            return

        if self.subscription is not None:
            return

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
                                f"{self.channel_info.get('channel_name', '')}"
                                f"[red]({self.unread_count})[/red]"
                                f"[@click=app.close_tab('{self.parent.id}')]×[/]"
                                )
        else:
            self.unread_count = 0
            self.client.pop_channel_messages(self.channel_idx)
            await self.mount_message(
                Label(re.sub(r"^([^:]+:)", r"[b]\1[/b]",text)),
                ts=msg.get("sender_timestamp")
            )

    @on(events.Click, "#actionDelete")
    def delete_channel(self) -> None:
        """Ask for confirmation, then delete the channel and close the tab."""
        # push_screen_wait requires a worker context
        self.run_worker(self._delete_channel_flow(), exclusive=True)

    async def _delete_channel_flow(self) -> None:
        # Channel 0 is the firmware's Public channel; deletion is blocked.
        if self.channel_idx == 0:
            self.app.notify(
                "Public-kanalen kan inte raderas.",
                title="Radering nekad",
                timeout=5,
            )
            return

        name = self.channel_info.get("channel_name", "")
        result = await self.app.push_screen_wait(
            ConfirmDialog(
                f"Radera kanalen \"{name}\"?",
                checkbox_label="Radera även kanalens historik",
            )
        )
        if not result or not result[0]:
            return
        confirmed, delete_history = result

        ok = await self.client.delete_channel(self.channel_idx)
        self.debug(f"delete_channel({self.channel_idx}): {ok}")

        # Optionally wipe stored history and favorite entry for this channel.
        store = self.client.store
        key = self._fav_key()
        if delete_history and store is not None and key is not None:
            store.delete_history(KIND_CHANNEL, key)
            store.remove_favorite(KIND_CHANNEL, key)

        # Close this tab and refresh the sidebar list right away.
        await self.app.action_close_tab(self.parent.id)
        try:
            await self.app.query_one(MeshSidebar).render_channels()
        except Exception:
            pass  # sidebar not mounted; its timer will refresh anyway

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

        with HorizontalGroup():
            yield Label(f"Secret: ", id="header")
            if self.client.store is not None:
                fav = Label("[yellow]☆[/yellow]", id="actionFavorite")
                fav.tooltip = "Lägg till i favoriter"
                yield fav
                save = Label("💾 PÅ", id="actionSaveHistory")
                save.tooltip = "Historik sparas — klicka för att avaktivera"
                yield save
            delete = Label("[red]🗑️[/red]", id="actionDelete")
            delete.tooltip = "Ta bort kanalen"
            yield delete
        yield Rule()
        with VerticalScroll(id="messages"):
            yield Label("Waiting for channel messages...", id="placeholder")
        yield Input(placeholder="Message", id="input", classes="chatinput", compact=True)

    async def on_show(self):
        """Tab became visible: mount any messages that arrived while hidden."""
        self.unread_count = 0
        self.app.query_one(TabbedContent).get_tab(self.parent.id).label = (
                            f"{self.channel_info.get('channel_name', '')}"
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