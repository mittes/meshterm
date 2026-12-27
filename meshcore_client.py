
import asyncio
import logging
import os
import random
import time
from hashlib import sha256
from meshcore import MeshCore, EventType
from meshcore.packets import AdvType

from storage import KIND_CHANNEL, KIND_CONTACT, channel_fingerprint


def format_contact_path(contact):
    """En rad som beskriver en kontakts sparade routing-path.

    Path-fälten (out_path/out_path_len/out_path_hash_mode) finns direkt
    i kontaktordboken från meshcore_py. out_path_len == -1 betyder
    flood (ingen path). Returnerar en txt-sträng att visa i UI:t, t.ex.
    "flood (ingen path)" eller "2 hops (ab12cd34)".
    """
    if not contact:
        return "?"
    hops = contact.get("out_path_len", -1)
    if hops == -1:
        return "(Flood)"
    if hops == 0:
        return "(Direkt)"
    mode = contact.get("out_path_hash_mode", 0)
    path = contact.get("out_path") or ""
    # Varje hopp är path-hash_mode+1 bytes = 2*(mode+1) hex-tecken.
    size = 2 * (mode + 1)
    hashes = [path[i : i + size] for i in range(0, min(len(path), hops * size), size)]
    plural = "hop" if hops != 1 else "hops"
    detail = ", ".join(hashes) if hashes else ""
    if detail:
        return f"({hops} {plural} ({detail}))"
    return f"({hops} {plural})"

logger = logging.getLogger("meshterm")


class MeshCoreClient:

    def __init__(
        self,
        port="/dev/ttyACM0",
        retry_interval=5,
        heartbeat_interval=30,
        heartbeat_timeout=10,
        store=None,
        transport="serial",
        host="",
        tcp_port=4000,
        bt_address=None,
        bt_pin=None,
    ):
        self.port = port
        self.retry_interval = retry_interval
        self.heartbeat_interval = heartbeat_interval
        self.heartbeat_timeout = heartbeat_timeout

        # Transport: "serial" (USB/UART), "tcp" (WiFi serial bridge) or
        # "ble" (Bluetooth Low Energy). Only the connect step differs;
        # everything above the transport is identical.
        self.transport = transport
        self.host = host
        self.tcp_port = tcp_port
        self.bt_address = bt_address
        self.bt_pin = bt_pin

        self.mc = None
        self.running = False
        self.connected = False
        self.disconnected_event = False

        self.on_status = None
        self.task = None

        self.node_info      = {}
        self.node_bat       = {}
        self.node_hashSize  = {}
        self.device_info    = {}

        self.contacts = {}
        self.channels = {}

        self.channels_messages = {}
        self.contacts_messages = {}

        # In-memory-only repeater passwords (never written to disk),
        # key: repeater's public key -> value: password
        self.remembered_passwords = {}

        # Persistence layer (favorites, message history); None when unused
        self.store = store

        # Serializes CLI commands toward repeaters: the protocols have no
        # request-id, so at most one command may be "in flight" at a time
        # — otherwise replies get mixed up between callers.
        self._cli_lock = asyncio.Lock()

        # ACK tracking for direct messages: the radio dispatches an ACK
        # event carrying only the 4-byte code returned as `expected_ack`
        # by send_msg. Futures are registered before send so an ACK that
        # arrives early is buffered instead of lost.
        self._ack_futures = {}   # code -> asyncio.Future
        self._ack_early = {}     # code -> (event, received_at) for early ACKs

        # Echo tracking for channel (flood) messages: the radio gives no
        # repeat info on send, but every repeater echo we overhear arrives
        # as RX_LOG_DATA with the same msg_hash the firmware computes from
        # (sender_timestamp, text). We send with our own timestamp so we
        # can compute that hash up front and count the echoes.
        # msg_hash -> {"chan": idx, "ts": int, "count": int, "deadline": float}
        self._echo_trackers = {}
        self._echo_deadline_s = 120   # stop counting this long after send
        self._echo_max_trackers = 50
        # Listeners: (channel_idx, msg_hash, count) -> None. A list because
        # several channel tabs may be open at the same time.
        self._echo_listeners = []

        # Trace results arrive as TRACE_DATA events, matched to the trace we
        # started by tag. Only the last repeater in the path sends the trace
        # back to us, so no event means the path died somewhere (usually the
        # last repeater out of range) — the UI handles that with a timeout.
        # Listeners: (tag, result_dict) -> None.
        self._trace_listeners = []

    def add_echo_listener(self, listener):
        if listener not in self._echo_listeners:
            self._echo_listeners.append(listener)

    def remove_echo_listener(self, listener):
        if listener in self._echo_listeners:
            self._echo_listeners.remove(listener)

    def add_trace_listener(self, listener):
        if listener not in self._trace_listeners:
            self._trace_listeners.append(listener)

    def remove_trace_listener(self, listener):
        if listener in self._trace_listeners:
            self._trace_listeners.remove(listener)

    def notify(self, status, message):
        if self.on_status:
            self.on_status(status, message)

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

                    while True:
                        res = await self.mc.commands.get_msg()
                        if res.type in (EventType.NO_MORE_MSGS, EventType.ERROR):
                            break
                        
                    result = await self.mc.commands.send_appstart()
                    self.node_info = result.payload

                    await self.query_device_info()

                    node_bat = await self.mc.commands.get_bat()
                    self.node_bat = node_bat.payload

                    node_hashSize = await self.mc.commands.get_path_hash_mode()
                    self.node_hashSize = node_hashSize

                    await self.load_contacts()
                    await self.load_channels()

                    self.connected = True
                    self.disconnected_event = False

                    self.notify("connected", "Radio connected")

                    next_heartbeat = (
                        loop.time() + self.heartbeat_interval
                    )

                except Exception as e:

                    self.mc = None
                    self.connected = False

                    self.notify("disconnected", f"Connect failed: {e}")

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

                old_connection = self.mc

                self.mc = None
                self.connected = False
                self.disconnected_event = False

                self.notify("disconnected", str(e))

                if old_connection:
                    try:
                        await old_connection.disconnect()
                    except Exception:
                        pass

                await asyncio.sleep(self.retry_interval)

    async def handle_disconnect(self, event):
        self.disconnected_event = True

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
            except Exception:
                pass

        self.mc = None
        self.connected = False
        if not shutdown:
            self.notify("disconnected", "Manual disconnect")

    async def query_device_info(self):
        """Query the device for its info (CMD 0x16 0x03) and store it.

        The payload contains firmware version, max_contacts, max_channels,
        model, etc. (fields depend on firmware version).
        """
        if self.mc is None:
            return False

        try:
            result = await self.mc.commands.send_device_query()
        except Exception:
            return False

        if result.type == EventType.DEVICE_INFO:
            self.device_info = result.payload or {}
            return True

        return False

    @property
    def max_channels(self):
        """Number of channel slots the device supports (8 if unknown)."""
        return self.device_info.get("max_channels", 8)

    async def load_contacts(self):
        if self.mc is not None:
            result = await self.mc.commands.get_contacts()
            if result.type == EventType.ERROR:
                print(f"Error getting contacts: {result.payload}")
            else:
                self.contacts = result.payload or {}

    async def load_channels(self):
        if self.mc is not None:
            for idx in range(self.max_channels):
                res = await self.mc.commands.get_channel(idx)

                if res.type == EventType.ERROR:
                    break
                if res.payload.get("channel_name") == "":
                    # Empty slot (e.g. a deleted channel): keep scanning,
                    # later slots may still be in use.
                    continue

                self.channels[idx] = res.payload

    async def get_channel_name_by_idx(self, channel):
        if self.mc is None:
            return "Unknown"

        result = await self.mc.commands.get_channel(channel)

        if result.type == EventType.ERROR:
            return "Unknown"

        return result.payload.get("channel_name", "Unknown")

    def contact_name(self, public_key):
        """Synchronous name lookup: own node -> contact book.

        Works with both full keys and prefixes (prefix matching).
        Returns None if the node is not found — the caller can then fall
        back to the key. Used by the repeater dashboard's renderers, which
        are synchronous.
        """
        if not public_key:
            return None

        # The own key is not in the contact book (the node is not its own
        # contact) — it lives in node_info from SELF_INFO/appstart.
        # Callers may pass a prefix (ACL: 12 chars, neighbors: 8),
        # so we match with own_key.startswith(received).
        own_key = (self.node_info or {}).get("public_key") or ""
        if own_key and own_key.lower().startswith(public_key.lower()):
            return (self.node_info or {}).get("name") or None

        if self.mc is not None:
            contact = self.mc.get_contact_by_key_prefix(public_key)
            if contact:
                return contact.get("adv_name") or None
        return None

    async def get_contact_name_by_pub(self, public_key):
        name = self.contact_name(public_key)
        return name if name else "Unknown"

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

    def handle_ack_event(self, event):
        """Route an incoming ACK to the waiter registered for its code.

        ACKs that arrive before wait_for_ack() registers a future are
        buffered briefly so nothing is lost to the race between send_msg
        returning and the caller starting to wait.
        """
        code = event.attributes.get("code")
        if not code:
            return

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
        if not code or code in self._ack_early:
            return
        self._ack_futures[code] = asyncio.get_running_loop().create_future()

    async def wait_for_ack(self, code, timeout_s):
        """Wait for the ACK matching code; returns the Event or None on timeout."""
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
        future = self._ack_futures.pop(code, None)
        if future is not None and not future.done():
            future.cancel()
        self._ack_early.pop(code, None)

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

    async def send_advert(self, flood=False):
        """Broadcast this node's advertisement.

        flood=False sends a zero-hop advert (reaches direct neighbours),
        flood=True floods it across the mesh. Returns True on success.
        """
        if self.mc is None or not self.connected:
            return False
        result = await self.mc.commands.send_advert(flood=flood)
        return result.type != EventType.ERROR

    async def add_channel(self, idx, name, secret):
        """Write a channel to the device via set_channel (CMD 0x20).
        """
        if self.mc is None or not self.connected:
            return False

        if secret is not None and isinstance(secret, str):
            secret = secret.encode("utf-8")

        try:
            res = await self.mc.commands.set_channel(idx, name, secret)
            if res.type == EventType.ERROR:
                return False
        except Exception:
            return False

        await self.load_channels()
        return True

    async def delete_channel(self, idx):
        """Delete a channel from the device.

        The companion protocol has no dedicated delete command: the
        firmware treats a channel with an empty name as deleted — the
        same convention load_channels uses to detect free slots
        (channel_name == ""). The secret is irrelevant in that case,
        zero bytes are sent explicitly to skip the library's
        auto-hash.

        Channel 0 is the firmware's built-in Public channel and cannot
        be deleted; the call is refused there.
        """
        if idx == 0:
            return False

        if self.mc is None or not self.connected:
            return False

        try:
            res = await self.mc.commands.set_channel(idx, "", b"\x00" * 16)
            if res.type == EventType.ERROR:
                return False
        except Exception:
            return False

        # Drop the slot from the in-memory state as well; a full
        # load_channels() would stop at the now-empty slot and leave
        # the stale entry behind.
        self.channels.pop(idx, None)
        self.channels_messages.pop(idx, None)
        return True

    async def add_contact(self, public_key_hex, name, contact_type=1):
        """Write a contact to the device via update_contact (CMD 0x09).

        The record is a manual contact with no path and no advertisement
        data. ``contact_type`` is the MeshCore contact type number
        (1 = CLI, 2 = REP, 3 = ROOM).
        """
        if self.mc is None or not self.connected:
            return False

        contact = {
            "public_key": public_key_hex,
            "type": contact_type,
            "flags": 0,
            "out_path": "",
            "out_path_len": -1,
            "out_path_hash_mode": 0,
            "adv_name": name,
            "last_advert": 0,
            "adv_lat": 0.0,
            "adv_lon": 0.0,
        }

        # Some firmwares reject manual contact adds unless this setting
        # is enabled; ignore failures (older firmware may not know it).
        try:
            await self.mc.commands.set_manual_add_contacts(True)
        except Exception:
            pass

        try:
            res = await self.mc.commands.update_contact(contact)
            if res.type == EventType.ERROR:
                return False
        except Exception:
            return False

        await self.load_contacts()
        return True

    async def delete_contact(self, public_key_hex):
        """Delete a contact (or repeater) from the device contact book.

        ``public_key_hex`` is the full 32-byte key in hex. The firmware
        command needs the full key, so the contact is looked up in the
        in-memory book by its 12-char prefix. Repeaters are contacts
        too, so the same call removes them.
        """
        if self.mc is None or not self.connected:
            return False

        prefix = public_key_hex[:12].lower()
        contact = None
        for c in self.contacts.values():
            if (c.get("public_key") or "")[:12].lower() == prefix:
                contact = c
                break
        if contact is None:
            return False

        try:
            res = await self.mc.commands.remove_contact(
                bytes.fromhex(contact.get("public_key"))
            )
            if res.type == EventType.ERROR:
                return False
        except Exception:
            return False

        # Drop buffered messages for the contact and reload the book so
        # the device stays the source of truth.
        self.contacts_messages.pop(prefix, None)
        await self.load_contacts()
        return True

    async def save_radio_settings(self, name, freq, bw, sf, cr, tx_power):
        if self.mc is None or not self.connected:
            return False

        try:
            res = await self.mc.commands.set_radio(freq, bw, sf, cr)
            if res.type == EventType.ERROR:
                return False

            res = await self.mc.commands.set_tx_power(tx_power)
            if res.type == EventType.ERROR:
                return False

            res = await self.mc.commands.set_name(name)
            if res.type == EventType.ERROR:
                return False
        except Exception:
            return False

        self.node_info.update({
            "name": name,
            "radio_freq": freq,
            "radio_bw": bw,
            "radio_sf": sf,
            "radio_cr": cr,
            "tx_power": tx_power,
        })
        return True

    @staticmethod
    def _cli_reply_is_error(text):
        """True when a CLI reply means the command was rejected or unknown."""
        if not text:
            return False
        low = text.strip().lower()
        return (
            low.startswith("unknown command")
            or low.startswith("unknown config")
            or low.startswith("??:")
            or low.startswith("error")
            or low.startswith("err:")
            or low.startswith("(err")
        )

    @staticmethod
    def _cli_value_from(text):
        """Extract 'value' from a firmware '> value' CLI reply."""
        if not text:
            return None
        # Companion CLI can reflect a two-character 'xx|' request prefix.
        if len(text) > 3 and text[2] == "|":
            text = text[3:].strip()
        if not text.startswith(">"):
            return None
        return text[1:].strip() or None

    async def _cli_reply(self, cmd):
        """Run a firmware CLI command and return its raw reply text.

        Returns None on error, timeout or offline. Local companion CLI
        replies are near-instant; the short timeout keeps the UI responsive
        on firmware that does not implement CMD_RUN_CLI_COMMAND at all.
        """
        if self.mc is None or not self.connected:
            return None
        try:
            res = await asyncio.wait_for(
                self.mc.commands.run_cli_command(cmd), timeout=3.0
            )
            if res.type == EventType.ERROR:
                return None
            text = (res.payload or {}).get("text", "")
        except Exception:
            return None
        text = str(text).strip()
        # Companion CLI reflects a two-character 'xx|' request prefix.
        if len(text) > 3 and text[2] == "|":
            text = text[3:].strip()
        return text or None

    async def _run_cli(self, cmd):
        """Run a firmware CLI command. Only a CLI_REPLY counts as success -
        the firmware answers plain commands with OK, but run_cli_command
        specifically waits for the CLI reply packet. Error/unknown replies
        still arrive as CLI_REPLY, so check the text as well."""
        text = await self._cli_reply(cmd)
        if text is None or self._cli_reply_is_error(text):
            return False
        return True

    async def _get_cli_value(self, cmd):
        """Run a firmware CLI 'get ...' command and return the reply value.

        The firmware answers supported 'get ...' commands with '> value';
        unknown commands answer 'Unknown command' or '??: ...' (or 'unknown
        config: ...' on older firmware), which are treated as no value.
        Returns None on error, timeout or offline.
        """
        return self._cli_value_from(await self._cli_reply(cmd))

    async def get_current_settings(self):
        """Read the radio's current values for the Settings screen fields.

        Returns a dict with any of:
            path_hash        int  0-2 (device query payload)
            flood_scope      str       (empty/absent when no scope is set)
            advert_loc_share bool      (CLI 'get advert.loc')
            lat / lon        float     (CLI 'get lat' / 'get lon')
        Values the radio cannot report are simply absent, so callers can
        keep their 'empty = unchanged' semantics.
        """
        out = {}
        if self.mc is None or not self.connected:
            return out

        # Path hash size comes from the device query payload.
        try:
            out["path_hash"] = await self.mc.commands.get_path_hash_mode()
        except Exception:
            pass

        # Default flood scope: an empty payload means no scope is set.
        try:
            res = await self.mc.commands.get_default_flood_scope()
            if res.type != EventType.ERROR:
                scope = (res.payload or {}).get("scope_name") or ""
                if scope:
                    out["flood_scope"] = scope
        except Exception:
            pass

        # The rest are firmware CLI 'get' commands replying '> value'.
        v = await self._get_cli_value("get advert.loc")
        if v is not None:
            out["advert_loc_share"] = v.lower() == "share"

        # Stored coordinates; 0/0 means the radio has no position set.
        lat = await self._get_cli_value("get lat")
        lon = await self._get_cli_value("get lon")
        try:
            lat_f, lon_f = float(lat), float(lon)
        except (TypeError, ValueError):
            lat_f = lon_f = None
        if lat_f is not None and not (lat_f == 0 and lon_f == 0):
            out["lat"] = lat_f
            out["lon"] = lon_f

        return out

    async def set_position(self, lat, lon):
        """Set the node's manual coordinates in degrees."""
        if self.mc is None or not self.connected:
            return False
        try:
            res = await self.mc.commands.set_coords(lat, lon)
            if res.type == EventType.ERROR:
                return False
        except Exception:
            return False
        return True

    async def sync_position_from_gps(self):
        """Ask the firmware to adopt the current GPS fix as node location."""
        return await self._run_cli("gps setloc")

    async def set_advert_location(self, share):
        """Share (1) or hide (0) the stored location in adverts."""
        if self.mc is None or not self.connected:
            return False
        try:
            res = await self.mc.commands.set_advert_loc_policy(1 if share else 0)
            if res.type == EventType.ERROR:
                return False
        except Exception:
            return False
        return True

    async def set_path_hash_mode(self, mode):
        """Path hash size: 0 = 1 byte, 1 = 2 bytes, 2 = 3 bytes."""
        if self.mc is None or not self.connected:
            return False
        try:
            res = await self.mc.commands.set_path_hash_mode(mode)
            if res.type == EventType.ERROR:
                return False
        except Exception:
            return False
        return True

    async def reset_contact_path(self, public_key):
        """Clears a contact's saved routing path on the device (CMD 0x0d).

        The radio then floods messages to the contact again instead of
        using a possibly stale path (e.g. one saved by another app).
        The local contact dict is updated by meshcore_py itself.
        """
        if self.mc is None or not self.connected:
            return False
        try:
            key = bytes.fromhex(public_key)
            if len(key) < 32:
                # reset_path needs the full 32-byte key; resolve it via
                # the contact book when the caller only has a prefix.
                contact = self.mc.get_contact_by_key_prefix(public_key)
                if contact:
                    key = bytes.fromhex(contact.get("public_key", ""))
            if len(key) < 32:
                return False
            res = await self.mc.commands.reset_path(key)
            if res.type == EventType.ERROR:
                return False
        except Exception:
            return False
        return True

    async def set_default_flood_scope(self, scope):
        """Default region scope for adverts/messages. None resets it."""
        if self.mc is None or not self.connected:
            return False
        try:
            res = await self.mc.commands.set_default_flood_scope(scope or None)
            if res.type == EventType.ERROR:
                return False
        except Exception:
            return False
        return True

    async def set_private_key(self, key_hex):
        if self.mc is None or not self.connected:
            return False

        try:
            # The firmware's import (CMD 0x18) requires 64 bytes in the
            # orlp/ed25519 expanded format: clamped scalar + signing prefix
            # taken from SHA-512(seed)
            key = bytes.fromhex(key_hex)
            if len(key) != 64:
                return False
            res = await self.mc.commands.import_private_key(key)
            if res.type == EventType.ERROR:
                return False
        except Exception:
            return False

        try:
            # Fire-and-forget: the device may stop responding right after reboot
            await self.mc.commands.reboot()
        except Exception:
            pass

        return True

    async def export_private_key(self):
        """Returns the device's private key as 128 hex characters (64 bytes,
        orlp/ed25519 expanded format), or None if the export fails
        or is disabled in the firmware."""
        if self.mc is None or not self.connected:
            return None

        try:
            res = await self.mc.commands.export_private_key()
            if res.type == EventType.PRIVATE_KEY:
                return res.payload["private_key"].hex()
        except Exception:
            pass

        return None

    # ---------- Repeater login and dashboard data ----------

    async def login_repeater(self, public_key, password="", timeout=30):
        """Logs in to a remote repeater (LOGIN_REQ 0x1a).

        Empty password = guest/ACL login: the firmware only accepts it if
        our public key is already in the repeater's ACL, otherwise it stays
        silent. A wrong password usually results in silence (timeout) rather
        than an explicit LOGIN_FAILED.

        Subscribes to LOGIN_SUCCESS/LOGIN_FAILED before send_login and
        filters on the pubkey prefix (older firmware sends no prefix, in
        which case the event is accepted conditionally).

        Returns:
            (ok, payload) — payload is the LOGIN_SUCCESS payload with
            "permissions" (raw permission byte) on success, otherwise None.
        """
        if self.mc is None or not self.connected:
            logger.warning(
                "login: aborting, not connected (mc=%s, connected=%s)",
                self.mc is not None, self.connected,
            )
            return False, None

        logger.info(
            "login: sending LOGIN_REQ to %s… (password: %s)",
            str(public_key)[:12], "set" if password else "empty (guest/ACL)",
        )

        received = asyncio.Event()
        box = {}

        async def on_login_event(event):
            prefix = (
                event.attributes.get("pubkey_prefix")
                or (event.payload or {}).get("pubkey_prefix")
                or ""
            )
            logger.info("login: got %s (pubkey_prefix=%r)", event.type, prefix)
            if not prefix or prefix.lower() == public_key[:12].lower():
                box["event"] = event
                received.set()
            else:
                logger.info(
                    "login: ignoring %s — prefix does not match %s…",
                    event.type, str(public_key)[:12],
                )

        # Some firmware revisions answer logins with a binary response
        # instead of LOGIN_SUCCESS/LOGIN_FAILED. Subscribe so we can see
        # (and log) those too — they would otherwise be silently dropped.
        binary_seen = []

        def on_binary(event):
            payload = event.payload or {}
            binary_seen.append(payload)
            logger.info(
                "login: got BINARY_RESPONSE tag=%s data=%s",
                payload.get("tag"), payload.get("data"),
            )

        sub_success = self.mc.subscribe(EventType.LOGIN_SUCCESS, on_login_event)
        sub_failed = self.mc.subscribe(EventType.LOGIN_FAILED, on_login_event)
        sub_binary = self.mc.subscribe(EventType.BINARY_RESPONSE, on_binary)
        try:
            res = await self.mc.commands.send_login(public_key, password)
            logger.info("login: send_login ack -> %s %s", res.type, res.payload)
            if res.type == EventType.ERROR:
                logger.warning("login: send_login failed: %s", res.payload)
                return False, None

            # The firmware's suggested_timeout is in ms (×800 units); fallback
            # 15 s, everything capped by the timeout parameter
            suggested = (res.payload or {}).get("suggested_timeout", 0)
            wait = suggested / 800 if suggested else 15.0
            wait = min(wait, timeout)
            logger.info("login: waiting up to %.1f s for the repeater's answer", wait)

            try:
                await asyncio.wait_for(received.wait(), timeout=wait)
            except asyncio.TimeoutError:
                logger.warning(
                    "login: no LOGIN_SUCCESS/LOGIN_FAILED within %.1f s — "
                    "the repeater stayed silent (wrong password, key not in "
                    "its ACL, or no route back to this client)", wait,
                )
                return False, None

            event = box["event"]
            if event.type == EventType.LOGIN_FAILED:
                logger.warning("login: repeater answered LOGIN_FAILED")
                return False, None

            logger.info("login: success, payload=%s", event.payload)
            return True, dict(event.payload or {})
        except Exception:
            logger.exception("login: unexpected error")
            return False, None
        finally:
            if self.mc is not None:
                self.mc.unsubscribe(sub_success)
                self.mc.unsubscribe(sub_failed)
                self.mc.unsubscribe(sub_binary)

    async def logout_repeater(self, public_key):
        """Fire-and-forget logout (LOGOUT_REQ 0x1d) toward a repeater."""
        if self.mc is None or not self.connected:
            return

        try:
            await self.mc.commands.send_logout(public_key)
        except Exception:
            pass

    async def repeater_status(self, public_key):
        """Node info (REQ_STATUS): uptime, battery, noise, RX/TX counters, etc."""
        if self.mc is None or not self.connected:
            return None
        try:
            return await self.mc.commands.req_status_sync(public_key)
        except Exception:
            return None

    async def repeater_telemetry(self, public_key):
        """Current LPP readings (REQ_TELEMETRY)."""
        if self.mc is None or not self.connected:
            return None
        try:
            return await self.mc.commands.req_telemetry_sync(public_key)
        except Exception:
            return None

    async def repeater_acl(self, public_key):
        """The repeater's ACL list (REQ_ACL): [{key, perm}, ...]."""
        if self.mc is None or not self.connected:
            return None
        try:
            return await self.mc.commands.req_acl_sync(public_key)
        except Exception:
            return None

    async def repeater_regions(self, public_key):
        """Allowed regions (anonymous request, requires no login)."""
        if self.mc is None or not self.connected:
            return None
        try:
            return await self.mc.commands.req_regions_sync(public_key)
        except Exception:
            return None

    async def repeater_neighbours(self, public_key):
        """The repeater's neighbours (REQ_NEIGHBOURS)."""
        if self.mc is None or not self.connected:
            return None
        try:
            return await self.mc.commands.req_neighbours_sync(public_key)
        except Exception:
            return None

    async def repeater_owner_info(self, public_key):
        """Firmware version, name and owner (REQ_OWNER_INFO, requires login
        and firmware ver. level 2+)."""
        if self.mc is None or not self.connected:
            return None
        try:
            return await self.mc.commands.req_owner_info_sync(public_key)
        except Exception:
            return None

    async def repeater_cli(self, public_key, command, timeout=30):
        """Sends a CLI command to a repeater and waits for the reply.

        MeshCore's remote CLI: the command is sent as a DM with
        txt_type=CLI_DATA (1); the repeater runs it in its CommonCLI and
        replies with a single DM with txt_type=CLI_DATA. The protocol has
        no request-id — correlation happens on the sender's pubkey prefix,
        so the commands are serialized (_cli_lock): one at a time. Without
        a valid login (ACL) the repeater silently drops commands → timeout.

        Returns:
            The reply text (str), or None on timeout/error/offline.
        """
        if self.mc is None or not self.connected:
            return None

        prefix = public_key[:12].lower()
        received = asyncio.Event()
        box = {}

        async def on_reply(event):
            msg = event.payload or {}
            if msg.get("txt_type") != 1:  # CLI_DATA
                return
            if (msg.get("pubkey_prefix") or "").lower() != prefix:
                return
            box["text"] = msg.get("text", "")
            received.set()

        async with self._cli_lock:
            # Subscribe inside the lock: a subscription taken before another
            # in-progress command would catch that command's reply as its own.
            sub = self.mc.subscribe(EventType.CONTACT_MSG_RECV, on_reply)
            try:
                res = await self.mc.commands.send_cmd(
                    public_key, command, dst_type=AdvType.REPEATER.value
                )
                if res.type == EventType.ERROR:
                    return None

                # The firmware's suggested_timeout is in ms (×800 units);
                # fallback 15 s, everything capped by the timeout parameter
                suggested = (res.payload or {}).get("suggested_timeout", 0)
                wait = suggested / 800 if suggested else 15.0
                wait = min(wait, timeout)

                try:
                    await asyncio.wait_for(received.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    return None

                return box.get("text")
            except Exception:
                return None
            finally:
                if self.mc is not None:
                    self.mc.unsubscribe(sub)