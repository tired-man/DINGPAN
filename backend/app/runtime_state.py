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
    endpoint_statuses: dict[str, dict[str, str]] = field(default_factory=dict)

    def mark_data_status(
        self,
        status: DataSourceStatus,
        provider: str | None = None,
        error: str | None = None,
        endpoint: str | None = None,
    ) -> None:
        now = now_shanghai()
        self.data_status = status
        if provider:
            self.active_provider = provider
        self.last_data_update = now
        self.last_error = error
        if endpoint:
            self.endpoint_statuses[endpoint] = {
                "status": status,
                "provider": provider or self.active_provider,
                "updated_at": now.isoformat(),
            }

    def mark_job_run(self, job_id: str) -> None:
        self.last_job_runs[job_id] = now_shanghai().isoformat()


runtime_state = RuntimeState()
