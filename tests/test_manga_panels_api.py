"""Unit/ASGI tests for admin manga panel layout upload/delete API (with mocked DB)."""

from __future__ import annotations

import gzip
import json
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app.auth import admin as admin_auth
from app.config import get_settings
from app.db.connection import get_connection
from app.db.manga_panels import MangaPanelSummary
from app.main import app


def _client_with_admin(monkeypatch) -> TestClient:
    monkeypatch.setenv("ADMIN_PASSWORD", "test-secret-admin-pw")
    get_settings.cache_clear()
    admin_auth._failures.clear()

    async def _fake_conn():
        yield MagicMock()

    app.dependency_overrides[get_connection] = _fake_conn
    return TestClient(app, raise_server_exceptions=False)


def test_admin_api_panels_requires_bearer_password_and_accepts_gzip(monkeypatch) -> None:
    client = _client_with_admin(monkeypatch)
    summary = MangaPanelSummary(
        slug_url="3595--kimetsu-no-yaiba",
        direction="rtl",
        model_name="ragavsachdeva/magi",
        chapter_count=1,
        page_count=2,
        panel_count=3,
        updated_at="2026-12-28T17:00:00+00:00",
    )
    payload = {
        "version": 1,
        "slug_url": "3595--kimetsu-no-yaiba",
        "direction": "rtl",
        "model": "ragavsachdeva/magi",
        "chapters": {
            "1:1": {
                "1": [[0.5, 0.0, 0.5, 0.5], [0.0, 0.0, 0.5, 0.5]],
                "2": [[0.0, 0.0, 1.0, 1.0]],
            }
        },
    }
    gz_body = gzip.compress(json.dumps(payload).encode("utf-8"))

    try:
        # No auth -> 404 (panel API not advertised)
        no_auth = client.post("/admin/api/manga/3595--kimetsu-no-yaiba/panels", content=gz_body)
        assert no_auth.status_code == 404

        # Wrong password -> 404
        bad_auth = client.post(
            "/admin/api/manga/3595--kimetsu-no-yaiba/panels",
            content=gz_body,
            headers={"Authorization": "Bearer wrong-pw", "Content-Encoding": "gzip"},
        )
        assert bad_auth.status_code == 404

        # Valid Bearer ADMIN_PASSWORD + gzip body -> 200
        with patch(
            "app.api.admin.upsert_manga_panel_layout", AsyncMock(return_value=summary)
        ) as up:
            ok = client.post(
                "/admin/api/manga/3595--kimetsu-no-yaiba/panels",
                content=gz_body,
                headers={
                    "Authorization": "Bearer test-secret-admin-pw",
                    "Content-Type": "application/json",
                    "Content-Encoding": "gzip",
                },
            )
        assert ok.status_code == 200
        assert ok.json()["chapter_count"] == 1
        assert ok.json()["panel_count"] == 3
        up.assert_awaited_once()

        # DELETE with valid Bearer password -> 200
        with patch("app.api.admin.delete_manga_panel_layout", AsyncMock(return_value=1)):
            deleted = client.delete(
                "/admin/api/manga/3595--kimetsu-no-yaiba/panels",
                headers={"Authorization": "Bearer test-secret-admin-pw"},
            )
        assert deleted.status_code == 200
        assert deleted.json() == {"slug_url": "3595--kimetsu-no-yaiba", "deleted_chapters": 1}
    finally:
        app.dependency_overrides.pop(get_connection, None)
        admin_auth._failures.clear()
        get_settings.cache_clear()
