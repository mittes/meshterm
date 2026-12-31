from meshcore import EventType

from meshcore_client.errors import log_exception


class SettingsMixin:
    """Radio settings, position, flood scope and private-key management."""

    async def save_radio_settings(self, name, freq, bw, sf, cr, tx_power):
        if self.mc is None or not self.connected:
            return False

        try:
            res = await self.mc.commands.set_radio(freq, bw, sf, cr)
            if res.type == EventType.ERROR:
                return False

            res = await self.mc.commands.set_tx_power(tx_power)
            if res.type == EventType.ERROR:
                return False

            res = await self.mc.commands.set_name(name)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("settings.SettingsMixin.save_radio_settings", exc)
            return False

        self.node_info.update(
            {
                "name": name,
                "radio_freq": freq,
                "radio_bw": bw,
                "radio_sf": sf,
                "radio_cr": cr,
                "tx_power": tx_power,
            }
        )
        return True

    async def get_current_settings(self):
        """Read the radio's current values for the Settings screen fields.

        Returns a dict with any of:
            path_hash        int  0-2 (device query payload)
            flood_scope      str       (empty/absent when no scope is set)
            advert_loc_share bool      (CLI 'get advert.loc')
            lat / lon        float     (CLI 'get lat' / 'get lon')
        Values the radio cannot report are simply absent, so callers can
        keep their 'empty = unchanged' semantics.
        """
        out = {}
        if self.mc is None or not self.connected:
            return out

        # Path hash size comes from the device query payload.
        try:
            out["path_hash"] = await self.mc.commands.get_path_hash_mode()
        except Exception as exc:
            log_exception("settings.SettingsMixin.get_current_settings", exc)
            pass

        # Default flood scope: an empty payload means no scope is set.
        try:
            res = await self.mc.commands.get_default_flood_scope()
            if res.type != EventType.ERROR:
                scope = (res.payload or {}).get("scope_name") or ""
                if scope:
                    out["flood_scope"] = scope
        except Exception as exc:
            log_exception("settings.SettingsMixin.get_current_settings", exc)
            pass

        # The rest are firmware CLI 'get' commands replying '> value'.
        v = await self._get_cli_value("get advert.loc")
        if v is not None:
            out["advert_loc_share"] = v.lower() == "share"

        # Stored coordinates; 0/0 means the radio has no position set.
        lat = await self._get_cli_value("get lat")
        lon = await self._get_cli_value("get lon")
        try:
            lat_f, lon_f = float(lat), float(lon)
        except (TypeError, ValueError):
            lat_f = lon_f = None
        if lat_f is not None and not (lat_f == 0 and lon_f == 0):
            out["lat"] = lat_f
            out["lon"] = lon_f

        return out

    async def set_position(self, lat, lon):
        """Set the node's manual coordinates in degrees."""
        if self.mc is None or not self.connected:
            return False
        try:
            res = await self.mc.commands.set_coords(lat, lon)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("settings.SettingsMixin.set_position", exc)
            return False
        return True

    async def sync_position_from_gps(self):
        """Ask the firmware to adopt the current GPS fix as node location."""
        return await self._run_cli("gps setloc")

    async def set_advert_location(self, share):
        """Share (1) or hide (0) the stored location in adverts."""
        if self.mc is None or not self.connected:
            return False
        try:
            res = await self.mc.commands.set_advert_loc_policy(1 if share else 0)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("settings.SettingsMixin.set_advert_location", exc)
            return False
        return True

    async def set_path_hash_mode(self, mode):
        """Path hash size: 0 = 1 byte, 1 = 2 bytes, 2 = 3 bytes."""
        if self.mc is None or not self.connected:
            return False
        try:
            res = await self.mc.commands.set_path_hash_mode(mode)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("settings.SettingsMixin.set_path_hash_mode", exc)
            return False
        return True

    async def set_contact_direct(self, public_key):
        """Sets the contact's routing path to direct (0 hops, CMD 0x09).

        Direct means the radio sends to the contact without going
        through any repeater — the opposite of flood, where every
        node repeats the message.
        """
        if self.mc is None or not self.connected:
            return False
        contact = self.get_contact_by_key_prefix(public_key)
        if not contact:
            return False
        if len(contact.get("public_key", "")) < 64:
            return False
        try:
            mode = await self.mc.commands.get_path_hash_mode()
        except Exception as exc:
            log_exception("settings.SettingsMixin.set_contact_direct", exc)
            mode = 0
        try:
            res = await self.mc.commands.update_contact(contact, path="", path_hash_mode=mode)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("settings.SettingsMixin.set_contact_direct", exc)
            return False
        await self.load_contacts()
        return True

    async def reset_contact_path(self, public_key):
        """Clears a contact's saved routing path on the device (CMD 0x0d).

        The radio then floods messages to the contact again instead of
        using a possibly stale path (e.g. one saved by another app).
        The local contact dict is updated by meshcore_py itself.
        """
        if self.mc is None or not self.connected:
            return False
        try:
            key = bytes.fromhex(public_key)
            if len(key) < 32:
                # reset_path needs the full 32-byte key; resolve it via
                # the contact book when the caller only has a prefix.
                contact = self.get_contact_by_key_prefix(public_key)
                if contact:
                    key = bytes.fromhex(contact.get("public_key", ""))
            if len(key) < 32:
                return False
            res = await self.mc.commands.reset_path(key)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("settings.SettingsMixin.reset_contact_path", exc)
            return False
        return True

    async def set_contact_path(self, public_key, path):
        """Saves a manually entered routing path for a contact (CMD 0x09).

        ``path`` is a comma-separated list of hops, each either a name
        found in the contact book (e.g. "Home, Office") or a raw hex
        path hash. Every hop is cut to the device's path-hash size
        (mode + 1 bytes, mode from the device query). Use
        reset_contact_path() to clear the path instead.
        """
        if self.mc is None or not self.connected:
            return False

        # update_contact writes the device's full contact record.
        contact = self.get_contact_by_key_prefix(public_key)
        if not contact:
            return False
        if len(contact.get("public_key", "")) < 64:
            return False

        hops = [h.strip() for h in path.split(",") if h.strip()]
        if not hops or len(hops) > 63:
            return False

        # The firmware stores one path hash per hop, mode + 1 bytes each.
        try:
            mode = await self.mc.commands.get_path_hash_mode()
        except Exception as exc:
            log_exception("settings.SettingsMixin.set_contact_path", exc)
            mode = 0
        size = 2 * (mode + 1)  # hex chars per hop

        raw = ""
        for hop in hops:
            if len(hop) == size and all(c in "0123456789abcdefABCDEF" for c in hop):
                raw += hop.lower()
                continue
            other = self.get_contact_by_name(hop)
            if not other:
                return False  # unknown hop name
            pubkey = other.get("public_key", "")
            if len(pubkey) < size:
                return False
            raw += pubkey[:size].lower()

        try:
            res = await self.mc.commands.change_contact_path(contact, raw, path_hash_mode=mode)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("settings.SettingsMixin.set_contact_path", exc)
            return False

        await self.load_contacts()
        return True

    async def set_default_flood_scope(self, scope):
        """Default region scope for adverts/messages. None resets it."""
        if self.mc is None or not self.connected:
            return False
        try:
            res = await self.mc.commands.set_default_flood_scope(scope or None)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("settings.SettingsMixin.set_default_flood_scope", exc)
            return False
        self.register_scope(scope)
        return True

    def register_scope(self, scope):
        """Teach the meshcore parser to recognize a scope name.

        The parser only tags a received packet with a scope when the
        name's derived key matches the packet's transport code; an
        unregistered name leaves the ``scope`` field of incoming channel
        messages unset.
        """
        if self.mc is None or not scope or scope in ("*", "0", "None"):
            return
        try:
            self.mc.add_known_scope(scope)
        except Exception as exc:
            log_exception("settings.SettingsMixin.register_scope", exc)

    async def _register_known_scopes(self):
        """Re-register every known scope on connect.

        The parser lives on the per-connection MeshCore instance, so
        the scope registry is empty after every reconnect.
        """
        try:
            res = await self.mc.commands.get_default_flood_scope()
            if res.type != EventType.ERROR:
                self.register_scope((res.payload or {}).get("scope_name"))
        except Exception as exc:
            log_exception("settings.SettingsMixin._register_known_scopes", exc)
        store = getattr(self, "store", None)
        if store is not None:
            for scope in store.all_channel_scopes():
                self.register_scope(scope)

    async def set_private_key(self, key_hex):
        if self.mc is None or not self.connected:
            return False

        try:
            # The firmware's import (CMD 0x18) requires 64 bytes in the
            # orlp/ed25519 expanded format: clamped scalar + signing prefix
            # taken from SHA-512(seed)
            key = bytes.fromhex(key_hex)
            if len(key) != 64:
                return False
            res = await self.mc.commands.import_private_key(key)
            if res.type == EventType.ERROR:
                return False
        except Exception as exc:
            log_exception("settings.SettingsMixin.set_private_key", exc)
            return False

        try:
            # Fire-and-forget: the device may stop responding right after reboot
            await self.mc.commands.reboot()
        except Exception as exc:
            log_exception("settings.SettingsMixin.set_private_key", exc)
            pass

        return True

    async def export_private_key(self):
        """Returns the device's private key as 128 hex characters (64 bytes,
        orlp/ed25519 expanded format), or None if the export fails
        or is disabled in the firmware."""
        if self.mc is None or not self.connected:
            return None

        try:
            res = await self.mc.commands.export_private_key()
            if res.type == EventType.PRIVATE_KEY:
                return res.payload["private_key"].hex()
        except Exception as exc:
            log_exception("settings.SettingsMixin.export_private_key", exc)
            pass

        return None
