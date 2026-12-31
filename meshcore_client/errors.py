"""Shared diagnostic logging for swallowed exceptions.

Broad except blocks that return False/None or pass are logged via the
"meshterm" logger. Two destinations:

- ``meshterm_errors.log`` in the data dir (attached by :func:`init_error_log`,
  called from main.py): every swallowed exception, with traceback, at WARNING
  level. This is always on, so reconnect storms and similar failures stay
  visible during normal UI operation without enabling debug logging.
- ``meshterm_debug.log`` with MESHTERM_DEBUG=1: full DEBUG-level diagnostics
  including raw radio frames.

Nothing is ever written to stderr: that would corrupt the Textual display.
"""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LOG = logging.getLogger("meshterm")
# Suppress logging.lastResort: without this, WARNING records with no
# handlers anywhere would be printed to stderr and corrupt the Textual
# display. Real output goes through the file handler attached by
# init_error_log (or root handlers when MESHTERM_DEBUG is on).
_LOG.addHandler(logging.NullHandler())

# Maximum size of the error log before rotation (and how many backups to keep).
_ERROR_LOG_MAX_BYTES = 1_000_000
_ERROR_LOG_BACKUPS = 2


def init_error_log(data_dir) -> None:
    """Attach the rotating error-log file handler (idempotent).

    Call once at startup with the configured data directory. Failures to
    create the file are swallowed: diagnostics must never take the app down.
    """
    if any(isinstance(h, RotatingFileHandler) for h in _LOG.handlers):
        return
    path = Path(data_dir).expanduser() / "meshterm_errors.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            path,
            maxBytes=_ERROR_LOG_MAX_BYTES,
            backupCount=_ERROR_LOG_BACKUPS,
            encoding="utf-8",
        )
    except OSError:
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    _LOG.addHandler(handler)


def log_exception(context: str, exc: BaseException) -> None:
    """Log a caught exception with its context and traceback (WARNING)."""
    _LOG.warning("%s: %s: %s", context, type(exc).__name__, exc, exc_info=True)


def log_warning(context: str, message: str) -> None:
    """Log a non-exception problem (WARNING), e.g. a failed radio command."""
    _LOG.warning("%s: %s", context, message)
