import random
import time

from meshcore import EventType


class TraceMixin:
    """Route tracing: start a trace and forward results to listeners."""

    # Hash sizes the firmware trace flags can encode (1 << s). The stored
    # contact path uses mode + 1 bytes per hop, but mode 2 (3 bytes) has no
    # flag encoding, so such traces snap down to the next smaller size.
    _TRACE_HASH_SIZES = (1, 2, 4, 8)

    # Upper bound on in-flight trace tags. Results normally arrive within
    # seconds; the bound only prevents unbounded growth if a trace result
    # never comes (e.g. radio dropped it) and the tag is never discarded.
    _TRACE_PENDING_LIMIT = 64

    def add_trace_listener(self, listener):
        if listener not in self._trace_listeners:
            self._trace_listeners.append(listener)

    def remove_trace_listener(self, listener):
        if listener in self._trace_listeners:
            self._trace_listeners.remove(listener)

    def trace_hash_size(self):
        """Bytes per hop identifying a repeater in a trace route.

        Derived from the device's path hash mode (same size as the stored
        contact path), snapped to a size the trace flags can encode.
        """
        mode = getattr(self, "node_hashSize", 0)
        if not isinstance(mode, int) or mode < 0:
            mode = 0
        size = mode + 1
        if size not in self._TRACE_HASH_SIZES:
            size = max(s for s in self._TRACE_HASH_SIZES if s < size)
        return size

    async def send_trace(self, pubkeys):
        """Start a trace route through the given repeater public keys.

        Each hop is identified by a hash prefix of the pubkey, cut to the
        device's path hash size (see trace_hash_size()). Returns
        (ok, tag, suggested_timeout_ms); the tag identifies this trace in
        the matching TRACE_DATA result.
        """
        if self.mc is None or not self.connected:
            return (False, None, 0)

        size = self.trace_hash_size()
        hops = []
        for key in pubkeys:
            key = (key or "").strip()
            if len(key) < size * 2:
                continue
            hops.append(key[: size * 2].lower())
        if not hops:
            return (False, None, 0)

        tag = self._next_trace_tag()
        path = ",".join(hops)

        result = await self.mc.commands.send_trace(tag=tag, path=path)
        if result.type == EventType.ERROR:
            return (False, tag, 0)

        # Only tags registered here are forwarded by handle_trace_event,
        # so stale TRACE_DATA from earlier traces is dropped.
        self._trace_pending[tag] = time.monotonic()
        while len(self._trace_pending) > self._TRACE_PENDING_LIMIT:
            # Insertion order: the first key is the oldest.
            self._trace_pending.pop(next(iter(self._trace_pending)))

        payload = result.payload or {}
        suggested_timeout = payload.get("suggested_timeout") or 0
        return (True, tag, suggested_timeout)

    def _next_trace_tag(self):
        """A random 32-bit tag, guaranteed distinct from in-flight ones."""
        while True:
            tag = random.randint(1, 0xFFFFFFFF)
            if tag not in self._trace_pending:
                return tag

    def handle_trace_event(self, event):
        """Forward a trace result (TRACE_DATA) to registered listeners.

        Payload: {tag, auth, flags, path_len, path: [{hash, snr}, ...,
        {snr}]} where the last entry is our own hop (SNR to us only).

        Results whose tag is not an in-flight trace (already delivered, or
        from a trace we never started) are dropped, so a late listener can
        never receive a stale result.
        """
        result = event.payload
        if not isinstance(result, dict):
            return
        tag = result.get("tag")
        if tag not in self._trace_pending:
            return
        self._trace_pending.pop(tag, None)
        for listener in list(self._trace_listeners):
            listener(tag, result)
