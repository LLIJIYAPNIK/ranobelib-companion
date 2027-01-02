"""In-memory background jobs for whole-title manga export (wave 43, PR 386)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from uuid import uuid4
from weakref import WeakKeyDictionary

import psycopg
from libsocial.exceptions import AmbiguousChapter
from mangalib import (
    AccessBlockedError,
    DownloadTitleInterruptedError,
    MangaLibError,
    MultipleTitleTranslationsError,
    PageDownloadError,
    RateLimitError,
)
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

_RATE_LIMIT_RETRIES = 6
_RATE_LIMIT_FALLBACK_BACKOFF = 30.0
_BLOCKED_COOLDOWN_RETRIES = 6
_BLOCKED_FALLBACK_BACKOFF = 30.0
_MAX_BLOCKED_WAIT_SECONDS = 610.0
_COOLDOWN_BUFFER_SECONDS = 2.0
_PAGE_DOWNLOAD_RETRIES = 2
_PAGE_DOWNLOAD_BACKOFF = 25.0
_API_HOST = "api.cdnlibs.org"
_ACTIVE_STATUSES = ("queued", "downloading", "exporting", "needs_translation")


class MangaExportQueueFullError(RuntimeError):
    """Raised when the whole-title manga export waiting queue is at capacity."""


@dataclass
class MangaExportJob:
    id: str
    slug_url: str
    fmt: str
    branch_id: int | None = None
    translation_index: int | None = None
    # queued | downloading | exporting | needs_translation | done | error | cancelled
    status: str = "queued"
    completed: int = 0
    total: int = 0
    error: str | None = None
    ambiguous_chapters: list[AmbiguousChapter] = field(default_factory=list)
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
    pause_reason: Literal["rate_limit", "blocked", "page_error"] | None = None
    retry_after_at: float | None = None


def manga_job_retry_in_seconds(job: MangaExportJob, *, now: float | None = None) -> int | None:
    """Remaining pause seconds while waiting out rate-limit/WAF/image cooldown, or None."""
    if job.retry_after_at is None:
        return None
    current = time.monotonic() if now is None else now
    remaining = job.retry_after_at - current
    if remaining <= 0:
        return None
    return max(1, round(remaining))


def _clear_manga_pause(job: MangaExportJob) -> None:
    job.pause_reason = None
    job.retry_after_at = None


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
    """Every manga export job still queued, downloading, exporting, or waiting for translation."""
    sweep_expired_manga_files()
    return [job for job in _jobs.values() if job.status in _ACTIVE_STATUSES]


def list_active_manga_jobs_for_user(user_id: int) -> list[MangaExportJob]:
    """Active manga export jobs subscribed by ``user_id`` (for /downloads and sidebar badge)."""
    sweep_expired_manga_files()
    return [
        job
        for job in _jobs.values()
        if user_id in job.user_ids and job.status in _ACTIVE_STATUSES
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
    """Cancel or unsubscribe ``user_id`` from a running/queued/waiting manga export job."""
    job = _jobs.get(job_id)
    if (
        job is None
        or user_id not in job.user_ids
        or job.status not in _ACTIVE_STATUSES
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
    branch_id: int | None,
    translation_index: int | None,
) -> MangaExportJob | None:
    """Return an existing active or ready job for the exact same export request."""
    fmt_norm = fmt.lower()
    in_flight: MangaExportJob | None = None
    for job in reversed(list(_jobs.values())):
        if (
            job.slug_url != slug_url
            or job.fmt.lower() != fmt_norm
            or job.branch_id != branch_id
            or job.translation_index != translation_index
        ):
            continue
        if job.status == "done" and job.result_path is not None and job.result_path.exists():
            return job
        if job.status in _ACTIVE_STATUSES and in_flight is None:
            in_flight = job
    return in_flight


def start_manga_export_job(
    slug_url: str,
    fmt: str,
    *,
    branch_id: int | None = None,
    translation_index: int | None = None,
    user_id: int | None = None,
) -> MangaExportJob:
    sweep_expired_manga_files()
    cached_path = get_cached_export(slug_url, fmt, translation_index, branch_id=branch_id)
    if cached_path is not None:
        job = MangaExportJob(
            id=str(uuid4()),
            slug_url=slug_url,
            fmt=fmt,
            branch_id=branch_id,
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

    existing = _find_reusable_job(slug_url, fmt, branch_id, translation_index)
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
        branch_id=branch_id,
        translation_index=translation_index,
        status="queued",
        user_ids={user_id} if user_id is not None else set(),
    )
    _jobs[job.id] = job
    _waiting_ids.append(job.id)
    task = asyncio.create_task(
        _run_manga_export(job, branch_id=branch_id, translation_index=translation_index)
    )
    _tasks[job.id] = task
    task.add_done_callback(lambda _t, jid=job.id: _tasks.pop(jid, None))
    return job


def retry_manga_export_job(
    job: MangaExportJob,
    *,
    branch_id: int | None = None,
    translation_index: int | None = None,
) -> MangaExportJob:
    """Resume a ``needs_translation`` manga export job in place with the chosen translation."""
    sweep_expired_manga_files()
    job.branch_id = branch_id
    job.translation_index = translation_index
    job.ambiguous_chapters = []
    job.error = None
    _clear_manga_pause(job)

    cached_path = get_cached_export(
        job.slug_url, job.fmt, translation_index, branch_id=branch_id
    )
    if cached_path is not None:
        job.result_path = cached_path
        job.cached = True
        job.delete_after_serve = False
        job.finished_at = time.monotonic()
        job.status = "done"
        return job

    job.status = "queued"
    if job.id not in _waiting_ids:
        _waiting_ids.append(job.id)
    task = asyncio.create_task(
        _run_manga_export(job, branch_id=branch_id, translation_index=translation_index)
    )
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


async def _pause_manga_before_retry(
    job: MangaExportJob,
    reason: Literal["rate_limit", "blocked", "page_error"],
    delay: float,
    sleep: Callable[[float], Awaitable[None]],
) -> None:
    job.pause_reason = reason
    job.retry_after_at = time.monotonic() + delay
    try:
        await sleep(delay)
    finally:
        _clear_manga_pause(job)


def _manga_blocked_cooldown_delay(pool: object) -> float:
    min_remaining = getattr(pool, "min_cooldown_remaining", None)
    remaining = min_remaining(_API_HOST) if callable(min_remaining) else None
    if isinstance(remaining, (int, float)) and remaining > 0:
        return min(float(remaining) + _COOLDOWN_BUFFER_SECONDS, _MAX_BLOCKED_WAIT_SECONDS)
    return _BLOCKED_FALLBACK_BACKOFF


def _manga_page_cooldown_delay(pool: object) -> float:
    if pool is None:
        return _PAGE_DOWNLOAD_BACKOFF
    snapshot_fn = getattr(pool, "snapshot", None)
    if callable(snapshot_fn):
        img_cooldowns: list[float] = []
        for slot in snapshot_fn():
            for host, rem in (getattr(slot, "cooldowns", None) or {}).items():
                if host != _API_HOST and rem > 0:
                    img_cooldowns.append(float(rem))
        if img_cooldowns:
            return min(min(img_cooldowns) + _COOLDOWN_BUFFER_SECONDS, _MAX_BLOCKED_WAIT_SECONDS)
    return _PAGE_DOWNLOAD_BACKOFF


async def _download_manga_riding_out_limits(
    lib: object,
    *,
    job: MangaExportJob,
    branch_id: int | None,
    translation_index: int | None,
    on_chapter: Callable[[int, int], None],
    sleep: Callable[[float], Awaitable[None]],
) -> list[object]:
    pool = get_proxy_pool(priority="bulk")
    download_fn = lib.download_title  # type: ignore[attr-defined]
    kwargs: dict[str, object] = {
        "translation_index": translation_index,
        "on_chapter": on_chapter,
        **_metadata_download_kwargs(),
    }
    if branch_id is not None:
        kwargs["branch_id"] = branch_id

    rate_limit_attempts = 0
    blocked_attempts = 0
    while True:
        try:
            return await download_fn(**kwargs)
        except DownloadTitleInterruptedError as exc:
            cause = exc.__cause__
            if isinstance(cause, RateLimitError) and rate_limit_attempts < _RATE_LIMIT_RETRIES:
                rate_limit_attempts += 1
                delay = (
                    _RATE_LIMIT_FALLBACK_BACKOFF
                    if cause.retry_after is None
                    else float(cause.retry_after)
                )
                logger.info(
                    "Rate limited downloading manga %s (%d/%d chapters), retrying in %.0fs "
                    "(attempt %d/%d)",
                    job.slug_url,
                    exc.completed,
                    exc.total,
                    delay,
                    rate_limit_attempts,
                    _RATE_LIMIT_RETRIES,
                )
                await _pause_manga_before_retry(job, "rate_limit", delay, sleep)
                continue
            if (
                isinstance(cause, AccessBlockedError)
                and pool is not None
                and blocked_attempts < _BLOCKED_COOLDOWN_RETRIES
            ):
                blocked_attempts += 1
                delay = _manga_blocked_cooldown_delay(pool)
                logger.info(
                    "Proxy pool cooled down downloading manga %s (%d/%d chapters), "
                    "resuming in %.0fs (attempt %d/%d)",
                    job.slug_url,
                    exc.completed,
                    exc.total,
                    delay,
                    blocked_attempts,
                    _BLOCKED_COOLDOWN_RETRIES,
                )
                await _pause_manga_before_retry(job, "blocked", delay, sleep)
                continue
            raise
        except RateLimitError as exc:
            if rate_limit_attempts >= _RATE_LIMIT_RETRIES:
                raise
            rate_limit_attempts += 1
            delay = (
                _RATE_LIMIT_FALLBACK_BACKOFF
                if exc.retry_after is None
                else float(exc.retry_after)
            )
            logger.info(
                "Rate limited fetching manga %s, retrying in %.0fs (attempt %d/%d)",
                job.slug_url,
                delay,
                rate_limit_attempts,
                _RATE_LIMIT_RETRIES,
            )
            await _pause_manga_before_retry(job, "rate_limit", delay, sleep)
        except AccessBlockedError:
            if pool is None or blocked_attempts >= _BLOCKED_COOLDOWN_RETRIES:
                raise
            blocked_attempts += 1
            delay = _manga_blocked_cooldown_delay(pool)
            logger.info(
                "Proxy pool cooled down fetching manga %s, resuming in %.0fs (attempt %d/%d)",
                job.slug_url,
                delay,
                blocked_attempts,
                _BLOCKED_COOLDOWN_RETRIES,
            )
            await _pause_manga_before_retry(job, "blocked", delay, sleep)


async def _run_manga_export(
    job: MangaExportJob,
    *,
    branch_id: int | None = None,
    translation_index: int | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    global _active_count

    def _record_tick(completed: int, total: int) -> None:
        _clear_manga_pause(job)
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
            cached_path = get_cached_export(
                job.slug_url, job.fmt, translation_index, branch_id=branch_id
            )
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
                _clear_manga_pause(job)
                temp_dir = _temp_export_dir()
                temp_suffix = f".{job.fmt}.tmp" if temp_dir is not None else None
                with (
                    temp_export_path(job.fmt, directory=temp_dir, suffix=temp_suffix) as out_path,
                    sdk_priority("bulk"),
                ):
                    async with open_manga_client(job.slug_url) as lib:
                        volumes = await _download_manga_riding_out_limits(
                            lib,
                            job=job,
                            branch_id=branch_id,
                            translation_index=translation_index,
                            on_chapter=_on_download,
                            sleep=sleep,
                        )
                        chapters = [ch for vol in volumes for ch in vol.chapters]  # type: ignore[attr-defined]
                        if not chapters:
                            job.error = "Нет доступных открытых глав для скачивания"
                            job.finished_at = time.monotonic()
                            await record_manga_export_history(job, "error")
                            job.status = "error"
                            return
                        _clear_manga_pause(job)
                        job.status = "exporting"
                        job.completed = 0
                        job.total = len(chapters)
                        job.phase_started_at = time.monotonic()
                        job.recent_ticks.clear()
                        pool = get_proxy_pool(priority="bulk")
                        for page_attempt in range(_PAGE_DOWNLOAD_RETRIES + 1):
                            try:
                                await lib.export(
                                    chapters, fmt=job.fmt, path=out_path, on_chapter=_on_export
                                )
                                break
                            except PageDownloadError:
                                if page_attempt >= _PAGE_DOWNLOAD_RETRIES:
                                    raise
                                delay = _manga_page_cooldown_delay(pool)
                                logger.info(
                                    "PageDownloadError exporting manga %s, retrying in %.0fs "
                                    "(attempt %d/%d)",
                                    job.slug_url,
                                    delay,
                                    page_attempt + 1,
                                    _PAGE_DOWNLOAD_RETRIES,
                                )
                                await _pause_manga_before_retry(job, "page_error", delay, sleep)
                    produced = Path(out_path)
                    protected = _undelivered_job_paths()
                    stored = await asyncio.to_thread(
                        store_cached_export,
                        job.slug_url,
                        job.fmt,
                        translation_index,
                        produced,
                        branch_id=branch_id,
                        protected_paths=protected,
                    )
                    if stored is not None:
                        job.result_path = stored
                        job.delete_after_serve = False
                    else:
                        job.result_path = produced
                        job.delete_after_serve = True
                    _clear_manga_pause(job)
                    job.finished_at = time.monotonic()
                    await record_manga_export_history(job, "done", chapter_count=len(chapters))
                    job.status = "done"
            finally:
                _active_count = max(0, _active_count - 1)
    except asyncio.CancelledError:
        _leave_waiting(job.id)
        _clear_manga_pause(job)
        job.finished_at = time.monotonic()
        job.status = "cancelled"
        raise
    except MultipleTitleTranslationsError as exc:
        _leave_waiting(job.id)
        _clear_manga_pause(job)
        job.ambiguous_chapters = exc.chapters
        job.error = None
        job.status = "needs_translation"
    except DownloadTitleInterruptedError as exc:
        _leave_waiting(job.id)
        _clear_manga_pause(job)
        cause = exc.__cause__
        logger.warning(
            "Manga export job %s (%s) interrupted after %d/%d chapters",
            job.id,
            job.slug_url,
            exc.completed,
            exc.total,
            exc_info=exc,
        )
        detail = (
            build_error_response(cause).content["detail"]
            if isinstance(cause, MangaLibError)
            else "Внутренняя ошибка, попробуйте позже"
        )
        job.error = f"{detail} (скачано {exc.completed} из {exc.total} глав)"
        job.finished_at = time.monotonic()
        await record_manga_export_history(job, "error", chapter_count=exc.completed or None)
        job.status = "error"
    except MangaLibError as exc:
        _leave_waiting(job.id)
        _clear_manga_pause(job)
        logger.warning("Manga export job %s failed: %s", job.id, type(exc).__name__, exc_info=exc)
        job.error = build_error_response(exc).content["detail"]
        job.finished_at = time.monotonic()
        await record_manga_export_history(job, "error", chapter_count=job.completed or None)
        job.status = "error"
    except Exception:
        _leave_waiting(job.id)
        _clear_manga_pause(job)
        logger.exception("Unexpected error in manga export job %s", job.id)
        job.error = "Не удалось собрать файл, попробуйте позже"
        job.finished_at = time.monotonic()
        await record_manga_export_history(job, "error", chapter_count=job.completed or None)
        job.status = "error"
