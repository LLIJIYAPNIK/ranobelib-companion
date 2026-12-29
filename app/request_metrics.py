"""Request latency and 5xx share for the admin panel's «Система» (PR 351).

An in-process ring buffer of the last MAX_SAMPLES requests (when, how long, which
status), filled by a middleware. It's a sliding window since the process started -
empty after every deploy or restart, and per process - which the page says. No external
monitoring, no stored series.

Static files and uploaded media aren't counted: they're served without touching the app's
own code, and thousands of 304s would drown out the pages and API calls this is about.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import FastAPI
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_SAMPLES = 10_000
SKIPPED_PREFIXES = ("/static/", "/avatars/", "/comment-attachments/")


@dataclass(frozen=True)
class Sample:
    at: float  # time.time()
    ms: float
    status: int


_samples: deque[Sample] = deque(maxlen=MAX_SAMPLES)


def record(ms: float, status: int, at: float | None = None) -> None:
    _samples.append(Sample(time.time() if at is None else at, ms, status))


def samples() -> list[Sample]:
    return list(_samples)


def clear() -> None:
    _samples.clear()


@dataclass
class _RequestTimings:
    db_ms: float = 0.0
    db_ops: int = 0
    sdk_ms: float = 0.0
    sdk_calls: int = 0


_timings_var: ContextVar[_RequestTimings | None] = ContextVar("_request_timings", default=None)


def add_db_timing(ms: float) -> None:
    timings = _timings_var.get()
    if timings is not None:
        timings.db_ms += ms
        timings.db_ops += 1


def add_sdk_timing(ms: float) -> None:
    timings = _timings_var.get()
    if timings is not None:
        timings.sdk_ms += ms
        timings.sdk_calls += 1


@asynccontextmanager
async def track_db_timing() -> AsyncIterator[None]:
    """Measure a block of DB queries for the current request's ``Server-Timing`` header."""
    if _timings_var.get() is None:
        yield
        return
    started = time.perf_counter()
    try:
        yield
    finally:
        add_db_timing((time.perf_counter() - started) * 1000)


def _format_server_timing(total_ms: float, timings: _RequestTimings) -> str:
    parts: list[str] = []
    if timings.db_ops:
        parts.append(f'db;dur={timings.db_ms:.1f};desc="{timings.db_ops}"')
    if timings.sdk_calls:
        parts.append(f'sdk;dur={timings.sdk_ms:.1f};desc="{timings.sdk_calls}"')
    parts.append(f"total;dur={total_ms:.1f}")
    return ", ".join(parts)


class _RequestMetricsMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path", "").startswith(SKIPPED_PREFIXES):
            await self.app(scope, receive, send)
            return

        timings = _RequestTimings()
        token = _timings_var.set(timings)
        started = time.perf_counter()
        recorded = False

        async def send_with_metrics(message: Message) -> None:
            nonlocal recorded
            if message["type"] == "http.response.start" and not recorded:
                total_ms = (time.perf_counter() - started) * 1000
                record(total_ms, int(message["status"]))
                recorded = True
                headers = MutableHeaders(scope=message)
                headers["Server-Timing"] = _format_server_timing(total_ms, timings)
            await send(message)

        try:
            await self.app(scope, receive, send_with_metrics)
        except Exception:
            if not recorded:
                record((time.perf_counter() - started) * 1000, 500)
                recorded = True
            raise
        finally:
            _timings_var.reset(token)


def install_request_metrics(app: FastAPI) -> None:
    """Registered last in app.main, so it's the outermost of the app's middlewares and
    times the whole request. An exception escaping the app counts as a 500 - that's what
    the client gets from Starlette's error handler."""
    app.add_middleware(_RequestMetricsMiddleware)


def percentile(sorted_ms: list[float], share: float) -> float | None:
    """Nearest-rank percentile of already sorted values; None for none."""
    if not sorted_ms:
        return None
    rank = max(1, math.ceil(share * len(sorted_ms)))
    return sorted_ms[rank - 1]


@dataclass(frozen=True)
class RequestStats:
    count: int
    p50: float | None
    p95: float | None
    p99: float | None
    errors: int  # 5xx
    since: float | None  # the oldest sample still in the window

    @property
    def error_share(self) -> float | None:
        return self.errors / self.count if self.count else None


def summarize(window: list[Sample]) -> RequestStats:
    durations = sorted(sample.ms for sample in window)
    return RequestStats(
        count=len(window),
        p50=percentile(durations, 0.50),
        p95=percentile(durations, 0.95),
        p99=percentile(durations, 0.99),
        errors=sum(1 for sample in window if sample.status >= 500),
        since=min((sample.at for sample in window), default=None),
    )


@dataclass(frozen=True)
class MinuteBucket:
    start: float  # the minute's first second, time.time()
    count: int
    p95: float | None


def per_minute(window: list[Sample], now: float, minutes: int = 60) -> list[MinuteBucket]:
    """p95 per minute for the last `minutes` minutes (the current one included), oldest
    first; a minute without requests has p95 None."""
    current = math.floor(now / 60) * 60
    first = current - (minutes - 1) * 60
    buckets: dict[float, list[float]] = {first + i * 60: [] for i in range(minutes)}
    for sample in window:
        start = math.floor(sample.at / 60) * 60
        if start in buckets:
            buckets[start].append(sample.ms)
    return [
        MinuteBucket(start, len(values), percentile(sorted(values), 0.95))
        for start, values in buckets.items()
    ]
