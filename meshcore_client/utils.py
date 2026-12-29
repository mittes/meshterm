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
