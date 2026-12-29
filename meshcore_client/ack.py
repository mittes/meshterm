import asyncio
import time

from meshcore_client.utils import normalize_ack_code


class AckMixin:
    """ACK tracking for direct messages.

    The radio dispatches an ACK event carrying only the 4-byte code
    returned as `expected_ack` by send_msg. Futures are registered
    before send so an ACK that arrives early is buffered instead of
    lost.
    """

    def handle_ack_event(self, event):
        """Route an incoming ACK to the waiter registered for its code.

        ACKs that arrive before wait_for_ack() registers a future are
        buffered briefly so nothing is lost to the race between send_msg
        returning and the caller starting to wait.
        """
        raw = event.attributes.get("code")
        if not raw:
            return
        code = normalize_ack_code(raw)

        future = self._ack_futures.get(code)
        if future is not None and not future.done():
            future.set_result(event)
            return

        # Early ACK: buffer it, keeping the buffer small and fresh.
        now = time.time()
        self._ack_early = {
            c: (e, t) for c, (e, t) in self._ack_early.items()
            if now - t < 60
        }
        self._ack_early[code] = (event, now)
        while len(self._ack_early) > 50:
            self._ack_early.pop(next(iter(self._ack_early)))

    def _register_ack(self, code):
        """Register a future for an expected ACK code (call before waiting).

        If an early ACK for the code is already buffered, no future is
        needed — wait_for_ack() picks the buffered event up first.
        """
        if not code:
            return
        code = normalize_ack_code(code)
        if code in self._ack_early:
            return
        self._ack_futures[code] = asyncio.get_running_loop().create_future()

    async def wait_for_ack(self, code, timeout_s):
        """Wait for the ACK matching code; returns the Event or None on timeout."""
        if not code:
            return None
        code = normalize_ack_code(code)
        early = self._ack_early.pop(code, None)
        if early is not None:
            return early[0]

        future = self._ack_futures.get(code)
        if future is None:
            return None

        try:
            return await asyncio.wait_for(future, timeout_s)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            return None
        finally:
            self._ack_futures.pop(code, None)

    def discard_ack(self, code):
        """Drop any pending state for an ACK code (cleanup on resend/unmount)."""
        if not code:
            return
        code = normalize_ack_code(code)
        future = self._ack_futures.pop(code, None)
        if future is not None and not future.done():
            future.cancel()
        self._ack_early.pop(code, None)
