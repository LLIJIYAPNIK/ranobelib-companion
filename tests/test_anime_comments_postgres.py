"""End-to-end Postgres tests for anime comments and moderation (migration 0036, PR 376)."""

from __future__ import annotations

from app.db.anime_comments import (
    count_anime_comments,
    create_anime_comment,
    delete_anime_comment,
    edit_anime_comment,
    hide_anime_comment,
    list_anime_comments,
    purge_anime_comment,
    show_anime_comment,
)
from app.db.migrate import run_migrations
from app.db.reports import anime_comment_target
from app.db.users import create_user
from tests.db_reset import fresh_connection


async def test_db_anime_comments_lifecycle_and_moderation() -> None:
    conn = await fresh_connection()
    try:
        await run_migrations(conn)
        alice = await create_user(conn, "alice@example.com", "pw")
        bob = await create_user(conn, "bob@example.com", "pw")

        root = await create_anime_comment(
            conn,
            user_id=alice.id,
            release_alias="sousou-no-frieren",
            episode_id="ep-1",
            body="Отличная первая серия!",
        )
        reply = await create_anime_comment(
            conn,
            user_id=bob.id,
            release_alias="sousou-no-frieren",
            episode_id="ep-1",
            body="Согласен!",
            parent_comment_id=root.id,
        )
        rel_comment = await create_anime_comment(
            conn,
            user_id=alice.id,
            release_alias="sousou-no-frieren",
            episode_id="",
            body="Релиз целиком шикарный",
        )

        assert await count_anime_comments(conn, "sousou-no-frieren", "ep-1") == 2
        assert await count_anime_comments(conn, "sousou-no-frieren", "") == 1

        tree = await list_anime_comments(conn, "sousou-no-frieren", "ep-1")
        assert len(tree) == 1
        assert tree[0].id == root.id
        assert [r.id for r in tree[0].replies] == [reply.id]

        edited = await edit_anime_comment(
            conn, comment_id=root.id, user_id=alice.id, body="Пересмотрел — ещё лучше!"
        )
        assert edited.updated_at is not None

        # Moderator hide masks content for Bob, keeps it visible to Alice
        hidden_at = await hide_anime_comment(conn, root.id, reason="spoiler")
        assert hidden_at is not None
        target = await anime_comment_target(conn, root.id)
        assert target is not None and target.hidden is True

        bob_view = await list_anime_comments(
            conn, "sousou-no-frieren", "ep-1", viewer_user_id=bob.id
        )
        assert bob_view[0].body == ""
        assert bob_view[0].is_hidden is True

        alice_view = await list_anime_comments(
            conn, "sousou-no-frieren", "ep-1", viewer_user_id=alice.id
        )
        assert alice_view[0].body == "Пересмотрел — ещё лучше!"

        assert await show_anime_comment(conn, root.id) == hidden_at

        # Soft-delete reply and purge release comment
        await delete_anime_comment(conn, comment_id=reply.id, user_id=bob.id)
        assert await count_anime_comments(conn, "sousou-no-frieren", "ep-1") == 1

        await purge_anime_comment(conn, rel_comment.id)
        assert await count_anime_comments(conn, "sousou-no-frieren", "") == 0
    finally:
        await conn.close()
