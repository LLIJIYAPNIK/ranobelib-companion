from datetime import UTC, datetime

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
from fastapi import FastAPI
from fastapi.testclient import TestClient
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
from ranobelib.exceptions import AmbiguousChapter
from ranobelib.models import ChapterBranch, ChapterUser

from app.exceptions import register_exception_handlers


def _branch(branch_id: int) -> ChapterBranch:
    return ChapterBranch(
        id=branch_id,
        branch_id=branch_id,
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        teams=[],
        user=ChapterUser(id=branch_id, username=f"user{branch_id}"),
    )


def _client_raising(exc: Exception) -> TestClient:
    """A throwaway app whose one route raises `exc`, wired the same way app.main is."""
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/raise")
    async def raise_it() -> None:
        raise exc

    return TestClient(app, raise_server_exceptions=False)


def test_title_not_found() -> None:
    response = _client_raising(TitleNotFoundError("123--slug")).get("/raise")

    assert response.status_code == 404
    assert response.json() == {"detail": "Тайтл не найден, проверьте ссылку"}


def test_chapter_not_found() -> None:
    exc = ChapterNotFoundError("123--slug", volume="1", number="5")
    response = _client_raising(exc).get("/raise")

    assert response.status_code == 404
    assert response.json() == {"detail": "Глава не найдена"}


def test_volume_not_found() -> None:
    response = _client_raising(VolumeNotFoundError("123--slug", volume="1")).get("/raise")

    assert response.status_code == 404
    assert response.json() == {"detail": "Том не найден"}


def test_multiple_translations() -> None:
    branches = [_branch(1), _branch(2)]
    exc = MultipleTranslationsError("123--slug", volume="1", number="5", branches=branches)
    response = _client_raising(exc).get("/raise")

    assert response.status_code == 409
    body = response.json()
    assert body["detail"] == "У главы несколько переводов, выберите один"
    assert body["volume"] == "1"
    assert body["number"] == "5"
    assert [branch["branch_id"] for branch in body["branches"]] == [1, 2]


def test_multiple_title_translations() -> None:
    chapters = [
        AmbiguousChapter(volume="1", number="5", branches=[_branch(1), _branch(2)]),
        AmbiguousChapter(volume="1", number="6", branches=[_branch(3)]),
    ]
    exc = MultipleTitleTranslationsError("123--slug", chapters=chapters)
    response = _client_raising(exc).get("/raise")

    assert response.status_code == 409
    body = response.json()
    assert body["detail"] == "У части глав несколько переводов, выберите перевод для каждой"
    assert [c["volume"] for c in body["chapters"]] == ["1", "1"]
    assert [c["number"] for c in body["chapters"]] == ["5", "6"]
    assert [branch["branch_id"] for branch in body["chapters"][0]["branches"]] == [1, 2]
    assert [branch["branch_id"] for branch in body["chapters"][1]["branches"]] == [3]


def test_auth_required() -> None:
    response = _client_raising(AuthRequiredError("https://ranobelib.me/x")).get("/raise")

    assert response.status_code == 403
    assert response.json() == {"detail": "Требуется авторизация — недоступно"}


def test_access_blocked_is_not_reported_as_auth_required() -> None:
    exc = AccessBlockedError("https://api.cdnlibs.org/api/manga/123--slug")
    response = _client_raising(exc).get("/raise")

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Источник тайтлов временно блокирует наши запросы, попробуйте позже"
    }
    assert "авторизац" not in response.text.lower()
    assert "cdnlibs" not in response.text


def test_rate_limit() -> None:
    response = _client_raising(RateLimitError(retry_after=30)).get("/raise")

    assert response.status_code == 429
    assert response.json() == {"detail": "ranobelib сейчас ограничивает запросы, попробуйте позже"}


class _UnmappedError(RanobeLibError):
    """A stand-in for a future RanobeLibError subclass this app's table doesn't know
    about yet - the fallback branch must still hide it behind a generic message, not
    leak its own text (which could carry internal detail) to the client."""


def test_unmapped_error_falls_back_to_generic_message() -> None:
    response = _client_raising(_UnmappedError("some internal SDK detail")).get("/raise")

    assert response.status_code == 500
    assert response.json() == {"detail": "Внутренняя ошибка, попробуйте позже"}
    assert "some internal SDK detail" not in response.text


# --- Wave 42, PR 371: py-aniliberty exception mapping ---------------------------------


def test_aniliberty_not_found() -> None:
    exc = AniLibertyNotFoundError(
        "Not found", status_code=404, method="GET", url="https://aniliberty.top/api/v1/x"
    )
    response = _client_raising(exc).get("/raise")

    assert response.status_code == 404
    assert response.json() == {"detail": "Аниме или серия не найдены"}
    assert "aniliberty.top" not in response.text


def test_aniliberty_validation_error() -> None:
    exc = AniLibertyValidationError(
        "limit: bad",
        status_code=422,
        method="GET",
        url="https://aniliberty.top/api/v1/anime/catalog/releases",
        errors={"limit": ["bad"]},
    )
    response = _client_raising(exc).get("/raise")

    assert response.status_code == 400
    assert response.json() == {"detail": "Некорректные параметры запроса"}


def test_aniliberty_auth_required() -> None:
    exc = AniLibertyAuthRequiredError(
        "Unauthorized", status_code=403, method="GET", url="https://aniliberty.top/api/v1/me"
    )
    response = _client_raising(exc).get("/raise")

    assert response.status_code == 403
    assert response.json() == {"detail": "Контент недоступен"}


def test_aniliberty_rate_limit() -> None:
    exc = AniLibertyRateLimitError(
        "Too Many Requests",
        status_code=429,
        method="GET",
        url="https://aniliberty.top/api/v1/anime/releases/latest",
        retry_after=30.0,
    )
    response = _client_raising(exc).get("/raise")

    assert response.status_code == 429
    assert response.json() == {"detail": "AniLiberty сейчас ограничивает запросы, попробуйте позже"}


def test_aniliberty_access_blocked() -> None:
    exc = AniLibertyAccessBlockedError(
        "Cloudflare HTML block",
        status_code=403,
        method="GET",
        url="https://aniliberty.top/api/v1/anime/releases/latest",
    )
    response = _client_raising(exc).get("/raise")

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Источник аниме временно блокирует наши запросы, попробуйте позже"
    }
    assert "Cloudflare" not in response.text


def test_aniliberty_server_and_transport_errors() -> None:
    server_exc = AniLibertyServerError(
        "Bad Gateway",
        status_code=502,
        method="GET",
        url="https://aniliberty.top/api/v1/anime/releases/latest",
    )
    transport_exc = AniLibertyTransportError(
        "ConnectTimeout",
        method="GET",
        url="https://aniliberty.top/api/v1/anime/releases/latest",
    )

    for exc in (server_exc, transport_exc):
        response = _client_raising(exc).get("/raise")
        assert response.status_code == 502
        assert response.json() == {"detail": "Источник аниме временно недоступен, попробуйте позже"}
        assert "aniliberty.top" not in response.text


def test_aniliberty_response_parse_and_unmapped_errors() -> None:
    class _UnmappedAniLibertyError(AniLibertyError):
        pass

    parse_exc = AniLibertyResponseParseError(
        "bad json", url="https://aniliberty.top/api/v1/x", payload="secret-body"
    )
    for exc in (parse_exc, _UnmappedAniLibertyError("internal detail")):
        response = _client_raising(exc).get("/raise")
        assert response.status_code == 500
        assert response.json() == {"detail": "Внутренняя ошибка, попробуйте позже"}
        assert "secret-body" not in response.text
        assert "internal detail" not in response.text


def test_aniliberty_error_renders_html_for_browser_requests() -> None:
    from fastapi import Request
    from fastapi.staticfiles import StaticFiles

    from app.static_assets import STATIC_DIR

    exc = AniLibertyNotFoundError(
        "Not found", status_code=404, method="GET", url="https://aniliberty.top/api/v1/x"
    )
    app = FastAPI()
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    register_exception_handlers(app)

    @app.get("/raise")
    async def raise_it(request: Request) -> None:
        request.state.current_user = None
        raise exc

    response = TestClient(app, raise_server_exceptions=False).get(
        "/raise", headers={"Accept": "text/html"}
    )

    assert response.status_code == 404
    assert "text/html" in response.headers["content-type"]
    assert "Аниме или серия не найдены" in response.text


# --- Wave 43, PR 381: mangalib-python-sdk exception mapping ---------------------------


def test_mangalib_page_download_error_maps_to_502_without_leaking_urls() -> None:
    from mangalib import PageDownloadError

    exc = PageDownloadError(
        [("https://img33.imgslib.link/manga/foo/01.jpg", "HTTP 403 (text/html)")]
    )
    response = _client_raising(exc).get("/raise")

    assert response.status_code == 502
    assert response.json() == {"detail": "Не удалось загрузить страницу манги, попробуйте позже"}
    assert "imgslib.link" not in response.text
    assert "403" not in response.text


def test_mangalib_error_shares_libsocial_handler() -> None:
    from mangalib import TitleNotFoundError as MangaTitleNotFoundError

    response = _client_raising(MangaTitleNotFoundError("7965--chainsaw-man")).get("/raise")

    assert response.status_code == 404
    assert response.json() == {"detail": "Тайтл не найден, проверьте ссылку"}


def test_multiple_translations_logs_info_without_traceback(caplog) -> None:
    import logging

    exc = MultipleTranslationsError(
        "221116--yeonae-ribyu", volume="1", number="65", branches=[_branch(1), _branch(2)]
    )
    with caplog.at_level(logging.INFO, logger="app.exceptions"):
        response = _client_raising(exc).get("/raise")

    assert response.status_code == 409
    records = [r for r in caplog.records if r.name == "app.exceptions"]
    assert len(records) == 1
    assert records[0].levelno == logging.INFO
    assert records[0].exc_info is None
    assert "MultipleTranslationsError on GET /raise" in records[0].getMessage()


def test_httpx_read_timeout_maps_to_504_json_and_html() -> None:
    import httpx
    from fastapi import Request
    from fastapi.staticfiles import StaticFiles

    from app.static_assets import STATIC_DIR

    exc = httpx.ReadTimeout("timed out reading https://api.cdnlibs.org/api/manga")
    json_res = _client_raising(exc).get("/raise")
    assert json_res.status_code == 504
    assert json_res.json() == {
        "detail": "Источник временно не отвечает, попробуйте обновить страницу"
    }
    assert "cdnlibs" not in json_res.text

    app = FastAPI()
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    register_exception_handlers(app)

    @app.get("/raise")
    async def raise_it(request: Request) -> None:
        request.state.current_user = None
        raise exc

    html_res = TestClient(app, raise_server_exceptions=False).get(
        "/raise", headers={"Accept": "text/html"}
    )
    assert html_res.status_code == 504
    assert "text/html" in html_res.headers["content-type"]
    assert "Источник временно не отвечает" in html_res.text


def test_httpx_connect_error_maps_to_502_without_leaking_host() -> None:
    import httpx

    exc = httpx.ConnectError("failed connecting to https://api.cdnlibs.org")
    res = _client_raising(exc).get("/raise")
    assert res.status_code == 502
    assert res.json() == {"detail": "Не удалось связаться с источником, попробуйте позже"}
    assert "cdnlibs" not in res.text
