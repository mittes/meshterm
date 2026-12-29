"""Regression test: swallowed exceptions are logged via the meshterm logger.

log_exception logs at WARNING so failures (reconnect storms, etc.) are
visible in meshterm_errors.log during normal operation — never on stderr.
"""
import logging
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore_client.errors import init_error_log, log_exception


class Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


def main():
    logger = logging.getLogger("meshterm")
    capture = Capture()
    logger.addHandler(capture)
    old_level = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        try:
            raise ValueError("boom")
        except ValueError as exc:
            log_exception("settings.SettingsMixin.save_radio_settings", exc)

        assert len(capture.records) == 1, "one record expected"
        rec = capture.records[0]
        assert rec.levelno == logging.WARNING, "must be WARNING level"
        assert "settings.SettingsMixin.save_radio_settings" in rec.getMessage()
        assert "ValueError" in rec.getMessage()
        assert rec.exc_info is not None and rec.exc_info[0] is ValueError

        # Handler removed -> nothing crashes, no stderr noise
        logger.removeHandler(capture)
        log_exception("x.y", RuntimeError("quiet"))
    finally:
        logger.removeHandler(capture)
        logger.setLevel(logging.NOTSET)
        logger.level = old_level

    # init_error_log: writes WARNING records to <data_dir>/meshterm_errors.log
    import tempfile
    from logging.handlers import RotatingFileHandler

    from meshcore_client.errors import _LOG

    with tempfile.TemporaryDirectory() as tmp:
        had_handler = any(isinstance(h, RotatingFileHandler) for h in _LOG.handlers)
        if had_handler:
            _LOG.handlers = [
                h for h in _LOG.handlers
                if not isinstance(h, RotatingFileHandler)
            ]
        init_error_log(tmp)
        init_error_log(tmp)  # idempotent: exactly one RotatingFileHandler
        rh = [h for h in _LOG.handlers if isinstance(h, RotatingFileHandler)]
        assert len(rh) == 1, "init_error_log must be idempotent"
        log_exception("startup.connect", OSError("radio gone"))
        for h in rh:
            h.flush()
        with open(os.path.join(tmp, "meshterm_errors.log"), encoding="utf-8") as f:
            content = f.read()
        assert "startup.connect" in content and "OSError" in content
        _LOG.removeHandler(rh[0])

    print("OK   error logging test passed")


main()
