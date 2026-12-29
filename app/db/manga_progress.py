"""Access to ``manga_library_entries`` and ``manga_read_chapters`` (migration 0037, PR 385).

Stores only user/slug/chapter/page identifiers — never manga titles or cover URLs, which
live in ``mangalib-python-sdk``'s public disk cache.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from psycopg import AsyncConnection


@dataclass(frozen=True)
class MangaLibraryEntry:
    user_id: int
    slug_url: str
    added_at: str
    in_library: bool
    last_read_volume: str | None
    last_read_number: str | None
    last_read_page: int
    last_read_page_total: int
    last_read_at: str | None

    @property
    def page_percent(self) -> int:
        if self.last_read_page_total <= 0 or self.last_read_page <= 0:
            return 0
        return max(0, min(100, round((self.last_read_page / self.last_read_page_total) * 100)))


def is_chapter_finished(page: int, total_pages: int) -> bool:
    """True once the reader reaches the last (or penultimate) page of a chapter."""
    if total_pages <= 0 or page <= 0:
        return False
    if total_pages <= 2:
        return page >= total_pages
    return page >= total_pages - 1


async def set_in_library(
    conn: AsyncConnection, user_id: int, slug_url: str, *, in_library: bool
) -> MangaLibraryEntry:
    """Add or remove a manga from the user's personal library without losing reading progress."""
    now = datetime.now(UTC).isoformat()
    cursor = await conn.execute(
        "INSERT INTO manga_library_entries (user_id, slug_url, added_at, in_library) "
        "VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (user_id, slug_url) DO UPDATE SET "
        "in_library = EXCLUDED.in_library, "
        "added_at = CASE WHEN EXCLUDED.in_library AND NOT manga_library_entries.in_library "
        "  THEN EXCLUDED.added_at ELSE manga_library_entries.added_at END "
        "RETURNING *",
        (user_id, slug_url, now, bool(in_library)),
    )
    row = await cursor.fetchone()
    assert row is not None
    return _row_to_entry(row)


async def get_manga_entry(
    conn: AsyncConnection, user_id: int, slug_url: str
) -> MangaLibraryEntry | None:
    cursor = await conn.execute(
        "SELECT * FROM manga_library_entries WHERE user_id = %s AND slug_url = %s",
        (user_id, slug_url),
    )
    row = await cursor.fetchone()
    return _row_to_entry(row) if row is not None else None


async def list_manga_library(conn: AsyncConnection, user_id: int) -> list[MangaLibraryEntry]:
    """Return saved manga library entries, most recently read first."""
    cursor = await conn.execute(
        "SELECT * FROM manga_library_entries "
        "WHERE user_id = %s AND in_library = TRUE "
        "ORDER BY COALESCE(last_read_at, added_at) DESC",
        (user_id,),
    )
    rows = await cursor.fetchall()
    return [_row_to_entry(row) for row in rows]


async def list_manga_reading_entries(
    conn: AsyncConnection, user_id: int
) -> list[MangaLibraryEntry]:
    """Return manga entries with recorded reading progress, most recently read first."""
    cursor = await conn.execute(
        "SELECT * FROM manga_library_entries "
        "WHERE user_id = %s AND last_read_at IS NOT NULL AND last_read_volume IS NOT NULL "
        "ORDER BY last_read_at DESC",
        (user_id,),
    )
    rows = await cursor.fetchall()
    return [_row_to_entry(row) for row in rows]


async def manga_library_slugs(conn: AsyncConnection, user_id: int) -> set[str]:
    cursor = await conn.execute(
        "SELECT slug_url FROM manga_library_entries WHERE user_id = %s AND in_library = TRUE",
        (user_id,),
    )
    return {row["slug_url"] for row in await cursor.fetchall()}


async def record_manga_progress(
    conn: AsyncConnection,
    *,
    user_id: int,
    slug_url: str,
    volume: str,
    number: str,
    page: int,
    total_pages: int,
) -> tuple[MangaLibraryEntry, bool]:
    """Save the user's current chapter and page position; auto-mark chapter read near the end."""
    safe_total = max(0, int(total_pages))
    safe_page = max(1, int(page))
    if safe_total > 0 and safe_page > safe_total:
        safe_page = safe_total
    now = datetime.now(UTC).isoformat()

    cursor = await conn.execute(
        "INSERT INTO manga_library_entries "
        "(user_id, slug_url, added_at, in_library, "
        "last_read_volume, last_read_number, last_read_page, last_read_page_total, last_read_at) "
        "VALUES (%s, %s, %s, FALSE, %s, %s, %s, %s, %s) "
        "ON CONFLICT (user_id, slug_url) DO UPDATE SET "
        "last_read_volume = EXCLUDED.last_read_volume, "
        "last_read_number = EXCLUDED.last_read_number, "
        "last_read_page = EXCLUDED.last_read_page, "
        "last_read_page_total = EXCLUDED.last_read_page_total, "
        "last_read_at = EXCLUDED.last_read_at "
        "RETURNING *",
        (user_id, slug_url, now, volume, number, safe_page, safe_total, now),
    )
    row = await cursor.fetchone()
    assert row is not None
    entry = _row_to_entry(row)

    finished = is_chapter_finished(safe_page, safe_total)
    if finished:
        await conn.execute(
            "INSERT INTO manga_read_chapters (user_id, slug_url, volume, number, read_at) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (user_id, slug_url, volume, number, now),
        )
    return entry, finished


async def list_read_chapters(
    conn: AsyncConnection, user_id: int, slug_url: str
) -> set[tuple[str, str]]:
    cursor = await conn.execute(
        "SELECT volume, number FROM manga_read_chapters WHERE user_id = %s AND slug_url = %s",
        (user_id, slug_url),
    )
    return {(row["volume"], row["number"]) for row in await cursor.fetchall()}


async def count_read_chapters_by_slug(
    conn: AsyncConnection, user_id: int, slug_urls: list[str]
) -> dict[str, int]:
    """Batch count of read chapters per manga slug (eliminates N+1 in library/profile)."""
    if not slug_urls:
        return {}
    cursor = await conn.execute(
        "SELECT slug_url, COUNT(*) AS read_count "
        "FROM manga_read_chapters "
        "WHERE user_id = %s AND slug_url = ANY(%s) "
        "GROUP BY slug_url",
        (user_id, slug_urls),
    )
    return {row["slug_url"]: int(row["read_count"]) for row in await cursor.fetchall()}


def _row_to_entry(row: dict[str, Any]) -> MangaLibraryEntry:
    return MangaLibraryEntry(
        user_id=row["user_id"],
        slug_url=row["slug_url"],
        added_at=row["added_at"],
        in_library=bool(row["in_library"]),
        last_read_volume=row["last_read_volume"],
        last_read_number=row["last_read_number"],
        last_read_page=row["last_read_page"],
        last_read_page_total=row["last_read_page_total"],
        last_read_at=row["last_read_at"],
    )
