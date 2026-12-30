"""In-memory background jobs for whole-title manga export (wave 43, PR 386)."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4
from weakref import WeakKeyDictionary

import psycopg
from mangalib import MangaLibError
from psycopg_pool import PoolTimeout

from app.config import get_settings
from app.db.connection import connection
from app.db.downloads import record_download
from app.exceptions import build_error_response
from app.jobs.manga_export_cache import get_cached_export, store_cached_export
from app.services.exports import temp_export_path
from app.services.manga_client import open_manga_client
from app.services.proxy_pool import get_proxy_pool, sdk_priority

logger = logging.getLogger(__name__)

_TICK_HISTORY_SIZE = 10
"""How many recent on_chapter() ticks ETA estimation looks at within the current phase."""


class MangaExportQueueFullError(RuntimeError):
    """Raised when the whole-title manga export waiting queue is at capacity."""


@dataclass
class MangaExportJob:
    id: str
    slug_url: str
    fmt: str
    translation_index: int | None = None
    status: str = "queued"  # queued | downloading | exporting | done | error | cancelled
    completed: int = 0
    total: int = 0
    error: str | None = None
    result_path: Path | None = None
    cached: bool = False
    delete_after_serve: bool = True
    started_at: float | None = None
    phase_started_at: float | None = None
    recent_ticks: list[tuple[float, int]] = field(default_factory=list)
    finished_at: float | None = None
    created_at: float = field(default_factory=time.monotonic)
    user_ids: set[int] = field(default_factory=set)
    delivered_user_ids: set[int] = field(default_factory=set)


_jobs: dict[str, MangaExportJob] = {}
_tasks: dict[str, asyncio.Task[None]] = {}
_waiting_ids: list[str] = []
_active_count: int = 0
_TERMINAL_JOB_TTL_SECONDS = 6 * 3600.0
_MAX_TERMINAL_JOBS = 500
_AUTO_MAX_CONCURRENT_CAP = 3
_METADATA_CONCURRENCY_CAP = 3
_semaphores: WeakKeyDictionary[asyncio.AbstractEventLoop, tuple[int, asyncio.Semaphore]] = (
    WeakKeyDictionary()
)


def effective_manga_export_max_concurrent() -> int:
    """Return the effective concurrent manga export cap.

    When ``MANGA_EXPORT_MAX_CONCURRENT`` is explicitly configured, honor it verbatim.
    In ``auto`` mode (default ``None``), use ``1`` on a single IP, ``2`` with ``2–5``
    bulk ``ProxyPool`` slots, and ``3`` with ``6+`` slots so short titles don't stall
    behind huge exports while API burst rate, RAM, and disk I/O stay well bounded.
    """
    configured = get_settings().manga_export_max_concurrent
    if configured is not None:
        return configured
    pool = get_proxy_pool(priority="bulk")
    if pool is None or len(pool) <= 1:
        return 1
    if len(pool) <= 5:
        return 2
    return _AUTO_MAX_CONCURRENT_CAP


def _export_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    limit = effective_manga_export_max_concurrent()
    existing = _semaphores.get(loop)
    if existing is None or existing[0] != limit:
        sem = asyncio.Semaphore(limit)
        _semaphores[loop] = (limit, sem)
        return sem
    return existing[1]


def list_active_manga_jobs() -> list[MangaExportJob]:
    """Every manga export job still queued, downloading, or exporting (for /admin/system)."""
    sweep_expired_manga_files()
    return [
        job
        for job in _jobs.values()
        if job.status in ("queued", "downloading", "exporting")
    ]


def list_active_manga_jobs_for_user(user_id: int) -> list[MangaExportJob]:
    """Active manga export jobs subscribed by ``user_id`` (for /downloads and sidebar badge)."""
    sweep_expired_manga_files()
    return [
        job
        for job in _jobs.values()
        if user_id in job.user_ids and job.status in ("queued", "downloading", "exporting")
    ]


def list_ready_manga_jobs_for_user(user_id: int) -> list[MangaExportJob]:
    """Finished manga export jobs still on disk and not yet downloaded by ``user_id``."""
    sweep_expired_manga_files()
    ready: list[MangaExportJob] = []
    for job in _jobs.values():
        if user_id not in job.user_ids or user_id in job.delivered_user_ids:
            continue
        if get_manga_job_file(job) is not None:
            ready.append(job)
    return ready


def mark_manga_job_delivered(job: MangaExportJob, user_id: int | None) -> None:
    """Stop showing the global "file ready" toast for ``user_id`` once they fetch the file."""
    if user_id is not None:
        job.delivered_user_ids.add(user_id)


def ready_manga_file_url(job_id: str | None, user_id: int) -> str | None:
    """Return the download URL if ``job_id``'s manga archive is still available on disk."""
    if job_id is None:
        return None
    job = get_manga_job(job_id)
    if job is None or user_id not in job.user_ids:
        return None
    if get_manga_job_file(job) is None:
        return None
    return f"/manga/{quote(job.slug_url, safe='')}/download/{job.id}/file"


def cancel_manga_export_job(job_id: str, user_id: int) -> bool:
    """Cancel or unsubscribe ``user_id`` from a running/queued manga export job."""
    job = _jobs.get(job_id)
    if (
        job is None
        or user_id not in job.user_ids
        or job.status not in ("queued", "downloading", "exporting")
    ):
        return False
    job.user_ids.discard(user_id)
    if job.user_ids:
        # Another logged-in user is still waiting on this shared export — detach cleanly.
        return True
    task = _tasks.get(job_id)
    if task is not None and not task.done():
        task.cancel()
        return True
    _leave_waiting(job_id)
    job.status = "cancelled"
    job.finished_at = time.monotonic()
    return True


def get_manga_queue_position(job_id: str) -> int:
    """1-based queue position while waiting for an export slot, or 0 once running/finished."""
    try:
        return _waiting_ids.index(job_id) + 1
    except ValueError:
        return 0


def estimate_manga_eta_seconds(job: MangaExportJob, *, now: float | None = None) -> int | None:
    """Estimate remaining seconds for the current manga export phase from recent pace."""
    if job.status not in ("downloading", "exporting"):
        return None
    if job.completed <= 0 or job.total <= job.completed:
        return None

    rate: float | None = None
    if len(job.recent_ticks) >= 2:
        oldest_time, oldest_done = job.recent_ticks[0]
        newest_time, newest_done = job.recent_ticks[-1]
        elapsed = newest_time - oldest_time
        progressed = newest_done - oldest_done
        if elapsed > 0 and progressed > 0:
            rate = progressed / elapsed

    if rate is None and job.phase_started_at is not None:
        current = time.monotonic() if now is None else now
        elapsed = current - job.phase_started_at
        if elapsed > 0:
            rate = job.completed / elapsed

    if rate is None or rate <= 0:
        return None

    remaining = job.total - job.completed
    return max(1, round(remaining / rate))


def reset_manga_export_state() -> None:
    """Clear in-memory job and queue state (intended for tests)."""
    global _active_count
    _jobs.clear()
    _tasks.clear()
    _waiting_ids.clear()
    _active_count = 0
    _semaphores.clear()


def get_manga_job(job_id: str) -> MangaExportJob | None:
    sweep_expired_manga_files()
    return _jobs.get(job_id)


def sweep_expired_manga_files(*, job_ttl_seconds: float = _TERMINAL_JOB_TTL_SECONDS) -> None:
    settings = get_settings()
    now = time.monotonic()
    for job in list(_jobs.values()):
        if job.result_path is None or job.finished_at is None:
            continue
        ttl = (
            settings.download_file_ttl
            if job.delete_after_serve
            else max(settings.download_file_ttl, settings.manga_export_cache_ttl)
        )
        if now - job.finished_at >= ttl:
            if job.delete_after_serve:
                job.result_path.unlink(missing_ok=True)
            job.result_path = None

    expired_ids = [
        job_id
        for job_id, job in _jobs.items()
        if job.status in ("done", "error", "cancelled")
        and job.result_path is None
        and now - (job.finished_at if job.finished_at is not None else job.created_at)
        >= job_ttl_seconds
    ]
    for job_id in expired_ids:
        _jobs.pop(job_id, None)

    terminal_without_file = [
        (job.finished_at if job.finished_at is not None else job.created_at, job_id)
        for job_id, job in _jobs.items()
        if job.status in ("done", "error", "cancelled") and job.result_path is None
    ]
    overflow = len(terminal_without_file) - _MAX_TERMINAL_JOBS
    if overflow > 0:
        terminal_without_file.sort()
        for _, job_id in terminal_without_file[:overflow]:
            _jobs.pop(job_id, None)


def get_manga_job_file(job: MangaExportJob) -> Path | None:
    """Return the job's exported archive path if still available, without consuming it.

    Keeping ``job.result_path`` intact until TTL expiry lets browsers pause/resume and
    issue HTTP ``Range`` (206 Partial Content) retries on large (1+ GB) CBZ downloads.
    """
    path = job.result_path
    if job.status != "done" or path is None or not path.exists():
        if job.status == "done":
            job.result_path = None
        return None
    return path


def consume_manga_job_file(job: MangaExportJob) -> tuple[Path, bool] | None:
    """Detach and return ``(path, delete_after_serve)`` for the job's exported archive."""
    path = job.result_path
    if path is None or not path.exists():
        job.result_path = None
        return None
    job.result_path = None
    return path, job.delete_after_serve


def _find_reusable_job(
    slug_url: str,
    fmt: str,
    translation_index: int | None,
) -> MangaExportJob | None:
    """Return an existing active or ready job for the exact same export request."""
    fmt_norm = fmt.lower()
    in_flight: MangaExportJob | None = None
    for job in reversed(list(_jobs.values())):
        if (
            job.slug_url != slug_url
            or job.fmt.lower() != fmt_norm
            or job.translation_index != translation_index
        ):
            continue
        if job.status == "done" and job.result_path is not None and job.result_path.exists():
            return job
        if job.status in ("queued", "downloading", "exporting") and in_flight is None:
            in_flight = job
    return in_flight


def start_manga_export_job(
    slug_url: str,
    fmt: str,
    *,
    translation_index: int | None = None,
    user_id: int | None = None,
) -> MangaExportJob:
    sweep_expired_manga_files()
    cached_path = get_cached_export(slug_url, fmt, translation_index)
    if cached_path is not None:
        job = MangaExportJob(
            id=str(uuid4()),
            slug_url=slug_url,
            fmt=fmt,
            translation_index=translation_index,
            status="done",
            result_path=cached_path,
            cached=True,
            delete_after_serve=False,
            finished_at=time.monotonic(),
            user_ids={user_id} if user_id is not None else set(),
        )
        _jobs[job.id] = job
        return job

    existing = _find_reusable_job(slug_url, fmt, translation_index)
    if existing is not None:
        if user_id is not None:
            existing.user_ids.add(user_id)
            existing.delivered_user_ids.discard(user_id)
        return existing

    settings = get_settings()
    if (
        _active_count >= effective_manga_export_max_concurrent()
        and len(_waiting_ids) >= settings.manga_export_max_queued
    ):
        raise MangaExportQueueFullError("Manga export queue is full")

    job = MangaExportJob(
        id=str(uuid4()),
        slug_url=slug_url,
        fmt=fmt,
        translation_index=translation_index,
        status="queued",
        user_ids={user_id} if user_id is not None else set(),
    )
    _jobs[job.id] = job
    _waiting_ids.append(job.id)
    task = asyncio.create_task(_run_manga_export(job, translation_index=translation_index))
    _tasks[job.id] = task
    task.add_done_callback(lambda _t, jid=job.id: _tasks.pop(jid, None))
    return job


async def record_manga_export_history(
    job: MangaExportJob,
    status: str,
    *,
    chapter_count: int | None = None,
    user_ids: set[int] | None = None,
) -> None:
    """Persist finished/errored/cancelled manga export rows in ``download_history``."""
    targets = sorted(job.user_ids if user_ids is None else user_ids)
    if not targets:
        return
    try:
        async with connection() as conn:
            for uid in targets:
                await record_download(
                    conn,
                    uid,
                    job.slug_url,
                    job.fmt,
                    status,
                    chapter_count,
                    job.error,
                    job_id=job.id,
                    media_kind="manga",
                )
    except (psycopg.Error, PoolTimeout, RuntimeError):
        logger.debug("Could not write manga download_history for job %s", job.id, exc_info=True)


def _leave_waiting(job_id: str) -> None:
    try:
        _waiting_ids.remove(job_id)
    except ValueError:
        pass


def _undelivered_job_paths() -> set[Path]:
    """Paths of finished manga jobs still waiting to be downloaded by at least one user."""
    settings = get_settings()
    now = time.monotonic()
    protected: set[Path] = set()
    for other in _jobs.values():
        if other.status != "done" or other.result_path is None:
            continue
        if (
            other.finished_at is not None
            and (now - other.finished_at) >= settings.download_file_ttl
        ):
            continue
        if not other.user_ids or (other.user_ids - other.delivered_user_ids):
            protected.add(other.result_path)
    return protected


def _temp_export_dir() -> Path | None:
    """Place temp manga archives on the same filesystem as the export cache when enabled."""
    settings = get_settings()
    if settings.manga_export_cache_ttl > 0 and settings.manga_export_cache_max_bytes > 0:
        return settings.manga_export_cache_dir
    return None


def _metadata_download_kwargs() -> dict[str, object]:
    """Cap per-job chapter-JSON concurrency so concurrent exports don't 429 the metadata API."""
    pool = get_proxy_pool(priority="bulk")
    if pool is None or len(pool) <= 1:
        return {}
    return {"concurrency": min(len(pool), _METADATA_CONCURRENCY_CAP)}


async def _run_manga_export(job: MangaExportJob, *, translation_index: int | None = None) -> None:
    global _active_count

    def _record_tick(completed: int, total: int) -> None:
        job.completed = completed
        job.total = total
        job.recent_ticks.append((time.monotonic(), completed))
        if len(job.recent_ticks) > _TICK_HISTORY_SIZE:
            job.recent_ticks.pop(0)

    def _on_download(completed: int, total: int) -> None:
        job.status = "downloading"
        _record_tick(completed, total)

    def _on_export(completed: int, total: int) -> None:
        job.status = "exporting"
        _record_tick(completed, total)

    sem = _export_semaphore()
    try:
        async with sem:
            _leave_waiting(job.id)
            cached_path = get_cached_export(job.slug_url, job.fmt, translation_index)
            if cached_path is not None:
                job.result_path = cached_path
                job.cached = True
                job.delete_after_serve = False
                job.finished_at = time.monotonic()
                await record_manga_export_history(job, "done")
                job.status = "done"
                return
            _active_count += 1
            try:
                now = time.monotonic()
                job.status = "downloading"
                job.started_at = now
                job.phase_started_at = now
                job.recent_ticks.clear()
                temp_dir = _temp_export_dir()
                temp_suffix = f".{job.fmt}.tmp" if temp_dir is not None else None
                with (
                    temp_export_path(job.fmt, directory=temp_dir, suffix=temp_suffix) as out_path,
                    sdk_priority("bulk"),
                ):
                    async with open_manga_client(job.slug_url) as lib:
                        volumes = await lib.download_title(
                            translation_index=translation_index,
                            on_chapter=_on_download,
                            **_metadata_download_kwargs(),
                        )
                        chapters = [ch for vol in volumes for ch in vol.chapters]
                        if not chapters:
                            job.error = "Нет доступных открытых глав для скачивания"
                            job.finished_at = time.monotonic()
                            await record_manga_export_history(job, "error")
                            job.status = "error"
                            return
                        job.status = "exporting"
                        job.completed = 0
                        job.total = len(chapters)
                        job.phase_started_at = time.monotonic()
                        job.recent_ticks.clear()
                        await lib.export(
                            chapters, fmt=job.fmt, path=out_path, on_chapter=_on_export
                        )
                    produced = Path(out_path)
                    protected = _undelivered_job_paths()
                    stored = await asyncio.to_thread(
                        store_cached_export,
                        job.slug_url,
                        job.fmt,
                        translation_index,
                        produced,
                        protected_paths=protected,
                    )
                    if stored is not None:
                        job.result_path = stored
                        job.delete_after_serve = False
                    else:
                        job.result_path = produced
                        job.delete_after_serve = True
                    job.finished_at = time.monotonic()
                    await record_manga_export_history(job, "done", chapter_count=len(chapters))
                    job.status = "done"
            finally:
                _active_count = max(0, _active_count - 1)
    except asyncio.CancelledError:
        _leave_waiting(job.id)
        job.finished_at = time.monotonic()
        job.status = "cancelled"
        raise
    except MangaLibError as exc:
        _leave_waiting(job.id)
        logger.warning("Manga export job %s failed: %s", job.id, type(exc).__name__, exc_info=exc)
        job.error = build_error_response(exc).content["detail"]
        job.finished_at = time.monotonic()
        await record_manga_export_history(job, "error", chapter_count=job.completed or None)
        job.status = "error"
    except Exception:
        _leave_waiting(job.id)
        logger.exception("Unexpected error in manga export job %s", job.id)
        job.error = "Не удалось собрать файл, попробуйте позже"
        job.finished_at = time.monotonic()
        await record_manga_export_history(job, "error", chapter_count=job.completed or None)
        job.status = "error"
