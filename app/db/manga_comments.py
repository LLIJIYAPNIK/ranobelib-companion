"""Access to ``manga_comments`` (migration 0038, wave 43 PR 387).

Threaded comments for both whole manga chapters (``page_number == 0``) and individual
pages (``page_number >= 1``), mirroring ``app/db/anime_comments.py``'s edit, soft-delete,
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
class MangaComment:
    id: int
    user_id: int
    author: str
    slug_url: str
    volume: str
    number: str
    page_number: int
    body: str
    created_at: str
    parent_comment_id: int | None
    avatar_url: str | None
    avatar_initials: str
    panel_index: int | None = None
    attachment_path: str | None = None
    attachment_kind: str | None = None
    updated_at: str | None = None
    is_deleted: bool = False
    is_hidden: bool = False
    replies: list[MangaComment] = field(default_factory=list)

    @property
    def attachment_url(self) -> str | None:
        if not self.attachment_path:
            return None
        return f"/comment-attachments/{self.attachment_path}"


async def create_manga_comment(
    conn: AsyncConnection,
    *,
    user_id: int,
    slug_url: str,
    volume: str,
    number: str,
    page_number: int = 0,
    panel_index: int | None = None,
    body: str,
    parent_comment_id: int | None = None,
    attachment_path: str | None = None,
    attachment_kind: str | None = None,
) -> MangaComment:
    cleaned_body = body.strip()
    if not cleaned_body and not attachment_path:
        raise ValueError("Комментарий не может быть пустым")
    if len(cleaned_body) > MAX_COMMENT_LENGTH:
        raise ValueError(f"Комментарий длиннее {MAX_COMMENT_LENGTH} символов")
    safe_page = max(0, int(page_number))
    safe_panel: int | None = None
    if panel_index is not None:
        if safe_page <= 0:
            raise ValueError("Привязка к кадру доступна только для комментариев к странице")
        if int(panel_index) < 0:
            raise ValueError("Некорректный номер кадра")
        safe_panel = int(panel_index)

    if parent_comment_id is not None:
        cursor = await conn.execute(
            "SELECT 1 FROM manga_comments "
            "WHERE id = %s AND slug_url = %s AND volume = %s AND number = %s "
            "AND page_number = %s AND hidden_at IS NULL",
            (parent_comment_id, slug_url, volume, number, safe_page),
        )
        if await cursor.fetchone() is None:
            raise ValueError("Комментарий, на который вы отвечаете, не найден")

    created_at = datetime.now(UTC).isoformat()
    cursor = await conn.execute(
        "INSERT INTO manga_comments "
        "(user_id, slug_url, volume, number, page_number, panel_index, parent_comment_id, body, "
        "created_at, attachment_path, attachment_kind) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (
            user_id,
            slug_url,
            volume,
            number,
            safe_page,
            safe_panel,
            parent_comment_id,
            cleaned_body,
            created_at,
            attachment_path,
            attachment_kind,
        ),
    )
    row = await cursor.fetchone()
    assert row is not None
    comment = await get_manga_comment(conn, row["id"], viewer_user_id=user_id)
    assert comment is not None
    return comment


async def get_manga_comment(
    conn: AsyncConnection, comment_id: int, *, viewer_user_id: int | None = None
) -> MangaComment | None:
    cursor = await conn.execute(
        "SELECT c.*, u.email, u.nickname, u.avatar_path "
        "FROM manga_comments c "
        "JOIN users u ON u.id = c.user_id "
        "WHERE c.id = %s",
        (comment_id,),
    )
    row = await cursor.fetchone()
    if row is None:
        return None
    return _row_to_comment(row, viewer_user_id=viewer_user_id)


async def list_manga_comments(
    conn: AsyncConnection,
    slug_url: str,
    volume: str,
    number: str,
    page_number: int = 0,
    *,
    viewer_user_id: int | None = None,
) -> list[MangaComment]:
    cursor = await conn.execute(
        "SELECT c.*, u.email, u.nickname, u.avatar_path "
        "FROM manga_comments c "
        "JOIN users u ON u.id = c.user_id "
        "WHERE c.slug_url = %s AND c.volume = %s AND c.number = %s AND c.page_number = %s "
        "ORDER BY c.created_at ASC, c.id ASC",
        (slug_url, volume, number, max(0, int(page_number))),
    )
    rows = await cursor.fetchall()
    by_id: dict[int, MangaComment] = {}
    children_map: dict[int, list[int]] = {}
    root_ids: list[int] = []

    for row in rows:
        comment = _row_to_comment(row, viewer_user_id=viewer_user_id)
        by_id[comment.id] = comment
        if comment.parent_comment_id is None:
            root_ids.append(comment.id)
        else:
            children_map.setdefault(comment.parent_comment_id, []).append(comment.id)

    def _build_branch(cid: int) -> MangaComment | None:
        node = by_id[cid]
        child_nodes: list[MangaComment] = []
        for child_id in children_map.get(cid, ()):
            built = _build_branch(child_id)
            if built is not None:
                child_nodes.append(built)
        if node.is_hidden and node.user_id != viewer_user_id and not child_nodes:
            return None
        node.replies.extend(child_nodes)
        return node

    roots: list[MangaComment] = []
    for rid in root_ids:
        built = _build_branch(rid)
        if built is not None:
            roots.append(built)
    return roots


async def count_manga_comments_by_page(
    conn: AsyncConnection, slug_url: str, volume: str, number: str
) -> dict[int, int]:
    """Return {page_number: count} for all active comments in one chapter (0 = chapter-level)."""
    cursor = await conn.execute(
        "SELECT page_number, COUNT(*) AS n FROM manga_comments "
        "WHERE slug_url = %s AND volume = %s AND number = %s "
        "AND is_deleted = FALSE AND hidden_at IS NULL "
        "GROUP BY page_number",
        (slug_url, volume, number),
    )
    return {int(row["page_number"]): int(row["n"]) for row in await cursor.fetchall()}


async def count_manga_reviews(conn: AsyncConnection, slug_url: str) -> int:
    """Count top-level active reviews for a manga title (volume='', number='', page_number=0)."""
    cursor = await conn.execute(
        "SELECT COUNT(*) AS n FROM manga_comments "
        "WHERE slug_url = %s AND volume = '' AND number = '' AND page_number = 0 "
        "AND parent_comment_id IS NULL AND is_deleted = FALSE AND hidden_at IS NULL",
        (slug_url,),
    )
    row = await cursor.fetchone()
    return int(row["n"]) if row else 0


async def count_manga_comments_by_user(
    conn: AsyncConnection, user_id: int, *, include_hidden: bool = False
) -> int:
    """Count non-deleted manga comments by this user (hidden ones count only for owner)."""
    cursor = await conn.execute(
        "SELECT COUNT(*) AS n FROM manga_comments "
        "WHERE user_id = %s AND is_deleted = FALSE AND (hidden_at IS NULL OR %s)",
        (user_id, include_hidden),
    )
    row = await cursor.fetchone()
    return int(row["n"]) if row else 0


async def list_recent_manga_comments_by_user(
    conn: AsyncConnection, user_id: int, limit: int = 3
) -> list[RecentComment]:
    """Recent non-deleted, non-hidden manga comments by this user for friend activity."""
    cursor = await conn.execute(
        "SELECT id, body, created_at, slug_url, volume, number, page_number "
        "FROM manga_comments "
        "WHERE user_id = %s AND is_deleted = FALSE AND hidden_at IS NULL AND body <> '' "
        "ORDER BY created_at DESC LIMIT %s",
        (user_id, limit),
    )
    rows = await cursor.fetchall()
    out: list[RecentComment] = []
    for row in rows:
        if not row["volume"] and not row["number"]:
            href = f"/manga/{quote(row['slug_url'], safe='')}#manga-reviews"
        else:
            base = (
                f"/manga/{quote(row['slug_url'], safe='')}/chapters/"
                f"{quote(str(row['volume']), safe='')}/{quote(str(row['number']), safe='')}"
            )
            page_num = int(row["page_number"] or 0)
            href = f"{base}?page={page_num}" if page_num > 1 else base
        out.append(
            RecentComment(
                id=row["id"],
                body_excerpt=_feed_excerpt(row["body"]),
                created_at=row["created_at"],
                slug_url=row["slug_url"],
                volume=row["volume"],
                number=row["number"],
                branch_id="",
                media_kind="manga",
                custom_url=href,
            )
        )
    return out


async def latest_manga_comment_by_users(
    conn: AsyncConnection, user_ids: list[int]
) -> dict[int, RecentComment]:
    """Batch version of ``list_recent_manga_comments_by_user(..., limit=1)``."""
    if not user_ids:
        return {}
    cursor = await conn.execute(
        "SELECT DISTINCT ON (user_id) user_id, id, body, created_at, slug_url, volume, "
        "number, page_number "
        "FROM manga_comments "
        "WHERE user_id = ANY(%s) AND is_deleted = FALSE AND hidden_at IS NULL AND body <> '' "
        "ORDER BY user_id, created_at DESC, id DESC",
        (user_ids,),
    )
    rows = await cursor.fetchall()
    out: dict[int, RecentComment] = {}
    for row in rows:
        if not row["volume"] and not row["number"]:
            href = f"/manga/{quote(row['slug_url'], safe='')}#manga-reviews"
        else:
            base = (
                f"/manga/{quote(row['slug_url'], safe='')}/chapters/"
                f"{quote(str(row['volume']), safe='')}/{quote(str(row['number']), safe='')}"
            )
            page_num = int(row["page_number"] or 0)
            href = f"{base}?page={page_num}" if page_num > 1 else base
        out[int(row["user_id"])] = RecentComment(
            id=row["id"],
            body_excerpt=_feed_excerpt(row["body"]),
            created_at=row["created_at"],
            slug_url=row["slug_url"],
            volume=row["volume"],
            number=row["number"],
            branch_id="",
            media_kind="manga",
            custom_url=href,
        )
    return out


async def edit_manga_comment(
    conn: AsyncConnection,
    *,
    comment_id: int,
    user_id: int,
    body: str,
) -> MangaComment:
    cleaned_body = body.strip()
    if len(cleaned_body) > MAX_COMMENT_LENGTH:
        raise ValueError(f"Комментарий длиннее {MAX_COMMENT_LENGTH} символов")

    cursor = await conn.execute(
        "SELECT user_id, is_deleted, hidden_at, attachment_path "
        "FROM manga_comments WHERE id = %s",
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
        "UPDATE manga_comments SET body = %s, updated_at = %s WHERE id = %s",
        (cleaned_body, updated_at, comment_id),
    )
    updated = await get_manga_comment(conn, comment_id, viewer_user_id=user_id)
    assert updated is not None
    return updated


async def delete_manga_comment(
    conn: AsyncConnection,
    *,
    comment_id: int,
    user_id: int,
) -> str | None:
    cursor = await conn.execute(
        "SELECT user_id, is_deleted, attachment_path FROM manga_comments WHERE id = %s",
        (comment_id,),
    )
    existing = await cursor.fetchone()
    if existing is None or existing["is_deleted"]:
        raise LookupError("Комментарий не найден")
    if existing["user_id"] != user_id:
        raise PermissionError("Удалить можно только свои комментарии")

    attachment_path: str | None = existing["attachment_path"]
    await conn.execute(
        "UPDATE manga_comments "
        "SET is_deleted = TRUE, body = '', attachment_path = NULL, attachment_kind = NULL "
        "WHERE id = %s",
        (comment_id,),
    )
    return attachment_path


async def hide_manga_comment(
    conn: AsyncConnection, comment_id: int, reason: str | None = None
) -> str | None:
    now = datetime.now(UTC).isoformat()
    cursor = await conn.execute(
        "UPDATE manga_comments SET hidden_at = %s, hidden_reason = %s "
        "WHERE id = %s AND hidden_at IS NULL AND is_deleted = FALSE "
        "RETURNING hidden_at",
        (now, (reason or "").strip() or None, comment_id),
    )
    row = await cursor.fetchone()
    return row["hidden_at"] if row is not None else None


async def show_manga_comment(conn: AsyncConnection, comment_id: int) -> str | None:
    cursor = await conn.execute(
        "SELECT hidden_at FROM manga_comments WHERE id = %s AND hidden_at IS NOT NULL",
        (comment_id,),
    )
    existing = await cursor.fetchone()
    if existing is None:
        return None
    await conn.execute(
        "UPDATE manga_comments SET hidden_at = NULL, hidden_reason = NULL WHERE id = %s",
        (comment_id,),
    )
    return existing["hidden_at"]


async def purge_manga_comment(conn: AsyncConnection, comment_id: int) -> str | None:
    cursor = await conn.execute(
        "SELECT id, attachment_path FROM manga_comments WHERE id = %s", (comment_id,)
    )
    existing = await cursor.fetchone()
    if existing is None:
        raise LookupError("Комментарий не найден")
    attachment_path: str | None = existing["attachment_path"]
    replies_cursor = await conn.execute(
        "SELECT 1 FROM manga_comments WHERE parent_comment_id = %s LIMIT 1", (comment_id,)
    )
    has_replies = await replies_cursor.fetchone() is not None
    if has_replies:
        await conn.execute(
            "UPDATE manga_comments "
            "SET is_deleted = TRUE, body = '', attachment_path = NULL, attachment_kind = NULL "
            "WHERE id = %s",
            (comment_id,),
        )
    else:
        await conn.execute("DELETE FROM manga_comments WHERE id = %s", (comment_id,))
    return attachment_path


def _row_to_comment(row: dict[str, Any], *, viewer_user_id: int | None) -> MangaComment:
    is_deleted = bool(row["is_deleted"])
    is_hidden = row["hidden_at"] is not None
    hide_body = is_deleted or (is_hidden and row["user_id"] != viewer_user_id)
    email = row["email"]
    nickname = row["nickname"]
    author = nickname or email.split("@", 1)[0]
    return MangaComment(
        id=row["id"],
        user_id=row["user_id"],
        author=author,
        slug_url=row["slug_url"],
        volume=row["volume"],
        number=row["number"],
        page_number=int(row["page_number"]),
        panel_index=int(row["panel_index"]) if row.get("panel_index") is not None else None,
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
