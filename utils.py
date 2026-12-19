import re


def sanitize_id(name: str) -> str:
    """Make a name safe to use as a Textual widget ID and in click markup."""
    return re.sub(r"[^a-zA-Z0-9_]", "_", name)
