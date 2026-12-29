"""E2E test: trace (🛰️) button in the repeater dashboard header.

Covers:
  - Click on #rep_trace sends a trace to the current repeater's pubkey
  - A matching TRACE_DATA result produces a success toast and cleans up
  - A non-matching tag is ignored
  - Timeout without a result produces a warning toast
  - Clicks while a trace is in flight are ignored
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual import events
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.widgets import RichLog

from screens.repeater import Repeater, RepeaterDashboard

PK_A = "aa" * 32  # the repeater we trace to


class FakeMC:
    def __init__(self):
        self.contact = None  # contact dict returned for the repeater's key

    def get_contact_by_key_prefix(self, prefix):
        return self.contact


class FakeClient:
    def __init__(self):
        self.mc = FakeMC()
        self.store = None
        self.connected = True
        self.channels = {}
        self.channels_messages = {}
        self.contacts_messages = {}
        self.contacts = {
            PK_A: {"adv_name": "Rep-Ö", "type": 2, "public_key": PK_A, "last_advert": 10},
        }
        self.remembered_passwords = {}
        self.trace_calls = []  # list of pubkey lists passed to send_trace
        self.trace_listeners = []
        self.next_tag = 42

    def get_contact_by_key_prefix(self, public_key):
        return self.mc.get_contact_by_key_prefix(public_key)

    async def send_trace(self, pubkeys):
        self.trace_calls.append(list(pubkeys))
        # suggested_timeout=0 → wait = max(_trace_min_timeout_s, grace)
        return (True, self.next_tag, 0)

    def add_trace_listener(self, listener):
        self.trace_listeners.append(listener)

    def remove_trace_listener(self, listener):
        if listener in self.trace_listeners:
            self.trace_listeners.remove(listener)

    def emit_trace(self, tag, result):
        """Simulate an incoming TRACE_DATA event."""
        for listener in list(self.trace_listeners):
            listener(tag, result)


class Host(App):
    def __init__(self, client):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield RichLog(id="debug_log")


async def click(widget, pilot):
    widget.post_message(events.Click(widget, 0, 0, 0, 0, 1, False, False, False))
    await pilot.pause()


async def main():
    failures = []

    def check(name, cond):
        print(("PASS" if cond else "FAIL"), name)
        if not cond:
            failures.append(name)

    client = FakeClient()
    app = Host(client)
    async with app.run_test(size=(120, 40), notifications=True) as pilot:
        rep = Repeater(client, PK_A)
        rep.repeater_name = "Rep-Ö"
        rep.permissions = 0
        dashboard = RepeaterDashboard(rep)
        # Timers run on the real clock: keep the wait long during the
        # result-path steps so the timeout can't fire mid-check, then
        # shorten it again right before the timeout-path test.
        dashboard._trace_min_timeout_s = 5.0
        dashboard._trace_grace_s = 0.0
        await app.screen.mount(dashboard)
        await pilot.pause()

        trace_btn = app.query_one("#rep_trace")
        check("trace button present", trace_btn is not None)

        # ---- Result path -------------------------------------------------
        await click(trace_btn, pilot)
        check("send_trace called with repeater pubkey", client.trace_calls == [[PK_A]])
        check("listener registered", len(client.trace_listeners) == 1)
        check("in-flight toast shown", any("Tracing" in str(n.message) for n in app._notifications))

        # A click while in flight must be ignored.
        await click(trace_btn, pilot)
        check("second click ignored while in flight", len(client.trace_calls) == 1)

        # Non-matching tag is ignored.
        client.emit_trace(999, {"tag": 999, "path": []})
        await pilot.pause()
        check("non-matching tag ignored", dashboard._trace_tag == 42)

        # Matching result → success toast + cleanup.
        client.emit_trace(
            42,
            {
                "tag": 42,
                "path": [{"hash": b"\xaa", "snr": 10.5}, {"snr": 8.25}],
            },
        )
        await pilot.pause()
        check("success toast shown", any("Trace complete" in str(n.message) for n in app._notifications))
        check("hop name resolved", any("Rep-Ö" in str(n.message) for n in app._notifications))
        check("state cleaned after result", dashboard._trace_tag is None)
        check("listener removed after result", client.trace_listeners == [])

        # ---- Timeout path -------------------------------------------------
        dashboard._trace_min_timeout_s = 0.1  # fires within the pause below
        await click(trace_btn, pilot)
        check("trace restarted after result", len(client.trace_calls) == 2)
        await pilot.pause(0.5)  # let the 0.1 s timeout fire
        check("timeout toast shown", any("No response" in str(n.message) for n in app._notifications))
        check("state cleaned after timeout", dashboard._trace_tag is None)
        check("listener removed after timeout", client.trace_listeners == [])

        # ---- Stored path: trace forward hops → repeater → return hops -----
        dashboard._trace_min_timeout_s = 60.0  # timer must not fire mid-check

        def clear_in_flight():
            # The fake client always returns tag 42; deliver a result so the
            # next click isn't ignored as "already in flight".
            client.emit_trace(42, {"tag": 42, "path": []})

        # Repeater reached via two stored hops ("bb", "cc", mode 0 → 1 byte
        # each): the trace must visit both hops forward and back.
        client.mc.contact = {
            "public_key": PK_A,
            "out_path_len": 2,
            "out_path": "bbcc",
            "out_path_hash_mode": 0,
        }
        await click(trace_btn, pilot)
        check(
            "trace follows stored path (forward + back)",
            client.trace_calls[-1] == ["bb", "cc", PK_A, "cc", "bb"],
        )
        clear_in_flight()
        await pilot.pause()

        # Flood path (out_path_len == -1): nothing to route through.
        client.mc.contact = {"public_key": PK_A, "out_path_len": -1, "out_path": ""}
        await click(trace_btn, pilot)
        check("flood path traces direct", client.trace_calls[-1] == [PK_A])
        clear_in_flight()
        await pilot.pause()

        # Direct path (out_path_len == 0): single hop.
        client.mc.contact = {"public_key": PK_A, "out_path_len": 0, "out_path": ""}
        await click(trace_btn, pilot)
        check("direct path traces direct", client.trace_calls[-1] == [PK_A])

    print()
    if failures:
        print(f"{len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("All repeater-trace checks passed.")


if __name__ == "__main__":
    asyncio.run(main())
