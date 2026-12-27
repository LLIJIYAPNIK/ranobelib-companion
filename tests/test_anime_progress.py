from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aniliberty import Episode, Release, ReleaseName
from fastapi import Request
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user, require_current_user
from app.db.anime_progress import AnimeEpisodeProgress, is_auto_watched
from app.db.connection import get_connection
from app.db.users import User
from app.main import app

ROOT = Path(__file__).resolve().parents[1]


def _fake_user() -> User:
    return User(
        id=7,
        email="viewer@example.com",
        password_hash="x",
        created_at="2026-01-01T00:00:00+00:00",
        nickname="Viewer",
    )


def _sample_release() -> Release:
    return Release(
        id=10297,
        alias="sousou-no-frieren",
        name=ReleaseName(main="Фрирен"),
        is_ongoing=False,
        is_in_production=False,
        is_blocked_by_geo=False,
        is_blocked_by_copyrights=False,
        added_in_users_favorites=10,
        added_in_planned_collection=1,
        added_in_watched_collection=2,
        added_in_watching_collection=3,
        added_in_postponed_collection=0,
        added_in_abandoned_collection=0,
        episodes=[
            Episode(
                id="ep-1",
                release_id=10297,
                ordinal=1,
                sort_order=1,
                duration=1440,
                hls_1080="https://cache.libria.fun/1.m3u8",
            ),
            Episode(
                id="ep-2",
                release_id=10297,
                ordinal=2,
                sort_order=2,
                duration=1440,
                hls_1080="https://cache.libria.fun/2.m3u8",
            ),
        ],
    )


def test_progress_percent_and_auto_watched_rules() -> None:
    p = AnimeEpisodeProgress(
        user_id=1,
        release_alias="a",
        episode_id="e1",
        episode_ordinal="1",
        position_seconds=720,
        duration_seconds=1440,
        is_watched=False,
        updated_at="2026-01-01T00:00:00+00:00",
    )
    assert p.progress_percent == 50

    watched = AnimeEpisodeProgress(
        user_id=1,
        release_alias="a",
        episode_id="e1",
        episode_ordinal="1",
        position_seconds=10,
        duration_seconds=1440,
        is_watched=True,
        updated_at="2026-01-01T00:00:00+00:00",
    )
    assert watched.progress_percent == 100
    assert is_auto_watched(1300, 1440) is True
    assert is_auto_watched(1000, 1440) is False
    assert is_auto_watched(30, 30) is False  # shorter than 60s


def test_progress_endpoints_require_authentication() -> None:
    client = TestClient(app, raise_server_exceptions=False)
    r1 = client.post(
        "/anime/sousou-no-frieren/progress",
        json={
            "episode_id": "ep-1",
            "episode_ordinal": "1",
            "position_seconds": 120,
            "duration_seconds": 1440,
        },
        follow_redirects=False,
    )
    assert r1.status_code == 303
    assert r1.headers["location"] == "/login"

    r2 = client.post(
        "/anime/sousou-no-frieren/episodes/ep-1/watched",
        json={"episode_ordinal": "1", "watched": True},
        follow_redirects=False,
    )
    assert r2.status_code == 303
    assert r2.headers["location"] == "/login"


def test_save_progress_and_toggle_watched_endpoints_with_auth() -> None:
    user = _fake_user()
    saved = AnimeEpisodeProgress(
        user_id=user.id,
        release_alias="sousou-no-frieren",
        episode_id="ep-1",
        episode_ordinal="1",
        position_seconds=360,
        duration_seconds=1440,
        is_watched=False,
        updated_at="2026-01-01T00:00:00+00:00",
    )
    toggled = AnimeEpisodeProgress(
        user_id=user.id,
        release_alias="sousou-no-frieren",
        episode_id="ep-1",
        episode_ordinal="1",
        position_seconds=1440,
        duration_seconds=1440,
        is_watched=True,
        updated_at="2026-01-01T00:01:00+00:00",
    )

    async def _fake_conn():
        yield object()

    app.dependency_overrides[require_current_user] = lambda: user
    def _fake_current_user(request: Request) -> User:
        request.state.current_user = user
        request.state.ban_notice = None
        return user

    app.dependency_overrides[get_current_user] = _fake_current_user
    app.dependency_overrides[get_connection] = _fake_conn
    try:
        client = TestClient(app, raise_server_exceptions=False)
        with patch("app.api.anime.upsert_progress", AsyncMock(return_value=saved)) as mock_upsert:
            r1 = client.post(
                "/anime/sousou-no-frieren/progress",
                json={
                    "episode_id": "ep-1",
                    "episode_ordinal": "1",
                    "position_seconds": 360,
                    "duration_seconds": 1440,
                },
            )
        assert r1.status_code == 200
        assert r1.json() == {
            "episode_id": "ep-1",
            "position_seconds": 360,
            "duration_seconds": 1440,
            "is_watched": False,
            "progress_percent": 25,
        }
        mock_upsert.assert_awaited_once()

        with patch(
            "app.api.anime.set_episode_watched", AsyncMock(return_value=toggled)
        ) as mock_watch:
            r2 = client.post(
                "/anime/sousou-no-frieren/episodes/ep-1/watched",
                json={"episode_ordinal": "1", "watched": True, "duration_seconds": 1440},
            )
        assert r2.status_code == 200
        assert r2.json() == {"episode_id": "ep-1", "is_watched": True, "progress_percent": 100}
        mock_watch.assert_awaited_once()
    finally:
        app.dependency_overrides.clear()


def test_release_page_resumes_latest_episode_for_signed_in_user_unless_explicit() -> None:
    user = _fake_user()
    rel = _sample_release()
    progress = [
        AnimeEpisodeProgress(
            user_id=user.id,
            release_alias="sousou-no-frieren",
            episode_id="ep-2",
            episode_ordinal="2",
            position_seconds=512,
            duration_seconds=1440,
            is_watched=False,
            updated_at="2026-01-02T00:00:00+00:00",
        ),
        AnimeEpisodeProgress(
            user_id=user.id,
            release_alias="sousou-no-frieren",
            episode_id="ep-1",
            episode_ordinal="1",
            position_seconds=1440,
            duration_seconds=1440,
            is_watched=True,
            updated_at="2026-01-01T00:00:00+00:00",
        ),
    ]

    @asynccontextmanager
    async def _fake_connection():
        yield object()

    def _fake_current_user(request: Request) -> User:
        request.state.current_user = user
        request.state.ban_notice = None
        return user

    app.dependency_overrides[get_current_user] = _fake_current_user
    try:
        client = TestClient(app, raise_server_exceptions=False)
        with (
            patch("app.api.anime.get_release", AsyncMock(return_value=rel)),
            patch("app.api.anime.get_release_franchises", AsyncMock(return_value=[])),
            patch("app.api.anime.connection", _fake_connection),
            patch("app.api.anime.list_release_progress", AsyncMock(return_value=progress)),
        ):
            resumed = client.get("/anime/sousou-no-frieren")
            explicit = client.get("/anime/sousou-no-frieren?episode=1")

        assert resumed.status_code == 200
        assert 'data-episode-id="ep-2"' in resumed.text
        assert 'data-saved-position="512"' in resumed.text
        assert 'data-authenticated="1"' in resumed.text
        assert "static/js/anime-progress.js" in resumed.text

        assert explicit.status_code == 200
        assert 'data-episode-id="ep-1"' in explicit.text
        assert 'data-is-watched="1"' in explicit.text
        assert 'data-explicit-episode="1"' in explicit.text
    finally:
        app.dependency_overrides.clear()


def test_anime_progress_script_contracts() -> None:
    js = (ROOT / "app/static/js/anime-progress.js").read_text(encoding="utf-8")
    assert "wn_anime_progress_v1" in js
    assert "navigator.sendBeacon" in js
    assert 'stage.addEventListener("ap:timeupdate"' in js
    assert 'stage.addEventListener("ap:ended"' in js
    assert "stage._animePlayer?.seekTo(" in js


async def test_db_progress_helpers_clamp_and_set_sticky_watched_sql() -> None:
    from app.db.anime_progress import set_episode_watched, upsert_progress

    sql_path = ROOT / "app/db/migrations/0035_anime_watch_progress.sql"
    ddl = sql_path.read_text(encoding="utf-8")
    assert "CREATE TABLE anime_watch_progress" in ddl
    assert "PRIMARY KEY (user_id, release_alias, episode_id)" in ddl

    executed: list[tuple[str, tuple[object, ...]]] = []

    class _FakeCursor:
        def __init__(self, row: dict[str, object]) -> None:
            self._row = row

        async def fetchone(self) -> dict[str, object]:
            return self._row

    class _FakeConn:
        def __init__(self) -> None:
            self.next_row: dict[str, object] = {}

        async def execute(self, sql: str, params: tuple[object, ...]) -> _FakeCursor:
            executed.append((sql, params))
            return _FakeCursor(self.next_row)

    conn = _FakeConn()
    conn.next_row = {
        "user_id": 7,
        "release_alias": "frieren",
        "episode_id": "ep-1",
        "episode_ordinal": "1",
        "position_seconds": 1440,
        "duration_seconds": 1440,
        "is_watched": True,
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    res = await upsert_progress(
        conn,  # type: ignore[arg-type]
        user_id=7,
        release_alias="frieren",
        episode_id="ep-1",
        episode_ordinal="1",
        position_seconds=9999,  # clamped to duration_seconds
        duration_seconds=1440,
    )
    assert res.is_watched is True
    assert executed[-1][1][4] == 1440  # clamped pos
    assert executed[-1][1][6] is True  # auto-watched
    assert "anime_watch_progress.is_watched OR EXCLUDED.is_watched" in executed[-1][0]

    conn.next_row = {**conn.next_row, "position_seconds": 0, "is_watched": False}
    unwatched = await set_episode_watched(
        conn,  # type: ignore[arg-type]
        user_id=7,
        release_alias="frieren",
        episode_id="ep-1",
        episode_ordinal="1",
        watched=False,
        duration_seconds=1440,
    )
    assert unwatched.is_watched is False
    assert executed[-1][1][4] == 0
    assert executed[-1][1][6] is False
