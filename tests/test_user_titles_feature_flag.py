"""Tests for hiding «Книги читателей» (/community-titles) and «Мои книги» (/my-titles)
behind the ``USER_TITLES_ENABLED`` feature flag (default False)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app

client = TestClient(app, follow_redirects=False)


def test_user_titles_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("USER_TITLES_ENABLED", raising=False)
    get_settings.cache_clear()
    try:
        assert get_settings().user_titles_enabled is False
    finally:
        get_settings.cache_clear()


def test_user_titles_routes_return_404_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("USER_TITLES_ENABLED", raising=False)
    get_settings.cache_clear()
    fake_id = uuid.uuid4()
    try:
        for method, path in (
            ("GET", "/community-titles"),
            ("GET", f"/community-titles/{fake_id}"),
            ("GET", f"/community-titles/{fake_id}/chapters/1"),
            ("GET", f"/community-titles/{fake_id}/cover"),
            ("GET", f"/community-titles/{fake_id}/download"),
            ("GET", "/my-titles"),
            ("POST", "/my-titles/upload"),
            ("GET", f"/my-titles/{fake_id}"),
            ("GET", f"/my-titles/{fake_id}/chapters/1"),
            ("POST", f"/my-titles/{fake_id}/publish"),
            ("DELETE", f"/my-titles/{fake_id}"),
        ):
            response = client.request(method, path)
            assert response.status_code == 404, (method, path)
    finally:
        get_settings.cache_clear()


def test_nav_hides_books_sections_by_default_and_shows_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("USER_TITLES_ENABLED", raising=False)
    get_settings.cache_clear()
    try:
        hidden_html = client.get("/login").text
        assert "/community-titles" not in hidden_html
        assert "/my-titles" not in hidden_html
        assert "Книги читателей" not in hidden_html
        assert "Мои книги" not in hidden_html

        monkeypatch.setenv("USER_TITLES_ENABLED", "true")
        get_settings.cache_clear()
        shown_html = client.get("/login").text
        assert "/community-titles" in shown_html
        assert "Книги читателей" in shown_html
    finally:
        get_settings.cache_clear()


def test_my_titles_redirects_guest_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USER_TITLES_ENABLED", "1")
    get_settings.cache_clear()
    try:
        resp = client.get("/my-titles")
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"
    finally:
        get_settings.cache_clear()


def test_library_and_profile_templates_gate_user_titles_blocks() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    lib_html = (root / "app/templates/library.html").read_text(encoding="utf-8")
    prof_html = (root / "app/templates/profile.html").read_text(encoding="utf-8")

    assert "{% if user_titles_enabled %}" in lib_html
    assert "{% if user_titles_enabled and published_user_titles %}" in prof_html
