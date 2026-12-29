"""Shared helpers for working with a contact's stored routing path.

The path is stored on the contact as a hex string of concatenated hop
hashes; each hop is path-hash-mode + 1 bytes = 2*(mode+1) hex chars.
Both the trace route builder (trace.py) and the path editor prefill
(login.py) need to split that string into hops, and to map a hop hash
back to a contact name from the local contact book.
"""


def path_hops(contact):
    """Split a contact's out_path into hop hashes, in order.

    Returns an empty list for contacts without a stored path (direct
    or flood routing).
    """
    hops = contact.get("out_path_len", -1)
    path = contact.get("out_path") or ""
    if hops <= 0 or not path:
        return []
    size = 2 * (max(contact.get("out_path_hash_mode", 0), 0) + 1)
    chunks = [path[i : i + size] for i in range(0, min(len(path), hops * size), size)]
    return [h for h in chunks if h]


def hop_label(contacts, hop_hash):
    """Contact name for a path hash, or the hash itself if unknown."""
    for pubkey in contacts:
        if pubkey.lower().startswith(hop_hash.lower()):
            name = (contacts.get(pubkey) or {}).get("adv_name")
            if name:
                return name
    return hop_hash


def name_for_hash(contacts, hop_hash):
    """Map a path hash (pubkey prefix) to a known contact name.

    Falls back to the matched pubkey's first 12 chars when the contact
    has no adv_name, and to "?(<hash>)" when no contact matches.
    """
    for pubkey in contacts:
        if pubkey.lower().startswith(hop_hash.lower()):
            contact = contacts.get(pubkey) or {}
            return contact.get("adv_name") or pubkey[:12]
    return f"?({hop_hash})" if hop_hash else "?"
