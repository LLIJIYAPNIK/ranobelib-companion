"""The only place in this application allowed to construct ``mangalib.MangaLib`` or
``mangalib.Catalog`` (wave 43, PR 381).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from libsocial import Priority
from mangalib import Catalog, MangaLib, TitleNotFoundError

from app.config import get_settings
from app.services import sdk_outcomes
from app.services.proxy_pool import proxy_pool_client_kwargs


def get_manga_client(url: str, *, priority: Priority | None = None) -> MangaLib:
    """Build a ``MangaLib`` client for a mangalib.me title URL or ``{id}--{slug}``.

    Raises the SDK's own ``ValueError`` if ``url`` cannot be parsed into a ``{id}--{slug}``
    identifier. Route handlers taking a path segment should use ``open_manga_client()``
    so malformed URLs surface as ``TitleNotFoundError`` (404) via the central exception
    handler rather than leaking an unhandled 500.
    """
    settings = get_settings()
    return MangaLib(
        url,
        cache_dir=settings.manga_cache_dir,
        cache_ttl=settings.manga_cache_ttl,
        **proxy_pool_client_kwargs(priority=priority),  # type: ignore[arg-type]
    )


@asynccontextmanager
async def open_manga_client(
    slug_url: str, *, priority: Priority | None = None
) -> AsyncIterator[MangaLib]:
    """``get_manga_client(slug_url)`` as an async context manager for route handlers."""
    try:
        client = (
            get_manga_client(slug_url)
            if priority is None
            else get_manga_client(slug_url, priority=priority)
        )
    except ValueError as exc:
        raise TitleNotFoundError(slug_url) from exc
    async with sdk_outcomes.watch(), client as lib:
        yield lib


@asynccontextmanager
async def open_manga_catalog(*, priority: Priority | None = None) -> AsyncIterator[Catalog]:
    """Open a ``mangalib.Catalog`` sharing the same on-disk cache as ``MangaLib``."""
    settings = get_settings()
    async with (
        sdk_outcomes.watch(),
        Catalog(
            cache_dir=settings.manga_cache_dir,
            cache_ttl=settings.manga_cache_ttl,
            **proxy_pool_client_kwargs(priority=priority),  # type: ignore[arg-type]
        ) as catalog,
    ):
        yield catalog
