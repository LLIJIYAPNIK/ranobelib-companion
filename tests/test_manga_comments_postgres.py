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
from app.db.users import create_user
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
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    reset_app_database(monkeypatch)
    get_settings.cache_clear()

    with TestClient(app) as test_client:
        yield test_client

    get_settings.cache_clear()


def test_manga_comment_report_roundtrip(client: TestClient) -> None:
    register(client, "author@example.com")
    created = client.post(
        "/manga/7965--chainsaw-man/chapters/1/1/comments",
        data={"page_number": "2", "body": "Спойлер!"},
    )
    assert created.status_code == 201
    cid = created.json()["comment"]["id"]

    register(client, "reporter@example.com")
    report = client.post(
        "/reports",
        data={"target_type": "manga_comment", "target_id": str(cid), "reason": "spoiler"},
    )
    assert report.status_code == 201


def test_manga_panel_comments_reactions_and_reviews_roundtrip(client: TestClient) -> None:
    register(client, "reviewer@example.com")

    # Panel comment on page 5, frame index 2
    p_res = client.post(
        "/manga/7965--chainsaw-man/chapters/1/1/comments",
        data={"page_number": "5", "panel_index": "2", "body": "Крутой разворот в 3-м кадре"},
    )
    assert p_res.status_code == 201
    pcid = p_res.json()["comment"]["id"]
    assert p_res.json()["comment"]["panel_index"] == 2

    # Like & switch to dislike on panel comment
    like_res = client.post(
        f"/manga/7965--chainsaw-man/comments/{pcid}/reaction",
        json={"value": 1},
    )
    assert like_res.status_code == 200
    assert like_res.json()["likes"] == 1
    assert like_res.json()["dislikes"] == 0

    dislike_res = client.post(
        f"/manga/7965--chainsaw-man/comments/{pcid}/reaction",
        json={"value": -1},
    )
    assert dislike_res.status_code == 200
    assert dislike_res.json()["likes"] == 0
    assert dislike_res.json()["dislikes"] == 1

    # Chapter-level comment with panel_index is rejected cleanly
    bad_panel = client.post(
        "/manga/7965--chainsaw-man/chapters/1/1/comments",
        data={"page_number": "0", "panel_index": "1", "body": "Не должно пройти"},
    )
    assert bad_panel.status_code == 400

    # Title-level review + dislike + reply
    rev = client.post(
        "/manga/7965--chainsaw-man/reviews",
        data={"body": "Отличная динамика и запоминающиеся персонажи."},
    )
    assert rev.status_code == 201
    rev_id = rev.json()["review"]["id"]

    rev_vote = client.post(
        f"/manga/7965--chainsaw-man/comments/{rev_id}/reaction",
        json={"value": -1},
    )
    assert rev_vote.status_code == 200
    assert rev_vote.json()["dislikes"] == 1

    revs = client.get("/manga/7965--chainsaw-man/reviews")
    assert revs.status_code == 200
    data = revs.json()
    assert data["count"] == 1
    assert data["reviews"][0]["id"] == rev_id
    assert data["reviews"][0]["dislikes"] == 1
