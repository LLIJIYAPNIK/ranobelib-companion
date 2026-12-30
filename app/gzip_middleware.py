"""GZip middleware that preserves Starlette's ``http.response.debug`` ASGI message and
only compresses compressible text/JSON/SVG/playlist media types.

Starlette's stock ``GZipResponder``:
1. Only forwards ``http.response.start``, ``http.response.body``, and
   ``http.response.pathsend`` — dropping ``http.response.debug`` breaks ``TestClient``'s
   ``response.context`` inspection on rendered templates.
2. Compresses *every* response >= ``minimum_size`` regardless of ``Content-Type`` (only
   skipping ``text/event-stream``). That wastes CPU on already-compressed raster images
   (``/images/view`` WebP/JPEG/PNG), HLS ``.ts`` video segments (``/anime/hls/proxy``),
   and whole-title CBZ/EPUB/PDF downloads — and poisons nginx's ``wn_images`` disk cache
   with ``Content-Encoding: gzip`` on WebP/JPEG images.

Allowlisting compressible media types and bypassing partial/range (206) responses keeps
full wire compression on HTML, CSS, JS, JSON, SVG, and HLS ``.m3u8`` manifests while
passing binary media and archives straight through with zero compression overhead.
"""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipResponder
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_COMPRESSIBLE_MEDIA_TYPES = frozenset(
    {
        "text/html",
        "text/plain",
        "text/css",
        "text/javascript",
        "text/xml",
        "text/csv",
        "application/javascript",
        "application/json",
        "application/xml",
        "application/xhtml+xml",
        "application/manifest+json",
        "application/vnd.apple.mpegurl",
        "application/x-mpegurl",
        "image/svg+xml",
    }
)
_UNCOMPRESSIBLE_STATUSES = frozenset({204, 206, 304})


def _is_compressible_response(message: Message) -> bool:
    status = int(message.get("status", 200))
    if status < 200 or status in _UNCOMPRESSIBLE_STATUSES:
        return False
    headers = Headers(raw=message.get("headers", []))
    if "content-range" in headers:
        return False
    content_type = headers.get("content-type", "")
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type in _COMPRESSIBLE_MEDIA_TYPES


class _TemplateSafeGZipResponder(GZipResponder):
    async def send_with_compression(self, message: Message) -> None:
        if message["type"] not in (
            "http.response.start",
            "http.response.body",
            "http.response.pathsend",
        ):
            await self.send(message)
            return
        await super().send_with_compression(message)
        if message["type"] == "http.response.start" and not self.content_type_is_excluded:
            if not _is_compressible_response(message):
                self.content_type_is_excluded = True


class TemplateSafeGZipMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        minimum_size: int = 1000,
        compresslevel: int = 5,
    ) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        if "gzip" not in headers.get("Accept-Encoding", ""):
            await self.app(scope, receive, send)
            return
        responder = _TemplateSafeGZipResponder(
            self.app,
            minimum_size=self.minimum_size,
            compresslevel=self.compresslevel,
        )
        await responder(scope, receive, send)
