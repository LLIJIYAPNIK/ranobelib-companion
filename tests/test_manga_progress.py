"""Unit and ASGI tests for manga reading progress and personal library (wave 43, PR 385)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import Request
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user, require_current_user
from app.db.connection import get_connection
from app.db.manga_progress import MangaLibraryEntry, is_chapter_finished
from app.db.users import User
from app.main import app

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app, raise_server_exceptions=False, follow_redirects=False)


def _fake_user() -> User:
    return User(
        id=42,
        email="reader@example.com",
        password_hash="x",
        created_at="2026-01-01T00:00:00+00:00",
    )


def test_is_chapter_finished_threshold() -> None:
    assert not is_chapter_finished(0, 20)
    assert not is_chapter_finished(10, 20)
    assert is_chapter_finished(19, 20)
    assert is_chapter_finished(20, 20)
    assert not is_chapter_finished(1, 2)
    assert is_chapter_finished(2, 2)


def test_manga_library_guest_page_prompts_sign_in() -> None:
    res = client.get("/manga/library", follow_redirects=False)
    assert res.status_code == 302
    assert res.headers["location"] == "/library?kind=manga"
    followed = client.get("/manga/library", follow_redirects=True)
    assert followed.status_code == 200
    assert 'href="/login"' in followed.text


def test_manga_progress_and_library_endpoints_require_auth() -> None:
    assert (
        client.post(
            "/manga/7965--chainsaw-man/progress",
            json={"volume": "1", "number": "1", "page": 5, "total_pages": 20},
        ).status_code
        in (303, 401)
    )
    assert client.post("/manga/7965--chainsaw-man/library/toggle").status_code in (303, 401)


def test_manga_progress_and_library_toggle_authenticated() -> None:
    entry = MangaLibraryEntry(
        user_id=42,
        slug_url="7965--chainsaw-man",
        added_at="2026-01-01T00:00:00+00:00",
        in_library=True,
        last_read_volume="1",
        last_read_number="3",
        last_read_page=14,
        last_read_page_total=20,
        last_read_at="2026-01-02T00:00:00+00:00",
    )
    user = _fake_user()

    async def _dep_current(request: Request) -> User:
        request.state.current_user = user
        return user

    async def _fake_conn():
        yield object()

    app.dependency_overrides[get_current_user] = _dep_current
    app.dependency_overrides[require_current_user] = lambda: user
    app.dependency_overrides[get_connection] = _fake_conn
    try:
        with patch(
            "app.api.manga.record_manga_progress",
            AsyncMock(return_value=(entry, False)),
        ):
            r = client.post(
                "/manga/7965--chainsaw-man/progress",
                json={"volume": "1", "number": "3", "page": 14, "total_pages": 20},
            )
        assert r.status_code == 200
        assert r.json() == {
            "slug_url": "7965--chainsaw-man",
            "volume": "1",
            "number": "3",
            "page": 14,
            "total_pages": 20,
            "is_read": False,
        }

        with (
            patch("app.api.manga.get_manga_entry", AsyncMock(return_value=None)),
            patch("app.api.manga.set_in_library", AsyncMock(return_value=entry)),
        ):
            t = client.post("/manga/7965--chainsaw-man/library/toggle")
        assert t.status_code == 200
        assert t.json() == {"slug_url": "7965--chainsaw-man", "in_library": True}
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(require_current_user, None)
        app.dependency_overrides.pop(get_connection, None)


def test_manga_progress_js_contracts() -> None:
    js = (ROOT / "app/static/js/manga-progress.js").read_text(encoding="utf-8")
    assert "wn_manga_progress_v1" in js
    assert "mg:pagechange" in js
    assert "navigator.sendBeacon" in js
    assert "/library/toggle" in js
    assert "readAsDataURL" not in js
