def normalize_ack_code(code):
    """Normalize an ACK code to a canonical string key.

    meshcore currently delivers the ACK event's `code` as a hex string
    and send_msg's `expected_ack` as bytes, but the type contract is not
    guaranteed across versions. Normalizing on both sides (register,
    route, wait) keeps them matched even if one side changes.
    """
    if isinstance(code, (bytes, bytearray)):
        return code.hex()
    return str(code)


def contact_history_prefix(public_key):
    """History-file key for a contact: first 12 lowercase hex chars.

    Inbound messages carry `pubkey_prefix` (6 bytes as hex) while the
    send path only has the full public key; both must map to the same
    key so a contact's history is not split across two files. Bytes are
    accepted defensively in case a future meshcore version delivers
    raw bytes instead of hex.
    """
    if isinstance(public_key, (bytes, bytearray)):
        public_key = public_key.hex()
    return (public_key or "")[:12].lower()


def format_contact_path(contact):
    """En rad som beskriver en kontakts sparade routing-path.

    Path-fälten (out_path/out_path_len/out_path_hash_mode) finns direkt
    i kontaktordboken från meshcore_py. out_path_len == -1 betyder
    flood (ingen path). Returnerar en txt-sträng att visa i UI:t, t.ex.
    "flood (ingen path)" eller "2 hops (ab12cd34)".
    """
    if not contact:
        return "?"
    hops = contact.get("out_path_len", -1)
    if hops == -1:
        return "(Flood)"
    if hops == 0:
        return "(Direkt)"
    mode = contact.get("out_path_hash_mode", 0)
    path = contact.get("out_path") or ""
    # Varje hopp är path-hash_mode+1 bytes = 2*(mode+1) hex-tecken.
    size = 2 * (mode + 1)
    hashes = [path[i : i + size] for i in range(0, min(len(path), hops * size), size)]
    plural = "hop" if hops != 1 else "hops"
    detail = ", ".join(hashes) if hashes else ""
    if detail:
        return f"({hops} {plural} ({detail}))"
    return f"({hops} {plural})"
