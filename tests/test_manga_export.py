"""Tests for manga CBZ/PDF export, size estimation and background jobs (wave 43, PR 386)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import Request
from fastapi.testclient import TestClient
from mangalib import Chapter, Volume

from app.jobs import manga_export
from app.main import app

client = TestClient(app, raise_server_exceptions=False)


def test_manga_estimate_size_returns_formatted_bytes() -> None:
    with patch(
        "app.api.manga.estimate_manga_title_size",
        AsyncMock(return_value=125 * 1024 * 1024),
    ):
        res = client.get("/manga/7965--chainsaw-man/estimate-size")

    assert res.status_code == 200
    assert res.json() == {"bytes": 131072000, "formatted": "125.0 МБ"}


def test_export_manga_chapter_streams_file_and_cleans_up(tmp_path: Path) -> None:
    created_paths: list[Path] = []
    fake_ch = Chapter(id=1, volume="1", number="1", name="Глава 1")

    async def _fake_export(_chapters, *, fmt: str, path: str | Path) -> Path:
        p = Path(path)
        p.write_bytes(b"PK\x03\x04fake-cbz")
        created_paths.append(p)
        return p

    fake_lib = MagicMock()
    fake_lib.get_chapter = AsyncMock(return_value=fake_ch)
    fake_lib.export = AsyncMock(side_effect=_fake_export)

    @asynccontextmanager
    async def _open(_slug: str):
        yield fake_lib

    with patch("app.api.manga.open_manga_client", _open):
        res = client.get("/manga/7965--chainsaw-man/chapters/1/1/export?fmt=cbz")

    assert res.status_code == 200
    assert res.content == b"PK\x03\x04fake-cbz"
    assert "7965--chainsaw-man--1-1.cbz" in res.headers["content-disposition"]
    assert len(created_paths) == 1
    assert not created_paths[0].exists()  # cleaned up by BackgroundTask


def test_export_manga_volume_and_unknown_format_rejection() -> None:
    bad = client.get("/manga/7965--chainsaw-man/chapters/1/1/export?fmt=exe")
    assert bad.status_code == 400

    fake_vol = Volume(number="1", chapters=[Chapter(id=1, volume="1", number="1")])

    async def _fake_export(_chapters, *, fmt: str, path: str | Path) -> Path:
        p = Path(path)
        p.write_bytes(b"%PDF-1.4 fake")
        return p

    fake_lib = MagicMock()
    fake_lib.get_volume = AsyncMock(return_value=fake_vol)
    fake_lib.export = AsyncMock(side_effect=_fake_export)

    @asynccontextmanager
    async def _open(_slug: str):
        yield fake_lib

    with patch("app.api.manga.open_manga_client", _open):
        res = client.get("/manga/7965--chainsaw-man/volumes/1/export?fmt=pdf")

    assert res.status_code == 200
    assert res.content.startswith(b"%PDF-1.4")


def test_manga_background_download_job_supports_resume_and_ttl_cleanup(tmp_path: Path) -> None:
    import time

    out = tmp_path / "7965--chainsaw-man.cbz"
    out.write_bytes(b"PK\x03\x04whole-title")

    job = manga_export.MangaExportJob(
        id="job-123",
        slug_url="7965--chainsaw-man",
        fmt="cbz",
        status="done",
        completed=5,
        total=5,
        result_path=out,
        delete_after_serve=True,
        finished_at=time.monotonic(),
    )
    manga_export._jobs[job.id] = job
    try:
        st = client.get("/manga/7965--chainsaw-man/download/job-123/status")
        assert st.status_code == 200
        assert st.json()["ready"] is True
        assert st.json()["completed"] == 5

        dl = client.get("/manga/7965--chainsaw-man/download/job-123/file")
        assert dl.status_code == 200
        assert dl.headers.get("x-accel-buffering") == "no"
        assert dl.content == b"PK\x03\x04whole-title"
        assert out.exists()

        # Browser resume / Range retry on the same URL succeeds while within TTL
        resumed = client.get(
            "/manga/7965--chainsaw-man/download/job-123/file",
            headers={"Range": "bytes=0-3"},
        )
        assert resumed.status_code == 206
        assert resumed.content == b"PK\x03\x04"

        # Once TTL expires, the uncached temp file is swept and returns 404
        job.finished_at = time.monotonic() - 10_000
        expired = client.get("/manga/7965--chainsaw-man/download/job-123/file")
        assert expired.status_code == 404
        assert not out.exists()
    finally:
        manga_export._jobs.pop("job-123", None)


async def test_manga_export_queue_serializes_jobs_and_rejects_overflow(monkeypatch) -> None:
    import asyncio

    from app.config import get_settings

    monkeypatch.setenv("MANGA_EXPORT_MAX_CONCURRENT", "1")
    monkeypatch.setenv("MANGA_EXPORT_MAX_QUEUED", "1")
    monkeypatch.setenv("MANGA_EXPORT_CACHE_TTL_SECONDS", "0")
    get_settings.cache_clear()
    manga_export.reset_manga_export_state()

    gate = asyncio.Event()
    started: list[str] = []

    @asynccontextmanager
    async def _open(slug: str):
        lib = MagicMock()

        async def _download_title(*, translation_index=None, on_chapter=None):
            started.append(slug)
            if slug == "1--first":
                await gate.wait()
            if on_chapter:
                on_chapter(1, 1)
            return [Volume(number="1", chapters=[Chapter(id=1, volume="1", number="1")])]

        async def _export(_chapters, *, fmt: str, path: str | Path, on_chapter=None):
            Path(path).write_bytes(b"PK\x03\x04ok")
            if on_chapter:
                on_chapter(1, 1)
            return Path(path)

        lib.download_title = AsyncMock(side_effect=_download_title)
        lib.export = AsyncMock(side_effect=_export)
        yield lib

    try:
        with patch("app.jobs.manga_export.open_manga_client", _open):
            job1 = manga_export.start_manga_export_job("1--first", "cbz")
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert started == ["1--first"]
            assert job1.status == "downloading"
            assert manga_export.get_manga_queue_position(job1.id) == 0

            job2 = manga_export.start_manga_export_job("2--second", "cbz")
            await asyncio.sleep(0)
            assert job2.status == "queued"
            assert manga_export.get_manga_queue_position(job2.id) == 1
            assert started == ["1--first"]

            # Queue is now full (1 active + 1 waiting with max_queued=1)
            try:
                manga_export.start_manga_export_job("3--third", "cbz")
                raise AssertionError("expected MangaExportQueueFullError")
            except manga_export.MangaExportQueueFullError:
                pass

            gate.set()
            await asyncio.gather(*list(manga_export._tasks.values()))

            assert job1.status == "done"
            assert job2.status == "done"
            assert started == ["1--first", "2--second"]
            assert manga_export.get_manga_queue_position(job2.id) == 0
            if job1.result_path:
                job1.result_path.unlink(missing_ok=True)
            if job2.result_path:
                job2.result_path.unlink(missing_ok=True)
    finally:
        manga_export.reset_manga_export_state()
        get_settings.cache_clear()


def test_manga_download_endpoint_returns_429_when_queue_full() -> None:
    with patch(
        "app.api.manga.start_manga_export_job",
        side_effect=manga_export.MangaExportQueueFullError("full"),
    ):
        res = client.post("/manga/7965--chainsaw-man/download", json={"fmt": "cbz"})
    assert res.status_code == 429
    assert "Очередь" in res.json()["detail"]


def test_manga_export_cache_ttl_and_lru_eviction(tmp_path: Path, monkeypatch) -> None:
    from app.config import get_settings
    from app.jobs.manga_export_cache import get_cached_export, store_cached_export

    cache_dir = tmp_path / "export_cache"
    monkeypatch.setenv("MANGA_EXPORT_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("MANGA_EXPORT_CACHE_TTL_SECONDS", "3600")
    monkeypatch.setenv("MANGA_EXPORT_CACHE_MAX_BYTES", "100")
    get_settings.cache_clear()

    try:
        src1 = tmp_path / "a.cbz"
        src1.write_bytes(b"a" * 60)
        stored1 = store_cached_export("1--first", "cbz", None, src1, now=1000.0)
        assert stored1 is not None and stored1.exists()
        assert not src1.exists()

        # Hit within TTL refreshes mtime
        assert get_cached_export("1--first", "cbz", None, now=1200.0) == stored1

        # Second entry exceeds 100-byte cap (60 + 60 = 120) -> oldest (1--first) evicted
        src2 = tmp_path / "b.cbz"
        src2.write_bytes(b"b" * 60)
        stored2 = store_cached_export("2--second", "cbz", None, src2, now=1300.0)
        assert stored2 is not None and stored2.exists()
        assert not stored1.exists()

        # Expired entry is purged on lookup
        assert get_cached_export("2--second", "cbz", None, now=1300.0 + 3601.0) is None
        assert not stored2.exists()

        # Oversized archive (> max_bytes) is NOT cached and src stays intact
        big = tmp_path / "big.cbz"
        big.write_bytes(b"x" * 150)
        assert store_cached_export("3--big", "cbz", None, big, now=1400.0) is None
        assert big.exists()
    finally:
        get_settings.cache_clear()


async def test_manga_export_cache_hit_and_queued_duplicate_reuse(
    tmp_path: Path, monkeypatch
) -> None:
    import asyncio

    from app.config import get_settings

    cache_dir = tmp_path / "export_cache"
    monkeypatch.setenv("MANGA_EXPORT_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("MANGA_EXPORT_CACHE_TTL_SECONDS", "3600")
    monkeypatch.setenv("MANGA_EXPORT_CACHE_MAX_BYTES", "1048576")
    monkeypatch.setenv("MANGA_EXPORT_MAX_CONCURRENT", "1")
    monkeypatch.setenv("MANGA_EXPORT_MAX_QUEUED", "5")
    get_settings.cache_clear()
    manga_export.reset_manga_export_state()

    gate = asyncio.Event()
    sdk_calls = 0

    @asynccontextmanager
    async def _open(_slug: str):
        nonlocal sdk_calls
        sdk_calls += 1
        lib = MagicMock()

        async def _download_title(*, translation_index=None, on_chapter=None):
            await gate.wait()
            if on_chapter:
                on_chapter(1, 1)
            return [Volume(number="1", chapters=[Chapter(id=1, volume="1", number="1")])]

        async def _export(_chapters, *, fmt: str, path: str | Path, on_chapter=None):
            Path(path).write_bytes(b"PK\x03\x04cached-archive")
            if on_chapter:
                on_chapter(1, 1)
            return Path(path)

        lib.download_title = AsyncMock(side_effect=_download_title)
        lib.export = AsyncMock(side_effect=_export)
        yield lib

    try:
        with patch("app.jobs.manga_export.open_manga_client", _open):
            job1 = manga_export.start_manga_export_job("7965--chainsaw-man", "cbz")
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            # Second identical request attaches to the in-flight job instead of queuing a duplicate
            job2 = manga_export.start_manga_export_job("7965--chainsaw-man", "cbz")
            assert job2 is job1
            assert manga_export.get_manga_queue_position(job2.id) == 0

            gate.set()
            await asyncio.gather(*list(manga_export._tasks.values()))

            assert sdk_calls == 1
            assert job1.status == "done" and job1.cached is False
            assert job1.result_path is not None and job1.result_path.exists()

            # Serving a cached file must NOT delete it from cache
            dl1 = client.get(f"/manga/7965--chainsaw-man/download/{job1.id}/file")
            assert dl1.status_code == 200
            assert dl1.content == b"PK\x03\x04cached-archive"

            # A brand-new third request hits the cache immediately without touching the SDK
            res3 = client.post("/manga/7965--chainsaw-man/download", json={"fmt": "cbz"})
            assert res3.status_code == 202
            body3 = res3.json()
            assert body3["status"] == "done"
            assert body3["cached"] is True
            assert body3["ready"] is True
            assert sdk_calls == 1

            dl3 = client.get(body3["file_url"])
            assert dl3.status_code == 200
            assert dl3.content == b"PK\x03\x04cached-archive"
    finally:
        manga_export.reset_manga_export_state()
        get_settings.cache_clear()


async def test_manga_export_reuses_ready_uncached_oversized_job(
    tmp_path: Path, monkeypatch
) -> None:
    import time

    from app.config import get_settings

    monkeypatch.setenv("MANGA_EXPORT_CACHE_TTL_SECONDS", "0")
    get_settings.cache_clear()
    manga_export.reset_manga_export_state()

    out = tmp_path / "4115--initial-d.cbz"
    out.write_bytes(b"PK\x03\x04huge-cbz")
    ready_job = manga_export.MangaExportJob(
        id="ready-huge",
        slug_url="4115--initial-d",
        fmt="cbz",
        status="done",
        completed=731,
        total=731,
        result_path=out,
        delete_after_serve=True,
        finished_at=time.monotonic(),
    )
    manga_export._jobs[ready_job.id] = ready_job
    try:
        reused = manga_export.start_manga_export_job("4115--initial-d", "cbz")
        assert reused is ready_job
        assert reused.result_path == out
    finally:
        manga_export.reset_manga_export_state()
        get_settings.cache_clear()


def test_manga_export_eta_and_status_payload() -> None:
    job = manga_export.MangaExportJob(
        id="job-eta",
        slug_url="7965--chainsaw-man",
        fmt="cbz",
        status="exporting",
        completed=10,
        total=30,
        phase_started_at=100.0,
        recent_ticks=[(120.0, 5), (140.0, 10)],  # 5 chapters in 20s -> 4s/ch -> 80s left
    )
    assert manga_export.estimate_manga_eta_seconds(job, now=140.0) == 80

    # Fallback to phase_started_at when only one tick exists
    single_tick = manga_export.MangaExportJob(
        id="job-eta-single",
        slug_url="7965--chainsaw-man",
        fmt="cbz",
        status="exporting",
        completed=2,
        total=10,
        phase_started_at=100.0,
        recent_ticks=[(110.0, 2)],  # 2 chapters in 10s -> 5s/ch -> 40s left
    )
    assert manga_export.estimate_manga_eta_seconds(single_tick, now=110.0) == 40

    # No ETA when queued or complete
    queued = manga_export.MangaExportJob(
        id="job-q", slug_url="7965--chainsaw-man", fmt="cbz", status="queued"
    )
    assert manga_export.estimate_manga_eta_seconds(queued) is None

    manga_export._jobs[job.id] = job
    try:
        st = client.get("/manga/7965--chainsaw-man/download/job-eta/status")
        assert st.status_code == 200
        body = st.json()
        assert body["eta_seconds"] == 80
        assert body["queue_position"] == 0
        assert body["cached"] is False
    finally:
        manga_export._jobs.pop(job.id, None)


def test_manga_export_js_handles_queue_eta_and_cache() -> None:
    root = Path(__file__).resolve().parents[1]
    js = (root / "app/static/js/manga-export.js").read_text(encoding="utf-8")
    assert "formatEta" in js
    assert "queue_position" in js
    assert "eta_seconds" in js
    assert "из кэша" in js
    assert "triggerFileDownload" in js
    # status and estimate button live in the sibling .mg-tp-export-meta outside manga-export-panel
    assert 'document.querySelector(\'[data-role="manga-export-status"]\')' in js
    assert 'document.querySelector(\'[data-role="manga-estimate-size"]\')' in js

    sw = (root / "app/pwa/service-worker.js").read_text(encoding="utf-8")
    assert 'pathname.endsWith("/file") || pathname.endsWith("/export")' in sw

    dl_js = (root / "app/static/js/downloads-status.js").read_text(encoding="utf-8")
    assert "downloading:" in dl_js
    assert "cancelUrl" in dl_js


def test_manga_export_user_tracking_ready_delivery_and_cancel(tmp_path: Path) -> None:
    archive = tmp_path / "manga.cbz"
    archive.write_bytes(b"PK\x03\x04done")

    active = manga_export.MangaExportJob(
        id="mg-active",
        slug_url="3471--guran-buru",
        fmt="cbz",
        status="exporting",
        completed=50,
        total=144,
        user_ids={1, 2},
    )
    ready = manga_export.MangaExportJob(
        id="mg-ready",
        slug_url="7965--chainsaw-man",
        fmt="cbz",
        status="done",
        result_path=archive,
        user_ids={1},
    )
    anon = manga_export.MangaExportJob(
        id="mg-anon",
        slug_url="999--anon",
        fmt="cbz",
        status="downloading",
    )
    manga_export._jobs.update({active.id: active, ready.id: ready, anon.id: anon})

    assert [j.id for j in manga_export.list_active_manga_jobs_for_user(1)] == ["mg-active"]
    assert [j.id for j in manga_export.list_active_manga_jobs_for_user(99)] == []
    assert [j.id for j in manga_export.list_ready_manga_jobs_for_user(1)] == ["mg-ready"]
    assert (
        manga_export.ready_manga_file_url("mg-ready", 1)
        == "/manga/7965--chainsaw-man/download/mg-ready/file"
    )
    assert manga_export.ready_manga_file_url("mg-ready", 2) is None

    # Delivering hides it from /downloads/ready for that user without deleting the file.
    manga_export.mark_manga_job_delivered(ready, 1)
    assert manga_export.list_ready_manga_jobs_for_user(1) == []
    assert manga_export.get_manga_job_file(ready) == archive

    # Cancelling for user 1 detaches user 1 while keeping the shared job alive for user 2.
    assert manga_export.cancel_manga_export_job("mg-active", 1) is True
    assert active.status == "exporting"
    assert active.user_ids == {2}
    # Cancelling for the last remaining subscriber cancels the job.
    assert manga_export.cancel_manga_export_job("mg-active", 2) is True
    assert active.status == "cancelled"


async def test_downloads_status_ready_and_page_include_manga_exports(
    tmp_path: Path, monkeypatch
) -> None:
    from types import SimpleNamespace

    from app.api import downloads_section
    from app.auth.dependencies import get_current_user, require_current_user
    from app.db.downloads import DownloadHistoryEntry
    from app.services.titles import TitleSummary

    fake_user = SimpleNamespace(
        id=7,
        timezone="UTC",
        nickname="tester",
        email="t@example.com",
        avatar_path=None,
        is_email_verified=True,
        notifications_muted=False,
    )

    def _override_user(request: Request):
        request.state.current_user = fake_user
        return fake_user
    archive = tmp_path / "guran.cbz"
    archive.write_bytes(b"PK\x03\x04cbz")

    active_job = manga_export.MangaExportJob(
        id="mg-live-7",
        slug_url="3471--guran-buru",
        fmt="cbz",
        status="exporting",
        completed=87,
        total=144,
        phase_started_at=100.0,
        user_ids={7},
    )
    ready_job = manga_export.MangaExportJob(
        id="mg-done-7",
        slug_url="7965--chainsaw-man",
        fmt="cbz",
        status="done",
        result_path=archive,
        user_ids={7},
    )
    manga_export._jobs.update({active_job.id: active_job, ready_job.id: ready_job})

    @asynccontextmanager
    async def _fake_conn():
        yield MagicMock()

    history_rows = [
        DownloadHistoryEntry(
            id=11,
            user_id=7,
            slug_url="7965--chainsaw-man",
            fmt="cbz",
            status="done",
            chapter_count=97,
            error=None,
            finished_at="2026-12-30T10:00:00+00:00",
            job_id="mg-done-7",
            media_kind="manga",
        )
    ]

    app.dependency_overrides[get_current_user] = _override_user
    app.dependency_overrides[require_current_user] = _override_user
    monkeypatch.setattr(downloads_section, "connection", _fake_conn)
    monkeypatch.setattr(
        downloads_section, "list_download_history", AsyncMock(return_value=history_rows)
    )
    monkeypatch.setattr(downloads_section, "list_entries", AsyncMock(return_value=[]))
    monkeypatch.setattr(downloads_section, "title_summaries", AsyncMock(return_value={}))
    monkeypatch.setattr(
        downloads_section,
        "manga_title_summaries",
        AsyncMock(
            return_value={
                "3471--guran-buru": TitleSummary(name="Необъятный океан", cover_url=None),
                "7965--chainsaw-man": TitleSummary(name="Человек-бензопила", cover_url=None),
            }
        ),
    )

    strict_client = TestClient(app, raise_server_exceptions=True)
    try:
        st = strict_client.get("/downloads/status")
        assert st.status_code == 200
        assert st.json() == [
            {
                "job_id": "mg-live-7",
                "slug_url": "3471--guran-buru",
                "fmt": "cbz",
                "media_kind": "manga",
                "status": "exporting",
                "completed": 87,
                "total": 144,
                "queue_position": 0,
                "eta_seconds": st.json()[0]["eta_seconds"],
            }
        ]

        rd = strict_client.get("/downloads/ready")
        assert rd.status_code == 200
        assert rd.json() == [
            {
                "job_id": "mg-done-7",
                "slug_url": "7965--chainsaw-man",
                "fmt": "cbz",
                "media_kind": "manga",
                "file_url": "/manga/7965--chainsaw-man/download/mg-done-7/file",
            }
        ]

        page = strict_client.get("/downloads")
        assert page.status_code == 200
        assert "Необъятный океан" in page.text
        assert "Сборка CBZ · глава 87 из 144" in page.text
        assert 'data-cancel-url="/manga/3471--guran-buru/download/mg-live-7/cancel"' in page.text
        assert "Человек-бензопила" in page.text
        assert "/manga/7965--chainsaw-man/download/mg-done-7/file" in page.text

        # Fetching the file marks it delivered so /downloads/ready clears for this user.
        dl = strict_client.get("/manga/7965--chainsaw-man/download/mg-done-7/file")
        assert dl.status_code == 200
        assert strict_client.get("/downloads/ready").json() == []

        # Cancelling via the manga cancel endpoint removes the active job for this user.
        cancel = strict_client.post("/manga/3471--guran-buru/download/mg-live-7/cancel")
        assert cancel.status_code == 204
        assert strict_client.get("/downloads/status").json() == []
    finally:
        app.dependency_overrides.clear()


def test_export_cache_protects_undelivered_archives_from_eviction(
    tmp_path: Path, monkeypatch
) -> None:
    from app.config import get_settings
    from app.jobs.manga_export_cache import store_cached_export

    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("MANGA_EXPORT_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("MANGA_EXPORT_CACHE_TTL_SECONDS", "3600")
    monkeypatch.setenv("MANGA_EXPORT_CACHE_MAX_BYTES", "100")
    get_settings.cache_clear()

    try:
        src1 = tmp_path / "first.cbz"
        src1.write_bytes(b"a" * 70)
        stored1 = store_cached_export("1--first", "cbz", None, src1, now=1000.0)
        assert stored1 is not None and stored1.exists()

        # Storing a second 70-byte archive exceeds 100 bytes, but protecting stored1 keeps it.
        src2 = tmp_path / "second.cbz"
        src2.write_bytes(b"b" * 70)
        stored2 = store_cached_export(
            "2--second", "cbz", None, src2, now=1010.0, protected_paths={stored1}
        )
        assert stored2 is not None and stored2.exists()
        assert stored1.exists()

        # Once stored1 is no longer protected, storing a third archive evicts it normally.
        src3 = tmp_path / "third.cbz"
        src3.write_bytes(b"c" * 70)
        stored3 = store_cached_export("3--third", "cbz", None, src3, now=1020.0)
        assert stored3 is not None and stored3.exists()
        assert not stored1.exists()
    finally:
        get_settings.cache_clear()
