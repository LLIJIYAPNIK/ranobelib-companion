"""End-to-end Postgres + ASGI tests for manga comments, reports and moderation (PR 387)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db.manga_comments import (
    count_manga_comments_by_page,
    create_manga_comment,
    delete_manga_comment,
    edit_manga_comment,
    hide_manga_comment,
    list_manga_comments,
    purge_manga_comment,
    show_manga_comment,
)
from app.db.migrate import run_migrations
from app.db.users import create_user, mark_email_verified
from app.main import app
from tests.auth_helpers import register
from tests.db_reset import fresh_connection, reset_app_database


async def test_db_manga_comments_chapter_and_page_scopes_and_moderation() -> None:
    conn = await fresh_connection()
    try:
        await run_migrations(conn)
        u1 = await create_user(conn, "u1@example.com", "pw")
        u2 = await create_user(conn, "u2@example.com", "pw")

        # Chapter-level comment (page_number=0) + page-level comment (page_number=4) + reply
        c_ch = await create_manga_comment(
            conn,
            user_id=u1.id,
            slug_url="7965--chainsaw-man",
            volume="1",
            number="1",
            page_number=0,
            body="Отличная глава!",
        )
        c_pg = await create_manga_comment(
            conn,
            user_id=u1.id,
            slug_url="7965--chainsaw-man",
            volume="1",
            number="1",
            page_number=4,
            body="Этот кадр огонь",
        )
        reply = await create_manga_comment(
            conn,
            user_id=u2.id,
            slug_url="7965--chainsaw-man",
            volume="1",
            number="1",
            page_number=4,
            body="Согласен!",
            parent_comment_id=c_pg.id,
        )

        counts = await count_manga_comments_by_page(conn, "7965--chainsaw-man", "1", "1")
        assert counts == {0: 1, 4: 2}

        pg_tree = await list_manga_comments(conn, "7965--chainsaw-man", "1", "1", 4)
        assert len(pg_tree) == 1
        assert pg_tree[0].id == c_pg.id
        assert [r.id for r in pg_tree[0].replies] == [reply.id]

        # Edit & soft delete
        edited = await edit_manga_comment(
            conn, comment_id=c_ch.id, user_id=u1.id, body="Исправлено"
        )
        assert edited.body == "Исправлено"
        assert edited.updated_at is not None

        # Hide & show
        assert await hide_manga_comment(conn, c_ch.id, reason="spam") is not None
        assert await list_manga_comments(
            conn, "7965--chainsaw-man", "1", "1", 0, viewer_user_id=u2.id
        ) == []
        assert await show_manga_comment(conn, c_ch.id) is not None

        # Soft delete owner & purge moderator
        await delete_manga_comment(conn, comment_id=reply.id, user_id=u2.id)
        await purge_manga_comment(conn, c_ch.id)
    finally:
        await conn.close()


@pytest.fixture
def verified_clients(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, TestClient]]:
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    reset_app_database(monkeypatch)
    get_settings.cache_clear()

    with TestClient(app) as c1, TestClient(app) as c2:
        register(c1, "author@example.com")
        register(c2, "reporter@example.com")
        import asyncio

        async def _verify() -> None:
            conn = await fresh_connection()
            try:
                cur = await conn.execute("SELECT id FROM users")
                for row in await cur.fetchall():
                    await mark_email_verified(conn, row["id"])
            finally:
                await conn.close()

        asyncio.run(_verify())
        yield c1, c2

    get_settings.cache_clear()


def test_manga_comment_report_roundtrip(verified_clients: tuple[TestClient, TestClient]) -> None:
    c1, c2 = verified_clients
    created = c1.post(
        "/manga/7965--chainsaw-man/chapters/1/1/comments",
        data={"page_number": "2", "body": "Спойлер!"},
    )
    assert created.status_code == 201
    cid = created.json()["comment"]["id"]

    report = c2.post(
        "/reports",
        data={"target_type": "manga_comment", "target_id": str(cid), "reason": "spoiler"},
    )
    assert report.status_code == 201
