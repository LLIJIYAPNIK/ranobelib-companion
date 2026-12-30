"""Access to ``manga_comment_reactions`` (migration 0046) — YouTube-style like/dislike votes.

One row per user per manga comment/review holding either ``LIKE`` (+1) or ``DISLIKE`` (-1).
Repeating the same vote removes it; picking the opposite vote replaces it atomically.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime

from psycopg import AsyncConnection

LIKE = 1
DISLIKE = -1


async def toggle_manga_comment_reaction(
    conn: AsyncConnection,
    *,
    user_id: int,
    comment_id: int,
    value: int,
) -> int | None:
    """Toggle or switch the user's reaction on a manga comment or review."""
    if value not in (LIKE, DISLIKE):
        raise ValueError("Недопустимое значение реакции")

    cursor = await conn.execute(
        "SELECT 1 FROM manga_comments "
        "WHERE id = %s AND is_deleted = FALSE AND hidden_at IS NULL",
        (comment_id,),
    )
    if await cursor.fetchone() is None:
        raise LookupError("Комментарий не найден")

    cursor = await conn.execute(
        "SELECT value FROM manga_comment_reactions WHERE comment_id = %s AND user_id = %s",
        (comment_id, user_id),
    )
    existing = await cursor.fetchone()

    if existing is not None and existing["value"] == value:
        await conn.execute(
            "DELETE FROM manga_comment_reactions WHERE comment_id = %s AND user_id = %s",
            (comment_id, user_id),
        )
        return None

    await conn.execute(
        "INSERT INTO manga_comment_reactions (comment_id, user_id, value, created_at) "
        "VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (comment_id, user_id) "
        "DO UPDATE SET value = EXCLUDED.value, created_at = EXCLUDED.created_at",
        (comment_id, user_id, value, datetime.now(UTC).isoformat()),
    )
    return value


async def count_reactions_for_manga_comment(
    conn: AsyncConnection, comment_id: int
) -> dict[str, int]:
    """Return ``{"like": N, "dislike": M}`` for a single manga comment or review."""
    cursor = await conn.execute(
        "SELECT value, COUNT(*) AS n FROM manga_comment_reactions "
        "WHERE comment_id = %s GROUP BY value",
        (comment_id,),
    )
    rows = await cursor.fetchall()
    counts = {"like": 0, "dislike": 0}
    for row in rows:
        counts["like" if row["value"] == LIKE else "dislike"] = int(row["n"])
    return counts


async def count_reactions_for_manga_target(
    conn: AsyncConnection,
    slug_url: str,
    volume: str,
    number: str,
    page_number: int = 0,
) -> dict[int, dict[str, int]]:
    """Bulk like/dislike counts for all comments (including replies) on a manga target."""
    cursor = await conn.execute(
        "SELECT r.comment_id, r.value, COUNT(*) AS n "
        "FROM manga_comment_reactions r "
        "JOIN manga_comments c ON c.id = r.comment_id "
        "WHERE c.slug_url = %s AND c.volume = %s AND c.number = %s AND c.page_number = %s "
        "GROUP BY r.comment_id, r.value",
        (slug_url, volume, number, max(0, int(page_number))),
    )
    rows = await cursor.fetchall()
    counts: dict[int, dict[str, int]] = defaultdict(lambda: {"like": 0, "dislike": 0})
    for row in rows:
        counts[int(row["comment_id"])]["like" if row["value"] == LIKE else "dislike"] = int(
            row["n"]
        )
    return dict(counts)


async def user_reactions_for_manga_target(
    conn: AsyncConnection,
    user_id: int,
    slug_url: str,
    volume: str,
    number: str,
    page_number: int = 0,
) -> dict[int, int]:
    """Bulk map of ``{comment_id: 1 | -1}`` for the viewer's own reactions on a target."""
    cursor = await conn.execute(
        "SELECT r.comment_id, r.value "
        "FROM manga_comment_reactions r "
        "JOIN manga_comments c ON c.id = r.comment_id "
        "WHERE r.user_id = %s AND c.slug_url = %s AND c.volume = %s AND c.number = %s "
        "AND c.page_number = %s",
        (user_id, slug_url, volume, number, max(0, int(page_number))),
    )
    rows = await cursor.fetchall()
    return {int(row["comment_id"]): int(row["value"]) for row in rows}
