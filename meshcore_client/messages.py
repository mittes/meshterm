import time

from meshcore import EventType

from storage import KIND_CHANNEL, KIND_CONTACT, channel_fingerprint


class MessageMixin:
    """Inbound message buffering and outgoing chat messages."""

    async def handle_channel_message(self, event):
        msg = event.payload
        idx = msg["channel_idx"]

        if idx not in self.channels_messages:
            self.channels_messages[idx] = []

        self.channels_messages[idx].append(msg)

        # Persist to history (only when the channel secret is known, so we
        # can key the file by fingerprint instead of channel index).
        if self.store is not None:
            channel = self.channels.get(idx) or {}
            secret = channel.get("channel_secret")
            if secret:
                fp = channel_fingerprint(secret)
                if self.store.history_enabled(KIND_CHANNEL, fp):
                    self.store.append_history(
                        KIND_CHANNEL,
                        fp,
                        [
                            {
                                "ts": msg.get("sender_timestamp"),
                                "dir": "in",
                                "text": msg.get("text", ""),
                            }
                        ],
                    )

    async def handle_contact_message(self, event):
        msg = event.payload

        # CLI responses (txt_type=CLI_DATA) belong to the repeater console,
        # not the chat — otherwise CLI output leaks into the chat view.
        if msg.get("txt_type") == 1:
            return

        prefix = msg.get("pubkey_prefix", "")

        if prefix not in self.contacts_messages:
            self.contacts_messages[prefix] = []

        self.contacts_messages[prefix].append(msg)

        if self.store is not None and self.store.history_enabled(KIND_CONTACT, prefix):
            self.store.append_history(
                KIND_CONTACT,
                prefix,
                [
                    {
                        "ts": msg.get("timestamp"),
                        "dir": "in",
                        "text": msg.get("text", ""),
                    }
                ],
            )

    def pop_channel_messages(self, idx):
        return self.channels_messages.pop(idx, [])

    def pop_contact_messages(self, pubkey_prefix):
        return self.contacts_messages.pop(pubkey_prefix, [])

    async def send_message_channel(self,channel_idx,message,scope=None):
        # Send with our own timestamp so the echo counter can compute the
        # same msg_hash the firmware uses on repeater echoes.
        ts = int(time.time())
        # Optional flood scope override for this send. The scope is
        # device-level and persists on the radio until changed, so set it
        # right before sending and reset it right after — otherwise other
        # chats would inherit this channel's scope.
        if scope:
            await self.mc.commands.set_flood_scope(scope)
        try:
            result = await self.mc.commands.send_chan_msg(
                channel_idx, message, timestamp=ts
            )
        finally:
            if scope:
                await self.mc.commands.set_flood_scope(None)

        if result.type == EventType.ERROR:
            return False

        self._register_echo_tracker(channel_idx, ts, message)

        if self.store is not None:
            channel = self.channels.get(channel_idx) or {}
            secret = channel.get("channel_secret")
            if secret:
                fp = channel_fingerprint(secret)
                if self.store.history_enabled(KIND_CHANNEL, fp):
                    self.store.append_history(
                        KIND_CHANNEL,
                        fp,
                        [
                            {
                                "ts": ts,
                                "dir": "out",
                                "text": message,
                            }
                        ],
                    )
        return self._echo_msg_hash(ts, message)

    async def send_message_contact(self,public_key,message):
        """Send a direct message.

        Returns (ok, expected_ack_hex, suggested_timeout_ms). expected_ack
        is the code to pass to wait_for_ack(); it is None when sending
        failed or the radio did not report a code.
        """
        result = await self.mc.commands.send_msg(public_key,message)

        if result.type == EventType.ERROR:
            return (False, None, 0)

        expected_ack = None
        suggested_timeout = 0
        payload = result.payload or {}
        raw_ack = payload.get("expected_ack")
        if raw_ack is not None:
            expected_ack = raw_ack.hex() if isinstance(raw_ack, (bytes, bytearray)) else str(raw_ack)
        suggested_timeout = payload.get("suggested_timeout") or 0

        # Register before returning so an early ACK is caught, not lost.
        self._register_ack(expected_ack)

        if self.store is not None:
            prefix = (public_key or "")[:12].lower()
            if self.store.history_enabled(KIND_CONTACT, prefix):
                self.store.append_history(
                    KIND_CONTACT,
                    prefix,
                    [
                        {
                            "ts": int(time.time()),
                            "dir": "out",
                            "text": message,
                        }
                    ],
                )
        return (True, expected_ack, suggested_timeout)