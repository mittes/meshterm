# MeshTerm

A terminal user interface (TUI) for [MeshCore](https://meshcore.io) mesh radios, built with [Textual](https://textual.textualize.io/). Connect a MeshCore device over serial and chat, browse channels and contacts, and manage repeaters — all from the terminal.

## Features

- **Live radio connection** — automatic connect/retry loop with heartbeat monitoring; connection status (including node name and battery voltage) shown in the header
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
- **Debug log** — raw radio events in a dedicated tab
- **Command palette** — click the title in the header (or use the key binding) to jump anywhere
- **Web access** — serve the TUI in the browser with `textual-serve` (see `serve.py`)

## Quickstart

### 1. Install

Requires Python 3.10+.

```bash
git clone https://github.com/mittes/meshterm.git
cd meshterm
pip install textual meshcore
```

### 2. Serial port permissions

Make sure your user can access the serial port (e.g. add yourself to the `dialout`/`uucp` group):

```bash
sudo usermod -aG dialout $USER
# log out and back in afterwards
```

### 3. Configure

On first start MeshTerm creates `config.json` in the project root with sensible defaults:

```json
{
  "data_dir": "~/.local/share/meshterm",
  "port": "/dev/ttyACM0"
}
```

- `port` — the serial device your radio is attached to (check `ls /dev/ttyACM*` or `ls /dev/ttyUSB*`)
- `data_dir` — where message history, favorites and settings are stored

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
├── interface.py                # MeshTerm app: header, tabs, routing between screens
├── meshcore_client.py          # Serial radio client: connection loop, heartbeat,
│                               #   contacts/channels/messages, echo tracking, ACKs,
│                               #   repeater CLI helpers
├── storage.py                  # Persistence: message history, favorites, settings,
│                               #   config.json handling
├── interface_modules/
│   └── sidebar.py              # Channel / contact / repeater lists
├── screens/
│   ├── Channel_chat.py         # Channel chat tab (echo counter, delivery status)
│   ├── Contact_chat.py         # Direct contact chat tab (ACK status, resend)
│   ├── Settings.py             # Radio parameters & private key management
│   ├── add_contact.py          # Manual channel/contact add tab
│   ├── trace.py                # Route trace view
│   ├── confirm_dialog.py       # Shared confirmation dialog (with optional checkbox)
│   └── repeater.py             # Repeater dashboard + CLI console
├── css/                        # Textual styles, split by area
│   ├── base.tcss
│   ├── interface.tcss
│   ├── sidebar.tcss
│   ├── settings.tcss
│   ├── chat.tcss
│   └── repeater.tcss
└── config.json                 # Created on first start (port, data_dir)
```

## Architecture notes

- `MeshCoreClient` wraps the `meshcore` library and runs its own asyncio connection loop; the UI subscribes to status changes via the `on_status` callback.
- Persistence goes through a `Store` passed into the client; the UI reaches it via `client.store`. History is capped at 500 messages per conversation and rewritten atomically.
- Echo counting hashes `timestamp + "{node_name}: {message}"` to match `RX_LOG_DATA` echoes against sent messages (mirroring the firmware's plaintext layout).
- Repeater CLI protocols have no request IDs, so commands are serialized through a single lock to keep replies from getting mixed up.
- Repeater passwords and private keys are kept in memory only and never written to disk.
- Styling lives in `.tcss` files under `css/`, loaded in order by `MeshTerm.CSS_PATH`.

## AI-generated code

Most of the code in this project was generated with AI assistance (LLM-based coding agents) and reviewed/tested by a human. Treat it accordingly: verify anything you rely on before using it in production.

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.
