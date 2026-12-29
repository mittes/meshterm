"""E2E test: LOGIN_SUCCESS permission bytes → dashboard role name.

Covers the fix for repeaters on current firmware: the raw "permissions"
byte of LOGIN_SUCCESS is the legacy 0/1 is_admin flag, while the real
ACL role byte arrives as "acl_permissions" (role in the two lowest
bits). The dashboard must show the role from acl_permissions and only
fall back to the legacy byte on older firmware that lacks it.
"""

import asyncio
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from textual.app import App, ComposeResult

from screens.repeater import Repeater, RepeaterLogin

PK = "cc" * 32


class FakeMC:
    def get_contact_by_key_prefix(self, prefix):
        return None


class FakeClient:
    """login_repeater returns a prepared LOGIN_SUCCESS payload."""

    def __init__(self, payload):
        self.mc = FakeMC()
        self.store = None
        self.connected = True
        self.remembered_passwords = {}
        self.payload = payload

    def get_contact_by_key_prefix(self, public_key):
        return self.mc.get_contact_by_key_prefix(public_key)

    async def login_repeater(self, public_key, password=""):
        return True, self.payload


class Host(App):
    def __init__(self, client):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        yield Repeater(self.client, PK)


async def run_case(payload):
    app = Host(FakeClient(payload))
    async with app.run_test(size=(100, 30)) as pilot:
        rep = app.query_one(Repeater)
        login = rep.query_one(RepeaterLogin)
        await login._login("pw")
        await pilot.pause()
        return rep.permissions, rep.role_name


async def main():
    failures = []

    def check(name, cond):
        print(("PASS" if cond else "FAIL"), name)
        if not cond:
            failures.append(name)

    # Current firmware: legacy byte says admin (1), ACL byte says Admin (3).
    # Before the fix this case showed "Read-only".
    perms, role = await run_case(
        {"permissions": 1, "is_admin": True, "acl_permissions": 3, "fw_ver_level": 2}
    )
    check("current firmware: role from acl_permissions", role == "Admin")
    check("current firmware: raw ACL byte stored", perms == 3)

    # Older firmware without acl_permissions: fall back to the legacy byte.
    perms, role = await run_case({"permissions": 2})
    check("old firmware: falls back to legacy byte", role == "Read/Write" and perms == 2)

    # All four roles decode from the ACL byte.
    for byte, name in [(0, "Guest"), (1, "Read-only"), (2, "Read/Write"), (3, "Admin")]:
        perms, role = await run_case({"permissions": 0, "acl_permissions": byte})
        check(f"acl byte {byte} -> {name}", role == name and perms == byte)

    print()
    if failures:
        print(f"{len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("All repeater-role checks passed.")


if __name__ == "__main__":
    asyncio.run(main())
