import asyncio
import logging

from meshcore import EventType
from meshcore.packets import AdvType

from meshcore_client.errors import log_exception

logger = logging.getLogger("meshterm")


class RepeaterMixin:
    """Repeater login and remote dashboard data."""

    async def login_repeater(self, public_key, password="", timeout=30):
        """Logs in to a remote repeater (LOGIN_REQ 0x1a).

        Empty password = guest/ACL login: the firmware only accepts it if
        our public key is already in the repeater's ACL, otherwise it stays
        silent. A wrong password usually results in silence (timeout) rather
        than an explicit LOGIN_FAILED.

        Subscribes to LOGIN_SUCCESS/LOGIN_FAILED before send_login and
        filters on the pubkey prefix (older firmware sends no prefix, in
        which case the event is accepted conditionally).

        Returns:
            (ok, payload) — payload is the raw LOGIN_SUCCESS payload on
            success (with "permissions" and "is_admin", plus "acl_permissions"
            and "fw_ver_level" on newer firmware), otherwise None.
        """
        if self.mc is None or not self.connected:
            logger.warning(
                "login: aborting, not connected (mc=%s, connected=%s)",
                self.mc is not None, self.connected,
            )
            return False, None

        logger.info(
            "login: sending LOGIN_REQ to %s… (password: %s)",
            str(public_key)[:12], "set" if password else "empty (guest/ACL)",
        )

        received = asyncio.Event()
        box = {}

        async def on_login_event(event):
            prefix = (
                event.attributes.get("pubkey_prefix")
                or (event.payload or {}).get("pubkey_prefix")
                or ""
            )
            logger.info("login: got %s (pubkey_prefix=%r)", event.type, prefix)
            # A prefix-less event is only acceptable when there is exactly
            # one waiter: logins are serialized under _login_lock, so any
            # such event during our wait can only belong to us. If a future
            # change ever allows concurrent logins, tighten this again.
            if not prefix or prefix.lower() == public_key[:12].lower():
                box["event"] = event
                received.set()
            else:
                logger.info(
                    "login: ignoring %s — prefix does not match %s…",
                    event.type, str(public_key)[:12],
                )

        # Some firmware revisions answer logins with a binary response
        # instead of LOGIN_SUCCESS/LOGIN_FAILED. Subscribe so we can see
        # (and log) those too — they would otherwise be silently dropped.
        binary_seen = []

        def on_binary(event):
            payload = event.payload or {}
            binary_seen.append(payload)
            logger.info(
                "login: got BINARY_RESPONSE tag=%s data=%s",
                payload.get("tag"), payload.get("data"),
            )

        # Serialize logins: older firmware sends LOGIN_SUCCESS/FAILED
        # without a pubkey prefix, and the permissive fallback above would
        # let two concurrent logins capture each other's answer.
        login_lock = getattr(self, "_login_lock", None) or asyncio.Lock()
        async with login_lock:
            sub_success = self.mc.subscribe(EventType.LOGIN_SUCCESS, on_login_event)
            sub_failed = self.mc.subscribe(EventType.LOGIN_FAILED, on_login_event)
            sub_binary = self.mc.subscribe(EventType.BINARY_RESPONSE, on_binary)
            try:
                res = await self.mc.commands.send_login(public_key, password)
                logger.info("login: send_login ack -> %s %s", res.type, res.payload)
                if res.type == EventType.ERROR:
                    logger.warning("login: send_login failed: %s", res.payload)
                    return False, None

                # The firmware's suggested_timeout is in ms (×800 units); fallback
                # 15 s, everything capped by the timeout parameter
                suggested = (res.payload or {}).get("suggested_timeout", 0)
                wait = suggested / 800 if suggested else 15.0
                wait = min(wait, timeout)
                logger.info("login: waiting up to %.1f s for the repeater's answer", wait)

                try:
                    await asyncio.wait_for(received.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    logger.warning(
                        "login: no LOGIN_SUCCESS/LOGIN_FAILED within %.1f s — "
                        "the repeater stayed silent (wrong password, key not in "
                        "its ACL, or no route back to this client)", wait,
                    )
                    return False, None

                event = box["event"]
                if event.type == EventType.LOGIN_FAILED:
                    logger.warning("login: repeater answered LOGIN_FAILED")
                    return False, None

                logger.info("login: success, payload=%s", event.payload)
                return True, dict(event.payload or {})
            except Exception as exc:
                log_exception("repeater.RepeaterMixin.login_repeater", exc)
                logger.exception("login: unexpected error")
                return False, None
            finally:
                if self.mc is not None:
                    self.mc.unsubscribe(sub_success)
                    self.mc.unsubscribe(sub_failed)
                    self.mc.unsubscribe(sub_binary)

    async def logout_repeater(self, public_key):
        """Fire-and-forget logout (LOGOUT_REQ 0x1d) toward a repeater."""
        if self.mc is None or not self.connected:
            return

        try:
            await self.mc.commands.send_logout(public_key)
        except Exception as exc:
            log_exception("repeater.RepeaterMixin.logout_repeater", exc)
            pass

    async def repeater_status(self, public_key):
        """Node info (REQ_STATUS): uptime, battery, noise, RX/TX counters, etc."""
        if self.mc is None or not self.connected:
            return None
        try:
            return await self.mc.commands.req_status_sync(public_key)
        except Exception as exc:
            log_exception("repeater.RepeaterMixin.repeater_status", exc)
            return None

    async def repeater_telemetry(self, public_key):
        """Current LPP readings (REQ_TELEMETRY)."""
        if self.mc is None or not self.connected:
            return None
        try:
            return await self.mc.commands.req_telemetry_sync(public_key)
        except Exception as exc:
            log_exception("repeater.RepeaterMixin.repeater_telemetry", exc)
            return None

    async def repeater_acl(self, public_key):
        """The repeater's ACL list (REQ_ACL): [{key, perm}, ...]."""
        if self.mc is None or not self.connected:
            return None
        try:
            return await self.mc.commands.req_acl_sync(public_key)
        except Exception as exc:
            log_exception("repeater.RepeaterMixin.repeater_acl", exc)
            return None

    async def repeater_neighbours(self, public_key):
        """The repeater's neighbours (REQ_NEIGHBOURS)."""
        if self.mc is None or not self.connected:
            return None
        try:
            return await self.mc.commands.req_neighbours_sync(public_key)
        except Exception as exc:
            log_exception("repeater.RepeaterMixin.repeater_neighbours", exc)
            return None

    async def repeater_owner_info(self, public_key):
        """Firmware version, name and owner (REQ_OWNER_INFO, requires login
        and firmware ver. level 2+)."""
        if self.mc is None or not self.connected:
            return None
        try:
            return await self.mc.commands.req_owner_info_sync(public_key)
        except Exception as exc:
            log_exception("repeater.RepeaterMixin.repeater_owner_info", exc)
            return None

    async def repeater_cli(self, public_key, command, timeout=15):
        """Sends a CLI command to a repeater and waits for the reply.

        MeshCore's remote CLI: the command is sent as a DM with
        txt_type=CLI_DATA (1); the repeater runs it in its CommonCLI and
        replies with a single DM with txt_type=CLI_DATA. The protocol has
        no request-id — correlation happens on the sender's pubkey prefix,
        so the commands are serialized (_cli_lock): one at a time. Without
        a valid login (ACL) the repeater silently drops commands → timeout.

        Returns:
            The reply text (str), or None on timeout/error/offline.
        """
        if self.mc is None or not self.connected:
            return None

        prefix = public_key[:12].lower()
        received = asyncio.Event()
        box = {}
        # The protocol has no request-id, so a delayed reply from a
        # previous (timed-out) command would otherwise be accepted as
        # this command's reply. We stamp the send time and drop anything
        # dispatched before it; correlation after the send is
        # best-effort on the pubkey prefix alone.
        sent_mono = [None]

        async def on_reply(event):
            msg = event.payload or {}
            if msg.get("txt_type") != 1:  # CLI_DATA
                return
            if (msg.get("pubkey_prefix") or "").lower() != prefix:
                return
            if sent_mono[0] is not None:
                # Reply surfaced before we sent this command: stale.
                if asyncio.get_running_loop().time() < sent_mono[0]:
                    return
            box["text"] = msg.get("text", "")
            received.set()

        async with self._cli_lock:
            # Subscribe inside the lock: a subscription taken before another
            # in-progress command would catch that command's reply as its own.
            sub = self.mc.subscribe(EventType.CONTACT_MSG_RECV, on_reply)
            try:
                sent_mono[0] = asyncio.get_running_loop().time()
                res = await self.mc.commands.send_cmd(
                    public_key, command, dst_type=AdvType.REPEATER.value
                )
                if res.type == EventType.ERROR:
                    return None

                # The firmware's suggested_timeout is in ms (×800 units);
                # fallback 15 s, everything capped by the timeout parameter
                suggested = (res.payload or {}).get("suggested_timeout", 0)
                wait = suggested / 800 if suggested else 15.0
                wait = min(wait, timeout)

                try:
                    await asyncio.wait_for(received.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    return None

                return box.get("text")
            except Exception as exc:
                log_exception("repeater.RepeaterMixin.repeater_cli", exc)
                return None
            finally:
                if self.mc is not None:
                    self.mc.unsubscribe(sub)
