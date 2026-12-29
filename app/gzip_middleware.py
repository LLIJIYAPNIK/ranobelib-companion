"""GZip middleware that preserves Starlette's ``http.response.debug`` ASGI message.

Starlette's stock ``GZipResponder`` only forwards ``http.response.start``,
``http.response.body``, and ``http.response.pathsend`` — dropping ``http.response.debug``
breaks ``TestClient``'s ``response.context`` inspection on rendered templates. Forwarding
other ASGI messages untouched gives full wire compression in production (at fast
``compresslevel=5``) while keeping template tests 100% compatible.
"""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipResponder
from starlette.types import ASGIApp, Message, Receive, Scope, Send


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
