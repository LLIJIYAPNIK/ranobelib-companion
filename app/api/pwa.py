"""GET /manifest.webmanifest (PR 327) - the Web App Manifest that makes the site
installable - and the service worker with its offline page (PR 328).

Served by a route rather than from /static: it needs the right media type
(``application/manifest+json``, which Python's mimetypes doesn't know everywhere), and its
icon URLs carry the same content hashes as every other static asset (PR 317), so an
updated icon reaches already-installed copies. Colors are the Webnovells canvas token
(--wn-canvas), so the splash screen and the browser bars match the site's own background.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from app.config import get_settings
from app.static_assets import NO_CACHE, STATIC_DIR, asset_hash
from app.templating import templates

router = APIRouter()

THEME_COLOR = "#0c0c12"  # --wn-canvas in app.css

SERVICE_WORKER_SOURCE = Path(__file__).parents[1] / "pwa" / "service-worker.js"
OFFLINE_URL = "/offline"
OFFLINE_TEMPLATE = Path(__file__).parents[1] / "templates" / "offline.html"

_sw_cache_key: tuple[object, ...] | None = None
_sw_cache_value: tuple[str, str] | None = None


def clear_service_worker_cache() -> None:
    global _sw_cache_key, _sw_cache_value
    _sw_cache_key = None
    _sw_cache_value = None


def _static(path: str) -> str:
    version = asset_hash(path)
    return f"/static/{path}?v={version}" if version else f"/static/{path}"


def manifest() -> dict[str, object]:
    icons = [
        {"src": _static(f"icons/icon-{size}.png"), "sizes": f"{size}x{size}", "type": "image/png"}
        for size in (192, 512)
    ] + [
        {
            "src": _static(f"icons/icon-maskable-{size}.png"),
            "sizes": f"{size}x{size}",
            "type": "image/png",
            "purpose": "maskable",
        }
        for size in (192, 512)
    ]
    shortcut_icon = [
        {"src": _static("icons/icon-192.png"), "sizes": "192x192", "type": "image/png"}
    ]
    return {
        "id": "/",
        "name": "Webnovells",
        "short_name": "Webnovells",
        "description": "Чтение и скачивание ранобэ",
        "lang": "ru",
        "dir": "ltr",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "theme_color": THEME_COLOR,
        "background_color": THEME_COLOR,
        "icons": icons,
        # PR 336: the manifest is the same for everyone, so «Продолжить чтение» is a
        # route that decides per visitor where it leads (app/api/home.py).
        "shortcuts": [
            {"name": "Продолжить чтение", "url": "/continue", "icons": shortcut_icon},
            {"name": "Каталог", "url": "/catalog", "icons": shortcut_icon},
            {"name": "Загрузки", "url": "/downloads", "icons": shortcut_icon},
        ],
    }


@router.get("/manifest.webmanifest", include_in_schema=False)
async def web_app_manifest() -> Response:
    return Response(
        json.dumps(manifest(), ensure_ascii=False),
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


def service_worker_config() -> dict[str, object]:
    """What the route prepends to app/pwa/service-worker.js as ``self.SW_CONFIG``. The
    version hashes everything the worker's behaviour depends on, its own source included,
    so a change to any of it is a new worker the browser installs."""
    precache = precache_urls()
    digest = hashlib.sha256(SERVICE_WORKER_SOURCE.read_bytes())
    digest.update(OFFLINE_TEMPLATE.read_bytes())
    digest.update("\n".join(precache).encode())
    return {
        "version": digest.hexdigest()[:10],
        "precache": precache,
        "offline": OFFLINE_URL,
        # PR 332: importScripts()'d by the worker - a ?v= URL, so a changed queue is a
        # changed precache list and so a new worker version.
        "syncQueue": _static("js/sync-queue.js"),
    }


def precache_urls() -> list[str]:
    """The offline page, and every stylesheet and script under app/static at the same
    ``?v=`` URL static_url() gives the pages (PR 317) - so the precached copy is exactly
    what a page asks for, and a changed file is a new URL (and a new worker version)."""
    paths = sorted(
        file.relative_to(STATIC_DIR).as_posix()
        for pattern in ("css/*.css", "js/*.js")
        for file in STATIC_DIR.glob(pattern)
    )
    return [OFFLINE_URL, *(_static(path) for path in paths)]


def _rendered_service_worker() -> tuple[str, str]:
    """Build and cache ``(version, body)`` for ``/service-worker.js``.

    In production the rendered script is cached for the lifetime of the worker process
    (zero disk reads/globbing on subsequent browser update checks). In development/tests
    it is keyed on file mtimes and the current ``precache_urls()`` list so edits and
    monkeypatches take effect immediately without rebuilding unchanged responses.
    """
    global _sw_cache_key, _sw_cache_value
    if get_settings().is_production and _sw_cache_value is not None:
        return _sw_cache_value

    precache = precache_urls()
    cache_key: tuple[object, ...] = (
        str(SERVICE_WORKER_SOURCE),
        os.stat(SERVICE_WORKER_SOURCE).st_mtime_ns,
        str(OFFLINE_TEMPLATE),
        os.stat(OFFLINE_TEMPLATE).st_mtime_ns,
        tuple(precache),
    )
    if _sw_cache_key == cache_key and _sw_cache_value is not None:
        return _sw_cache_value

    sw_bytes = SERVICE_WORKER_SOURCE.read_bytes()
    digest = hashlib.sha256(sw_bytes)
    digest.update(OFFLINE_TEMPLATE.read_bytes())
    digest.update("\n".join(precache).encode())
    version = digest.hexdigest()[:10]
    config = json.dumps(
        {
            "version": version,
            "precache": precache,
            "offline": OFFLINE_URL,
            "syncQueue": _static("js/sync-queue.js"),
        },
        ensure_ascii=False,
    )
    body = f"self.SW_CONFIG = {config};\n" + sw_bytes.decode("utf-8")
    _sw_cache_key = cache_key
    _sw_cache_value = (version, body)
    return _sw_cache_value


@router.get("/service-worker.js", include_in_schema=False)
async def service_worker(request: Request) -> Response:
    """From the site root rather than /static, so its scope can be "/" (a worker only
    controls pages under its own path). ``no-cache``: the browser checks it for updates
    on every navigation anyway, but an HTTP-cached copy must never delay a new version."""
    version, body = _rendered_service_worker()
    etag = f'"{version}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"Cache-Control": NO_CACHE, "ETag": etag})
    return Response(
        body,
        media_type="text/javascript",
        headers={"Cache-Control": NO_CACHE, "ETag": etag},
    )


@router.get(OFFLINE_URL, include_in_schema=False, response_class=HTMLResponse)
async def offline_page(request: Request) -> HTMLResponse:
    """«Нет соединения» - precached by the service worker, which serves it for a page
    that couldn't load. The same for everyone (no user data), so caching it is safe."""
    return templates.TemplateResponse(request, "offline.html")


ROBOTS_TXT = """\
User-agent: GPTBot
Disallow: /

User-agent: ElevenlabsCrawler
Disallow: /

User-agent: Reflectionbot
Disallow: /

User-agent: SemrushBot
Disallow: /

User-agent: AhrefsBot
Disallow: /

User-agent: Bytespider
Disallow: /

User-agent: ClaudeBot
Disallow: /

User-agent: CCBot
Disallow: /

User-agent: Amazonbot
Disallow: /

User-agent: Meta-ExternalAgent
Disallow: /

User-agent: PerplexityBot
Disallow: /

User-agent: *
Disallow: /*/export
Disallow: /*/download/
Disallow: /manga/*/pages/
Disallow: /offline/
Disallow: /catalog?*
Disallow: /manga?*
Disallow: /anime?*
"""


@router.get("/robots.txt", include_in_schema=False)
async def robots_txt() -> Response:
    """Keep crawlers and AI scrapers off heavy export/download and image-proxy endpoints."""
    return Response(
        ROBOTS_TXT,
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "public, max-age=86400"},
    )
