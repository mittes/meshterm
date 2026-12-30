import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from core.storage import MAX_HISTORY, Store, channel_fingerprint, load_config

ok = 0


def check(name, cond):
    global ok
    assert cond, f"FAIL: {name}"
    ok += 1
    print(f"  ok {name}")


with tempfile.TemporaryDirectory() as td:
    d = Path(td)

    # fingerprint stability + format
    fp = channel_fingerprint(b"0123456789abcdef")
    check("fingerprint 12 hex chars", len(fp) == 12 and all(c in "0123456789abcdef" for c in fp))
    check("fingerprint stable", fp == channel_fingerprint(b"0123456789abcdef"))
    check("fingerprint differs", fp != channel_fingerprint(b"othersecret1234"))

    s = Store(d / "data")
    check("messages dir created", (d / "data" / "messages").is_dir())

    # favorites toggle + persistence across restart
    check("not favorite initially", not s.is_favorite("channel", fp))
    check("toggle on", s.toggle_favorite("channel", fp) is True)
    check("toggle off", s.toggle_favorite("channel", fp) is False)
    s.toggle_favorite("channel", fp)
    s.toggle_favorite("contact", "aabbccddeeff")
    s2 = Store(d / "data")
    check("favorites survive restart", s2.is_favorite("channel", fp) and s2.is_favorite("contact", "aabbccddeeff"))

    # history append + dedupe
    s2.append_history(
        "channel",
        fp,
        [
            {"ts": 100, "dir": "in", "text": "hej"},
            {"ts": 101, "dir": "out", "text": "hopp"},
        ],
    )
    s2.append_history(
        "channel",
        fp,
        [
            {"ts": 100, "dir": "in", "text": "hej"},  # duplicate
            {"ts": 102, "dir": "in", "text": "igen"},
        ],
    )
    msgs = s2.load_history("channel", fp)
    check("dedupe works", len(msgs) == 3)
    check("order preserved", [m["text"] for m in msgs] == ["hej", "hopp", "igen"])
    check("debounced: not on disk yet", len(Store(d / "data").load_history("channel", fp)) == 0)
    s2.flush_history()
    check("history survives restart after flush", len(Store(d / "data").load_history("channel", fp)) == 3)

    # auto-flush at threshold
    s2.append_history("channel", fp, [{"ts": 300 + i, "dir": "in", "text": f"b{i}"} for i in range(10)])
    check("auto-flush at threshold", len(Store(d / "data").load_history("channel", fp)) == 13)

    # cap at MAX_HISTORY
    s2.append_history("channel", fp, [{"ts": 200 + i, "dir": "in", "text": f"m{i}"} for i in range(MAX_HISTORY)])
    msgs = s2.load_history("channel", fp)
    check("cap 500", len(msgs) == MAX_HISTORY)
    check("keeps newest", msgs[-1]["text"] == f"m{MAX_HISTORY - 1}")
    s2.flush_history()
    check("cap survives flush", len(Store(d / "data").load_history("channel", fp)) == MAX_HISTORY)

    # corrupt file -> empty default
    (d / "data" / "messages" / "ch_deadbeef.json").write_text("{not json")
    check("corrupt history -> empty", s2.load_history("channel", "deadbeef") == [])
    (d / "data" / "favorites.json").write_text("[1,2,3]")
    s3 = Store(d / "data")
    check("corrupt favorites -> default", s3.favorite_keys() == {"channel": [], "contact": []})

    # no leftover tmp files
    check("no tmp leftovers", not list((d / "data").rglob("*.tmp")))

    # orphans
    s3.toggle_favorite("channel", "orphanfp123456")
    s3.append_history("contact", "orphanpub12345", [{"ts": 1, "dir": "in", "text": "x"}])
    valid = {"channel": {fp}, "contact": {"aabbccddeeff"}}
    orphans = s3.find_orphans(valid)
    check("finds orphan history", ("contact", "orphanpub12345") in orphans)
    check("no false orphan", ("channel", fp) not in orphans)
    # buffered-only conversation counts as orphan too
    s3.append_history("channel", "pendingorphan", [{"ts": 1, "dir": "in", "text": "y"}])
    check("finds buffered orphan", ("channel", "pendingorphan") in s3.find_orphans(valid))
    s3.delete_history("contact", "orphanpub12345")
    check("delete_history", s3.load_history("contact", "orphanpub12345") == [])
    s3.delete_history("channel", "pendingorphan")
    check("delete_history drops buffer", ("channel", "pendingorphan") not in s3.find_orphans(valid))

    # settings
    s3.set_setting("save_history", False)
    check("setting persists", Store(d / "data").get_setting("save_history") is False)
    check("setting default", s3.get_setting("nope", True) is True)

    # per-channel flood scope override
    check("scope default empty", s3.channel_scope("channel", fp) == "")
    s3.set_channel_scope("channel", fp, "region#1")
    check("scope set", s3.channel_scope("channel", fp) == "region#1")
    check("scope survives restart", Store(d / "data").channel_scope("channel", fp) == "region#1")
    check("scope isolated per channel", s3.channel_scope("channel", "otherfp123456") == "")
    check("scope isolated per kind", s3.channel_scope("contact", fp) == "")
    s3.set_channel_scope("channel", fp, "")
    check("scope cleared", s3.channel_scope("channel", fp) == "")

    # load_config creates file with defaults
    cfg_path = d / "config.json"
    cfg = load_config(cfg_path)
    check("config created", cfg_path.exists() and cfg["data_dir"] == "~/.local/share/meshterm")
    cfg_path.write_text('{"data_dir": "/tmp/x"}')
    check("config read", load_config(cfg_path)["data_dir"] == "/tmp/x")
    cfg_path.write_text("garbage")
    check("bad config -> default", load_config(cfg_path)["data_dir"] == "~/.local/share/meshterm")

print(f"\n{ok} tests passed")
