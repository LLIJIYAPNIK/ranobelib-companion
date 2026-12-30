"""Access to the ``download_history`` table (see migrations/0003_download_history.sql).

One row per finished (or failed) whole-title download - written once a `DownloadJob`
reaches a terminal state (see app/jobs/download.py). The in-memory job itself (still
needed to serve the exported file, see app/jobs/store.py) is a separate concern from this
permanent per-user record.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from psycopg import AsyncConnection

from app.timezones import DEFAULT_TIMEZONE, day_start_utc, local_today


@dataclass(frozen=True)
class DownloadHistoryEntry:
    id: int
    user_id: int
    slug_url: str
    fmt: str
    status: str
    chapter_count: int | None
    error: str | None
    finished_at: str
    job_id: str | None
    media_kind: str = "ranobe"


async def record_download(
    conn: AsyncConnection,
    user_id: int,
    slug_url: str,
    fmt: str,
    status: str,
    chapter_count: int | None,
    error: str | None,
    job_id: str | None = None,
    *,
    media_kind: str = "ranobe",
) -> None:
    """`job_id` links this row back to the in-memory `DownloadJob` (see app/jobs/store.py)
    that produced it, so a "Скачать" button on the history row (PR 58) can tell whether the
    exported file is still on disk waiting to be picked up. It's optional (defaults to
    None) because a job's in-memory id is meaningless past a process restart, but the
    history row itself is permanent - an old row just won't offer the button."""
    await conn.execute(
        "INSERT INTO download_history "
        "(user_id, slug_url, fmt, status, chapter_count, error, finished_at, job_id, media_kind) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            user_id,
            slug_url,
            fmt,
            status,
            chapter_count,
            error,
            datetime.now(UTC).isoformat(),
            job_id,
            media_kind,
        ),
    )


async def delete_entry(conn: AsyncConnection, entry_id: int, user_id: int) -> bool:
    """True if a row was actually deleted. Scoping the DELETE by `user_id` as well as
    `id` means an id that exists but belongs to another user deletes nothing and reports
    back the same as an id that doesn't exist at all - the caller turns both into a 404,
    not a 403, so a visitor can't use this to probe which entry ids belong to someone
    else (same reasoning as `_get_job_or_404` in app/api/downloads.py)."""
    cursor = await conn.execute(
        "DELETE FROM download_history WHERE id = %s AND user_id = %s",
        (entry_id, user_id),
    )
    return cursor.rowcount > 0


async def clear_history(conn: AsyncConnection, user_id: int) -> int:
    """Delete every permanent download-history row owned by ``user_id``."""
    cursor = await conn.execute("DELETE FROM download_history WHERE user_id = %s", (user_id,))
    return cursor.rowcount


async def list_download_history(
    conn: AsyncConnection, user_id: int, limit: int = 20
) -> list[DownloadHistoryEntry]:
    """Most recently finished first."""
    cursor = await conn.execute(
        "SELECT * FROM download_history WHERE user_id = %s "
        "ORDER BY finished_at DESC, id DESC LIMIT %s",
        (user_id, limit),
    )
    rows = await cursor.fetchall()
    return [_row_to_entry(row) for row in rows]


async def list_download_history_today(
    conn: AsyncConnection, user_id: int, tz: str = DEFAULT_TIMEZONE
) -> list[DownloadHistoryEntry]:
    """Today's finished downloads (the user's calendar day in `tz`, PR 322) - the
    "скачано сегодня" part of the Активность section (see app/api/activity.py). Includes
    both "done" and "error" entries, same as `list_download_history()` - a failed
    download still happened today.
    """
    cursor = await conn.execute(
        "SELECT * FROM download_history WHERE user_id = %s AND finished_at >= %s "
        "ORDER BY finished_at DESC, id DESC",
        (user_id, day_start_utc(local_today(tz), tz)),
    )
    rows = await cursor.fetchall()
    return [_row_to_entry(row) for row in rows]


async def count_downloads_since(conn: AsyncConnection, user_id: int, since: str) -> int:
    """Finished downloads (any status, same as list_download_history_today()) from the
    UTC timestamp `since` onward (a local midnight from app/timezones.py's
    day_start_utc(), PR 322) - the "Скачано" metric of the Активность page for its
    7/30-day periods (PR 276)."""
    cursor = await conn.execute(
        "SELECT COUNT(*) AS n FROM download_history WHERE user_id = %s AND finished_at >= %s",
        (user_id, since),
    )
    row = await cursor.fetchone()
    return row["n"]


def _row_to_entry(row: dict[str, Any]) -> DownloadHistoryEntry:
    return DownloadHistoryEntry(
        id=row["id"],
        user_id=row["user_id"],
        slug_url=row["slug_url"],
        fmt=row["fmt"],
        status=row["status"],
        chapter_count=row["chapter_count"],
        error=row["error"],
        finished_at=row["finished_at"],
        job_id=row["job_id"],
        media_kind=row.get("media_kind") or "ranobe",
    )
