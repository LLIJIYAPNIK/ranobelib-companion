"""Content-hashed URLs for app/static CSS/JS and their cache headers (PR 317).

Neither app.css nor the page scripts used to carry a version in their URL or an explicit
``Cache-Control``, so after a deploy a phone could keep rendering new markup against the
``app.css`` it had cached before - exactly "the styles didn't load". ``static_url()``
(a Jinja global, see app/templating.py) appends ``?v=<short content hash>``; a request
whose ``v`` matches the file's current hash is cached for a year as immutable, everything
else from /static (no ``v``, or a stale one from an old page) is ``no-cache`` - always
revalidated, via the ETag StaticFiles already sends. HTML gets ``no-cache`` too
(``install_cache_policy``), so a fresh page always points at fresh assets.

Hashes are computed lazily, once per file in production; in dev the cache is keyed on
mtime, so an edited file gets a new URL without a restart.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from fastapi import FastAPI
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import get_settings

STATIC_DIR = Path(__file__).parent / "static"
IMMUTABLE = "public, max-age=31536000, immutable"
NO_CACHE = "no-cache"
PRIVATE_NO_CACHE = "private, no-cache"

_HASH_LENGTH = 10
# path -> (mtime_ns, hash)
_hashes: dict[str, tuple[int, str]] = {}


def asset_hash(path: str) -> str | None:
    """Short content hash of app/static/<path>, or None if there is no such file."""
    cached = _hashes.get(path)
    if cached is not None and get_settings().is_production:
        return cached[1]
    file = STATIC_DIR / path
    try:
        mtime = os.stat(file).st_mtime_ns
    except OSError:
        return None
    if cached is not None and cached[0] == mtime:
        return cached[1]
    digest = hashlib.sha256(file.read_bytes()).hexdigest()[:_HASH_LENGTH]
    _hashes[path] = (mtime, digest)
    return digest


class VersionedStaticFiles(StaticFiles):
    """StaticFiles that sends ``immutable`` only for a ``?v=`` matching the file's hash."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            version = Request(scope).query_params.get("v")
            current = asset_hash(path) if version else None
            response.headers["Cache-Control"] = (
                IMMUTABLE if version and version == current else NO_CACHE
            )
        return response


class _CachePolicyMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path", "").startswith("/static/"):
            await self.app(scope, receive, send)
            return

        async def send_with_cache_policy(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if "cache-control" not in headers:
                    if scope.get("session"):
                        headers["Cache-Control"] = PRIVATE_NO_CACHE
                    elif headers.get("content-type", "").startswith("text/html"):
                        headers["Cache-Control"] = NO_CACHE
            await send(message)

        await self.app(scope, receive, send_with_cache_policy)


def install_cache_policy(app: FastAPI) -> None:
    """The default ``Cache-Control`` for responses that don't set their own (PR 317), and
    since PR 333 the privacy half of it:

    - HTML is ``no-cache`` - a fresh page always points at fresh assets;
    - anything answered to a browser with a session (a signed-in account, a pending email
      confirmation) is ``private, no-cache`` - a page or JSON with someone's data must never
      be stored by a shared cache. (``Vary: Cookie`` comes from Starlette's
      SessionMiddleware itself, on every response that read the session - which the
      app-wide get_current_user() dependency does.)

    A route's own ``Cache-Control`` wins: it's set where the response is deliberately the
    same for everyone (the offline copies and manifest rendered as nobody's, the worker,
    the image proxy). /static keeps its own rules above.
    The service worker never stores pages or JSON at all (app/pwa/service-worker.js)."""
    app.add_middleware(_CachePolicyMiddleware)
