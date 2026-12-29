"""Access to the ``anime_watch_progress`` table (migration 0035, wave 42 PR 375).

Stores only release/episode identifiers and per-episode playback position / watched flag -
never anime titles or poster URLs, which belong to ``py-aniliberty``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from psycopg import AsyncConnection

# Reaching 90% of an episode's duration (for episodes >= 60s) automatically marks it watched.
WATCHED_RATIO_THRESHOLD = 0.9
MIN_DURATION_FOR_AUTO_WATCHED = 60


@dataclass(frozen=True)
class AnimeEpisodeProgress:
    user_id: int
    release_alias: str
    episode_id: str
    episode_ordinal: str
    position_seconds: int
    duration_seconds: int
    is_watched: bool
    updated_at: str

    @property
    def progress_percent(self) -> int:
        if self.is_watched:
            return 100
        if self.duration_seconds <= 0:
            return 0
        pct = round((self.position_seconds / self.duration_seconds) * 100)
        return max(0, min(100, pct))


def is_auto_watched(position_seconds: int, duration_seconds: int) -> bool:
    if duration_seconds < MIN_DURATION_FOR_AUTO_WATCHED:
        return False
    return position_seconds >= duration_seconds * WATCHED_RATIO_THRESHOLD


async def upsert_progress(
    conn: AsyncConnection,
    *,
    user_id: int,
    release_alias: str,
    episode_id: str,
    episode_ordinal: str,
    position_seconds: int,
    duration_seconds: int,
    is_watched: bool = False,
) -> AnimeEpisodeProgress:
    """Save or update playback timecode for one episode.

    ``is_watched`` is sticky across normal playback ticks (re-watching an already finished
    episode from 0:00 keeps its watched mark unless explicitly cleared via
    ``set_episode_watched``).
    """
    pos = max(0, int(position_seconds))
    dur = max(0, int(duration_seconds))
    if dur > 0 and pos > dur:
        pos = dur
    watched = bool(is_watched) or is_auto_watched(pos, dur)
    now = datetime.now(UTC).isoformat()

    cursor = await conn.execute(
        "INSERT INTO anime_watch_progress "
        "(user_id, release_alias, episode_id, episode_ordinal, "
        "position_seconds, duration_seconds, is_watched, updated_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (user_id, release_alias, episode_id) DO UPDATE SET "
        "episode_ordinal = EXCLUDED.episode_ordinal, "
        "position_seconds = EXCLUDED.position_seconds, "
        "duration_seconds = GREATEST(anime_watch_progress.duration_seconds, "
        "EXCLUDED.duration_seconds), "
        "is_watched = anime_watch_progress.is_watched OR EXCLUDED.is_watched, "
        "updated_at = EXCLUDED.updated_at "
        "RETURNING *",
        (user_id, release_alias, episode_id, episode_ordinal, pos, dur, watched, now),
    )
    row = await cursor.fetchone()
    assert row is not None
    return _row_to_progress(row)


async def set_episode_watched(
    conn: AsyncConnection,
    *,
    user_id: int,
    release_alias: str,
    episode_id: str,
    episode_ordinal: str,
    watched: bool,
    duration_seconds: int = 0,
) -> AnimeEpisodeProgress:
    """Explicitly mark or unmark an episode as watched."""
    dur = max(0, int(duration_seconds))
    pos = dur if watched and dur > 0 else 0
    now = datetime.now(UTC).isoformat()

    cursor = await conn.execute(
        "INSERT INTO anime_watch_progress "
        "(user_id, release_alias, episode_id, episode_ordinal, "
        "position_seconds, duration_seconds, is_watched, updated_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (user_id, release_alias, episode_id) DO UPDATE SET "
        "episode_ordinal = EXCLUDED.episode_ordinal, "
        "duration_seconds = GREATEST(anime_watch_progress.duration_seconds, "
        "EXCLUDED.duration_seconds), "
        "is_watched = EXCLUDED.is_watched, "
        "position_seconds = CASE WHEN EXCLUDED.is_watched "
        "  THEN GREATEST(anime_watch_progress.position_seconds, EXCLUDED.position_seconds) "
        "  ELSE 0 END, "
        "updated_at = EXCLUDED.updated_at "
        "RETURNING *",
        (user_id, release_alias, episode_id, episode_ordinal, pos, dur, bool(watched), now),
    )
    row = await cursor.fetchone()
    assert row is not None
    return _row_to_progress(row)


async def list_release_progress(
    conn: AsyncConnection, user_id: int, release_alias: str
) -> list[AnimeEpisodeProgress]:
    """Return all saved episode progress rows for one release, most recently touched first."""
    cursor = await conn.execute(
        "SELECT * FROM anime_watch_progress "
        "WHERE user_id = %s AND release_alias = %s "
        "ORDER BY updated_at DESC",
        (user_id, release_alias),
    )
    rows = await cursor.fetchall()
    return [_row_to_progress(row) for row in rows]


async def get_episode_progress(
    conn: AsyncConnection, user_id: int, release_alias: str, episode_id: str
) -> AnimeEpisodeProgress | None:
    cursor = await conn.execute(
        "SELECT * FROM anime_watch_progress "
        "WHERE user_id = %s AND release_alias = %s AND episode_id = %s",
        (user_id, release_alias, episode_id),
    )
    row = await cursor.fetchone()
    return _row_to_progress(row) if row is not None else None


@dataclass(frozen=True)
class AnimeReleaseProgressSummary:
    release_alias: str
    last_episode_id: str
    last_episode_ordinal: str
    last_position_seconds: int
    last_duration_seconds: int
    last_is_watched: bool
    last_updated_at: str
    watched_episodes: int


async def list_user_anime_progress_summaries(
    conn: AsyncConnection, user_id: int
) -> dict[str, AnimeReleaseProgressSummary]:
    """Aggregate watch progress per release in PostgreSQL (latest episode + watched count)."""
    cursor = await conn.execute(
        "SELECT release_alias, episode_id, episode_ordinal, position_seconds, "
        "duration_seconds, is_watched, updated_at, watched_episodes "
        "FROM ("
        "  SELECT release_alias, episode_id, episode_ordinal, position_seconds, "
        "         duration_seconds, is_watched, updated_at, "
        "         COUNT(*) FILTER (WHERE is_watched) "
        "           OVER (PARTITION BY release_alias) AS watched_episodes, "
        "         ROW_NUMBER() "
        "           OVER (PARTITION BY release_alias ORDER BY updated_at DESC, episode_id DESC) "
        "           AS rn "
        "  FROM anime_watch_progress "
        "  WHERE user_id = %s"
        ") sub "
        "WHERE rn = 1",
        (user_id,),
    )
    rows = await cursor.fetchall()
    return {
        row["release_alias"]: AnimeReleaseProgressSummary(
            release_alias=row["release_alias"],
            last_episode_id=row["episode_id"],
            last_episode_ordinal=row["episode_ordinal"],
            last_position_seconds=row["position_seconds"],
            last_duration_seconds=row["duration_seconds"],
            last_is_watched=bool(row["is_watched"]),
            last_updated_at=row["updated_at"],
            watched_episodes=int(row["watched_episodes"]),
        )
        for row in rows
    }


def _row_to_progress(row: dict[str, Any]) -> AnimeEpisodeProgress:
    return AnimeEpisodeProgress(
        user_id=row["user_id"],
        release_alias=row["release_alias"],
        episode_id=row["episode_id"],
        episode_ordinal=row["episode_ordinal"],
        position_seconds=row["position_seconds"],
        duration_seconds=row["duration_seconds"],
        is_watched=bool(row["is_watched"]),
        updated_at=row["updated_at"],
    )
