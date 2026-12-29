from .paths import name_for_hash, path_hops


class TraceMixin:
    """Trace-to-this-repeater actions for the dashboard."""

    # ---------- Trace to this repeater (result shown as a toast) ----------

    # Minimum wait for a trace result even if the radio suggests less,
    # and extra grace on top of the firmware-suggested round-trip time
    # (same values as the trace page in screens/trace.py).
    _trace_min_timeout_s = 15.0
    _trace_grace_s = 10.0

    def _trace_pubkeys(self):
        """Public keys for the full trace route: forward hops → repeater →
        return hops.

        Built from the repeater's stored contact path (the hops configured
        via the path dialog), e.g. a stored path "b, c" traces as
        us → b → c → repeater → c → b → us. Repeaters without a stored
        path (direct or flood) are traced directly.
        """
        client = self.repeater.client
        contact = None
        if client.mc is not None:
            contact = client.mc.get_contact_by_key_prefix(self.repeater.public_key)
        if contact is None:
            contact = self.repeater.contact
        contact = contact or {}
        stored = path_hops(contact)
        if not stored:
            return [self.repeater.public_key]
        return stored + [self.repeater.public_key] + stored[::-1]

    async def start_trace(self) -> None:
        """Send a trace route through this repeater and toast the result.

        The route follows the repeater's stored contact path (the hops
        configured via the path dialog), forward and back, so the trace
        tests the actual path to the repeater instead of a single direct
        hop.
        """
        client = self.repeater.client

        # One trace at a time; ignore clicks while it is in flight.
        if self._trace_tag is not None:
            return

        if not client.connected or client.mc is None:
            self.app.notify(
                "Radio not connected",
                title="Trace",
                severity="error",
            )
            return

        ok, tag, suggested_timeout = await client.send_trace(
            self._trace_pubkeys()
        )
        if not ok:
            self.app.notify(
                "Trace failed — radio reported an error.",
                title="Trace",
                severity="error",
            )
            return

        self._trace_tag = tag
        client.add_trace_listener(self._on_trace_result)

        wait_s = max(
            self._trace_min_timeout_s,
            (suggested_timeout or 0) / 1000.0 + self._trace_grace_s,
        )
        if self._trace_timer is not None:
            self._trace_timer.stop()
        self._trace_timer = self.set_interval(
            wait_s, self._on_trace_timeout, repeat=False
        )

        self.app.notify(
            f"Tracing to {self.repeater.repeater_name}...",
            title="Trace",
            timeout=wait_s,
        )

    def _stop_trace(self) -> None:
        """Drop the pending trace (used on unmount)."""
        if self._trace_tag is not None:
            self.repeater.client.remove_trace_listener(self._on_trace_result)
            self._trace_tag = None
        if self._trace_timer is not None:
            self._trace_timer.stop()
            self._trace_timer = None

    def _on_trace_result(self, tag, result) -> None:
        """Trace listener callback; runs in the same asyncio loop as the UI."""
        if tag != self._trace_tag:
            return
        self._trace_tag = None
        self.repeater.client.remove_trace_listener(self._on_trace_result)
        if self._trace_timer is not None:
            self._trace_timer.stop()
            self._trace_timer = None
        self.app.notify(
            self._format_trace(result),
            title=f"Trace → {self.repeater.repeater_name}",
            markup=True,
            timeout=15,
        )

    def _on_trace_timeout(self) -> None:
        self._trace_timer = None
        if self._trace_tag is None:
            return
        self._trace_tag = None
        self.repeater.client.remove_trace_listener(self._on_trace_result)
        self.app.notify(
            "No response — the repeater may be out of range.",
            title="Trace",
            severity="warning",
            timeout=10,
        )

    def _format_trace(self, result) -> str:
        """Formats a TRACE_DATA payload as a multi-line toast message."""
        path = result.get("path") or []
        # Last entry is our own hop: SNR to us only, no hash.
        hops = path[:-1] if len(path) > 1 else []
        final = path[-1] if path else {}

        lines = ["[green]Trace complete:[/green]"]
        for i, hop in enumerate(hops, start=1):
            hop_hash = hop.get("hash")
            hop_hash = (
                hop_hash.hex()
                if isinstance(hop_hash, (bytes, bytearray))
                else str(hop_hash or "")
            )
            name = name_for_hash(self.repeater.client.contacts, hop_hash)
            snr = hop.get("snr")
            snr_txt = f"{snr:+.1f} dB" if isinstance(snr, (int, float)) else "?"
            lines.append(f"  {i}. {name}  [dim]{snr_txt}[/dim]")

        snr = final.get("snr")
        snr_txt = f"{snr:+.1f} dB" if isinstance(snr, (int, float)) else "?"
        lines.append(f"  → us  [dim]{snr_txt}[/dim]")
        return "\n".join(lines)

