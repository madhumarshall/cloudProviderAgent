"""Logging setup with automatic secret redaction."""

from __future__ import annotations

import logging as _logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from cloudforge.logging.redaction import redact


class RedactingFilter(_logging.Filter):
    def filter(self, record: _logging.LogRecord) -> bool:
        try:
            record.msg = redact(record.getMessage())
            record.args = ()
        except Exception:  # never let logging break the app
            pass
        return True


def setup_logging(log_dir: Path | None = None, verbose: bool = False) -> _logging.Logger:
    """Configure the ``cloudforge`` logger. File logging is best-effort."""
    logger = _logging.getLogger("cloudforge")
    logger.handlers.clear()
    logger.setLevel(_logging.DEBUG if verbose else _logging.INFO)
    logger.propagate = False
    fmt = _logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    if log_dir is not None:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            fh = RotatingFileHandler(
                log_dir / "cloudforge.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8"
            )
            fh.setFormatter(fmt)
            fh.addFilter(RedactingFilter())
            logger.addHandler(fh)
        except OSError:
            pass
    if not logger.handlers:
        logger.addHandler(_logging.NullHandler())
    return logger
