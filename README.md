# MeshTerm

A terminal user interface (TUI) for [MeshCore](https://meshcore.io) mesh radios, built with [Textual](https://textual.textualize.io/). Connect a MeshCore device over serial and chat, browse channels and contacts, and manage repeaters — all from the terminal.

## Features

- **Live radio connection** — automatic connect/retry loop with heartbeat monitoring; connection status (including node name and battery voltage) shown in the header
- **Sidebar** — channels, contacts and repeaters, refreshed periodically
- **Channel & contact chat** — open a tab per channel or contact, read message history and send messages
- **Repeater dashboard** — per-repeater view with status, telemetry, LPP sensors, radio settings, ACL, regions, neighbors and owner info; password-protected CLI console with in-memory-only password storage
- **Settings** — radio parameters and private key management (set, generate, export)
- **Debug log** — raw radio events in a dedicated tab

## Requirements

- Python 3.10+
- A MeshCore-compatible radio on a serial port (default: `/dev/ttyACM0`)
- Python packages: `textual`, `meshcore` (see `meshcore` PyPI package for details)

```bash
pip install textual meshcore
```

Make sure your user has permission to access the serial port (e.g. add yourself to the `uucp`/`dialout` group).

## Usage

```bash
python main.py
```

The serial port, retry interval and heartbeat timings are configured in `main.py`:

```python
client = MeshCoreClient(
    port="/dev/ttyACM0",
    retry_interval=5,
    heartbeat_interval=30,
    heartbeat_timeout=10,
)
MeshTerm(client).run()
```

## Project structure

```
meshterm/
├── main.py                     # Entry point — creates the client and runs the app
├── interface.py                # MeshTerm app: header, tabs, routing between screens
├── meshcore_client.py          # Serial radio client: connection loop, heartbeat,
│                               #   contacts/channels/messages, repeater CLI helpers
├── utils.py                    # Small helpers (widget-ID sanitizing)
├── interface_modules/
│   └── sidebar.py              # Channel / contact / repeater lists
├── screens/
│   ├── Channel_chat.py         # Channel chat tab
│   ├── Contact_chat.py         # Direct contact chat tab
│   ├── Settings.py             # Radio parameters & private key management
│   └── repeater.py             # Repeater dashboard + CLI console
└── css/                        # Textual styles, split by area
    ├── base.tcss
    ├── interface.tcss
    ├── sidebar.tcss
    ├── settings.tcss
    ├── chat.tcss
    └── repeater.tcss
```

## Architecture notes

- `MeshCoreClient` wraps the `meshcore` library and runs its own asyncio connection loop; the UI subscribes to status changes via the `on_status` callback.
- Repeater CLI protocols have no request IDs, so commands are serialized through a single lock to keep replies from getting mixed up.
- Repeater passwords are kept in memory only and never written to disk.
- Styling lives in `.tcss` files under `css/`, loaded in order by `MeshTerm.CSS_PATH`.

## License

No license has been chosen yet.
