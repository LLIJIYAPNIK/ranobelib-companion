"""Tests for manga CBZ/PDF export, size estimation and background jobs (wave 43, PR 386)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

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


def test_manga_background_download_job_status_and_one_shot_file(tmp_path: Path) -> None:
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
    )
    manga_export._jobs[job.id] = job
    try:
        st = client.get("/manga/7965--chainsaw-man/download/job-123/status")
        assert st.status_code == 200
        assert st.json()["ready"] is True
        assert st.json()["completed"] == 5

        dl = client.get("/manga/7965--chainsaw-man/download/job-123/file")
        assert dl.status_code == 200
        assert dl.content == b"PK\x03\x04whole-title"
        assert not out.exists()

        # Second download of the same one-shot file returns 404
        again = client.get("/manga/7965--chainsaw-man/download/job-123/file")
        assert again.status_code == 404
    finally:
        manga_export._jobs.pop("job-123", None)
