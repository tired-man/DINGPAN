"""Custom SQLAlchemy column types ensuring SQLite & PostgreSQL parity."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime
from sqlalchemy.types import TypeDecorator

from app.timezone import SHANGHAI_TZ, to_shanghai


class ShanghaiDateTime(TypeDecorator):
    """Stores timezone-normalized Asia/Shanghai datetimes cleanly on SQLite & PostgreSQL.

    - On PostgreSQL: stores as TIMESTAMP WITH TIME ZONE in Asia/Shanghai.
    - On SQLite: stores as ISO naive string representing Asia/Shanghai wall-clock time
      and re-attaches ZoneInfo('Asia/Shanghai') on read.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        sh = to_shanghai(value)
        assert sh is not None
        if dialect.name == "sqlite":
            return sh.replace(tzinfo=None)
        return sh

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=SHANGHAI_TZ)
        return value.astimezone(SHANGHAI_TZ)
