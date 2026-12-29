"""Thin async service layer over ``mangalib-python-sdk`` (wave 43, PR 381).

All calls into ``mangalib.MangaLib`` and ``mangalib.Catalog`` go through this module and
``app/services/manga_client.py``. Route handlers stay thin and never construct SDK clients
or swallow SDK exceptions directly.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from weakref import WeakKeyDictionary

import httpx
from mangalib import (
    CatalogPage,
    Chapter,
    ChapterBranch,
    Country,
    Genre,
    ImageServer,
    Label,
    MangaLibError,
    Page,
    Relation,
    Title,
    Volume,
)
from mangalib.catalog import DEFAULT_SORT
from mangalib.exporters import EXPORTERS

from app.config import get_settings
from app.services.manga_client import open_manga_catalog, open_manga_client

logger = logging.getLogger(__name__)

_MANGA_REF_MEM_TTL_S = 300.0
_MANGA_INFO_MAX_ITEMS = 512
_MANGA_TOC_MAX_ITEMS = 256
_manga_refs_cache: tuple[float, MangaCatalogReferences] | None = None
_manga_info_cache: OrderedDict[str, tuple[float, Title]] = OrderedDict()
_manga_info_toc_cache: OrderedDict[str, tuple[float, tuple[Title, list[Volume]]]] = OrderedDict()
_manga_cache_hits = 0
_manga_cache_misses = 0
_manga_in_flight: WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[tuple[str, str], asyncio.Task[object]]
] = WeakKeyDictionary()


def clear_manga_catalog_cache() -> None:
    """Clear in-memory Manga catalog and title/TOC caches (primarily for tests)."""
    global _manga_refs_cache, _manga_cache_hits, _manga_cache_misses
    _manga_refs_cache = None
    _manga_info_cache.clear()
    _manga_info_toc_cache.clear()
    _manga_cache_hits = 0
    _manga_cache_misses = 0


def manga_cache_stats() -> dict[str, int]:
    """Snapshot of Manga in-memory title/TOC cache utilization and hits/misses."""
    return {
        "items": len(_manga_info_cache) + len(_manga_info_toc_cache),
        "max_items": _MANGA_INFO_MAX_ITEMS + _MANGA_TOC_MAX_ITEMS,
        "hits": _manga_cache_hits,
        "misses": _manga_cache_misses,
    }


def _manga_mem_ttl() -> float:
    ttl_cfg = get_settings().manga_cache_ttl
    return min(ttl_cfg, _MANGA_REF_MEM_TTL_S) if ttl_cfg > 0 else 0.0


def _lru_get[V](store: OrderedDict[str, tuple[float, V]], key: str) -> V | None:
    global _manga_cache_hits, _manga_cache_misses
    entry = store.get(key)
    if entry is None:
        _manga_cache_misses += 1
        return None
    if time.monotonic() < entry[0]:
        store.move_to_end(key)
        _manga_cache_hits += 1
        return entry[1]
    store.pop(key, None)
    _manga_cache_misses += 1
    return None


def _lru_put[V](
    store: OrderedDict[str, tuple[float, V]], key: str, value: V, *, max_items: int, ttl: float
) -> None:
    if ttl <= 0:
        return
    store[key] = (time.monotonic() + ttl, value)
    store.move_to_end(key)
    while len(store) > max_items:
        store.popitem(last=False)


async def _coalesce_manga[V](
    kind: str, slug_url: str, loader: Callable[[], Awaitable[V]]
) -> V:
    loop = asyncio.get_running_loop()
    bucket = _manga_in_flight.get(loop)
    if bucket is None:
        bucket = {}
        _manga_in_flight[loop] = bucket
    key = (kind, slug_url)
    task = bucket.get(key)
    if task is None:
        task = asyncio.create_task(loader())  # type: ignore[arg-type]
        bucket[key] = task
    try:
        return await asyncio.shield(task)  # type: ignore[return-value]
    finally:
        if bucket.get(key) is task and task.done():
            bucket.pop(key, None)

# Bounded server-side timeouts so a stalled upstream connection or multi-server SDK retry
# loop never pins a reader request until nginx's 120s gateway timeout.
PAGE_DOWNLOAD_TIMEOUT_S = 18.0
CHAPTER_DATA_TIMEOUT_S = 20.0

_PageKey = tuple[str, str, str | None]
_in_flight_pages: WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[_PageKey, asyncio.Task[bytes]]
] = WeakKeyDictionary()


def _loop_in_flight() -> dict[_PageKey, asyncio.Task[bytes]]:
    loop = asyncio.get_running_loop()
    bucket = _in_flight_pages.get(loop)
    if bucket is None:
        bucket = {}
        _in_flight_pages[loop] = bucket
    return bucket


@dataclass(frozen=True)
class MangaCatalogReferences:
    genres: list[Genre]
    types: list[Country]
    statuses: list[Label]


def available_manga_export_formats() -> list[str]:
    """Export formats currently registered in ``mangalib.exporters.EXPORTERS``."""
    return sorted(EXPORTERS)


def cover_url(title: Title) -> str | None:
    """Best available cover URL for a MangaLib ``Title``."""
    return title.cover.default or title.cover.md or title.cover.thumbnail


def is_webtoon_type(title: Title) -> bool:
    """True when the title's format is natively vertical strip (manhwa, manhua, webtoon)."""
    label = (title.country.name if title.country else "").lower()
    return any(
        word in label
        for word in ("манхва", "маньхуа", "вебтун", "manhwa", "manhua", "webtoon")
    )


async def get_manga_catalog_references() -> MangaCatalogReferences:
    """Fetch filter references (genres, title types/countries, statuses) from ``Catalog``."""
    global _manga_refs_cache
    ttl_cfg = get_settings().manga_cache_ttl
    ttl = min(ttl_cfg, _MANGA_REF_MEM_TTL_S) if ttl_cfg > 0 else 0.0
    now = time.monotonic()
    if ttl > 0 and _manga_refs_cache is not None and now < _manga_refs_cache[0]:
        return _manga_refs_cache[1]
    async with open_manga_catalog() as catalog:
        genres, types, statuses = await asyncio.gather(
            catalog.list_genres(),
            catalog.list_countries(),
            catalog.list_statuses(),
        )
    refs = MangaCatalogReferences(genres=genres, types=types, statuses=statuses)
    if ttl > 0 and (genres or types or statuses):
        _manga_refs_cache = (time.monotonic() + ttl, refs)
    return refs


async def list_manga_catalog(
    *,
    page: int = 1,
    query: str | None = None,
    sort: str = DEFAULT_SORT,
    genres: list[int] | None = None,
    countries: list[int] | None = None,
    tags: list[int] | None = None,
    statuses: list[int] | None = None,
    min_chapters: int | None = None,
) -> CatalogPage:
    """Fetch one page of the mangalib.me catalog."""
    async with open_manga_catalog() as catalog:
        return await catalog.list_titles(
            page=page,
            query=query or None,
            sort=sort,
            genres=genres or None,
            countries=countries or None,
            tags=tags or None,
            statuses=statuses or None,
            min_chapters=min_chapters,
        )


async def pick_random_manga(
    *,
    query: str | None = None,
    genres: list[int] | None = None,
    countries: list[int] | None = None,
    tags: list[int] | None = None,
    statuses: list[int] | None = None,
    min_chapters: int | None = None,
) -> Title | None:
    """Pick a random manga title from the first few catalog pages matching the filters."""
    first = await list_manga_catalog(
        page=1,
        query=query,
        genres=genres,
        countries=countries,
        tags=tags,
        statuses=statuses,
        min_chapters=min_chapters,
    )
    if not first.items:
        return None
    if not first.has_next_page:
        return random.choice(first.items)
    target_page = random.randint(1, 5)
    if target_page == 1:
        return random.choice(first.items)
    chosen = await list_manga_catalog(
        page=target_page,
        query=query,
        genres=genres,
        countries=countries,
        tags=tags,
        statuses=statuses,
        min_chapters=min_chapters,
    )
    pool = chosen.items or first.items
    return random.choice(pool)


async def get_manga_info(slug_url: str, *, refresh: bool = False) -> Title:
    ttl = _manga_mem_ttl()
    if not refresh and ttl > 0:
        cached = _lru_get(_manga_info_cache, slug_url)
        if cached is not None:
            return cached
        cached_pair = _lru_get(_manga_info_toc_cache, slug_url)
        if cached_pair is not None:
            return cached_pair[0]

    async def _load() -> Title:
        async with open_manga_client(slug_url) as lib:
            title = await lib.get_info(refresh=refresh)
        _lru_put(_manga_info_cache, slug_url, title, max_items=_MANGA_INFO_MAX_ITEMS, ttl=ttl)
        return title

    if refresh or ttl <= 0:
        return await _load()
    return await _coalesce_manga("info", slug_url, _load)


async def get_manga_toc(slug_url: str, *, refresh: bool = False) -> list[Volume]:
    ttl = _manga_mem_ttl()
    if not refresh and ttl > 0:
        cached_pair = _lru_get(_manga_info_toc_cache, slug_url)
        if cached_pair is not None:
            return cached_pair[1]
    async with open_manga_client(slug_url) as lib:
        return await lib.get_table_of_contents(refresh=refresh)


async def get_manga_info_and_toc(
    slug_url: str, *, refresh: bool = False
) -> tuple[Title, list[Volume]]:
    """Fetch both title info and table of contents within one SDK session."""
    ttl = _manga_mem_ttl()
    if not refresh and ttl > 0:
        cached = _lru_get(_manga_info_toc_cache, slug_url)
        if cached is not None:
            return cached

    async def _load() -> tuple[Title, list[Volume]]:
        async with open_manga_client(slug_url) as lib:
            info = await lib.get_info(refresh=refresh)
            toc = await lib.get_table_of_contents(refresh=refresh)
        _lru_put(_manga_info_cache, slug_url, info, max_items=_MANGA_INFO_MAX_ITEMS, ttl=ttl)
        _lru_put(
            _manga_info_toc_cache,
            slug_url,
            (info, toc),
            max_items=_MANGA_TOC_MAX_ITEMS,
            ttl=ttl,
        )
        return info, toc

    if refresh or ttl <= 0:
        return await _load()
    return await _coalesce_manga("info_toc", slug_url, _load)


async def get_manga_translations(slug_url: str, volume: int, number: str) -> list[ChapterBranch]:
    async with open_manga_client(slug_url) as lib:
        return await lib.get_translations(volume=volume, number=number)


async def get_manga_chapter(
    slug_url: str,
    volume: int,
    number: str,
    *,
    branch_id: int | None = None,
    refresh: bool = False,
) -> Chapter:
    async with open_manga_client(slug_url) as lib:
        return await lib.get_chapter(
            volume=volume,
            number=number,
            branch_id=branch_id,
            refresh=refresh,
        )


async def get_manga_chapter_with_context(
    slug_url: str,
    volume: int,
    number: str,
    *,
    branch_id: int | None = None,
) -> tuple[Title, list[Volume], Chapter]:
    """Fetch title info, TOC and chapter pages inside a single ``MangaLib`` session."""
    async with open_manga_client(slug_url) as lib:
        info = await lib.get_info()
        toc = await lib.get_table_of_contents()
        chapter = await lib.get_chapter(
            volume=volume,
            number=number,
            branch_id=branch_id,
        )
    return info, toc, chapter


async def list_manga_image_servers(slug_url: str) -> list[ImageServer]:
    async with open_manga_client(slug_url) as lib:
        return await lib.list_image_servers()


async def _download_manga_page_once(
    slug_url: str,
    page: Page,
    *,
    server: str | None = None,
    timeout: float | None = None,
) -> bytes:
    effective_timeout = PAGE_DOWNLOAD_TIMEOUT_S if timeout is None else timeout
    try:
        async with open_manga_client(slug_url) as lib:
            return await asyncio.wait_for(
                lib.download_page(page, server=server),
                timeout=effective_timeout,
            )
    except TimeoutError as exc:
        raise httpx.ReadTimeout(
            f"Timed out downloading manga page {page.number} for {slug_url}"
        ) from exc


async def download_manga_page(
    slug_url: str,
    page: Page,
    *,
    server: str | None = None,
    fresh: bool = False,
) -> bytes:
    """Download one manga page image via the SDK's paced, fallback-enabled fetcher.

    Coalesces concurrent identical requests (e.g. preload + active ``<img>`` slot) into a
    single upstream download and bounds total wait time by ``PAGE_DOWNLOAD_TIMEOUT_S`` so a
    stalled image server fails fast (504) instead of hanging the reader indefinitely. Pass
    ``fresh=True`` for explicit client retries to bypass a potentially slow in-flight task.
    """
    if fresh:
        return await _download_manga_page_once(slug_url, page, server=server)

    inflight = _loop_in_flight()
    key: _PageKey = (slug_url, page.url, server)
    task = inflight.get(key)
    if task is None or task.done():
        task = asyncio.create_task(_download_manga_page_once(slug_url, page, server=server))
        inflight[key] = task

        def _cleanup(done_task: asyncio.Task[bytes]) -> None:
            if inflight.get(key) is done_task:
                inflight.pop(key, None)
            if not done_task.cancelled():
                # Retrieve any exception so disconnected callers never trigger
                # "Task exception was never retrieved" warnings.
                done_task.exception()

        task.add_done_callback(_cleanup)

    return await asyncio.shield(task)


async def manga_chapter_size(
    slug_url: str,
    volume: int,
    number: str,
    *,
    branch_id: int | None = None,
) -> int:
    async with open_manga_client(slug_url) as lib:
        chapter = await lib.get_chapter(
            volume=volume,
            number=number,
            branch_id=branch_id,
        )
        return await lib.chapter_size(chapter)


async def estimate_manga_title_size(
    slug_url: str,
    *,
    branch_id: int | None = None,
    translation_index: int | None = None,
) -> int:
    async with open_manga_client(slug_url) as lib:
        return await lib.estimate_title_size(
            branch_id=branch_id,
            translation_index=translation_index,
        )


async def export_manga_chapters(
    slug_url: str,
    chapters: Chapter | Volume | Sequence[Chapter | Volume],
    *,
    fmt: str,
    path: Path,
    on_chapter: Callable[[int, int], None] | None = None,
) -> Path:
    async with open_manga_client(slug_url) as lib:
        return await lib.export(chapters, fmt=fmt, path=path, on_chapter=on_chapter)


async def get_manga_relations(slug_url: str) -> list[Relation]:
    """Fetch a manga title's related releases; degrades to ``[]`` on SDK/network failure."""
    try:
        async with open_manga_client(slug_url) as lib:
            return await lib.get_relations()
    except (MangaLibError, httpx.TransportError):
        logger.warning("couldn't fetch related releases for manga %s", slug_url, exc_info=True)
        return []
