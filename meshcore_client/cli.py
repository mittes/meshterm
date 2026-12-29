import asyncio

from meshcore import EventType

from meshcore_client.errors import log_exception


def cli_reply_is_error(text):
    """True when a CLI reply means the command was rejected or unknown."""
    if not text:
        return False
    low = text.strip().lower()
    return (
        low.startswith("unknown command")
        or low.startswith("unknown config")
        or low.startswith("??:")
        or low.startswith("error")
        or low.startswith("err:")
        or low.startswith("(err")
    )


def cli_value_from(text):
    """Extract 'value' from a firmware '> value' CLI reply."""
    if not text:
        return None
    # Companion CLI can reflect a two-character 'xx|' request prefix.
    if len(text) > 3 and text[2] == "|":
        text = text[3:].strip()
    if not text.startswith(">"):
        return None
    return text[1:].strip() or None


async def cli_reply(mc, cmd):
    """Run a firmware CLI command on the given connection and return its
    raw reply text.

    Pure function: no offline guard — callers must check the connection
    state (see the client's _cli_reply delegator). Returns None on error
    or timeout. Local companion CLI replies are near-instant; the short
    timeout keeps the UI responsive on firmware that does not implement
    CMD_RUN_CLI_COMMAND at all.
    """
    try:
        res = await asyncio.wait_for(
            mc.commands.run_cli_command(cmd), timeout=3.0
        )
        if res.type == EventType.ERROR:
            return None
        text = (res.payload or {}).get("text", "")
    except Exception as exc:
        log_exception("cli.cli_reply", exc)
        return None
    text = str(text).strip()
    # Companion CLI reflects a two-character 'xx|' request prefix.
    if len(text) > 3 and text[2] == "|":
        text = text[3:].strip()
    return text or None


async def run_cli(mc, cmd):
    """Run a firmware CLI command. Only a CLI_REPLY counts as success -
    the firmware answers plain commands with OK, but run_cli_command
    specifically waits for the CLI reply packet. Error/unknown replies
    still arrive as CLI_REPLY, so check the text as well.

    Pure function: no offline guard — callers must check the connection
    state (see the client's _run_cli delegator)."""
    text = await cli_reply(mc, cmd)
    if text is None or cli_reply_is_error(text):
        return False
    return True


async def get_cli_value(mc, cmd):
    """Run a firmware CLI 'get ...' command and return the reply value.

    The firmware answers supported 'get ...' commands with '> value';
    unknown commands answer 'Unknown command' or '??: ...' (or 'unknown
    config: ...' on older firmware), which are treated as no value.
    Returns None on error or timeout.

    Pure function: no offline guard — callers must check the connection
    state (see the client's _get_cli_value delegator).
    """
    return cli_value_from(await cli_reply(mc, cmd))
