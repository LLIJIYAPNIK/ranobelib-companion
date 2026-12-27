"""Baseline security response headers (PR 189, app/security_headers.py)."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app

client = TestClient(app)


def test_every_response_carries_the_fixed_security_headers() -> None:
    # /health is as plain a route as this app has - if the middleware is wired up at
    # all, it must show up here, not just on hand-picked "important" pages.
    response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_csp_has_no_unsafe_inline_for_scripts() -> None:
    # The three inline <script> blocks the templates used to have were moved to their
    # own static files in this same PR specifically so script-src could stay strict.
    response = client.get("/health")

    csp = response.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp
    assert "'unsafe-inline'" not in csp.split("style-src", 1)[0]


def test_csp_style_src_keeps_unsafe_inline_for_dynamic_progress_bar_widths() -> None:
    # Explicit, documented exception (see app/security_headers.py's module docstring) -
    # several templates set style="width: {{ progress_percent }}%" per row.
    response = client.get("/health")

    csp = response.headers["Content-Security-Policy"]
    assert "style-src 'self' 'unsafe-inline'" in csp


def test_csp_allows_hotlinked_cover_and_chapter_image_hosts() -> None:
    response = client.get("/health")

    csp = response.headers["Content-Security-Policy"]
    assert (
        "img-src 'self' blob: https://ranobelib.me https://*.cdnlibs.org "
        "https://*.imglib.info https://*.mangalib.me"
        in csp
    )


def test_csp_allows_aniliberty_poster_hosts_and_custom_mirror(monkeypatch) -> None:
    monkeypatch.delenv("ANILIBERTY_BASE_URL", raising=False)
    get_settings.cache_clear()

    csp = client.get("/health").headers["Content-Security-Policy"]
    img_src = csp.split("img-src", 1)[1].split(";", 1)[0]
    assert "https://aniliberty.top" in img_src
    assert "https://anilibria.top" in img_src

    monkeypatch.setenv("ANILIBERTY_BASE_URL", "https://mirror.example.org/api/v1")
    get_settings.cache_clear()
    mirror_csp = client.get("/health").headers["Content-Security-Policy"]
    mirror_img_src = mirror_csp.split("img-src", 1)[1].split(";", 1)[0]
    assert "https://mirror.example.org" in mirror_img_src

    monkeypatch.delenv("ANILIBERTY_BASE_URL", raising=False)
    get_settings.cache_clear()


def test_csp_allows_aniliberty_hls_streaming_and_worker_blobs_only_on_anime() -> None:
    from unittest.mock import AsyncMock, patch

    from aniliberty import NotFoundError

    health_csp = client.get("/health").headers["Content-Security-Policy"]
    assert "connect-src" not in health_csp
    assert "worker-src" not in health_csp

    exc = NotFoundError(
        "Not found", status_code=404, method="GET", url="https://aniliberty.top/api/v1/x"
    )
    with patch("app.api.anime.get_episode", AsyncMock(side_effect=exc)):
        anime_csp = client.get("/anime/nonexistent/episodes/x/master.m3u8").headers[
            "Content-Security-Policy"
        ]
    assert "media-src 'self' blob: https://*.libria.fun" in anime_csp
    assert "connect-src 'self' https://*.libria.fun" in anime_csp
    assert "worker-src 'self' blob:" in anime_csp

    sw_csp = client.get("/service-worker.js").headers["Content-Security-Policy"]
    assert sw_csp.count("connect-src") == 1
    assert "https://fonts.googleapis.com" in sw_csp
    assert "https://fonts.gstatic.com" in sw_csp


def test_csp_allows_blob_previews_but_not_data_images() -> None:
    # A picked file's local preview (comment attachment chip, avatar upload) is a blob:
    # object URL; data: stays blocked - injected markup/CSS could inline images with it.
    response = client.get("/health")

    img_src = response.headers["Content-Security-Policy"].split("img-src", 1)[1].split(";")[0]
    assert " blob:" in img_src
    assert "data:" not in img_src


def test_local_file_previews_use_object_urls_not_data_urls() -> None:
    scripts = Path(__file__).parents[1] / "app/static/js"
    for name in ("paragraph-menu.js", "avatar-upload.js"):
        assert "URL.createObjectURL(" in (scripts / name).read_text(encoding="utf-8"), name
    for script in scripts.glob("*.js"):
        assert "readAsDataURL" not in script.read_text(encoding="utf-8"), script.name


def test_csp_allows_google_fonts_stylesheet_and_files() -> None:
    response = client.get("/health")

    csp = response.headers["Content-Security-Policy"]
    assert "https://fonts.googleapis.com" in csp.split("style-src", 1)[1].split(";", 1)[0]
    assert "font-src 'self' https://fonts.gstatic.com" in csp


def test_csp_denies_framing() -> None:
    response = client.get("/health")

    csp = response.headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in csp


def test_hsts_absent_outside_production(monkeypatch) -> None:
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    get_settings.cache_clear()

    response = client.get("/health")

    assert "Strict-Transport-Security" not in response.headers

    get_settings.cache_clear()


def test_hsts_present_in_production(monkeypatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    get_settings.cache_clear()

    response = client.get("/health")

    assert response.headers["Strict-Transport-Security"] == "max-age=63072000; includeSubDomains"

    monkeypatch.delenv("ENVIRONMENT", raising=False)
    get_settings.cache_clear()
