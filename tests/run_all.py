#!/usr/bin/env python3
"""Run every standalone test script in this directory.

Each tests/test_*.py is a self-contained script that performs its own
assertions and exits with a non-zero status on failure, so they are
executed as subprocesses (plain pytest collection does not work with
them). Usage:

    python tests/run_all.py [pattern]

An optional substring pattern filters which scripts run, e.g.
``python tests/run_all.py repeater``.
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    pattern = sys.argv[1] if len(sys.argv) > 1 else ""
    scripts = sorted(
        os.path.join(HERE, name)
        for name in os.listdir(HERE)
        if name.startswith("test_") and name.endswith(".py") and pattern in name
    )
    if not scripts:
        print(f"No test scripts matched pattern {pattern!r}", file=sys.stderr)
        return 1

    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    failed = []
    for script in scripts:
        name = os.path.basename(script)
        result = subprocess.run([sys.executable, script], cwd=HERE, env=env)
        status = "PASS" if result.returncode == 0 else "FAIL"
        print(f"{status}  {name}" + ("" if result.returncode == 0 else f" (exit {result.returncode})"))
        if result.returncode != 0:
            failed.append(name)

    print(f"\n{len(scripts) - len(failed)}/{len(scripts)} passed")
    if failed:
        print("Failed:", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
