"""Short-term disk-bounded cache for exported whole-title manga CBZ/PDF archives.

Whole-title manga exports download thousands of page images at the SDK's paced 5 req/s
rate, so rebuilding the same title takes several minutes. Caching finished archives for a
short TTL (default 2 hours) under a strict disk cap (default 5 GiB, oldest-used evicted
first) lets repeat downloads serve immediately without risking VPS disk exhaustion.
"""

from __future__ import annotations

import errno
import hashlib
import logging
import os
import shutil
import time
from pathlib import Path
from uuid import uuid4

from app.config import get_settings

logger = logging.getLogger(__name__)


def cache_key_path(
    cache_dir: Path,
    slug_url: str,
    fmt: str,
    translation_index: int | None,
    *,
    branch_id: int | None = None,
) -> Path:
    """Deterministic safe filename inside ``cache_dir`` for a whole-title export."""
    suffix = f"\0b:{branch_id}" if branch_id is not None else ""
    key_raw = f"{slug_url}\0{fmt.lower()}\0{translation_index}{suffix}".encode()
    digest = hashlib.sha256(key_raw).hexdigest()[:32]
    safe_fmt = "".join(ch for ch in fmt.lower() if ch.isalnum()) or "bin"
    return cache_dir / f"{digest}.{safe_fmt}"


def get_cached_export(
    slug_url: str,
    fmt: str,
    translation_index: int | None = None,
    *,
    branch_id: int | None = None,
    now: float | None = None,
) -> Path | None:
    """Return a fresh cached export archive if present and within TTL, else ``None``."""
    settings = get_settings()
    ttl = settings.manga_export_cache_ttl
    max_bytes = settings.manga_export_cache_max_bytes
    if ttl <= 0 or max_bytes <= 0:
        return None

    path = cache_key_path(
        settings.manga_export_cache_dir, slug_url, fmt, translation_index, branch_id=branch_id
    )
    try:
        st = path.stat()
    except OSError:
        return None

    current = time.time() if now is None else now
    if current - st.st_mtime > ttl:
        _safe_unlink(path)
        return None

    # Refresh mtime so LRU eviction keeps recently downloaded titles.
    try:
        os.utime(path, (current, current))
    except OSError:
        pass
    return path


def store_cached_export(
    slug_url: str,
    fmt: str,
    translation_index: int | None,
    src_path: Path,
    *,
    branch_id: int | None = None,
    now: float | None = None,
    protected_paths: set[Path] | None = None,
) -> Path | None:
    """Move ``src_path`` into the bounded export cache and evict stale/oldest entries.

    Returns the cached ``Path`` on success, or ``None`` if caching is disabled or the
    file itself exceeds ``manga_export_cache_max_bytes`` (leaving ``src_path`` intact for
    one-shot serving and deletion). Any paths in ``protected_paths`` (e.g. finished jobs
    whose requester has not downloaded the archive yet) are never evicted.
    """
    settings = get_settings()
    ttl = settings.manga_export_cache_ttl
    max_bytes = settings.manga_export_cache_max_bytes
    if ttl <= 0 or max_bytes <= 0:
        return None

    try:
        size = src_path.stat().st_size
    except OSError:
        return None

    if size <= 0 or size > max_bytes:
        return None

    cache_dir = settings.manga_export_cache_dir
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_key_path(cache_dir, slug_url, fmt, translation_index, branch_id=branch_id)

    try:
        _move_atomic(src_path, dest)
    except OSError:
        logger.warning("Failed to store manga export cache entry %s", dest, exc_info=True)
        return None

    current = time.time() if now is None else now
    try:
        os.utime(dest, (current, current))
    except OSError:
        pass

    evict_export_cache(
        cache_dir,
        ttl=ttl,
        max_bytes=max_bytes,
        protect=dest,
        protected_paths=protected_paths,
        now=current,
    )
    return dest


def evict_export_cache(
    cache_dir: Path,
    *,
    ttl: float,
    max_bytes: int,
    protect: Path | None = None,
    protected_paths: set[Path] | None = None,
    now: float | None = None,
) -> None:
    """Remove expired entries and evict oldest-mtime files until total size <= ``max_bytes``."""
    if not cache_dir.exists():
        return

    current = time.time() if now is None else now
    protected_resolved: set[Path] = set()
    if protect is not None:
        protected_resolved.add(protect.resolve())
    if protected_paths:
        for path in protected_paths:
            try:
                protected_resolved.add(path.resolve())
            except OSError:
                continue
    survivors: list[tuple[float, int, Path]] = []

    for entry in cache_dir.iterdir():
        if not entry.is_file():
            continue
        if entry.name.endswith(".tmp"):
            # Reap orphaned partial temp exports left behind by an abrupt container restart.
            if entry.name.startswith(".export-"):
                try:
                    if (current - entry.stat().st_mtime) > max(ttl, 3600.0):
                        _safe_unlink(entry)
                except OSError:
                    pass
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        is_protected = entry.resolve() in protected_resolved
        if not is_protected and ttl > 0 and (current - st.st_mtime) > ttl:
            _safe_unlink(entry)
            continue
        survivors.append((st.st_mtime, st.st_size, entry))

    total_bytes = sum(size for _, size, _ in survivors)
    if total_bytes <= max_bytes:
        return

    # Oldest mtime first (LRU eviction), skipping protected (undelivered) archives.
    survivors.sort(key=lambda item: item[0])
    for _mtime, size, path in survivors:
        if total_bytes <= max_bytes:
            break
        if path.resolve() in protected_resolved:
            continue
        if _safe_unlink(path):
            total_bytes -= size


def _move_atomic(src: Path, dest: Path) -> None:
    """Move ``src`` onto ``dest`` atomically, falling back across filesystems."""
    try:
        os.replace(src, dest)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise

    tmp_dest = dest.with_name(f".{dest.name}.{uuid4().hex}.tmp")
    try:
        shutil.copy2(src, tmp_dest)
        os.replace(tmp_dest, dest)
    except Exception:
        _safe_unlink(tmp_dest)
        raise
    _safe_unlink(src)


def _safe_unlink(path: Path) -> bool:
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError:
        return False
