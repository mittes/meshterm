import asyncio
import logging
import os

from meshcore import EventType, MeshCore

from meshcore_client.errors import log_exception

logger = logging.getLogger("meshterm")

# Safety valve for the message drain after connect: a flooded or buggy
# firmware queue must not be able to keep the connect flow (appstart,
# contacts, channels) waiting forever.
_MAX_DRAIN_MSGS = 500


class ConnectionMixin:
    """Transport-creating, start/stop and the auto-reconnect loop."""

    def add_status_listener(self, callback):
        """Register a sync callback notified as notify(status, message)."""
        if callback not in self._status_listeners:
            self._status_listeners.append(callback)
        return callback

    def remove_status_listener(self, callback):
        if callback in self._status_listeners:
            self._status_listeners.remove(callback)

    def notify(self, status, message):
        # Each listener is isolated: one raising callback (a UI bug, say)
        # must not stop the others from being notified, and must not make
        # the caller mistake a UI failure for a connection failure.
        if self.on_status:
            try:
                self.on_status(status, message)
            except Exception as exc:
                log_exception("connection.notify(on_status)", exc)
        for callback in list(self._status_listeners):
            try:
                callback(status, message)
            except Exception as exc:
                log_exception("connection.notify(listener)", exc)

    def _clear_device_state(self):
        """Drop channel/contact state from the previous radio session.

        Unread message buffers (channels_messages / contacts_messages) are
        intentionally preserved so reconnecting never loses messages.

        ACK/echo tracking state is *not* preserved: those futures and
        trackers belong to the dead session and could otherwise match
        unrelated events in the next one. Pending ACK waiters get None
        via the cancelled futures' error path (wait_for_ack).
        """
        self.channels = {}
        self.contacts = {}

        # Cancel pending ACK futures so waiters wake up instead of hanging
        # until their timeout, and drop stale ACK/echo state.
        for future in self._ack_futures.values():
            if not future.done():
                future.cancel()
        self._ack_futures.clear()
        self._ack_early.clear()
        self._echo_trackers.clear()

    @staticmethod
    def _extract_hash_mode(result):
        """Normalise get_path_hash_mode() to a plain int."""
        payload = getattr(result, "payload", result)
        if isinstance(payload, dict):
            payload = payload.get("path_hash_mode", 0)
        return payload if isinstance(payload, int) else 0

    async def _create_connection(self):
        """Create the MeshCore instance for the configured transport."""
        # only_error=True: meshcore's own logger stays at ERROR level so it
        # never floods the log with per-packet debug output. Our own
        # diagnostics go through the "meshterm" logger instead. Under
        # MESHTERM_DEBUG the library's DEBUG log (raw received frames) is
        # wanted, so leave the level alone and let main.py's logging
        # setup decide.
        only_error = not os.environ.get("MESHTERM_DEBUG")
        if self.transport == "tcp":
            return await MeshCore.create_tcp(self.host, self.tcp_port, only_error=only_error)
        if self.transport == "ble":
            return await MeshCore.create_ble(
                address=self.bt_address,
                pin=self.bt_pin,
                only_error=only_error,
            )
        return await MeshCore.create_serial(self.port, only_error=only_error)

    async def start(self):
        if self.running:
            return

        self.running = True
        self.task = asyncio.create_task(self.connection_loop())

    async def connection_loop(self):

        loop = asyncio.get_running_loop()

        while self.running:

            # Connect if disconnected
            if self.mc is None:

                self.notify("connecting", "Connecting...")

                try:
                    self.mc = await self._create_connection()

                    self.mc.subscribe(
                        EventType.DISCONNECTED,
                        self.handle_disconnect
                    )

                    self.mc.subscribe(
                        EventType.CHANNEL_MSG_RECV,
                        self.handle_channel_message
                    )

                    self.mc.subscribe(
                        EventType.CONTACT_MSG_RECV,
                        self.handle_contact_message
                    )

                    self.mc.subscribe(
                        EventType.ACK,
                        self.handle_ack_event
                    )

                    self.mc.subscribe(
                        EventType.RX_LOG_DATA,
                        self.handle_rx_log_event
                    )

                    self.mc.subscribe(
                        EventType.TRACE_DATA,
                        self.handle_trace_event
                    )

                    # Needed so RX_LOG_DATA carries decrypted channel
                    # messages (message/msg_hash/sender_timestamp), which
                    # the echo counter matches against.
                    self.mc.set_decrypt_channel_logs(True)

                    await self.mc.start_auto_message_fetching()

                    # Drain whatever the firmware queued while we were
                    # connecting. Bounded so a stuck/flooded queue cannot
                    # livelock the connect flow — on the cap we warn and
                    # continue with appstart etc. anyway.
                    drained = 0
                    while drained < _MAX_DRAIN_MSGS:
                        res = await self.mc.commands.get_msg()
                        if res.type in (EventType.NO_MORE_MSGS, EventType.ERROR):
                            break
                        drained += 1
                    else:
                        logger.warning(
                            "message drain hit the %d-message cap; "
                            "continuing with connect anyway",
                            _MAX_DRAIN_MSGS,
                        )

                    result = await self.mc.commands.send_appstart()
                    if result.type == EventType.ERROR:
                        # APP_STARTVENT is what puts the radio on-air;
                        # without it everything below would talk to a
                        # dead stack. Fail the connect so the loop
                        # tears the transport down and retries.
                        raise RuntimeError(f"send_appstart failed: {result.payload}")
                    self.node_info = result.payload or {}

                    await self.query_device_info()

                    node_bat = await self.mc.commands.get_bat()
                    if node_bat.type != EventType.ERROR:
                        self.node_bat = node_bat.payload

                    node_hashSize = await self.mc.commands.get_path_hash_mode()
                    # meshcore 2.3.23 returns the mode directly as an
                    # int, but the helper may return an Event or a
                    # payload dict on other versions. trace_hash_size()
                    # needs an int, so normalise defensively.
                    self.node_hashSize = self._extract_hash_mode(node_hashSize)

                    await self.load_contacts()
                    await self.load_channels()

                    self.connected = True
                    self.disconnected_event = False

                    self.notify("connected", "Radio connected")

                    next_heartbeat = (
                        loop.time() + self.heartbeat_interval
                    )

                except Exception as e:
                    log_exception("connection.ConnectionMixin.connection_loop", e)

                    # A step after _create_connection() may have failed
                    # (appstart, contacts, ...). Close the half-open
                    # connection, otherwise the port stays occupied and
                    # every retry fails until it is released.
                    old_connection = self.mc

                    self.mc = None
                    self.connected = False
                    self._clear_device_state()

                    self.notify("disconnected", f"Connect failed: {e}")

                    if old_connection:
                        try:
                            await old_connection.disconnect()
                        except Exception as exc:
                            log_exception("connection.ConnectionMixin.connection_loop", exc)

                    await asyncio.sleep(self.retry_interval)
                    continue

            try:
                await asyncio.sleep(1)

                mc = self.mc

                if mc is None:
                    continue

                # Check connection state
                if self.disconnected_event or not mc.is_connected:
                    raise ConnectionError("Radio disconnected")

                # Heartbeat timer
                if loop.time() >= next_heartbeat:

                    self.notify("checking", "Checking radio...")

                    # Send heartbeat and wait for response
                    result = await asyncio.wait_for(
                        mc.commands.get_bat(),
                        timeout=self.heartbeat_timeout
                    )

                    # Check heartbeat response
                    if result.type == EventType.ERROR:
                        raise ConnectionError(
                            f"Heartbeat failed: {result.payload}"
                        )

                    if self.disconnected_event or not mc.is_connected:
                        raise ConnectionError("Radio disconnected")

                    self.notify("connected", "Radio OK - Heartbeat OK")
                    self.node_bat = result.payload

                    next_heartbeat = (
                        loop.time() + self.heartbeat_interval
                    )

            except asyncio.CancelledError:
                raise

            except Exception as e:
                log_exception("connection.ConnectionMixin.connection_loop", e)

                old_connection = self.mc

                self.mc = None
                self.connected = False
                self.disconnected_event = False
                self._clear_device_state()

                self.notify("disconnected", str(e))

                if old_connection:
                    try:
                        await old_connection.disconnect()
                    except Exception as exc:
                        log_exception("connection.ConnectionMixin.connection_loop", exc)
                        pass

                await asyncio.sleep(self.retry_interval)

    async def handle_disconnect(self, event):
        self.disconnected_event = True

    async def disconnect(self,shutdown=False):

        self.running = False

        if self.task:
            self.task.cancel()

            try:
                await self.task
            except asyncio.CancelledError:
                pass

            self.task = None

        if self.mc:
            try:
                await self.mc.disconnect()
            except Exception as exc:
                log_exception("connection.ConnectionMixin.disconnect", exc)
                pass

        self.mc = None
        self.connected = False
        self._clear_device_state()
        if not shutdown:
            self.notify("disconnected", "Manual disconnect")
