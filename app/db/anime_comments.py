"""Access to ``anime_comments`` (migration 0036, wave 42 PR 376).

Threaded comments for both anime releases (``episode_id == ""``) and individual episodes
(``episode_id == "<uuid>"``), mirroring ``app/db/comments.py``'s edit, soft-delete,
attachment, and moderator hide/purge semantics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from psycopg import AsyncConnection

from app.auth.avatar import initials_for, url_for
from app.db.comments import MAX_COMMENT_LENGTH, RecentComment, _feed_excerpt


@dataclass(frozen=True)
class AnimeComment:
    id: int
    user_id: int
    author: str
    release_alias: str
    episode_id: str
    body: str
    created_at: str
    parent_comment_id: int | None
    avatar_url: str | None
    avatar_initials: str
    attachment_path: str | None = None
    attachment_kind: str | None = None
    updated_at: str | None = None
    is_deleted: bool = False
    is_hidden: bool = False
    replies: list[AnimeComment] = field(default_factory=list)

    @property
    def attachment_url(self) -> str | None:
        if not self.attachment_path:
            return None
        return f"/comment-attachments/{self.attachment_path}"


async def create_anime_comment(
    conn: AsyncConnection,
    *,
    user_id: int,
    release_alias: str,
    episode_id: str = "",
    body: str,
    parent_comment_id: int | None = None,
    attachment_path: str | None = None,
    attachment_kind: str | None = None,
) -> AnimeComment:
    """Create a comment (or reply) on an anime release or episode."""
    cleaned_body = body.strip()
    if not cleaned_body and not attachment_path:
        raise ValueError("Комментарий не может быть пустым")
    if len(cleaned_body) > MAX_COMMENT_LENGTH:
        raise ValueError(f"Комментарий длиннее {MAX_COMMENT_LENGTH} символов")

    if parent_comment_id is not None:
        cursor = await conn.execute(
            "SELECT 1 FROM anime_comments "
            "WHERE id = %s AND release_alias = %s AND episode_id = %s "
            "AND hidden_at IS NULL",
            (parent_comment_id, release_alias, episode_id),
        )
        if await cursor.fetchone() is None:
            raise ValueError("Комментарий, на который вы отвечаете, не найден")

    created_at = datetime.now(UTC).isoformat()
    cursor = await conn.execute(
        "INSERT INTO anime_comments "
        "(user_id, release_alias, episode_id, parent_comment_id, body, created_at, "
        "attachment_path, attachment_kind) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (
            user_id,
            release_alias,
            episode_id,
            parent_comment_id,
            cleaned_body,
            created_at,
            attachment_path,
            attachment_kind,
        ),
    )
    row = await cursor.fetchone()
    assert row is not None
    comment = await get_anime_comment(conn, row["id"], viewer_user_id=user_id)
    assert comment is not None
    return comment


async def get_anime_comment(
    conn: AsyncConnection, comment_id: int, *, viewer_user_id: int | None = None
) -> AnimeComment | None:
    cursor = await conn.execute(
        "SELECT c.*, u.email, u.nickname, u.avatar_path "
        "FROM anime_comments c "
        "JOIN users u ON u.id = c.user_id "
        "WHERE c.id = %s",
        (comment_id,),
    )
    row = await cursor.fetchone()
    if row is None:
        return None
    return _row_to_comment(row, viewer_user_id=viewer_user_id)


async def list_anime_comments(
    conn: AsyncConnection,
    release_alias: str,
    episode_id: str = "",
    *,
    viewer_user_id: int | None = None,
) -> list[AnimeComment]:
    """Return nested top-level comments for one release or episode, oldest first."""
    cursor = await conn.execute(
        "SELECT c.*, u.email, u.nickname, u.avatar_path "
        "FROM anime_comments c "
        "JOIN users u ON u.id = c.user_id "
        "WHERE c.release_alias = %s AND c.episode_id = %s "
        "ORDER BY c.created_at ASC, c.id ASC",
        (release_alias, episode_id),
    )
    rows = await cursor.fetchall()
    by_id: dict[int, AnimeComment] = {}
    children_map: dict[int, list[int]] = {}
    root_ids: list[int] = []

    for row in rows:
        comment = _row_to_comment(row, viewer_user_id=viewer_user_id)
        by_id[comment.id] = comment
        if comment.parent_comment_id is None:
            root_ids.append(comment.id)
        else:
            children_map.setdefault(comment.parent_comment_id, []).append(comment.id)

    def _build_branch(cid: int) -> AnimeComment | None:
        node = by_id[cid]
        child_nodes: list[AnimeComment] = []
        for child_id in children_map.get(cid, ()):
            built = _build_branch(child_id)
            if built is not None:
                child_nodes.append(built)
        # Hide a moderator-hidden comment completely from non-authors if it has no visible replies.
        if node.is_hidden and node.user_id != viewer_user_id and not child_nodes:
            return None
        node.replies.extend(child_nodes)
        return node

    roots: list[AnimeComment] = []
    for rid in root_ids:
        built = _build_branch(rid)
        if built is not None:
            roots.append(built)
    return roots


async def count_anime_comments(
    conn: AsyncConnection, release_alias: str, episode_id: str = ""
) -> int:
    cursor = await conn.execute(
        "SELECT COUNT(*) AS n FROM anime_comments "
        "WHERE release_alias = %s AND episode_id = %s "
        "AND is_deleted = FALSE AND hidden_at IS NULL",
        (release_alias, episode_id),
    )
    row = await cursor.fetchone()
    return int(row["n"]) if row else 0


async def count_anime_comments_by_user(
    conn: AsyncConnection, user_id: int, *, include_hidden: bool = False
) -> int:
    """Count non-deleted anime comments by this user (hidden ones count only for owner)."""
    cursor = await conn.execute(
        "SELECT COUNT(*) AS n FROM anime_comments "
        "WHERE user_id = %s AND is_deleted = FALSE AND (hidden_at IS NULL OR %s)",
        (user_id, include_hidden),
    )
    row = await cursor.fetchone()
    return int(row["n"]) if row else 0


async def list_recent_anime_comments_by_user(
    conn: AsyncConnection, user_id: int, limit: int = 3
) -> list[RecentComment]:
    """Recent non-deleted, non-hidden anime comments by this user for friend activity."""
    cursor = await conn.execute(
        "SELECT id, body, created_at, release_alias, episode_id "
        "FROM anime_comments "
        "WHERE user_id = %s AND is_deleted = FALSE AND hidden_at IS NULL AND body <> '' "
        "ORDER BY created_at DESC LIMIT %s",
        (user_id, limit),
    )
    rows = await cursor.fetchall()
    out: list[RecentComment] = []
    for row in rows:
        alias_q = quote(row["release_alias"], safe="")
        ep_id = (row["episode_id"] or "").strip()
        href = (
            f"/anime/{alias_q}?episode={quote(ep_id, safe='')}#anime-comments"
            if ep_id
            else f"/anime/{alias_q}#anime-comments"
        )
        out.append(
            RecentComment(
                id=row["id"],
                body_excerpt=_feed_excerpt(row["body"]),
                created_at=row["created_at"],
                slug_url=row["release_alias"],
                volume="",
                number="",
                branch_id="",
                media_kind="anime",
                custom_url=href,
            )
        )
    return out


async def latest_anime_comment_by_users(
    conn: AsyncConnection, user_ids: list[int]
) -> dict[int, RecentComment]:
    """Batch version of ``list_recent_anime_comments_by_user(..., limit=1)``."""
    if not user_ids:
        return {}
    cursor = await conn.execute(
        "SELECT DISTINCT ON (user_id) user_id, id, body, created_at, release_alias, episode_id "
        "FROM anime_comments "
        "WHERE user_id = ANY(%s) AND is_deleted = FALSE AND hidden_at IS NULL AND body <> '' "
        "ORDER BY user_id, created_at DESC, id DESC",
        (user_ids,),
    )
    rows = await cursor.fetchall()
    out: dict[int, RecentComment] = {}
    for row in rows:
        alias_q = quote(row["release_alias"], safe="")
        ep_id = (row["episode_id"] or "").strip()
        href = (
            f"/anime/{alias_q}?episode={quote(ep_id, safe='')}#anime-comments"
            if ep_id
            else f"/anime/{alias_q}#anime-comments"
        )
        out[int(row["user_id"])] = RecentComment(
            id=row["id"],
            body_excerpt=_feed_excerpt(row["body"]),
            created_at=row["created_at"],
            slug_url=row["release_alias"],
            volume="",
            number="",
            branch_id="",
            media_kind="anime",
            custom_url=href,
        )
    return out


async def edit_anime_comment(
    conn: AsyncConnection,
    *,
    comment_id: int,
    user_id: int,
    body: str,
) -> AnimeComment:
    """Owner-only edit of an existing non-deleted, non-hidden comment."""
    cleaned_body = body.strip()
    if len(cleaned_body) > MAX_COMMENT_LENGTH:
        raise ValueError(f"Комментарий длиннее {MAX_COMMENT_LENGTH} символов")

    cursor = await conn.execute(
        "SELECT user_id, is_deleted, hidden_at, attachment_path "
        "FROM anime_comments WHERE id = %s",
        (comment_id,),
    )
    existing = await cursor.fetchone()
    if existing is None or existing["is_deleted"] or existing["hidden_at"] is not None:
        raise LookupError("Комментарий не найден")
    if existing["user_id"] != user_id:
        raise PermissionError("Редактировать можно только свои комментарии")
    if not cleaned_body and not existing["attachment_path"]:
        raise ValueError("Комментарий не может быть пустым")

    updated_at = datetime.now(UTC).isoformat()
    await conn.execute(
        "UPDATE anime_comments SET body = %s, updated_at = %s WHERE id = %s",
        (cleaned_body, updated_at, comment_id),
    )
    updated = await get_anime_comment(conn, comment_id, viewer_user_id=user_id)
    assert updated is not None
    return updated


async def delete_anime_comment(
    conn: AsyncConnection,
    *,
    comment_id: int,
    user_id: int,
) -> str | None:
    """Owner-only soft delete. Returns the cleared ``attachment_path`` (if any) for cleanup."""
    cursor = await conn.execute(
        "SELECT user_id, is_deleted, attachment_path FROM anime_comments WHERE id = %s",
        (comment_id,),
    )
    existing = await cursor.fetchone()
    if existing is None or existing["is_deleted"]:
        raise LookupError("Комментарий не найден")
    if existing["user_id"] != user_id:
        raise PermissionError("Удалить можно только свои комментарии")

    attachment_path: str | None = existing["attachment_path"]
    await conn.execute(
        "UPDATE anime_comments "
        "SET is_deleted = TRUE, body = '', attachment_path = NULL, attachment_kind = NULL "
        "WHERE id = %s",
        (comment_id,),
    )
    return attachment_path


async def hide_anime_comment(
    conn: AsyncConnection, comment_id: int, reason: str | None = None
) -> str | None:
    """Moderator hide: returns ``hidden_at`` timestamp if changed, ``None`` if already hidden."""
    now = datetime.now(UTC).isoformat()
    cursor = await conn.execute(
        "UPDATE anime_comments SET hidden_at = %s, hidden_reason = %s "
        "WHERE id = %s AND hidden_at IS NULL AND is_deleted = FALSE "
        "RETURNING hidden_at",
        (now, (reason or "").strip() or None, comment_id),
    )
    row = await cursor.fetchone()
    return row["hidden_at"] if row is not None else None


async def show_anime_comment(conn: AsyncConnection, comment_id: int) -> str | None:
    """Moderator unhide: returns previous ``hidden_at`` if unhidden, ``None`` otherwise."""
    cursor = await conn.execute(
        "SELECT hidden_at FROM anime_comments WHERE id = %s AND hidden_at IS NOT NULL",
        (comment_id,),
    )
    existing = await cursor.fetchone()
    if existing is None:
        return None
    await conn.execute(
        "UPDATE anime_comments SET hidden_at = NULL, hidden_reason = NULL WHERE id = %s",
        (comment_id,),
    )
    return existing["hidden_at"]


async def purge_anime_comment(conn: AsyncConnection, comment_id: int) -> str | None:
    """Moderator permanent delete: clears content/attachment (soft-deletes if replies exist)."""
    cursor = await conn.execute(
        "SELECT id, attachment_path FROM anime_comments WHERE id = %s", (comment_id,)
    )
    existing = await cursor.fetchone()
    if existing is None:
        raise LookupError("Комментарий не найден")
    attachment_path: str | None = existing["attachment_path"]
    replies_cursor = await conn.execute(
        "SELECT 1 FROM anime_comments WHERE parent_comment_id = %s LIMIT 1", (comment_id,)
    )
    has_replies = await replies_cursor.fetchone() is not None
    if has_replies:
        await conn.execute(
            "UPDATE anime_comments "
            "SET is_deleted = TRUE, body = '', attachment_path = NULL, attachment_kind = NULL "
            "WHERE id = %s",
            (comment_id,),
        )
    else:
        await conn.execute("DELETE FROM anime_comments WHERE id = %s", (comment_id,))
    return attachment_path


def _row_to_comment(row: dict[str, Any], *, viewer_user_id: int | None) -> AnimeComment:
    is_deleted = bool(row["is_deleted"])
    is_hidden = row["hidden_at"] is not None
    hide_body = is_deleted or (is_hidden and row["user_id"] != viewer_user_id)
    email = row["email"]
    nickname = row["nickname"]
    author = nickname or email.split("@", 1)[0]
    return AnimeComment(
        id=row["id"],
        user_id=row["user_id"],
        author=author,
        release_alias=row["release_alias"],
        episode_id=row["episode_id"],
        body="" if hide_body else row["body"],
        created_at=row["created_at"],
        parent_comment_id=row["parent_comment_id"],
        avatar_url=url_for(row.get("avatar_path")),
        avatar_initials=initials_for(nickname, email),
        attachment_path=None if hide_body else row.get("attachment_path"),
        attachment_kind=None if hide_body else row.get("attachment_kind"),
        updated_at=None if hide_body else row.get("updated_at"),
        is_deleted=is_deleted,
        is_hidden=is_hidden,
    )
