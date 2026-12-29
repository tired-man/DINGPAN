"""Shared in-process runtime status tracker (data status, scheduler status)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from app.timezone import now_shanghai

DataSourceStatus = Literal["Live", "Cached", "Mock"]


@dataclass
class RuntimeState:
    data_status: DataSourceStatus = "Cached"
    active_provider: str = "akshare"
    last_data_update: datetime | None = None
    last_error: str | None = None
    scheduler_running: bool = False
    scheduler_jobs: list[str] = field(default_factory=list)
    last_job_runs: dict[str, str] = field(default_factory=dict)

    def mark_data_status(
        self,
        status: DataSourceStatus,
        provider: str | None = None,
        error: str | None = None,
    ) -> None:
        self.data_status = status
        if provider:
            self.active_provider = provider
        self.last_data_update = now_shanghai()
        self.last_error = error

    def mark_job_run(self, job_id: str) -> None:
        self.last_job_runs[job_id] = now_shanghai().isoformat()


runtime_state = RuntimeState()
