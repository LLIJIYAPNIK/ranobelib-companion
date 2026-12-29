"""In-memory rate limiting for POST /login and POST /register (PR 188).

A single process-wide dict, keyed by a caller-chosen string (IP + email, namespaced per
route) - the same MVP treatment CLAUDE.md's roadmap already gives the job store
(app/jobs/store.py): single-process deployment, no Redis/RQ/Celery unless horizontal
scaling actually becomes necessary.
"""

from __future__ import annotations

import time

_WINDOW_SECONDS = 60.0
_MAX_ATTEMPTS = 5
_MAX_TRACKED_KEYS = 10_000
_PRUNE_INTERVAL_SECONDS = 300.0

_attempts: dict[str, list[float]] = {}
_last_prune_at: float | None = None
_max_seen_window: float = _WINDOW_SECONDS


def _prune_stale_keys(now: float) -> None:
    global _last_prune_at
    cutoff = now - _max_seen_window
    stale = [k for k, ts in _attempts.items() if not ts or ts[-1] <= cutoff]
    for k in stale:
        _attempts.pop(k, None)
    while len(_attempts) > _MAX_TRACKED_KEYS:
        _attempts.pop(next(iter(_attempts)), None)
    _last_prune_at = now


def is_rate_limited(
    key: str, *, max_attempts: int = _MAX_ATTEMPTS, window_seconds: float = _WINDOW_SECONDS
) -> bool:
    """Records this attempt against `key` and reports whether it exceeds the limit.

    The attempt is recorded even when it's already over the limit, so repeatedly
    retrying past the limit doesn't slide the window back and reset the count - each
    excess attempt just extends how long the key stays limited.
    """
    global _max_seen_window
    now = time.monotonic()
    if window_seconds > _max_seen_window:
        _max_seen_window = window_seconds
    if _attempts and (
        len(_attempts) >= _MAX_TRACKED_KEYS
        or _last_prune_at is None
        or now - _last_prune_at >= _PRUNE_INTERVAL_SECONDS
    ):
        _prune_stale_keys(now)
    timestamps = _attempts.setdefault(key, [])
    timestamps[:] = [t for t in timestamps if now - t < window_seconds]
    timestamps.append(now)
    return len(timestamps) > max_attempts
