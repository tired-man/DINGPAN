"""Logging configuration strictly formatted in Asia/Shanghai time."""

from __future__ import annotations

import logging
import sys
from datetime import datetime

from app.timezone import SHANGHAI_TZ


class ShanghaiFormatter(logging.Formatter):
    """Log formatter that always renders timestamps in Asia/Shanghai."""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        dt = datetime.fromtimestamp(record.created, tz=SHANGHAI_TZ)
        if datefmt:
            return dt.strftime(datefmt)
        return dt.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] + " CST"


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    log_level = getattr(logging, level.upper(), logging.INFO)
    root.setLevel(log_level)

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(log_level)
    handler.setFormatter(
        ShanghaiFormatter(
            fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        )
    )

    root.handlers.clear()
    root.addHandler(handler)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.INFO)
