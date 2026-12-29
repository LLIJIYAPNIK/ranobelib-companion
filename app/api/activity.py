"""The "Активность" section: the reader's month of reading, friends' reading and what
people read on the site."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from aniliberty import AniLibertyError
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from mangalib import MangaLibError
from psycopg import AsyncConnection
from psycopg import Error as PsycopgError
from ranobelib import RanobeLibError

from app.auth.dependencies import get_current_user, require_current_user
from app.db.activity import (
    VALID_MEDIA_KINDS,
    ChapterReadEvent,
    TitleDay,
    daily_reading_activity_for_users,
    daily_reading_and_active_seconds,
    daily_title_activity,
    hourly_reading_seconds,
    last_chapter_read_at,
    list_chapters_read_today,
    list_recent_chapter_reads,
    reading_streak_days,
    record_heartbeat,
    site_top_titles,
    total_active_seconds_today,
)
from app.db.anime_comments import latest_anime_comment_by_users
from app.db.comments import RecentComment, latest_comment_by_users
from app.db.connection import connection, get_connection
from app.db.downloads import (
    DownloadHistoryEntry,
    list_download_history,
    list_download_history_today,
)
from app.db.friendships import FriendEntry, FriendUser, list_friends
from app.db.manga_comments import latest_manga_comment_by_users
from app.db.users import User, get_users_by_ids
from app.jobs.models import DownloadJob
from app.jobs.store import list_active_jobs_for_user
from app.queued_events import EVENT_ID_PATTERN, MAX_EVENT_AGE_MS, occurred_at
from app.services.anime import get_release, poster_url
from app.services.catalog import popular_titles
from app.services.client import open_client
from app.services.client import open_client as _default_open_client
from app.services.manga import cover_url as manga_cover_url
from app.services.manga import get_manga_info
from app.services.titles import cached_title_info
from app.services.unified_library import MEDIA_KIND_LABELS, currently_active_for_users
from app.templating import templates
from app.timezones import day_start_utc, local_today, user_timezone

router = APIRouter(prefix="/activity")

# PR 323: a calendar day's level is that day's reading time (heartbeat seconds) on fixed
# thresholds, the same for every user - not its chapter count relative to the user's own
# busiest day, where one outlier repainted the rest of the month and a long reading
# session on an already-open chapter (minutes, no new chapter_read) read as empty.
# Level 1 is "under 15 min", which includes a day with chapters opened but no time
# logged (a short visit); then 15-45, 45-90 and 90+ minutes.
_LEVEL_LIMITS = (15 * 60, 45 * 60, 90 * 60)


def calendar_level(chapters: int, seconds: int) -> int:
    """0 (no reading) - 4 (90+ min) on the fixed _LEVEL_LIMITS."""
    if seconds <= 0:
        return 1 if chapters > 0 else 0
    return 1 + sum(seconds >= limit for limit in _LEVEL_LIMITS)


_MAX_HEARTBEAT_SECONDS = 60
"""Clamp on a single tick, matching activity-heartbeat.js's own interval (see
app/static/js/activity-heartbeat.js) - keeps a single request from inflating a user's own
active-time stat past what one real interval could ever produce."""


def parse_media_kind(kind: str | None) -> str | None:
    """Normalize an optional ?kind= query parameter to a valid media_kind or None ('all')."""
    if kind in VALID_MEDIA_KINDS:
        return kind
    return None


def media_href(media_kind: str, slug_url: str) -> str:
    if media_kind == "manga":
        return f"/manga/{quote(slug_url, safe='')}"
    if media_kind == "anime":
        return f"/anime/{quote(slug_url, safe='')}"
    return f"/titles/{slug_url}"


@dataclass(frozen=True)
class ReadToday:
    slug_url: str
    chapters_read: int
    name: str | None
    cover_url: str | None
    media_kind: str = "ranobe"
    href: str = ""


@dataclass(frozen=True)
class ActivitySummary:
    read_today: list[ReadToday]
    chapters_read_today: int
    active_time_label: str
    active_jobs: list[DownloadJob]
    downloads_today: list[DownloadHistoryEntry]
    episodes_watched_today: int = 0


async def build_activity_summary(user: User, conn: AsyncConnection) -> ActivitySummary:
    """Everything the "Активность" page (see the upcoming GET /activity route) shows for
    today - "today" meaning the user's own calendar day (PR 322, users.timezone; UTC
    when unset), matching app/db/activity.py."""
    tz = user_timezone(user.timezone)
    read_today = await _read_today_items(user, conn, tz)
    return ActivitySummary(
        read_today=read_today,
        chapters_read_today=sum(
            item.chapters_read for item in read_today if item.media_kind != "anime"
        ),
        episodes_watched_today=sum(
            item.chapters_read for item in read_today if item.media_kind == "anime"
        ),
        active_time_label=_format_active_time(await total_active_seconds_today(conn, user.id, tz)),
        active_jobs=list_active_jobs_for_user(user.id),
        downloads_today=await list_download_history_today(conn, user.id, tz),
    )


_EVENTS_LIMIT = 6
# How far back the month calendar goes (the activity queries' own 52-week window).
_MONTHS_BACK = 11
# Friends shown in full; the rest are a compact list under «Ещё N», capped (the full
# list is /friends).
_FRIENDS_LIMIT = 5
_FRIENDS_MORE_LIMIT = 60
# A friend who hasn't opened a chapter in this many days is «без активности».
_FRIEND_ACTIVE_DAYS = 30
# A top five: the usual length of a «top», and one row of covers.
_POPULAR_LIMIT = 5
# Below this many titles read on the site this week, «Читают на сайте» shows ranobelib.me's
# most viewed instead - a list of one or two isn't «what people read».
_POPULAR_MIN_SITE = 3
_POPULAR_DAYS = 7
# A friend's comment older than this is not «activity» any more.
_FRIEND_COMMENT_DAYS = 7
_MONTHS_NOMINATIVE = (
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
)  # fmt: skip
_MONTHS_GENITIVE = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)  # fmt: skip
WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"
DAY_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$"


@dataclass(frozen=True)
class ActivityEvent:
    kind: Literal["read", "download", "download_error"]
    title: str
    sub: str
    time_label: str
    href: str
    sort_key: str
    slug_url: str = ""
    cover_url: str | None = None
    media_kind: str = "ranobe"
    kind_label: str = "Ранобэ"
    title_href: str = ""


@dataclass(frozen=True)
class CalendarCell:
    """A day of the month calendar. `day` is None for the blank cells before the 1st and
    after the last day, which keep the grid in whole Monday-to-Sunday weeks."""

    day: date | None
    level: int = 0  # 0 (nothing) - 4, calendar_level() - the same scale as the profile's
    is_today: bool = False
    is_future: bool = False
    label: str = ""  # "14 октября: 4 главы, 23 мин"
    heading: str = ""  # "Сегодня", "Вчера", "14 октября" - the picked day's title


@dataclass(frozen=True)
class MonthCalendar:
    month: date  # its 1st
    title: str  # "Октябрь 2026"
    weeks: list[list[CalendarCell]]
    prev_month: str | None  # "2026-09", None at the window's start
    next_month: str | None  # None for the current month


@dataclass(frozen=True)
class HourBar:
    hour: int
    minutes: int
    height_percent: int  # against the busiest hour
    is_peak: bool
    tooltip: str  # "21:00–22:00 · 3 ч 10 мин"


@dataclass(frozen=True)
class ReadingHours:
    """How much this reader read/watched in the month and when in the day: active time by
    hour, and the part of the day that holds most of it."""

    time_label: str  # "12 ч 17 мин"
    chapters: int
    bars: list[HourBar]  # 24, from 0:00
    part_label: str | None  # "вечером" - None with no active time
    part_share: int  # that part's share of the month's active time, %
    peak_label: str | None  # "21:00–22:00"
    episodes: int = 0


@dataclass(frozen=True)
class DayTitle:
    slug_url: str
    name: str
    cover_url: str | None
    chapters: int
    time_label: str | None
    media_kind: str = "ranobe"
    kind_label: str = "Ранобэ"
    href: str = ""

    @property
    def unit_label(self) -> str:
        if not self.chapters:
            return ""
        if self.media_kind == "anime":
            return f"{self.chapters} {_plural(self.chapters, 'серия', 'серии', 'серий')}"
        return f"{self.chapters} {_plural(self.chapters, 'глава', 'главы', 'глав')}"


@dataclass(frozen=True)
class DayReading:
    """What was read/watched on one day of the calendar - shown under it when picked."""

    day: date
    heading: str  # "Сегодня", "Вчера", "14 октября"
    titles: list[DayTitle]
    chapters: int
    time_label: str | None
    span_label: str | None  # when in the day: "09:12–14:05", "в 21:40"
    continue_href: str | None  # today only: the last chapter/episode opened
    continue_number: str | None = None  # that chapter/episode's number
    episodes: int = 0
    continue_label: str = "Читать дальше"
    continue_sub: str | None = None


@dataclass(frozen=True)
class FriendReading:
    slug_url: str
    name: str
    cover_url: str | None
    chapter_label: str | None  # "Том 2 · глава 54" or "Серия 7"
    media_kind: str = "ranobe"
    href: str = ""
    verb: str = "Читает"


@dataclass(frozen=True)
class FriendActivity:
    user: FriendUser
    reading: FriendReading | None  # None when nothing is being read or the friend hides it
    streak_days: int
    last_read_label: str | None  # "сегодня в 14:05", "вчера", "12 октября"
    comment: RecentComment | None


@dataclass(frozen=True)
class FriendBrief:
    """A friend past the first few: who and when they last read - no SDK lookups, so a
    long friends list stays cheap."""

    user: FriendUser
    last_read_label: str | None


@dataclass(frozen=True)
class PopularTitle:
    rank: int
    slug_url: str
    name: str
    cover_url: str | None
    readers: int | None  # None for ranobelib.me's list, which has no reader counts
    chapters: int | None
    share: int  # readers against the first title's, 0-100 - the row's bar
    media_kind: str = "ranobe"
    href: str = ""
    kind_label: str = "Ранобэ"


@dataclass(frozen=True)
class MonthReading:
    """The month as a whole - what the card shows before a day is picked: its active
    days, chapters/episodes and time, and every title touched in it, most active first."""

    heading: str  # "Октябрь", "Октябрь 2025" in another year
    reading_days: int
    chapters: int
    time_label: str | None
    titles: list[DayTitle]
    episodes: int = 0


@dataclass(frozen=True)
class ReadingMonth:
    """One reader's month as the calendar shows it - on «Активность» and on the
    profile: the month's grid, what was read/watched on each active day, the picked day."""

    calendar: MonthCalendar
    days: list[DayReading]  # every day of the month with activity, newest first
    selected: date | None  # None: the month's summary is shown
    selected_heading: str | None
    summary: MonthReading
    month_titles: dict[str, list[TitleDay]]
    month_end: date
    # Each active day's first cover (ISO day -> URL), newest day first: what the day's
    # card is washed with.
    covers: dict[str, str]
    time_label: str  # the month's active time, "12 ч 17 мин"
    chapters: int  # the month's chapters (ranobe + manga)
    episodes: int = 0  # the month's anime episodes
    active_kind: str = "all"


async def build_reading_month(
    user: User,
    conn: AsyncConnection,
    month: date | None = None,
    day: date | None = None,
    *,
    media_kind: str | None = None,
    titles: _TitleLookup | None = None,
    recent_reads: list[ChapterReadEvent] | None = None,
) -> ReadingMonth:
    """`month`/`day` clamped to the calendar's window (_MONTHS_BACK months back, the
    current one last), on the reader's own clock. A month asked for without a day opens
    on its summary; with neither, today opens when it was active. `recent_reads` gives
    today's card its «Читать дальше» / «Смотреть дальше»; without it no day has one."""
    month_asked = month is not None and day is None
    tz = user_timezone(user.timezone)
    today = local_today(tz)
    this_month = today.replace(day=1)
    first_month = _add_months(this_month, -_MONTHS_BACK)
    if day is not None:
        month = day.replace(day=1)
    month = min(max(month or this_month, first_month), this_month)
    month_end = _add_months(month, 1) - timedelta(days=1)
    titles = titles or _TitleLookup()
    norm_kind = parse_media_kind(media_kind)

    month_titles = await daily_title_activity(
        conn, user.id, month, month_end, tz, media_kind=norm_kind
    )
    # Preload every unique title in the month concurrently instead of serial day-by-day lookups.
    await titles.preload(
        (entry.media_kind, entry.slug_url)
        for entries in month_titles.values()
        for entry in entries
    )
    filtered_recent = (
        [e for e in (recent_reads or []) if norm_kind is None or e.media_kind == norm_kind]
        if recent_reads
        else []
    )
    days = [
        await _day_reading(date.fromisoformat(key), entries, titles, today, filtered_recent, tz)
        for key, entries in sorted(month_titles.items(), reverse=True)
    ]
    selected = None if month_asked else _selected_day(day, days, month, today)
    return ReadingMonth(
        calendar=_month_calendar(month, month_end, month_titles, today, first_month),
        days=days,
        selected=selected,
        selected_heading=_day_heading(selected, today) if selected else None,
        summary=await _month_reading(month, month_titles, titles, today),
        month_titles=month_titles,
        month_end=month_end,
        covers={
            d.day.isoformat(): url
            for d in days
            if (url := next((t.cover_url for t in d.titles if t.cover_url), None))
        },
        time_label=_format_duration(
            sum(t.seconds for entries in month_titles.values() for t in entries)
        ),
        chapters=sum(
            t.chapters
            for entries in month_titles.values()
            for t in entries
            if t.media_kind != "anime"
        ),
        episodes=sum(
            t.chapters
            for entries in month_titles.values()
            for t in entries
            if t.media_kind == "anime"
        ),
        active_kind=norm_kind or "all",
    )


@dataclass(frozen=True)
class ActivityOverview:
    """«Активность»: the reader's month as a calendar of active days, what was read/watched on
    the picked day and when, how much and at what hours the month was active, friends'
    activity and what people read/watch on the site."""

    summary: ActivitySummary
    streak_days: int
    read_today: bool
    today_time_label: str | None
    last_read_label: str | None  # the latest active day, when it isn't today
    reading: ReadingMonth  # the calendar card, shared with the profile
    calendar: MonthCalendar
    hours: ReadingHours
    days: list[DayReading]  # every day of the month with activity, newest first
    selected: date | None
    selected_heading: str | None
    friends: list[FriendActivity] | None  # None: the reader turned the block off
    friends_more: list[FriendBrief]  # active past the first few, most recent first
    friends_idle: list[FriendBrief]  # no activity in _FRIEND_ACTIVE_DAYS days
    friends_total: int
    popular: list[PopularTitle]
    popular_source: Literal["site", "ranobelib"] | None
    events: list[ActivityEvent]
    active_kind: str = "all"


async def build_activity_overview(
    user: User,
    conn: AsyncConnection,
    month: date | None = None,
    day: date | None = None,
    *,
    media_kind: str | None = None,
) -> ActivityOverview:
    tz = user_timezone(user.timezone)
    today = local_today(tz)
    norm_kind = parse_media_kind(media_kind)

    summary = await build_activity_summary(user, conn)
    titles = _TitleLookup()
    for item in summary.read_today:
        titles.remember(item.slug_url, item.name, item.cover_url, media_kind=item.media_kind)

    # An active day has a chapter/episode opened or active time logged across all formats.
    chapters_by_day, seconds_by_day = await daily_reading_and_active_seconds(
        conn, user.id, tz=tz
    )
    reading_days = {d for d, n in chapters_by_day.items() if n > 0} | {
        d for d, n in seconds_by_day.items() if n > 0
    }
    streak = reading_streak_days(dict.fromkeys(reading_days, 1), tz)
    recent_reads = await list_recent_chapter_reads(conn, user.id, limit=_EVENTS_LIMIT)
    recent_downloads = await list_download_history(conn, user.id, limit=_EVENTS_LIMIT)

    reading = await build_reading_month(
        user,
        conn,
        month,
        day,
        media_kind=norm_kind,
        titles=titles,
        recent_reads=recent_reads,
    )
    hours = _reading_hours(
        reading.month_titles,
        await hourly_reading_seconds(
            conn, user.id, reading.calendar.month, reading.month_end, tz, media_kind=norm_kind
        ),
    )

    last_reading_day = max(reading_days, default=None)
    friends, friends_more, friends_idle, friends_total = await _friends_activity(
        user, conn, today, tz
    )
    popular, popular_source = await _popular(conn, titles, today, tz)
    return ActivityOverview(
        summary=summary,
        streak_days=streak,
        read_today=today.isoformat() in reading_days,
        today_time_label=_minutes_label(seconds_by_day.get(today.isoformat(), 0)),
        last_read_label=(
            _day_heading(date.fromisoformat(last_reading_day), today).lower()
            if last_reading_day and last_reading_day != today.isoformat()
            else None
        ),
        reading=reading,
        calendar=reading.calendar,
        hours=hours,
        days=reading.days,
        selected=reading.selected,
        selected_heading=reading.selected_heading,
        friends=friends,
        friends_more=friends_more,
        friends_idle=friends_idle,
        friends_total=friends_total,
        popular=popular,
        popular_source=popular_source,
        events=await _events(recent_reads, recent_downloads, titles, today, tz),
        active_kind=norm_kind or "all",
    )


@router.get("")
async def show_activity(
    request: Request,
    user: Annotated[User | None, Depends(get_current_user)],
    month: Annotated[str | None, Query(pattern=MONTH_PATTERN)] = None,
    day: Annotated[str | None, Query(pattern=DAY_PATTERN)] = None,
    kind: Annotated[Literal["all", "ranobe", "manga", "anime"] | None, Query()] = None,
) -> HTMLResponse:
    """Same locked-screen gate as /library and /downloads (PR 22): viewing the page
    itself doesn't require an account - build_activity_overview() (which resolves titles
    through the SDK) only runs for a logged-in user. conn is checked out below, not taken
    as a route-level Depends(get_connection), so an anonymous visitor never checks one out
    of the pool at all (see get_current_user()'s own docstring).

    `month` (YYYY-MM) picks the calendar's month, `day` (YYYY-MM-DD) the day shown under
    it, `kind` filters the calendar and hourly chart by media format."""
    overview = None
    if user is not None:
        picked_month, picked_day = parse_calendar_query(month, day)
        async with connection() as conn:
            overview = await build_activity_overview(
                user, conn, picked_month, picked_day, media_kind=parse_media_kind(kind)
            )
    return templates.TemplateResponse(
        request,
        "activity.html",
        {
            "active_nav": "activity",
            "overview": overview,
            "weekdays": WEEKDAYS,
        },
    )


def parse_calendar_query(month: str | None, day: str | None) -> tuple[date | None, date | None]:
    """?month=YYYY-MM and ?day=YYYY-MM-DD (already matched against MONTH_PATTERN and
    DAY_PATTERN) as dates for build_reading_month()."""
    return (date.fromisoformat(f"{month}-01") if month else None), _parse_day(day)


def _parse_day(raw: str | None) -> date | None:
    if raw is None:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:  # 2026-02-31 passes the pattern
        raise HTTPException(status_code=422, detail="Неверная дата") from None


def _add_months(first: date, months: int) -> date:
    index = first.year * 12 + first.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def _month_calendar(
    month: date,
    month_end: date,
    month_titles: dict[str, list[TitleDay]],
    today: date,
    first_month: date,
) -> MonthCalendar:
    """The month in whole Monday-to-Sunday weeks. A day's level is calendar_level() of its
    chapters/episodes and seconds, as on the profile."""
    totals = {
        key: (
            sum(t.chapters for t in entries if t.media_kind != "anime"),
            sum(t.chapters for t in entries if t.media_kind == "anime"),
            sum(t.seconds for t in entries),
        )
        for key, entries in month_titles.items()
    }
    read = set(totals)
    cells: list[CalendarCell] = [CalendarCell(day=None)] * month.weekday()
    current = month
    while current <= month_end:
        key = current.isoformat()
        chapters, episodes, seconds = totals.get(key, (0, 0, 0))
        level = calendar_level(chapters + episodes, seconds) if key in read else 0
        label = f"{current.day} {_MONTHS_GENITIVE[current.month - 1]}"
        if level:
            parts: list[str] = []
            if chapters or not episodes:
                parts.append(f"{chapters} {_plural(chapters, 'глава', 'главы', 'глав')}")
            if episodes:
                parts.append(f"{episodes} {_plural(episodes, 'серия', 'серии', 'серий')}")
            if seconds:
                time_part = _minutes_label(seconds)
                if time_part:
                    parts.append(time_part)
            label += ": " + ", ".join(parts)
        cells.append(
            CalendarCell(
                day=current,
                level=level,
                is_today=current == today,
                is_future=current > today,
                label=label,
                heading=_day_heading(current, today),
            )
        )
        current += timedelta(days=1)
    cells += [CalendarCell(day=None)] * (-len(cells) % 7)
    this_month = today.replace(day=1)
    return MonthCalendar(
        month=month,
        title=f"{_MONTHS_NOMINATIVE[month.month - 1]} {month.year}",
        weeks=[cells[i : i + 7] for i in range(0, len(cells), 7)],
        prev_month=_add_months(month, -1).strftime("%Y-%m") if month > first_month else None,
        next_month=_add_months(month, 1).strftime("%Y-%m") if month < this_month else None,
    )


# Parts of the day for «Когда вы читаете», by local hour.
_DAY_PARTS = (("ночью", 0, 6), ("утром", 6, 12), ("днём", 12, 18), ("вечером", 18, 24))


def _reading_hours(month_titles: dict[str, list[TitleDay]], hours: list[int]) -> ReadingHours:
    """The month's active time and chapters/episodes (the same days the calendar marks) and
    its active time by hour of the day."""
    total = sum(hours)
    peak = max(hours)
    minutes = [-(-seconds // 60) for seconds in hours]  # any reading/watching shows a bar
    bars = [
        HourBar(
            hour=hour,
            minutes=m,
            height_percent=round(seconds * 100 / peak) if peak else 0,
            is_peak=bool(peak) and seconds == peak,
            tooltip=f"{hour:02d}:00–{(hour + 1) % 24:02d}:00 · "
            + (_minutes_label(seconds) or "не читали"),
        )
        for hour, (seconds, m) in enumerate(zip(hours, minutes, strict=True))
    ]
    part_label, part_share = None, 0
    if total:
        name, start, end = max(_DAY_PARTS, key=lambda part: sum(hours[part[1] : part[2]]))
        part_label = name
        part_share = round(sum(hours[start:end]) * 100 / total)
    peak_hour = hours.index(peak) if peak else None
    return ReadingHours(
        time_label=_format_duration(total),
        chapters=sum(
            t.chapters
            for entries in month_titles.values()
            for t in entries
            if t.media_kind != "anime"
        ),
        episodes=sum(
            t.chapters
            for entries in month_titles.values()
            for t in entries
            if t.media_kind == "anime"
        ),
        bars=bars,
        part_label=part_label,
        part_share=part_share,
        peak_label=(
            f"{peak_hour:02d}:00–{(peak_hour + 1) % 24:02d}:00" if peak_hour is not None else None
        ),
    )


async def _lookup_title(titles: object, slug_url: str, media_kind: str) -> tuple[str, str | None]:
    if hasattr(titles, "get_media"):
        return await titles.get_media(media_kind, slug_url)  # type: ignore[attr-defined]
    return await titles.get(slug_url)  # type: ignore[attr-defined]


async def _day_reading(
    day: date,
    entries: list[TitleDay],
    titles: _TitleLookup,
    today: date,
    recent_reads: list[ChapterReadEvent],
    tz: str,
) -> DayReading:
    items = []
    for entry in entries:
        name, cover_url = await _lookup_title(titles, entry.slug_url, entry.media_kind)
        items.append(
            DayTitle(
                slug_url=entry.slug_url,
                name=name,
                cover_url=cover_url,
                chapters=entry.chapters,
                time_label=_minutes_label(entry.seconds),
                media_kind=entry.media_kind,
                kind_label=MEDIA_KIND_LABELS.get(entry.media_kind, "Ранобэ"),
                href=media_href(entry.media_kind, entry.slug_url),
            )
        )
    continue_href = continue_number = continue_sub = None
    continue_label = "Читать дальше"
    if day == today and recent_reads:
        last = recent_reads[0]
        if last.media_kind == "anime" and last.number is not None:
            continue_href = (
                f"/anime/{quote(last.slug_url, safe='')}?episode={quote(last.number, safe='')}"
            )
            continue_number = last.number
            continue_label = "Смотреть дальше"
            continue_sub = f"Серия {last.number}"
        elif last.media_kind == "manga" and last.volume is not None and last.number is not None:
            continue_href = (
                f"/manga/{quote(last.slug_url, safe='')}/chapters/"
                f"{quote(last.volume, safe='')}/{quote(last.number, safe='')}"
            )
            continue_number = last.number
            continue_sub = f"Глава {last.number}"
        elif last.volume is not None and last.number is not None:
            continue_href = f"/titles/{last.slug_url}/chapters/{last.volume}/{last.number}"
            continue_number = last.number
            continue_sub = f"Глава {last.number}"
    return DayReading(
        day=day,
        heading=_day_heading(day, today),
        titles=items,
        chapters=sum(entry.chapters for entry in entries if entry.media_kind != "anime"),
        episodes=sum(entry.chapters for entry in entries if entry.media_kind == "anime"),
        time_label=_minutes_label(sum(entry.seconds for entry in entries)),
        span_label=_span_label(entries, tz),
        continue_href=continue_href,
        continue_number=continue_number,
        continue_label=continue_label,
        continue_sub=continue_sub,
    )


async def _month_reading(
    month: date, month_titles: dict[str, list[TitleDay]], titles: _TitleLookup, today: date
) -> MonthReading:
    per_title: dict[tuple[str, str], list[int]] = {}  # (media_kind, slug) -> [units, seconds]
    for entries in month_titles.values():
        for entry in entries:
            totals = per_title.setdefault((entry.media_kind, entry.slug_url), [0, 0])
            totals[0] += entry.chapters
            totals[1] += entry.seconds
    items = []
    for (media_kind, slug_url), (chapters, seconds) in sorted(
        per_title.items(), key=lambda item: (-item[1][1], -item[1][0])
    ):
        name, cover_url = await _lookup_title(titles, slug_url, media_kind)
        items.append(
            DayTitle(
                slug_url=slug_url,
                name=name,
                cover_url=cover_url,
                chapters=chapters,
                time_label=_minutes_label(seconds),
                media_kind=media_kind,
                kind_label=MEDIA_KIND_LABELS.get(media_kind, "Ранобэ"),
                href=media_href(media_kind, slug_url),
            )
        )
    heading = _MONTHS_NOMINATIVE[month.month - 1]
    return MonthReading(
        heading=heading if month.year == today.year else f"{heading} {month.year}",
        reading_days=len(month_titles),
        chapters=sum(totals[0] for (mk, _), totals in per_title.items() if mk != "anime"),
        episodes=sum(totals[0] for (mk, _), totals in per_title.items() if mk == "anime"),
        time_label=_minutes_label(sum(totals[1] for totals in per_title.values())),
        titles=items,
    )


def _span_label(entries: list[TitleDay], tz: str) -> str | None:
    """When in the day the reading was: from the first event to the last, on the
    reader's clock."""
    firsts = [entry.first_at for entry in entries if entry.first_at]
    lasts = [entry.last_at for entry in entries if entry.last_at]
    if not firsts or not lasts:
        return None
    start = _local(min(firsts, key=_parse_utc), tz).strftime("%H:%M")
    end = _local(max(lasts, key=_parse_utc), tz).strftime("%H:%M")
    return f"в {start}" if start == end else f"{start}–{end}"


def _selected_day(
    picked: date | None, days: list[DayReading], month: date, today: date
) -> date | None:
    """The day shown beside the calendar: the one picked, else today when it was read
    in the current month - else None, the month's own summary (MonthReading)."""
    if picked is not None and picked.replace(day=1) == month and picked <= today:
        return picked
    if month == today.replace(day=1) and any(d.day == today for d in days):
        return today
    return None


def _day_heading(day: date, today: date) -> str:
    if day == today:
        return "Сегодня"
    if day == today - timedelta(days=1):
        return "Вчера"
    label = f"{day.day} {_MONTHS_GENITIVE[day.month - 1]}"
    return label if day.year == today.year else f"{label} {day.year}"


def _minutes_label(seconds: int) -> str | None:
    if seconds <= 0:
        return None
    if seconds < 60:
        return "< 1 мин"
    return _format_duration(seconds)


def _format_duration(seconds: int) -> str:
    hours, minutes = divmod(seconds // 60, 60)
    return f"{hours} ч {minutes} мин" if hours else f"{minutes} мин"


async def _friends_activity(
    user: User, conn: AsyncConnection, today: date, tz: str
) -> tuple[list[FriendActivity] | None, list[FriendBrief], list[FriendBrief], int]:
    """Friends who read in the last _FRIEND_ACTIVE_DAYS days, most recent first: the
    first _FRIENDS_LIMIT in full (their book, streak, comment - an SDK lookup each), the
    rest as name and when they last read; and, apart, the friends without activity -
    up to _FRIENDS_MORE_LIMIT in each list. None when the reader turned friends' activity
    off for themselves (show_friends_activity_home, PR 202 - a preference about this
    reader's own screens). What a friend reads stays hidden when they hide it on their
    profile (show_currently_reading, PR 90/124)."""
    if not user.show_friends_activity_home:
        return None, [], [], 0
    friends = await list_friends(conn, user.id)
    if not friends:
        return [], [], [], 0
    last_read = await last_chapter_read_at(conn, [entry.user.id for entry in friends])
    friends.sort(key=lambda entry: last_read.get(entry.user.id, ""), reverse=True)
    active_since = day_start_utc(today - timedelta(days=_FRIEND_ACTIVE_DAYS - 1), tz)
    active = [
        entry
        for entry in friends
        if entry.user.id in last_read
        and _parse_utc(last_read[entry.user.id]).isoformat() >= active_since
    ]
    idle = [entry for entry in friends if entry not in active]
    shown = active[:_FRIENDS_LIMIT]
    shown_ids = [entry.user.id for entry in shown]
    reading_by_user = await currently_active_for_users(shown_ids, conn)
    comment_since = day_start_utc(today - timedelta(days=_FRIEND_COMMENT_DAYS - 1), tz)

    # Batch user profiles, latest comments across all 3 formats, and daily reading activity
    # (5 SQL queries total instead of 5 × len(shown) = 25 sequential queries).
    friends_by_id = await get_users_by_ids(conn, shown_ids)
    ranobe_comments = await latest_comment_by_users(conn, shown_ids)
    try:
        manga_comments = await latest_manga_comment_by_users(conn, shown_ids)
        anime_comments = await latest_anime_comment_by_users(conn, shown_ids)
    except (PsycopgError, AttributeError):
        manga_comments = {}
        anime_comments = {}
    friend_tzs = {
        uid: user_timezone(friends_by_id[uid].timezone if uid in friends_by_id else None)
        for uid in shown_ids
    }
    friend_days = await daily_reading_activity_for_users(conn, friend_tzs)

    cards = []
    for entry in shown:
        uid = entry.user.id
        friend = friends_by_id.get(uid)
        friend_tz = friend_tzs[uid]
        reading = reading_by_user.get(uid)
        if friend is not None and not friend.show_currently_reading:
            reading = None
        comments: list[RecentComment] = []
        for by_user in (ranobe_comments, manga_comments, anime_comments):
            comment = by_user.get(uid)
            if comment is not None:
                comments.append(comment)
        recent = [c for c in comments if _parse_utc(c.created_at).isoformat() >= comment_since]
        recent.sort(key=lambda c: _parse_utc(c.created_at).isoformat(), reverse=True)
        streak = reading_streak_days(friend_days.get(uid, {}), friend_tz)
        at = last_read.get(uid)
        cards.append(
            FriendActivity(
                user=entry.user,
                reading=_friend_reading(reading) if reading else None,
                streak_days=streak,
                last_read_label=_ago(at, today, tz) if at else None,
                comment=recent[0] if recent else None,
            )
        )

    def brief(entry: FriendEntry) -> FriendBrief:
        at = last_read.get(entry.user.id)
        return FriendBrief(user=entry.user, last_read_label=_ago(at, today, tz) if at else None)

    more = [brief(entry) for entry in active[_FRIENDS_LIMIT : _FRIENDS_LIMIT + _FRIENDS_MORE_LIMIT]]
    return cards, more, [brief(entry) for entry in idle[:_FRIENDS_MORE_LIMIT]], len(friends)


def _friend_reading(item: dict[str, object]) -> FriendReading:
    slug_url = str(item["slug_url"])
    media_kind = str(item.get("kind", "ranobe"))
    return FriendReading(
        slug_url=slug_url,
        name=str(item["name"] or slug_url),
        cover_url=item["cover_url"],  # type: ignore[arg-type]
        chapter_label=item.get("chapter_label"),  # type: ignore[arg-type]
        media_kind=media_kind,
        href=str(item.get("href") or media_href(media_kind, slug_url)),
        verb=str(item.get("verb") or ("Смотрит" if media_kind == "anime" else "Читает")),
    )


def _ago(timestamp: str, today: date, tz: str) -> str:
    moment = _local(timestamp, tz)
    if moment.date() == today:
        return f"сегодня в {moment.strftime('%H:%M')}"
    return _day_heading(moment.date(), today).lower()


async def _popular(
    conn: AsyncConnection, titles: _TitleLookup, today: date, tz: str
) -> tuple[list[PopularTitle], Literal["site", "ranobelib"] | None]:
    """What people on the site read/watch this week, by how many of them opened a
    chapter/episode; ranobelib.me's most viewed while the site's own list is too short."""
    since = day_start_utc(today - timedelta(days=_POPULAR_DAYS - 1), tz)
    rows = await site_top_titles(conn, since, _POPULAR_LIMIT)
    if len(rows) >= _POPULAR_MIN_SITE:
        await titles.preload((row.media_kind, row.slug_url) for row in rows)
        top = rows[0].readers or 1
        items = []
        for rank, row in enumerate(rows, start=1):
            name, cover_url = await _lookup_title(titles, row.slug_url, row.media_kind)
            items.append(
                PopularTitle(
                    rank=rank,
                    slug_url=row.slug_url,
                    name=name,
                    cover_url=cover_url,
                    readers=row.readers,
                    chapters=row.chapters,
                    share=round(row.readers * 100 / top),
                    media_kind=row.media_kind,
                    href=media_href(row.media_kind, row.slug_url),
                    kind_label=MEDIA_KIND_LABELS.get(row.media_kind, "Ранобэ"),
                )
            )
        return items, "site"
    viewed = await popular_titles(_POPULAR_LIMIT)
    if not viewed:
        return [], None
    return [
        PopularTitle(
            rank=rank,
            slug_url=title.slug_url,
            name=title.rus_name or title.name,
            cover_url=title.cover.default or title.cover.md or title.cover.thumbnail,
            readers=None,
            chapters=None,
            share=0,
            media_kind="ranobe",
            href=f"/titles/{title.slug_url}",
            kind_label=MEDIA_KIND_LABELS["ranobe"],
        )
        for rank, title in enumerate(viewed, start=1)
    ], "ranobelib"


@router.post("/heartbeat", status_code=204)
async def heartbeat(
    user: Annotated[User, Depends(require_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
    slug_url: Annotated[str, Form()],
    seconds: Annotated[int, Form(gt=0, le=_MAX_HEARTBEAT_SECONDS)],
    media_kind: Annotated[Literal["ranobe", "manga", "anime"], Form()] = "ranobe",
    event_id: Annotated[
        str | None, Form(min_length=8, max_length=64, pattern=EVENT_ID_PATTERN)
    ] = None,
    age_ms: Annotated[int | None, Form(ge=0, le=MAX_EVENT_AGE_MS)] = None,
) -> Response:
    """PR 332: a tick read offline arrives later from the device's queue (sync-queue.js)
    with its `event_id` - a resend of the same one is ignored - and `age_ms`, so its
    seconds land on the day they were read."""
    await record_heartbeat(
        conn,
        user.id,
        slug_url,
        seconds,
        event_id,
        occurred_at(age_ms),
        media_kind=media_kind,
    )
    return Response(status_code=204)


async def _read_today_items(user: User, conn: AsyncConnection, tz: str) -> list[ReadToday]:
    """Each active-today title's display name/cover across Ranobe, Manga, and Anime,
    fetched through the respective SDK concurrently."""
    counts = await list_chapters_read_today(conn, user.id, tz)
    if not counts:
        return []

    sem = asyncio.Semaphore(6)

    async def _enrich(count: Any) -> ReadToday:
        name: str | None = None
        cover_url: str | None = None
        async with sem:
            if count.media_kind == "manga":
                try:
                    m_title = await get_manga_info(count.slug_url)
                    name = m_title.rus_name or m_title.name
                    cover_url = manga_cover_url(m_title)
                except (MangaLibError, httpx.TransportError, RuntimeError):
                    pass
            elif count.media_kind == "anime":
                try:
                    release = await get_release(count.slug_url)
                    name = release.name.main
                    cover_url = poster_url(release.poster)
                except (AniLibertyError, httpx.TransportError, RuntimeError):
                    pass
            else:
                try:
                    if open_client is _default_open_client:
                        title = await cached_title_info(count.slug_url)
                    else:
                        async with open_client(count.slug_url) as lib:
                            title = await lib.get_info()
                    name = title.rus_name or title.name
                    cover_url = title.cover.default or title.cover.md or title.cover.thumbnail
                except (RanobeLibError, httpx.TransportError, RuntimeError):
                    pass
        return ReadToday(
            slug_url=count.slug_url,
            chapters_read=count.chapters_read,
            name=name,
            cover_url=cover_url,
            media_kind=count.media_kind,
            href=media_href(count.media_kind, count.slug_url),
        )

    return list(await asyncio.gather(*(_enrich(count) for count in counts)))


def _format_active_time(seconds: int) -> str:
    minutes = seconds // 60
    if minutes == 0:
        return "< 1 мин"
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} ч {minutes} мин"
    return f"{minutes} мин"


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return few
    return many


def _parse_utc(timestamp: str) -> datetime:
    parsed = datetime.fromisoformat(timestamp)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _local(timestamp: str, tz: str) -> datetime:
    """A stored UTC timestamp on the user's own clock (PR 322)."""
    return _parse_utc(timestamp).astimezone(ZoneInfo(tz))


def _event_time(timestamp: str, today: date, tz: str) -> str:
    """The time column of "История событий": "Сегодня · 14:05", "Вчера · 09:12" or
    "06.09 · 19:17" - on the user's own clock and calendar (PR 322), the same days the
    stats above it count in."""
    moment = _local(timestamp, tz)
    clock = moment.strftime("%H:%M")
    if moment.date() == today:
        return f"Сегодня · {clock}"
    if moment.date() == today - timedelta(days=1):
        return f"Вчера · {clock}"
    return f"{moment.strftime('%d.%m')} · {clock}"


class _TitleLookup:
    """Each title's display name/cover across Ranobe, Manga, and Anime (and Ranobe TOC
    for chapter names), resolved through the respective SDK at most once per page."""

    def __init__(self) -> None:
        self._titles: dict[tuple[str, str], tuple[str, str | None]] = {}
        self._chapter_names: dict[str, dict[tuple[str, str], str]] = {}

    def remember(
        self,
        slug_url: str,
        name: str | None,
        cover_url: str | None,
        *,
        media_kind: str = "ranobe",
    ) -> None:
        self._titles[(media_kind, slug_url)] = (name or slug_url, cover_url)

    async def get(self, slug_url: str) -> tuple[str, str | None]:
        return await self.get_media("ranobe", slug_url)

    async def preload(self, items: Any) -> None:
        """Resolve all uncached ``(media_kind, slug_url)`` pairs concurrently."""
        missing: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for media_kind, slug_url in items:
            key = (media_kind, slug_url)
            if key not in self._titles and key not in seen:
                seen.add(key)
                missing.append(key)
        if not missing:
            return
        sem = asyncio.Semaphore(6)

        async def _one(media_kind: str, slug_url: str) -> None:
            async with sem:
                await self.get_media(media_kind, slug_url)

        await asyncio.gather(*(_one(kind, slug) for kind, slug in missing))

    async def get_media(self, media_kind: str, slug_url: str) -> tuple[str, str | None]:
        key = (media_kind, slug_url)
        if key not in self._titles:
            name: str | None = None
            cover_url: str | None = None
            if media_kind == "manga":
                try:
                    m_title = await get_manga_info(slug_url)
                    name = m_title.rus_name or m_title.name
                    cover_url = manga_cover_url(m_title)
                except (MangaLibError, httpx.TransportError, RuntimeError):
                    pass
            elif media_kind == "anime":
                try:
                    release = await get_release(slug_url)
                    name = release.name.main
                    cover_url = poster_url(release.poster)
                except (AniLibertyError, httpx.TransportError, RuntimeError):
                    pass
            else:
                try:
                    if open_client is _default_open_client:
                        title = await cached_title_info(slug_url)
                    else:
                        async with open_client(slug_url) as lib:
                            title = await lib.get_info()
                    name = title.rus_name or title.name
                    cover_url = title.cover.default or title.cover.md or title.cover.thumbnail
                except (RanobeLibError, httpx.TransportError, RuntimeError):
                    pass
            self.remember(slug_url, name, cover_url, media_kind=media_kind)
        return self._titles[key]

    async def chapter_name(self, slug_url: str, volume: str, number: str) -> str | None:
        if slug_url not in self._chapter_names:
            names: dict[tuple[str, str], str] = {}
            try:
                async with open_client(slug_url) as lib:
                    for vol in await lib.get_table_of_contents():
                        for chapter in vol.chapters:
                            if chapter.name:
                                names[(chapter.volume, chapter.number)] = chapter.name
            except RanobeLibError:
                pass
            self._chapter_names[slug_url] = names
        return self._chapter_names[slug_url].get((volume, number))


async def _events(
    reads: list[ChapterReadEvent],
    downloads: list[DownloadHistoryEntry],
    titles: _TitleLookup,
    today: date,
    tz: str,
) -> list[ActivityEvent]:
    """«Недавно»: the latest chapter reads, episode watches and downloads, newest first."""
    events: list[ActivityEvent] = []
    for read in reads:
        name, cover_url = await _lookup_title(titles, read.slug_url, read.media_kind)
        kind_label = MEDIA_KIND_LABELS.get(read.media_kind, "Ранобэ")
        t_href = media_href(read.media_kind, read.slug_url)
        if read.media_kind == "anime":
            ep_num = read.number or "?"
            title_text = f"Просмотрена серия {ep_num} · {name}"
            sub = "Аниме"
            href = (
                f"/anime/{quote(read.slug_url, safe='')}?episode={quote(read.number, safe='')}"
                if read.number
                else t_href
            )
        elif read.media_kind == "manga":
            title_text = f"Прочитана глава {read.number} · {name}"
            sub = f"Манга · Том {read.volume}" if read.volume else "Манга"
            href = (
                f"/manga/{quote(read.slug_url, safe='')}/chapters/"
                f"{quote(str(read.volume), safe='')}/{quote(str(read.number), safe='')}"
                if read.volume is not None and read.number is not None
                else t_href
            )
        else:
            title_text = f"Прочитана глава {read.number} · {name}"
            sub = f"Том {read.volume}"
            if read.volume is not None and read.number is not None:
                chapter_name = await titles.chapter_name(read.slug_url, read.volume, read.number)
                if chapter_name:
                    sub += f" · {chapter_name}"
            href = f"/titles/{read.slug_url}/chapters/{read.volume}/{read.number}"
        events.append(
            ActivityEvent(
                kind="read",
                title=title_text,
                sub=sub,
                time_label=_event_time(read.created_at, today, tz),
                href=href,
                sort_key=_parse_utc(read.created_at).isoformat(),
                slug_url=read.slug_url,
                cover_url=cover_url,
                media_kind=read.media_kind,
                kind_label=kind_label,
                title_href=t_href,
            )
        )
    for entry in downloads:
        name, cover_url = await _lookup_title(titles, entry.slug_url, "ranobe")
        fmt = entry.fmt.upper()
        count = entry.chapter_count
        chapters = f"{count} {_plural(count, 'глава', 'главы', 'глав')}" if count else fmt
        if entry.status == "error":
            kind: Literal["read", "download", "download_error"] = "download_error"
            title, sub = f"Не удалось скачать {fmt} · {name}", "Ошибка загрузки"
        elif entry.status == "cancelled":
            kind, title, sub = "download", f"Загрузка {fmt} отменена · {name}", chapters
        else:
            kind, title, sub = "download", f"Скачан {fmt} · {name}", chapters
        events.append(
            ActivityEvent(
                kind=kind,
                title=title,
                sub=sub,
                time_label=_event_time(entry.finished_at, today, tz),
                href=f"/titles/{entry.slug_url}",
                sort_key=_parse_utc(entry.finished_at).isoformat(),
                slug_url=entry.slug_url,
                cover_url=cover_url,
                media_kind="ranobe",
                kind_label=MEDIA_KIND_LABELS["ranobe"],
                title_href=f"/titles/{entry.slug_url}",
            )
        )
    events.sort(key=lambda event: event.sort_key, reverse=True)
    return events[:_EVENTS_LIMIT]
