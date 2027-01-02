"""Tests for pre-download translation selection (branch_id), download resilience,
manga DownloadTitleInterruptedError unwrapping, deduplication, and anime_relations per_page fix."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from libsocial import ProxyPool
from libsocial.exceptions import AmbiguousChapter
from mangalib import (
    AccessBlockedError as MangaAccessBlockedError,
)
from mangalib import (
    Chapter as MangaChapter,
)
from mangalib import (
    ChapterBranch as MangaChapterBranch,
)
from mangalib import (
    DownloadTitleInterruptedError as MangaDownloadInterruptedError,
)
from mangalib import (
    MultipleTitleTranslationsError as MangaMultipleTranslationsError,
)
from mangalib import (
    PageDownloadError,
)
from mangalib import (
    Volume as MangaVolume,
)
from mangalib.models import ChapterUser as MangaChapterUser
from mangalib.models import Team as MangaTeam
from ranobelib import (
    AccessBlockedError,
    DownloadTitleInterruptedError,
)
from ranobelib.models import Chapter, ChapterBranch, ChapterUser, Team, Volume

from app.config import get_settings
from app.jobs import download as download_job
from app.jobs import manga_export, store
from app.jobs.manga_export_cache import cache_key_path
from app.jobs.models import DownloadJob
from app.main import app
from app.services import anime_relations, proxy_pool
from app.translations import summarize_title_translations


@pytest.fixture(autouse=True)
def _clean_state():
    prev_pool = proxy_pool.set_proxy_pool_for_tests(None)
    manga_export.reset_manga_export_state()
    get_settings.cache_clear()
    yield
    proxy_pool.set_proxy_pool_for_tests(prev_pool)
    manga_export.reset_manga_export_state()
    get_settings.cache_clear()


def _ranobe_branch(branch_id: int, team_name: str) -> ChapterBranch:
    return ChapterBranch(
        id=branch_id,
        branch_id=branch_id,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        teams=[Team(id=branch_id, slug=f"t{branch_id}", slug_url=f"t{branch_id}", name=team_name)],
        user=ChapterUser(id=branch_id, username=f"u{branch_id}"),
    )


def _manga_branch(
    branch_id: int, team_name: str, *, is_open: bool = True
) -> MangaChapterBranch:
    branch = MangaChapterBranch(
        id=branch_id,
        branch_id=branch_id,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        teams=[
            MangaTeam(
                id=branch_id, slug=f"t{branch_id}", slug_url=f"t{branch_id}", name=team_name
            )
        ],
        user=MangaChapterUser(id=branch_id, username=f"u{branch_id}"),
    )
    if not is_open:
        return SimpleNamespace(
            id=branch.id,
            branch_id=branch.branch_id,
            created_at=branch.created_at,
            teams=branch.teams,
            user=branch.user,
            is_open=False,
        )  # type: ignore[return-value]
    return branch


# --- Translation summary aggregation -----------------------------------------------------


def test_summarize_title_translations_handles_swapped_branch_order_and_partial_teams() -> None:
    nippa = _ranobe_branch(4667, "Nippa")
    japit = _ranobe_branch(4666, "Japit Comics")
    partial = _ranobe_branch(9000, "PartialTeam")

    volumes = [
        Volume(
            number="1",
            chapters=[
                # Order flips between chapters just like 7965--chainsaw-man in production.
                Chapter(
                    id=1,
                    volume="1",
                    number="1",
                    branches_count=3,
                    branches=[nippa, japit, partial],
                ),
                Chapter(id=2, volume="1", number="2", branches_count=2, branches=[japit, nippa]),
                Chapter(id=3, volume="1", number="3", branches_count=1, branches=[japit]),
            ],
        )
    ]

    summary = summarize_title_translations(volumes)

    assert summary.ambiguous_count == 2
    assert summary.has_complete is True
    got = [(o.branch_id, o.label, o.ambiguous_chapters, o.covers_all) for o in summary.options]
    assert got == [
        (4666, "Japit Comics", 2, True),
        (4667, "Nippa", 2, True),
        (9000, "PartialTeam", 1, False),
    ]
    assert [o.branch_id for o in summary.complete_options] == [4666, 4667]


def test_summarize_title_translations_falls_back_when_no_branch_covers_all() -> None:
    a = _ranobe_branch(1, "Team A")
    b = _ranobe_branch(2, "Team B")
    c = _ranobe_branch(3, "Team C")
    d = _ranobe_branch(4, "Team D")

    volumes = [
        Volume(
            number="1",
            chapters=[
                Chapter(id=1, volume="1", number="1", branches_count=2, branches=[a, b]),
                Chapter(id=2, volume="1", number="2", branches_count=2, branches=[c, d]),
            ],
        )
    ]

    summary = summarize_title_translations(volumes)

    assert summary.ambiguous_count == 2
    assert summary.has_complete is False
    assert summary.complete_options == []
    assert len(summary.fallback_variants) == 2


def test_summarize_title_translations_open_only_ignores_closed_manga_branches() -> None:
    open_branch = _manga_branch(10, "OpenTeam", is_open=True)
    closed_branch = _manga_branch(20, "PaidTeam", is_open=False)

    volumes = [
        SimpleNamespace(
            number="1",
            chapters=[
                SimpleNamespace(volume="1", number="1", branches=[open_branch, closed_branch])
            ],
        )
    ]

    summary = summarize_title_translations(volumes, open_only=True)
    assert summary.ambiguous_count == 0
    assert summary.options == []


# --- Ranobe download resilience, concurrency cap, deduplication --------------------------


async def test_ranobe_download_resumes_after_pooled_waf_cooldown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_pool = ProxyPool(
        proxies=["http://10.0.0.1:8080", "http://10.0.0.2:8080", "http://10.0.0.3:8080", "http://10.0.0.4:8080"],
        transport_factory=lambda _p: httpx.MockTransport(lambda _r: httpx.Response(200)),
    )
    proxy_pool.set_proxy_pool_for_tests(fake_pool)
    monkeypatch.setattr(fake_pool, "min_cooldown_remaining", lambda host: 45.0)

    calls = 0
    observed_concurrency: list[int | None] = []
    observed_branch_ids: list[int | None] = []
    seen_pauses: list[tuple[str | None, int | None]] = []

    class _FakeLib:
        async def download_title(
            self,
            *,
            branch_id=None,
            translation_index=None,
            chapter_delay=0.0,
            on_chapter=None,
            concurrency=None,
        ):
            nonlocal calls
            calls += 1
            observed_concurrency.append(concurrency)
            observed_branch_ids.append(branch_id)
            if calls == 1:
                try:
                    raise AccessBlockedError("https://api.cdnlibs.org/api/manga/1--demo/chapter")
                except AccessBlockedError as cause:
                    exc = DownloadTitleInterruptedError(
                        "1--demo", volumes=[], completed=300, total=500
                    )
                    exc.__cause__ = cause
                    raise exc from cause
            if on_chapter:
                on_chapter(1, 1)
            return [Volume(number="1", chapters=[Chapter(id=1, volume="1", number="1")])]

        async def export(self, chapters, *, fmt, path):
            Path(path).write_bytes(b"ok")

    @asynccontextmanager
    async def _fake_open(_slug: str):
        yield _FakeLib()

    monkeypatch.setattr(download_job, "open_client", _fake_open)
    monkeypatch.setattr(download_job, "_record_history", AsyncMock())

    job = DownloadJob(id="j-waf", slug_url="1--demo", fmt="epub")
    sleeps: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        sleeps.append(delay)
        seen_pauses.append((job.pause_reason, download_job.job_retry_in_seconds(job)))

    try:
        await download_job.run_download_job(job, branch_id=4666, sleep=_fake_sleep)
    finally:
        if job.result_path:
            job.result_path.unlink(missing_ok=True)
        await fake_pool.aclose()

    assert job.status == "done"
    assert calls == 2
    assert observed_branch_ids == [4666, 4666]
    # 4 proxies capped at _BULK_CONCURRENCY_CAP (3), not 2 * 4 = 8.
    assert observed_concurrency == [3, 3]
    assert sleeps == [47.0]  # 45s cooldown + 2s buffer
    assert seen_pauses[0][0] == "blocked"
    assert seen_pauses[0][1] is not None and seen_pauses[0][1] >= 45
    assert job.pause_reason is None
    assert job.retry_after_at is None


async def test_find_active_job_deduplicates_matching_ranobe_downloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(store, "_jobs", {})
    monkeypatch.setattr(store, "_tasks", {})
    job = store.create_job("122448--shadow-slave", "epub", user_id=5, branch_id=13947)
    job.status = "running"

    # Without a live tracked task, an orphaned job is not reused.
    assert store.find_active_job("122448--shadow-slave", "epub", 5, branch_id=13947) is None

    gate = asyncio.Event()
    task = asyncio.create_task(gate.wait())
    store.track_task(job.id, task)
    try:
        assert store.find_active_job("122448--shadow-slave", "epub", 5, branch_id=13947) is job
        # Different branch_id, format, or user must NOT collide.
        assert store.find_active_job("122448--shadow-slave", "epub", 5, branch_id=99999) is None
        assert store.find_active_job("122448--shadow-slave", "fb2", 5, branch_id=13947) is None
        assert store.find_active_job("122448--shadow-slave", "epub", 6, branch_id=13947) is None
    finally:
        gate.set()
        await task

    assert store.find_active_job("122448--shadow-slave", "epub", 5, branch_id=13947) is None


# --- Manga export error unwrapping, retries, branch_id & needs_translation ---------------


async def test_manga_export_unwraps_download_title_interrupted_cause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MANGA_EXPORT_CACHE_TTL_SECONDS", "0")
    get_settings.cache_clear()

    @asynccontextmanager
    async def _fake_open(_slug: str):
        lib = MagicMock()

        async def _download_title(**_kwargs):
            try:
                raise MangaAccessBlockedError("https://api.cdnlibs.org/api/manga/43--bleach/chapter")
            except MangaAccessBlockedError as cause:
                exc = MangaDownloadInterruptedError(
                    "43--bleach", volumes=[], completed=451, total=711
                )
                exc.__cause__ = cause
                raise exc from cause

        lib.download_title = AsyncMock(side_effect=_download_title)
        yield lib

    monkeypatch.setattr(manga_export, "open_manga_client", _fake_open)
    monkeypatch.setattr(manga_export, "record_manga_export_history", AsyncMock())

    job = manga_export.MangaExportJob(id="mg-bleach", slug_url="43--bleach", fmt="cbz")
    await manga_export._run_manga_export(job)

    assert job.status == "error"
    assert job.error == (
        "Источник тайтлов временно блокирует наши запросы, попробуйте позже "
        "(скачано 451 из 711 глав)"
    )


async def test_manga_export_retries_pooled_waf_and_page_download_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MANGA_EXPORT_CACHE_TTL_SECONDS", "0")
    get_settings.cache_clear()

    fake_pool = ProxyPool(
        proxies=["http://10.0.0.1:8080", "http://10.0.0.2:8080"],
        transport_factory=lambda _p: httpx.MockTransport(lambda _r: httpx.Response(200)),
    )
    proxy_pool.set_proxy_pool_for_tests(fake_pool)
    monkeypatch.setattr(fake_pool, "min_cooldown_remaining", lambda host: 20.0)

    dl_calls = 0
    exp_calls = 0

    @asynccontextmanager
    async def _fake_open(_slug: str):
        lib = MagicMock()

        async def _download_title(**kwargs):
            nonlocal dl_calls
            dl_calls += 1
            assert kwargs.get("branch_id") == 4666
            if dl_calls == 1:
                try:
                    raise MangaAccessBlockedError("https://api.cdnlibs.org/api/manga/43--bleach/chapter")
                except MangaAccessBlockedError as cause:
                    exc = MangaDownloadInterruptedError(
                        "43--bleach", volumes=[], completed=10, total=20
                    )
                    exc.__cause__ = cause
                    raise exc from cause
            return [MangaVolume(number="1", chapters=[MangaChapter(id=1, volume="1", number="1")])]

        async def _export(_chapters, *, fmt: str, path: str | Path, on_chapter=None):
            nonlocal exp_calls
            exp_calls += 1
            if exp_calls == 1:
                raise PageDownloadError([("https://img3.cdnlibs.org/1.jpg", "HTTP 502")])
            Path(path).write_bytes(b"PK\x03\x04ok")
            if on_chapter:
                on_chapter(1, 1)
            return Path(path)

        lib.download_title = AsyncMock(side_effect=_download_title)
        lib.export = AsyncMock(side_effect=_export)
        yield lib

    monkeypatch.setattr(manga_export, "open_manga_client", _fake_open)
    monkeypatch.setattr(manga_export, "record_manga_export_history", AsyncMock())

    sleeps: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    job = manga_export.MangaExportJob(
        id="mg-retry", slug_url="43--bleach", fmt="cbz", branch_id=4666
    )
    try:
        await manga_export._run_manga_export(job, branch_id=4666, sleep=_fake_sleep)
    finally:
        if job.result_path:
            job.result_path.unlink(missing_ok=True)
        await fake_pool.aclose()

    assert job.status == "done"
    assert dl_calls == 2
    assert exp_calls == 2
    assert sleeps == [22.0, 25.0]


async def test_manga_export_needs_translation_and_retry_with_branch_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MANGA_EXPORT_CACHE_TTL_SECONDS", "0")
    get_settings.cache_clear()

    japit = _manga_branch(4666, "Japit Comics")
    nippa = _manga_branch(4667, "Nippa")
    ambiguous = [
        AmbiguousChapter(volume="1", number="1", branches=[nippa, japit]),
        AmbiguousChapter(volume="1", number="2", branches=[japit, nippa]),
    ]
    seen_branch_ids: list[int | None] = []

    @asynccontextmanager
    async def _fake_open(_slug: str):
        lib = MagicMock()

        async def _download_title(
            *, branch_id=None, translation_index=None, on_chapter=None, **_kw
        ):
            seen_branch_ids.append(branch_id)
            if branch_id != 4666:
                raise MangaMultipleTranslationsError("7965--chainsaw-man", chapters=ambiguous)
            if on_chapter:
                on_chapter(1, 1)
            return [MangaVolume(number="1", chapters=[MangaChapter(id=1, volume="1", number="1")])]

        async def _export(_chapters, *, fmt: str, path: str | Path, on_chapter=None):
            Path(path).write_bytes(b"PK\x03\x04japit")
            return Path(path)

        lib.download_title = AsyncMock(side_effect=_download_title)
        lib.export = AsyncMock(side_effect=_export)
        yield lib

    monkeypatch.setattr(manga_export, "open_manga_client", _fake_open)
    monkeypatch.setattr(manga_export, "record_manga_export_history", AsyncMock())

    job = manga_export.start_manga_export_job("7965--chainsaw-man", "cbz")
    await asyncio.gather(*list(manga_export._tasks.values()))

    assert job.status == "needs_translation"
    assert len(job.ambiguous_chapters) == 2

    client = TestClient(app)
    st = client.get(f"/manga/7965--chainsaw-man/download/{job.id}/status")
    assert st.status_code == 200
    body = st.json()
    assert body["status"] == "needs_translation"
    assert body["retry_url"] == f"/manga/7965--chainsaw-man/download/{job.id}/retry"
    assert body["translations"]["has_complete"] is True
    assert {o["branch_id"] for o in body["translations"]["options"]} == {4666, 4667}

    # Retry with branch_id=4666 resolves the same job in place.
    manga_export.retry_manga_export_job(job, branch_id=4666)
    await asyncio.gather(*list(manga_export._tasks.values()))

    assert job.status == "done"
    assert seen_branch_ids == [None, 4666]
    assert job.result_path is not None
    job.result_path.unlink(missing_ok=True)


def test_manga_download_cache_key_separates_branch_ids(tmp_path: Path) -> None:
    p_none = cache_key_path(tmp_path, "7965--chainsaw-man", "cbz", None)
    p_4666 = cache_key_path(tmp_path, "7965--chainsaw-man", "cbz", None, branch_id=4666)
    p_4667 = cache_key_path(tmp_path, "7965--chainsaw-man", "cbz", None, branch_id=4667)

    assert len({p_none, p_4666, p_4667}) == 3


def test_manga_download_endpoint_rejects_both_branch_id_and_translation_index() -> None:
    client = TestClient(app)
    res = client.post(
        "/manga/7965--chainsaw-man/download",
        json={"fmt": "cbz", "branch_id": 4666, "translation_index": 0},
    )
    assert res.status_code == 400


# --- UI endpoints for pre-download translation selection ---------------------------------


def test_title_translations_endpoint_returns_branch_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = _ranobe_branch(101, "Jaomix")
    b = _ranobe_branch(202, "OneSecond")
    volumes = [
        Volume(
            number="1",
            chapters=[
                Chapter(id=1, volume="1", number="1", branches_count=2, branches=[a, b]),
                Chapter(id=2, volume="1", number="2", branches_count=2, branches=[b, a]),
            ],
        )
    ]

    monkeypatch.setattr(
        "app.api.titles.cached_title_info_and_toc",
        AsyncMock(return_value=(MagicMock(), volumes)),
    )

    client = TestClient(app)
    res = client.get("/titles/6712--test-novel/translations")

    assert res.status_code == 200
    data = res.json()
    assert data["ambiguous_count"] == 2
    assert data["has_complete"] is True
    assert [(o["branch_id"], o["label"], o["covers_all"]) for o in data["options"]] == [
        (101, "Jaomix", True),
        (202, "OneSecond", True),
    ]


def test_downloads_page_renders_branch_id_choices_for_manga_and_ranobe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api import downloads_section
    from app.auth.dependencies import get_current_user
    from app.db.users import User
    from app.services.titles import TitleSummary

    user = User(1, "reader@example.com", "hash", "2026-10-01T08:00:00+00:00")
    japit = _manga_branch(4666, "Japit Comics")
    nippa = _manga_branch(4667, "Nippa")
    mjob = manga_export.MangaExportJob(
        id="mg-tr-1",
        slug_url="7965--chainsaw-man",
        fmt="cbz",
        status="needs_translation",
        ambiguous_chapters=[AmbiguousChapter(volume="1", number="1", branches=[nippa, japit])],
        user_ids={1},
    )

    @asynccontextmanager
    async def _fake_conn():
        yield object()

    async def _override_user(request: Request) -> User:
        request.state.current_user = user
        return user

    app.dependency_overrides[get_current_user] = _override_user
    monkeypatch.setattr(downloads_section, "connection", _fake_conn)
    monkeypatch.setattr(downloads_section, "list_download_history", AsyncMock(return_value=[]))
    monkeypatch.setattr(downloads_section, "list_entries", AsyncMock(return_value=[]))
    monkeypatch.setattr(downloads_section, "list_active_jobs_for_user", lambda _uid: [])
    monkeypatch.setattr(downloads_section, "list_active_manga_jobs_for_user", lambda _uid: [mjob])
    monkeypatch.setattr(downloads_section, "title_summaries", AsyncMock(return_value={}))
    monkeypatch.setattr(
        downloads_section,
        "manga_title_summaries",
        AsyncMock(
            return_value={
                "7965--chainsaw-man": TitleSummary(name="Человек-бензопила", cover_url=None)
            }
        ),
    )

    try:
        res = TestClient(app).get("/downloads")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert res.status_code == 200
    assert 'action="/manga/7965--chainsaw-man/download/mg-tr-1/retry"' in res.text
    assert 'name="branch_id" value="4666"' in res.text
    assert 'name="branch_id" value="4667"' in res.text
    assert "Japit Comics" in res.text
    assert "Nippa" in res.text


def test_download_status_page_renders_branch_id_select_when_complete_exists() -> None:
    a = _ranobe_branch(101, "Jaomix")
    b = _ranobe_branch(202, "OneSecond")
    job = store.create_job("6712--test-novel", "epub")
    job.status = "needs_translation"
    job.ambiguous_chapters = [
        AmbiguousChapter(volume="1", number="1", branches=[a, b]),
        AmbiguousChapter(volume="1", number="2", branches=[b, a]),
    ]

    res = TestClient(app).get(f"/titles/6712--test-novel/download/{job.id}")

    assert res.status_code == 200
    assert 'name="branch_id"' in res.text
    assert '<option value="101">Jaomix · все 2 гл.</option>' in res.text
    assert '<option value="202">OneSecond · все 2 гл.</option>' in res.text


def test_ranobe_title_data_renders_pre_download_translation_picker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.test_titles import _fake_title

    a = _ranobe_branch(101, "Jaomix")
    b = _ranobe_branch(202, "OneSecond")
    partial = _ranobe_branch(303, "PartialTeam")
    title = _fake_title()
    volumes = [
        Volume(
            number="1",
            chapters=[
                Chapter(
                    id=1, volume="1", number="1", branches_count=3, branches=[a, b, partial]
                ),
                Chapter(id=2, volume="1", number="2", branches_count=2, branches=[b, a]),
            ],
        )
    ]

    monkeypatch.setattr(
        "app.api.titles.cached_title_info_and_toc",
        AsyncMock(return_value=(title, volumes)),
    )

    res = TestClient(app).get("/titles/6712--test-novel/data")

    assert res.status_code == 200
    assert 'data-role="title-download-translation"' in res.text
    assert 'form="tp-download-form" name="branch_id"' in res.text
    assert '<option value="101">Jaomix · все 2 гл.</option>' in res.text
    assert '<option value="202">OneSecond · все 2 гл.</option>' in res.text
    assert '<option value="" disabled>PartialTeam · 1 из 2 гл. (неполный)</option>' in res.text


def test_manga_title_page_renders_pre_download_translation_picker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mangalib.models import Title as MangaTitle

    from app.services.relations import TitleRelations

    japit = _manga_branch(4666, "Japit Comics")
    nippa = _manga_branch(4667, "Nippa")
    title = MangaTitle.model_validate(
        {
            "id": 7965,
            "name": "Chainsaw Man",
            "rus_name": "Человек-бензопила",
            "slug": "chainsaw-man",
            "slug_url": "7965--chainsaw-man",
            "cover": {},
            "status": {"id": 1, "label": "Онгоинг"},
            "ageRestriction": {"id": 1, "label": "18+"},
        }
    )
    volumes = [
        MangaVolume(
            number="1",
            chapters=[
                MangaChapter(
                    id=1, volume="1", number="1", branches_count=2, branches=[nippa, japit]
                ),
                MangaChapter(
                    id=2, volume="1", number="2", branches_count=2, branches=[japit, nippa]
                ),
            ],
        )
    ]

    monkeypatch.setattr(
        "app.api.manga.get_manga_info_and_toc",
        AsyncMock(return_value=(title, volumes)),
    )
    monkeypatch.setattr(
        "app.api.manga._safe_manga_relations",
        AsyncMock(return_value=TitleRelations()),
    )
    monkeypatch.setattr("app.api.manga._has_title_panels", AsyncMock(return_value=False))

    res = TestClient(app).get("/manga/7965--chainsaw-man")

    assert res.status_code == 200
    assert 'data-role="manga-download-translation"' in res.text
    assert 'data-role="manga-export-translation"' in res.text
    assert '<option value="branch:4666">Japit Comics · все 2 гл.</option>' in res.text
    assert '<option value="branch:4667">Nippa · все 2 гл.</option>' in res.text


# --- anime_relations per_page=10 fix -----------------------------------------------------


async def test_anime_relations_search_ranobe_uses_valid_sdk_per_page() -> None:
    captured: dict[str, object] = {}

    class _FakeCatalog:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def list_titles(self, **kwargs):
            captured.update(kwargs)
            assert 10 <= kwargs["per_page"] <= 60
            return SimpleNamespace(items=[])

    with patch.object(anime_relations, "get_catalog", return_value=_FakeCatalog()):
        items = await anime_relations._search_ranobe(["Sono Bisque Doll"])

    assert items == []
    assert captured["per_page"] == 10
