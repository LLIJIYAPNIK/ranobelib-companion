"""In-memory job store.

A single process-wide dict - the MVP choice CLAUDE.md's roadmap calls for (single-process
deployment; Redis/RQ/Celery only if horizontal scaling actually becomes necessary).
"""

from __future__ import annotations

import asyncio
import time
from uuid import uuid4

from app.jobs.models import DownloadJob

_jobs: dict[str, DownloadJob] = {}
_tasks: dict[str, asyncio.Task[None]] = {}
_TERMINAL_JOB_TTL_SECONDS = 6 * 3600.0
_MAX_TERMINAL_JOBS = 1_000


def _prune_terminal_jobs(now: float, *, job_ttl_seconds: float = _TERMINAL_JOB_TTL_SECONDS) -> None:
    """Evict old completed/failed/cancelled jobs whose result files are already gone."""
    expired = [
        job_id
        for job_id, job in _jobs.items()
        if job.status in ("done", "error", "cancelled")
        and job.result_path is None
        and job.finished_at is not None
        and now - job.finished_at > job_ttl_seconds
    ]
    for job_id in expired:
        _jobs.pop(job_id, None)

    terminal_without_file = [
        (job.finished_at or 0.0, job_id)
        for job_id, job in _jobs.items()
        if job.status in ("done", "error", "cancelled") and job.result_path is None
    ]
    overflow = len(terminal_without_file) - _MAX_TERMINAL_JOBS
    if overflow > 0:
        terminal_without_file.sort()
        for _, job_id in terminal_without_file[:overflow]:
            _jobs.pop(job_id, None)


def create_job(
    slug_url: str,
    fmt: str,
    user_id: int | None = None,
    *,
    branch_id: int | None = None,
    translation_index: int | None = None,
) -> DownloadJob:
    """Register a new job in the "queued" state and return it. `user_id` is None for an
    anonymous visitor - downloading has never required an account, it just means this job
    won't show up in anyone's "Загрузки" list (see app/api/downloads_section.py)."""
    if len(_jobs) >= _MAX_TERMINAL_JOBS:
        _prune_terminal_jobs(time.monotonic())
    job = DownloadJob(
        id=str(uuid4()),
        slug_url=slug_url,
        fmt=fmt,
        user_id=user_id,
        branch_id=branch_id,
        translation_index=translation_index,
    )
    _jobs[job.id] = job
    return job


def find_active_job(
    slug_url: str,
    fmt: str,
    user_id: int,
    *,
    branch_id: int | None = None,
    translation_index: int | None = None,
) -> DownloadJob | None:
    """Return an existing running job (with a live asyncio task) for the same
    user/title/format/translation so accidental double-clicks don't spawn duplicate
    downloads hitting the same proxy pool."""
    fmt_norm = fmt.lower()
    for job in reversed(list(_jobs.values())):
        if (
            job.user_id != user_id
            or job.slug_url != slug_url
            or job.fmt.lower() != fmt_norm
            or job.branch_id != branch_id
            or job.translation_index != translation_index
            or job.status not in ("queued", "running", "exporting")
        ):
            continue
        task = _tasks.get(job.id)
        if task is not None and not task.done():
            return job
    return None


def get_job(job_id: str) -> DownloadJob | None:
    return _jobs.get(job_id)


def list_active_jobs() -> list[DownloadJob]:
    """Every job that hasn't reached a terminal state yet, anyone's - the admin panel's
    «Система» (PR 351). Same criterion as list_active_jobs_for_user() below."""
    return [job for job in _jobs.values() if job.status not in ("done", "error", "cancelled")]


def list_active_jobs_for_user(user_id: int) -> list[DownloadJob]:
    """The "Текущие" section of "Загрузки" (app/api/downloads_section.py) - jobs that
    haven't reached a terminal state yet. Finished ones live in `download_history`
    instead (see app/db/downloads.py); this isn't the place to also show those.
    """
    return [
        job
        for job in _jobs.values()
        if job.user_id == user_id and job.status not in ("done", "error", "cancelled")
    ]


def list_ready_jobs_for_user(user_id: int) -> list[DownloadJob]:
    """Finished jobs whose exported file is still on disk, waiting to be picked up - the
    global "file ready" poller (app/static/js/download-ready.js) reads this from any page,
    not just the job's own status page (PR 50). A job falls out of this list once its file
    is delivered or swept by TTL (see delete_result_file() below), not when `status`
    becomes "done" - that's immediate and would make every finished job "ready" forever.
    """
    return [
        job
        for job in _jobs.values()
        if job.user_id == user_id and job.status == "done" and job.result_path is not None
    ]


def ready_file_url(job_id: str | None, user_id: int) -> str | None:
    """The file-download URL for `job_id`, if its job still has an exported file waiting
    to be picked up - same criterion as `list_ready_jobs_for_user()` above, scoped to one
    job so a `download_history` row (see app/db/downloads.py) can offer its own "Скачать"
    button (PR 58) without needing to know about every other ready job. Returns None for a
    row with no `job_id` (recorded before PR 58, or an anonymous download), a job the
    in-memory store no longer has (process restart), one belonging to someone else, or one
    whose file has already been delivered or swept."""
    if job_id is None:
        return None
    job = _jobs.get(job_id)
    if job is None or job.user_id != user_id or job.status != "done" or job.result_path is None:
        return None
    return f"/titles/{job.slug_url}/download/{job.id}/file"


def delete_result_file(job: DownloadJob) -> None:
    """Removes `job`'s exported file from disk and clears `result_path`, so it stops
    showing up as "ready to download" (see list_ready_jobs_for_user() above) and a repeat
    request for it 404s cleanly instead of erroring on a missing file. Called once the file
    has actually been handed to the browser (GET .../file - an explicit download click,
    whether from the job's own status page or the global toast), or by
    sweep_expired_result_files() below for a file nobody came back for."""
    if job.result_path is None:
        return
    job.result_path.unlink(missing_ok=True)
    job.result_path = None


def sweep_expired_result_files(
    ttl_seconds: float, *, job_ttl_seconds: float = _TERMINAL_JOB_TTL_SECONDS
) -> None:
    """Deletes any exported file whose job finished more than `ttl_seconds` ago and is
    still sitting on disk unclaimed - the fallback for a visitor who never clicked
    "Скачать" anywhere (closed the tab, never came back). Also evicts old terminal jobs
    whose files are already gone so ``_jobs`` stays bounded in long-running processes."""
    now = time.monotonic()
    for job in list(_jobs.values()):
        if (
            job.status == "done"
            and job.result_path is not None
            and job.finished_at is not None
            and now - job.finished_at > ttl_seconds
        ):
            delete_result_file(job)
    _prune_terminal_jobs(now, job_ttl_seconds=job_ttl_seconds)


def cancel_job(job_id: str, user_id: int) -> bool:
    """Cancels the running `asyncio.Task` behind `job_id` (PR 226) - `run_download_job()`
    (app/jobs/download.py) catches the resulting `asyncio.CancelledError`, records it in
    `download_history` and moves `job.status` to "cancelled" before re-raising, so this
    function itself only has to trigger the cancellation, not update any job state.

    False - a no-op, not an error - when `job_id` doesn't exist, belongs to a different
    `user_id` (same ownership check as app/api/downloads.py's `_get_job_or_404()`), or has
    no tracked task to cancel: already terminal (`track_task()`'s own done-callback drops
    it from `_tasks` the moment it finishes) or the in-memory store lost it to a process
    restart. Callers don't need to distinguish any of these - cancelling something that's
    already gone is exactly as much a no-op as cancelling something still in flight is a
    real cancellation."""
    job = _jobs.get(job_id)
    if job is None:
        return False
    if job.user_id is not None and job.user_id != user_id:
        return False
    task = _tasks.get(job_id)
    if task is None:
        return False
    return task.cancel()


def track_task(job_id: str, task: asyncio.Task[None]) -> None:
    """Keep a strong reference to `task` so it isn't garbage-collected mid-run - asyncio
    only holds a weak reference internally (see `asyncio.create_task()`'s own docs).
    Dropped once the task finishes; the job's own state (in `_jobs`) is what the status
    endpoint reads, so nothing needs the task itself past that point.
    """
    _tasks[job_id] = task
    task.add_done_callback(lambda _: _tasks.pop(job_id, None))
