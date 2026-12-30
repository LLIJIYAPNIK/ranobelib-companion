from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import httpx
from aniliberty import Episode, Release, ReleaseName, SkipRange
from fastapi.testclient import TestClient

from app.api.anime import _hls_proxy_href, _is_allowed_hls_url, _rewrite_m3u8
from app.api.pwa import precache_urls
from app.main import app

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app, raise_server_exceptions=False)


def _release_with_episode() -> tuple[Release, Episode]:
    ep = Episode(
        id="ep-uuid-1",
        release_id=10297,
        ordinal=1,
        sort_order=1,
        name="Начало пути",
        duration=1440,
        opening=SkipRange(start=45, stop=135),
        ending=SkipRange(start=1320, stop=1410),
        hls_1080="https://cache.libria.fun/1080.m3u8?countryIso=NL",
        hls_720="https://cache.libria.fun/720.m3u8?countryIso=NL",
        hls_480="https://cache.libria.fun/480.m3u8?countryIso=NL",
    )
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
        episodes=[ep],
    )
    ep_with_rel = ep.model_copy(update={"release": rel})
    return rel, ep_with_rel


def test_master_m3u8_builds_rfc8216_abr_manifest() -> None:
    _, ep = _release_with_episode()
    with patch("app.api.anime.get_episode", AsyncMock(return_value=ep)):
        response = client.get("/anime/sousou-no-frieren/episodes/ep-uuid-1/master.m3u8")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.apple.mpegurl")
    assert response.headers["cache-control"] == "no-store"
    lines = response.text.splitlines()
    assert lines[0] == "#EXTM3U"
    assert lines[1] == "#EXT-X-VERSION:3"
    assert 'RESOLUTION=1920x1080,NAME="1080p"' in response.text
    assert 'RESOLUTION=1280x720,NAME="720p"' in response.text
    assert 'RESOLUTION=854x480,NAME="480p"' in response.text
    assert "https://cache.libria.fun/1080.m3u8?countryIso=NL" in lines
    assert "https://cache.libria.fun/720.m3u8?countryIso=NL" in lines
    assert "https://cache.libria.fun/480.m3u8?countryIso=NL" in lines


def test_master_m3u8_rejects_mismatched_alias_and_missing_streams() -> None:
    _, ep = _release_with_episode()
    with patch("app.api.anime.get_episode", AsyncMock(return_value=ep)):
        wrong = client.get("/anime/other-release/episodes/ep-uuid-1/master.m3u8")
    assert wrong.status_code == 404

    empty_ep = Episode(id="ep-empty", release_id=10297, ordinal=1, sort_order=1, duration=1400)
    with patch("app.api.anime.get_episode", AsyncMock(return_value=empty_ep)):
        no_hls = client.get("/anime/sousou-no-frieren/episodes/ep-empty/master.m3u8")
    assert no_hls.status_code == 404


def test_release_page_renders_custom_hls_player_markup_and_scripts() -> None:
    rel, _ = _release_with_episode()
    with (
        patch("app.api.anime.get_release", AsyncMock(return_value=rel)),
        patch("app.api.anime.get_release_franchises", AsyncMock(return_value=[])),
    ):
        response = client.get("/anime/sousou-no-frieren")

    assert response.status_code == 200
    html = response.text
    assert 'data-master-url="/anime/sousou-no-frieren/episodes/ep-uuid-1/master.m3u8"' in html
    for role in (
        "ap-video",
        "ap-play",
        "ap-center-play",
        "ap-speed-pill",
        "ap-open-quality",
        "ap-open-rate",
        "ap-progress",
        "ap-skip",
        "ap-settings-btn",
        "ap-autoskip",
        "ap-autonext-toggle",
        "ap-pip",
        "ap-theater",
        "ap-fullscreen",
    ):
        assert f'data-role="{role}"' in html

    # Standalone quick-rate button moved into Settings submenu; ±10s buttons stay removed.
    assert 'data-role="ap-rate-quick"' not in html
    assert 'data-role="ap-seek-back"' not in html
    assert 'data-role="ap-seek-fwd"' not in html

    hls_idx = html.index("static/js/vendor/hls.min.js")
    player_idx = html.index("static/js/anime-player.js")
    assert hls_idx < player_idx


def test_vendored_hls_exists_and_is_not_in_pwa_precache() -> None:
    vendor = ROOT / "app/static/js/vendor/hls.min.js"
    assert vendor.exists() and vendor.stat().st_size > 100_000
    assert all("hls.min.js" not in url for url in precache_urls())


def test_anime_player_script_contracts() -> None:
    js = (ROOT / "app/static/js/anime-player.js").read_text(encoding="utf-8")
    assert "SKIP_VISIBLE_MS = 5000" in js
    assert "window.Hls.isSupported()" in js
    assert 'video.canPlayType("application/vnd.apple.mpegurl")' in js
    assert "window.bottomSheet.open(" in js
    assert "stage._animePlayer =" in js
    assert "MEDIA_ATTACHED" in js
    assert "proxy=1" in js
    assert "switchToProxyFallback" in js
    assert "HOLD_SPEED_MS" in js
    assert "triggerCumulativeSeek" in js
    assert "segmentLabelAt" in js


def test_master_m3u8_proxy_mode_signs_variant_urls() -> None:
    _, ep = _release_with_episode()
    with patch("app.api.anime.get_episode", AsyncMock(return_value=ep)):
        response = client.get("/anime/sousou-no-frieren/episodes/ep-uuid-1/master.m3u8?proxy=1")

    assert response.status_code == 200
    uris = [line for line in response.text.splitlines() if line and not line.startswith("#")]
    assert len(uris) == 3
    for uri in uris:
        assert uri.startswith("/anime/hls/proxy?url=")
        qs = parse_qs(urlsplit(uri).query)
        assert qs["url"][0].startswith("https://cache.libria.fun/")
        assert len(qs["sig"][0]) == 32


def test_hls_proxy_rejects_disallowed_hosts_and_bad_signatures() -> None:
    for bad_url in (
        "http://cache.libria.fun/1080.m3u8",
        "https://127.0.0.1/secret.m3u8",
        "https://evil.example.com/1080.m3u8",
        "https://libria.fun.evil.com/1080.m3u8",
        "https://user:pass@cache.libria.fun/1080.m3u8",
        "https://cache.libria.fun:8443/1080.m3u8",
    ):
        assert not _is_allowed_hls_url(bad_url)
        resp = client.get("/anime/hls/proxy", params={"url": bad_url, "sig": "0" * 32})
        assert resp.status_code == 400

    valid_url = "https://cache.libria.fun/videos/media/ts/1/1/1080/a.m3u8"
    assert _is_allowed_hls_url(valid_url)
    assert client.get("/anime/hls/proxy", params={"url": valid_url}).status_code == 403
    assert (
        client.get("/anime/hls/proxy", params={"url": valid_url, "sig": "bad"}).status_code
        == 403
    )


def test_hls_proxy_rewrites_variant_playlist_and_streams_redirected_segment() -> None:
    playlist_url = "https://cache.libria.fun/videos/media/ts/1/1/1080/test.m3u8?countryIso=NL"
    seg_url = "https://cache.libria.fun/videos/media/ts/1/1/1080/test_00000.ts"
    cdn_url = "https://cache-cloud19.libria.fun/videos/media/ts/1/1/1080/test_00000.ts?expires=999"

    sample_playlist = (
        "#EXTM3U\n"
        "#EXT-X-VERSION:6\n"
        '#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\n'
        "#EXTINF:10.0,\n"
        f"{seg_url}\n"
        "#EXTINF:9.5,\n"
        "test_00001.ts\n"
    )
    rewritten = _rewrite_m3u8(sample_playlist, playlist_url)
    assert 'URI="/anime/hls/proxy?url=' in rewritten
    assert seg_url not in rewritten

    def _handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == playlist_url:
            return httpx.Response(
                200,
                text=sample_playlist,
                headers={"content-type": "application/vnd.apple.mpegurl"},
            )
        if str(request.url) == seg_url:
            return httpx.Response(302, headers={"location": cdn_url})
        if str(request.url) == cdn_url:
            return httpx.Response(
                200,
                content=b"\x47\x40\x11\x10" + b"\x00" * 184,
                headers={"content-type": "video/mp2t", "content-length": "188"},
            )
        return httpx.Response(404)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    with patch("app.api.anime.build_hls_proxy_http_client", return_value=mock_client):
        pl_resp = client.get(_hls_proxy_href(playlist_url))
    assert pl_resp.status_code == 200
    assert pl_resp.headers["content-type"].startswith("application/vnd.apple.mpegurl")
    assert pl_resp.headers["x-accel-buffering"] == "no"
    proxied_lines = [
        line for line in pl_resp.text.splitlines() if line and not line.startswith("#")
    ]
    assert len(proxied_lines) == 2
    assert proxied_lines[0].startswith("/anime/hls/proxy?url=")

    mock_client_seg = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    with patch("app.api.anime.build_hls_proxy_http_client", return_value=mock_client_seg):
        seg_resp = client.get(proxied_lines[0])
    assert seg_resp.status_code == 200
    assert seg_resp.headers["content-type"] == "video/mp2t"
    assert seg_resp.headers["x-accel-buffering"] == "no"
    assert seg_resp.content[:4] == b"\x47\x40\x11\x10"


def test_hls_proxy_blocks_redirect_to_disallowed_host() -> None:
    seg_url = "https://cache.libria.fun/videos/media/ts/1/1/1080/evil.ts"

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://evil.example.com/steal"})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    with patch("app.api.anime.build_hls_proxy_http_client", return_value=mock_client):
        resp = client.get(_hls_proxy_href(seg_url))
    assert resp.status_code == 502


def test_hls_proxy_recovers_when_pooled_client_is_closed() -> None:
    import asyncio

    seg_url = "https://cache.libria.fun/videos/media/ts/1/1/1080/ok.ts"

    closed_client = httpx.AsyncClient()
    asyncio.run(closed_client.aclose())
    previous = getattr(app.state, "hls_http_client", None)
    app.state.hls_http_client = closed_client
    try:
        mock_client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    content=b"\x47\x40\x11\x10",
                    headers={"content-type": "video/mp2t"},
                )
            )
        )
        with patch("app.api.anime.build_hls_proxy_http_client", return_value=mock_client):
            resp = client.get(_hls_proxy_href(seg_url))
        assert resp.status_code == 200
        assert resp.content == b"\x47\x40\x11\x10"
    finally:
        app.state.hls_http_client = previous
