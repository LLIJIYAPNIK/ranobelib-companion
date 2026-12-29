"""The only place in this application allowed to construct ``AniLiberty(...)``."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from aniliberty import AniLiberty

from app.config import get_settings
from app.request_metrics import add_sdk_timing

DEFAULT_ANILIBERTY_SITE_ORIGIN = "https://aniliberty.top"


def get_anime_client() -> AniLiberty:
    """Build an ``AniLiberty`` client using application configuration.

    Leaves ``base_url`` to the SDK's own default unless ``ANILIBERTY_BASE_URL`` is
    explicitly configured (e.g. to switch to a mirror).
    """
    settings = get_settings()
    if settings.aniliberty_base_url:
        return AniLiberty(base_url=settings.aniliberty_base_url)
    return AniLiberty()


@asynccontextmanager
async def open_anime_client() -> AsyncIterator[AniLiberty]:
    """Open an ``AniLiberty`` client as an async context manager."""
    started = time.perf_counter()
    try:
        async with get_anime_client() as client:
            yield client
    finally:
        add_sdk_timing((time.perf_counter() - started) * 1000)


def anime_site_origin() -> str:
    """Return the ``scheme://host[:port]`` origin for configured AniLiberty assets."""
    base_url = get_settings().aniliberty_base_url
    if not base_url:
        return DEFAULT_ANILIBERTY_SITE_ORIGIN
    parsed = urlsplit(base_url)
    if not parsed.scheme or not parsed.netloc:
        return DEFAULT_ANILIBERTY_SITE_ORIGIN
    return f"{parsed.scheme}://{parsed.netloc}"
