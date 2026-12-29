"""Unit test: unit suffixes in the repeater LPP sensors section.

_fmt_reading appends the sensor's unit (V, A, °C, ...) to the value
when the LPP type is known, and per-key units for multi-field
readings like GPS.
"""

import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from screens.repeater import _fmt_reading

failures = []


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    if not cond:
        failures.append(name)


# Known scalar types get their unit appended
check("voltage -> V", _fmt_reading("voltage", 3.71) == "3.71 V")
check("current -> A", _fmt_reading("current", 0.25) == "0.25 A")
check("small current -> mA", _fmt_reading("current", 0.05) == "50 mA")
check("tiny current -> mA", _fmt_reading("current", 0.0123) == "12.3 mA")
check("negative small current -> mA", _fmt_reading("current", -0.02) == "-20 mA")
check("zero current stays A", _fmt_reading("current", 0) == "0 A")
check("exactly 0.1 A stays A", _fmt_reading("current", 0.1) == "0.1 A")
check("temperature -> °C", _fmt_reading("temperature", 21.5) == "21.5 °C")
check("humidity -> %", _fmt_reading("humidity", 48) == "48 %")
check("illuminance -> lx", _fmt_reading("illuminance", 320) == "320 lx")
check("barometer -> hPa", _fmt_reading("barometer", 1009.0) == "1009.0 hPa")
check("percentage -> %", _fmt_reading("percentage", 80) == "80 %")
check("altitude -> m", _fmt_reading("altitude", 120) == "120 m")
check("distance -> m", _fmt_reading("distance", 15) == "15 m")
check("power -> W", _fmt_reading("power", 4.2) == "4.2 W")
check("energy -> kWh", _fmt_reading("energy", 0.03) == "0.03 kWh")
check("frequency -> Hz", _fmt_reading("frequency", 868.0) == "868.0 Hz")
check("direction -> °", _fmt_reading("direction", 90) == "90 °")
check("concentration -> ppm", _fmt_reading("concentration", 410) == "410 ppm")
check("time -> s", _fmt_reading("time", 30) == "30 s")
check("load -> N", _fmt_reading("load", 12) == "12 N")

# Unknown types are shown unchanged
check("unknown type has no unit", _fmt_reading("generic sensor", 5) == "5")
check("presence has no unit", _fmt_reading("presence", 1) == "1")

# Multi-field readings get per-key units where known
check(
    "gps keys",
    _fmt_reading("gps", {"latitude": 55.1, "longitude": 12.3, "altitude": 40})
    == "latitude=55.1°, longitude=12.3°, altitude=40m",
)
check(
    "accelerometer unchanged",
    _fmt_reading("accelerometer", {"acc_x": 1, "acc_y": 2, "acc_z": 3}) == "acc_x=1, acc_y=2, acc_z=3",
)

print()
if failures:
    print(f"{len(failures)} FAILURES: {failures}")
    sys.exit(1)
print("All telemetry-unit tests passed")
