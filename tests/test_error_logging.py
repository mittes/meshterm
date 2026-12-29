"""Regression test: swallowed exceptions are logged via the meshterm logger."""
import logging
import os
import sys

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from meshcore_client.errors import log_exception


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
        assert rec.levelno == logging.DEBUG, "must be DEBUG level"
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

    print("OK   error logging test passed")


main()
