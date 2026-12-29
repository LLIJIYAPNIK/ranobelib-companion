"""Unit & mocked-DB ASGI tests for unified Ranobe + Manga + Anime profile and activity."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import Request
from fastapi.testclient import TestClient

from app.api.activity import (
    _add_months,
    _day_reading,
    _month_calendar,
    _month_reading,
    _reading_hours,
    media_href,
    parse_media_kind,
)
from app.auth.dependencies import get_current_user, require_current_user
from app.db.activity import ChapterReadCount, ChapterReadEvent, TitleDay
from app.db.anime_library import AnimeLibraryEntry
from app.db.anime_progress import AnimeEpisodeProgress, AnimeReleaseProgressSummary
from app.db.connection import get_connection
from app.db.friendships import FriendEntry, FriendUser
from app.db.manga_progress import MangaLibraryEntry
from app.main import app

TODAY = date(2026, 10, 31)
OCTOBER = date(2026, 10, 1)
FIRST = _add_months(OCTOBER, -11)


class _FakeConn:
    async def execute(self, *_args, **_kwargs):
        raise AssertionError("DB helper should be mocked in unit tests")


def _fake_user(*, user_id: int = 1, show_reading: bool = True, show_library: bool = True):
    return SimpleNamespace(
        id=user_id,
        email="alice@example.com",
        nickname="Alice",
        bio="Люблю ранобэ, мангу и аниме",
        avatar_path=None,
        created_at="2026-01-01T00:00:00+00:00",
        is_email_verified=True,
        notifications_enabled=False,
        do_not_disturb=False,
        timezone="UTC",
        show_currently_reading=show_reading,
        show_library=show_library,
        show_friends=True,
        show_friends_activity_home=True,
    )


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


# --- 1. Pure calendar & formatting tests ---------------------------------------------


def test_parse_media_kind_and_hrefs() -> None:
    assert parse_media_kind("ranobe") == "ranobe"
    assert parse_media_kind("manga") == "manga"
    assert parse_media_kind("anime") == "anime"
    assert parse_media_kind("all") is None
    assert parse_media_kind("unknown") is None
    assert media_href("ranobe", "1--novel") == "/titles/1--novel"
    assert media_href("manga", "2--berserk") == "/manga/2--berserk"
    assert media_href("anime", "solo-leveling") == "/anime/solo-leveling"


def test_month_calendar_formats_chapters_and_episodes_in_cell_labels() -> None:
    end = date(2026, 10, 31)
    days = {
        "2026-10-05": [TitleDay("solo-leveling", 2, 2400, media_kind="anime")],
        "2026-10-06": [
            TitleDay("1--novel", 3, 1200, media_kind="ranobe"),
            TitleDay("2--manga", 2, 600, media_kind="manga"),
            TitleDay("frieren", 1, 1500, media_kind="anime"),
        ],
    }
    cal = _month_calendar(OCTOBER, end, days, TODAY, FIRST)
    cells = {c.day.day: c for week in cal.weeks for c in week if c.day}

    assert cells[5].label == "5 октября: 2 серии, 40 мин"
    assert cells[5].level == 2
    assert cells[6].label == "6 октября: 5 глав, 1 серия, 55 мин"
    assert cells[6].level == 3


async def test_month_reading_separates_formats_and_builds_unit_labels() -> None:
    class _FakeLookup:
        async def get_media(self, media_kind: str, slug_url: str) -> tuple[str, str | None]:
            return f"{media_kind}:{slug_url}", f"https://img/{media_kind}.jpg"

    month = {
        "2026-10-02": [
            TitleDay("same-slug", 4, 1800, media_kind="manga"),
            TitleDay("same-slug", 2, 2700, media_kind="anime"),
        ],
    }
    summary = await _month_reading(OCTOBER, month, _FakeLookup(), TODAY)

    assert summary.chapters == 4
    assert summary.episodes == 2
    assert summary.time_label == "1 ч 15 мин"
    assert len(summary.titles) == 2
    assert summary.titles[0].media_kind == "anime"
    assert summary.titles[0].href == "/anime/same-slug"
    assert summary.titles[0].unit_label == "2 серии"
    assert summary.titles[1].media_kind == "manga"
    assert summary.titles[1].href == "/manga/same-slug"
    assert summary.titles[1].unit_label == "4 главы"


async def test_day_reading_continue_cta_for_anime_and_manga() -> None:
    class _FakeLookup:
        async def get_media(self, media_kind: str, slug_url: str) -> tuple[str, str | None]:
            return slug_url.upper(), None

    anime_day = await _day_reading(
        TODAY,
        [TitleDay("frieren", 2, 2700, media_kind="anime")],
        _FakeLookup(),
        TODAY,
        [
            ChapterReadEvent(
                "frieren", None, "7", "2026-10-31T10:00:00+00:00", "anime", "episode_watch"
            )
        ],
        "UTC",
    )
    assert anime_day.continue_label == "Смотреть дальше"
    assert anime_day.continue_sub == "Серия 7"
    assert anime_day.continue_href == "/anime/frieren?episode=7"
    assert anime_day.episodes == 2
    assert anime_day.chapters == 0

    manga_day = await _day_reading(
        TODAY,
        [TitleDay("2--berserk", 1, 600, media_kind="manga")],
        _FakeLookup(),
        TODAY,
        [
            ChapterReadEvent(
                "2--berserk", "3", "42", "2026-10-31T11:00:00+00:00", "manga", "chapter_read"
            )
        ],
        "UTC",
    )
    assert manga_day.continue_label == "Читать дальше"
    assert manga_day.continue_sub == "Глава 42"
    assert manga_day.continue_href == "/manga/2--berserk/chapters/3/42"
    assert manga_day.chapters == 1
    assert manga_day.episodes == 0


def test_reading_hours_separates_chapters_and_episodes() -> None:
    days = {
        "2026-10-01": [
            TitleDay("1--novel", 3, 900, media_kind="ranobe"),
            TitleDay("frieren", 2, 2700, media_kind="anime"),
        ]
    }
    hours = [0] * 24
    hours[20] = 3600
    result = _reading_hours(days, hours)
    assert result.chapters == 3
    assert result.episodes == 2
    assert result.time_label == "1 ч 0 мин"


# --- 2. Mocked-DB ASGI route tests (/activity/heartbeat, /anime/progress, /profile, /activity) --


def test_heartbeat_route_accepts_media_kind_for_manga_and_anime() -> None:
    user = _fake_user()
    recorded: list[tuple[int, str, int, str]] = []

    async def _fake_record(
        conn, user_id, slug_url, seconds, event_id=None, created_at=None, *, media_kind="ranobe"
    ):
        recorded.append((user_id, slug_url, seconds, media_kind))

    async def _fake_dep_conn():
        yield _FakeConn()

    app.dependency_overrides[require_current_user] = lambda: user
    app.dependency_overrides[get_connection] = _fake_dep_conn
    try:
        client = TestClient(app, raise_server_exceptions=True)
        with patch("app.api.activity.record_heartbeat", side_effect=_fake_record):
            r_manga = client.post(
                "/activity/heartbeat",
                data={"slug_url": "2--berserk", "media_kind": "manga", "seconds": "30"},
            )
            r_anime = client.post(
                "/activity/heartbeat",
                data={"slug_url": "frieren", "media_kind": "anime", "seconds": "45"},
            )
            r_bad = client.post(
                "/activity/heartbeat",
                data={"slug_url": "frieren", "media_kind": "podcast", "seconds": "30"},
            )
        assert r_manga.status_code == 204
        assert r_anime.status_code == 204
        assert r_bad.status_code == 422
        assert recorded == [
            (1, "2--berserk", 30, "manga"),
            (1, "frieren", 45, "anime"),
        ]
    finally:
        app.dependency_overrides.clear()


def test_anime_progress_records_episode_watch_only_after_threshold_or_watched() -> None:
    user = _fake_user()
    watch_calls: list[tuple[str, str, str | None]] = []

    async def _fake_watch(conn, user_id, alias, ordinal, *, event_id=None, created_at=None):
        watch_calls.append((alias, ordinal, event_id))

    async def _fake_upsert(
        conn,
        *,
        user_id,
        release_alias,
        episode_id,
        episode_ordinal,
        position_seconds,
        duration_seconds,
        is_watched=False,
    ):
        return AnimeEpisodeProgress(
            user_id=user_id,
            release_alias=release_alias,
            episode_id=episode_id,
            episode_ordinal=episode_ordinal,
            position_seconds=position_seconds,
            duration_seconds=duration_seconds,
            is_watched=is_watched,
            updated_at="2026-10-31T12:00:00+00:00",
        )

    async def _fake_dep_conn():
        yield _FakeConn()

    app.dependency_overrides[require_current_user] = lambda: user
    app.dependency_overrides[get_connection] = _fake_dep_conn
    try:
        client = TestClient(app, raise_server_exceptions=True)
        with (
            patch("app.api.anime.upsert_progress", side_effect=_fake_upsert),
            patch("app.api.anime.record_episode_watch", side_effect=_fake_watch),
        ):
            r_short = client.post(
                "/anime/frieren/progress",
                json={
                    "episode_id": "ep-1",
                    "episode_ordinal": "1",
                    "position_seconds": 8,
                    "duration_seconds": 1440,
                    "is_watched": False,
                },
            )
            r_started = client.post(
                "/anime/frieren/progress",
                json={
                    "episode_id": "ep-1",
                    "episode_ordinal": "1",
                    "position_seconds": 25,
                    "duration_seconds": 1440,
                    "is_watched": False,
                },
            )
        assert r_short.status_code == 200
        assert r_started.status_code == 200
        assert len(watch_calls) == 1
        assert watch_calls[0][0] == "frieren"
        assert watch_calls[0][1] == "1"
        assert watch_calls[0][2] and watch_calls[0][2].startswith("ep:frieren:ep-1:")
    finally:
        app.dependency_overrides.clear()


def test_profile_renders_unified_stats_anime_hero_calendar_library_and_friends() -> None:
    user = _fake_user()
    bob = _fake_user(user_id=2)
    bob.nickname = "Bob"
    fake_manga = _fake_manga_title()
    fake_anime = _fake_anime_release()
    today_iso = date.today().isoformat()

    manga_entry = MangaLibraryEntry(
        user_id=1,
        slug_url="2--berserk",
        added_at="2026-10-01T00:00:00+00:00",
        in_library=True,
        last_read_volume="1",
        last_read_number="5",
        last_read_page=12,
        last_read_page_total=20,
        last_read_at="2026-10-20T10:00:00+00:00",
    )
    anime_entry = AnimeLibraryEntry(
        user_id=1,
        release_alias="frieren",
        added_at="2026-10-02T00:00:00+00:00",
        in_library=True,
    )
    anime_summary = {
        "frieren": AnimeReleaseProgressSummary(
            release_alias="frieren",
            last_episode_id="ep-1",
            last_episode_ordinal="1",
            last_position_seconds=900,
            last_duration_seconds=1440,
            last_is_watched=False,
            last_updated_at="2026-10-25T18:00:00+00:00",
            watched_episodes=1,
        )
    }
    friend_entry = FriendEntry(
        friendship_id=10,
        user=FriendUser(
            id=2,
            display_name="Bob",
            avatar_url=None,
            avatar_initials="BO",
        ),
        since="2026-01-01T00:00:00+00:00",
    )

    @asynccontextmanager
    async def _fake_conn():
        yield _FakeConn()

    def _fake_current_user(request: Request):
        request.state.current_user = user
        request.state.ban_notice = None
        return user

    async def _fake_daily_title_activity(conn, uid, start, end, tz="UTC", *, media_kind=None):
        all_entries = [
            TitleDay("2--berserk", 2, 1200, media_kind="manga"),
            TitleDay("frieren", 1, 2400, media_kind="anime"),
        ]
        filtered = [e for e in all_entries if media_kind is None or e.media_kind == media_kind]
        return {today_iso: filtered} if filtered else {}

    app.dependency_overrides[get_current_user] = _fake_current_user
    try:
        client = TestClient(app, raise_server_exceptions=True)
        with (
            patch("app.api.profile.connection", _fake_conn),
            patch("app.api.profile.library_items_for_user", AsyncMock(return_value=[])),
            patch(
                "app.services.unified_library.list_manga_library",
                AsyncMock(return_value=[manga_entry]),
            ),
            patch(
                "app.services.unified_library.list_manga_reading_entries",
                AsyncMock(return_value=[manga_entry]),
            ),
            patch(
                "app.services.unified_library.count_read_chapters_by_slug",
                AsyncMock(return_value={}),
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
                "app.services.unified_library.get_manga_info_and_toc",
                AsyncMock(return_value=(fake_manga, [])),
            ),
            patch("app.services.unified_library.get_release", AsyncMock(return_value=fake_anime)),
            patch("app.api.activity.get_manga_info", AsyncMock(return_value=fake_manga)),
            patch("app.api.activity.get_release", AsyncMock(return_value=fake_anime)),
            patch("app.api.activity.daily_title_activity", side_effect=_fake_daily_title_activity),
            patch("app.api.profile.list_friends", AsyncMock(return_value=[friend_entry])),
            patch("app.api.profile.list_published_titles_by_user", AsyncMock(return_value=[])),
            patch("app.api.profile.count_comments_by_user", AsyncMock(return_value=1)),
            patch("app.api.profile.count_manga_comments_by_user", AsyncMock(return_value=2)),
            patch("app.api.profile.count_anime_comments_by_user", AsyncMock(return_value=3)),
            patch(
                "app.api.profile.active_seconds_by_media_kind",
                AsyncMock(return_value={"ranobe": 0, "manga": 1200, "anime": 2400}),
            ),
            patch(
                "app.api.profile.currently_active_for_users",
                AsyncMock(
                    return_value={
                        2: {
                            "kind": "anime",
                            "slug_url": "frieren",
                            "name": "Фрирен",
                            "verb": "Смотрит",
                        }
                    }
                ),
            ),
            patch("app.api.profile.get_user_by_id", AsyncMock(return_value=bob)),
        ):
            resp = client.get("/profile")
            assert resp.status_code == 200
            html = resp.text
            assert _stat(html, "за год") == "1 ч 0 мин"
            assert _stat(html, "тайтла") == "2"
            assert _stat(html, "комментариев") == "6"
            assert 'data-role="profile-time-breakdown"' in html
            assert "Смотрит сейчас" in html
            assert "Смотреть дальше" in html
            assert "Серия 1" in html
            assert "2 главы" in html
            assert "1 серия" in html
            assert 'data-role="calendar-kind-tabs"' in html
            assert 'data-role="profile-library-kinds"' in html
            assert "Смотрит «Фрирен»" in html

            # Calendar format filter: ?kind=anime
            anime_resp = client.get("/profile?kind=anime")
            assert anime_resp.status_code == 200
            days_html = anime_resp.text.split('data-role="activity-days"')[1].split("</section>")[0]
            assert "Фрирен" in days_html
            assert "Берсерк" not in days_html
            assert "40 мин" in days_html

            # Library format filter: ?lib_kind=manga
            lib_resp = client.get("/profile?lib_kind=manga")
            assert lib_resp.status_code == 200
            grid_html = lib_resp.text.split('data-role="profile-library"')[1].split("</ul>")[0]
            assert "Берсерк" in grid_html
            assert "Фрирен" not in grid_html
    finally:
        app.dependency_overrides.clear()


def test_activity_page_renders_unified_episodes_chapters_and_kind_tabs() -> None:
    user = _fake_user()
    fake_manga = _fake_manga_title()
    fake_anime = _fake_anime_release()
    today_iso = date.today().isoformat()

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
            patch("app.api.activity.connection", _fake_conn),
            patch(
                "app.api.activity.list_chapters_read_today",
                AsyncMock(
                    return_value=[
                        ChapterReadCount("2--berserk", 2, media_kind="manga"),
                        ChapterReadCount("frieren", 1, media_kind="anime"),
                    ]
                ),
            ),
            patch("app.api.activity.total_active_seconds_today", AsyncMock(return_value=3600)),
            patch("app.api.activity.list_active_jobs_for_user", return_value=[]),
            patch("app.api.activity.list_download_history_today", AsyncMock(return_value=[])),
            patch(
                "app.api.activity.daily_reading_activity",
                AsyncMock(return_value={today_iso: 3}),
            ),
            patch(
                "app.api.activity.daily_active_seconds",
                AsyncMock(return_value={today_iso: 3600}),
            ),
            patch(
                "app.api.activity.list_recent_chapter_reads",
                AsyncMock(
                    return_value=[
                        ChapterReadEvent(
                            "frieren",
                            None,
                            "1",
                            f"{today_iso}T15:00:00+00:00",
                            "anime",
                            "episode_watch",
                        )
                    ]
                ),
            ),
            patch("app.api.activity.list_download_history", AsyncMock(return_value=[])),
            patch(
                "app.api.activity.daily_title_activity",
                AsyncMock(
                    return_value={
                        today_iso: [
                            TitleDay("frieren", 1, 2400, media_kind="anime"),
                            TitleDay("2--berserk", 2, 1200, media_kind="manga"),
                        ]
                    }
                ),
            ),
            patch("app.api.activity.hourly_reading_seconds", AsyncMock(return_value=[0] * 24)),
            patch("app.api.activity.list_friends", AsyncMock(return_value=[])),
            patch("app.api.activity.site_top_titles", AsyncMock(return_value=[])),
            patch("app.api.activity.popular_titles", AsyncMock(return_value=[])),
            patch("app.api.activity.get_manga_info", AsyncMock(return_value=fake_manga)),
            patch("app.api.activity.get_release", AsyncMock(return_value=fake_anime)),
        ):
            resp = client.get("/activity")
            assert resp.status_code == 200
            html = resp.text
            assert 'data-role="calendar-kind-tabs"' in html
            assert "Сегодня 2 главы и 1 серия" in html
            assert "Смотреть дальше" in html
            assert "Просмотрена серия 1 · Фрирен" in html
            assert 'href="/anime/frieren?episode=1"' in html
    finally:
        app.dependency_overrides.clear()
