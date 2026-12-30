"""Tests for the Manga page proxy and mobile-first reader (wave 43, PR 384)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from mangalib import Chapter, Country, Label, Page, PageDownloadError, Title, Volume
from mangalib.models import Cover

from app.main import app

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app, raise_server_exceptions=False)


def _manga_title(*, type_name: str = "Манга") -> Title:
    return Title(
        id=7965,
        slug="chainsaw-man",
        slug_url="7965--chainsaw-man",
        name="Chainsaw Man",
        rus_name="Человек-бензопила",
        cover=Cover(default="https://cover.imglib.info/c.jpg"),
        type=Country(id=1, name=type_name),
        status=Label(id=1, label="Онгоинг"),
        ageRestriction=Label(id=4, label="18+"),
    )


def _sample_chapter() -> Chapter:
    return Chapter(
        id=1,
        volume="1",
        number="1",
        name="Пёс и бензопила",
        pages=[
            Page(id=101, slug=1, image="01.jpg", url="//manga/x/01.jpg", width=800, height=1200),
            Page(id=102, slug=2, image="02.jpg", url="//manga/x/02.jpg", width=1600, height=1100),
        ],
    )


def _sample_volumes() -> list[Volume]:
    return [
        Volume(
            number="1",
            chapters=[
                Chapter(id=1, volume="1", number="1", name="Пёс и бензопила"),
                Chapter(id=2, volume="1", number="2", name="Прибытие в Токио"),
            ],
        )
    ]


def test_reader_renders_paged_default_for_manga_and_webtoon_for_manhwa() -> None:
    manga_ctx = (_manga_title(type_name="Манга"), _sample_volumes(), _sample_chapter())
    with patch("app.api.manga.get_manga_chapter_with_context", AsyncMock(return_value=manga_ctx)):
        manga_resp = client.get("/manga/7965--chainsaw-man/chapters/1/1")

    assert manga_resp.status_code == 200
    html = manga_resp.text
    assert 'data-default-mode="paged"' in html
    assert 'data-default-direction="rtl"' in html
    assert 'data-next-data-url="/manga/7965--chainsaw-man/chapters/1/2/data"' in html
    assert "&#34;is_spread&#34;: true" in html
    for role in (
        "mr-scrubber",
        "mr-tappan-toggle",
        "mr-autoscroll-quick",
        "mr-brightness",
        "mr-warm-toggle",
        "mr-seamless-toggle",
    ):
        assert f'data-role="{role}"' in html

    manhwa_ctx = (_manga_title(type_name="Манхва"), _sample_volumes(), _sample_chapter())
    with patch("app.api.manga.get_manga_chapter_with_context", AsyncMock(return_value=manhwa_ctx)):
        manhwa_resp = client.get("/manga/7965--chainsaw-man/chapters/1/1")
    assert manhwa_resp.status_code == 200
    assert 'data-default-mode="webtoon"' in manhwa_resp.text
    assert 'data-default-direction="ltr"' in manhwa_resp.text


def test_reader_chapter_data_json_for_seamless_loading() -> None:
    with patch(
        "app.api.manga.get_manga_chapter_with_context",
        AsyncMock(return_value=(_manga_title(), _sample_volumes(), _sample_chapter())),
    ):
        resp = client.get("/manga/7965--chainsaw-man/chapters/1/1/data")

    assert resp.status_code == 200
    body = resp.json()
    assert body["volume"] == "1"
    assert body["number"] == "1"
    assert len(body["pages"]) == 2
    assert body["pages"][0]["url"] == "/manga/7965--chainsaw-man/chapters/1/1/pages/1"
    assert body["pages"][0]["thumb_url"].endswith("server=crop")
    assert body["pages"][1]["is_spread"] is True
    assert body["next_data_url"] == "/manga/7965--chainsaw-man/chapters/1/2/data"


def test_page_proxy_serves_detected_image_mime_and_cache_header() -> None:
    jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x00" * 32
    with (
        patch("app.api.manga.get_manga_chapter", AsyncMock(return_value=_sample_chapter())),
        patch("app.api.manga.download_manga_page", AsyncMock(return_value=jpeg_bytes)) as dl,
    ):
        resp = client.get("/manga/7965--chainsaw-man/chapters/1/1/pages/1?server=crop")

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/jpeg"
    assert resp.headers["cache-control"] == "public, max-age=86400"
    assert resp.content == jpeg_bytes
    dl.assert_awaited_once()
    assert dl.call_args.kwargs["server"] == "crop"


def test_page_proxy_rejects_bad_server_missing_page_and_handles_download_error() -> None:
    bad = client.get("/manga/7965--chainsaw-man/chapters/1/1/pages/1?server=evil")
    assert bad.status_code == 400

    with patch("app.api.manga.get_manga_chapter", AsyncMock(return_value=_sample_chapter())):
        missing = client.get("/manga/7965--chainsaw-man/chapters/1/1/pages/99")
    assert missing.status_code == 404

    with (
        patch("app.api.manga.get_manga_chapter", AsyncMock(return_value=_sample_chapter())),
        patch(
            "app.api.manga.download_manga_page",
            AsyncMock(side_effect=PageDownloadError([("https://img/1.jpg", "HTTP 500")])),
        ),
    ):
        failed = client.get("/manga/7965--chainsaw-man/chapters/1/1/pages/1")
    assert failed.status_code == 502


def test_manga_reader_js_contracts() -> None:
    js = (ROOT / "app/static/js/manga-reader.js").read_text(encoding="utf-8")
    assert "tapPanZonesFor" in js
    assert "startAutoScroll" in js
    assert "maybeLoadNextChapterSeamlessly" in js
    assert "window.bottomSheet.open(" in js
    assert "mg:pagechange" in js
    assert "root._mangaReader =" in js
    assert "readAsDataURL" not in js


def test_reader_preserves_selected_branch_id_across_adjacent_chapters_and_seamless_data() -> None:
    from datetime import UTC, datetime

    from mangalib import ChapterBranch, RestrictedView
    from mangalib.models import ChapterUser, Team

    def _br(branch_id: int, name: str, *, is_open: bool = True) -> ChapterBranch:
        return ChapterBranch(
            id=branch_id,
            branch_id=branch_id,
            created_at=datetime(2026, 10, 1, tzinfo=UTC),
            teams=[
                Team(
                    id=branch_id,
                    name=name,
                    slug=f"t-{branch_id}",
                    slug_url=f"{branch_id}--t",
                )
            ],
            user=ChapterUser(id=branch_id, username=f"u{branch_id}"),
            restricted_view=None if is_open else RestrictedView(is_open=False),
        )

    volumes = [
        Volume(
            number="1",
            chapters=[
                Chapter(
                    id=1,
                    volume="1",
                    number="1",
                    branches=[_br(24030, "Team A"), _br(24029, "Team B")],
                ),
                Chapter(
                    id=2,
                    volume="1",
                    number="2",
                    branches=[_br(24030, "Team A"), _br(24029, "Team B")],
                ),
                Chapter(
                    id=3,
                    volume="1",
                    number="3",
                    branches=[
                        _br(24030, "Team A", is_open=False),
                        _br(24029, "Team B"),
                        _br(24031, "Team C"),
                    ],
                ),
            ],
        )
    ]

    with patch(
        "app.api.manga.get_manga_chapter_with_context",
        AsyncMock(return_value=(_manga_title(type_name="Манхва"), volumes, _sample_chapter())),
    ):
        resp = client.get("/manga/7965--chainsaw-man/chapters/1/1?branch_id=24030")
        data_resp = client.get("/manga/7965--chainsaw-man/chapters/1/1/data?branch_id=24030")

    assert resp.status_code == 200
    html = resp.text
    # Next chapter (ch 2) has open branch 24030 -> preserved on both href and seamless data URL
    assert 'data-next-url="/manga/7965--chainsaw-man/chapters/1/2?branch_id=24030"' in html
    assert (
        'data-next-data-url="/manga/7965--chainsaw-man/chapters/1/2/data?branch_id=24030"' in html
    )
    # Ch 3 has branch 24030 closed and two other open branches -> must NOT blindly carry 24030
    assert 'href="/manga/7965--chainsaw-man/chapters/1/3"' in html
    assert "chapters/1/3?branch_id=24030" not in html

    assert data_resp.status_code == 200
    body = data_resp.json()
    assert body["chapter_url"] == "/manga/7965--chainsaw-man/chapters/1/1?branch_id=24030"
    assert body["next_url"] == "/manga/7965--chainsaw-man/chapters/1/2?branch_id=24030"
    assert body["next_data_url"] == "/manga/7965--chainsaw-man/chapters/1/2/data?branch_id=24030"


def test_reader_exposes_ai_panels_and_guided_view_elements() -> None:
    panels_map = {"1": [[0.5, 0.0, 0.48, 0.45], [0.02, 0.0, 0.46, 0.45]]}
    with (
        patch(
            "app.api.manga.get_manga_chapter_with_context",
            AsyncMock(return_value=(_manga_title(), _sample_volumes(), _sample_chapter())),
        ),
        patch("app.api.manga._load_chapter_panels", AsyncMock(return_value=panels_map)),
    ):
        resp = client.get("/manga/7965--chainsaw-man/chapters/1/1")
        data_resp = client.get("/manga/7965--chainsaw-man/chapters/1/1/data")

    assert resp.status_code == 200
    html = resp.text
    assert 'data-has-ai-panels="1"' in html
    assert "Плавная" in html
    assert "✨" not in html
    assert 'data-role="mr-minimap"' in html
    assert 'data-role="mr-guided-bar"' in html
    assert 'data-role="mr-panel-dots"' in html
    assert 'data-role="mr-overview-quick"' in html
    assert 'data-role="mr-spotlight-toggle"' in html
    assert 'data-role="mr-spotlight-dim"' in html
    assert 'data-role="mr-overview-first-toggle"' in html

    assert data_resp.status_code == 200
    body = data_resp.json()
    assert body["has_ai_panels"] is True
    assert body["pages"][0]["panels"] == panels_map["1"]

    js = (ROOT / "app/static/js/manga-reader.js").read_text(encoding="utf-8")
    for token in (
        "isAiGuidedActive",
        "rebuildMinimapForPage",
        "ensureSpotlightOverlay",
        "spotlightDim",
        "overviewFirst",
        "lastSwipeTs",
        "ResizeObserver",
    ):
        assert token in js
    assert "mg-spotlight-svg__ring" not in js

    css = (ROOT / "app/static/css/app.css").read_text(encoding="utf-8")
    assert ".mg-paged__frame:not(.is-guided-ai) .mg-page-img" in css
    assert ".mg-webtoon[hidden]" in css
    assert ".mg-hud__btn[hidden]" in css
    assert ".mg-spotlight-svg__ring" not in css


def test_page_proxy_passes_fresh_on_retry_query() -> None:
    jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x00" * 16
    with (
        patch("app.api.manga.get_manga_chapter", AsyncMock(return_value=_sample_chapter())),
        patch("app.api.manga.download_manga_page", AsyncMock(return_value=jpeg_bytes)) as dl,
    ):
        resp = client.get("/manga/7965--chainsaw-man/chapters/1/1/pages/1?retry=1")

    assert resp.status_code == 200
    dl.assert_awaited_once()
    assert dl.call_args.kwargs.get("fresh") is True


def test_chapter_data_times_out_with_504(monkeypatch) -> None:
    import asyncio

    import app.api.manga as manga_api

    async def _hanging_context(*_args, **_kwargs):
        await asyncio.sleep(5)

    monkeypatch.setattr(manga_api, "CHAPTER_DATA_TIMEOUT_S", 0.05)
    with patch("app.api.manga.get_manga_chapter_with_context", _hanging_context):
        resp = client.get("/manga/7965--chainsaw-man/chapters/1/1/data")

    assert resp.status_code == 504
    assert "detail" in resp.json()


def test_manga_reader_js_loading_resilience_contracts() -> None:
    js = (ROOT / "app/static/js/manga-reader.js").read_text(encoding="utf-8")
    for token in (
        "PAGE_LOAD_TIMEOUT_MS",
        "MAX_AUTO_RETRIES",
        "SEAMLESS_FETCH_TIMEOUT_MS",
        "fetchJsonWithTimeout",
        "abortSeamlessFetch",
        "abortPreloadImage",
        "lazyWatchdogObserver",
        "_mgRecoverIfStalled",
        "visibilitychange",
    ):
        assert token in js
