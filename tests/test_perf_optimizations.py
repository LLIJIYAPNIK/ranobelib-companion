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


def test_migration_0042_defines_expected_performance_indexes() -> None:
    from pathlib import Path

    sql = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "db"
        / "migrations"
        / "0042_performance_indexes.sql"
    ).read_text(encoding="utf-8")
    for idx in (
        "idx_activity_events_user_created",
        "idx_comments_user",
        "idx_download_history_user_finished",
        "idx_library_entries_user_activity",
    ):
        assert idx in sql


async def test_ranobe_and_manga_title_metadata_caches_avoid_repeat_sdk_calls() -> None:
    from mangalib import Title as MangaTitle
    from mangalib.models import Cover as MangaCover
    from ranobelib.models import Cover, Title
    from ranobelib.models import Label as RanobeLabel

    from app.services.titles import cached_title_info, cached_title_info_and_toc

    ranobe_title = Title(
        id=1,
        name="Test Novel",
        slug="test-novel",
        slug_url="1--test-novel",
        cover=Cover(),
        age_restriction=RanobeLabel(id=0, label="16+"),
        status=RanobeLabel(id=1, label="Онгоинг"),
    )
    fake_ranobe_lib = SimpleNamespace(
        get_info=AsyncMock(return_value=ranobe_title),
        get_table_of_contents=AsyncMock(return_value=[]),
    )

    @asynccontextmanager
    async def _fake_open_ranobe(_slug: str):
        yield fake_ranobe_lib

    with patch("app.services.titles.open_client", _fake_open_ranobe):
        t1, v1 = await cached_title_info_and_toc("1--test-novel")
        t2, v2 = await cached_title_info_and_toc("1--test-novel")
        t3 = await cached_title_info("1--test-novel")

    assert t1 is t2 is t3
    assert v1 is v2
    fake_ranobe_lib.get_info.assert_awaited_once()
    fake_ranobe_lib.get_table_of_contents.assert_awaited_once()

    manga_title = MangaTitle(
        id=2,
        name="Test Manga",
        slug="test-manga",
        slug_url="2--test-manga",
        cover=MangaCover(),
        age_restriction=Label(id=0, label="16+"),
        status=Label(id=1, label="Онгоинг"),
    )
    fake_manga_lib = SimpleNamespace(
        get_info=AsyncMock(return_value=manga_title),
        get_table_of_contents=AsyncMock(return_value=[]),
    )

    @asynccontextmanager
    async def _fake_open_manga(_slug: str):
        yield fake_manga_lib

    with patch("app.services.manga.open_manga_client", _fake_open_manga):
        m1, mv1 = await manga.get_manga_info_and_toc("2--test-manga")
        m2, mv2 = await manga.get_manga_info_and_toc("2--test-manga")
        m3 = await manga.get_manga_info("2--test-manga")

    assert m1 is m2 is m3
    assert mv1 is mv2
    fake_manga_lib.get_info.assert_awaited_once()
    fake_manga_lib.get_table_of_contents.assert_awaited_once()


async def test_profile_library_preview_only_enriches_top_n_instead_of_whole_library() -> None:
    from app.db.library import LibraryEntry
    from app.services.unified_library import build_profile_library_preview

    user = SimpleNamespace(id=42)
    ranobe_entries = [
        LibraryEntry(
            id=i,
            user_id=42,
            slug_url=f"{i}--novel-{i}",
            added_at=f"2026-12-{i:02d}T10:00:00+00:00",
            last_read_volume="1",
            last_read_number="1",
            last_read_at=f"2026-12-{i:02d}T12:00:00+00:00",
            default_translation_index=None,
            last_read_paragraph=None,
            last_read_paragraph_total=None,
        )
        for i in range(1, 16)
    ]
    enriched_slugs: list[str] = []

    async def _fake_ranobe_enricher(_user, _conn, *, entries=None):
        items = entries or []
        enriched_slugs.extend(e.slug_url for e in items)
        return [
            {"entry": e, "name": f"Novel {e.id}", "cover_url": None, "progress_percent": 50}
            for e in items
        ]

    fake_conn = SimpleNamespace(execute=AsyncMock())
    with (
        patch("app.services.unified_library.list_entries", AsyncMock(return_value=ranobe_entries)),
        patch("app.services.unified_library.list_manga_library", AsyncMock(return_value=[])),
        patch(
            "app.services.unified_library.list_manga_reading_entries",
            AsyncMock(return_value=[]),
        ),
        patch("app.services.unified_library.list_anime_library", AsyncMock(return_value=[])),
        patch(
            "app.services.unified_library.list_user_anime_progress_summaries",
            AsyncMock(return_value={}),
        ),
    ):
        preview, counts, active = await build_profile_library_preview(
            user,  # type: ignore[arg-type]
            fake_conn,  # type: ignore[arg-type]
            active_kind="all",
            limit=5,
            ranobe_enricher=_fake_ranobe_enricher,
        )

    assert counts == {"all": 15, "ranobe": 15, "manga": 0, "anime": 0}
    assert len(preview) == 5
    # Only the 5 preview items (+1 hero if outside top 5) are ever enriched, not all 15!
    assert len(enriched_slugs) <= 6
    assert active is not None


def test_server_timing_header_is_emitted_on_app_routes() -> None:
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    timing = resp.headers.get("server-timing", "")
    assert "total;dur=" in timing


async def test_get_current_user_skips_db_on_public_asset_and_proxy_routes() -> None:
    from app.auth import dependencies as auth_deps

    def _fail_connection():
        raise AssertionError("DB connection() must not be called on public asset/proxy routes")

    for path in (
        "/health",
        "/images/view",
        "/images/download",
        "/anime/hls/proxy",
        "/manifest.webmanifest",
        "/service-worker.js",
        "/robots.txt",
        "/static/css/app.css",
        "/avatars/42.png",
        "/comment-attachments/clip.mp4",
    ):
        req = SimpleNamespace(
            url=SimpleNamespace(path=path),
            scope={"path": path, "session": {"user_id": 1, "session_version": 0}},
            session={"user_id": 1, "session_version": 0},
            state=SimpleNamespace(),
        )
        with patch.object(auth_deps, "connection", _fail_connection):
            result = await auth_deps.get_current_user(req)  # type: ignore[arg-type]
        assert result is None, path
        assert req.state.current_user is None, path
        assert req.state.active_ban is None, path


async def test_get_current_user_uses_single_joined_user_and_ban_lookup() -> None:
    from app.auth import dependencies as auth_deps
    from app.db.bans import Ban
    from app.db.users import User

    active_user = User(7, "reader@example.com", "hash", "2026-10-01T00:00:00+00:00")
    ban = Ban(1, 7, "spam", "2026-10-01T00:00:00+00:00", None, None, None)

    @asynccontextmanager
    async def _fake_connection():
        yield object()

    req_ok = SimpleNamespace(
        url=SimpleNamespace(path="/library"),
        scope={"session": {"user_id": 7, "session_version": 1}},
        session={"user_id": 7, "session_version": 1},
        state=SimpleNamespace(),
    )
    mock_lookup = AsyncMock(return_value=(active_user, None))
    with (
        patch.object(auth_deps, "connection", _fake_connection),
        patch.object(auth_deps, "get_user_with_active_ban", mock_lookup),
    ):
        got = await auth_deps.get_current_user(req_ok)  # type: ignore[arg-type]
    assert got is active_user
    assert req_ok.state.current_user is active_user
    assert req_ok.state.active_ban is None
    mock_lookup.assert_awaited_once()

    req_banned = SimpleNamespace(
        url=SimpleNamespace(path="/library"),
        scope={"session": {"user_id": 7, "session_version": 1}},
        session={"user_id": 7, "session_version": 1},
        state=SimpleNamespace(),
    )
    mock_banned_lookup = AsyncMock(return_value=(active_user, ban))
    with (
        patch.object(auth_deps, "connection", _fake_connection),
        patch.object(auth_deps, "get_user_with_active_ban", mock_banned_lookup),
    ):
        got_banned = await auth_deps.get_current_user(req_banned)  # type: ignore[arg-type]
    assert got_banned is None
    assert req_banned.state.current_user is None
    assert req_banned.state.active_ban is ban
    mock_banned_lookup.assert_awaited_once()


def test_service_worker_caches_rendered_output_and_returns_304_on_matching_etag() -> None:
    from app.api import pwa

    pwa.clear_service_worker_cache()
    client = TestClient(app)

    first = client.get("/service-worker.js")
    assert first.status_code == 200
    etag = first.headers.get("etag")
    assert etag

    with patch.object(
        pwa.hashlib,
        "sha256",
        side_effect=AssertionError("repeat /service-worker.js must hit cache without rehashing"),
    ):
        second = client.get("/service-worker.js", headers={"If-None-Match": etag})
        third = client.get("/service-worker.js")

    assert second.status_code == 304
    assert second.headers.get("etag") == etag
    assert second.headers.get("cache-control") == "no-cache"
    assert third.status_code == 200
    assert third.text == first.text


def test_background_polling_scripts_pause_when_document_hidden() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for rel in (
        "app/static/js/downloads-status.js",
        "app/static/js/download-ready.js",
        "app/static/js/notifications-panel.js",
    ):
        source = (root / rel).read_text(encoding="utf-8")
        assert "document.hidden" in source, rel
        assert "visibilitychange" in source, rel


async def test_load_manga_rows_batches_read_counts_in_one_query() -> None:
    from app.db.manga_progress import MangaLibraryEntry
    from app.services.unified_library import _load_manga_rows

    user = SimpleNamespace(id=10)
    entries = [
        MangaLibraryEntry(
            10, f"{i}--manga-{i}", "2026-12-01T00:00:00+00:00", True, None, None, 0, 0, None
        )
        for i in range(1, 4)
    ]
    fake_conn = SimpleNamespace(execute=AsyncMock())
    batch_mock = AsyncMock(return_value={"1--manga-1": 5, "3--manga-3": 2})

    with (
        patch("app.services.unified_library.list_manga_library", AsyncMock(return_value=entries)),
        patch("app.services.unified_library.count_read_chapters_by_slug", batch_mock),
    ):
        rows = await _load_manga_rows(user, fake_conn)  # type: ignore[arg-type]

    batch_mock.assert_awaited_once_with(fake_conn, 10, ["1--manga-1", "2--manga-2", "3--manga-3"])
    assert [(e.slug_url, count) for e, count in rows] == [
        ("1--manga-1", 5),
        ("2--manga-2", 0),
        ("3--manga-3", 2),
    ]


async def test_friends_activity_batches_users_comments_and_streaks() -> None:
    from datetime import date

    from app.api import activity as activity_api
    from app.db.comments import RecentComment
    from app.db.friendships import FriendEntry, FriendUser
    from app.db.users import User

    today = date(2026, 12, 29)
    now_iso = "2026-12-29T12:00:00+00:00"
    viewer = User(1, "viewer@example.com", "h", now_iso, show_friends_activity_home=True)
    friends = [
        FriendEntry(
            friendship_id=uid,
            user=FriendUser(uid, f"f{uid}@example.com", f"friend{uid}", None),
            since=now_iso,
        )
        for uid in (2, 3, 4)
    ]
    full_friends = {
        uid: User(uid, f"f{uid}@example.com", "h", now_iso, nickname=f"friend{uid}", timezone="UTC")
        for uid in (2, 3, 4)
    }
    newer_anime = RecentComment(
        id=99,
        body_excerpt="Great episode!",
        created_at="2026-12-29T11:30:00+00:00",
        slug_url="frieren",
        volume="",
        number="",
        branch_id="",
        media_kind="anime",
        custom_url="/anime/frieren#anime-comments",
    )
    older_ranobe = RecentComment(
        id=10,
        body_excerpt="Nice chapter",
        created_at="2026-12-29T09:00:00+00:00",
        slug_url="1--novel",
        volume="1",
        number="2",
        branch_id="",
    )
    users_mock = AsyncMock(return_value=full_friends)
    ranobe_mock = AsyncMock(return_value={2: older_ranobe})
    manga_mock = AsyncMock(return_value={})
    anime_mock = AsyncMock(return_value={2: newer_anime})
    days_mock = AsyncMock(return_value={2: {"2026-12-29": 2}, 3: {}, 4: {}})

    with (
        patch.object(activity_api, "list_friends", AsyncMock(return_value=friends)),
        patch.object(
            activity_api,
            "last_chapter_read_at",
            AsyncMock(return_value={2: now_iso, 3: now_iso, 4: now_iso}),
        ),
        patch.object(activity_api, "currently_active_for_users", AsyncMock(return_value={})),
        patch.object(activity_api, "get_users_by_ids", users_mock),
        patch.object(activity_api, "latest_comment_by_users", ranobe_mock),
        patch.object(activity_api, "latest_manga_comment_by_users", manga_mock),
        patch.object(activity_api, "latest_anime_comment_by_users", anime_mock),
        patch.object(activity_api, "daily_reading_activity_for_users", days_mock),
    ):
        cards, more, idle, total = await activity_api._friends_activity(
            viewer,
            object(),  # type: ignore[arg-type]
            today,
            "UTC",
        )

    assert total == 3
    assert more == []
    assert idle == []
    assert cards is not None and len(cards) == 3
    assert cards[0].comment is newer_anime
    users_mock.assert_awaited_once()
    ranobe_mock.assert_awaited_once()
    manga_mock.assert_awaited_once()
    anime_mock.assert_awaited_once()
    days_mock.assert_awaited_once()


def test_title_endpoints_reuse_in_memory_cache_and_expose_peek_for_chapters() -> None:
    from ranobelib.models import Cover, Label, Title

    from app.services import titles as titles_svc

    titles_svc.clear_title_caches()
    sample_title = Title(
        id=101,
        name="Cached Novel",
        slug="cached-novel",
        slug_url="101--cached-novel",
        cover=Cover(),
        age_restriction=Label(id=0, label="16+"),
        status=Label(id=1, label="Онгоинг"),
    )
    fake_lib = SimpleNamespace(
        get_info=AsyncMock(return_value=sample_title),
        get_table_of_contents=AsyncMock(return_value=[]),
    )

    @asynccontextmanager
    async def _fake_open(_slug: str):
        yield fake_lib

    client = TestClient(app)
    with patch("app.services.titles.open_client", _fake_open):
        r_data = client.get("/titles/101--cached-novel/data")
        r_qv = client.get("/titles/101--cached-novel/quickview")
        r_lamp = client.get("/titles/101--cached-novel/lamp")

    assert r_data.status_code == 200
    assert r_qv.status_code == 200
    assert r_lamp.status_code == 200
    fake_lib.get_info.assert_awaited_once()
    fake_lib.get_table_of_contents.assert_awaited_once()
    peeked = titles_svc.peek_cached_title_and_toc("101--cached-novel")
    assert peeked is not None and peeked[0] is sample_title


def test_migration_0043_defines_wave2_performance_indexes() -> None:
    from pathlib import Path

    sql = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "db"
        / "migrations"
        / "0043_extra_perf_indexes.sql"
    ).read_text(encoding="utf-8")
    assert "idx_notifications_user_read_created_id" in sql
    assert "idx_manga_library_user_last_read" in sql
    assert "idx_comments_user_recent" in sql


def test_app_middlewares_use_pure_asgi_without_base_http_middleware() -> None:
    from starlette.middleware.base import BaseHTTPMiddleware

    for mw in app.user_middleware:
        assert mw.cls is not BaseHTTPMiddleware, f"Unexpected BaseHTTPMiddleware: {mw}"


def test_security_headers_csp_is_cached_and_applied_via_asgi() -> None:
    from app import security_headers

    security_headers._cached_csp.cache_clear()
    client = TestClient(app)
    r1 = client.get("/health")
    r2 = client.get("/health")
    r_anime = client.get("/anime/hls/proxy")
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.headers["content-security-policy"] == r2.headers["content-security-policy"]
    assert "media-src" in r_anime.headers["content-security-policy"]
    assert security_headers._cached_csp.cache_info().hits >= 1


def test_rate_limit_prunes_stale_keys() -> None:
    import time

    from app.auth import rate_limit

    rate_limit._attempts.clear()
    rate_limit._last_prune_at = None
    old = time.monotonic() - 10_000.0
    rate_limit._attempts["stale:1"] = [old]
    rate_limit._attempts["stale:2"] = [old]

    assert rate_limit.is_rate_limited("fresh:1") is False
    assert "stale:1" not in rate_limit._attempts
    assert "stale:2" not in rate_limit._attempts
    assert "fresh:1" in rate_limit._attempts


def test_download_and_manga_job_stores_evict_expired_terminal_jobs() -> None:
    import time

    from app.jobs import manga_export, store

    old_job = store.create_job("1--old", "epub", user_id=1)
    old_job.status = "done"
    old_job.finished_at = time.monotonic() - 7200.0
    active_job = store.create_job("2--active", "epub", user_id=1)
    active_job.status = "running"

    try:
        store.sweep_expired_result_files(60.0, job_ttl_seconds=3600.0)
        assert store.get_job(old_job.id) is None
        assert store.get_job(active_job.id) is active_job
    finally:
        store._jobs.pop(old_job.id, None)
        store._jobs.pop(active_job.id, None)

    manga_export.reset_manga_export_state()
    old_manga = manga_export.MangaExportJob(
        id="old-m",
        slug_url="1--manga",
        fmt="cbz",
        status="error",
        finished_at=time.monotonic() - 7200.0,
    )
    active_manga = manga_export.MangaExportJob(
        id="active-m",
        slug_url="2--manga",
        fmt="cbz",
        status="downloading",
    )
    manga_export._jobs[old_manga.id] = old_manga
    manga_export._jobs[active_manga.id] = active_manga
    try:
        manga_export.sweep_expired_manga_files(job_ttl_seconds=3600.0)
        assert old_manga.id not in manga_export._jobs
        assert active_manga.id in manga_export._jobs
    finally:
        manga_export.reset_manga_export_state()


def test_wave3_infra_configs_contain_expected_tuning() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    assert dockerfile.index("COPY pyproject.toml uv.lock") < dockerfile.index("COPY . .")
    assert "--no-dev" in dockerfile
    assert "--loop" in dockerfile and "uvloop" in dockerfile and "httptools" in dockerfile

    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "shared_buffers=" in compose
    assert "random_page_cost=1.1" in compose
    assert "log_min_duration_statement=200" in compose
    assert "shm_size:" in compose

    nginx = (root / "deploy" / "webnovells.ru.conf").read_text(encoding="utf-8")
    assert "upstream app_backend" in nginx
    assert "keepalive 64;" in nginx
    assert "proxy_cache wn_images;" in nginx

    cd = (root / ".github" / "workflows" / "cd.yml").read_text(encoding="utf-8")
    assert "cache-from: type=gha" in cd


def test_wave4_frontend_lcp_content_visibility_and_nav_prefetch() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    prefetch = (root / "app/static/js/nav-prefetch.js").read_text(encoding="utf-8")
    assert "saveData" in prefetch
    assert 'el.rel = "prefetch"' in prefetch

    base = (root / "app/templates/base.html").read_text(encoding="utf-8")
    assert "js/nav-prefetch.js" in base

    css = (root / "app/static/css/app.css").read_text(encoding="utf-8")
    assert "content-visibility: auto;" in css

    for rel in (
        "app/templates/_catalog_cards.html",
        "app/templates/manga/_catalog_cards.html",
        "app/templates/anime/_catalog_cards.html",
        "app/templates/profile.html",
        "app/templates/home/_flow.html",
    ):
        tpl = (root / rel).read_text(encoding="utf-8")
        assert 'fetchpriority="high"' in tpl, rel
        assert 'decoding="async"' in tpl, rel


def test_wave4_service_worker_caches_proxied_posters_in_wn_images() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    sw = (root / "app/pwa/service-worker.js").read_text(encoding="utf-8")
    body = sw.split("async function offlineImage(request) {")[1].split("\n}")[0]
    assert "caches.open(OFFLINE_CACHE)" in body
    assert "caches.open(IMAGE_CACHE)" in body
    assert "storable(response)" in body
    assert "offline.put" not in body


def test_wave4_in_memory_cache_stats_and_admin_formatting() -> None:
    from app.admin_system import cache_rows
    from app.api import images as images_api
    from app.services import anime as anime_svc
    from app.services import manga as manga_svc
    from app.services import titles as titles_svc

    images_api.clear_view_cache()
    assert images_api._cache_get("https://aniliberty.top/poster.jpg") is None
    images_api._cache_put("https://aniliberty.top/poster.jpg", b"abc", "image/jpeg", 'W/"1"')
    assert images_api._cache_get("https://aniliberty.top/poster.jpg") is not None
    img_stats = images_api.view_cache_stats()
    assert img_stats["items"] == 1
    assert img_stats["hits"] == 1
    assert img_stats["misses"] == 1

    rows = cache_rows(
        [
            ("Постеры /images/view", img_stats),
            ("Метаданные Ранобэ", titles_svc.title_cache_stats()),
            ("Метаданные Манги", manga_svc.manga_cache_stats()),
            ("Каталог и релизы Аниме", anime_svc.anime_cache_stats()),
        ]
    )
    assert len(rows) == 4
    assert rows[0]["rate"] == "50%"
    assert "Б)" in rows[0]["items"]


def test_gzip_middleware_skips_binary_media_archives_and_range_responses() -> None:
    from fastapi import FastAPI
    from fastapi.responses import Response

    from app.gzip_middleware import TemplateSafeGZipMiddleware

    mini = FastAPI()
    mini.add_middleware(TemplateSafeGZipMiddleware, minimum_size=100, compresslevel=5)
    payload = b"A" * 4096

    @mini.get("/html")
    async def _html() -> Response:
        return Response(content=payload, media_type="text/html; charset=utf-8")

    @mini.get("/m3u8")
    async def _m3u8() -> Response:
        return Response(content=payload, media_type="application/vnd.apple.mpegurl")

    @mini.get("/webp")
    async def _webp() -> Response:
        return Response(content=payload, media_type="image/webp")

    @mini.get("/ts")
    async def _ts() -> Response:
        return Response(content=payload, media_type="video/mp2t")

    @mini.get("/cbz")
    async def _cbz() -> Response:
        return Response(content=payload, media_type="application/vnd.comicbook+zip")

    @mini.get("/partial")
    async def _partial() -> Response:
        return Response(
            content=payload,
            status_code=206,
            media_type="text/plain",
            headers={"Content-Range": "bytes 0-4095/8192"},
        )

    client = TestClient(mini)
    hdrs = {"Accept-Encoding": "gzip"}

    assert client.get("/html", headers=hdrs).headers.get("content-encoding") == "gzip"
    assert client.get("/m3u8", headers=hdrs).headers.get("content-encoding") == "gzip"

    for path in ("/webp", "/ts", "/cbz", "/partial"):
        resp = client.get(path, headers=hdrs)
        assert resp.headers.get("content-encoding") is None, path
        assert resp.content == payload


def test_db_pool_bounds_scale_down_for_multi_worker_deployments(monkeypatch) -> None:
    from app.config import get_settings
    from app.db.connection import _pool_bounds

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    monkeypatch.delenv("DB_POOL_MIN_SIZE", raising=False)
    monkeypatch.delenv("DB_POOL_MAX_SIZE", raising=False)
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    get_settings.cache_clear()
    try:
        assert _pool_bounds(get_settings()) == (4, 50)

        monkeypatch.setenv("WEB_CONCURRENCY", "4")
        assert _pool_bounds(get_settings()) == (2, 15)

        monkeypatch.setenv("DB_POOL_MIN_SIZE", "3")
        monkeypatch.setenv("DB_POOL_MAX_SIZE", "12")
        get_settings.cache_clear()
        assert _pool_bounds(get_settings()) == (3, 12)
    finally:
        get_settings.cache_clear()


async def test_run_migrations_acquires_and_releases_advisory_lock() -> None:
    from app.db import migrate

    executed: list[tuple[str, tuple[object, ...] | None]] = []

    class _FakeCursor:
        async def fetchall(self) -> list[dict[str, str]]:
            return [{"filename": p.name} for p in sorted(migrate._MIGRATIONS_DIR.glob("*.sql"))]

    class _FakeConn:
        async def execute(self, sql: str, params: tuple[object, ...] | None = None) -> _FakeCursor:
            executed.append((sql, params))
            return _FakeCursor()

    await migrate.run_migrations(_FakeConn())  # type: ignore[arg-type]

    assert executed[0] == ("SELECT pg_advisory_lock(%s)", (migrate._MIGRATION_LOCK_KEY,))
    assert executed[-1] == ("SELECT pg_advisory_unlock(%s)", (migrate._MIGRATION_LOCK_KEY,))


def test_multi_worker_jobs_split_and_nginx_hardening() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "max_connections=${PG_MAX_CONNECTIONS:-150}" in compose
    assert "WEB_CONCURRENCY: ${UVICORN_WORKERS:-4}" in compose
    assert "APP_ROLE: web" in compose
    assert "jobs:" in compose
    assert "APP_ROLE: jobs" in compose
    assert '"127.0.0.1:8001:8000"' in compose

    nginx = (root / "deploy" / "webnovells.ru.conf").read_text(encoding="utf-8")
    assert "upstream jobs_backend" in nginx
    assert "server 127.0.0.1:8001;" in nginx
    assert 'proxy_set_header Accept-Encoding "";' in nginx
    assert "location = /anime/hls/proxy" in nginx
    assert "proxy_buffering off;" in nginx
    assert "location = /catalog/suggest" in nginx
    assert "limit_req zone=wn_suggest" in nginx
    assert "location ^~ /downloads" in nginx
    assert "location ~ ^/(titles|manga)/[^/]+/download(/|$)" in nginx
    assert "location ^~ /admin" in nginx

    cd = (root / ".github" / "workflows" / "cd.yml").read_text(encoding="utf-8")
    assert "docker compose pull app jobs" in cd
