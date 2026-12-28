"""Unit test: airtime formatting in the repeater status section.

_fmt_airtime converts raw milliseconds from the radio into a
human-readable duration (ms / s / m / h / d).
"""

import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from screens.repeater import RepeaterDashboard

fmt = lambda ms: RepeaterDashboard._fmt_airtime(object(), ms)

failures = []


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    if not cond:
        failures.append(name)


check("None renders as '?'", fmt(None) == "?")
check("sub-second stays in ms", fmt(500) == "500 ms")
check("zero ms", fmt(0) == "0 ms")
check("exactly 1s", fmt(1000) == "1s")
check("minutes + seconds", fmt(65_000) == "1m 5s")
check("hours only", fmt(3_600_000) == "1h")
check("days/hours/minutes/seconds", fmt(90_061_000) == "1d 1h 1m 1s")
check("non-numeric passes through", fmt("abc") == "abc")

print()
if failures:
    print(f"{len(failures)} FAILURES: {failures}")
    sys.exit(1)
print("All airtime-format tests passed")
