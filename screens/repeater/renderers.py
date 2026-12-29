import re

from rich.markup import escape
from rich.text import Text

from widgets.full_width_table import FullWidthDataTable

from .constants import PERM_ROLES
from .formatting import _fmt_airtime, _fmt_num, _fmt_reading, _fmt_timeago


class SectionRenderers:
    """One renderer per dashboard section; editing will be built on them."""

    # ---------- Renderers (one per section; editing will be built on them later) ----------

    @staticmethod
    def _sep_row():
        """Dim horizontal separator row for the status table."""
        return Text("─" * 10, style="dim")

    def _fmt_airtime(self, secs):
        """Thin wrapper around the module-level formatter in
        formatting.py, kept so the historical method-call API
        (e.g. tests) keeps working."""
        return _fmt_airtime(secs)

    def _render_status(self, data):
        table = self.query_one("#rep_status", FullWidthDataTable)
        table.clear(columns=True)

        if not data:
            table.add_columns("Field", Text("Value", justify="right"))
            table.add_row("-", "No response from repeater")
            return

        sep = self._sep_row()
        rows = [
            ("Battery", f"{data.get('bat') / 1000:.2f} V"),
            ("Uptime", _fmt_timeago(data.get('uptime'))),
            ("Airtime TX", _fmt_airtime(data.get('airtime'))),
            ("Airtime RX", _fmt_airtime(data.get('rx_airtime'))),
            (sep, ""),
            ("Noise floor", f"{data.get('noise_floor')} dBm"),
            ("Last RSSI", f"{data.get('last_rssi')} dBm"),
            ("Last SNR", f"{data.get('last_snr')} dB"),
            (sep, ""),
            ("RX/TX", f"{_fmt_num(data.get('nb_recv'))} recv / "
                      f"{_fmt_num(data.get('nb_sent'))} sent"),
            ("Flood RX/TX", f"{_fmt_num(data.get('recv_flood'))} / "
                            f"{_fmt_num(data.get('sent_flood'))}"),
            ("Direct RX/TX", f"{_fmt_num(data.get('recv_direct'))} / "
                             f"{_fmt_num(data.get('sent_direct'))}"),
            ("Dups", f"{_fmt_num(data.get('direct_dups'))} direct / "
                     f"{_fmt_num(data.get('flood_dups'))} flood"),
        ]
        if data.get("recv_errors") is not None:
            errors = data.get('recv_errors')
            # Errors as a share of the received packets
            nb_recv = data.get('nb_recv') or 0
            pct = f" ({errors / nb_recv * 100:.0f}%)" if nb_recv else ""
            rows.append(("RX errors", f"{_fmt_num(errors)}{pct}"))

        # Field-kolumnen anpassas till innehållet; Value tar resten
        field_w = max([len("Field"), *(len(str(f)) for f, _ in rows)])
        table.add_column("Field", width=field_w)
        table.add_column(Text("Value", justify="right"))

        for field, value in rows:
            table.add_row(field, Text(value, justify="right"))

    def _render_telemetry(self, data):
        table = self.query_one("#rep_telemetry", FullWidthDataTable)
        table.clear(columns=True)

        # req_telemetry_sync returns the readings list directly
        # (old dict format with "lpp" key kept as fallback)
        if isinstance(data, list):
            readings = data
        else:
            readings = (data or {}).get("lpp") or []
        if not readings:
            table.add_columns("Ch", "Sensor", "Value")
            table.add_row("-", "No telemetry readings", "-")
            return

        channels = [str(r.get("channel", "-")) for r in readings]
        # Ch-kolumnen anpassas till innehållet; Sensor/Value tar resten
        table.add_column("Ch", width=max(len("Ch"), *(len(c) for c in channels)))
        table.add_columns("Sensor", "Value")

        for r in readings:
            table.add_row(
                str(r.get("channel", "-")),
                str(r.get("type", "?")),
                _fmt_reading(r.get("type"), r.get("value")),
            )

    def _render_acl(self, data):
        table = self.query_one("#rep_acl", FullWidthDataTable)
        table.clear(columns=True)
        table.add_columns("Node", "Role")

        # req_acl_sync returns the ACL list directly
        # (old dict format with "acl_data" key kept as fallback)
        if isinstance(data, list):
            entries = data
        else:
            entries = (data or {}).get("acl_data") or []
        if not entries:
            table.add_row("-", "ACL empty or no response")
            return

        client = self.repeater.client
        for entry in entries:
            key = entry.get("key", "")
            # ACL keys are prefixes (12 hex chars); the name is looked up
            # in the local contact book, otherwise fall back to the key
            name = client.contact_name(key) or key
            role = PERM_ROLES.get(entry.get("perm", 0) & 0x03, "?")
            table.add_row(name, role)

    def _render_regions(self, data):
        if not data:
            return "[dim]No response (the CLI requires a login)[/dim]"
        # The CLI "region" command returns an indented tree, one space
        # per level, with "F" marking flood-allowed regions and "^" the
        # home region, e.g.:
        #   * F
        #   cz
        #    cz-jmk F
        # Rebuild the tree from the indentation and render it with
        # box-drawing characters (├─ └─ │).
        entries = []
        for raw in str(data).splitlines():
            if not raw.strip():
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            line = raw.strip()
            # Firmware format is "name[^][ F]": strip the flood flag first,
            # then the home marker (region names can't contain ^ or spaces).
            flag = ""
            m = re.search(r"(?:\s|\[)F\]?$", line)
            if m:
                flag = line[m.start():].strip()  # "F" or "[F]"
                line = line[:m.start()].rstrip()
            home = ""
            if line.endswith("^"):
                home = "^"
                line = line[:-1].rstrip()
            label = escape(line)
            if home:
                label += " [yellow]^[/yellow]"
            if flag:
                label += " [green]F[/green]"
            entries.append((indent, {"label": label, "children": []}))

        if not entries:
            return "[dim]No regions configured[/dim]"

        # Normalize indentation to depth levels (robust vs indent width)
        depth_of = {ind: i for i, ind in enumerate(sorted({i for i, _ in entries}))}

        # Rebuild the parent/child structure
        roots = []
        stack = []  # (depth, node)
        for indent, node in entries:
            depth = depth_of[indent]
            while stack and stack[-1][0] >= depth:
                stack.pop()
            if stack:
                stack[-1][1]["children"].append(node)
            else:
                roots.append(node)
            stack.append((depth, node))

        def render(nodes, prefix):
            lines = []
            for i, node in enumerate(nodes):
                last = i == len(nodes) - 1
                lines.append(prefix + ("└─ " if last else "├─ ") + node["label"])
                lines.extend(
                    render(node["children"], prefix + ("   " if last else "│  "))
                )
            return lines

        out = []
        for node in roots:  # root (wildcard "*") printed without connector
            out.append(node["label"])
            out.extend(render(node["children"], ""))
        out.append("[dim]F = flood allowed · ^ = home region[/dim]")
        return "\n".join(out)

    def _render_neighbors(self, data):
        table = self.query_one("#rep_neighbors", FullWidthDataTable)

        # Clear previous content and columns
        table.clear(columns=True)

        table.add_columns("Neighbor", "SNR", Text("Last seen", justify="right"))

        if not data:
            table.add_row("No response", "-", Text("-", justify="right"))
            return

        client = self.repeater.client
        neighbours = data.get("neighbours") or []
        total = data.get("neighbours_count", len(neighbours))

        # Sortera på SNR, högst först; saknas SNR hamnar sist
        neighbours.sort(
            key=lambda n: n.get("snr") if isinstance(n.get("snr"), (int, float)) else float("-inf"),
            reverse=True,
        )

        for n in neighbours:
            key = n.get("pubkey", "")
            name = client.contact_name(key) or key

            snr = n.get("snr", "?")
            secs_ago = n.get("secs_ago", "?")

            table.add_row(
                name,
                str(snr),
                Text(_fmt_timeago(secs_ago), justify="right")
            )

        if not neighbours:
            table.add_row("No neighbors found", "-", Text("-", justify="right"))

    def _render_owner(self, data):
        table = self.query_one("#rep_owner", FullWidthDataTable)
        table.clear(columns=True)
        table.add_columns("Field", "Value")

        if not data:
            table.add_row("-", "No response (requires firmware ver. level 2+)")
            return

        table.add_row("Firmware", str(data.get("firmware_version", "?")))
        table.add_row("Name", str(data.get("name", "?")))
        table.add_row("Owner", str(data.get("owner", "?")))
