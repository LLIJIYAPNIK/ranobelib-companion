"""Maps ranobelib.RanobeLibError subclasses to HTTP responses.

See CLAUDE.md, "Обработка ошибок", for the table this implements. The exception's own
message (which may embed technical/internal detail) never reaches the response body —
only the fixed, user-facing text per exception type; callers are expected to log the
original exception separately.

MultipleTranslationsError / MultipleTitleTranslationsError use 409 Conflict (not 300
Multiple Choices, which the CLAUDE.md table also allowed): 409 is the conventional choice
for "can't complete the request without more input from the client" in a JSON API, and
doesn't carry 300's baggage of clients expecting a Location-style redirect.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx
from aniliberty import (
    AccessBlockedError as AniLibertyAccessBlockedError,
)
from aniliberty import (
    AniLibertyError,
)
from aniliberty import (
    AuthRequiredError as AniLibertyAuthRequiredError,
)
from aniliberty import (
    NotFoundError as AniLibertyNotFoundError,
)
from aniliberty import (
    RateLimitError as AniLibertyRateLimitError,
)
from aniliberty import (
    ResponseParseError as AniLibertyResponseParseError,
)
from aniliberty import (
    ServerError as AniLibertyServerError,
)
from aniliberty import (
    TransportError as AniLibertyTransportError,
)
from aniliberty import (
    ValidationError as AniLibertyValidationError,
)
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from mangalib import PageDownloadError
from ranobelib import (
    AccessBlockedError,
    AuthRequiredError,
    ChapterNotFoundError,
    MultipleTitleTranslationsError,
    MultipleTranslationsError,
    RanobeLibError,
    RateLimitError,
    TitleNotFoundError,
    VolumeNotFoundError,
)

from app.templating import templates

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ErrorResponse:
    status_code: int
    content: dict[str, Any]


def build_error_response(exc: RanobeLibError) -> ErrorResponse:
    """Turn an SDK exception into the (status_code, body) this app shows the user."""
    if isinstance(exc, TitleNotFoundError):
        return ErrorResponse(404, {"detail": "Тайтл не найден, проверьте ссылку"})

    if isinstance(exc, ChapterNotFoundError):
        return ErrorResponse(404, {"detail": "Глава не найдена"})

    if isinstance(exc, VolumeNotFoundError):
        return ErrorResponse(404, {"detail": "Том не найден"})

    if isinstance(exc, MultipleTranslationsError):
        return ErrorResponse(
            409,
            {
                "detail": "У главы несколько переводов, выберите один",
                "volume": exc.volume,
                "number": exc.number,
                "branches": jsonable_encoder(exc.branches),
            },
        )

    if isinstance(exc, MultipleTitleTranslationsError):
        return ErrorResponse(
            409,
            {
                "detail": "У части глав несколько переводов, выберите перевод для каждой",
                "chapters": jsonable_encoder(
                    [
                        {
                            "volume": chapter.volume,
                            "number": chapter.number,
                            "branches": chapter.branches,
                        }
                        for chapter in exc.chapters
                    ]
                ),
            },
        )

    if isinstance(exc, AuthRequiredError):
        return ErrorResponse(403, {"detail": "Требуется авторизация — недоступно"})

    if isinstance(exc, AccessBlockedError):
        # The site's DDoS-Guard edge turned the request away before the API saw it - a
        # temporary outage on their side, not a permissions problem, so 503 rather than
        # AuthRequiredError's 403, and nothing in the text that hints at logging in.
        return ErrorResponse(
            503,
            {"detail": "Источник тайтлов временно блокирует наши запросы, попробуйте позже"},
        )

    if isinstance(exc, RateLimitError):
        return ErrorResponse(
            429, {"detail": "ranobelib сейчас ограничивает запросы, попробуйте позже"}
        )

    if isinstance(exc, PageDownloadError):
        return ErrorResponse(
            502, {"detail": "Не удалось загрузить страницу манги, попробуйте позже"}
        )

    # Any other RanobeLibError / MangaLibError (LibSocialError) subclass not covered above.
    return ErrorResponse(500, {"detail": "Внутренняя ошибка, попробуйте позже"})


def build_aniliberty_error_response(exc: AniLibertyError) -> ErrorResponse:
    """Turn a ``py-aniliberty`` SDK exception into a safe user-facing HTTP response."""
    if isinstance(exc, AniLibertyNotFoundError):
        return ErrorResponse(404, {"detail": "Аниме или серия не найдены"})

    if isinstance(exc, AniLibertyValidationError):
        return ErrorResponse(400, {"detail": "Некорректные параметры запроса"})

    if isinstance(exc, AniLibertyAuthRequiredError):
        return ErrorResponse(403, {"detail": "Контент недоступен"})

    if isinstance(exc, AniLibertyRateLimitError):
        return ErrorResponse(
            429, {"detail": "AniLiberty сейчас ограничивает запросы, попробуйте позже"}
        )

    if isinstance(exc, AniLibertyAccessBlockedError):
        return ErrorResponse(
            503,
            {"detail": "Источник аниме временно блокирует наши запросы, попробуйте позже"},
        )

    if isinstance(exc, (AniLibertyServerError, AniLibertyTransportError)):
        return ErrorResponse(
            502,
            {"detail": "Источник аниме временно недоступен, попробуйте позже"},
        )

    if isinstance(exc, AniLibertyResponseParseError):
        return ErrorResponse(500, {"detail": "Внутренняя ошибка, попробуйте позже"})

    return ErrorResponse(500, {"detail": "Внутренняя ошибка, попробуйте позже"})


def build_httpx_error_response(exc: httpx.HTTPError) -> ErrorResponse:
    """Turn a raw ``httpx`` timeout or transport error into a clean 504/502 response."""
    if isinstance(exc, httpx.TimeoutException):
        return ErrorResponse(
            504,
            {"detail": "Источник временно не отвечает, попробуйте обновить страницу"},
        )
    return ErrorResponse(
        502,
        {"detail": "Не удалось связаться с источником, попробуйте позже"},
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach the SDK error -> HTTP mappings to `app`. Route handlers must not catch
    SDK errors themselves — this is the single place that does."""
    app.add_exception_handler(RanobeLibError, _handle_ranobelib_error)
    app.add_exception_handler(AniLibertyError, _handle_aniliberty_error)
    app.add_exception_handler(httpx.HTTPError, _handle_httpx_error)


async def _handle_httpx_error(request: Request, exc: httpx.HTTPError) -> Response:
    logger.warning("%s on %s %s", type(exc).__name__, request.method, request.url.path)
    error = build_httpx_error_response(exc)
    if _wants_html(request):
        return templates.TemplateResponse(
            request,
            "error.html",
            {"status_code": error.status_code, "detail": error.content["detail"]},
            status_code=error.status_code,
        )
    return JSONResponse(status_code=error.status_code, content=error.content)


async def _handle_aniliberty_error(request: Request, exc: AniLibertyError) -> Response:
    logger.warning(
        "%s on %s %s", type(exc).__name__, request.method, request.url.path, exc_info=exc
    )
    error = build_aniliberty_error_response(exc)
    if _wants_html(request):
        return templates.TemplateResponse(
            request,
            "error.html",
            {"status_code": error.status_code, "detail": error.content["detail"]},
            status_code=error.status_code,
        )
    return JSONResponse(status_code=error.status_code, content=error.content)


async def _handle_ranobelib_error(request: Request, exc: RanobeLibError) -> Response:
    if isinstance(exc, (MultipleTranslationsError, MultipleTitleTranslationsError)):
        # Expected user-facing choice (409 -> "Выберите перевод"), not an application failure.
        logger.info("%s on %s %s", type(exc).__name__, request.method, request.url.path)
    else:
        logger.warning(
            "%s on %s %s", type(exc).__name__, request.method, request.url.path, exc_info=exc
        )
    error = build_error_response(exc)
    if _wants_html(request):
        if isinstance(exc, MultipleTranslationsError):
            is_manga = request.url.path.startswith("/manga/")
            title_href = f"/manga/{exc.slug_url}" if is_manga else f"/titles/{exc.slug_url}"
            return templates.TemplateResponse(
                request,
                "choose_translation.html",
                {
                    "slug_url": exc.slug_url,
                    "volume": exc.volume,
                    "number": exc.number,
                    "branches": exc.branches,
                    # branch_id isn't in the request that failed - the same route with it
                    # added as a query param is exactly what should be retried.
                    "target_path": request.url.path,
                    "title_href": title_href,
                    "active_nav": "manga" if is_manga else None,
                },
                status_code=error.status_code,
            )
        return templates.TemplateResponse(
            request,
            "error.html",
            {"status_code": error.status_code, "detail": error.content["detail"]},
            status_code=error.status_code,
        )
    return JSONResponse(status_code=error.status_code, content=error.content)


def _wants_html(request: Request) -> bool:
    """True for a browser page navigation, so it gets an error.html page instead of raw
    JSON - this app is server-rendered, not a JSON API consumed by a separate client.

    Except the offline-reading API (PR 329, app/api/offline.py): only the download
    manager's script calls it, and it needs the 409's list of translations as data to
    ask the visitor - never the «Выберите перевод» page, whatever Accept says."""
    if request.url.path.startswith("/offline/"):
        return False
    return "text/html" in request.headers.get("accept", "")
