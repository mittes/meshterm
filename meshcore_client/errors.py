"""Shared diagnostic logging for swallowed exceptions.

Broad except blocks that return False/None or pass are logged at DEBUG level
via the "meshterm" logger: visible with MESHTERM_DEBUG=1 in
data_dir/meshterm_debug.log, and silent during normal UI operation so stderr
never corrupts the Textual display.
"""
import logging

_LOG = logging.getLogger("meshterm")


def log_exception(context: str, exc: BaseException) -> None:
    """Log a caught exception with its context and traceback (DEBUG)."""
    _LOG.debug(
        "%s: %s: %s", context, type(exc).__name__, exc, exc_info=True
    )
