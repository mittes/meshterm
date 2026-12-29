"""Unit test: airtime formatting in the repeater status section.

The radio reports airtime in seconds (it divides milliseconds by
1000 itself); _fmt_airtime turns those seconds into a
human-readable duration (s / m / h / d).
"""

import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from screens.repeater import RepeaterDashboard


def fmt(secs):
    return RepeaterDashboard._fmt_airtime(object(), secs)


failures = []


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    if not cond:
        failures.append(name)


check("None renders as '?'", fmt(None) == "?")
check("zero seconds", fmt(0) == "0s")
check("plain seconds", fmt(59) == "59s")
check("exactly 1m", fmt(60) == "1m")
check("minutes + seconds", fmt(65) == "1m 5s")
check("hours only", fmt(3600) == "1h")
check("hours + minutes", fmt(53400) == "14h 50m")
check("days/hours/minutes/seconds", fmt(90061) == "1d 1h 1m 1s")
check("real-world RX airtime", fmt(255240) == "2d 22h 54m")
check("non-numeric passes through", fmt("abc") == "abc")

print()
if failures:
    print(f"{len(failures)} FAILURES: {failures}")
    sys.exit(1)
print("All airtime-format tests passed")
