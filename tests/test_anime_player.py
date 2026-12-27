from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from aniliberty import Episode, Release, ReleaseName, SkipRange
from fastapi.testclient import TestClient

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
