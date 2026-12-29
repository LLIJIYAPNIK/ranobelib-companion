"""Unit tests for the MangaLib SDK service layer (wave 43, PR 381)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, create_autospec, patch

import pytest
from mangalib import (
    CatalogPage,
    Chapter,
    Country,
    Genre,
    Label,
    MangaLib,
    Page,
    Title,
    TitleNotFoundError,
)
from mangalib.models import Cover

from app.config import get_settings
from app.services import manga, manga_client


def _sample_title(slug_url: str = "7965--chainsaw-man", *, type_label: str = "Манга") -> Title:
    return Title(
        id=7965,
        slug="chainsaw-man",
        slug_url=slug_url,
        name="Chainsaw Man",
        rus_name="Человек-бензопила",
        cover=Cover(default="https://cover.imglib.info/uploads/cover/chainsaw/cover/default.jpg"),
        type=Country(id=1, name=type_label),
        status=Label(id=1, label="Онгоинг"),
        ageRestriction=Label(id=3, label="16+"),
    )


def test_available_export_formats_includes_cbz_and_pdf() -> None:
    formats = manga.available_manga_export_formats()
    assert "cbz" in formats
    assert "pdf" in formats


def test_is_webtoon_type_detects_manhwa_manhua_webtoon() -> None:
    assert not manga.is_webtoon_type(_sample_title(type_label="Манга"))
    assert manga.is_webtoon_type(_sample_title(type_label="Манхва"))
    assert manga.is_webtoon_type(_sample_title(type_label="Маньхуа"))
    assert manga.is_webtoon_type(_sample_title(type_label="Вебтун"))


async def test_open_manga_client_maps_value_error_to_title_not_found() -> None:
    with pytest.raises(TitleNotFoundError):
        async with manga_client.open_manga_client("not-a-valid-slug"):
            pass


def test_get_manga_client_uses_configured_cache_dir_and_ttl(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MANGALIB_CACHE_DIR", str(tmp_path / "mcache"))
    monkeypatch.setenv("MANGALIB_CACHE_TTL_SECONDS", "1234")
    get_settings.cache_clear()

    with patch("app.services.manga_client.MangaLib") as cls:
        manga_client.get_manga_client("7965--chainsaw-man")

    cls.assert_called_once_with(
        "7965--chainsaw-man",
        cache_dir=tmp_path / "mcache",
        cache_ttl=1234.0,
    )
    get_settings.cache_clear()


async def test_get_manga_catalog_references_reads_from_sdk_catalog() -> None:
    fake_catalog = MagicMock()
    fake_catalog.list_genres = AsyncMock(return_value=[Genre(id=1, name="Экшен")])
    fake_catalog.list_countries = AsyncMock(return_value=[Country(id=1, label="Манга")])
    fake_catalog.list_statuses = AsyncMock(return_value=[Label(id=1, label="Онгоинг")])

    @asynccontextmanager
    async def _fake_open():
        yield fake_catalog

    with patch("app.services.manga.open_manga_catalog", _fake_open):
        refs = await manga.get_manga_catalog_references()

    assert [g.name for g in refs.genres] == ["Экшен"]
    assert [t.name for t in refs.types] == ["Манга"]
    assert [s.label for s in refs.statuses] == ["Онгоинг"]


async def test_pick_random_manga_returns_item_or_none() -> None:
    t = _sample_title()
    page_one = CatalogPage(items=[t], page=1, has_next_page=False)
    with patch("app.services.manga.list_manga_catalog", AsyncMock(return_value=page_one)):
        picked = await manga.pick_random_manga()
    assert picked == t

    empty = CatalogPage(items=[], page=1, has_next_page=False)
    with patch("app.services.manga.list_manga_catalog", AsyncMock(return_value=empty)):
        assert await manga.pick_random_manga() is None


async def test_get_manga_chapter_with_context_uses_single_session() -> None:
    t = _sample_title()
    ch = Chapter(
        id=10,
        volume="1",
        number="1",
        name="Пёс и бензопила",
        pages=[Page(id=1, slug=1, image="01.jpg", url="//manga/x/01.jpg", width=800, height=1200)],
    )
    fake_lib = create_autospec(MangaLib, instance=True)
    fake_lib.get_info.return_value = t
    fake_lib.get_table_of_contents.return_value = [ch]
    fake_lib.get_chapter.return_value = ch
    opens = 0

    @asynccontextmanager
    async def _fake_open(slug: str):
        nonlocal opens
        opens += 1
        assert slug == "7965--chainsaw-man"
        yield fake_lib

    with patch("app.services.manga.open_manga_client", _fake_open):
        info, toc, got = await manga.get_manga_chapter_with_context("7965--chainsaw-man", 1, "1")

    assert opens == 1
    assert info == t
    assert toc == [ch]
    assert got == ch


async def test_get_manga_relations_degrades_gracefully_on_sdk_error() -> None:
    @asynccontextmanager
    async def _boom(_slug: str):
        raise TitleNotFoundError("7965--chainsaw-man")
        yield  # pragma: no cover

    with patch("app.services.manga.open_manga_client", _boom):
        assert await manga.get_manga_relations("7965--chainsaw-man") == []


async def test_download_manga_page_coalesces_concurrent_requests() -> None:
    import asyncio

    page = Page(id=1, slug=1, image="01.jpg", url="//manga/x/01.jpg", width=800, height=1200)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    class _FakeLib:
        async def download_page(self, _page: Page, *, server: str | None = None) -> bytes:
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            return b"\xff\xd8\xff\xe0img"

    @asynccontextmanager
    async def _fake_open(_slug: str):
        yield _FakeLib()

    with patch("app.services.manga.open_manga_client", _fake_open):
        first = asyncio.create_task(manga.download_manga_page("7965--chainsaw-man", page))
        await started.wait()
        second = asyncio.create_task(manga.download_manga_page("7965--chainsaw-man", page))
        release.set()
        res1, res2 = await asyncio.gather(first, second)

    assert calls == 1
    assert res1 == b"\xff\xd8\xff\xe0img"
    assert res2 == b"\xff\xd8\xff\xe0img"


async def test_download_manga_page_fresh_bypasses_in_flight() -> None:
    import asyncio

    page = Page(id=2, slug=2, image="02.jpg", url="//manga/x/02.jpg", width=800, height=1200)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    class _FakeLib:
        async def download_page(self, _page: Page, *, server: str | None = None) -> bytes:
            nonlocal calls
            calls += 1
            if calls == 1:
                started.set()
                await release.wait()
                return b"slow"
            return b"fast"

    @asynccontextmanager
    async def _fake_open(_slug: str):
        yield _FakeLib()

    with patch("app.services.manga.open_manga_client", _fake_open):
        slow = asyncio.create_task(manga.download_manga_page("7965--chainsaw-man", page))
        await started.wait()
        fast = await manga.download_manga_page("7965--chainsaw-man", page, fresh=True)
        release.set()
        slow_res = await slow

    assert calls == 2
    assert fast == b"fast"
    assert slow_res == b"slow"


async def test_download_manga_page_times_out_with_read_timeout(monkeypatch) -> None:
    import asyncio

    import httpx

    page = Page(id=3, slug=3, image="03.jpg", url="//manga/x/03.jpg", width=800, height=1200)

    class _HangingLib:
        async def download_page(self, _page: Page, *, server: str | None = None) -> bytes:
            await asyncio.sleep(5)
            return b"never"

    @asynccontextmanager
    async def _fake_open(_slug: str):
        yield _HangingLib()

    monkeypatch.setattr(manga, "PAGE_DOWNLOAD_TIMEOUT_S", 0.05)
    with (
        patch("app.services.manga.open_manga_client", _fake_open),
        pytest.raises(httpx.ReadTimeout),
    ):
        await manga.download_manga_page("7965--chainsaw-man", page)
