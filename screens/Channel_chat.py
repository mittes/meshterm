
import time
from datetime import datetime

from textual import on, events
from textual.app import ComposeResult
from textual.widgets import RichLog, Label, Input, TabbedContent,Rule
from textual.containers import VerticalScroll, HorizontalGroup, Horizontal
from textual.css.query import NoMatches
from meshcore import EventType

from screens.confirm_dialog import ConfirmDialog
from interface_modules.sidebar import MeshSidebar
from interface_modules.mention_label import channel_message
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
        # Echo counting: msg_hash -> counter label id, for own messages
        # whose repeater echoes we are still tracking.
        self._echo_labels = {}
        self._echo_seq = 0
        self._echo_listener = None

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

    async def _mount_own_with_echo(self, text, msg_hash):
        """Mount an own message as a row with a live repeater-echo counter.

        The row is [text][⟳(N)]; the counter stays hidden until the first
        echo is heard. msg_hash identifies the message in the client's
        echo trackers (None when the send failed or tracking is off).
        """
        row = Horizontal(classes="chat_own_row")
        await self.mount_message(row, ts=time.time())

        # Children can only be mounted once the row is in the DOM.
        row.mount(Label(text, classes="chat_own_text"))
        row.mount(Label("✓", classes="chat_status chat_status_ok"))

        if msg_hash is not None:
            self._echo_seq += 1
            echo_id = f"echo_count_{self._echo_seq}"
            echo = Label("⟳(0)", id=echo_id, classes="chat_echo")
            echo.styles.display = "none"
            row.mount(echo)
            self._echo_labels[msg_hash] = echo_id

    def _echo_update(self, channel_idx, msg_hash, count):
        """Client callback: a repeater echo of one of our messages arrived."""
        if channel_idx != self.channel_idx:
            return
        echo_id = self._echo_labels.get(msg_hash)
        if echo_id is None:
            return
        try:
            echo = self.query_one(f"#{echo_id}", Label)
        except NoMatches:
            del self._echo_labels[msg_hash]
            return
        echo.styles.display = "block"
        echo.update(f"⟳({count})")
        echo.tooltip = (
            f"{count} repeater echo heard" if count == 1
            else f"{count} repeater echoes heard"
        )

    async def on_mount(self):
        # Count repeater echoes of our own channel messages.
        self._echo_listener = self._echo_update
        self.client.add_echo_listener(self._echo_listener)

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
            self._load_scope()
            await self._load_history()

    async def _load_history(self) -> None:
        """Mount stored messages for this channel, oldest first.

        Builds all label widgets first and mounts them in a single batch —
        mounting one by one is slow for long histories.
        """
        store = self.client.store
        key = self._fav_key()
        if store is None or key is None:
            return
        self._update_save_toggle()
        messages = self.query_one("#messages", VerticalScroll)
        if self.query("#placeholder"):
            await self.query_one("#placeholder").remove()

        widgets = []
        for m in store.load_history(KIND_CHANNEL, key):
            ts = m.get("ts")
            if ts is not None:
                if self._last_ts is None or ts - self._last_ts >= self.TS_GAP:
                    widgets.append(Label(self._fmt_ts(ts), classes="chat_ts"))
                self._last_ts = ts
            classes = "chat_own" if m.get("dir") == "out" else None
            widgets.append(channel_message(m.get("text", ""), classes=classes))

        if widgets:
            await messages.mount(*widgets)
            messages.scroll_end(animate=False)

    def _update_save_toggle(self) -> None:
        store = self.client.store
        key = self._fav_key()
        if store is None or key is None:
            return
        enabled = store.history_enabled(KIND_CHANNEL, key)
        save = self.query_one("#actionSaveHistory", Label)
        save.update("🖫 ON" if enabled else "🖫 OFF")
        save.tooltip = (
            "History is saved — click to disable"
            if enabled
            else "History is not saved — click to enable"
        )

    @on(events.Click, "#actionSaveHistory")
    def toggle_save_history(self) -> None:
        store = self.client.store
        key = self._fav_key()
        if store is None or key is None:
            self.app.notify("Channel secret is not fetched yet.", timeout=3)
            return
        enabled = not store.history_enabled(KIND_CHANNEL, key)
        store.set_history_enabled(KIND_CHANNEL, key, enabled)
        save = self.query_one("#actionSaveHistory", Label)
        save.update("🖫 ON" if enabled else "🖫 OFF")
        save.tooltip = (
            "History is saved — click to disable"
            if enabled
            else "History is not saved — click to enable"
        )
        self.app.notify(
            "History is saved" if enabled else "History is not saved",
            timeout=3,
        )

    def _load_scope(self) -> None:
        """Restore the saved flood scope override for this channel."""
        store = self.client.store
        key = self._fav_key()
        if store is None or key is None:
            return
        scope = store.channel_scope(KIND_CHANNEL, key)
        if scope:
            self.query_one("#regionScope", Input).value = scope

    @on(Input.Changed, "#regionScope")
    def scope_changed(self, event: Input.Changed) -> None:
        """Persist the flood scope override with the channel's settings.

        Values that are too long are not saved; send_message warns when
        the user actually tries to send with them.
        """
        store = self.client.store
        key = self._fav_key()
        if store is None or key is None:
            return
        scope = event.value.strip()
        if scope and len(scope.encode("utf-8")) >= 31:
            return
        store.set_channel_scope(KIND_CHANNEL, key, scope)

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
            star.tooltip = "Remove from favorites"

    @on(events.Click, "#actionFavorite")
    def toggle_favorite(self) -> None:
        store = self.client.store
        if store is None:
            return
        key = self._fav_key()
        if key is None:
            self.app.notify("Channel secret is not fetched yet.", timeout=3)
            return
        now = store.toggle_favorite(KIND_CHANNEL, key)
        star = self.query_one("#actionFavorite", Label)
        star.update("[yellow]★[/yellow]" if now else "[yellow]☆[/yellow]")
        star.tooltip = "Remove from favorites" if now else "Add to favorites"
        self.app.notify(
            "Added to favorites" if now else "Removed from favorites",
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
                channel_message(msg.get("text", "")),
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
                channel_message(text),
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
                "The Public channel cannot be deleted.",
                title="Deletion denied",
                timeout=5,
            )
            return

        name = self.channel_info.get("channel_name", "")
        result = await self.app.push_screen_wait(
            ConfirmDialog(
                f"Delete channel \"{name}\"?",
                checkbox_label="Also delete channel history",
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

        # Flood scope override from the header input (empty = device
        # default). Same length limit as the device-wide setting.
        scope = self.query_one("#regionScope", Input).value.strip()
        if scope and len(scope.encode("utf-8")) >= 31:
            self.app.notify(
                "[red]Region scope must be under 31 bytes[/red]", timeout=3
            )
            return

        # Returns the msg_hash for echo tracking, or False on send error.
        result = await self.client.send_message_channel(
            self.channel_idx, event.value, scope=scope or None
        )

        input = self.query_one("#input",Input)
        input.value = ""

        if result is False:
            await self.mount_message(
                Label(f"{event.value} ⊘", classes="chat_own"),
                ts=time.time(),  # own messages have no sender_timestamp
            )
            return

        await self._mount_own_with_echo(event.value, result)

    def compose(self) -> ComposeResult:

        with HorizontalGroup(id="messages_header"):
            yield Label(f"Secret: ", id="header")
            # Flood scope override for messages sent in this channel.
            # Empty means "use the device default". Persisted per channel
            # in the app settings (see storage.channel_scope).
            scope = Input(placeholder="Region scope", id="regionScope", compact=True)
            scope.tooltip = (
                "Flood scope override for messages sent in this channel. "
                "Empty = device default."
            )
            yield scope
            if self.client.store is not None:
                fav = Label("[yellow]☆[/yellow]", id="actionFavorite")
                fav.tooltip = "Add to favorites"
                yield fav
                save = Label("🖫 ON", id="actionSaveHistory")
                save.tooltip = "History is saved — click to disable"
                yield save
            # No U+FE0F variation selector on the emoji: see the note in
            # screens/repeater.py — VS16 makes Textual's width computation
            # disagree with terminal rendering and the layout jumps.
            delete = Label("[red]🗑[/red]", id="actionDelete")
            delete.tooltip = "Delete channel"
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
                channel_message(msg.get("text", "")),
                ts=msg.get("sender_timestamp"),
            )

    def on_unmount(self):
        """Tab was closed: stop the subscription and timer."""
        if self.client.mc is not None and self.subscription is not None:
            self.client.mc.unsubscribe(self.subscription)
            self.subscription = None

        if self._echo_listener is not None:
            self.client.remove_echo_listener(self._echo_listener)
            self._echo_listener = None

        if self.timer is not None:
            self.timer.stop()
            self.timer = None