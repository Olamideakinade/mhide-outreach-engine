"""In-memory background job tracker reporting real percentage progress to the UI."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)


@dataclass
class JobState:
    """Live progress snapshot for a pipeline or scan operation."""

    id: str
    kind: str  # pipeline | discover | scan | find_emails | generate_drafts
    campaign_id: int | None
    title: str
    status: str = "queued"  # queued | running | done | failed
    percent: int = 0
    stage_index: int = 0
    total_stages: int = 1
    stage_label: str = "Preparing…"
    detail: str = ""
    stages: list[str] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    created_at_iso: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_dict(self) -> dict[str, Any]:
        end = self.finished_at if self.finished_at is not None else time.time()
        data = asdict(self)
        data["elapsed_seconds"] = round(max(0.0, end - self.started_at), 1)
        return data


class JobManager:
    """Tracks asynchronous pipeline jobs safely and retains recent history."""

    def __init__(self, *, max_jobs: int = 50) -> None:
        self._jobs: dict[str, JobState] = {}
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._max_jobs = max_jobs

    def create(
        self,
        *,
        kind: str,
        title: str,
        stages: list[str],
        campaign_id: int | None = None,
    ) -> JobState:
        job_id = uuid.uuid4().hex[:12]
        state = JobState(
            id=job_id,
            kind=kind,
            campaign_id=campaign_id,
            title=title,
            stages=list(stages),
            total_stages=max(1, len(stages)),
            stage_label=stages[0] if stages else "Working…",
            percent=2,
        )
        self._jobs[job_id] = state
        # Trim oldest completed jobs if history grows
        if len(self._jobs) > self._max_jobs:
            completed = [
                j
                for j in self._jobs.values()
                if j.status in ("done", "failed")
            ]
            completed.sort(key=lambda j: j.started_at)
            for old in completed[: max(0, len(self._jobs) - self._max_jobs)]:
                self._jobs.pop(old.id, None)
                self._tasks.pop(old.id, None)
        return state

    def update(
        self,
        job_id: str,
        *,
        percent: int | None = None,
        stage_index: int | None = None,
        stage_label: str | None = None,
        detail: str | None = None,
        status: str | None = None,
    ) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        if status is not None:
            job.status = status
        if stage_index is not None:
            job.stage_index = stage_index
        if stage_label is not None:
            job.stage_label = stage_label
        if detail is not None:
            job.detail = detail
        if percent is not None:
            # Never regress progress bar backwards while running
            job.percent = max(job.percent, min(100, int(percent)))

    def finish(self, job_id: str, result: dict[str, Any]) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        job.status = "done"
        job.percent = 100
        job.stage_index = max(0, job.total_stages - 1)
        job.stage_label = "Complete"
        job.result = result
        job.finished_at = time.time()

    def fail(self, job_id: str, error: str) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        job.status = "failed"
        job.error = error
        job.stage_label = "Failed"
        job.finished_at = time.time()

    def get(self, job_id: str) -> JobState | None:
        return self._jobs.get(job_id)

    def list_recent(self, *, limit: int = 15) -> list[dict[str, Any]]:
        ordered = sorted(
            self._jobs.values(), key=lambda j: j.started_at, reverse=True
        )
        return [j.to_dict() for j in ordered[:limit]]

    def launch(
        self,
        job: JobState,
        coro_factory: Callable[[Callable[..., None]], Awaitable[dict[str, Any]]],
    ) -> JobState:
        """Schedule an async coroutine that reports progress via update callback."""

        def _progress(
            *,
            percent: int | None = None,
            stage_index: int | None = None,
            stage_label: str | None = None,
            detail: str | None = None,
        ) -> None:
            self.update(
                job.id,
                percent=percent,
                stage_index=stage_index,
                stage_label=stage_label,
                detail=detail,
                status="running",
            )

        def _thread_main() -> None:
            self.update(job.id, status="running", percent=4)
            try:
                result = asyncio.run(coro_factory(_progress))
                self.finish(job.id, result)
            except Exception as exc:
                logger.exception("Background job %s (%s) failed", job.id, job.kind)
                self.fail(job.id, f"{type(exc).__name__}: {exc}")

        # Run every heavy pipeline job in its own daemon worker thread with an isolated event loop
        # so Uvicorn's main event loop & Render's 5-second /healthz check NEVER block or 502!
        worker = threading.Thread(
            target=_thread_main,
            name=f"job-{job.kind}-{job.id}",
            daemon=True,
        )
        worker.start()
        return job


job_manager = JobManager()


def make_session_factory() -> sessionmaker[Session]:
    """Return a fresh sessionmaker bound to the active app.db engine."""
    import app.db as app_db

    return sessionmaker(
        bind=app_db.engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
