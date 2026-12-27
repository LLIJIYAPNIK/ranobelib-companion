"""End-to-end Postgres + ASGI tests for anime watch progress (migration 0035, PR 375)."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from aniliberty import Episode, Release, ReleaseName
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db.anime_progress import (
    get_episode_progress,
    list_release_progress,
    set_episode_watched,
    upsert_progress,
)
from app.db.migrate import run_migrations
from app.db.users import create_user
from app.main import app
from tests.auth_helpers import register
from tests.db_reset import fresh_connection, reset_app_database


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


async def test_db_anime_progress_upsert_sticky_watched_and_toggle() -> None:
    conn = await fresh_connection()
    try:
        await run_migrations(conn)
        user = await create_user(conn, "anime@example.com", "hashed-pw")

        first = await upsert_progress(
            conn,
            user_id=user.id,
            release_alias="sousou-no-frieren",
            episode_id="ep-1",
            episode_ordinal="1",
            position_seconds=420,
            duration_seconds=1440,
        )
        assert first.position_seconds == 420
        assert first.is_watched is False

        # Passing 90% auto-marks watched
        auto = await upsert_progress(
            conn,
            user_id=user.id,
            release_alias="sousou-no-frieren",
            episode_id="ep-1",
            episode_ordinal="1",
            position_seconds=1350,
            duration_seconds=1440,
        )
        assert auto.is_watched is True

        # Rewatching from 30s keeps watched sticky
        rewatch = await upsert_progress(
            conn,
            user_id=user.id,
            release_alias="sousou-no-frieren",
            episode_id="ep-1",
            episode_ordinal="1",
            position_seconds=30,
            duration_seconds=1440,
        )
        assert rewatch.position_seconds == 30
        assert rewatch.is_watched is True

        # Explicit unwatch clears watched and resets position
        cleared = await set_episode_watched(
            conn,
            user_id=user.id,
            release_alias="sousou-no-frieren",
            episode_id="ep-1",
            episode_ordinal="1",
            watched=False,
            duration_seconds=1440,
        )
        assert cleared.is_watched is False
        assert cleared.position_seconds == 0

        fetched = await get_episode_progress(conn, user.id, "sousou-no-frieren", "ep-1")
        assert fetched == cleared

        await upsert_progress(
            conn,
            user_id=user.id,
            release_alias="sousou-no-frieren",
            episode_id="ep-2",
            episode_ordinal="2",
            position_seconds=200,
            duration_seconds=1440,
        )
        rows = await list_release_progress(conn, user.id, "sousou-no-frieren")
        assert [r.episode_id for r in rows] == ["ep-2", "ep-1"]
    finally:
        await conn.close()


@pytest.fixture
def signed_in_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    reset_app_database(monkeypatch)
    get_settings.cache_clear()

    with TestClient(app) as test_client:
        register(test_client, "anime.watcher@example.com")
        yield test_client

    get_settings.cache_clear()


def test_anime_progress_end_to_end_save_and_resume(signed_in_client: TestClient) -> None:
    rel = _sample_release()
    r = signed_in_client.post(
        "/anime/sousou-no-frieren/progress",
        json={
            "episode_id": "ep-2",
            "episode_ordinal": "2",
            "position_seconds": 615,
            "duration_seconds": 1440,
        },
    )
    assert r.status_code == 200
    assert r.json()["position_seconds"] == 615

    with (
        patch("app.api.anime.get_release", AsyncMock(return_value=rel)),
        patch("app.api.anime.get_release_franchises", AsyncMock(return_value=[])),
    ):
        page = signed_in_client.get("/anime/sousou-no-frieren")

    assert page.status_code == 200
    assert 'data-episode-id="ep-2"' in page.text
    assert 'data-saved-position="615"' in page.text
