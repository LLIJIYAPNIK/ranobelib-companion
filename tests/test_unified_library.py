from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import Request
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from app.db.anime_library import AnimeLibraryEntry
from app.db.anime_progress import AnimeReleaseProgressSummary
from app.db.library import LibraryEntry
from app.db.manga_progress import MangaLibraryEntry
from app.main import app


def _fake_user() -> SimpleNamespace:
    return SimpleNamespace(
        id=42,
        email="reader@example.com",
        nickname="Reader",
        is_email_verified=True,
        notifications_enabled=False,
        do_not_disturb=False,
        timezone="Europe/Moscow",
        avatar_path=None,
    )


class _FakeConn:
    """Minimal object with ``execute`` marker so unified_library doesn't short-circuit."""

    async def execute(self, *_args, **_kwargs):
        raise AssertionError("DB helpers should be mocked in unit tests")


def test_unified_library_renders_ranobe_manga_and_anime_together() -> None:
    user = _fake_user()
    ranobe_item = {
        "entry": LibraryEntry(
            id=1,
            user_id=42,
            slug_url="1--ranobe",
            added_at="2026-01-01T00:00:00+00:00",
            default_translation_index=None,
            last_read_volume="1",
            last_read_number="5",
            last_read_at="2026-01-02T10:00:00+00:00",
            last_read_paragraph=None,
            last_read_paragraph_total=None,
        ),
        "name": "Тестовое Ранобэ",
        "cover_url": "https://cdn.example/ranobe.jpg",
        "progress_percent": 30,
    }
    manga_entry = MangaLibraryEntry(
        user_id=42,
        slug_url="3595--kimetsu-no-yaiba",
        added_at="2026-01-01T00:00:00+00:00",
        in_library=True,
        last_read_volume="1",
        last_read_number="3",
        last_read_page=12,
        last_read_page_total=20,
        last_read_at="2026-01-03T10:00:00+00:00",
    )
    anime_entry = AnimeLibraryEntry(
        user_id=42,
        release_alias="sousou-no-frieren",
        added_at="2026-01-01T00:00:00+00:00",
        in_library=True,
    )
    anime_summary = {
        "sousou-no-frieren": AnimeReleaseProgressSummary(
            release_alias="sousou-no-frieren",
            last_episode_id="ep-4",
            last_episode_ordinal="4",
            last_position_seconds=600,
            last_duration_seconds=1440,
            last_is_watched=False,
            last_updated_at="2026-01-04T10:00:00+00:00",
            watched_episodes=3,
        )
    }

    @asynccontextmanager
    async def _fake_conn():
        yield _FakeConn()

    def _fake_current_user(request: Request):
        request.state.current_user = user
        request.state.ban_notice = None
        return user

    app.dependency_overrides[get_current_user] = _fake_current_user
    try:
        client = TestClient(app, raise_server_exceptions=True)
        with (
            patch("app.api.library.connection", _fake_conn),
            patch("app.api.library.library_items_for_user", AsyncMock(return_value=[ranobe_item])),
            patch("app.api.library.list_user_titles", AsyncMock(return_value=[])),
            patch("app.api.library.book_focus", AsyncMock(return_value=None)),
            patch(
                "app.services.unified_library.list_manga_library",
                AsyncMock(return_value=[manga_entry]),
            ),
            patch(
                "app.services.unified_library.count_read_chapters_by_slug",
                AsyncMock(return_value={"3595--kimetsu-no-yaiba": 2}),
            ),
            patch(
                "app.services.unified_library.get_manga_info_and_toc",
                AsyncMock(side_effect=RuntimeError("offline")),
            ),
            patch(
                "app.services.unified_library.list_anime_library",
                AsyncMock(return_value=[anime_entry]),
            ),
            patch(
                "app.services.unified_library.list_user_anime_progress_summaries",
                AsyncMock(return_value=anime_summary),
            ),
            patch(
                "app.services.unified_library.get_release",
                AsyncMock(side_effect=RuntimeError("offline")),
            ),
        ):
            res = client.get("/library")

        assert res.status_code == 200
        html = res.text
        assert 'data-role="library-kind-tabs"' in html
        assert 'data-media-kind="ranobe"' in html
        assert 'data-media-kind="manga"' in html
        assert 'data-media-kind="anime"' in html
        assert "/manga/3595--kimetsu-no-yaiba/chapters/1/3?page=12" in html
        assert "/anime/sousou-no-frieren?episode=4" in html
        assert 'data-remove-url="/manga/3595--kimetsu-no-yaiba/library"' in html
        assert 'data-remove-url="/anime/sousou-no-frieren/library"' in html
    finally:
        app.dependency_overrides.clear()


def test_continue_redirects_to_latest_across_ranobe_manga_and_anime() -> None:
    user = _fake_user()
    ranobe_entry = LibraryEntry(
        id=1,
        user_id=42,
        slug_url="1--ranobe",
        added_at="2026-01-01T00:00:00+00:00",
        default_translation_index=None,
        last_read_volume="1",
        last_read_number="2",
        last_read_at="2026-01-02T10:00:00+00:00",
        last_read_paragraph=None,
        last_read_paragraph_total=None,
    )
    manga_entry = MangaLibraryEntry(
        user_id=42,
        slug_url="8748--bisque",
        added_at="2026-01-01T00:00:00+00:00",
        in_library=True,
        last_read_volume="1",
        last_read_number="4",
        last_read_page=7,
        last_read_page_total=20,
        last_read_at="2026-01-05T10:00:00+00:00",
    )
    anime_summary = {
        "frieren": AnimeReleaseProgressSummary(
            release_alias="frieren",
            last_episode_id="ep-3",
            last_episode_ordinal="3",
            last_position_seconds=200,
            last_duration_seconds=1440,
            last_is_watched=False,
            last_updated_at="2026-01-04T10:00:00+00:00",
            watched_episodes=2,
        )
    }

    @asynccontextmanager
    async def _fake_conn():
        yield _FakeConn()

    def _fake_current_user(request: Request):
        request.state.current_user = user
        request.state.ban_notice = None
        return user

    app.dependency_overrides[get_current_user] = _fake_current_user
    try:
        client = TestClient(app, raise_server_exceptions=True)
        with (
            patch("app.api.home.connection", _fake_conn),
            patch("app.api.home.list_entries", AsyncMock(return_value=[ranobe_entry])),
            patch(
                "app.services.unified_library.list_manga_reading_entries",
                AsyncMock(return_value=[manga_entry]),
            ),
            patch(
                "app.services.unified_library.list_user_anime_progress_summaries",
                AsyncMock(return_value=anime_summary),
            ),
        ):
            res = client.get("/continue", follow_redirects=False)

        assert res.status_code == 302
        assert res.headers["location"] == "/manga/8748--bisque/chapters/1/4?page=7"
    finally:
        app.dependency_overrides.clear()
