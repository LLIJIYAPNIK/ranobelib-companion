"""End-to-end Postgres tests for unified Ranobe + Manga + Anime profile & activity."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import app.api.activity as activity_api
import app.jobs.store as job_store
from app.config import get_settings
from app.db.activity import (
    active_seconds_by_media_kind,
    daily_title_activity,
    hourly_reading_seconds,
    record_chapter_read,
    record_episode_watch,
    record_heartbeat,
)
from app.db.anime_comments import count_anime_comments_by_user, create_anime_comment
from app.db.anime_library import set_anime_in_library
from app.db.anime_progress import upsert_progress
from app.db.comments import create_comment
from app.db.connection import connection
from app.db.friendships import accept_request, send_request
from app.db.manga_comments import count_manga_comments_by_user, create_manga_comment
from app.db.manga_progress import record_manga_progress, set_in_library
from app.db.migrate import run_migrations
from app.db.users import get_user_by_email, update_privacy_settings
from tests.auth_helpers import register
from tests.db_reset import fresh_connection, reset_app_database


async def test_migration_0041_backfills_manga_and_anime_progress() -> None:
    conn = await fresh_connection()
    migrations_dir = Path("app/db/migrations")
    await conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename TEXT PRIMARY KEY)")
    for path in sorted(migrations_dir.glob("*.sql")):
        if path.name.startswith("0041_"):
            continue
        await conn.execute(path.read_text(encoding="utf-8"))
        await conn.execute("INSERT INTO schema_migrations (filename) VALUES (%s)", (path.name,))

    now = datetime.now(UTC).isoformat()
    await conn.execute(
        "INSERT INTO users (id, email, password_hash, created_at) "
        "VALUES (1, 'alice@example.com', 'hash', %s)",
        (now,),
    )
    await record_manga_progress(
        conn, user_id=1, slug_url="2--berserk", volume="1", number="5", page=20, total_pages=20
    )
    await upsert_progress(
        conn,
        user_id=1,
        release_alias="frieren",
        episode_id="ep-1",
        episode_ordinal="1",
        position_seconds=1400,
        duration_seconds=1440,
        is_watched=True,
    )
    await upsert_progress(
        conn,
        user_id=1,
        release_alias="frieren",
        episode_id="ep-2",
        episode_ordinal="2",
        position_seconds=5,
        duration_seconds=1440,
        is_watched=False,
    )

    await run_migrations(conn)

    today = datetime.now(UTC).date()
    all_days = await daily_title_activity(conn, 1, today, today)
    entries = {(e.media_kind, e.slug_url): e for e in all_days.get(today.isoformat(), [])}
    assert ("manga", "2--berserk") in entries
    assert entries[("manga", "2--berserk")].chapters == 1
    assert ("anime", "frieren") in entries
    assert entries[("anime", "frieren")].chapters == 1
    assert entries[("anime", "frieren")].seconds == 1445

    by_kind = await active_seconds_by_media_kind(conn, 1)
    assert by_kind["anime"] == 1445
    assert by_kind["ranobe"] == 0
    await conn.close()


async def test_db_activity_filters_by_media_kind_and_dedups_episode_watch() -> None:
    conn = await fresh_connection()
    await run_migrations(conn)
    now = datetime.now(UTC).isoformat()
    await conn.execute(
        "INSERT INTO users (id, email, password_hash, created_at) "
        "VALUES (1, 'alice@example.com', 'hash', %s)",
        (now,),
    )

    await record_chapter_read(conn, 1, "1--novel", "1", "1", media_kind="ranobe")
    await record_chapter_read(conn, 1, "2--berserk", "1", "2", media_kind="manga")
    await record_episode_watch(conn, 1, "frieren", "1", event_id="ep:frieren:e1:2026-10-31")
    await record_episode_watch(conn, 1, "frieren", "1", event_id="ep:frieren:e1:2026-10-31")
    await record_heartbeat(conn, 1, "1--novel", 60, media_kind="ranobe")
    await record_heartbeat(conn, 1, "2--berserk", 120, media_kind="manga")
    await record_heartbeat(conn, 1, "frieren", 600, media_kind="anime")

    today = datetime.now(UTC).date()
    anime_days = await daily_title_activity(conn, 1, today, today, media_kind="anime")
    assert len(anime_days[today.isoformat()]) == 1
    assert anime_days[today.isoformat()][0].slug_url == "frieren"
    assert anime_days[today.isoformat()][0].chapters == 1
    assert anime_days[today.isoformat()][0].seconds == 600

    by_kind = await active_seconds_by_media_kind(conn, 1)
    assert by_kind == {"ranobe": 60, "manga": 120, "anime": 600}

    manga_hours = await hourly_reading_seconds(conn, 1, today, today, media_kind="manga")
    assert sum(manga_hours) == 120
    await conn.close()


async def test_manga_and_anime_comment_counters_respect_hidden_and_deleted() -> None:
    conn = await fresh_connection()
    await run_migrations(conn)
    now = datetime.now(UTC).isoformat()
    await conn.execute(
        "INSERT INTO users (id, email, password_hash, created_at) "
        "VALUES (1, 'alice@example.com', 'hash', %s)",
        (now,),
    )
    m1 = await create_manga_comment(
        conn, user_id=1, slug_url="2--berserk", volume="1", number="1", body="Great art"
    )
    a1 = await create_anime_comment(
        conn, user_id=1, release_alias="frieren", episode_id="ep-1", body="Great OST"
    )
    await conn.execute("UPDATE manga_comments SET hidden_at = %s WHERE id = %s", (now, m1.id))
    assert await count_manga_comments_by_user(conn, 1, include_hidden=False) == 0
    assert await count_manga_comments_by_user(conn, 1, include_hidden=True) == 1
    assert await count_anime_comments_by_user(conn, 1, include_hidden=False) == 1
    assert a1.id > 0
    await conn.close()


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    monkeypatch.setenv("AVATAR_DIR", str(tmp_path / "avatars"))
    reset_app_database(monkeypatch)
    get_settings.cache_clear()
    monkeypatch.setattr(job_store, "_jobs", {})
    monkeypatch.setattr(activity_api, "popular_titles", _no_popular)

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client

    get_settings.cache_clear()


async def _no_popular(limit: int = 12) -> list:
    return []


async def _user_id(email: str) -> int:
    async with connection() as conn:
        user = await get_user_by_email(conn, email)
    assert user is not None
    return user.id


def _fake_manga_title(slug_url: str = "2--berserk", name: str = "Берсерк") -> SimpleNamespace:
    return SimpleNamespace(
        slug_url=slug_url,
        rus_name=name,
        name=name,
        summary="",
        status=SimpleNamespace(label="Онгоинг"),
        cover=SimpleNamespace(default="https://img/berserk.jpg", md=None, thumbnail=None),
    )


def _fake_anime_release(alias: str = "frieren", name: str = "Фрирен") -> SimpleNamespace:
    return SimpleNamespace(
        alias=alias,
        name=SimpleNamespace(main=name, english="Frieren"),
        poster=SimpleNamespace(
            src_url="https://img/frieren.jpg",
            optimized=None,
            preview_url=None,
            thumbnail_url=None,
        ),
        description="",
        is_ongoing=False,
        episodes_total=28,
        episodes=[SimpleNamespace(id="ep-1", sort_order=1, ordinal=1)],
    )


def _stat(html: str, label: str) -> str:
    stats = html.split('<dl class="pf-stats">')[1].split("</dl>")[0]
    marker = f'<dt class="pf-stats__label">{label}</dt>'
    assert marker in stats, label
    after = stats.split(marker)[1]
    return after.split('<dd class="pf-stats__value hm-num">')[1].split("</dd>")[0]


async def test_heartbeat_and_anime_progress_record_media_kind_events(client: TestClient) -> None:
    register(client, "alice@example.com")
    alice_id = await _user_id("alice@example.com")

    r1 = client.post(
        "/activity/heartbeat",
        data={"slug_url": "2--berserk", "media_kind": "manga", "seconds": "30"},
    )
    r2 = client.post(
        "/activity/heartbeat",
        data={"slug_url": "frieren", "media_kind": "anime", "seconds": "60"},
    )
    assert r1.status_code == 204
    assert r2.status_code == 204

    p_short = client.post(
        "/anime/frieren/progress",
        json={
            "episode_id": "ep-1",
            "episode_ordinal": "1",
            "position_seconds": 10,
            "duration_seconds": 1440,
            "is_watched": False,
        },
    )
    assert p_short.status_code == 200

    for pos in (20, 45, 90):
        resp = client.post(
            "/anime/frieren/progress",
            json={
                "episode_id": "ep-1",
                "episode_ordinal": "1",
                "position_seconds": pos,
                "duration_seconds": 1440,
                "is_watched": False,
            },
        )
        assert resp.status_code == 200

    async with connection() as conn:
        today = datetime.now(UTC).date()
        days = await daily_title_activity(conn, alice_id, today, today)
        by_key = {(e.media_kind, e.slug_url): e for e in days[today.isoformat()]}
        assert by_key[("manga", "2--berserk")].seconds == 30
        assert by_key[("anime", "frieren")].seconds == 60
        assert by_key[("anime", "frieren")].chapters == 1


async def test_profile_unifies_stats_hero_calendar_library_and_friends(
    client: TestClient,
) -> None:
    register(client, "alice@example.com")
    alice_id = await _user_id("alice@example.com")
    register(client, "bob@example.com")
    bob_id = await _user_id("bob@example.com")

    async with connection() as conn:
        await send_request(conn, alice_id, bob_id)
        await accept_request(conn, bob_id, alice_id)
        await upsert_progress(
            conn,
            user_id=bob_id,
            release_alias="frieren",
            episode_id="ep-1",
            episode_ordinal="1",
            position_seconds=600,
            duration_seconds=1440,
            is_watched=False,
        )
        await set_in_library(conn, alice_id, "2--berserk", in_library=True)
        await set_anime_in_library(conn, alice_id, "frieren", in_library=True)
        await record_manga_progress(
            conn,
            user_id=alice_id,
            slug_url="2--berserk",
            volume="1",
            number="5",
            page=12,
            total_pages=20,
        )
        await upsert_progress(
            conn,
            user_id=alice_id,
            release_alias="frieren",
            episode_id="ep-1",
            episode_ordinal="1",
            position_seconds=900,
            duration_seconds=1440,
            is_watched=False,
        )
        await record_chapter_read(conn, alice_id, "2--berserk", "1", "5", media_kind="manga")
        await record_episode_watch(conn, alice_id, "frieren", "1", event_id="ep:frieren:ep-1:t")
        await record_heartbeat(conn, alice_id, "2--berserk", 1200, media_kind="manga")
        await record_heartbeat(conn, alice_id, "frieren", 2400, media_kind="anime")
        await create_comment(conn, alice_id, "1--novel", "1", "1", "", 0, "ranobe comment")
        await create_manga_comment(
            conn,
            user_id=alice_id,
            slug_url="2--berserk",
            volume="1",
            number="5",
            body="manga comment",
        )
        await create_anime_comment(
            conn, user_id=alice_id, release_alias="frieren", episode_id="ep-1", body="anime comment"
        )

    fake_manga = _fake_manga_title()
    fake_anime = _fake_anime_release()

    with (
        patch("app.services.unified_library.get_manga_info_and_toc", return_value=(fake_manga, [])),
        patch("app.services.unified_library.get_manga_info", return_value=fake_manga),
        patch("app.services.unified_library.get_release", return_value=fake_anime),
        patch("app.api.activity.get_manga_info", return_value=fake_manga),
        patch("app.api.activity.get_release", return_value=fake_anime),
    ):
        pub = client.get(f"/profile/{alice_id}")
        assert pub.status_code == 200
        assert _stat(pub.text, "за год") == "1 ч 0 мин"
        assert _stat(pub.text, "тайтла") == "2"
        assert _stat(pub.text, "комментария") == "3"
        assert 'data-role="profile-time-breakdown"' in pub.text
        assert "Смотрит сейчас" in pub.text
        assert "Фрирен" in pub.text
        assert "Серия 1" in pub.text
        assert "1 глава" in pub.text
        assert "1 серия" in pub.text
        assert 'href="/manga/2--berserk"' in pub.text
        assert 'href="/anime/frieren"' in pub.text
        assert "Смотрит «Фрирен»" in pub.text

        anime_only = client.get(f"/profile/{alice_id}?kind=anime")
        assert anime_only.status_code == 200
        assert "1 серия" in anime_only.text
        assert "40 мин" in anime_only.text
        days_html = anime_only.text.split('data-role="activity-days"')[1].split("</section>")[0]
        assert "Берсерк" not in days_html

        lib_manga = client.get(f"/profile/{alice_id}?lib_kind=manga")
        assert lib_manga.status_code == 200
        lib_grid = lib_manga.text.split('data-role="profile-library"')[1].split("</ul>")[0]
        assert "Берсерк" in lib_grid
        assert "Фрирен" not in lib_grid

        async with connection() as conn:
            await update_privacy_settings(
                conn,
                alice_id,
                show_currently_reading=False,
                show_library=False,
                show_friends=True,
                show_friends_activity_home=True,
            )
        hidden = client.get(f"/profile/{alice_id}")
        assert "Смотрит сейчас" not in hidden.text
        assert 'data-role="profile-library"' not in hidden.text
        assert _stat(hidden.text, "тайтлов") == "0"

        act = client.get("/activity?kind=anime")
        assert act.status_code == 200
        assert 'data-role="calendar-kind-tabs"' in act.text
