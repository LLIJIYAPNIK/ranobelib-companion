"""Tests for libsocial.ProxyPool integration and py-aniliberty 1.1.0 disk cache."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from libsocial import ProxyPool, ProxySlotSnapshot

from app import main as app_main
from app import system_info
from app.admin_system import job_rows, proxy_pool_rows
from app.config import get_settings
from app.jobs import download as download_job
from app.jobs import manga_export
from app.jobs.models import DownloadJob
from app.services import anime_client, catalog, client, manga_client, probe, proxy_pool
from app.services.probe import ProbeResult
from tests.test_admin_auth import PASSWORD, Clock, _login


@pytest.fixture(autouse=True)
def _reset_proxy_pool_and_settings():
    prev_pool = proxy_pool.set_proxy_pool_for_tests(None)
    prev_anime_http = anime_client.set_anime_http_client_for_tests(None)
    manga_export.reset_manga_export_state()
    get_settings.cache_clear()
    yield
    proxy_pool.set_proxy_pool_for_tests(prev_pool)
    anime_client.set_anime_http_client_for_tests(prev_anime_http)
    manga_export.reset_manga_export_state()
    get_settings.cache_clear()


# --- Config parsing & secret protection ---------------------------------------------------


def test_libsocial_proxy_config_merges_env_and_file_without_leaking_repr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    proxy_file = tmp_path / "proxies.txt"
    proxy_file.write_text(
        "\n# Residential proxies\n"
        "socks5://user1:supersecret@10.0.0.2:1080\n"
        "http://user2:topsecret@10.0.0.1:8080\n"
        "\n"
        "socks5h://10.0.0.3:1080\n",
        encoding="utf-8",
    )
    monkeypatch.setenv(
        "LIBSOCIAL_PROXIES",
        "http://user2:topsecret@10.0.0.1:8080, https://10.0.0.4:8443",
    )
    monkeypatch.setenv("LIBSOCIAL_PROXIES_FILE", str(proxy_file))
    monkeypatch.setenv("LIBSOCIAL_PROXY_INCLUDE_DIRECT", "true")
    monkeypatch.setenv("LIBSOCIAL_PROXY_SCOPE", "bulk")
    monkeypatch.setenv("LIBSOCIAL_PROXY_REQUEST_DELAY", "0.25")
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.libsocial_proxies == (
        "http://user2:topsecret@10.0.0.1:8080",
        "https://10.0.0.4:8443",
        "socks5://user1:supersecret@10.0.0.2:1080",
        "socks5h://10.0.0.3:1080",
    )
    assert settings.libsocial_proxy_include_direct is True
    assert settings.libsocial_proxy_scope == "bulk"
    assert settings.libsocial_proxy_request_delay == 0.25
    assert "supersecret" not in repr(settings)
    assert "topsecret" not in repr(settings)


def test_libsocial_proxy_config_invalid_scope_and_missing_file_fall_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LIBSOCIAL_PROXIES_FILE", str(tmp_path / "missing.txt"))
    monkeypatch.setenv("LIBSOCIAL_PROXY_SCOPE", "weird")
    monkeypatch.setenv("LIBSOCIAL_PROXY_INCLUDE_DIRECT", "maybe")
    monkeypatch.setenv("LIBSOCIAL_PROXY_REQUEST_DELAY", "-1")
    get_settings.cache_clear()

    settings = get_settings()
    assert settings.libsocial_proxies == ()
    assert settings.libsocial_proxy_scope == "all"
    assert settings.libsocial_proxy_include_direct is False
    assert settings.libsocial_proxy_request_delay == 0.2


# --- ProxyPool lifecycle & scope/priority wiring -----------------------------------------


async def test_open_and_close_proxy_pool_skips_invalid_entries_and_masks_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "LIBSOCIAL_PROXIES",
        "not-a-url, ftp://1.2.3.4:21, http://alice:secret@10.0.0.1:8080, socks5://10.0.0.2:1080",
    )
    monkeypatch.setenv("LIBSOCIAL_PROXY_INCLUDE_DIRECT", "true")
    get_settings.cache_clear()

    pool = await proxy_pool.open_proxy_pool()
    try:
        assert pool is not None
        assert len(pool) == 3
        snaps = proxy_pool.proxy_pool_snapshot()
        labels = [s.label for s in snaps]
        assert labels == ["http://10.0.0.1:8080", "socks5://10.0.0.2:1080", "direct"]
        assert all("secret" not in label and "alice" not in label for label in labels)
    finally:
        await proxy_pool.close_proxy_pool()

    assert proxy_pool.get_proxy_pool() is None
    assert proxy_pool.proxy_pool_snapshot() == []


async def test_clients_borrow_proxy_pool_with_qos_priority_and_respect_bulk_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_pool = ProxyPool(
        proxies=["http://10.0.0.1:8080", "socks5://10.0.0.2:1080"],
        transport_factory=lambda _p: httpx.MockTransport(lambda _r: httpx.Response(200)),
    )
    proxy_pool.set_proxy_pool_for_tests(fake_pool)
    try:
        monkeypatch.setenv("LIBSOCIAL_PROXY_SCOPE", "all")
        get_settings.cache_clear()

        with patch("app.services.manga_client.MangaLib") as mock_manga:
            manga_client.get_manga_client("7965--chainsaw-man")
            assert mock_manga.call_args.kwargs["proxy_pool"] is fake_pool
            assert mock_manga.call_args.kwargs["priority"] == "interactive"

            with proxy_pool.sdk_priority("bulk"):
                manga_client.get_manga_client("7965--chainsaw-man")
            assert mock_manga.call_args.kwargs["proxy_pool"] is fake_pool
            assert mock_manga.call_args.kwargs["priority"] == "bulk"

        with patch("app.services.client.RanobeLib") as mock_ranobe:
            with proxy_pool.sdk_priority("bulk"):
                client.get_client("123--demo")
            assert mock_ranobe.call_args.kwargs["proxy_pool"] is fake_pool
            assert mock_ranobe.call_args.kwargs["priority"] == "bulk"

        # Switching scope to "bulk" keeps interactive traffic direct and bulk traffic pooled.
        monkeypatch.setenv("LIBSOCIAL_PROXY_SCOPE", "bulk")
        get_settings.cache_clear()

        with patch("app.services.manga_client.MangaLib") as mock_manga:
            manga_client.get_manga_client("7965--chainsaw-man")
            assert "proxy_pool" not in mock_manga.call_args.kwargs

            with proxy_pool.sdk_priority("bulk"):
                manga_client.get_manga_client("7965--chainsaw-man")
            assert mock_manga.call_args.kwargs["proxy_pool"] is fake_pool
            assert mock_manga.call_args.kwargs["priority"] == "bulk"

        with patch("app.services.catalog.Catalog") as mock_cat:
            mock_cat.return_value.__aenter__ = AsyncMock(return_value=MagicMock())
            mock_cat.return_value.__aexit__ = AsyncMock(return_value=False)
            async with catalog.get_catalog():
                pass
            assert "proxy_pool" not in mock_cat.call_args.kwargs
    finally:
        await fake_pool.aclose()


# --- Bulk export jobs: concurrent download_title & bulk priority -------------------------


async def test_ranobe_download_job_uses_zero_chapter_delay_and_bulk_priority_when_pooled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_pool = ProxyPool(
        proxies=["http://10.0.0.1:8080", "http://10.0.0.2:8080"],
        transport_factory=lambda _p: httpx.MockTransport(lambda _r: httpx.Response(200)),
    )
    proxy_pool.set_proxy_pool_for_tests(fake_pool)

    observed_priority: list[str] = []
    observed_delays: list[float] = []

    class _FakeLib:
        async def download_title(self, *, branch_id, translation_index, chapter_delay, on_chapter):
            observed_delays.append(chapter_delay)
            return []

        async def export(self, chapters, *, fmt, path):
            Path(path).write_bytes(b"ok")

    @asynccontextmanager
    async def _fake_open(slug_url: str):
        observed_priority.append(proxy_pool.current_sdk_priority())
        yield _FakeLib()

    monkeypatch.setattr(download_job, "open_client", _fake_open)
    monkeypatch.setattr(download_job, "_record_history", AsyncMock())

    job = DownloadJob(id="j1", slug_url="1--demo", fmt="epub")
    try:
        await download_job.run_download_job(job)
    finally:
        if job.result_path is not None:
            job.result_path.unlink(missing_ok=True)
        await fake_pool.aclose()

    assert job.status == "done"
    assert observed_priority == ["bulk"]
    assert observed_delays == [0.0]


async def test_manga_export_job_runs_under_bulk_priority(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    manga_export.reset_manga_export_state()
    monkeypatch.setenv("MANGA_EXPORT_CACHE_TTL_SECONDS", "0")
    get_settings.cache_clear()

    observed_priority: list[str] = []

    class _FakeMangaLib:
        async def download_title(self, *, translation_index=None, on_chapter=None):
            return []

    @asynccontextmanager
    async def _fake_open(slug_url: str):
        observed_priority.append(proxy_pool.current_sdk_priority())
        yield _FakeMangaLib()

    monkeypatch.setattr(manga_export, "open_manga_client", _fake_open)
    job = manga_export.MangaExportJob(id="mj1", slug_url="7965--chainsaw-man", fmt="cbz")
    await manga_export._run_manga_export(job)

    assert observed_priority == ["bulk"]
    manga_export.reset_manga_export_state()


# --- py-aniliberty 1.1.0 disk cache ------------------------------------------------------


def test_aniliberty_client_wires_real_disk_cache_and_ttl_zero_disables_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cache_dir = tmp_path / "aniliberty_cache"
    monkeypatch.setenv("ANILIBERTY_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("ANILIBERTY_CACHE_TTL_SECONDS", "1800")
    get_settings.cache_clear()

    client_enabled = anime_client.get_anime_client()
    assert client_enabled.http.cache_dir == cache_dir

    disabled_dir = tmp_path / "aniliberty_disabled"
    monkeypatch.setenv("ANILIBERTY_CACHE_DIR", str(disabled_dir))
    monkeypatch.setenv("ANILIBERTY_CACHE_TTL_SECONDS", "0")
    get_settings.cache_clear()

    client_disabled = anime_client.get_anime_client()
    assert client_disabled.http.cache_dir is None
    assert not disabled_dir.exists()


# --- /admin/system proxy pool observability ----------------------------------------------


def test_proxy_pool_rows_formats_healthy_and_cooldown_slots() -> None:
    rows = proxy_pool_rows(
        [
            ProxySlotSnapshot(
                label="socks5://10.0.0.1:1080",
                healthy=True,
                cooldowns={},
                in_flight=3,
                ok=142,
                rate_limited=1,
                blocked=0,
                errors=0,
            ),
            ProxySlotSnapshot(
                label="http://10.0.0.2:8080",
                healthy=False,
                cooldowns={"img3.imglib.info": 27.4},
                in_flight=0,
                ok=10,
                rate_limited=4,
                blocked=1,
                errors=2,
            ),
        ]
    )

    assert rows[0]["label"] == "socks5://10.0.0.1:1080"
    assert rows[0]["status"] == "работает"
    assert rows[0]["in_flight"] == "3"
    assert rows[0]["ok"] == "142"
    assert rows[1]["status"] == "cooldown (img3.imglib.info: 27 с)"
    assert rows[1]["rate_limited"] == "4"
    assert rows[1]["blocked"] == "1"


def test_admin_system_displays_proxy_pool_and_sdk_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.api.admin as admin_api
    import app.auth.admin as admin_auth
    from app.db import admin_audit
    from app.db import connection as db_connection

    fake_clock = Clock()
    monkeypatch.setattr(admin_auth, "_now", fake_clock)
    monkeypatch.setattr(admin_auth, "_failures", {})

    async def reachable() -> ProbeResult:
        return ProbeResult(probe.OK, 120.0, datetime(2026, 12, 30, 12, tzinfo=UTC))

    lifespan_migrated = False

    @asynccontextmanager
    async def _no_db():
        nonlocal lifespan_migrated
        if not lifespan_migrated:
            lifespan_migrated = True
            yield MagicMock()
            return
        raise psycopg.OperationalError("no postgres in unit test")

    async def _noop_retention(_days: int) -> None:
        return None

    monkeypatch.setattr(admin_api, "probe_ranobelib", reachable)
    monkeypatch.setattr(db_connection, "open_pool", AsyncMock())
    monkeypatch.setattr(db_connection, "close_pool", AsyncMock())
    monkeypatch.setattr(db_connection, "connection", _no_db)
    monkeypatch.setattr(app_main, "run_migrations", AsyncMock())
    monkeypatch.setattr(admin_audit, "retention_loop", _noop_retention)
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    monkeypatch.setenv("ADMIN_PASSWORD", PASSWORD)
    monkeypatch.setenv("AVATAR_DIR", str(tmp_path / "avatars"))
    monkeypatch.setenv(
        "LIBSOCIAL_PROXIES",
        "http://user:hiddenpass@10.0.0.1:8080,socks5://10.0.0.2:1080",
    )
    get_settings.cache_clear()
    system_info.clear_size_cache()

    with TestClient(app_main.app) as test_client:
        _login(test_client)
        assert app_main.app.state.anime_http_client is not None
        active_manga = manga_export.MangaExportJob(
            id="m-active-1",
            slug_url="7965--chainsaw-man",
            fmt="cbz",
            status="exporting",
            completed=42,
            total=100,
            started_at=100.0,
        )
        manga_export._jobs[active_manga.id] = active_manga
        page = test_client.get("/admin/system")

    assert page.status_code == 200
    assert "Пул прокси (libsocial)" in page.text
    assert "http://10.0.0.1:8080" in page.text
    assert "socks5://10.0.0.2:1080" in page.text
    assert "hiddenpass" not in page.text
    assert "mangalib-python-sdk" in page.text
    assert "libsocial-core" in page.text
    assert "py-aniliberty" in page.text
    assert "Кеш AniLiberty" in page.text
    assert "7965--chainsaw-man" in page.text
    assert "Манга" in page.text
    assert "42 из 100" in page.text
    assert "лимит манги: 2 (авто)" in page.text
    assert proxy_pool.get_proxy_pool() is None
    assert anime_client.get_anime_http_client() is None
    system_info.clear_size_cache()


# --- Auto MANGA_EXPORT_MAX_CONCURRENT scaling --------------------------------------------


@pytest.mark.parametrize(
    ("proxy_count", "expected_limit"),
    [
        (0, 1),
        (1, 1),
        (2, 2),
        (3, 2),
        (4, 2),
        (5, 2),
        (6, 3),
        (10, 3),
    ],
)
async def test_manga_export_concurrency_scales_automatically_with_proxy_pool(
    monkeypatch: pytest.MonkeyPatch, proxy_count: int, expected_limit: int
) -> None:
    monkeypatch.setenv("MANGA_EXPORT_MAX_CONCURRENT", "auto")
    get_settings.cache_clear()
    assert get_settings().manga_export_max_concurrent is None

    pool: ProxyPool | None = None
    if proxy_count > 0:
        pool = ProxyPool(
            proxies=[f"http://10.0.0.{i}:8080" for i in range(1, proxy_count + 1)],
            transport_factory=lambda _p: httpx.MockTransport(lambda _r: httpx.Response(200)),
        )
        proxy_pool.set_proxy_pool_for_tests(pool)

    try:
        assert manga_export.effective_manga_export_max_concurrent() == expected_limit

        # Explicit integer override wins over auto scaling.
        monkeypatch.setenv("MANGA_EXPORT_MAX_CONCURRENT", "1")
        get_settings.cache_clear()
        assert manga_export.effective_manga_export_max_concurrent() == 1
    finally:
        if pool is not None:
            await pool.aclose()


# --- Shared keep-alive httpx.AsyncClient for AniLiberty ----------------------------------


async def test_anime_client_borrows_shared_http_client_without_closing_it() -> None:
    shared = await anime_client.open_anime_http_client()
    try:
        assert anime_client.get_anime_http_client() is shared
        async with anime_client.open_anime_client() as sdk_client:
            assert sdk_client.http._client is shared
            assert sdk_client.http._owns_client is False
        # Exiting AniLiberty context manager must NOT close the borrowed lifespan client.
        assert not shared.is_closed
    finally:
        await anime_client.close_anime_http_client()

    assert shared.is_closed
    assert anime_client.get_anime_http_client() is None


# --- Active manga & ranobe jobs formatting -----------------------------------------------


def test_job_rows_combines_ranobe_and_manga_jobs_with_queue_position() -> None:
    ranobe_job = DownloadJob(
        id="r1",
        slug_url="1--ranobe",
        fmt="epub",
        status="running",
        completed=5,
        total=20,
        started_at=90.0,
    )
    manga_running = manga_export.MangaExportJob(
        id="m1",
        slug_url="2--manga",
        fmt="cbz",
        status="downloading",
        completed=12,
        total=50,
        started_at=80.0,
    )
    manga_queued = manga_export.MangaExportJob(
        id="m2",
        slug_url="3--queued-manga",
        fmt="pdf",
        status="queued",
        created_at=105.0,
    )
    manga_done = manga_export.MangaExportJob(
        id="m3",
        slug_url="4--done-manga",
        fmt="cbz",
        status="done",
    )
    manga_export._jobs.update(
        {
            manga_running.id: manga_running,
            manga_queued.id: manga_queued,
            manga_done.id: manga_done,
        }
    )
    manga_export._waiting_ids.append(manga_queued.id)

    active_manga = manga_export.list_active_manga_jobs()
    assert {j.id for j in active_manga} == {"m1", "m2"}

    rows = job_rows(
        [ranobe_job],
        now=150.0,
        manga_jobs=active_manga,
        queue_position=manga_export.get_manga_queue_position,
    )
    assert [(r["kind"], r["slug_url"], r["status"], r["progress"]) for r in rows] == [
        ("Манга", "2--manga", "скачивается", "12 из 50"),
        ("Ранобэ", "1--ranobe", "скачивается", "5 из 20"),
        ("Манга", "3--queued-manga", "в очереди (#1)", "—"),
    ]
