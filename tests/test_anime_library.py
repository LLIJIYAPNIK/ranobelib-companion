from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aniliberty import AgeRating, Genre, Image, ImageSet, Release, ReleaseName, ValueDescription
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user, require_current_user
from app.db.anime_library import AnimeLibraryEntry
from app.db.connection import get_connection
from app.main import app

client = TestClient(app, raise_server_exceptions=False)


def _sample_release() -> Release:
    return Release(
        id=10297,
        alias="sousou-no-frieren",
        name=ReleaseName(main="Провожающая в последний путь Фрирен", english="Frieren"),
        type=ValueDescription(value="TV", description="ТВ"),
        year=2024,
        season=ValueDescription(value="autumn", description="Осень"),
        poster=Image(
            preview="/storage/posters/frieren.jpg",
            optimized=ImageSet(preview="/storage/posters/frieren.webp"),
        ),
        description="История эльфийки Фрирен.",
        age_rating=AgeRating(value="R16_PLUS", label="16+"),
        is_ongoing=False,
        is_in_production=False,
        is_blocked_by_geo=False,
        is_blocked_by_copyrights=False,
        episodes_total=28,
        added_in_users_favorites=100,
        added_in_planned_collection=10,
        added_in_watched_collection=20,
        added_in_watching_collection=30,
        added_in_postponed_collection=5,
        added_in_abandoned_collection=1,
        genres=[Genre(id=5, name="Фэнтези")],
    )


def _fake_user() -> SimpleNamespace:
    return SimpleNamespace(
        id=42,
        email="reader@example.com",
        nickname="Reader",
        is_email_verified=True,
        notifications_enabled=False,
        do_not_disturb=False,
        timezone="Europe/Moscow",
        avatar_key=None,
    )


def test_anime_lamp_renders_webnovells_lamp_fragment() -> None:
    with patch("app.api.anime.get_release", AsyncMock(return_value=_sample_release())):
        response = client.get("/anime/sousou-no-frieren/lamp")

    assert response.status_code == 200
    html = response.text
    assert 'data-role="anime-lamp-body"' in html
    assert "Провожающая в последний путь Фрирен" in html
    assert "История эльфийки Фрирен." in html
    assert "Смотреть аниме" in html
    assert "28 эп." in html


def test_anime_library_toggle_requires_auth() -> None:
    resp_add = client.post("/anime/sousou-no-frieren/library", follow_redirects=False)
    resp_del = client.delete("/anime/sousou-no-frieren/library", follow_redirects=False)
    assert resp_add.status_code in (303, 401)
    assert resp_del.status_code in (303, 401)


def test_anime_library_add_and_remove_for_authenticated_user() -> None:
    user = _fake_user()
    fake_conn = object()

    async def _override_conn():
        yield fake_conn

    app.dependency_overrides[require_current_user] = lambda: user
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_connection] = _override_conn
    try:
        added = AnimeLibraryEntry(
            user_id=42,
            release_alias="sousou-no-frieren",
            added_at="2026-01-01T00:00:00+00:00",
            in_library=True,
        )
        removed = AnimeLibraryEntry(
            user_id=42,
            release_alias="sousou-no-frieren",
            added_at="2026-01-01T00:00:00+00:00",
            in_library=False,
        )
        with patch(
            "app.api.anime.set_anime_in_library", AsyncMock(side_effect=[added, removed])
        ) as mock_set:
            r1 = client.post("/anime/sousou-no-frieren/library")
            r2 = client.delete("/anime/sousou-no-frieren/library")

        assert r1.status_code == 200
        assert r1.json() == {"release_alias": "sousou-no-frieren", "in_library": True}
        assert r2.status_code == 200
        assert r2.json() == {"release_alias": "sousou-no-frieren", "in_library": False}
        assert mock_set.await_count == 2
    finally:
        app.dependency_overrides.clear()
