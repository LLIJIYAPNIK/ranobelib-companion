"""Runs a whole-title download_title() + export() as a background job."""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Protocol

from ranobelib import (
    AccessBlockedError,
    DownloadTitleInterruptedError,
    MultipleTitleTranslationsError,
    RanobeLibError,
    RateLimitError,
)
from ranobelib.models import Volume

from app.db.connection import connection
from app.db.downloads import record_download
from app.exceptions import build_error_response
from app.jobs.models import DownloadJob, JobStatus
from app.services.client import open_client
from app.services.exports import temp_export_path
from app.services.proxy_pool import get_proxy_pool, has_active_proxy_pool, sdk_priority

logger = logging.getLogger(__name__)

_TICK_HISTORY_SIZE = 10
"""How many recent on_chapter() ticks app/jobs/eta.py's estimate looks at - a small
window so the estimate tracks the *current* pace rather than the whole run's average."""

_CHAPTER_DELAY = 0.5
"""Extra delay, in seconds, download_title() waits after each chapter on top of
ApiClient's own pacing (see ranobelib-python-sdk#41) - roughly triples the interval
between chapter requests, to be hit rate-limited less often on a long title in the first
place rather than only leaning on retries to recover from it."""

_RATE_LIMIT_RETRIES = 10
"""How many times a whole `download_title()` call is retried when it's interrupted by
sustained rate limiting that outlasted even the SDK's own internal retry budget
(`download_title(max_rate_limit_retries=...)`, default 6 - see ranobelib-python-sdk#41).

This is what lets a job recover on its own instead of ending in "error" and requiring the
user to come back and click "Скачать тайтл" again: `RanobeLib`'s disk cache serves
already-fetched chapters back for free, so retrying the whole call resumes close to where
`DownloadTitleInterruptedError` left off rather than restarting the title, and stays cheap
even for a title long enough to need every one of these retries."""

_RATE_LIMIT_FALLBACK_BACKOFF = 30.0
"""Backoff, in seconds, before retrying a RateLimitError with no `Retry-After` header."""

_BLOCKED_COOLDOWN_RETRIES = 6
"""How many times a pooled bulk download waits out a temporary WAF cooldown across all
proxy slots before giving up. Only engaged when a ProxyPool is active; single-IP direct
mode never retries AccessBlockedError."""

_BLOCKED_FALLBACK_BACKOFF = 30.0
_MAX_BLOCKED_WAIT_SECONDS = 610.0
_COOLDOWN_BUFFER_SECONDS = 2.0
_BULK_CONCURRENCY_CAP = 3
_API_HOST = "api.cdnlibs.org"


def job_retry_in_seconds(job: DownloadJob, *, now: float | None = None) -> int | None:
    """Remaining pause seconds while waiting out rate-limit/WAF cooldown, or None."""
    if job.retry_after_at is None:
        return None
    current = time.monotonic() if now is None else now
    remaining = job.retry_after_at - current
    if remaining <= 0:
        return None
    return max(1, round(remaining))


def _clear_pause(job: DownloadJob) -> None:
    job.pause_reason = None
    job.retry_after_at = None


def _supports_concurrency(lib: object) -> bool:
    try:
        params = inspect.signature(lib.download_title).parameters  # type: ignore[attr-defined]
    except (TypeError, ValueError, AttributeError):
        return False
    return "concurrency" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


class _DownloadTitleClient(Protocol):
    async def download_title(
        self,
        *,
        branch_id: int | None,
        translation_index: int | None,
        chapter_delay: float,
        on_chapter: Callable[[int, int], None] | None,
    ) -> list[Volume]: ...


async def run_download_job(
    job: DownloadJob,
    *,
    branch_id: int | None = None,
    translation_index: int | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Fetch every chapter of `job.slug_url` and export them into one file, updating
    `job` in place as it goes - this is what the status endpoint polls."""
    job.status = "running"
    job.started_at = time.monotonic()
    job.branch_id = branch_id
    job.translation_index = translation_index
    _clear_pause(job)

    def on_chapter(completed: int, total: int) -> None:
        _clear_pause(job)
        job.completed = completed
        job.total = total
        job.recent_ticks.append((time.monotonic(), completed))
        if len(job.recent_ticks) > _TICK_HISTORY_SIZE:
            job.recent_ticks.pop(0)

    try:
        with sdk_priority("bulk"):
            async with open_client(job.slug_url) as lib:
                volumes = await _download_title_riding_out_rate_limits(
                    lib,
                    job=job,
                    slug_url=job.slug_url,
                    branch_id=branch_id,
                    translation_index=translation_index,
                    on_chapter=on_chapter,
                    sleep=sleep,
                )
                chapters = [chapter for volume in volumes for chapter in volume.chapters]
                _clear_pause(job)
                job.status = "exporting"
                with temp_export_path(job.fmt) as path:
                    await lib.export(chapters, fmt=job.fmt, path=path)
        job.result_path = Path(path)
        # Writes the history row (if any - see _record_history()'s own docstring) before
        # job.status ever reports "done" to an external poller (GET .../status): otherwise
        # a client that saw "done" and immediately loaded GET /downloads could find the
        # job's own history entry not there yet - _record_history() now checks a
        # connection out of a real network pool, an actual await point a synchronous
        # sqlite3/psycopg write never had, unlike setting `job.status` itself, which is
        # just an in-memory attribute write with no such gap.
        await _record_history(job, "done", chapter_count=len(chapters))
        job.status = "done"
    except asyncio.CancelledError:
        _clear_pause(job)
        # PR 226: app/jobs/store.py's cancel_job() cancels this task from outside - without
        # this handler the CancelledError would just propagate straight out (it's a
        # BaseException, not caught by `except Exception` below), leaving job.status stuck
        # wherever it was ("queued"/"running"/"exporting") forever, with nothing recorded
        # in download_history. Same "write history before the terminal status is visible
        # to a poller" ordering as every other branch here - then re-raises, since
        # swallowing it here would break asyncio's own cancellation contract for whatever
        # awaited this task (app/jobs/store.py's track_task()).
        logger.info(
            "Download of %s cancelled after %d/%d chapters", job.slug_url, job.completed, job.total
        )
        await _record_history(job, "cancelled", chapter_count=job.completed)
        job.status = "cancelled"
        raise
    except MultipleTitleTranslationsError as exc:
        _clear_pause(job)
        # Not a terminal state - the retry form on download_status.html re-POSTs with a
        # branch_id / translation_index, so no history entry yet.
        job.status = "needs_translation"
        job.ambiguous_chapters = exc.chapters
    except DownloadTitleInterruptedError as exc:
        _clear_pause(job)
        # Only reached once _download_title_riding_out_rate_limits() has given up - either
        # the cause wasn't rate limiting (nothing an automatic retry would fix) or
        # _RATE_LIMIT_RETRIES whole-call retries weren't enough. job.completed/job.total
        # already reflect exc.completed/exc.total - on_chapter() was called for each of
        # them before the underlying error hit. Map the *cause* (what actually stopped the
        # download) for the user-facing message, not this wrapper - it isn't itself in the
        # CLAUDE.md error table.
        cause = exc.__cause__
        logger.warning(
            "download_title() for %s interrupted after %d/%d chapters",
            job.slug_url,
            exc.completed,
            exc.total,
            exc_info=exc,
        )
        detail = (
            build_error_response(cause).content["detail"]
            if isinstance(cause, RanobeLibError)
            else "Внутренняя ошибка, попробуйте позже"
        )
        job.error = f"{detail} (скачано {exc.completed} из {exc.total} глав)"
        await _record_history(job, "error", chapter_count=exc.completed)
        job.status = "error"
    except RanobeLibError as exc:
        _clear_pause(job)
        logger.warning("%s downloading %s", type(exc).__name__, job.slug_url, exc_info=exc)
        job.error = build_error_response(exc).content["detail"]
        await _record_history(job, "error")
        job.status = "error"
    except Exception:
        _clear_pause(job)
        logger.exception("Unexpected error downloading %s", job.slug_url)
        job.error = "Внутренняя ошибка, попробуйте позже"
        await _record_history(job, "error")
        job.status = "error"


async def _download_title_riding_out_rate_limits(
    lib: _DownloadTitleClient,
    *,
    job: DownloadJob | None = None,
    slug_url: str,
    branch_id: int | None,
    translation_index: int | None,
    on_chapter: Callable[[int, int], None],
    sleep: Callable[[float], Awaitable[None]],
) -> list[Volume]:
    """`lib.download_title(...)`, automatically retried when rate limiting or pooled WAF
    cooldown interrupts it. The job stays "running" (with pause metadata) while this waits
    and retries from the SDK disk cache, so the user never has to restart by hand."""
    # When a multi-IP ProxyPool is active for bulk jobs, chapter_delay=0.0 lets the SDK's
    # TitleClient.download_title() engage concurrent multi-proxy fetching while each slot
    # keeps its own per-(proxy, host) pacing; direct single-IP mode keeps _CHAPTER_DELAY.
    pool = get_proxy_pool(priority="bulk")
    chapter_delay = 0.0 if has_active_proxy_pool(priority="bulk") else _CHAPTER_DELAY
    extra_kwargs: dict[str, object] = {}
    if pool is not None and len(pool) > 1 and _supports_concurrency(lib):
        # Cap concurrency to the proxy count (up to _BULK_CONCURRENCY_CAP) rather than
        # 2x pool size, so long novels don't trip DDoS-Guard as easily.
        extra_kwargs["concurrency"] = min(len(pool), _BULK_CONCURRENCY_CAP)

    rate_limit_attempts = 0
    blocked_attempts = 0
    while True:
        try:
            return await lib.download_title(
                branch_id=branch_id,
                translation_index=translation_index,
                chapter_delay=chapter_delay,
                on_chapter=on_chapter,
                **extra_kwargs,
            )
        except DownloadTitleInterruptedError as exc:
            cause = exc.__cause__
            if isinstance(cause, RateLimitError) and rate_limit_attempts < _RATE_LIMIT_RETRIES:
                rate_limit_attempts += 1
                delay = _rate_limit_delay(cause)
                logger.info(
                    "Rate limited downloading %s (%d/%d chapters), retrying in %.0fs "
                    "(attempt %d/%d)",
                    slug_url,
                    exc.completed,
                    exc.total,
                    delay,
                    rate_limit_attempts,
                    _RATE_LIMIT_RETRIES,
                )
                await _pause_before_retry(job, "rate_limit", delay, sleep)
                continue
            if (
                isinstance(cause, AccessBlockedError)
                and pool is not None
                and blocked_attempts < _BLOCKED_COOLDOWN_RETRIES
            ):
                blocked_attempts += 1
                delay = _blocked_cooldown_delay(pool)
                logger.info(
                    "Proxy pool cooled down downloading %s (%d/%d chapters), resuming in %.0fs "
                    "(attempt %d/%d)",
                    slug_url,
                    exc.completed,
                    exc.total,
                    delay,
                    blocked_attempts,
                    _BLOCKED_COOLDOWN_RETRIES,
                )
                await _pause_before_retry(job, "blocked", delay, sleep)
                continue
            raise
        except RateLimitError as exc:
            # Rate limited before the per-chapter loop even started (e.g. fetching the
            # chapter list itself), so there's no DownloadTitleInterruptedError to unwrap.
            if rate_limit_attempts >= _RATE_LIMIT_RETRIES:
                raise
            rate_limit_attempts += 1
            delay = _rate_limit_delay(exc)
            logger.info(
                "Rate limited fetching %s, retrying in %.0fs (attempt %d/%d)",
                slug_url,
                delay,
                rate_limit_attempts,
                _RATE_LIMIT_RETRIES,
            )
            await _pause_before_retry(job, "rate_limit", delay, sleep)
        except AccessBlockedError:
            if pool is None or blocked_attempts >= _BLOCKED_COOLDOWN_RETRIES:
                raise
            blocked_attempts += 1
            delay = _blocked_cooldown_delay(pool)
            logger.info(
                "Proxy pool cooled down fetching %s, resuming in %.0fs (attempt %d/%d)",
                slug_url,
                delay,
                blocked_attempts,
                _BLOCKED_COOLDOWN_RETRIES,
            )
            await _pause_before_retry(job, "blocked", delay, sleep)


async def _pause_before_retry(
    job: DownloadJob | None,
    reason: str,
    delay: float,
    sleep: Callable[[float], Awaitable[None]],
) -> None:
    if job is not None:
        job.pause_reason = reason  # type: ignore[assignment]
        job.retry_after_at = time.monotonic() + delay
    try:
        await sleep(delay)
    finally:
        if job is not None:
            _clear_pause(job)


def _blocked_cooldown_delay(pool: object) -> float:
    min_remaining = getattr(pool, "min_cooldown_remaining", None)
    remaining = min_remaining(_API_HOST) if callable(min_remaining) else None
    if isinstance(remaining, (int, float)) and remaining > 0:
        return min(float(remaining) + _COOLDOWN_BUFFER_SECONDS, _MAX_BLOCKED_WAIT_SECONDS)
    return _BLOCKED_FALLBACK_BACKOFF


def _rate_limit_delay(exc: RateLimitError) -> float:
    return _RATE_LIMIT_FALLBACK_BACKOFF if exc.retry_after is None else exc.retry_after


async def _record_history(
    job: DownloadJob, status: JobStatus, chapter_count: int | None = None
) -> None:
    """Called exactly once, at each point `job` reaches a terminal state (done or error) -
    also where `finished_at` gets set, the basis for sweep_expired_result_files() cleaning
    up an exported file nobody came back to download. The history write itself is a no-op
    for an anonymous download (no user_id, see create_job()), but the file it produced
    still needs sweeping regardless.

    Takes the terminal `status` as an explicit parameter rather than reading `job.status`
    - callers await this *before* setting `job.status` themselves, so a poller can never
    observe a terminal `job.status` before the history row it implies actually exists (see
    each call site's own comment on why that ordering matters now that this write goes
    over a real connection pool instead of a synchronous, gap-free call).

    Checks out its own connection via `connection()` rather than a route's own
    `Depends(get_connection)` - this whole function runs inside a background
    ``asyncio.create_task()`` (see app/api/downloads.py's `start_download()`) that outlives
    the request that started it, so there's no FastAPI request/dependency scope left to
    resolve one from by the time this runs."""
    job.finished_at = time.monotonic()
    if job.user_id is None:
        return
    async with connection() as conn:
        await record_download(
            conn,
            job.user_id,
            job.slug_url,
            job.fmt,
            status,
            chapter_count,
            job.error,
            job_id=job.id,
        )
