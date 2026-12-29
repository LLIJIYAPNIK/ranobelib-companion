"""Proxying image downloads and inline views from trusted media CDNs (PR 143 / PR 329).

- ``/images/download`` fetches bytes server-side and returns ``Content-Disposition:
  attachment`` so ``<a download>`` works cross-origin regardless of CDN CORS headers.
- ``/images/view`` serves raster images inline with same-origin caching — used both for
  offline saved chapters and for anime posters/previews whose upstream origin
  (aniliberty.top / anilibria.top) may be blocked or throttled directly in a visitor's
  browser while remaining reachable from the server.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urljoin, urlsplit
from weakref import WeakKeyDictionary

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from app.services.anime_client import anime_site_origin

router = APIRouter()

# Hosts that serve ranobelib/mangalib covers and chapter images and require the
# ranobelib.me Referer header to pass anti-hotlink checks.
_RANOBELIB_HOSTS = ("ranobelib.me", "cdnlibs.org", "imglib.info", "mangalib.me")
# Hosts that serve AniLiberty anime posters, backgrounds, and episode previews.
_ANIME_HOSTS = ("aniliberty.top", "anilibria.top")
_ALLOWED_HOSTS = (*_RANOBELIB_HOSTS, *_ANIME_HOSTS)

_REFERER = "https://ranobelib.me/"

# Raster formats only: an SVG served from our own origin is a document that can carry
# script, and nothing in chapter content or posters needs one.
_VIEWABLE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"})
_VIEW_CACHE_CONTROL = "public, max-age=604800"

# Bounded in-memory LRU + TTL cache for /images/view so repeat hits to the same anime
# posters or offline images are served in <1 ms without re-hitting upstream CDNs.
_VIEW_CACHE_TTL_S = 6 * 60 * 60
_VIEW_CACHE_MAX_ITEMS = 600
_VIEW_CACHE_MAX_BYTES = 64 * 1024 * 1024
_VIEW_CACHE_MAX_ITEM_BYTES = 4 * 1024 * 1024
_MAX_REDIRECTS = 2


@dataclass(frozen=True)
class _CachedImage:
    content: bytes
    media_type: str
    etag: str
    expires_at: float


_view_cache: OrderedDict[str, _CachedImage] = OrderedDict()
_view_cache_bytes = 0
_view_cache_hits = 0
_view_cache_misses = 0
_in_flight_views: WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[str, asyncio.Task[tuple[bytes, str, str]]]
] = WeakKeyDictionary()


def build_image_proxy_http_client() -> httpx.AsyncClient:
    """Pooled HTTP client stored on ``app.state`` to reuse TLS sessions to image CDNs."""
    return httpx.AsyncClient(
        limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
        timeout=httpx.Timeout(connect=10.0, read=15.0, write=10.0, pool=10.0),
    )


def clear_view_cache() -> None:
    """Reset the in-memory /images/view cache (used between tests)."""
    global _view_cache_bytes, _view_cache_hits, _view_cache_misses
    _view_cache.clear()
    _view_cache_bytes = 0
    _view_cache_hits = 0
    _view_cache_misses = 0


def view_cache_stats() -> dict[str, int]:
    """Snapshot of in-memory /images/view cache utilization and hit/miss counters."""
    return {
        "items": len(_view_cache),
        "max_items": _VIEW_CACHE_MAX_ITEMS,
        "bytes": _view_cache_bytes,
        "max_bytes": _VIEW_CACHE_MAX_BYTES,
        "hits": _view_cache_hits,
        "misses": _view_cache_misses,
    }


def _loop_in_flight() -> dict[str, asyncio.Task[tuple[bytes, str, str]]]:
    loop = asyncio.get_running_loop()
    bucket = _in_flight_views.get(loop)
    if bucket is None:
        bucket = {}
        _in_flight_views[loop] = bucket
    return bucket


def _cache_get(url: str) -> _CachedImage | None:
    global _view_cache_bytes, _view_cache_hits, _view_cache_misses
    entry = _view_cache.get(url)
    if entry is None:
        _view_cache_misses += 1
        return None
    if time.monotonic() >= entry.expires_at:
        _view_cache.pop(url, None)
        _view_cache_bytes = max(0, _view_cache_bytes - len(entry.content))
        _view_cache_misses += 1
        return None
    _view_cache.move_to_end(url)
    _view_cache_hits += 1
    return entry


def _cache_put(url: str, content: bytes, media_type: str, etag: str) -> None:
    global _view_cache_bytes
    size = len(content)
    if size > _VIEW_CACHE_MAX_ITEM_BYTES:
        return
    prev = _view_cache.pop(url, None)
    if prev is not None:
        _view_cache_bytes = max(0, _view_cache_bytes - len(prev.content))
    entry = _CachedImage(
        content=content,
        media_type=media_type,
        etag=etag,
        expires_at=time.monotonic() + _VIEW_CACHE_TTL_S,
    )
    _view_cache[url] = entry
    _view_cache_bytes += size
    while len(_view_cache) > _VIEW_CACHE_MAX_ITEMS or _view_cache_bytes > _VIEW_CACHE_MAX_BYTES:
        _, oldest = _view_cache.popitem(last=False)
        _view_cache_bytes = max(0, _view_cache_bytes - len(oldest.content))


def _make_etag(content: bytes) -> str:
    return f'W/"{hashlib.sha256(content).hexdigest()[:16]}"'


def _allowed_hosts() -> tuple[str, ...]:
    origin_host = (urlsplit(anime_site_origin()).hostname or "").lower()
    if origin_host and origin_host not in _ALLOWED_HOSTS:
        return (*_ALLOWED_HOSTS, origin_host)
    return _ALLOWED_HOSTS


def _host_matches(host: str, allowed: tuple[str, ...]) -> bool:
    return any(host == base or host.endswith(f".{base}") for base in allowed)


def _headers_for_url(url: str) -> dict[str, str]:
    host = (urlsplit(url).hostname or "").lower()
    if _host_matches(host, _RANOBELIB_HOSTS):
        return {"Referer": _REFERER}
    return {}


@router.get("/images/download")
async def download_image(request: Request, url: Annotated[str, Query()]) -> Response:
    """Fetches `url` itself and re-serves it as a same-origin attachment - not an open
    proxy: `_is_allowed_image_url` rejects anything outside trusted media domains."""
    response = await _fetch(request, url, failure="Не удалось скачать изображение")
    filename = urlsplit(url).path.rsplit("/", 1)[-1] or "image"
    return Response(
        content=response.content,
        media_type=response.headers.get("content-type", "application/octet-stream"),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/images/view")
async def view_image(request: Request, url: Annotated[str, Query()]) -> Response:
    """Inline same-origin image proxy with bounded server-side caching and ETag support.

    Serves both offline chapter images (PR 329) and AniLiberty anime posters/previews so
    visitors load them from our own origin without ISP blocking or repeated TLS handshakes.
    Only raster image content types are passed through.
    """
    if not _is_allowed_image_url(url):
        raise HTTPException(status_code=400, detail="Недопустимый адрес изображения")

    cached = _cache_get(url)
    if cached is not None:
        if request.headers.get("if-none-match") == cached.etag:
            return Response(
                status_code=304,
                headers={"Cache-Control": _VIEW_CACHE_CONTROL, "ETag": cached.etag},
            )
        return Response(
            content=cached.content,
            media_type=cached.media_type,
            headers={"Cache-Control": _VIEW_CACHE_CONTROL, "ETag": cached.etag},
        )

    in_flight = _loop_in_flight()
    task = in_flight.get(url)
    if task is None:

        async def _load() -> tuple[bytes, str, str]:
            response = await _fetch(request, url, failure="Не удалось загрузить изображение")
            media_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if media_type not in _VIEWABLE_TYPES:
                raise HTTPException(status_code=502, detail="Не удалось загрузить изображение")
            etag = _make_etag(response.content)
            _cache_put(url, response.content, media_type, etag)
            return response.content, media_type, etag

        task = asyncio.create_task(_load())
        in_flight[url] = task

    try:
        content, media_type, etag = await asyncio.shield(task)
    finally:
        if in_flight.get(url) is task and task.done():
            in_flight.pop(url, None)

    if request.headers.get("if-none-match") == etag:
        return Response(
            status_code=304,
            headers={"Cache-Control": _VIEW_CACHE_CONTROL, "ETag": etag},
        )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Cache-Control": _VIEW_CACHE_CONTROL, "ETag": etag},
    )


async def _get_following_safe_redirects(client: httpx.AsyncClient, url: str) -> httpx.Response:
    current = url
    for _ in range(_MAX_REDIRECTS + 1):
        if not _is_allowed_image_url(current):
            raise HTTPException(status_code=502, detail="Недопустимый адрес изображения")
        response = await client.get(current, timeout=15, headers=_headers_for_url(current))
        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("location")
            if not location:
                response.raise_for_status()
            current = urljoin(current, location)
            continue
        response.raise_for_status()
        return response
    raise HTTPException(status_code=502, detail="Слишком много перенаправлений изображения")


async def _fetch(request: Request, url: str, *, failure: str) -> httpx.Response:
    if not _is_allowed_image_url(url):
        raise HTTPException(status_code=400, detail="Недопустимый адрес изображения")

    pooled: httpx.AsyncClient | None = getattr(request.app.state, "image_http_client", None)
    use_pooled = pooled is not None and not pooled.is_closed and httpx.AsyncClient is type(pooled)
    try:
        if use_pooled:
            assert pooled is not None
            return await _get_following_safe_redirects(pooled, url)
        async with httpx.AsyncClient() as client:
            return await _get_following_safe_redirects(client, url)
    except HTTPException:
        raise
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=failure) from exc


def _is_allowed_image_url(url: str) -> bool:
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return _host_matches(host, _allowed_hosts())
