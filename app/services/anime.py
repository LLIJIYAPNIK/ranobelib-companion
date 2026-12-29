"""Service layer over ``py-aniliberty`` (wave 42, PR 371).

Every anime route calls into this module (and ``app/services/anime_client.py``) rather than
touching ``AniLiberty`` directly, matching the boundary ``app/services/client.py`` and
``app/services/catalog.py`` maintain for ``ranobelib-python-sdk``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import quote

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


# TODO(py-aniliberty#42): remove this lightweight in-memory TTL cache once py-aniliberty
# adds built-in response caching (cache_dir / cache_ttl) like ranobelib-python-sdk:
# https://github.com/LLIJIYAPNIK/py-aniliberty/issues/42
# The SDK's own CatalogReferencesResource docstring notes these 8 small reference lists
# change rarely and shouldn't be refetched on every page render.
_references_cache: tuple[float, CatalogReferences] | None = None
_references_lock = asyncio.Lock()


def clear_references_cache() -> None:
    """Clear the cached catalog references (primarily for tests)."""
    global _references_cache
    _references_cache = None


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
    async with open_anime_client() as client:
        return await client.catalog.releases(
            genres=genres or None,
            types=types or None,
            seasons=seasons or None,
            year_from=year_from,
            year_to=year_to,
            search=(search or "").strip() or None,
            sorting=sorting or None,  # type: ignore[arg-type]
            age_ratings=age_ratings or None,  # type: ignore[arg-type]
            publish_statuses=publish_statuses or None,  # type: ignore[arg-type]
            production_statuses=production_statuses or None,  # type: ignore[arg-type]
            page=page,
            limit=limit,
        )


async def search_anime_releases(query: str) -> list[Release]:
    """Quick fuzzy search by anime title/alias."""
    cleaned = query.strip()
    if not cleaned:
        return []
    async with open_anime_client() as client:
        return await client.app.search_releases(cleaned)


async def get_latest_releases(*, limit: int = 12) -> list[Release]:
    """Return releases that recently received new episodes."""
    async with open_anime_client() as client:
        return await client.releases.latest(limit=limit)


async def pick_random_release() -> Release | None:
    """Return one random anime release, or ``None`` if the API returned an empty list."""
    async with open_anime_client() as client:
        releases = await client.releases.random(limit=1)
    return releases[0] if releases else None


async def get_release(alias_or_id: int | str) -> Release:
    """Fetch full release details (including episodes and HLS links) by alias or ID."""
    async with open_anime_client() as client:
        return await client.releases.get(alias_or_id)


async def get_episode(episode_id: str) -> Episode:
    """Fetch a single episode by its UUID."""
    async with open_anime_client() as client:
        return await client.episodes.get(episode_id)


async def get_release_franchises(release: int | Release) -> list[Franchise]:
    """Fetch franchises (seasons / movies / spin-offs) for a release.

    Franchises are an auxiliary block on the release page, never a reason to fail the page:
    any SDK error is logged and degrades cleanly to an empty list.
    """
    try:
        async with open_anime_client() as client:
            return await client.franchises.for_release(release)
    except AniLibertyError:
        release_key = release.alias if isinstance(release, Release) else str(release)
        logger.warning("couldn't fetch franchises for anime release %s", release_key, exc_info=True)
        return []


async def get_schedule_now() -> ScheduleNow:
    """Fetch the airing schedule for yesterday, today, and tomorrow."""
    async with open_anime_client() as client:
        return await client.schedule.now()


async def get_schedule_week() -> list[ScheduledRelease]:
    """Fetch the airing schedule for the entire current week."""
    async with open_anime_client() as client:
        return await client.schedule.week()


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
