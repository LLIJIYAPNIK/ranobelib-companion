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
        with (
            patch("app.api.admin.upsert_manga_panel_layout", AsyncMock(return_value=summary)) as up,
            patch("app.api.admin.admin_audit.record_change", AsyncMock(return_value=1)) as audit,
        ):
            ok = client.post(
                "/admin/api/manga/3595--kimetsu-no-yaiba/panels?replace=true",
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
        assert up.await_args.kwargs["replace_existing"] is True
        audit.assert_awaited_once()

        # POST /delete with valid Bearer password -> 200
        with (
            patch("app.api.admin.delete_manga_panel_layout", AsyncMock(return_value=1)),
            patch("app.api.admin.admin_audit.record_change", AsyncMock(return_value=2)) as del_aud,
        ):
            deleted = client.post(
                "/admin/api/manga/3595--kimetsu-no-yaiba/panels/delete",
                headers={"Authorization": "Bearer test-secret-admin-pw"},
            )
        assert deleted.status_code == 200
        assert deleted.json() == {"slug_url": "3595--kimetsu-no-yaiba", "deleted_chapters": 1}
        del_aud.assert_awaited_once()
    finally:
        app.dependency_overrides.pop(get_connection, None)
        admin_auth._failures.clear()
        get_settings.cache_clear()


def test_admin_panels_form_csrf_and_multipart_upload(monkeypatch) -> None:
    import re

    client = _client_with_admin(monkeypatch)
    summary = MangaPanelSummary(
        slug_url="8748--sono-bisque-doll-wa-koi-wo-suru",
        direction="rtl",
        model_name="ragavsachdeva/magi",
        chapter_count=1,
        page_count=1,
        panel_count=2,
        updated_at="2026-12-28T17:00:00+00:00",
    )
    payload = {
        "version": 1,
        "slug_url": "8748--sono-bisque-doll-wa-koi-wo-suru",
        "direction": "rtl",
        "model": "ragavsachdeva/magi",
        "chapters": {"1:1": {"1": [[0.5, 0.0, 0.5, 1.0], [0.0, 0.0, 0.5, 1.0]]}},
    }
    raw_json = json.dumps(payload).encode("utf-8")

    try:
        login_html = client.get("/admin/login").text
        login_csrf = re.search(r'name="csrf" value="([^"]+)"', login_html).group(1)
        with patch("app.api.admin._audit_login_event", AsyncMock()):
            res = client.post(
                "/admin/login",
                data={"password": "test-secret-admin-pw", "csrf": login_csrf},
                follow_redirects=False,
            )
        assert res.status_code == 303

        with patch("app.api.admin.list_manga_panel_summaries", AsyncMock(return_value=[])):
            page = client.get("/admin/manga-panels")
        assert page.status_code == 200
        csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)

        # Missing CSRF on form upload -> 403 (even without file!)
        bad_csrf = client.post(
            "/admin/manga-panels/upload", data={"csrf": ""}, follow_redirects=False
        )
        assert bad_csrf.status_code == 403

        # Logged-in cookie calling API endpoint without X-CSRF-Token -> 403
        api_no_csrf = client.post(
            "/admin/api/manga/8748--sono-bisque-doll-wa-koi-wo-suru/panels",
            data={"csrf": ""},
            follow_redirects=False,
        )
        assert api_no_csrf.status_code == 403

        # Valid multipart upload with CSRF + replace=1 -> 303 + upsert + audit
        with (
            patch("app.api.admin.upsert_manga_panel_layout", AsyncMock(return_value=summary)) as up,
            patch("app.api.admin.admin_audit.record_change", AsyncMock(return_value=3)) as audit,
        ):
            ok = client.post(
                "/admin/manga-panels/upload",
                data={"csrf": csrf, "replace": "1"},
                files={"file": ("layout.panels.json", raw_json, "application/json")},
                follow_redirects=False,
            )
        assert ok.status_code == 303
        up.assert_awaited_once()
        assert up.await_args.kwargs["replace_existing"] is True
        audit.assert_awaited_once()
    finally:
        app.dependency_overrides.pop(get_connection, None)
        admin_auth._failures.clear()
        get_settings.cache_clear()
