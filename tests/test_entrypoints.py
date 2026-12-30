"""Test: entry points — ble_scan.py, serve.py and main.py wiring.

Each entry point is exercised with its heavy dependencies faked out
(bleak, textual_serve, the Textual app, config loading), so the tests
verify only the glue: scanning/filtering logic, the localhost-only
serve binding and the config -> client -> app handoff in main.py.
"""

import asyncio
import os
import runpy
import sys
import tempfile
import types

PROJECT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, PROJECT)

ok = True


def check(name, cond):
    global ok
    print(("OK  " if cond else "FAIL") + " " + name)
    ok = ok and cond


# ---------------------------------------------------------------- ble_scan


def test_ble_scan():
    from core import ble_scan

    class FakeAdv:
        def __init__(self, name):
            self.local_name = name

    class FakeDevice:
        def __init__(self, address):
            self.address = address

    class FakeScanner:
        instances = []

        def __init__(self, detection_callback=None):
            self.callback = detection_callback
            self.stopped = False
            self.devices = [
                (FakeDevice("AA:1"), FakeAdv("MeshCore-1")),
                (FakeDevice("BB:2"), FakeAdv("OtherRadio")),  # wrong prefix
                (FakeDevice("CC:3"), FakeAdv("MeshCore-2")),
                (FakeDevice("AA:1"), FakeAdv("MeshCore-1-dup")),  # same addr again
                (FakeDevice("DD:4"), FakeAdv(None)),  # no name
            ]
            FakeScanner.instances.append(self)

        async def start(self):
            for device, adv in self.devices:
                self.callback(device, adv)

        async def stop(self):
            self.stopped = True

    fake_bleak = types.ModuleType("bleak")
    fake_bleak.BleakScanner = FakeScanner
    sys.modules["bleak"] = fake_bleak
    try:
        result = asyncio.run(ble_scan.scan_meshcore_devices(timeout=0.01))
    finally:
        del sys.modules["bleak"]

    check("ble_scan: only MeshCore devices returned", [d["address"] for d in result] == ["AA:1", "CC:3"])
    check(
        "ble_scan: sorted by name",
        [d["name"] for d in result] == ["MeshCore-1-dup", "MeshCore-2"],
    )
    check("ble_scan: duplicate address deduped", len(result) == 2)
    check("ble_scan: scanner stopped", FakeScanner.instances[-1].stopped)


# ---------------------------------------------------------------- serve


def test_serve():
    captured = {}

    class FakeServer:
        def __init__(self, command, host=None, port=None, title=None):
            captured.update(command=command, host=host, port=port, title=title)

        def serve(self):
            captured["served"] = True

    fake_pkg = types.ModuleType("textual_serve")
    fake_mod = types.ModuleType("textual_serve.server")
    fake_mod.Server = FakeServer
    fake_pkg.server = fake_mod
    sys.modules["textual_serve"] = fake_pkg
    sys.modules["textual_serve.server"] = fake_mod
    try:
        runpy.run_path(os.path.join(PROJECT, "serve.py"), run_name="__serve_test__")
    finally:
        del sys.modules["textual_serve"]
        del sys.modules["textual_serve.server"]

    check("serve: Server created and serve() called", captured.get("served") is True)
    check("serve: bound to localhost only", captured.get("host") == "127.0.0.1")
    check("serve: port 8080", captured.get("port") == 8080)
    check(
        "serve: launches sys.executable with main.py",
        captured.get("command", "").startswith(f'"{sys.executable}"')
        and os.path.join(PROJECT, "main.py") in captured.get("command", ""),
    )


# ---------------------------------------------------------------- main


def test_main():
    import meshcore_client
    from core import storage

    captured = {}

    class FakeStore:
        def __init__(self, data_dir):
            captured["store_dir"] = data_dir

    class FakeClient:
        def __init__(self, **kwargs):
            captured["client_kwargs"] = kwargs

    class FakeTerm:
        def __init__(self, client):
            captured["term_client"] = client

        def run(self):
            captured["ran"] = True

    fake_pkg = types.ModuleType("interface")
    fake_pkg.__path__ = []
    fake_interface = types.ModuleType("interface.interface")
    fake_interface.MeshTerm = FakeTerm
    fake_pkg.interface = fake_interface
    sys.modules["interface"] = fake_pkg
    sys.modules["interface.interface"] = fake_interface
    try:
        orig_load = storage.load_config
        orig_store = storage.Store
        data_dir = tempfile.mkdtemp(prefix="meshterm-test-")
        storage.load_config = lambda: {
            "data_dir": data_dir,
            "port": "/dev/ttyUSB9",
            "transport": "tcp",
            "host": "1.2.3.4",
            "tcp_port": "4321",
        }
        storage.Store = FakeStore
        orig_client = meshcore_client.MeshCoreClient
        meshcore_client.MeshCoreClient = FakeClient
        try:
            runpy.run_path(os.path.join(PROJECT, "main.py"), run_name="__main__")
        finally:
            meshcore_client.MeshCoreClient = orig_client
            storage.load_config = orig_load
            storage.Store = orig_store
    finally:
        del sys.modules["interface.interface"]
        del sys.modules["interface"]

    check("main: config loaded into Store", captured.get("store_dir") == data_dir)
    kwargs = captured.get("client_kwargs", {})
    check("main: port passed through", kwargs.get("port") == "/dev/ttyUSB9")
    check("main: transport passed through", kwargs.get("transport") == "tcp")
    check("main: tcp_port coerced to int", kwargs.get("tcp_port") == 4321)
    check("main: host passed through", kwargs.get("host") == "1.2.3.4")
    check("main: MeshTerm ran with the client", captured.get("ran") is True and captured.get("term_client") is not None)


if __name__ == "__main__":
    test_ble_scan()
    test_serve()
    test_main()
    print("")
    print("ALL PASSED" if ok else "FAILURES PRESENT")
    sys.exit(0 if ok else 1)
