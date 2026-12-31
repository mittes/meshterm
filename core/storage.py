"""Persistence layer for MeshTerm.

Stores favorites, message history and app settings as plain JSON files
under a configurable data directory (see config/config.json in the project root).

Privacy rules:
- Channel history is keyed by a fingerprint of the channel secret
  (sha256(secret)[:12]); raw secrets are never written to disk.
- Contacts are keyed by the 12-char public key prefix used elsewhere.
- Repeater passwords and private keys are never stored here.
"""

import hashlib
import json
import os
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl  # POSIX advisory locks
except ImportError:
    fcntl = None

try:
    import msvcrt  # Windows record locks
except ImportError:
    msvcrt = None

DEFAULT_DATA_DIR = "~/.local/share/meshterm"
DEFAULT_PORT = "/dev/ttyACM0"
CONFIG_FILENAME = "config.json"
# config/ lives next to the core/ package, at the project root.
CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"

# Maximum number of messages kept per conversation.
MAX_HISTORY = 500

# Number of buffered messages that triggers a disk write.
FLUSH_THRESHOLD = 10

# Conversation kinds and their file-name prefixes.
KIND_CHANNEL = "channel"
KIND_CONTACT = "contact"
_PREFIX = {KIND_CHANNEL: "ch", KIND_CONTACT: "ct"}


def channel_fingerprint(secret: bytes) -> str:
    """Stable identity for a channel: first 12 hex chars of sha256(secret).

    The channel index in the radio can change; the secret does not.
    """
    return hashlib.sha256(secret).hexdigest()[:12]


def _warn(msg: str) -> None:
    print(f"meshterm: {msg}", file=sys.stderr)


def _read_json(path: Path, default):
    """Load JSON, falling back to default for missing or corrupt files."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, json.JSONDecodeError) as exc:
        _warn(f"ignoring corrupt {path.name}: {exc}")
        # Preserve the bad file instead of discarding it: a later manual
        # inspection may still recover data from it.
        try:
            os.replace(
                path,
                path.with_name(f"{path.name}.corrupt-{int(time.time())}"),
            )
        except OSError:
            pass
        return default
    return data if isinstance(data, type(default)) else default


@contextmanager
def _locked(path: Path):
    """Best-effort advisory lock guarding concurrent writes to `path`.

    Two app instances sharing one data directory would otherwise race on
    the temp file and clobber each other's saves. The lock lives in a
    separate `*.lock` file (never deleted) so it keeps referring to the
    same inode even as the data file is atomically replaced. POSIX uses
    flock, Windows uses record locks; if locking is unavailable the write
    simply proceeds unlocked.
    """
    fh = None
    try:
        fh = open(path.with_name(path.name + ".lock"), "a+b")
        if fcntl is not None:
            fcntl.flock(fh, fcntl.LOCK_EX)
        elif msvcrt is not None:
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
    except OSError:
        if fh is not None:
            fh.close()
        fh = None  # could not lock; proceed unlocked
    try:
        yield
    finally:
        if fh is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(fh, fcntl.LOCK_UN)
                elif msvcrt is not None:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            fh.close()


def _write_json(path: Path, data) -> None:
    """Atomic *and durable* write: lock, temp file, fsync, os.replace.

    The fsync before the replace matters for machine crashes: without it
    the rename can land before the data reaches disk, leaving a zero- or
    partially-written file behind after power loss. The temp name is
    unique (mkstemp) so two writers never share a scratch file.
    """
    with _locked(path):
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


def load_config(config_path: str | Path | None = None) -> dict:
    """Read config/config.json (project root by default), creating it with defaults."""
    path = Path(config_path) if config_path else CONFIG_DIR / CONFIG_FILENAME
    default = {"data_dir": DEFAULT_DATA_DIR, "port": DEFAULT_PORT}

    if not path.exists():
        try:
            _write_json(path, default)
        except OSError as exc:
            _warn(f"could not create {path}: {exc}")
        return dict(default)

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _warn(f"bad {path.name} ({exc}); using defaults")
        try:
            os.replace(
                path,
                path.with_name(f"{path.name}.corrupt-{int(time.time())}"),
            )
        except OSError:
            pass
        return dict(default)

    if not isinstance(data, dict) or not data.get("data_dir"):
        return dict(default)
    return {**default, **data}


def update_config(updates: dict, config_path: str | Path | None = None) -> dict:
    """Merge ``updates`` into config/config.json (project root by default) and save.

    Returns the merged config. Write errors are warned about, not raised.
    """
    path = Path(config_path) if config_path else CONFIG_DIR / CONFIG_FILENAME
    config = load_config(path)
    config.update(updates)
    try:
        _write_json(path, config)
    except OSError as exc:
        _warn(f"could not save {path.name}: {exc}")
    return config


class Store:
    """JSON-backed persistence for favorites, message history and settings."""

    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir).expanduser()
        self.messages_dir = self.data_dir / "messages"
        self.messages_dir.mkdir(parents=True, exist_ok=True)
        self._favorites_path = self.data_dir / "favorites.json"
        self._settings_path = self.data_dir / "settings.json"
        self._favorites = _read_json(self._favorites_path, {KIND_CHANNEL: [], KIND_CONTACT: []})
        self._settings = _read_json(self._settings_path, {})
        # Buffered history entries: (kind, key) -> entries not yet on disk.
        self._pending: dict[tuple[str, str], list[dict]] = {}
        # Serializes flush_history() so disk writes from background threads
        # (asyncio.to_thread) can't interleave read-modify-write cycles and
        # lose each other's entries.
        self._flush_lock = threading.Lock()

    def _save(self, path: Path, data) -> None:
        try:
            _write_json(path, data)
        except OSError as exc:
            _warn(f"could not save {path.name}: {exc}")

    # -- favorites ---------------------------------------------------------

    def is_favorite(self, kind: str, key: str) -> bool:
        return key in self._favorites.get(kind, [])

    def toggle_favorite(self, kind: str, key: str) -> bool:
        """Add or remove; returns True if the item is now a favorite."""
        favorites = self._favorites.setdefault(kind, [])
        if key in favorites:
            favorites.remove(key)
            now_favorite = False
        else:
            favorites.append(key)
            now_favorite = True
        self._save(self._favorites_path, self._favorites)
        return now_favorite

    def favorite_keys(self) -> dict[str, list[str]]:
        """Snapshot of favorite keys per kind (for orphan cleanup)."""
        return {kind: list(self._favorites.get(kind, [])) for kind in _PREFIX}

    def remove_favorite(self, kind: str, key: str) -> None:
        favorites = self._favorites.get(kind)
        if favorites and key in favorites:
            favorites.remove(key)
            self._save(self._favorites_path, self._favorites)

    # -- message history ---------------------------------------------------

    def _history_path(self, kind: str, key: str) -> Path:
        return self.messages_dir / f"{_PREFIX[kind]}_{key}.json"

    def _read_history_file(self, kind: str, key: str) -> list[dict]:
        data = _read_json(self._history_path(kind, key), {"messages": []})
        messages = data.get("messages", [])
        return messages if isinstance(messages, list) else []

    def load_history(self, kind: str, key: str) -> list[dict]:
        """Stored messages for one conversation, oldest first.

        Includes buffered entries that have not been flushed to disk yet.
        """
        messages = self._read_history_file(kind, key)
        pending = self._pending.get((kind, key))
        if pending:
            seen = {(m.get("ts"), m.get("dir"), m.get("text")) for m in messages}
            for entry in pending:
                sig = (entry.get("ts"), entry.get("dir"), entry.get("text"))
                if sig not in seen:
                    seen.add(sig)
                    messages.append(entry)
        return messages

    def buffer_history(self, kind: str, key: str, entries: list[dict]) -> bool:
        """Buffer entries in memory; returns True if they hit the flush threshold.

        Lets async callers keep the cheap in-memory step on the event loop
        and offload only the debounced disk write (via flush_history) to a
        worker thread.
        """
        self._pending.setdefault((kind, key), []).extend(entries)
        return sum(len(buf) for buf in self._pending.values()) >= FLUSH_THRESHOLD

    def append_history(self, kind: str, key: str, entries: list[dict]) -> list[dict]:
        """Buffer entries and flush if needed; returns the merged conversation.

        Writes are debounced: nothing hits the disk until FLUSH_THRESHOLD
        messages are buffered or flush_history() is called (e.g. on exit).
        """
        if self.buffer_history(kind, key, entries):
            self.flush_history()
        return self.load_history(kind, key)

    def flush_history(self) -> None:
        """Write all buffered history entries to disk."""
        # Hold the lock across the whole read-modify-write so concurrent
        # flushes (e.g. from to_thread workers) serialize; a flush that
        # starts later picks up whatever was buffered meanwhile.
        with self._flush_lock:
            pending, self._pending = self._pending, {}
            for (kind, key), entries in pending.items():
                messages = self._read_history_file(kind, key)
                seen = {(m.get("ts"), m.get("dir"), m.get("text")) for m in messages}
                for entry in entries:
                    sig = (entry.get("ts"), entry.get("dir"), entry.get("text"))
                    if sig in seen:
                        continue
                    seen.add(sig)
                    messages.append(entry)
                messages = messages[-MAX_HISTORY:]
                self._save(self._history_path(kind, key), {"messages": messages})

    def history_keys(self) -> dict[str, set[str]]:
        """Map kind -> set of keys that have a history file on disk."""
        result = {kind: set() for kind in _PREFIX}
        for path in self.messages_dir.glob("*.json"):
            for kind, prefix in _PREFIX.items():
                if path.stem.startswith(prefix + "_"):
                    result[kind].add(path.stem[len(prefix) + 1 :])
        return result

    def find_orphans(self, valid_keys: dict[str, set[str]]) -> list[tuple[str, str]]:
        """History files whose key matches nothing currently known.

        Buffered (not yet flushed) conversations count as existing too.
        """
        keys = {kind: set(keys) for kind, keys in self.history_keys().items()}
        for kind, key in self._pending:
            keys.setdefault(kind, set()).add(key)
        orphans = []
        for kind, kind_keys in keys.items():
            for key in sorted(kind_keys - valid_keys.get(kind, set())):
                orphans.append((kind, key))
        return orphans

    def delete_history(self, kind: str, key: str) -> None:
        self._pending.pop((kind, key), None)
        try:
            self._history_path(kind, key).unlink()
        except FileNotFoundError:
            pass

    # -- app settings ------------------------------------------------------

    def get_setting(self, key: str, default=None):
        return self._settings.get(key, default)

    def set_setting(self, key: str, value) -> None:
        self._settings[key] = value
        self._save(self._settings_path, self._settings)

    # -- per-conversation history toggle ------------------------------------

    def _history_setting_key(self, kind: str, key: str) -> str:
        return f"history_enabled:{kind}:{key}"

    def history_enabled(self, kind: str, key: str) -> bool:
        """Per-conversation save toggle; defaults to on."""
        value = self.get_setting(self._history_setting_key(kind, key), True)
        return bool(value)

    def set_history_enabled(self, kind: str, key: str, enabled: bool) -> None:
        self.set_setting(self._history_setting_key(kind, key), bool(enabled))

    # -- per-channel flood scope override ------------------------------------

    def _scope_setting_key(self, kind: str, key: str) -> str:
        return f"channel_scope:{kind}:{key}"

    def channel_scope(self, kind: str, key: str) -> str:
        """Flood scope override for a channel; "" means no override."""
        return self.get_setting(self._scope_setting_key(kind, key), "") or ""

    def set_channel_scope(self, kind: str, key: str, scope: str) -> None:
        self.set_setting(self._scope_setting_key(kind, key), scope or "")

    def all_channel_scopes(self) -> list[str]:
        """Every configured channel flood scope override, deduplicated.

        Used to re-register scopes with the meshcore parser on connect.
        """
        prefix = "channel_scope:"
        scopes: list[str] = []
        for key, value in self._settings.items():
            if key.startswith(prefix) and value and value not in scopes:
                scopes.append(value)
        return scopes
