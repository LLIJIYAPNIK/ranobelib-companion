from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aniliberty import Episode, Release, ReleaseName
from fastapi import Request
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from app.db.anime_comments import AnimeComment
from app.db.connection import get_connection
from app.db.reports import CommentTarget, Report
from app.db.users import User
from app.main import app

ROOT = Path(__file__).resolve().parents[1]


def _user(*, user_id: int = 7, verified: bool = True, email: str = "viewer@example.com") -> User:
    return User(
        id=user_id,
        email=email,
        password_hash="x",
        created_at="2026-01-01T00:00:00+00:00",
        nickname="Viewer",
        email_verified_at="2026-01-01T00:00:00+00:00" if verified else None,
    )


def _sample_comment(
    *,
    comment_id: int = 10,
    user_id: int = 7,
    body: str = "**Отличная** серия <script>alert(1)</script>",
    is_deleted: bool = False,
    is_hidden: bool = False,
    attachment_path: str | None = None,
    attachment_kind: str | None = None,
) -> AnimeComment:
    return AnimeComment(
        id=comment_id,
        user_id=user_id,
        author="Viewer",
        release_alias="sousou-no-frieren",
        episode_id="ep-1",
        body=body,
        created_at="2026-01-01T12:00:00+00:00",
        parent_comment_id=None,
        avatar_url=None,
        avatar_initials="VI",
        attachment_path=attachment_path,
        attachment_kind=attachment_kind,
        is_deleted=is_deleted,
        is_hidden=is_hidden,
    )


async def _fake_conn():
    yield object()


def test_get_anime_comments_sanitizes_markdown_and_counts_both_scopes() -> None:
    viewer = _user(user_id=7)
    own = _sample_comment(comment_id=1, user_id=7)
    other = _sample_comment(comment_id=2, user_id=9, body="Другой *комментарий*")

    def _override_user(request: Request) -> User:
        request.state.current_user = viewer
        request.state.ban_notice = None
        return viewer

    app.dependency_overrides[get_current_user] = _override_user
    app.dependency_overrides[get_connection] = _fake_conn
    try:
        client = TestClient(app, raise_server_exceptions=False)
        with (
            patch(
                "app.api.anime.list_anime_comments",
                AsyncMock(return_value=[own, other]),
            ),
            patch(
                "app.api.anime.count_anime_comments",
                AsyncMock(side_effect=[3, 2]),
            ),
        ):
            res = client.get("/anime/sousou-no-frieren/comments?scope=episode&episode_id=ep-1")

        assert res.status_code == 200
        data = res.json()
        assert data["scope"] == "episode"
        assert data["release_count"] == 3
        assert data["episode_count"] == 2
        assert len(data["comments"]) == 2
        first, second = data["comments"]
        assert "<strong>Отличная</strong>" in first["body_html"]
        assert "<script>" not in first["body_html"]
        assert first["is_owner"] is True
        assert first["body_raw"] is not None
        assert second["is_owner"] is False
        assert second["body_raw"] is None
    finally:
        app.dependency_overrides.clear()


def test_get_episode_comments_requires_episode_id() -> None:
    app.dependency_overrides[get_connection] = _fake_conn
    try:
        client = TestClient(app, raise_server_exceptions=False)
        res = client.get("/anime/sousou-no-frieren/comments?scope=episode")
        assert res.status_code == 400
    finally:
        app.dependency_overrides.clear()


def test_post_anime_comment_requires_verified_auth_and_creates_comment() -> None:
    app.dependency_overrides[get_connection] = _fake_conn
    try:
        client = TestClient(app, raise_server_exceptions=False)
        guest = client.post(
            "/anime/sousou-no-frieren/comments",
            data={"scope": "release", "body": "Привет"},
        )
        assert guest.status_code == 401

        unverified = _user(verified=False)

        def _override_unverified(request: Request) -> User:
            request.state.current_user = unverified
            request.state.ban_notice = None
            return unverified

        app.dependency_overrides[get_current_user] = _override_unverified
        unv_res = client.post(
            "/anime/sousou-no-frieren/comments",
            data={"scope": "release", "body": "Привет"},
        )
        assert unv_res.status_code == 403

        verified = _user(verified=True)

        def _override_verified(request: Request) -> User:
            request.state.current_user = verified
            request.state.ban_notice = None
            return verified

        app.dependency_overrides[get_current_user] = _override_verified
        created = _sample_comment(comment_id=42, body="Топ серия!")
        with patch(
            "app.api.anime.create_anime_comment", AsyncMock(return_value=created)
        ) as mock_create:
            ok_res = client.post(
                "/anime/sousou-no-frieren/comments",
                data={"scope": "episode", "episode_id": "ep-1", "body": "Топ серия!"},
            )
        assert ok_res.status_code == 201
        assert ok_res.json()["id"] == 42
        mock_create.assert_awaited_once()
    finally:
        app.dependency_overrides.clear()


def test_edit_and_delete_anime_comment_enforce_ownership_and_cleanup() -> None:
    viewer = _user(user_id=7)

    def _override_user(request: Request) -> User:
        request.state.current_user = viewer
        request.state.ban_notice = None
        return viewer

    app.dependency_overrides[get_current_user] = _override_user
    app.dependency_overrides[get_connection] = _fake_conn
    try:
        client = TestClient(app, raise_server_exceptions=False)

        with patch(
            "app.api.anime.edit_anime_comment",
            AsyncMock(side_effect=PermissionError("Редактировать можно только свои комментарии")),
        ):
            denied = client.patch(
                "/anime/sousou-no-frieren/comments/99", json={"body": "hack"}
            )
        assert denied.status_code == 403

        edited = _sample_comment(comment_id=10, body="Исправлено")
        with patch("app.api.anime.edit_anime_comment", AsyncMock(return_value=edited)):
            ok_edit = client.patch(
                "/anime/sousou-no-frieren/comments/10", json={"body": "Исправлено"}
            )
        assert ok_edit.status_code == 200
        assert "Исправлено" in ok_edit.json()["body_html"]

        with (
            patch("app.api.anime.delete_anime_comment", AsyncMock(return_value="clip.mp4")),
            patch("app.api.anime.remove_comment_attachment") as mock_rm,
        ):
            ok_del = client.delete("/anime/sousou-no-frieren/comments/10")
        assert ok_del.status_code == 200
        assert ok_del.json() == {"id": 10, "is_deleted": True}
        mock_rm.assert_called_once_with("clip.mp4")
    finally:
        app.dependency_overrides.clear()


def test_report_anime_comment_is_accepted_and_blocks_self_reports() -> None:
    viewer = _user(user_id=7)

    def _override_user(request: Request) -> User:
        request.state.current_user = viewer
        request.state.ban_notice = None
        return viewer

    @asynccontextmanager
    async def _fake_connection():
        yield object()

    app.dependency_overrides[get_current_user] = _override_user
    try:
        client = TestClient(app, raise_server_exceptions=False)
        with (
            patch("app.api.reports.connection", _fake_connection),
            patch(
                "app.api.reports.anime_comment_target",
                AsyncMock(return_value=CommentTarget(user_id=7, hidden=False, deleted=False)),
            ),
        ):
            self_rep = client.post(
                "/reports",
                data={"target_type": "anime_comment", "target_id": "10", "reason": "spam"},
            )
        assert self_rep.status_code == 400

        fake_report = Report(
            id=1,
            reporter_user_id=7,
            target_type="anime_comment",
            target_id=11,
            reason="spam",
            details=None,
            status="open",
            resolution=None,
            resolved_at=None,
            created_at="2026-01-01T00:00:00+00:00",
        )
        with (
            patch("app.api.reports.connection", _fake_connection),
            patch(
                "app.api.reports.anime_comment_target",
                AsyncMock(return_value=CommentTarget(user_id=9, hidden=False, deleted=False)),
            ),
            patch("app.api.reports.open_report", AsyncMock(return_value=None)),
            patch("app.api.reports.reports_filed_last_day", AsyncMock(return_value=0)),
            patch("app.api.reports.file_report", AsyncMock(return_value=(fake_report, True))),
        ):
            ok_rep = client.post(
                "/reports",
                data={"target_type": "anime_comment", "target_id": "11", "reason": "spam"},
            )
        assert ok_rep.status_code == 201
    finally:
        app.dependency_overrides.clear()


def test_release_page_renders_comments_section_and_script_contracts() -> None:
    rel = Release(
        id=10297,
        alias="sousou-no-frieren",
        name=ReleaseName(main="Фрирен"),
        is_ongoing=False,
        is_in_production=False,
        is_blocked_by_geo=False,
        is_blocked_by_copyrights=False,
        added_in_users_favorites=10,
        added_in_planned_collection=1,
        added_in_watched_collection=2,
        added_in_watching_collection=3,
        added_in_postponed_collection=0,
        added_in_abandoned_collection=0,
        episodes=[
            Episode(
                id="ep-1",
                release_id=10297,
                ordinal=1,
                sort_order=1,
                duration=1440,
                hls_1080="https://cache.libria.fun/1.m3u8",
            )
        ],
    )
    client = TestClient(app, raise_server_exceptions=False)
    with (
        patch("app.api.anime.get_release", AsyncMock(return_value=rel)),
        patch("app.api.anime.get_release_franchises", AsyncMock(return_value=[])),
    ):
        res = client.get("/anime/sousou-no-frieren")

    assert res.status_code == 200
    assert 'data-role="anime-comments"' in res.text
    assert 'data-role="an-feed-reviews"' in res.text
    assert 'data-role="ac-scope-tab"' not in res.text
    assert "static/js/anime-comments.js" in res.text

    js = (ROOT / "app/static/js/anime-comments.js").read_text(encoding="utf-8")
    assert "URL.createObjectURL(" in js
    assert "readAsDataURL" not in js
    assert 'targetType: "anime_comment"' in js

    ddl = (ROOT / "app/db/migrations/0036_anime_comments.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE anime_comments" in ddl
    assert "'anime_comment'" in ddl
