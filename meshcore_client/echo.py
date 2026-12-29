import time
from hashlib import sha256


class EchoMixin:
    """Echo counting for channel (flood) messages.

    The radio gives no repeat info on send, but every repeater echo we
    overhear arrives as RX_LOG_DATA with the same msg_hash the firmware
    computes from (sender_timestamp, text). We send with our own
    timestamp so we can compute that hash up front and count the echoes.
    """

    def add_echo_listener(self, listener):
        if listener not in self._echo_listeners:
            self._echo_listeners.append(listener)

    def remove_echo_listener(self, listener):
        if listener in self._echo_listeners:
            self._echo_listeners.remove(listener)

    def _own_node_name(self):
        """Our node name as the firmware knows it — it prepends
        "{name}: " to every channel message we send."""
        name = (self.node_info or {}).get("name")
        if not name and self.mc is not None:
            info = getattr(self.mc, "self_info", None) or {}
            name = info.get("name")
        return name or ""

    def _echo_msg_hash(self, ts, message):
        """Firmware's channel-message hash: SHA256(timestamp_le + text)[:4],
        little-endian — same as meshcore_parser's msg_hash for RX_LOG_DATA.

        The firmware encrypts "{node_name}: {text}" (sendGroupMessage in
        BaseChatMesh.cpp) and the parser hashes that full string, so the
        prefix must be included here or the hashes never match.
        """
        name = self._own_node_name()
        text = f"{name}: {message}" if name else message
        digest = sha256(ts.to_bytes(4, "little") + text.encode("utf-8")).digest()
        return int.from_bytes(digest[:4], "little")

    def _register_echo_tracker(self, channel_idx, ts, message):
        msg_hash = self._echo_msg_hash(ts, message)
        now = time.time()
        # Keep the buffer small and fresh, dropping the oldest entries.
        self._echo_trackers = {
            h: t for h, t in self._echo_trackers.items()
            if now < t["deadline"]
        }
        self._echo_trackers[msg_hash] = {
            "chan": channel_idx,
            "ts": ts,
            "count": 0,
            "deadline": now + self._echo_deadline_s,
        }
        while len(self._echo_trackers) > self._echo_max_trackers:
            self._echo_trackers.pop(next(iter(self._echo_trackers)))
        return msg_hash

    def handle_rx_log_event(self, event):
        """Count repeater echoes of our own outgoing channel messages.

        RX_LOG_DATA fires for every overheard raw packet; only decrypted
        channel messages (payload_type 0x05 with channel secrets known)
        carry a msg_hash, so that is the cheap filter.
        """
        log_data = event.payload
        if not isinstance(log_data, dict):
            return
        msg_hash = log_data.get("msg_hash")
        if msg_hash is None:
            return

        tracker = self._echo_trackers.get(msg_hash)
        if tracker is None:
            return
        if time.time() >= tracker["deadline"]:
            del self._echo_trackers[msg_hash]
            return

        tracker["count"] += 1
        for listener in list(self._echo_listeners):
            listener(tracker["chan"], msg_hash, tracker["count"])
