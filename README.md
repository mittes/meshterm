# MeshTerm

A terminal user interface (TUI) for [MeshCore](https://meshcore.io) mesh radios, built with [Textual](https://textual.textualize.io/). Connect a MeshCore device over serial and chat, browse channels and contacts, and manage repeaters — all from the terminal.

## Features

- **Live radio connection** — automatic connect/retry loop with heartbeat monitoring; connection status (including node name and battery voltage) shown in the header
- **Multiple transports** — serial (USB), TCP/IP (WiFi radios) and Bluetooth Low Energy; pick the transport in Settings or `config.json`
- **Sidebar** — channels, contacts and repeaters with search filtering, unread message counters and periodic refresh
- **Favorites** — star channels and contacts to pin them to the top of their lists
- **Channel & contact chat** — open a tab per channel or contact, read message history and send messages
- **Persistent history** — messages are stored per conversation as JSON (500-message cap, atomic writes) under `~/.local/share/meshterm`; channel history is keyed by a fingerprint of the channel secret, so raw secrets never touch disk
- **Echo counter** — channel messages show `⟳(N)` counting how many repeaters echoed your transmission back
- **Delivery status** — direct messages show `⋯` while pending, then `✓`/`✗` on ACK/timeout, with a manual resend button
- **Repeater dashboard** — per-repeater view with status, telemetry, LPP sensors, radio settings, ACL, regions, neighbors and owner info; password-protected CLI console with in-memory-only password storage
- **Settings** — radio parameters, device info and private key management (set, generate, export)
- **Add channel / add contact** — manual onboarding tabs for new channels and contact types
- **Route trace** — inspect the mesh route to a node
- **Debug log** — raw radio events in a dedicated tab; with `MESHTERM_DEBUG=1` a full debug log is also written to `data_dir/meshterm_debug.log` (truncated at startup — it contains raw radio traffic, so treat it as sensitive)
- **Command palette** — click the title in the header (or use the key binding) to jump anywhere
- **Web access** — serve the TUI in the browser with `textual-serve` (see `serve.py`)

## Quickstart

### 1. Install

Requires Python 3.10+.

```bash
git clone https://github.com/mittes/meshterm.git
cd meshterm
pip install -e .            # or: pip install textual meshcore
```

### 2. Serial port permissions (serial transport only)

Make sure your user can access the serial port (e.g. add yourself to the `dialout`/`uucp` group):

```bash
sudo usermod -aG dialout $USER
# log out and back in afterwards
```

For Bluetooth, the BLE stack (`bleak`) ships with the `meshcore` package — just pair the radio with your OS first.

### 3. Configure

On first start MeshTerm creates `config/config.json` with sensible defaults:

```json
{
  "data_dir": "~/.local/share/meshterm",
  "port": "/dev/ttyACM0",
  "transport": "serial",
  "host": "192.168.1.100",
  "tcp_port": 4000,
  "bt_address": null,
  "bt_pin": null
}
```

- `transport` — `serial`, `tcp` or `ble`
- `port` — the serial device your radio is attached to (check `ls /dev/ttyACM*` or `ls /dev/ttyUSB*`)
- `host` / `tcp_port` — used with `transport: tcp`
- `bt_address` / `bt_pin` — used with `transport: ble`
- `data_dir` — where message history, favorites and settings are stored

Transport and connection settings can also be changed at runtime in the Settings tab.

### 4. Run

```bash
python main.py
```

Connect the radio, and MeshTerm connects automatically — retries and heartbeats are handled for you.

### Optional: access from a browser

```bash
pip install textual-serve
python serve.py   # serves the TUI on http://localhost:8080
```

## Project structure

```
meshterm/
├── main.py                     # Entry point — loads config, creates client, runs the app
├── serve.py                    # Optional web server wrapper (textual-serve)
├── meshcore_client/            # Radio client package (serial / TCP / BLE)
│   ├── client.py               #   MeshCoreClient facade + public API
│   ├── connection.py           #   Connect/retry loop, heartbeat, state cleanup
│   ├── device.py               #   Contacts/channels lookup, name resolution
│   ├── messages.py             #   Inbound message dispatch (capped per-conversation queues)
│   ├── echo.py                 #   Echo tracking (RX_LOG_DATA ↔ sent messages)
│   ├── ack.py                  #   Direct-message ACK handling + resend
│   ├── repeater.py             #   Repeater CLI protocol (serialized over a lock)
│   ├── settings.py             #   Radio parameter get/set
│   ├── trace.py                #   Route trace helpers
│   ├── cli.py                  #   Low-level CLI framing
│   ├── errors.py               #   Debug logging for swallowed exceptions
│   └── utils.py                #   Shared formatting helpers
├── core/                       # Non-UI infrastructure (persistence, BLE discovery)
│   ├── storage.py              #   Message history, favorites, settings
│   └── ble_scan.py             #   BLE scan for nearby MeshCore devices
├── interface/
│   ├── interface.py            # MeshTerm app: header, tabs, routing between screens
│   ├── sidebar.py              # Channel / contact / repeater lists
│   ├── mention_label.py        # @mention-aware message rendering
│   ├── widgets.py              # Small shared widgets
│   └── css/                    # Textual styles, split by area
│       ├── base.tcss, interface.tcss, sidebar.tcss, settings.tcss,
│       ├── chat.tcss, repeater.tcss, addContact.tcss, trace.tcss
├── widgets/
│   └── full_width_table.py     # DataTable that fills available width
├── screens/
│   ├── Channel_chat.py         # Channel chat tab (echo counter, delivery status)
│   ├── Contact_chat.py         # Direct contact chat tab (ACK status, resend)
│   ├── Settings.py             # Radio parameters & private key management
│   ├── add_contact.py          # Manual channel/contact add tab
│   ├── trace.py                # Route trace view
│   ├── ble_picker.py           # BLE device picker
│   ├── port_picker.py          # Serial port picker
│   ├── confirm_dialog.py       # Shared confirmation dialog (with optional checkbox)
│   ├── path_dialog.py          # Path/region picker dialog
│   ├── chat_formatting.py      # Shared chat timestamp formatting
│   └── repeater/               # Repeater dashboard package
│       ├── dashboard.py        #   Tab layout & refresh orchestration
│       ├── renderers.py        #   One renderer per dashboard section
│       ├── formatting.py       #   Value/airtime/time-ago formatting
│       ├── console.py          #   Password-protected CLI console
│       ├── login.py, radio.py, paths.py, trace.py, widgets.py, constants.py
├── tests/                      # Standalone test scripts (run with tests/run_all.py)
├── pyproject.toml              # Project metadata + ruff config
└── config/                     # config.example.json + your local config.json
    └── config.json             # Created on first start (port, data_dir, transport)
```

## Architecture notes

- `MeshCoreClient` (package `meshcore_client/`) wraps the `meshcore` library and runs its own asyncio connection loop over serial, TCP or BLE. The UI subscribes to status changes via `add_status_listener`/`remove_status_listener` (the older `on_status` callback still works).
- The client owns all inbound message subscriptions: incoming messages are queued per conversation (capped) and dispatched to open chat tabs, so tabs never fight over the underlying radio subscription.
- Persistence goes through a `Store` passed into the client; the UI reaches it via `client.store`. History is capped at 500 messages per conversation and rewritten atomically.
- Echo counting hashes `timestamp + "{node_name}: {message}"` to match `RX_LOG_DATA` echoes against sent messages (mirroring the firmware's plaintext layout).
- Repeater CLI protocols have no request IDs, so commands are serialized through a single lock to keep replies from getting mixed up.
- Repeater passwords and private keys are kept in memory only and never written to disk (the Bluetooth PIN in `config.json` is the exception — it is needed to reconnect).
- Channel secrets are stored as a SHA-256 fingerprint for history keying; the UI masks them and only reveals them briefly on click.
- Styling lives in `.tcss` files under `interface/css/`, loaded in order by `MeshTerm.CSS_PATH`.
- Debug logging: run with `MESHTERM_DEBUG=1` to write DEBUG-level diagnostics (raw radio frames included!) to `data_dir/meshterm_debug.log`. The file is truncated on every start.

## Development

The test suite consists of standalone scripts under `tests/` (they run their assertions on import and exit non-zero on failure), so plain `pytest` collection is not used. Run everything with:

```bash
python tests/run_all.py        # or: for t in tests/test_*.py; do python3 "$t"; done
```

Linting/formatting uses [ruff](https://docs.astral.sh/ruff/) (configured in `pyproject.toml`):

```bash
ruff check .
ruff format .
```

## AI-generated code

Most of the code in this project was generated with AI assistance (LLM-based coding agents) and reviewed/tested by a human. Treat it accordingly: verify anything you rely on before using it in production.

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.
