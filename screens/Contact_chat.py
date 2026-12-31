import asyncio
import time

from textual import events, on
from textual.app import ComposeResult
from textual.containers import Horizontal, HorizontalGroup, VerticalScroll
from textual.css.query import NoMatches
from textual.widgets import Button, Input, Label, RichLog, Rule, Static, TabbedContent

from core.storage import KIND_CONTACT
from interface.mention_label import MentionLabel
from interface.sidebar import MeshSidebar
from meshcore_client import format_contact_path
from meshcore_client.errors import log_exception
from screens.chat_formatting import format_timestamp
from screens.confirm_dialog import ConfirmDialog
from screens.path_dialog import PathDialog


class Contact_chat(VerticalScroll):
    # Messages arriving within this many seconds of the previous one
    # are grouped under the same timestamp header.
    TS_GAP = 300

    def __init__(self, client, public_key, contact_name):
        super().__init__()
        self.client = client
        # Registration token for the client's message listener (not an mc
        # subscription — the client owns all inbound message events).
        self.subscription = None
        # Registration token for the contact-book update listener that
        # refreshes the header's saved-path label.
        self._path_subscription = None
        self.public_key = public_key
        self.pubkey_prefix = public_key[:12].lower()
        self.contact_name = contact_name
        self.unread_count = 0
        self._last_ts = None  # timestamp of the last mounted message
        # ACK tracking: code -> (task, status_id, button_id)
        self._ack_tasks = {}
        self._ack_seq = 0
        self._resend_texts = {}  # button id -> message text for resending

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

    async def _mount_own_with_ack(self, text, code, suggested_timeout_ms):
        """Mount an own message as a row with a live ACK status indicator.

        The row is [text][status][↻]; the resend button stays hidden until
        the ACK times out. code is the expected_ack hex from the radio.
        """
        self._ack_seq += 1
        status_id = f"ack_status_{self._ack_seq}"
        button_id = f"ack_resend_{self._ack_seq}"

        row = Horizontal(classes="chat_own_row")
        await self.mount_message(row, ts=time.time())

        # Children can only be mounted once the row is in the DOM.
        await row.mount(Label(text, classes="chat_own_text"))
        await row.mount(Label("⋯", id=status_id, classes="chat_status chat_status_pending"))
        resend = Button("↻", id=button_id, classes="chat_resend", compact=True)
        resend.tooltip = "Resend"
        resend.styles.display = "none"
        await row.mount(resend)

        self._resend_texts[button_id] = text
        task = asyncio.create_task(self._ack_worker(code, status_id, button_id, suggested_timeout_ms))
        self._ack_tasks[code] = (task, status_id, button_id)

    def _cancel_ack_for_button(self, button_id):
        """Cancel a pending ACK worker tied to a row's resend button."""
        for code, (task, _, row_button_id) in list(self._ack_tasks.items()):
            if row_button_id == button_id:
                task.cancel()
                self.client.discard_ack(code)
                del self._ack_tasks[code]

    async def _ack_worker(self, code, status_id, button_id, suggested_timeout_ms):
        """Wait for the ACK for code and update the row's status indicator."""
        task = asyncio.current_task()
        timeout = max(suggested_timeout_ms / 1000 * 1.2, 3.0)
        event = await self.client.wait_for_ack(code, timeout)

        # A resend or tab close may have replaced/cancelled this worker.
        entry = self._ack_tasks.get(code)
        if entry is None or entry[0] is not task:
            return
        del self._ack_tasks[code]

        # Tab was closed while waiting: nothing to update.
        if not self.is_mounted:
            return

        try:
            status = self.query_one(f"#{status_id}", Label)
        except NoMatches:
            return

        status.remove_class("chat_status_pending")
        if event is not None:
            status.update("✓")
            status.add_class("chat_status_ok")
            trip = (event.payload or {}).get("trip_time")
            status.tooltip = f"Delivered in {trip} ms" if trip is not None else "Delivered"
            # Delivered: the text no longer needs to be kept for resending.
            self._resend_texts.pop(button_id, None)
        else:
            status.update("✗")
            status.add_class("chat_status_failed")
            status.tooltip = "Not delivered"
            try:
                self.query_one(f"#{button_id}", Button).styles.display = "block"
            except NoMatches:
                pass

    async def on_mount(self):
        self.debug("Contact chat started")

        # Message events come from the client's single pipeline; this
        # listener survives reconnects because client.mc is recreated there.
        self.subscription = self.client.add_contact_message_listener(self.pubkey_prefix, self.contact_handler)
        # The radio may learn a new route for this contact (e.g. after the
        # first flood send); refresh the header's path label when it does.
        self._path_subscription = self.client.add_contact_update_listener(self.pubkey_prefix, self._on_contact_update)

        store = self.client.store
        if store and store.is_favorite(KIND_CONTACT, self.pubkey_prefix):
            self.query_one("#actionFavorite", Label).update("[yellow]★[/yellow]")

        self._update_save_toggle()
        self._refresh_path()
        await self._load_history()

    async def _load_history(self) -> None:
        """Mount stored messages for this contact, oldest first.

        Builds all label widgets first and mounts them in a single batch —
        mounting one by one is slow for long histories.
        """
        store = self.client.store
        if store is None:
            return
        messages = self.query_one("#messages", VerticalScroll)
        if self.query("#placeholder"):
            await self.query_one("#placeholder").remove()

        widgets = []
        for m in store.load_history(KIND_CONTACT, self.pubkey_prefix):
            ts = m.get("ts")
            if ts is not None:
                if self._last_ts is None or ts - self._last_ts >= self.TS_GAP:
                    widgets.append(Label(format_timestamp(ts), classes="chat_ts"))
                self._last_ts = ts
            if m.get("dir") == "out":
                widgets.append(Label(m.get("text", ""), classes="chat_own"))
            else:
                widgets.append(MentionLabel(self.contact_name, f" {m.get('text', '')}"))

        if widgets:
            await messages.mount(*widgets)
            messages.scroll_end(animate=False)

    def _update_save_toggle(self) -> None:
        store = self.client.store
        if store is None:
            return
        enabled = store.history_enabled(KIND_CONTACT, self.pubkey_prefix)
        save = self.query_one("#actionSaveHistory", Label)
        save.update("🖫 ON" if enabled else "🖫 OFF")
        save.tooltip = "History is saved — click to disable" if enabled else "History is not saved — click to enable"

    @on(events.Click, "#actionSaveHistory")
    def toggle_save_history(self) -> None:
        store = self.client.store
        if store is None:
            return
        enabled = not store.history_enabled(KIND_CONTACT, self.pubkey_prefix)
        store.set_history_enabled(KIND_CONTACT, self.pubkey_prefix, enabled)
        save = self.query_one("#actionSaveHistory", Label)
        save.update("🖫 ON" if enabled else "🖫 OFF")
        save.tooltip = "History is saved — click to disable" if enabled else "History is not saved — click to enable"
        self.app.notify(
            "History is saved" if enabled else "History is not saved",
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
                f'Delete contact "{self.contact_name}"?',
                checkbox_label="Also delete contact history",
            )
        )
        if not result or not result[0]:
            return
        confirmed, delete_history = result

        ok = await self.client.delete_contact(self.public_key)
        self.debug(f"delete_contact({self.pubkey_prefix}): {ok}")
        if not ok:
            self.app.notify(
                "The contact could not be deleted.",
                title="Deletion failed",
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
        except Exception as exc:
            log_exception("Contact_chat.Contact_chat._delete_contact_flow", exc)
            pass  # sidebar not mounted; its timer will refresh anyway

    @on(events.Click, "#actionFavorite")
    def toggle_favorite(self) -> None:
        store = self.client.store
        if store is None:
            return
        now = store.toggle_favorite(KIND_CONTACT, self.pubkey_prefix)
        star = self.query_one("#actionFavorite", Label)
        star.update("[yellow]★[/yellow]" if now else "[yellow]☆[/yellow]")
        star.tooltip = "Remove from favorites" if now else "Add to favorites"
        self.app.notify(
            "Added to favorites" if now else "Removed from favorites",
            timeout=3,
        )

    async def _on_contact_update(self, contact):
        """Contact-book entry changed (route push): refresh the path label."""
        self._refresh_path()

    def _refresh_path(self) -> None:
        """Update the header's saved-path label from the contact book."""
        try:
            label = self.query_one("#chat_path", Static)
        except NoMatches:
            return
        contact = self.client.get_contact_by_key_prefix(self.public_key)
        if contact:
            label.update(f"{format_contact_path(contact)}")
        else:
            label.update("")

    def _current_path_text(self) -> str:
        """The saved path as comma-separated hops for the editor prefill.

        Each hop is shown as the contact name when its hash prefix
        matches a known public key, otherwise as the raw hex hash.
        """
        contact = self.client.get_contact_by_key_prefix(self.public_key) or {}
        hops = contact.get("out_path_len", -1)
        path = contact.get("out_path") or ""
        if hops <= 0 or not path:
            return ""
        # Each hop is path-hash-mode + 1 bytes = 2*(mode+1) hex chars.
        size = 2 * (max(contact.get("out_path_hash_mode", 0), 0) + 1)
        chunks = [path[i : i + size] for i in range(0, min(len(path), hops * size), size)]
        return ", ".join(self._hop_label(c) for c in chunks)

    def _hop_label(self, hop_hash: str) -> str:
        """Contact name for a path hash, or the hash itself if unknown."""
        contacts = self.client.contacts
        for pubkey in contacts:
            if pubkey.lower().startswith(hop_hash.lower()):
                name = (contacts.get(pubkey) or {}).get("adv_name")
                if name:
                    return name
        return hop_hash

    @on(events.Click, "#chat_path")
    def reset_path(self) -> None:
        """Let the user reset to flood or type a new path manually."""
        # push_screen_wait requires a worker context
        self.run_worker(self._reset_path_flow(), exclusive=True)

    async def _reset_path_flow(self) -> None:
        choice = await self.app.push_screen_wait(
            PathDialog(
                title=f'Path to "{self.contact_name}"',
                value=self._current_path_text(),
            )
        )
        if choice is None:  # dismissed — nothing chosen
            return

        action, value = choice
        if action == "direct":
            await self._reset_to_direct()
            return
        if action == "flood" or not value:
            await self._reset_to_flood()
            return

        ok = await self.client.set_contact_path(self.public_key, value)
        self.debug(f"set_contact_path({self.pubkey_prefix}, {value!r}): {ok}")
        if ok:
            self._refresh_path()
            self.app.notify(
                "Path updated: " + value,
                timeout=3,
            )
        else:
            self.app.notify(
                "The path could not be saved.",
                title="Path failed",
                timeout=5,
            )

    async def _reset_to_direct(self):
        ok = await self.client.set_contact_direct(self.public_key)
        self.debug(f"set_contact_direct({self.pubkey_prefix}): {ok}")
        if ok:
            self._refresh_path()
            self.app.notify(
                "Routing path reset — direct",
                timeout=3,
            )
        else:
            self.app.notify(
                "The path could not be reset.",
                title="Reset failed",
                timeout=5,
            )

    async def _reset_to_flood(self):
        ok = await self.client.reset_contact_path(self.public_key)
        self.debug(f"reset_contact_path({self.pubkey_prefix}): {ok}")
        if ok:
            self._refresh_path()
            self.app.notify(
                "Routing path reset — flooding again",
                timeout=3,
            )
        else:
            self.app.notify(
                "The path could not be reset.",
                title="Reset failed",
                timeout=5,
            )

    async def _drain_buffered(self):
        """Mount all pending messages for this contact in arrival order."""
        for msg in self.client.pop_contact_messages(self.pubkey_prefix):
            await self.mount_message(
                MentionLabel(self.contact_name, f" {msg.get('text', '')}"),
                ts=msg.get("sender_timestamp"),
            )

    async def contact_handler(self, msg):
        """Client callback: one inbound message for this contact."""
        # The tab may have been closed while this callback was in flight
        # (listener lists are copied at dispatch start); the widget's DOM
        # is gone, so bail out instead of raising on query_one/parent.
        if not self.is_mounted:
            return
        tabbed_content = self.app.query_one(TabbedContent)

        if tabbed_content.active != self.parent.id:
            # Tab is hidden: leave the message in the client's buffer, it
            # will be mounted when the tab is shown again (see on_show).
            self.unread_count += 1
            tabbed_content.get_tab(
                self.parent.id
            ).label = (
                f"{self.contact_name}[red]({self.unread_count})[/red][@click=app.close_tab('{self.parent.id}')]×[/]"
            )
        else:
            self.unread_count = 0
            await self._drain_buffered()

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
        ok, code, suggested_timeout = await self.client.send_message_contact(self.public_key, text)

        input = self.query_one("#input", Input)
        input.value = ""
        # Clicking the button moves focus to it; hand it back so the
        # user can keep typing right after sending.
        input.focus()

        if not ok:
            await self.mount_message(
                Label(f"{text} ⊘", classes="chat_own"),
                ts=time.time(),  # own messages have no sender_timestamp
            )
        elif code is None:
            # Radio did not report an ACK code: nothing to track.
            await self.mount_message(
                Label(text, classes="chat_own"),
                ts=time.time(),
            )
        else:
            await self._mount_own_with_ack(text, code, suggested_timeout)

    @on(Button.Pressed, ".chat_resend")
    async def resend_message(self, event: Button.Pressed) -> None:
        """Resend a message whose ACK timed out."""
        button = event.button
        text = self._resend_texts.get(button.id)
        if text is None:
            return

        row = button.parent
        try:
            status = row.query_one(".chat_status", Label)
        except NoMatches:
            return

        # Back to pending while the resend is in flight.
        button.styles.display = "none"
        status.update("⋯")
        status.remove_class("chat_status_failed")
        status.add_class("chat_status_pending")
        status.tooltip = ""

        ok, code, suggested_timeout = await self.client.send_message_contact(self.public_key, text)
        if not ok or code is None:
            status.update("✗")
            status.remove_class("chat_status_pending")
            status.add_class("chat_status_failed")
            status.tooltip = "Not delivered"
            button.styles.display = "block"
            return

        # Ids stay the same (Textual forbids changing them); cancel the old
        # ACK wait and restart the worker with the fresh ACK code.
        self._cancel_ack_for_button(button.id)
        task = asyncio.create_task(self._ack_worker(code, status.id, button.id, suggested_timeout))
        self._ack_tasks[code] = (task, status.id, button.id)

    def compose(self) -> ComposeResult:

        with HorizontalGroup(id="messages_header"):
            # Saved routing path (out_path etc.) straight from the contact
            # book. Click to edit or reset it — see _reset_path_flow.
            path = Label("direct", id="chat_path", markup=True)
            path.tooltip = "Path — click to edit or reset"
            yield path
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
            delete.tooltip = "Delete contact"
            yield delete
        yield Rule()
        with VerticalScroll(id="messages"):
            yield Label("Waiting for contact messages...", id="placeholder")
        with Horizontal(id="input_row"):
            yield Input(placeholder="Message", id="input", classes="chatinput", compact=True)
            yield Button("Send", id="sendButton")

    async def on_show(self):
        """Tab became visible: mount any messages that arrived while hidden."""
        self.unread_count = 0
        self._refresh_path()
        self.app.query_one(TabbedContent).get_tab(
            self.parent.id
        ).label = f"{self.contact_name}[@click=app.close_tab('{self.parent.id}')]×[/]"

        await self._drain_buffered()

    def on_unmount(self):
        """Tab was closed: remove the client message listener."""
        if self.subscription is not None:
            self.client.remove_contact_message_listener(self.pubkey_prefix, self.subscription)
            self.subscription = None

        if self._path_subscription is not None:
            self.client.remove_contact_update_listener(self.pubkey_prefix, self._path_subscription)
            self._path_subscription = None

        # Cancel pending ACK waits and drop their state in the client.
        for code, (task, _, _) in list(self._ack_tasks.items()):
            task.cancel()
            self.client.discard_ack(code)
        self._ack_tasks.clear()
        self._resend_texts.clear()
