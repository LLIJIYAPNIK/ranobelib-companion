"""Display name, cover, and TOC metadata for Ranobe titles, with in-memory LRU+TTL caching.

The underlying ``ranobelib-python-sdk`` caches raw HTTP JSON responses on disk (``cache_dir``),
but reading and Pydantic-validating dozens of title/TOC files on every ``/profile``,
``/library``, or ``/`` click still burns hundreds of milliseconds of CPU and disk I/O.
A bounded process-local in-memory cache (capped at 5 minutes and at ``Settings.cache_ttl``)
with per-key in-flight coalescing keeps repeated section clicks instantaneous while still
honoring ``cache_ttl`` and ``open_client``'s SDK boundary.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from weakref import WeakKeyDictionary

import httpx
from ranobelib import RanobeLib as _DEFAULT_RANOBELIB
from ranobelib import RanobeLibError
from ranobelib.models import Title, Volume

from app.config import get_settings
from app.services import client as _client_mod
from app.services.client import open_client

_MEM_TTL_CAP_S = 300.0
_INFO_MAX_ITEMS = 512
_DETAILS_MAX_ITEMS = 256


class _TitleTTLCache[V]:
    def __init__(self, *, max_items: int) -> None:
        self._max_items = max_items
        self._store: OrderedDict[str, tuple[float, V]] = OrderedDict()
        self._in_flight: WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[str, asyncio.Task[V]]
        ] = WeakKeyDictionary()
        self.hits = 0
        self.misses = 0

    def clear(self) -> None:
        self._store.clear()
        self.hits = 0
        self.misses = 0

    def _ttl(self) -> float:
        if _client_mod.RanobeLib is not _DEFAULT_RANOBELIB:
            return 0.0
        cfg = get_settings().cache_ttl
        return min(cfg, _MEM_TTL_CAP_S) if cfg > 0 else 0.0

    def get(self, key: str) -> V | None:
        ttl = self._ttl()
        if ttl <= 0:
            return None
        entry = self._store.get(key)
        if entry is None:
            return None
        if time.monotonic() < entry[0]:
            self._store.move_to_end(key)
            return entry[1]
        self._store.pop(key, None)
        return None

    def put(self, key: str, value: V) -> None:
        ttl = self._ttl()
        if ttl <= 0:
            return
        self._store[key] = (time.monotonic() + ttl, value)
        self._store.move_to_end(key)
        while len(self._store) > self._max_items:
            self._store.popitem(last=False)

    async def get_or_load(self, key: str, loader: Callable[[], Awaitable[V]]) -> V:
        cached = self.get(key)
        if cached is not None:
            self.hits += 1
            return cached
        self.misses += 1
        ttl = self._ttl()
        if ttl <= 0:
            return await loader()

        loop = asyncio.get_running_loop()
        bucket = self._in_flight.get(loop)
        if bucket is None:
            bucket = {}
            self._in_flight[loop] = bucket

        task = bucket.get(key)
        if task is None:

            async def _run() -> V:
                value = await loader()
                self.put(key, value)
                return value

            task = asyncio.create_task(_run())
            bucket[key] = task

        try:
            return await asyncio.shield(task)
        finally:
            if bucket.get(key) is task and task.done():
                bucket.pop(key, None)


_info_cache: _TitleTTLCache[Title] = _TitleTTLCache(max_items=_INFO_MAX_ITEMS)
_info_toc_cache: _TitleTTLCache[tuple[Title, list[Volume]]] = _TitleTTLCache(
    max_items=_DETAILS_MAX_ITEMS
)


def clear_title_caches() -> None:
    """Clear in-memory Ranobe title/TOC caches (primarily for tests)."""
    _info_cache.clear()
    _info_toc_cache.clear()


def title_cache_stats() -> dict[str, int]:
    """Snapshot of Ranobe in-memory title/TOC cache utilization and hits/misses."""
    return {
        "items": len(_info_cache._store) + len(_info_toc_cache._store),
        "max_items": _info_cache._max_items + _info_toc_cache._max_items,
        "hits": _info_cache.hits + _info_toc_cache.hits,
        "misses": _info_cache.misses + _info_toc_cache.misses,
    }


def peek_cached_title_and_toc(slug_url: str) -> tuple[Title, list[Volume]] | None:
    """Return cached ``(Title, volumes)`` without triggering an SDK call on miss."""
    return _info_toc_cache.get(slug_url)


async def cached_title_info(slug_url: str) -> Title:
    """Return ``Title`` metadata for ``slug_url`` via the SDK with short in-memory caching."""
    existing_pair = _info_toc_cache.get(slug_url)
    if existing_pair is not None:
        return existing_pair[0]

    async def _load() -> Title:
        async with open_client(slug_url) as lib:
            return await lib.get_info()

    return await _info_cache.get_or_load(slug_url, _load)


async def cached_title_info_and_toc(slug_url: str) -> tuple[Title, list[Volume]]:
    """Return ``(Title, volumes)`` via the SDK with short in-memory caching."""

    async def _load() -> tuple[Title, list[Volume]]:
        async with open_client(slug_url) as lib:
            title = await lib.get_info()
            volumes = await lib.get_table_of_contents()
        _info_cache.put(slug_url, title)
        return title, volumes

    return await _info_toc_cache.get_or_load(slug_url, _load)


@dataclass(frozen=True)
class TitleSummary:
    name: str
    cover_url: str | None


async def title_summaries(slugs: set[str]) -> dict[str, TitleSummary]:
    """Name and cover per slug_url, fetched concurrently through the cached SDK layer."""
    if not slugs:
        return {}
    sem = asyncio.Semaphore(8)

    async def _one(slug_url: str) -> tuple[str, TitleSummary] | None:
        async with sem:
            try:
                title = await cached_title_info(slug_url)
            except (RanobeLibError, httpx.TransportError):
                return None
        return (
            slug_url,
            TitleSummary(
                name=title.rus_name or title.name,
                cover_url=title.cover.default or title.cover.md or title.cover.thumbnail,
            ),
        )

    results = await asyncio.gather(*(_one(slug) for slug in slugs))
    return {slug: summary for pair in results if pair is not None for slug, summary in (pair,)}


@dataclass(frozen=True)
class TitleDetails:
    name: str
    cover_url: str | None
    status: str | None
    volumes: list[Volume]
    summary: str | None = None


async def title_details(slug_url: str) -> TitleDetails | None:
    """Name, cover, status, description and chapters in the SDK's order, for the admin's
    title page (PR 346) and the home page's book on the go. None when the SDK can't resolve
    the title or ranobelib.me can't be reached - the page then shows what the
    application's own data has."""
    try:
        title, volumes = await cached_title_info_and_toc(slug_url)
    except (RanobeLibError, httpx.TransportError):
        return None
    return TitleDetails(
        name=title.rus_name or title.name,
        cover_url=title.cover.default or title.cover.md or title.cover.thumbnail,
        status=title.status.label if title.status else None,
        volumes=volumes,
        summary=title.summary,
    )


async def tables_of_contents(slugs: list[str]) -> dict[str, list[Volume]]:
    """Each title's chapters in the SDK's own order (`get_table_of_contents()`), for the
    admin analytics' reading positions (PR 346)."""
    if not slugs:
        return {}
    sem = asyncio.Semaphore(6)

    async def _one(slug_url: str) -> tuple[str, list[Volume]] | None:
        async with sem:
            pair = _info_toc_cache.get(slug_url)
            if pair is not None:
                return slug_url, pair[1]
            try:
                async with open_client(slug_url) as lib:
                    return slug_url, await lib.get_table_of_contents()
            except (RanobeLibError, httpx.TransportError):
                return None

    results = await asyncio.gather(*(_one(slug) for slug in slugs))
    return {slug: vols for pair in results if pair is not None for slug, vols in (pair,)}
