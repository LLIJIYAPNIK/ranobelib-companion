"""Access to the ``comments`` table (migrations/0011_comments.sql) - PR 133's threaded
comments on a paragraph.

Keyed the same way PR 131/132 already identify a paragraph: slug_url/volume/number/
branch_id (denormalized, same reasoning as app/db/reactions.py - there's no local
chapters table to hold a real foreign key to) plus the paragraph's own index among
``.reader-content``'s children. ``parent_comment_id`` is a nullable self-reference,
present from the start rather than bolted on later - the roadmap is explicit that nested
replies are part of the initial feature, not a follow-up.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from psycopg import AsyncConnection

from app.auth.avatar import initials_for, url_for

MAX_COMMENT_LENGTH = 2000


@dataclass(frozen=True)
class Comment:
    id: int
    user_id: int
    author: str
    body: str
    created_at: str
    parent_comment_id: int | None
    # PR 147: the same picture-or-initials pairing avatar_url(user)/avatar_initials(user)
    # give Jinja templates, precomputed here since comments render client-side from JSON
    # rather than through those Jinja globals - avatar_initials is always present so the
    # client never needs its own copy of initials_for()'s segment-splitting logic.
    avatar_url: str | None
    avatar_initials: str
    # PR 150: the converted (GIF -> silent looping mp4, app/gif_video.py) attachment a
    # comment can carry - attachment_kind is "gif" for now; a bare filename under
    # Settings.comment_attachment_dir, not a URL (attachment_url below is what callers
    # actually render, same url_for()-style split as avatar_path/avatar_url).
    attachment_path: str | None = None
    attachment_kind: str | None = None
    # PR 172: set once the comment's body has been overwritten by edit_comment() - renders
    # as the "(изменено)" mark next to .paragraph-comment__time. Left unset (None) by
    # create_comment() itself; a comment is never "edited" the moment it's created.
    updated_at: str | None = None
    # PR 172: soft-delete flag - delete_comment() sets this and clears body/attachment
    # rather than removing the row, so replies (parent_comment_id) never point at a
    # vanished comment. The client renders a "Комментарий удалён" placeholder instead of
    # this comment's own (now-empty) body/attachment.
    is_deleted: bool = False
    # PR 350: hidden by the admin («Скрыть» in /admin/comments). Only its author still
    # gets the body - for anyone else list_comments_for_paragraph() drops it, or blanks it
    # into a «Комментарий скрыт» placeholder when other people's replies hang under it.
    is_hidden: bool = False
    replies: list[Comment] = field(default_factory=list)

    @property
    def attachment_url(self) -> str | None:
        if not self.attachment_path:
            return None
        return f"/comment-attachments/{self.attachment_path}"


async def create_comment(
    conn: AsyncConnection,
    user_id: int,
    slug_url: str,
    volume: str,
    number: str,
    branch_id: str,
    paragraph_index: int,
    body: str,
    parent_comment_id: int | None = None,
    attachment_path: str | None = None,
    attachment_kind: str | None = None,
) -> Comment:
    """Raises ValueError for an oversized body, or a `parent_comment_id` that isn't
    actually a comment on this same paragraph (a stale or tampered form field) - the
    caller (app/api/chapters.py) turns that into a 400, the same defensive shape as
    reactions' emoji-not-in-ALLOWED_EMOJI check.

    An empty body is only rejected when there's no `attachment_path` either (PR 150) - a
    comment can be just a GIF with no caption text, but never fully empty."""
    body = body.strip()
    if not body and not attachment_path:
        raise ValueError("Комментарий не может быть пустым")
    if len(body) > MAX_COMMENT_LENGTH:
        raise ValueError(f"Комментарий длиннее {MAX_COMMENT_LENGTH} символов")

    if parent_comment_id is not None:
        cursor = await conn.execute(
            "SELECT 1 FROM comments WHERE id = %s AND slug_url = %s AND volume = %s "
            "AND number = %s AND branch_id = %s AND paragraph_index = %s "
            "AND hidden_at IS NULL",
            (parent_comment_id, slug_url, volume, number, branch_id, paragraph_index),
        )
        parent = await cursor.fetchone()
        if parent is None:
            raise ValueError("Комментарий, на который вы отвечаете, не найден")

    created_at = datetime.now(UTC).isoformat()
    cursor = await conn.execute(
        "INSERT INTO comments "
        "(user_id, slug_url, volume, number, branch_id, paragraph_index, "
        "parent_comment_id, body, created_at, attachment_path, attachment_kind) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (
            user_id,
            slug_url,
            volume,
            number,
            branch_id,
            paragraph_index,
            parent_comment_id,
            body,
            created_at,
            attachment_path,
            attachment_kind,
        ),
    )
    row = await cursor.fetchone()
    assert row is not None  # just inserted
    cursor = await conn.execute(
        "SELECT nickname, email, avatar_path FROM users WHERE id = %s", (user_id,)
    )
    author_row = await cursor.fetchone()
    author = (author_row["nickname"] or author_row["email"]) if author_row else "?"
    return Comment(
        id=row["id"],
        user_id=user_id,
        author=author,
        body=body,
        created_at=created_at,
        parent_comment_id=parent_comment_id,
        attachment_path=attachment_path,
        attachment_kind=attachment_kind,
        avatar_url=url_for(author_row["avatar_path"]) if author_row else None,
        avatar_initials=initials_for(author_row["nickname"], author_row["email"])
        if author_row
        else "?",
    )


async def edit_comment(conn: AsyncConnection, comment_id: int, user_id: int, body: str) -> bool:
    """Overwrites a comment's own body in place. True if a row was actually updated - the
    UPDATE is scoped by both `id` and `user_id`, the same ownership-scoped shape as
    app/db/notifications.py's mark_notification_read()/delete_notification(), so editing
    someone else's comment id updates nothing and the caller turns that into a 404, never a
    403 that would confirm the id exists. Also excludes an already soft-deleted comment
    (delete_comment() below) - there's nothing left to edit once it's gone.

    Raises ValueError for an oversized body, or an empty one when the comment has no
    attachment to fall back on being "just a picture" - same rule create_comment() applies
    when the comment is first posted."""
    body = body.strip()
    if len(body) > MAX_COMMENT_LENGTH:
        raise ValueError(f"Комментарий длиннее {MAX_COMMENT_LENGTH} символов")
    if not body:
        cursor = await conn.execute(
            "SELECT attachment_path FROM comments WHERE id = %s", (comment_id,)
        )
        row = await cursor.fetchone()
        if row is None or not row["attachment_path"]:
            raise ValueError("Комментарий не может быть пустым")

    updated_at = datetime.now(UTC).isoformat()
    cursor = await conn.execute(
        "UPDATE comments SET body = %s, updated_at = %s "
        "WHERE id = %s AND user_id = %s AND is_deleted = 0",
        (body, updated_at, comment_id, user_id),
    )
    return cursor.rowcount > 0


async def delete_comment(conn: AsyncConnection, comment_id: int, user_id: int) -> bool:
    """Soft-deletes a comment: True if a row was actually updated, same ownership-scoped
    UPDATE...WHERE id = %s AND user_id = %s shape as edit_comment() above.

    Deliberately never a hard DELETE, and deliberately leaves any reply rows alone - the
    roadmap calls out that a hard delete would force a choice about the comment's existing
    replies (orphan them, or cascade-delete a whole subtree over one deleted root). Flipping
    `is_deleted` instead sidesteps that choice entirely: the row - and the thread structure
    depending on its id via parent_comment_id - stays exactly where it is, and body/
    attachment are cleared (not just hidden behind the flag) so no content survives for a
    client that forgets to check it before rendering. The client (paragraph-menu.js) renders
    a "Комментарий удалён" placeholder in its place while still showing any replies
    underneath, same as most forums/Reddit."""
    updated_at = datetime.now(UTC).isoformat()
    cursor = await conn.execute(
        "UPDATE comments SET is_deleted = 1, body = '', attachment_path = NULL, "
        "attachment_kind = NULL, updated_at = %s "
        "WHERE id = %s AND user_id = %s AND is_deleted = 0",
        (updated_at, comment_id, user_id),
    )
    return cursor.rowcount > 0


# --- the admin panel's moderation (PR 350) --------------------------------------------------


async def hide_comment(conn: AsyncConnection, comment_id: int) -> str | None:
    """«Скрыть»: the comment stays, but only its author still sees it (see
    list_comments_for_paragraph()). Returns the new hidden_at, or None when there's
    nothing to hide - no such comment, already hidden, or deleted."""
    hidden_at = datetime.now(UTC).isoformat()
    cursor = await conn.execute(
        "UPDATE comments SET hidden_at = %s "
        "WHERE id = %s AND hidden_at IS NULL AND is_deleted = 0 RETURNING hidden_at",
        (hidden_at, comment_id),
    )
    row = await cursor.fetchone()
    return row["hidden_at"] if row else None


async def show_comment(conn: AsyncConnection, comment_id: int) -> str | None:
    """«Показать»: undoes hide_comment(). Returns the hidden_at it had, or None if it
    wasn't hidden."""
    async with conn.transaction():
        cursor = await conn.execute(
            "SELECT hidden_at FROM comments WHERE id = %s FOR UPDATE", (comment_id,)
        )
        row = await cursor.fetchone()
        if row is None or row["hidden_at"] is None:
            return None
        await conn.execute("UPDATE comments SET hidden_at = NULL WHERE id = %s", (comment_id,))
    return row["hidden_at"]


@dataclass(frozen=True)
class PurgedComment:
    """What «Удалить навсегда» took away. ``removed`` is False when replies hung under the
    comment: then its row stays as a «Комментарий удалён» placeholder, wiped the same way
    delete_comment() wipes one, so other people's replies keep their thread."""

    user_id: int
    body: str
    attachment_path: str | None
    was_hidden: bool
    removed: bool


async def purge_comment(conn: AsyncConnection, comment_id: int) -> PurgedComment | None:
    """«Удалить навсегда»: the text, the attachment reference, its reactions and the
    notifications about them go. The row itself goes too, unless replies hang under it
    (see PurgedComment). None if there's no such comment. Removing the attachment's file
    is the caller's job, after this commits (app/comment_attachment.py)."""
    async with conn.transaction():
        cursor = await conn.execute(
            "SELECT user_id, body, attachment_path, hidden_at, "
            "EXISTS (SELECT 1 FROM comments r WHERE r.parent_comment_id = c.id) AS replied "
            "FROM comments c WHERE id = %s FOR UPDATE",
            (comment_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        await conn.execute("DELETE FROM comment_reactions WHERE comment_id = %s", (comment_id,))
        await conn.execute("DELETE FROM notifications WHERE comment_id = %s", (comment_id,))
        if row["replied"]:
            await conn.execute(
                "UPDATE comments SET is_deleted = 1, body = '', attachment_path = NULL, "
                "attachment_kind = NULL, hidden_at = NULL, updated_at = %s WHERE id = %s",
                (datetime.now(UTC).isoformat(), comment_id),
            )
        else:
            await conn.execute("DELETE FROM comments WHERE id = %s", (comment_id,))
    return PurgedComment(
        user_id=row["user_id"],
        body=row["body"],
        attachment_path=row["attachment_path"],
        was_hidden=row["hidden_at"] is not None,
        removed=not row["replied"],
    )


async def list_comments_for_paragraph(
    conn: AsyncConnection,
    slug_url: str,
    volume: str,
    number: str,
    branch_id: str,
    paragraph_index: int,
    viewer_id: int | None = None,
) -> list[Comment]:
    """Root comments with their replies already nested inside (reddit-style), not a flat
    list - the client renders exactly this shape with indentation by depth, no tree of
    its own to build.

    PR 350: a hidden comment reaches only its author (`viewer_id`) intact. For everyone
    else it's left out, unless replies still visible to them hang under it - then it stays
    as an empty placeholder (no body, no attachment) so the thread keeps its shape, the
    same way a deleted comment does."""
    cursor = await conn.execute(
        "SELECT comments.id, comments.user_id, comments.body, comments.created_at, "
        "comments.parent_comment_id, comments.attachment_path, comments.attachment_kind, "
        "comments.updated_at, comments.is_deleted, comments.hidden_at, "
        "users.nickname, users.email, users.avatar_path "
        "FROM comments JOIN users ON users.id = comments.user_id "
        "WHERE comments.slug_url = %s AND comments.volume = %s AND comments.number = %s "
        "AND comments.branch_id = %s AND comments.paragraph_index = %s "
        # Two comments in the same clock tick (it happens on Windows) keep posting order.
        "ORDER BY comments.created_at ASC, comments.id ASC",
        (slug_url, volume, number, branch_id, paragraph_index),
    )
    rows = await cursor.fetchall()

    nodes: dict[int, Comment] = {}
    for row in rows:
        hidden = row["hidden_at"] is not None
        # Not the author's: nothing of a hidden comment's content leaves the database.
        blank = hidden and row["user_id"] != viewer_id
        nodes[row["id"]] = Comment(
            id=row["id"],
            user_id=row["user_id"],
            author=row["nickname"] or row["email"],
            body="" if blank else row["body"],
            created_at=row["created_at"],
            parent_comment_id=row["parent_comment_id"],
            avatar_url=url_for(row["avatar_path"]),
            avatar_initials=initials_for(row["nickname"], row["email"]),
            attachment_path=None if blank else row["attachment_path"],
            attachment_kind=None if blank else row["attachment_kind"],
            updated_at=None if blank else row["updated_at"],
            is_deleted=bool(row["is_deleted"]),
            is_hidden=hidden,
        )
    roots: list[Comment] = []
    for row in rows:
        node = nodes[row["id"]]
        parent_id = row["parent_comment_id"]
        # A parent outside this same paragraph can't happen through create_comment()'s own
        # validation above, but falling back to a root comment rather than raising keeps
        # this read path robust regardless (e.g. against a row from before that check
        # existed).
        if parent_id is not None and parent_id in nodes:
            nodes[parent_id].replies.append(node)
        else:
            roots.append(node)
    return _without_hidden(roots, viewer_id)


def _without_hidden(comments: list[Comment], viewer_id: int | None) -> list[Comment]:
    """`comments` minus the hidden ones `viewer_id` may not see and that have nothing
    visible under them - bottom-up, so a hidden reply chain disappears whole."""
    kept = []
    for comment in comments:
        comment.replies[:] = _without_hidden(comment.replies, viewer_id)
        if comment.is_hidden and comment.user_id != viewer_id and not comment.replies:
            continue
        kept.append(comment)
    return kept


async def count_comments_for_paragraph(
    conn: AsyncConnection,
    slug_url: str,
    volume: str,
    number: str,
    branch_id: str,
    paragraph_index: int,
    viewer_id: int | None = None,
) -> int:
    """Every comment under this paragraph, replies included - what "N комментариев" counts.
    PR 350: a hidden one counts only for its author (`viewer_id`)."""
    cursor = await conn.execute(
        "SELECT COUNT(*) AS n FROM comments "
        "WHERE slug_url = %s AND volume = %s AND number = %s AND branch_id = %s "
        "AND paragraph_index = %s AND (hidden_at IS NULL OR user_id = %s)",
        (slug_url, volume, number, branch_id, paragraph_index, viewer_id),
    )
    row = await cursor.fetchone()
    return row["n"]


async def count_comments(
    conn: AsyncConnection,
    slug_url: str,
    volume: str,
    number: str,
    branch_id: str,
    viewer_id: int | None = None,
) -> dict[int, int]:
    """Aggregated comment counts per paragraph for the whole chapter in one query - same
    "one bulk fetch on load, not one per paragraph" reasoning as
    app/db/reactions.py's count_reactions(). PR 350: hidden comments count only for their
    author (`viewer_id`)."""
    cursor = await conn.execute(
        "SELECT paragraph_index, COUNT(*) AS n FROM comments "
        "WHERE slug_url = %s AND volume = %s AND number = %s AND branch_id = %s "
        "AND (hidden_at IS NULL OR user_id = %s) "
        "GROUP BY paragraph_index",
        (slug_url, volume, number, branch_id, viewer_id),
    )
    rows = await cursor.fetchall()
    return {row["paragraph_index"]: row["n"] for row in rows}


async def count_comments_by_user(
    conn: AsyncConnection, user_id: int, include_hidden: bool = False
) -> int:
    """Every comment this user has ever posted, across every title/chapter/paragraph -
    PR 135's profile page counter, not scoped to any one paragraph the way the two
    functions above are. PR 350: the ones the admin hid count only when the owner looks
    (`include_hidden`)."""
    cursor = await conn.execute(
        "SELECT COUNT(*) AS n FROM comments WHERE user_id = %s AND (hidden_at IS NULL OR %s)",
        (user_id, include_hidden),
    )
    row = await cursor.fetchone()
    return row["n"]


# PR 200: how much of a comment's body shows up in the friend-activity feed on the home
# page - same "truncate with an ellipsis past this length" idea as notifications.py's own
# COMMENT_EXCERPT_LENGTH, just a separate constant since that one is private to that module.
_FEED_EXCERPT_LENGTH = 140


@dataclass(frozen=True)
class RecentComment:
    """One entry in PR 200's friend-activity feed - a flat, trimmed view of a comment (no
    author/replies/attachment, unlike Comment above) since the feed only ever lists the
    viewer's own friends' comments one by one, each already labelled with that friend's
    name by the card it renders inside."""

    id: int
    body_excerpt: str
    created_at: str
    slug_url: str
    volume: str
    number: str
    branch_id: str
    media_kind: str = "ranobe"
    custom_url: str | None = None

    @property
    def url(self) -> str:
        """Link to the chapter/episode where this comment lives."""
        if self.custom_url:
            return self.custom_url
        url = f"/titles/{self.slug_url}/chapters/{self.volume}/{self.number}"
        if self.branch_id:
            url += f"?branch_id={self.branch_id}"
        return url


async def list_recent_comments_by_user(
    conn: AsyncConnection, user_id: int, limit: int = 3
) -> list[RecentComment]:
    """This user's own most recent comments, newest first, soft-deleted and (PR 350)
    hidden ones excluded - PR 200's friend-activity feed, not scoped to any one
    paragraph/chapter the way list_comments_for_paragraph() is."""
    cursor = await conn.execute(
        "SELECT id, body, created_at, slug_url, volume, number, branch_id FROM comments "
        "WHERE user_id = %s AND is_deleted = 0 AND hidden_at IS NULL "
        "ORDER BY created_at DESC LIMIT %s",
        (user_id, limit),
    )
    rows = await cursor.fetchall()
    return [
        RecentComment(
            id=row["id"],
            body_excerpt=_feed_excerpt(row["body"]),
            created_at=row["created_at"],
            slug_url=row["slug_url"],
            volume=row["volume"],
            number=row["number"],
            branch_id=row["branch_id"],
        )
        for row in rows
    ]


async def latest_comment_by_users(
    conn: AsyncConnection, user_ids: list[int]
) -> dict[int, RecentComment]:
    """Batch version of ``list_recent_comments_by_user(..., limit=1)`` across multiple users."""
    if not user_ids:
        return {}
    cursor = await conn.execute(
        "SELECT DISTINCT ON (user_id) user_id, id, body, created_at, slug_url, volume, "
        "number, branch_id "
        "FROM comments "
        "WHERE user_id = ANY(%s) AND is_deleted = 0 AND hidden_at IS NULL "
        "ORDER BY user_id, created_at DESC, id DESC",
        (user_ids,),
    )
    rows = await cursor.fetchall()
    return {
        int(row["user_id"]): RecentComment(
            id=row["id"],
            body_excerpt=_feed_excerpt(row["body"]),
            created_at=row["created_at"],
            slug_url=row["slug_url"],
            volume=row["volume"],
            number=row["number"],
            branch_id=row["branch_id"],
        )
        for row in rows
    }


def _feed_excerpt(body: str) -> str:
    if len(body) <= _FEED_EXCERPT_LENGTH:
        return body
    return body[:_FEED_EXCERPT_LENGTH].rstrip() + "…"
