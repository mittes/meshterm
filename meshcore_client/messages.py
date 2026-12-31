import asyncio
import time

from meshcore import EventType

from core.storage import KIND_CHANNEL, KIND_CONTACT, channel_fingerprint
from meshcore_client.errors import log_exception
from meshcore_client.utils import contact_history_prefix, normalize_ack_code

# Upper bound on unread messages kept per conversation while its tab is
# closed/hidden, so an abandoned conversation cannot grow without limit.
MAX_BUFFERED_MESSAGES = 200


class MessageMixin:
    """Inbound message buffering, dispatch and outgoing chat messages."""

    def _buffer_message(self, buffers, key, msg):
        buf = buffers.setdefault(key, [])
        buf.append(msg)
        if len(buf) > MAX_BUFFERED_MESSAGES:
            del buf[:-MAX_BUFFERED_MESSAGES]

    def add_channel_message_listener(self, channel_idx, callback):
        listeners = self._channel_message_listeners.setdefault(channel_idx, [])
        if callback not in listeners:
            listeners.append(callback)
        return callback

    def remove_channel_message_listener(self, channel_idx, callback):
        listeners = self._channel_message_listeners.get(channel_idx)
        if listeners and callback in listeners:
            listeners.remove(callback)

    def add_contact_message_listener(self, pubkey_prefix, callback):
        listeners = self._contact_message_listeners.setdefault(pubkey_prefix, [])
        if callback not in listeners:
            listeners.append(callback)
        return callback

    def remove_contact_message_listener(self, pubkey_prefix, callback):
        listeners = self._contact_message_listeners.get(pubkey_prefix)
        if listeners and callback in listeners:
            listeners.remove(callback)

    async def handle_channel_message(self, event):
        msg = event.payload
        idx = msg["channel_idx"]

        self._buffer_message(self.channels_messages, idx, msg)

        # Persist to history (only when the channel secret is known, so we
        # can key the file by fingerprint instead of channel index).
        if self.store is not None:
            channel = self.channels.get(idx) or {}
            secret = channel.get("channel_secret")
            if secret:
                fp = channel_fingerprint(secret)
                if self.store.history_enabled(KIND_CHANNEL, fp):
                    # Buffer in memory here (cheap); the debounced disk
                    # write runs in a worker thread so fsync can't stutter
                    # the event loop on every incoming message.
                    if self.store.buffer_history(
                        KIND_CHANNEL,
                        fp,
                        [
                            {
                                "ts": msg.get("sender_timestamp"),
                                "dir": "in",
                                "text": msg.get("text", ""),
                                "path_len": msg.get("path_len"),
                                "scope": msg.get("scope"),
                            }
                        ],
                    ):
                        await asyncio.to_thread(self.store.flush_history)

        # Single dispatch point: listeners are chat tabs currently interested
        # in this channel. They mount messages from the buffer in order.
        # Each callback is isolated: a failing listener (e.g. a tab closed
        # while an earlier await was in flight) must not break dispatch to
        # the remaining listeners or escape into the event dispatcher.
        for callback in list(self._channel_message_listeners.get(idx, ())):
            try:
                await callback(msg)
            except Exception as e:
                log_exception("messages.handle_channel_message", e)

    async def handle_contact_message(self, event):
        msg = event.payload

        # CLI responses (txt_type=CLI_DATA) belong to the repeater console,
        # not the chat — otherwise CLI output leaks into the chat view.
        if msg.get("txt_type") == 1:
            return

        prefix = contact_history_prefix(msg.get("pubkey_prefix", ""))

        self._buffer_message(self.contacts_messages, prefix, msg)

        if self.store is not None and self.store.history_enabled(KIND_CONTACT, prefix):
            if self.store.buffer_history(
                KIND_CONTACT,
                prefix,
                [
                    {
                        "ts": msg.get("timestamp"),
                        "dir": "in",
                        "text": msg.get("text", ""),
                    }
                ],
            ):
                await asyncio.to_thread(self.store.flush_history)

        for callback in list(self._contact_message_listeners.get(prefix, ())):
            try:
                await callback(msg)
            except Exception as e:
                log_exception("messages.handle_contact_message", e)

    def pop_channel_messages(self, idx):
        return self.channels_messages.pop(idx, [])

    def pop_contact_messages(self, pubkey_prefix):
        return self.contacts_messages.pop(pubkey_prefix, [])

    async def send_message_channel(self, channel_idx, message, scope=None):
        if self.mc is None or not self.connected:
            return False
        # Send with our own timestamp so the echo counter can compute the
        # same msg_hash the firmware uses on repeater echoes.
        ts = int(time.time())
        # Optional flood scope override for this send. The scope is
        # device-level and persists on the radio until changed, so set it
        # right before sending and reset it right after — otherwise other
        # chats would inherit this channel's scope. Both commands live
        # inside the try so the reset always runs, even if setting the
        # scope itself fails halfway.
        try:
            if scope:
                # Register the name so echoes/relays of this scope get
                # tagged on receipt even before the send-reset runs.
                self.register_scope(scope)
                await self.mc.commands.set_flood_scope(scope)
            result = await self.mc.commands.send_chan_msg(channel_idx, message, timestamp=ts)
        finally:
            if scope:
                try:
                    await self.mc.commands.set_flood_scope(None)
                except Exception as e:
                    # Never mask the original send result with a reset
                    # failure (e.g. the radio dropped mid-send).
                    log_exception("messages.send_message_channel reset scope", e)

        if result.type == EventType.ERROR:
            return False

        self._register_echo_tracker(channel_idx, ts, message)

        if self.store is not None:
            channel = self.channels.get(channel_idx) or {}
            secret = channel.get("channel_secret")
            if secret:
                fp = channel_fingerprint(secret)
                if self.store.history_enabled(KIND_CHANNEL, fp):
                    if self.store.buffer_history(
                        KIND_CHANNEL,
                        fp,
                        [
                            {
                                "ts": ts,
                                "dir": "out",
                                "text": message,
                            }
                        ],
                    ):
                        await asyncio.to_thread(self.store.flush_history)
        return self._echo_msg_hash(ts, message)

    async def send_message_contact(self, public_key, message):
        """Send a direct message.

        Returns (ok, expected_ack_hex, suggested_timeout_ms). expected_ack
        is the code to pass to wait_for_ack(); it is None when sending
        failed or the radio did not report a code.
        """
        if self.mc is None or not self.connected:
            return (False, None, 0)
        result = await self.mc.commands.send_msg(public_key, message)

        if result.type == EventType.ERROR:
            return (False, None, 0)

        expected_ack = None
        suggested_timeout = 0
        payload = result.payload or {}
        raw_ack = payload.get("expected_ack")
        if raw_ack is not None:
            expected_ack = normalize_ack_code(raw_ack)
        suggested_timeout = payload.get("suggested_timeout") or 0

        # Register before returning so an early ACK is caught, not lost.
        self._register_ack(expected_ack)

        if self.store is not None:
            prefix = contact_history_prefix(public_key)
            if self.store.history_enabled(KIND_CONTACT, prefix):
                if self.store.buffer_history(
                    KIND_CONTACT,
                    prefix,
                    [
                        {
                            "ts": int(time.time()),
                            "dir": "out",
                            "text": message,
                        }
                    ],
                ):
                    await asyncio.to_thread(self.store.flush_history)
        return (True, expected_ack, suggested_timeout)
