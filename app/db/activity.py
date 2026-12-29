"""Access to the ``activity_events`` table (see migrations/0004_activity_events.sql).

Two event kinds land here: "chapter_read" (one row per chapter opened, written from
app/api/chapters.py alongside record_progress()) and "heartbeat" (a rolling tally of
active reading seconds, written from POST /activity/heartbeat while a chapter page stays
open and visible - see app/api/activity.py). The third signal the "Активность" section
needs - downloads - isn't duplicated here: it already lives in ``download_history`` from
PR 17 (see app/db/downloads.py), so the aggregation in app/api/activity.py reads that
table directly instead of re-recording the same event under a different name.

"Today" and every per-day bucket below are the user's own calendar day (PR 322): each
function takes the user's IANA zone name (`tz`, see app/timezones.py - UTC when unset,
the pre-PR 322 behavior). created_at itself stays a UTC ISO timestamp; only the day
boundaries are computed in `tz`.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from psycopg import AsyncConnection

from app.timezones import DEFAULT_TIMEZONE, LOCAL_DAY_SQL, day_start_utc, local_today

MediaKind = Literal["ranobe", "manga", "anime"]
VALID_MEDIA_KINDS: tuple[MediaKind, ...] = ("ranobe", "manga", "anime")
_UNIT_KINDS_SQL = "('chapter_read', 'episode_watch')"


def _media_filter(media_kind: str | None) -> tuple[str, tuple[object, ...]]:
    if media_kind in VALID_MEDIA_KINDS:
        return " AND media_kind = %s", (media_kind,)
    return "", ()


@dataclass(frozen=True)
class ChapterReadCount:
    slug_url: str
    chapters_read: int
    media_kind: str = "ranobe"


@dataclass(frozen=True)
class ChapterReadEvent:
    slug_url: str
    volume: str | None
    number: str | None
    created_at: str
    media_kind: str = "ranobe"
    kind: str = "chapter_read"


async def record_chapter_read(
    conn: AsyncConnection,
    user_id: int,
    slug_url: str,
    volume: str,
    number: str,
    *,
    media_kind: MediaKind = "ranobe",
) -> None:
    """One row per chapter open - re-reading the same chapter later the same day counts
    again, same as a "recently played" list would. No dedup: this is an activity feed,
    not a read/unread flag (that's `library.last_read_*`, PR 14)."""
    await conn.execute(
        "INSERT INTO activity_events "
        "(user_id, kind, media_kind, slug_url, volume, number, created_at) "
        "VALUES (%s, 'chapter_read', %s, %s, %s, %s, %s)",
        (user_id, media_kind, slug_url, volume, number, datetime.now(UTC).isoformat()),
    )


async def record_episode_watch(
    conn: AsyncConnection,
    user_id: int,
    release_alias: str,
    episode_ordinal: str,
    *,
    event_id: str | None = None,
    created_at: str | None = None,
) -> None:
    """Record an anime episode watch event.

    When ``event_id`` is provided, duplicate inserts for the same user/event_id are ignored
    (used to keep one episode-watch event per episode per day across repeated 10s playback
    progress ticks).
    """
    await conn.execute(
        "INSERT INTO activity_events "
        "(user_id, kind, media_kind, slug_url, volume, number, created_at, event_id) "
        "VALUES (%s, 'episode_watch', 'anime', %s, NULL, %s, %s, %s) "
        "ON CONFLICT (user_id, event_id) DO NOTHING",
        (
            user_id,
            release_alias,
            episode_ordinal,
            created_at or datetime.now(UTC).isoformat(),
            event_id,
        ),
    )


async def record_heartbeat(
    conn: AsyncConnection,
    user_id: int,
    slug_url: str,
    seconds: int,
    event_id: str | None = None,
    created_at: str | None = None,
    *,
    media_kind: MediaKind = "ranobe",
) -> None:
    """PR 332: `event_id` - the device queue's id for this tick - makes a resend a no-op
    (the second copy of a request whose answer was lost), so seconds aren't counted
    twice; `created_at` - when it was read, for a tick that waited offline."""
    await conn.execute(
        "INSERT INTO activity_events "
        "(user_id, kind, media_kind, slug_url, seconds, created_at, event_id) "
        "VALUES (%s, 'heartbeat', %s, %s, %s, %s, %s) "
        "ON CONFLICT (user_id, event_id) DO NOTHING",
        (
            user_id,
            media_kind,
            slug_url,
            seconds,
            created_at or datetime.now(UTC).isoformat(),
            event_id,
        ),
    )


async def list_chapters_read_today(
    conn: AsyncConnection,
    user_id: int,
    tz: str = DEFAULT_TIMEZONE,
    *,
    media_kind: str | None = None,
) -> list[ChapterReadCount]:
    """Titles read/watched today, most recently active first."""
    extra_sql, extra_params = _media_filter(media_kind)
    cursor = await conn.execute(
        "SELECT media_kind, slug_url, COUNT(*) AS chapters_read FROM activity_events "
        f"WHERE user_id = %s AND kind IN {_UNIT_KINDS_SQL} AND created_at >= %s{extra_sql} "
        "GROUP BY media_kind, slug_url ORDER BY MAX(created_at) DESC",
        (user_id, _today_start(tz), *extra_params),
    )
    rows = await cursor.fetchall()
    return [
        ChapterReadCount(
            slug_url=row["slug_url"],
            chapters_read=row["chapters_read"],
            media_kind=row["media_kind"],
        )
        for row in rows
    ]


async def total_active_seconds_today(
    conn: AsyncConnection,
    user_id: int,
    tz: str = DEFAULT_TIMEZONE,
    *,
    media_kind: str | None = None,
) -> int:
    """Sum of heartbeat ticks today - the active reading/watching time stat."""
    extra_sql, extra_params = _media_filter(media_kind)
    cursor = await conn.execute(
        "SELECT COALESCE(SUM(seconds), 0) AS total FROM activity_events "
        f"WHERE user_id = %s AND kind = 'heartbeat' AND created_at >= %s{extra_sql}",
        (user_id, _today_start(tz), *extra_params),
    )
    row = await cursor.fetchone()
    return row["total"]


async def daily_reading_activity(
    conn: AsyncConnection,
    user_id: int,
    weeks: int = 52,
    tz: str = DEFAULT_TIMEZONE,
    *,
    media_kind: str | None = None,
) -> dict[str, int]:
    """Chapters read / episodes watched per calendar day (in `tz`) for the trailing
    `weeks` weeks up to and including today."""
    extra_sql, extra_params = _media_filter(media_kind)
    cursor = await conn.execute(
        f"SELECT {LOCAL_DAY_SQL} AS day, COUNT(*) AS n FROM activity_events "
        f"WHERE user_id = %s AND kind IN {_UNIT_KINDS_SQL} AND created_at >= %s{extra_sql} "
        "GROUP BY day",
        (tz, user_id, _window_start(weeks, tz), *extra_params),
    )
    rows = await cursor.fetchall()
    return {row["day"]: row["n"] for row in rows}


async def daily_active_seconds(
    conn: AsyncConnection,
    user_id: int,
    weeks: int = 52,
    tz: str = DEFAULT_TIMEZONE,
    *,
    media_kind: str | None = None,
) -> dict[str, int]:
    """Active reading/watching seconds (heartbeat ticks) per calendar day."""
    extra_sql, extra_params = _media_filter(media_kind)
    cursor = await conn.execute(
        f"SELECT {LOCAL_DAY_SQL} AS day, SUM(seconds) AS total FROM activity_events "
        f"WHERE user_id = %s AND kind = 'heartbeat' AND created_at >= %s{extra_sql} "
        "GROUP BY day",
        (tz, user_id, _window_start(weeks, tz), *extra_params),
    )
    rows = await cursor.fetchall()
    return {row["day"]: row["total"] for row in rows}


async def daily_reading_and_active_seconds(
    conn: AsyncConnection,
    user_id: int,
    weeks: int = 52,
    tz: str = DEFAULT_TIMEZONE,
    *,
    media_kind: str | None = None,
) -> tuple[dict[str, int], dict[str, int]]:
    """Single-scan equivalent of ``daily_reading_activity`` + ``daily_active_seconds``."""
    extra_sql, extra_params = _media_filter(media_kind)
    cursor = await conn.execute(
        f"SELECT {LOCAL_DAY_SQL} AS day, "
        f"COUNT(*) FILTER (WHERE kind IN {_UNIT_KINDS_SQL}) AS chapters, "
        "COALESCE(SUM(seconds) FILTER (WHERE kind = 'heartbeat'), 0) AS seconds "
        "FROM activity_events "
        "WHERE user_id = %s "
        "AND kind IN ('chapter_read', 'episode_watch', 'heartbeat') "
        f"AND created_at >= %s{extra_sql} "
        "GROUP BY day",
        (tz, user_id, _window_start(weeks, tz), *extra_params),
    )
    chapters_by_day: dict[str, int] = {}
    seconds_by_day: dict[str, int] = {}
    for row in await cursor.fetchall():
        day = row["day"]
        if row["chapters"]:
            chapters_by_day[day] = int(row["chapters"])
        if row["seconds"]:
            seconds_by_day[day] = int(row["seconds"])
    return chapters_by_day, seconds_by_day


async def daily_reading_activity_for_users(
    conn: AsyncConnection,
    user_tzs: dict[int, str],
    weeks: int = 52,
) -> dict[int, dict[str, int]]:
    """Batch version of ``daily_reading_activity()`` across multiple users (each in their tz)."""
    if not user_tzs:
        return {}
    uids = list(user_tzs.keys())
    tzs = [user_tzs[uid] for uid in uids]
    starts = [_window_start(weeks, tz) for tz in tzs]
    cursor = await conn.execute(
        "SELECT u.user_id, "
        "to_char((e.created_at::timestamptz AT TIME ZONE u.tz), 'YYYY-MM-DD') AS day, "
        "COUNT(*) AS n "
        "FROM UNNEST(%s::int[], %s::text[], %s::text[]) AS u(user_id, tz, since) "
        "JOIN activity_events e "
        "  ON e.user_id = u.user_id "
        f" AND e.kind IN {_UNIT_KINDS_SQL} "
        " AND e.created_at >= u.since "
        "GROUP BY u.user_id, day",
        (uids, tzs, starts),
    )
    out: dict[int, dict[str, int]] = {uid: {} for uid in uids}
    for row in await cursor.fetchall():
        out[int(row["user_id"])][row["day"]] = int(row["n"])
    return out


async def active_seconds_by_media_kind(
    conn: AsyncConnection,
    user_id: int,
    weeks: int = 52,
    tz: str = DEFAULT_TIMEZONE,
) -> dict[str, int]:
    """Total active heartbeat seconds in the trailing `weeks` weeks split by media_kind."""
    cursor = await conn.execute(
        "SELECT media_kind, COALESCE(SUM(seconds), 0) AS total FROM activity_events "
        "WHERE user_id = %s AND kind = 'heartbeat' AND created_at >= %s "
        "GROUP BY media_kind",
        (user_id, _window_start(weeks, tz)),
    )
    totals = {k: 0 for k in VALID_MEDIA_KINDS}
    for row in await cursor.fetchall():
        kind = row["media_kind"]
        if kind in totals:
            totals[kind] = int(row["total"])
    return totals


async def daily_titles_read(
    conn: AsyncConnection,
    user_id: int,
    weeks: int = 52,
    tz: str = DEFAULT_TIMEZONE,
    *,
    media_kind: str | None = None,
) -> dict[str, list[str]]:
    """Which titles (unique slug_url) were read/watched on each calendar day, most recently
    active within that day first."""
    extra_sql, extra_params = _media_filter(media_kind)
    cursor = await conn.execute(
        f"SELECT {LOCAL_DAY_SQL} AS day, slug_url, MAX(created_at) AS last_read "
        f"FROM activity_events WHERE user_id = %s AND kind IN {_UNIT_KINDS_SQL} "
        f"AND created_at >= %s{extra_sql} "
        "GROUP BY day, slug_url ORDER BY day, last_read DESC",
        (tz, user_id, _window_start(weeks, tz), *extra_params),
    )
    rows = await cursor.fetchall()
    titles: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        titles[row["day"]].append(row["slug_url"])
    return dict(titles)


async def list_recent_chapter_reads(
    conn: AsyncConnection,
    user_id: int,
    limit: int = 10,
    *,
    media_kind: str | None = None,
) -> list[ChapterReadEvent]:
    """The latest chapter_read / episode_watch events, newest first."""
    extra_sql, extra_params = _media_filter(media_kind)
    cursor = await conn.execute(
        "SELECT media_kind, kind, slug_url, volume, number, created_at FROM activity_events "
        f"WHERE user_id = %s AND kind IN {_UNIT_KINDS_SQL}{extra_sql} "
        "ORDER BY created_at DESC, id DESC LIMIT %s",
        (user_id, *extra_params, limit),
    )
    rows = await cursor.fetchall()
    return [
        ChapterReadEvent(
            slug_url=row["slug_url"],
            volume=row["volume"],
            number=row["number"],
            created_at=row["created_at"],
            media_kind=row["media_kind"],
            kind=row["kind"],
        )
        for row in rows
    ]


@dataclass(frozen=True)
class TitleDay:
    """One title on one local day: chapters/episodes consumed and active seconds spent in it,
    plus first and last moment of activity (UTC ISO)."""

    slug_url: str
    chapters: int
    seconds: int
    first_at: str = ""
    last_at: str = ""
    media_kind: str = "ranobe"


async def daily_title_activity(
    conn: AsyncConnection,
    user_id: int,
    start: date,
    end: date,
    tz: str = DEFAULT_TIMEZONE,
    *,
    media_kind: str | None = None,
) -> dict[str, list[TitleDay]]:
    """Per local day from `start` to `end` inclusive (in `tz`), the titles read/watched
    that day - chapters/episodes and active seconds each, most recently active first."""
    extra_sql, extra_params = _media_filter(media_kind)
    cursor = await conn.execute(
        f"SELECT {LOCAL_DAY_SQL} AS day, media_kind, slug_url, "
        f"COUNT(*) FILTER (WHERE kind IN {_UNIT_KINDS_SQL}) AS chapters, "
        "COALESCE(SUM(seconds) FILTER (WHERE kind = 'heartbeat'), 0) AS seconds, "
        "MIN(created_at) AS first_at, MAX(created_at) AS last_at "
        "FROM activity_events WHERE user_id = %s AND created_at >= %s AND created_at < %s"
        f"{extra_sql} "
        "GROUP BY day, media_kind, slug_url ORDER BY day, last_at DESC",
        (
            tz,
            user_id,
            day_start_utc(start, tz),
            day_start_utc(end + timedelta(days=1), tz),
            *extra_params,
        ),
    )
    rows = await cursor.fetchall()
    days: dict[str, list[TitleDay]] = defaultdict(list)
    for row in rows:
        if row["chapters"] or row["seconds"]:
            days[row["day"]].append(
                TitleDay(
                    slug_url=row["slug_url"],
                    chapters=row["chapters"],
                    seconds=int(row["seconds"]),
                    first_at=row["first_at"],
                    last_at=row["last_at"],
                    media_kind=row["media_kind"],
                )
            )
    return dict(days)


async def hourly_reading_seconds(
    conn: AsyncConnection,
    user_id: int,
    start: date,
    end: date,
    tz: str = DEFAULT_TIMEZONE,
    *,
    media_kind: str | None = None,
) -> list[int]:
    """Active reading/watching seconds (heartbeat ticks) by local hour of the day, 0-23."""
    extra_sql, extra_params = _media_filter(media_kind)
    cursor = await conn.execute(
        "SELECT EXTRACT(HOUR FROM (created_at::timestamptz AT TIME ZONE %s))::int AS hour, "
        "SUM(seconds) AS total FROM activity_events "
        "WHERE user_id = %s AND kind = 'heartbeat' AND created_at >= %s AND created_at < %s"
        f"{extra_sql} "
        "GROUP BY hour",
        (
            tz,
            user_id,
            day_start_utc(start, tz),
            day_start_utc(end + timedelta(days=1), tz),
            *extra_params,
        ),
    )
    hours = [0] * 24
    for row in await cursor.fetchall():
        hours[row["hour"]] = int(row["total"])
    return hours


@dataclass(frozen=True)
class SiteTitleReaders:
    slug_url: str
    readers: int
    chapters: int
    media_kind: str = "ranobe"


async def site_top_titles(
    conn: AsyncConnection, since: str, limit: int = 6
) -> list[SiteTitleReaders]:
    """The titles the most different people read/watched since `since` (a UTC ISO
    timestamp), across every account and format - «Популярное на Webnovells»."""
    cursor = await conn.execute(
        "SELECT media_kind, slug_url, COUNT(DISTINCT user_id) AS readers, COUNT(*) AS chapters "
        f"FROM activity_events WHERE kind IN {_UNIT_KINDS_SQL} AND created_at >= %s "
        "GROUP BY media_kind, slug_url ORDER BY readers DESC, chapters DESC, slug_url LIMIT %s",
        (since, limit),
    )
    rows = await cursor.fetchall()
    return [
        SiteTitleReaders(
            slug_url=row["slug_url"],
            readers=row["readers"],
            chapters=row["chapters"],
            media_kind=row["media_kind"],
        )
        for row in rows
    ]


async def last_chapter_read_at(conn: AsyncConnection, user_ids: list[int]) -> dict[int, str]:
    """When each of these users last opened a chapter or watched an episode (UTC ISO),
    keyed by user_id."""
    if not user_ids:
        return {}
    cursor = await conn.execute(
        "SELECT user_id, MAX(created_at) AS last_at FROM activity_events "
        f"WHERE kind IN {_UNIT_KINDS_SQL} AND user_id = ANY(%s) GROUP BY user_id",
        (user_ids,),
    )
    rows = await cursor.fetchall()
    return {row["user_id"]: row["last_at"] for row in rows}


def _today_start(tz: str) -> str:
    return day_start_utc(local_today(tz), tz)


def _window_start(weeks: int, tz: str) -> str:
    """UTC timestamp of the local midnight `weeks` weeks back, today included."""
    return day_start_utc(local_today(tz) - timedelta(days=weeks * 7 - 1), tz)


def reading_streak_days(daily_counts: dict[str, int], tz: str = DEFAULT_TIMEZONE) -> int:
    """Consecutive days with at least one chapter read, counting backward from today - or
    from yesterday if today doesn't have a chapter yet, so an existing streak doesn't
    briefly read as 0 just because the day has rolled over before today's first
    chapter. `tz` must be the zone `daily_counts` was bucketed in. Stops at the first day
    with nothing. Pure - operates on daily_reading_activity()'s own returned dict
    (PR 200's "N дней подряд" friend-activity stat), issuing no query of its own."""
    today = local_today(tz)
    current = today if daily_counts.get(today.isoformat(), 0) > 0 else today - timedelta(days=1)
    streak = 0
    while daily_counts.get(current.isoformat(), 0) > 0:
        streak += 1
        current -= timedelta(days=1)
    return streak
