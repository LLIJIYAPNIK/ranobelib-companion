"""The only place in this application allowed to construct ``AniLiberty(...)``."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
from aniliberty import AniLiberty

from app.config import get_settings
from app.request_metrics import add_sdk_timing

DEFAULT_ANILIBERTY_SITE_ORIGIN = "https://aniliberty.top"

_http_client: httpx.AsyncClient | None = None


def build_anime_http_client() -> httpx.AsyncClient:
    """Build a shared keep-alive ``httpx.AsyncClient`` for ``AniLiberty`` requests."""
    return httpx.AsyncClient(
        timeout=httpx.Timeout(30.0, connect=10.0),
        limits=httpx.Limits(max_connections=40, max_keepalive_connections=20),
    )


async def open_anime_http_client() -> httpx.AsyncClient:
    """Open and register the process-wide keep-alive client (called from FastAPI lifespan)."""
    global _http_client
    if _http_client is not None:
        await close_anime_http_client()
    client = build_anime_http_client()
    _http_client = client
    return client


async def close_anime_http_client() -> None:
    """Close and unregister the process-wide keep-alive client."""
    global _http_client
    client = _http_client
    _http_client = None
    if client is not None:
        await client.aclose()


def get_anime_http_client() -> httpx.AsyncClient | None:
    """Return the active lifespan-managed ``httpx.AsyncClient``, or ``None`` if uninitialized."""
    return _http_client


def set_anime_http_client_for_tests(
    client: httpx.AsyncClient | None,
) -> httpx.AsyncClient | None:
    """Override the process-wide AniLiberty HTTP client in tests; returns previous client."""
    global _http_client
    previous = _http_client
    _http_client = client
    return previous


def get_anime_client() -> AniLiberty:
    """Build an ``AniLiberty`` client using application configuration.

    Leaves ``base_url`` to the SDK's own default unless ``ANILIBERTY_BASE_URL`` is
    explicitly configured (e.g. to switch to a mirror), wires ``py-aniliberty`` 1.1.0+'s
    on-disk response cache via ``cache_dir`` / ``cache_ttl`` (``0`` disables), and borrows
    the process-wide keep-alive ``httpx.AsyncClient`` when opened in ``lifespan()``.
    """
    settings = get_settings()
    kwargs: dict[str, object] = {
        "cache_dir": settings.aniliberty_cache_dir,
        "cache_ttl": settings.aniliberty_cache_ttl,
    }
    if settings.aniliberty_base_url:
        kwargs["base_url"] = settings.aniliberty_base_url
    if _http_client is not None:
        kwargs["http_client"] = _http_client
    return AniLiberty(**kwargs)  # type: ignore[arg-type]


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
