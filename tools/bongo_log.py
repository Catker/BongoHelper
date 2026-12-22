"""Bounded, dated runtime logs independent of the visible GUI history."""
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import time


class RuntimeLog:
    def __init__(self, folder=None, *, max_bytes=2 * 1024 * 1024, backups=3):
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        self.path = (Path(folder) if folder is not None else base / "BongoHelper/logs") / "bongo-gui.log"
        self.handler = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.handler = RotatingFileHandler(
                self.path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")
            self.handler.setFormatter(logging.Formatter(
                "[%(asctime)s] [%(name)s] [%(levelname)s] %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S"))
        except OSError:
            # Read-only profiles must not prevent the helper from starting.
            pass

    @property
    def available(self):
        return self.handler is not None

    def write(self, stream, text, level="muted", timestamp=None):
        if self.handler is None:
            return
        severity = {"bad": logging.ERROR, "warn": logging.WARNING}.get(level, logging.INFO)
        record = logging.LogRecord(stream, severity, "", 0, str(text), (), None)
        record.created = time.time() if timestamp is None else timestamp
        try:
            self.handler.emit(record)
        except (OSError, ValueError):
            self.close()

    def close(self):
        if self.handler is not None:
            self.handler.close()
            self.handler = None
