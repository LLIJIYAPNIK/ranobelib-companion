"""Access to ``anime_library_entries`` (migration 0040).

Stores only user_id and release_alias (bookmarks) — never AniLiberty titles or posters.
Per-episode watch progress lives in ``anime_watch_progress``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from psycopg import AsyncConnection


@dataclass(frozen=True)
class AnimeLibraryEntry:
    user_id: int
    release_alias: str
    added_at: str
    in_library: bool


async def set_anime_in_library(
    conn: AsyncConnection,
    user_id: int,
    release_alias: str,
    *,
    in_library: bool,
) -> AnimeLibraryEntry:
    """Add or remove an anime release from the user's personal library."""
    now = datetime.now(UTC).isoformat()
    cursor = await conn.execute(
        "INSERT INTO anime_library_entries (user_id, release_alias, added_at, in_library) "
        "VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (user_id, release_alias) DO UPDATE SET "
        "in_library = EXCLUDED.in_library, "
        "added_at = CASE WHEN EXCLUDED.in_library AND NOT anime_library_entries.in_library "
        "  THEN EXCLUDED.added_at ELSE anime_library_entries.added_at END "
        "RETURNING *",
        (user_id, release_alias, now, bool(in_library)),
    )
    row = await cursor.fetchone()
    assert row is not None
    return _row_to_entry(row)


async def get_anime_library_entry(
    conn: AsyncConnection, user_id: int, release_alias: str
) -> AnimeLibraryEntry | None:
    cursor = await conn.execute(
        "SELECT * FROM anime_library_entries WHERE user_id = %s AND release_alias = %s",
        (user_id, release_alias),
    )
    row = await cursor.fetchone()
    return _row_to_entry(row) if row is not None else None


async def list_anime_library(conn: AsyncConnection, user_id: int) -> list[AnimeLibraryEntry]:
    """Return saved anime library entries, most recently added first."""
    cursor = await conn.execute(
        "SELECT * FROM anime_library_entries "
        "WHERE user_id = %s AND in_library = TRUE "
        "ORDER BY added_at DESC",
        (user_id,),
    )
    rows = await cursor.fetchall()
    return [_row_to_entry(row) for row in rows]


async def anime_library_aliases(conn: AsyncConnection, user_id: int) -> set[str]:
    cursor = await conn.execute(
        "SELECT release_alias FROM anime_library_entries WHERE user_id = %s AND in_library = TRUE",
        (user_id,),
    )
    return {row["release_alias"] for row in await cursor.fetchall()}


def _row_to_entry(row: dict[str, Any]) -> AnimeLibraryEntry:
    return AnimeLibraryEntry(
        user_id=row["user_id"],
        release_alias=row["release_alias"],
        added_at=row["added_at"],
        in_library=bool(row["in_library"]),
    )
