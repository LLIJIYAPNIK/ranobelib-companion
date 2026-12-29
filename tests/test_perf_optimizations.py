"""Regression tests for section-navigation performance optimizations:

- AniLiberty response caching (catalog pages, releases, schedules, franchises)
- Ranobe & Manga catalog reference in-memory caching
- BookFocus reuse of pre-fetched TitleDetails (no double SDK round-trip)
- Unified profile currently_active_for_user reuse of preloaded items
- GZip response compression for large HTML/CSS payloads
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aniliberty import Page, Release, ReleaseName
from fastapi.testclient import TestClient
from mangalib import Country, Genre, Label
from ranobelib.models import Chapter, Volume

from app.book_focus import book_focus
from app.main import app
from app.services import anime, catalog, manga
from app.services.titles import TitleDetails
from app.services.unified_library import UnifiedMediaEntry, currently_active_for_user


def _sample_release(alias: str = "frieren", rid: int = 101) -> Release:
    return Release(
        id=rid,
        alias=alias,
        name=ReleaseName(main="Фрирен", english="Frieren"),
        year=2024,
        is_ongoing=False,
        is_in_production=False,
        is_blocked_by_geo=False,
        is_blocked_by_copyrights=False,
        episodes_total=28,
        added_in_users_favorites=10,
        added_in_planned_collection=1,
        added_in_watched_collection=2,
        added_in_watching_collection=3,
        added_in_postponed_collection=0,
        added_in_abandoned_collection=0,
    )


def _patch_open_anime(fake_client: object):
    @asynccontextmanager
    async def _fake():
        yield fake_client

    return patch("app.services.anime.open_anime_client", _fake)


async def test_aniliberty_catalog_and_release_responses_are_cached() -> None:
    rel = _sample_release()
    page = Page[Release](items=[rel], page=1, limit=24, total=1, total_pages=1)
    releases_mock = AsyncMock(return_value=page)
    get_mock = AsyncMock(return_value=rel)
    fake_client = SimpleNamespace(
        catalog=SimpleNamespace(releases=releases_mock),
        releases=SimpleNamespace(get=get_mock),
    )

    with _patch_open_anime(fake_client):
        p1 = await anime.list_catalog_releases(sorting="FRESH_AT_DESC", page=1, limit=24)
        p2 = await anime.list_catalog_releases(sorting="FRESH_AT_DESC", page=1, limit=24)
        r1 = await anime.get_release("frieren")
        r2 = await anime.get_release("frieren")

    assert p1 is p2
    assert r1 is r2
    releases_mock.assert_awaited_once()
    get_mock.assert_awaited_once()


async def test_manga_catalog_references_fetch_in_parallel_and_cache() -> None:
    fake_catalog = SimpleNamespace(
        list_genres=AsyncMock(return_value=[Genre(id=1, name="Экшен")]),
        list_countries=AsyncMock(return_value=[Country(id=2, name="Япония")]),
        list_statuses=AsyncMock(return_value=[Label(id=3, label="Онгоинг")]),
    )

    @asynccontextmanager
    async def _fake_open():
        yield fake_catalog

    with patch("app.services.manga.open_manga_catalog", _fake_open):
        first = await manga.get_manga_catalog_references()
        second = await manga.get_manga_catalog_references()

    assert first is second
    fake_catalog.list_genres.assert_awaited_once()
    fake_catalog.list_countries.assert_awaited_once()
    fake_catalog.list_statuses.assert_awaited_once()


async def test_ranobe_catalog_references_cache_in_memory() -> None:
    fake_catalog = SimpleNamespace(
        list_genres=AsyncMock(return_value=[Genre(id=1, name="Фэнтези")]),
    )

    @asynccontextmanager
    async def _fake_open():
        yield fake_catalog

    with patch("app.services.catalog.get_catalog", _fake_open):
        g1 = await catalog.list_genres()
        g2 = await catalog.list_genres()

    assert g1 is g2
    fake_catalog.list_genres.assert_awaited_once()


async def test_book_focus_reuses_prefetched_title_details_without_second_sdk_call() -> None:
    details = TitleDetails(
        name="Книга",
        cover_url=None,
        status="Онгоинг",
        summary="Описание",
        volumes=[
            Volume(
                number="1",
                chapters=[
                    Chapter(id=1, volume="1", number="1", name="Начало"),
                    Chapter(id=2, volume="1", number="2", name="Дальше"),
                ],
            )
        ],
    )
    entry = SimpleNamespace(
        slug_url="1--book",
        last_read_volume="1",
        last_read_number="1",
    )
    item = {"entry": entry, "_title_details": details}

    with patch("app.book_focus.title_details", AsyncMock()) as mock_fetch:
        focus = await book_focus(item, limit=2)

    mock_fetch.assert_not_awaited()
    assert focus is not None
    assert focus.position == 1
    assert focus.total == 2
    assert focus.summary == "Описание"


async def test_currently_active_reuses_preloaded_anime_without_extra_sdk_call() -> None:
    user = SimpleNamespace(id=7)
    prog = SimpleNamespace(
        release_alias="frieren",
        last_updated_at="2026-12-29T12:00:00+00:00",
        last_episode_ordinal="5",
        last_episode_id="ep-5",
        last_is_watched=False,
        watched_episodes=4,
        last_position_seconds=300,
        last_duration_seconds=1400,
    )
    preloaded = [
        {
            "kind": "anime",
            "raw_id": "frieren",
            "name": "Фрирен",
            "entry": UnifiedMediaEntry(
                slug_url="anime:frieren",
                added_at="2026-12-01T00:00:00+00:00",
                last_read_at="2026-12-29T12:00:00+00:00",
            ),
        }
    ]
    fake_conn = SimpleNamespace(execute=AsyncMock())

    with (
        patch(
            "app.services.unified_library.list_manga_reading_entries",
            AsyncMock(return_value=[]),
        ),
        patch(
            "app.services.unified_library.list_user_anime_progress_summaries",
            AsyncMock(return_value={"frieren": prog}),
        ),
        patch("app.services.unified_library.get_release", AsyncMock()) as mock_get_release,
    ):
        active = await currently_active_for_user(
            [], user, fake_conn, preloaded_items=preloaded  # type: ignore[arg-type]
        )

    assert active is preloaded[0]
    mock_get_release.assert_not_awaited()


def test_gzip_middleware_compresses_large_static_css() -> None:
    client = TestClient(app)
    resp = client.get("/static/css/app.css", headers={"Accept-Encoding": "gzip"})
    assert resp.status_code == 200
    assert resp.headers.get("content-encoding") == "gzip"
