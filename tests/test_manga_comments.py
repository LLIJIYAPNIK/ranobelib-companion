"""Unit and ASGI tests for manga chapter/page comments (wave 43, PR 387)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import Request
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from app.db.connection import get_connection
from app.db.manga_comments import MangaComment
from app.db.users import User
from app.main import app

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app, raise_server_exceptions=False)


def _user(*, verified: bool = True, uid: int = 10) -> User:
    return User(
        id=uid,
        email="manga@example.com",
        password_hash="x",
        created_at="2026-01-01T00:00:00+00:00",
        nickname="MangaFan",
        email_verified_at="2026-01-01T00:00:00+00:00" if verified else None,
    )


def _sample_comment(*, cid: int = 1, page_number: int = 3, uid: int = 10) -> MangaComment:
    return MangaComment(
        id=cid,
        user_id=uid,
        author="MangaFan",
        slug_url="7965--chainsaw-man",
        volume="1",
        number="1",
        page_number=page_number,
        body="**Классный фрейм!**",
        created_at="2026-01-01T12:00:00+00:00",
        parent_comment_id=None,
        avatar_url=None,
        avatar_initials="MF",
    )


def test_list_create_edit_delete_manga_comments_asgi() -> None:
    user = _user()

    async def _dep_user(request: Request) -> User:
        request.state.current_user = user
        return user

    async def _fake_conn():
        yield object()

    app.dependency_overrides[get_current_user] = _dep_user
    app.dependency_overrides[get_connection] = _fake_conn
    try:
        with (
            patch(
                "app.api.manga.list_manga_comments",
                AsyncMock(return_value=[_sample_comment(page_number=3)]),
            ),
            patch(
                "app.api.manga.count_manga_comments_by_page",
                AsyncMock(return_value={0: 2, 3: 1}),
            ),
        ):
            r = client.get("/manga/7965--chainsaw-man/chapters/1/1/comments?page_number=3")
        assert r.status_code == 200
        body = r.json()
        assert body["chapter_count"] == 2
        assert body["page_count"] == 1
        assert "<strong>Классный фрейм!</strong>" in body["comments"][0]["body_html"]

        with patch(
            "app.api.manga.create_manga_comment",
            AsyncMock(return_value=_sample_comment(cid=5, page_number=3)),
        ):
            created = client.post(
                "/manga/7965--chainsaw-man/chapters/1/1/comments",
                data={"page_number": "3", "body": "**Классный фрейм!**"},
            )
        assert created.status_code == 201
        assert created.json()["comment"]["page_number"] == 3

        with patch(
            "app.api.manga.edit_manga_comment",
            AsyncMock(return_value=_sample_comment(cid=5, page_number=3)),
        ):
            edited = client.patch(
                "/manga/7965--chainsaw-man/comments/5",
                json={"body": "Обновлено"},
            )
        assert edited.status_code == 200

        with patch("app.api.manga.delete_manga_comment", AsyncMock(return_value=None)):
            deleted = client.delete("/manga/7965--chainsaw-man/comments/5")
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "id": 5}
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_connection, None)


def test_manga_comments_require_auth_and_verified_email() -> None:
    async def _fake_conn():
        yield object()

    async def _guest(request: Request):
        request.state.current_user = None
        return None

    app.dependency_overrides[get_current_user] = _guest
    app.dependency_overrides[get_connection] = _fake_conn
    try:
        anon = client.post(
            "/manga/7965--chainsaw-man/chapters/1/1/comments",
            data={"page_number": "0", "body": "Hi"},
        )
        assert anon.status_code == 401

        unverified = _user(verified=False)

        async def _unv(request: Request) -> User:
            request.state.current_user = unverified
            return unverified

        app.dependency_overrides[get_current_user] = _unv
        denied = client.post(
            "/manga/7965--chainsaw-man/chapters/1/1/comments",
            data={"page_number": "0", "body": "Hi"},
        )
        assert denied.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_connection, None)


def test_manga_comments_js_contracts() -> None:
    js = (ROOT / "app/static/js/manga-comments.js").read_text(encoding="utf-8")
    assert "mg:pagechange" in js
    assert "mg:panelchange" in js
    assert "jumpToPanel" in js
    assert 'data-report-target' not in js or 'manga_comment' in js
    assert '"manga_comment"' in js
    assert "window.bottomSheet.open(" in js
    assert "readAsDataURL" not in js


def test_manga_frame_comment_reaction_and_reviews_asgi() -> None:
    user = _user()

    async def _dep_user(request: Request) -> User:
        request.state.current_user = user
        return user

    async def _fake_conn():
        yield object()

    app.dependency_overrides[get_current_user] = _dep_user
    app.dependency_overrides[get_connection] = _fake_conn
    try:
        panel_comment = MangaComment(
            id=11,
            user_id=user.id,
            author="MangaFan",
            slug_url="7965--chainsaw-man",
            volume="1",
            number="1",
            page_number=4,
            panel_index=2,
            body="Отличный фрейм",
            created_at="2026-01-01T12:00:00+00:00",
            parent_comment_id=None,
            avatar_url=None,
            avatar_initials="MF",
        )
        with patch(
            "app.api.manga.create_manga_comment",
            AsyncMock(return_value=panel_comment),
        ) as create_mock:
            res = client.post(
                "/manga/7965--chainsaw-man/chapters/1/1/comments",
                data={"page_number": "4", "panel_index": "2", "body": "Отличный фрейм"},
            )
        assert res.status_code == 201
        assert res.json()["comment"]["panel_index"] == 2
        assert create_mock.await_args.kwargs["panel_index"] == 2

        with (
            patch("app.api.manga.toggle_manga_comment_reaction", AsyncMock(return_value=-1)),
            patch(
                "app.api.manga.count_reactions_for_manga_comment",
                AsyncMock(return_value={"like": 3, "dislike": 1}),
            ),
        ):
            react = client.post(
                "/manga/7965--chainsaw-man/comments/11/reaction",
                json={"value": -1},
            )
        assert react.status_code == 200
        assert react.json() == {
            "comment_id": 11,
            "likes": 3,
            "dislikes": 1,
            "my_reaction": -1,
        }

        review = MangaComment(
            id=21,
            user_id=user.id,
            author="MangaFan",
            slug_url="7965--chainsaw-man",
            volume="",
            number="",
            page_number=0,
            body="Сильная манга с необычной режиссурой кадров.",
            created_at="2026-01-02T12:00:00+00:00",
            parent_comment_id=None,
            avatar_url=None,
            avatar_initials="MF",
        )
        with (
            patch("app.api.manga.list_manga_comments", AsyncMock(return_value=[review])),
            patch("app.api.manga.count_manga_reviews", AsyncMock(return_value=1)),
        ):
            revs = client.get("/manga/7965--chainsaw-man/reviews")
        assert revs.status_code == 200
        assert revs.json()["count"] == 1
        assert revs.json()["reviews"][0]["id"] == 21

        with patch("app.api.manga.create_manga_comment", AsyncMock(return_value=review)):
            post_rev = client.post(
                "/manga/7965--chainsaw-man/reviews",
                data={"body": "Сильная манга с необычной режиссурой кадров."},
            )
        assert post_rev.status_code == 201
        assert post_rev.json()["review"]["id"] == 21
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_connection, None)


def test_manga_reviews_template_and_script_contracts() -> None:
    tpl = (ROOT / "app/templates/manga/title.html").read_text(encoding="utf-8")
    assert 'data-role="manga-reviews"' in tpl
    assert "js/manga-reviews.js" in tpl
    js = (ROOT / "app/static/js/manga-reviews.js").read_text(encoding="utf-8")
    assert "/reviews?sort=" in js
    assert "/comments/${item.id}/reaction" in js
    assert '"Не нравится"' in js
