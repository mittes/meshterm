import random

from meshcore import EventType


class TraceMixin:
    """Route tracing: start a trace and forward results to listeners."""

    def add_trace_listener(self, listener):
        if listener not in self._trace_listeners:
            self._trace_listeners.append(listener)

    def remove_trace_listener(self, listener):
        if listener in self._trace_listeners:
            self._trace_listeners.remove(listener)

    async def send_trace(self, pubkeys):
        """Start a trace route through the given repeater public keys.

        Each hop is identified by a 1-byte hash (prefix of the pubkey),
        the firmware default. Returns (ok, tag, suggested_timeout_ms);
        the tag identifies this trace in the matching TRACE_DATA result.
        """
        if self.mc is None or not self.connected:
            return (False, None, 0)

        hops = []
        for key in pubkeys:
            key = (key or "").strip()
            if len(key) < 2:
                continue
            hops.append(key[:2].lower())
        if not hops:
            return (False, None, 0)

        tag = random.randint(1, 0xFFFFFFFF)
        path = ",".join(hops)

        result = await self.mc.commands.send_trace(tag=tag, path=path)
        if result.type == EventType.ERROR:
            return (False, tag, 0)

        payload = result.payload or {}
        suggested_timeout = payload.get("suggested_timeout") or 0
        return (True, tag, suggested_timeout)

    def handle_trace_event(self, event):
        """Forward a trace result (TRACE_DATA) to registered listeners.

        Payload: {tag, auth, flags, path_len, path: [{hash, snr}, ...,
        {snr}]} where the last entry is our own hop (SNR to us only).
        """
        result = event.payload
        if not isinstance(result, dict):
            return
        tag = result.get("tag")
        for listener in list(self._trace_listeners):
            listener(tag, result)