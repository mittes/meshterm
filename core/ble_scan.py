"""BLE scanning for MeshCore radios.

``bleak`` is imported lazily inside the scan function so the rest of the
app keeps working even when Bluetooth support is unavailable. The meshcore
package already depends on bleak, so this is only a safety net.
"""

import asyncio

# MeshCore companion firmware advertises with this name prefix.
MESH_CORE_NAME_PREFIX = "MeshCore"


async def scan_meshcore_devices(timeout: float = 8.0) -> list[dict]:
    """Scan for nearby MeshCore devices.

    Returns a list of ``{"name": ..., "address": ...}`` dicts sorted by
    name. Raises whatever bleak raises if scanning cannot start (e.g. no
    Bluetooth adapter or D-Bus unavailable).
    """
    from bleak import BleakScanner

    found: dict[str, dict] = {}

    def on_device(device, adv) -> None:
        name = adv.local_name or ""
        if not name.startswith(MESH_CORE_NAME_PREFIX):
            return
        found[device.address] = {"name": name, "address": device.address}

    scanner = BleakScanner(detection_callback=on_device)
    await scanner.start()
    try:
        await asyncio.sleep(timeout)
    finally:
        await scanner.stop()

    return sorted(found.values(), key=lambda d: d["name"])
