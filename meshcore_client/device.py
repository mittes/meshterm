import logging

from meshcore import EventType

from meshcore_client.errors import log_exception

logger = logging.getLogger("meshterm")


class DeviceMixin:
    """Device info plus contact/channel book: reads, lookups and CRUD."""

    async def query_device_info(self):
        """Query the device for its info (CMD 0x16 0x03) and store it.

        The payload contains firmware version, max_contacts, max_channels,
        model, etc. (fields depend on firmware version).
        """
        if self.mc is None:
            return False

        try:
            result = await self.mc.commands.send_device_query()
        except Exception as exc:
            log_exception("device.DeviceMixin.query_device_info", exc)
            return False

        if result.type == EventType.DEVICE_INFO:
            self.device_info = result.payload or {}
            return True

        return False

    @property
    def max_channels(self):
        """Number of channel slots the device supports (8 if unknown)."""
        return self.device_info.get("max_channels", 8)

    async def load_contacts(self):
        if self.mc is None:
            return
        try:
            result = await self.mc.commands.get_contacts()
        except Exception as exc:
            # A transient command error must not tear down the whole
            # connection — log and keep the cached book instead.
            log_exception("device.DeviceMixin.load_contacts", exc)
            return
        if result.type == EventType.ERROR:
            logger.warning("Error getting contacts: %s", result.payload)
        else:
            self.contacts = result.payload or {}

    async def load_channels(self):
        """Rebuild the channel book from the radio.

        Always starts from an empty dict so channels from a previous radio
        (or deleted on the device) cannot linger across reconnects. A failing
        slot is skipped, not fatal: one bad slot must not truncate the book.
        """
        if self.mc is None:
            return
        fresh = {}
        for idx in range(self.max_channels):
            try:
                res = await self.mc.commands.get_channel(idx)
            except Exception as exc:
                log_exception(f"device.DeviceMixin.load_channels[{idx}]", exc)
                continue

            if res.type == EventType.ERROR:
                logger.warning("channel %d: %s", idx, res.payload)
                continue
            if res.payload.get("channel_name") == "":
                # Empty slot (e.g. a deleted channel): keep scanning,
                # later slots may still be in use.
                continue

            fresh[idx] = res.payload
        self.channels = fresh

    def get_contact_by_key_prefix(self, public_key):
        """Single contact lookup for the UI: live radio book, cached fallback.

        mc's in-memory book is authoritative while connected (it also sees
        adverts); client.contacts is the last snapshot from get_contacts(),
        which keeps lookups working while disconnected or after reconnect.
        """
        if not public_key:
            return None
        if self.mc is not None:
            try:
                contact = self.mc.get_contact_by_key_prefix(public_key)
                if contact:
                    return contact
            except AttributeError:
                pass
        needle = public_key.lower()
        for key, contact in (self.contacts or {}).items():
            full = (contact.get("public_key") or key).lower()
            if full.startswith(needle):
                return contact
        return None

    def get_contact_by_name(self, name):
        """Look up a contact by its advertised name (live book or snapshot)."""
        if not name:
            return None
        if self.mc is not None:
            try:
                contact = self.mc.get_contact_by_name(name)
                if contact:
                    return contact
            except AttributeError:
                pass
        for contact in (self.contacts or {}).values():
            if (contact.get("adv_name") or "").lower() == name.lower():
                return contact
        return None

    async def get_channel_name_by_idx(self, channel):
        if self.mc is None:
            return "Unknown"

        result = await self.mc.commands.get_channel(channel)

        if result.type == EventType.ERROR:
            return "Unknown"

        return result.payload.get("channel_name", "Unknown")

    def contact_name(self, public_key):
        """Synchronous name lookup: own node -> contact book.

        Works with both full keys and prefixes (prefix matching).
        Returns None if the node is not found — the caller can then fall
        back to the key. Used by the repeater dashboard's renderers, which
        are synchronous.
        """
        if not public_key:
            return None

        # The own key is not in the contact book (the node is not its own
        # contact) — it lives in node_info from SELF_INFO/appstart.
        # Callers may pass a prefix (ACL: 12 chars, neighbors: 8),
        # so we match with own_key.startswith(received).
        own_key = (self.node_info or {}).get("public_key") or ""
        if own_key and own_key.lower().startswith(public_key.lower()):
            return (self.node_info or {}).get("name") or None

        contact = self.get_contact_by_key_prefix(public_key)
        if contact:
            return contact.get("adv_name") or None
        return None

    async def get_contact_name_by_pub(self, public_key):
        name = self.contact_name(public_key)
        return name if name else "Unknown"

    def add_contact_update_listener(self, pubkey_prefix, callback):
        """Register an async callback for book changes on one contact.

        Chat tabs use this to refresh their path label when the radio
        learns a new route. The key is the contact's public-key prefix;
        updates whose full key starts with it are dispatched.
        """
        listeners = self._contact_update_listeners.setdefault(pubkey_prefix, [])
        if callback not in listeners:
            listeners.append(callback)
        return callback

    def remove_contact_update_listener(self, pubkey_prefix, callback):
        listeners = self._contact_update_listeners.get(pubkey_prefix)
        if listeners and callback in listeners:
            listeners.remove(callback)

    async def dispatch_contact_update(self, public_key):
        """Wake the listeners watching a contact whose book entry changed."""
        pub = (public_key or "").lower()
        for prefix, callbacks in list(self._contact_update_listeners.items()):
            if not pub.startswith(prefix.lower()):
                continue
            for callback in list(callbacks):
                try:
                    await callback(self.get_contact_by_key_prefix(public_key))
                except Exception as exc:
                    log_exception("device.dispatch_contact_update", exc)

    async def refresh_contact(self, public_key):
        """Re-read the contact book, then notify watchers of this contact.

        Route data lives only in the radio's book, so anything that may
        have changed it (an ACK, a path-update push) has to re-fetch
        before the UI can show the current path.
        """
        await self.load_contacts()
        await self.dispatch_contact_update(public_key)

    async def handle_path_update_event(self, event):
        """The radio learned or changed a contact's route (CMD 0x81).

        The push carries only the public key — the new path fields are
        in the contact book — so re-fetch the book and wake anyone
        displaying that contact's route.
        """
        pub = (event.attributes or {}).get("public_key") or (event.payload or {}).get("public_key")
        if not pub:
            return
        await self.refresh_contact(pub)

    async def send_advert(self, flood=False):
        """Broadcast this node's advertisement.

        flood=False sends a zero-hop advert (reaches direct neighbours),
        flood=True floods it across the mesh. Returns True on success.
        """
        if self.mc is None or not self.connected:
            return False
        result = await self.mc.commands.send_advert(flood=flood)
        return result.type != EventType.ERROR

    async def add_channel(self, idx, name, secret):
        """Write a channel to the device via set_channel (CMD 0x20)."""
        if self.mc is None or not self.connected:
            return False

        if secret is not None and isinstance(secret, str):
            secret = secret.encode("utf-8")

        try:
            res = await self.mc.commands.set_channel(idx, name, secret)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("device.DeviceMixin.add_channel", exc)
            return False

        await self.load_channels()
        return True

    async def delete_channel(self, idx):
        """Delete a channel from the device.

        The companion protocol has no dedicated delete command: the
        firmware treats a channel with an empty name as deleted — the
        same convention load_channels uses to detect free slots
        (channel_name == ""). The secret is irrelevant in that case,
        zero bytes are sent explicitly to skip the library's
        auto-hash.

        Channel 0 is the firmware's built-in Public channel and cannot
        be deleted; the call is refused there.
        """
        if idx == 0:
            return False

        if self.mc is None or not self.connected:
            return False

        try:
            res = await self.mc.commands.set_channel(idx, "", b"\x00" * 16)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("device.DeviceMixin.delete_channel", exc)
            return False

        # Drop the slot and its unread buffer immediately; load_channels()
        # rebuilds the whole book from the radio on the next refresh.
        self.channels.pop(idx, None)
        self.channels_messages.pop(idx, None)
        return True

    async def add_contact(self, public_key_hex, name, contact_type=1):
        """Write a contact to the device via update_contact (CMD 0x09).

        The record is a manual contact with no path and no advertisement
        data. ``contact_type`` is the MeshCore contact type number
        (1 = CLI, 2 = REP, 3 = ROOM).
        """
        if self.mc is None or not self.connected:
            return False

        contact = {
            "public_key": public_key_hex,
            "type": contact_type,
            "flags": 0,
            "out_path": "",
            "out_path_len": -1,
            "out_path_hash_mode": 0,
            "adv_name": name,
            "last_advert": 0,
            "adv_lat": 0.0,
            "adv_lon": 0.0,
        }

        # Some firmwares reject manual contact adds unless this setting
        # is enabled; ignore failures (older firmware may not know it).
        try:
            await self.mc.commands.set_manual_add_contacts(True)
        except Exception as exc:
            log_exception("device.DeviceMixin.add_contact", exc)
            pass

        try:
            res = await self.mc.commands.update_contact(contact)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("device.DeviceMixin.add_contact", exc)
            return False

        await self.load_contacts()
        return True

    async def delete_contact(self, public_key_hex):
        """Delete a contact (or repeater) from the device contact book.

        ``public_key_hex`` is the full 32-byte key in hex. The firmware
        command needs the full key, so the contact is looked up in the
        in-memory book by its 12-char prefix. Repeaters are contacts
        too, so the same call removes them.
        """
        if self.mc is None or not self.connected:
            return False

        prefix = public_key_hex[:12].lower()
        contact = None
        for c in self.contacts.values():
            if (c.get("public_key") or "")[:12].lower() == prefix:
                contact = c
                break
        if contact is None:
            return False

        try:
            res = await self.mc.commands.remove_contact(bytes.fromhex(contact.get("public_key")))
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("device.DeviceMixin.delete_contact", exc)
            return False

        # Drop buffered messages for the contact and reload the book so
        # the device stays the source of truth.
        self.contacts_messages.pop(prefix, None)
        await self.load_contacts()
        return True
