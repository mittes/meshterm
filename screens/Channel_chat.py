import time

from meshcore import EventType
from textual import events, on
from textual.app import ComposeResult
from textual.containers import Horizontal, HorizontalGroup, VerticalScroll
from textual.css.query import NoMatches
from textual.widgets import Button, Input, Label, RichLog, Rule, TabbedContent

from core.storage import KIND_CHANNEL, channel_fingerprint
from interface.mention_label import channel_message
from interface.sidebar import MeshSidebar
from meshcore_client.errors import log_exception
from screens.chat_formatting import format_timestamp
from screens.confirm_dialog import ConfirmDialog


class Channel_chat(VerticalScroll):
    # Messages arriving within this many seconds of the previous one
    # are grouped under the same timestamp header.
    TS_GAP = 300

    def __init__(self, client, channel_idx):
        super().__init__()
        self.client = client
        # Registration token for the client's message listener (not an mc
        # subscription — the client owns all inbound message events).
        self.subscription = None
        self.channel_idx = channel_idx
        self.channel_info = {"channel_idx": channel_idx}
        self.unread_count = 0
        self._last_ts = None  # timestamp of the last mounted message
        # Echo counting: msg_hash -> counter label id, for own messages
        # whose repeater echoes we are still tracking.
        self._echo_labels = {}
        self._echo_seq = 0
        self._echo_listener = None
        # Channel secret is kept in memory but hidden in the header until
        # the user clicks to reveal it briefly.
        self._secret_hex = None
        self._secret_revealed = False
        self._secret_timer = None

    def debug(self, message):
        log = self.app.query_one("#debug_log", RichLog)
        log.write(str(message))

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
                await messages.mount(Label(format_timestamp(ts), classes="chat_ts"))
            self._last_ts = ts

        await messages.mount(label)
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
        await row.mount(Label(text, classes="chat_own_text"))
        await row.mount(Label("✓", classes="chat_status chat_status_ok"))

        if msg_hash is not None:
            self._echo_seq += 1
            echo_id = f"echo_count_{self._echo_seq}"
            echo = Label("⟳(0)", id=echo_id, classes="chat_echo")
            echo.styles.display = "none"
            await row.mount(echo)
            self._echo_labels[msg_hash] = echo_id

    def _echo_update(self, channel_idx, msg_hash, count):
        """Client callback: a repeater echo of one of our messages arrived."""
        if not self.is_mounted:
            return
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
        echo.tooltip = f"{count} repeater echo heard" if count == 1 else f"{count} repeater echoes heard"

    async def on_mount(self):
        # Count repeater echoes of our own channel messages.
        self._echo_listener = self._echo_update
        self.client.add_echo_listener(self._echo_listener)

        # Message events come from the client's single pipeline; this
        # listener survives reconnects because client.mc is recreated there.
        self.subscription = self.client.add_channel_message_listener(self.channel_idx, self.channel_handler)

        if self.client.mc is None or not self.client.connected:
            return

        channel_info = await self.client.mc.commands.get_channel(self.channel_idx)

        if channel_info.type == EventType.ERROR:
            self.debug("kunde inte hämta channel_info")
        else:
            self.channel_info = channel_info.payload
            secret = (self.channel_info.get("channel_secret") or b"").hex()
            self._secret_hex = secret or None
            self._show_secret_hidden()
            self._update_star()
            self._load_scope()
            await self._load_history()

    def _show_secret_hidden(self) -> None:
        """Hide the channel secret behind a placeholder."""
        self._secret_revealed = False
        if self._secret_timer is not None:
            self._secret_timer.stop()
            self._secret_timer = None
        header = self.query_one("#header", Label)
        header.update("secret: *--*" if self._secret_hex else "Secret: ")
        header.tooltip = "Click to reveal the channel secret for 5 seconds" if self._secret_hex else None

    @on(events.Click, "#header")
    def toggle_secret_visibility(self) -> None:
        """Reveal the secret briefly on click, or hide it immediately."""
        if not self._secret_hex:
            return
        if self._secret_revealed:
            self._show_secret_hidden()
            return
        self._secret_revealed = True
        self.query_one("#header", Label).update(f"secret: {self._secret_hex}")
        self._secret_timer = self.set_timer(5.0, self._show_secret_hidden)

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
                    widgets.append(Label(format_timestamp(ts), classes="chat_ts"))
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
        save.tooltip = "History is saved — click to disable" if enabled else "History is not saved — click to enable"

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
        save.tooltip = "History is saved — click to disable" if enabled else "History is not saved — click to enable"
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

    async def _drain_buffered(self):
        """Mount all pending messages for this channel in arrival order."""
        for msg in self.client.pop_channel_messages(self.channel_idx):
            await self.mount_message(
                channel_message(msg.get("text", "")),
                ts=msg.get("sender_timestamp"),
            )

    async def channel_handler(self, msg):
        """Client callback: one inbound message for this channel."""
        # The tab may have been closed while this callback was in flight
        # (listener lists are copied at dispatch start); the widget's DOM
        # is gone, so bail out instead of raising on query_one/parent.
        if not self.is_mounted:
            return
        tabbed_content = self.app.query_one(TabbedContent)

        if tabbed_content.active != self.parent.id:
            # Leave the message in the client's buffer for on_show.
            self.unread_count += 1
            tabbed_content.get_tab(self.parent.id).label = (
                f"{self.channel_info.get('channel_name', '')}"
                f"[red]({self.unread_count})[/red]"
                f"[@click=app.close_tab('{self.parent.id}')]×[/]"
            )
        else:
            self.unread_count = 0
            await self._drain_buffered()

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
                f'Delete channel "{name}"?',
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
        except Exception as exc:
            log_exception("Channel_chat.Channel_chat._delete_channel_flow", exc)
            pass  # sidebar not mounted; its timer will refresh anyway

    @on(Input.Submitted, "#input")
    async def send_message(self, event: Input.Submitted) -> None:
        await self._send(event.value)

    @on(Button.Pressed, "#sendButton")
    async def send_button_pressed(self) -> None:
        """Submit button next to the input: same as pressing Enter."""
        input = self.query_one("#input", Input)
        if input.value.strip():
            await self._send(input.value)

    async def _send(self, text: str) -> None:
        # Flood scope override from the header input (empty = device
        # default). Same length limit as the device-wide setting.
        scope = self.query_one("#regionScope", Input).value.strip()
        if scope and len(scope.encode("utf-8")) >= 31:
            self.app.notify("[red]Region scope must be under 31 bytes[/red]", timeout=3)
            return

        # Returns the msg_hash for echo tracking, or False on send error.
        result = await self.client.send_message_channel(self.channel_idx, text, scope=scope or None)

        input = self.query_one("#input", Input)
        input.value = ""
        # Clicking the button moves focus to it; hand it back so the
        # user can keep typing right after sending.
        input.focus()

        if result is False:
            await self.mount_message(
                Label(f"{text} ⊘", classes="chat_own"),
                ts=time.time(),  # own messages have no sender_timestamp
            )
            return

        await self._mount_own_with_echo(text, result)

    def compose(self) -> ComposeResult:

        with HorizontalGroup(id="messages_header"):
            yield Label("Secret: ", id="header")
            # Flood scope override for messages sent in this channel.
            # Empty means "use the device default". Persisted per channel
            # in the app settings (see storage.channel_scope).
            scope = Input(placeholder="Region scope", id="regionScope", compact=True)
            scope.tooltip = "Flood scope override for messages sent in this channel. Empty = device default."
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
        with Horizontal(id="input_row"):
            yield Input(placeholder="Message", id="input", classes="chatinput", compact=True)
            yield Button("Send", id="sendButton")

    async def on_show(self):
        """Tab became visible: mount any messages that arrived while hidden."""
        self.unread_count = 0
        self.app.query_one(TabbedContent).get_tab(
            self.parent.id
        ).label = f"{self.channel_info.get('channel_name', '')}[@click=app.close_tab('{self.parent.id}')]×[/]"

        await self._drain_buffered()

    def on_unmount(self):
        """Tab was closed: remove the client listener and echo listener."""
        if self.subscription is not None:
            self.client.remove_channel_message_listener(self.channel_idx, self.subscription)
            self.subscription = None

        if self._echo_listener is not None:
            self.client.remove_echo_listener(self._echo_listener)
            self._echo_listener = None

        if self._secret_timer is not None:
            self._secret_timer.stop()
            self._secret_timer = None
