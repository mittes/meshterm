import asyncio

from . import cli
from .ack import AckMixin
from .connection import ConnectionMixin
from .device import DeviceMixin
from .echo import EchoMixin
from .messages import MessageMixin
from .repeater import RepeaterMixin
from .settings import SettingsMixin
from .trace import TraceMixin


class MeshCoreClient(
    ConnectionMixin,
    MessageMixin,
    EchoMixin,
    AckMixin,
    TraceMixin,
    DeviceMixin,
    SettingsMixin,
    RepeaterMixin,
):
    """MeshCore client facade.

    The behaviour lives in the mixins above (connection, messages, echo,
    ACK, trace, device, settings, repeater); this class owns the state
    set up in __init__ and the thin CLI delegators below, which keep the
    offline guard while the pure command logic lives in cli.py.
    """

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
        # Connection-status listeners (UI widgets that react to connect /
        # disconnect / checking events without polling client.connected).
        self._status_listeners = []
        self.task = None

        self.node_info = {}
        self.node_bat = {}
        self.node_hashSize = {}
        self.device_info = {}

        self.contacts = {}
        self.channels = {}

        self.channels_messages = {}
        self.contacts_messages = {}

        # Single inbound pipeline: the client is the only subscriber to
        # channel/contact message events on mc (see connection.py). Capped
        # buffers hold unread messages for hidden/closed conversations, and
        # listeners (chat tabs) are notified after each message is buffered.
        # key: channel_idx / pubkey_prefix -> list of async callbacks
        self._channel_message_listeners = {}
        self._contact_message_listeners = {}

        # Contact-book update listeners (chat tabs watching a contact's
        # saved routing path). Notified when the radio reports a route
        # change for a contact; key: pubkey_prefix -> callbacks.
        self._contact_update_listeners = {}

        # In-memory-only repeater passwords (never written to disk),
        # key: repeater's public key -> value: password
        self.remembered_passwords = {}

        # Persistence layer (favorites, message history); None when unused
        self.store = store

        # Serializes CLI commands toward repeaters: the protocols have no
        # request-id, so at most one command may be "in flight" at a time
        # — otherwise replies get mixed up between callers.
        self._cli_lock = asyncio.Lock()

        # Serializes repeater logins: LOGIN_SUCCESS/FAILED events carry a
        # pubkey prefix that older firmware omits, so two concurrent logins
        # could otherwise capture each other's (prefix-less) answer.
        self._login_lock = asyncio.Lock()

        # ACK tracking for direct messages: the radio dispatches an ACK
        # event carrying only the 4-byte code returned as `expected_ack`
        # by send_msg. Futures are registered before send so an ACK that
        # arrives early is buffered instead of lost.
        self._ack_futures = {}  # code -> asyncio.Future
        self._ack_early = {}  # code -> (event, received_at) for early ACKs

        # Echo tracking for channel (flood) messages: the radio gives no
        # repeat info on send, but every repeater echo we overhear arrives
        # as RX_LOG_DATA with the same msg_hash the firmware computes from
        # (sender_timestamp, text). We send with our own timestamp so we
        # can compute that hash up front and count the echoes.
        # msg_hash -> {"chan": idx, "ts": int, "count": int, "deadline": float}
        self._echo_trackers = {}
        self._echo_deadline_s = 120  # stop counting this long after send
        self._echo_max_trackers = 50
        # Listeners: (channel_idx, msg_hash, count) -> None. A list because
        # several channel tabs may be open at the same time.
        self._echo_listeners = []

        # Trace results are matched to the trace we started by tag. Only
        # the last repeater in the path sends the trace back to us, so no
        # event means the path died somewhere (usually the last repeater
        # out of range) — the UI handles that with a timeout.
        # tags -> send time; only tags we actually sent are forwarded, so
        # stale results from an earlier trace can't reach late listeners.
        self._trace_pending = {}
        # Listeners: (tag, result_dict) -> None.
        self._trace_listeners = []

        # Raw radio packets as RX_LOG_DATA arrives, before any filtering
        # (echo dedup, decryption state). The radio screen shows all of
        # them. Listeners: (log_data_dict) -> None.
        self._packet_listeners = []

    # Thin CLI delegators: the offline guard lives here, the pure command
    # logic in cli.py (which tests can call directly with any mc).

    async def _cli_reply(self, cmd):
        if self.mc is None or not self.connected:
            return None
        return await cli.cli_reply(self.mc, cmd)

    async def _run_cli(self, cmd):
        if self.mc is None or not self.connected:
            return False
        return await cli.run_cli(self.mc, cmd)

    async def _get_cli_value(self, cmd):
        if self.mc is None or not self.connected:
            return None
        return await cli.get_cli_value(self.mc, cmd)
