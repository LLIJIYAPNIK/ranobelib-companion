"""Service layer over ``py-aniliberty`` (wave 42, PR 371).

Every anime route calls into this module (and ``app/services/anime_client.py``) rather than
touching ``AniLiberty`` directly, matching the boundary ``app/services/client.py`` and
``app/services/catalog.py`` maintain for ``ranobelib-python-sdk``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote
from weakref import WeakKeyDictionary

from aniliberty import (
    AgeRating,
    AniLibertyError,
    Episode,
    Franchise,
    Genre,
    Image,
    ImageSet,
    Page,
    Release,
    ScheduledRelease,
    ScheduleNow,
    SortingOption,
    ValueDescription,
)

from app.config import get_settings
from app.services.anime_client import open_anime_client

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CatalogReferences:
    """Reference filter values sourced from ``client.catalog.references``."""

    genres: list[Genre]
    types: list[ValueDescription[str]]
    seasons: list[ValueDescription[str]]
    years: list[int]
    age_ratings: list[AgeRating]
    publish_statuses: list[ValueDescription[str]]
    production_statuses: list[ValueDescription[str]]
    sorting: list[SortingOption]


class _AsyncTTLCache[V]:
    """Bounded in-memory LRU + TTL cache with per-key in-flight coalescing.

    Temporary application-side cache until ``py-aniliberty`` ships built-in response
    caching (https://github.com/LLIJIYAPNIK/py-aniliberty/issues/42).
    """

    def __init__(self, *, max_items: int, max_ttl: float) -> None:
        self._max_items = max_items
        self._max_ttl = max_ttl
        self._store: OrderedDict[Hashable, tuple[float, V]] = OrderedDict()
        self._in_flight: WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[Hashable, asyncio.Task[V]]
        ] = WeakKeyDictionary()
        self.hits = 0
        self.misses = 0

    def clear(self) -> None:
        self._store.clear()
        self.hits = 0
        self.misses = 0

    def _effective_ttl(self) -> float:
        configured = get_settings().aniliberty_cache_ttl
        if configured <= 0:
            return 0.0
        return min(configured, self._max_ttl)

    def _loop_bucket(self) -> dict[Hashable, asyncio.Task[V]]:
        loop = asyncio.get_running_loop()
        bucket = self._in_flight.get(loop)
        if bucket is None:
            bucket = {}
            self._in_flight[loop] = bucket
        return bucket

    async def get_or_load(
        self,
        key: Hashable,
        loader: Callable[[], Awaitable[V]],
        *,
        force_refresh: bool = False,
    ) -> V:
        ttl = self._effective_ttl()
        if ttl <= 0:
            return await loader()

        now = time.monotonic()
        if not force_refresh:
            cached = self._store.get(key)
            if cached is not None:
                if now < cached[0]:
                    self._store.move_to_end(key)
                    self.hits += 1
                    return cached[1]
                self._store.pop(key, None)
        self.misses += 1

        bucket = self._loop_bucket()
        task = bucket.get(key)
        if task is None:

            async def _run() -> V:
                value = await loader()
                self._store[key] = (time.monotonic() + ttl, value)
                self._store.move_to_end(key)
                while len(self._store) > self._max_items:
                    self._store.popitem(last=False)
                return value

            task = asyncio.create_task(_run())
            bucket[key] = task

        try:
            return await asyncio.shield(task)
        finally:
            if bucket.get(key) is task and task.done():
                bucket.pop(key, None)


# TODO(py-aniliberty#42): remove these lightweight in-memory TTL caches once py-aniliberty
# adds built-in response caching (cache_dir / cache_ttl) like ranobelib-python-sdk:
# https://github.com/LLIJIYAPNIK/py-aniliberty/issues/42
_references_cache: tuple[float, CatalogReferences] | None = None
_references_lock = asyncio.Lock()
_catalog_cache: _AsyncTTLCache[Page[Release]] = _AsyncTTLCache(max_items=128, max_ttl=300.0)
_release_cache: _AsyncTTLCache[Release] = _AsyncTTLCache(max_items=256, max_ttl=600.0)
_franchise_cache: _AsyncTTLCache[list[Franchise]] = _AsyncTTLCache(max_items=256, max_ttl=1800.0)
_schedule_cache: _AsyncTTLCache[Any] = _AsyncTTLCache(max_items=16, max_ttl=300.0)


def clear_references_cache() -> None:
    """Clear all cached AniLiberty responses (catalog references, pages, releases, schedule)."""
    global _references_cache
    _references_cache = None
    _catalog_cache.clear()
    _release_cache.clear()
    _franchise_cache.clear()
    _schedule_cache.clear()


clear_anime_caches = clear_references_cache


def anime_cache_stats() -> dict[str, int]:
    """Snapshot of AniLiberty in-memory LRU/TTL caches across catalog, releases, schedule."""
    caches = (_catalog_cache, _release_cache, _franchise_cache, _schedule_cache)
    return {
        "items": sum(len(c._store) for c in caches),
        "max_items": sum(c._max_items for c in caches),
        "hits": sum(c.hits for c in caches),
        "misses": sum(c.misses for c in caches),
    }


async def get_catalog_references(*, force_refresh: bool = False) -> CatalogReferences:
    """Fetch all catalog filter reference lists from AniLiberty."""
    global _references_cache
    ttl = get_settings().aniliberty_cache_ttl
    now = time.monotonic()
    if (
        not force_refresh
        and ttl > 0
        and _references_cache is not None
        and now < _references_cache[0]
    ):
        return _references_cache[1]

    async with _references_lock:
        now = time.monotonic()
        if (
            not force_refresh
            and ttl > 0
            and _references_cache is not None
            and now < _references_cache[0]
        ):
            return _references_cache[1]
        async with open_anime_client() as client:
            refs = client.catalog.references
            (
                genres,
                types,
                seasons,
                years,
                age_ratings,
                publish_statuses,
                production_statuses,
                sorting,
            ) = await asyncio.gather(
                refs.genres(),
                refs.types(),
                refs.seasons(),
                refs.years(),
                refs.age_ratings(),
                refs.publish_statuses(),
                refs.production_statuses(),
                refs.sorting(),
            )
        result = CatalogReferences(
            genres=genres,
            types=types,
            seasons=seasons,
            years=years,
            age_ratings=age_ratings,
            publish_statuses=publish_statuses,
            production_statuses=production_statuses,
            sorting=sorting,
        )
        if ttl > 0:
            _references_cache = (time.monotonic() + ttl, result)
        return result


async def list_catalog_releases(
    *,
    genres: Sequence[int] | None = None,
    types: Sequence[str] | None = None,
    seasons: Sequence[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    search: str | None = None,
    sorting: str | None = None,
    age_ratings: Sequence[str] | None = None,
    publish_statuses: Sequence[str] | None = None,
    production_statuses: Sequence[str] | None = None,
    page: int | None = None,
    limit: int | None = None,
) -> Page[Release]:
    """Return one page of catalog releases matching the requested filters."""
    cleaned_search = (search or "").strip() or None
    cache_key = (
        tuple(genres or ()),
        tuple(types or ()),
        tuple(seasons or ()),
        year_from,
        year_to,
        cleaned_search,
        sorting or None,
        tuple(age_ratings or ()),
        tuple(publish_statuses or ()),
        tuple(production_statuses or ()),
        page,
        limit,
    )

    async def _load() -> Page[Release]:
        async with open_anime_client() as client:
            return await client.catalog.releases(
                genres=genres or None,
                types=types or None,
                seasons=seasons or None,
                year_from=year_from,
                year_to=year_to,
                search=cleaned_search,
                sorting=sorting or None,  # type: ignore[arg-type]
                age_ratings=age_ratings or None,  # type: ignore[arg-type]
                publish_statuses=publish_statuses or None,  # type: ignore[arg-type]
                production_statuses=production_statuses or None,  # type: ignore[arg-type]
                page=page,
                limit=limit,
            )

    return await _catalog_cache.get_or_load(cache_key, _load)


async def search_anime_releases(query: str) -> list[Release]:
    """Quick fuzzy search by anime title/alias."""
    cleaned = query.strip()
    if not cleaned:
        return []
    async with open_anime_client() as client:
        return await client.app.search_releases(cleaned)


async def get_latest_releases(*, limit: int = 12) -> list[Release]:
    """Return releases that recently received new episodes."""

    async def _load() -> list[Release]:
        async with open_anime_client() as client:
            return await client.releases.latest(limit=limit)

    return await _schedule_cache.get_or_load(("latest", limit), _load)


async def pick_random_release() -> Release | None:
    """Return one random anime release, or ``None`` if the API returned an empty list."""
    async with open_anime_client() as client:
        releases = await client.releases.random(limit=1)
    return releases[0] if releases else None


async def get_release(alias_or_id: int | str) -> Release:
    """Fetch full release details (including episodes and HLS links) by alias or ID."""
    cache_key = str(alias_or_id)

    async def _load() -> Release:
        async with open_anime_client() as client:
            return await client.releases.get(alias_or_id)

    return await _release_cache.get_or_load(cache_key, _load)


async def get_episode(episode_id: str) -> Episode:
    """Fetch a single episode by its UUID."""
    async with open_anime_client() as client:
        return await client.episodes.get(episode_id)


async def get_release_franchises(release: int | Release) -> list[Franchise]:
    """Fetch franchises (seasons / movies / spin-offs) for a release.

    Franchises are an auxiliary block on the release page, never a reason to fail the page:
    any SDK error is logged and degrades cleanly to an empty list.
    """
    cache_key = release.id if isinstance(release, Release) else int(release)

    async def _load() -> list[Franchise]:
        async with open_anime_client() as client:
            return await client.franchises.for_release(release)

    try:
        return await _franchise_cache.get_or_load(cache_key, _load)
    except AniLibertyError:
        release_key = release.alias if isinstance(release, Release) else str(release)
        logger.warning("couldn't fetch franchises for anime release %s", release_key, exc_info=True)
        return []


async def get_schedule_now() -> ScheduleNow:
    """Fetch the airing schedule for yesterday, today, and tomorrow."""

    async def _load() -> ScheduleNow:
        async with open_anime_client() as client:
            return await client.schedule.now()

    return await _schedule_cache.get_or_load(("schedule", "now"), _load)


async def get_schedule_week() -> list[ScheduledRelease]:
    """Fetch the airing schedule for the entire current week."""

    async def _load() -> list[ScheduledRelease]:
        async with open_anime_client() as client:
            return await client.schedule.week()

    return await _schedule_cache.get_or_load(("schedule", "week"), _load)


def raw_poster_url(image: Image | ImageSet | None) -> str | None:
    """Pick the best upstream display URL for a release poster or episode preview.

    Prefers the WebP ``optimized`` variant when present, falling back to the original image.
    """
    if image is None:
        return None
    optimized = getattr(image, "optimized", None)
    candidates = (
        optimized.preview_url if optimized else None,
        image.preview_url,
        optimized.src_url if optimized else None,
        image.src_url,
        optimized.thumbnail_url if optimized else None,
        image.thumbnail_url,
    )
    return next((url for url in candidates if url), None)


def proxy_anime_image_url(url: str | None) -> str | None:
    """Route external AniLiberty image URLs through our same-origin ``/images/view`` proxy.

    Direct browser fetches to ``aniliberty.top`` / ``anilibria.top`` frequently stall or
    fail under ISP blocking/throttling; proxying keeps posters reliable and server-cached.
    """
    if not url:
        return None
    if url.startswith(("http://", "https://")):
        return f"/images/view?url={quote(url, safe='')}"
    return url


def poster_url(image: Image | ImageSet | None) -> str | None:
    """Return a browser-ready (same-origin proxied) URL for an anime poster or preview."""
    return proxy_anime_image_url(raw_poster_url(image))


def episode_hls_sources(episode: Episode) -> list[tuple[str, str]]:
    """Return available ``(quality_label, hls_url)`` pairs ordered highest to lowest.

    Torrents are intentionally never exposed here (wave 42 focuses strictly on HLS).
    """
    sources: list[tuple[str, str]] = []
    for label, url in (
        ("1080p", episode.hls_1080),
        ("720p", episode.hls_720),
        ("480p", episode.hls_480),
    ):
        if url:
            sources.append((label, url))
    return sources
