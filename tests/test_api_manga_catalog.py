"""Route and UI contract tests for the Manga catalog (wave 43, PR 382)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from mangalib import CatalogPage, Country, Genre, Label, Title
from mangalib.models import Cover

from app.main import app
from app.services.manga import MangaCatalogReferences

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app, raise_server_exceptions=False)


def _refs() -> MangaCatalogReferences:
    return MangaCatalogReferences(
        genres=[Genre(id=1, name="Экшен"), Genre(id=2, name="Фэнтези")],
        types=[Country(id=1, name="Манга"), Country(id=2, name="Манхва")],
        statuses=[Label(id=1, label="Онгоинг"), Label(id=2, label="Завершён")],
    )


def _title(slug_url: str = "7965--chainsaw-man", name: str = "Человек-бензопила") -> Title:
    return Title(
        id=7965,
        slug="chainsaw-man",
        slug_url=slug_url,
        name="Chainsaw Man",
        rus_name=name,
        cover=Cover(default="https://cover.imglib.info/uploads/cover/chainsaw/cover/default.jpg"),
        type=Country(id=1, name="Манга"),
        status=Label(id=1, label="Онгоинг"),
        ageRestriction=Label(id=3, label="16+"),
        release_date="2018",
        chapter_count=180,
    )


def test_manga_catalog_renders_sidebar_cards_and_filters() -> None:
    page = CatalogPage(items=[_title()], page=1, has_next_page=True)
    with (
        patch("app.api.manga.get_manga_catalog_references", AsyncMock(return_value=_refs())),
        patch("app.api.manga.list_manga_catalog", AsyncMock(return_value=page)),
    ):
        response = client.get("/manga")

    assert response.status_code == 200
    html = response.text
    assert 'href="/catalog?kind=manga"' in html
    assert "Человек-бензопила" in html
    assert 'href="/manga/7965--chainsaw-man"' in html
    assert "180 гл." in html
    assert "Манхва" in html
    assert 'data-role="catalog-sentinel"' in html
    assert 'data-role="catalog-back-to-top"' in html
    assert "static/js/manga-catalog.js" in html


def test_manga_catalog_applies_filters_and_builds_criteria_chips() -> None:
    page = CatalogPage(items=[_title()], page=1, has_next_page=False)
    mock_list = AsyncMock(return_value=page)
    with (
        patch("app.api.manga.get_manga_catalog_references", AsyncMock(return_value=_refs())),
        patch("app.api.manga.list_manga_catalog", mock_list),
    ):
        response = client.get(
            "/manga?query=пила&genres=1&countries=2&statuses=1&min_chapters=100&sort=rate_avg"
        )

    assert response.status_code == 200
    mock_list.assert_awaited_once_with(
        page=1,
        query="пила",
        sort="rate_avg",
        genres=[1],
        countries=[2],
        statuses=[1],
        min_chapters=100,
    )
    html = response.text
    assert "Поиск: «пила»" in html
    assert "Экшен" in html
    assert "Манхва" in html
    assert "От 100 гл." in html
    assert 'data-role="manga-criteria-reset"' in html


def test_manga_catalog_cards_sets_x_next_page_header() -> None:
    page = CatalogPage(items=[_title("10--solo", "Поднятие уровня")], page=2, has_next_page=True)
    with (
        patch("app.api.manga.get_manga_catalog_references", AsyncMock(return_value=_refs())),
        patch("app.api.manga.list_manga_catalog", AsyncMock(return_value=page)),
    ):
        response = client.get("/manga/cards?page=2")

    assert response.status_code == 200
    assert response.headers["x-next-page"] == "3"
    assert "Поднятие уровня" in response.text


def test_manga_random_redirects_to_title_or_empty_notice() -> None:
    with (
        patch("app.api.manga.get_manga_catalog_references", AsyncMock(return_value=_refs())),
        patch("app.api.manga.pick_random_manga", AsyncMock(return_value=_title())),
    ):
        ok = client.get("/manga/random", follow_redirects=False)
    assert ok.status_code == 303
    assert ok.headers["location"] == "/manga/7965--chainsaw-man"

    with (
        patch("app.api.manga.get_manga_catalog_references", AsyncMock(return_value=_refs())),
        patch("app.api.manga.pick_random_manga", AsyncMock(return_value=None)),
    ):
        empty = client.get("/manga/random", follow_redirects=False)
    assert empty.status_code == 303
    assert empty.headers["location"] == "/manga?random_empty=1"


def test_manga_catalog_js_uses_mobile_bottom_sheet() -> None:
    js = (ROOT / "app/static/js/manga-catalog.js").read_text(encoding="utf-8")
    assert "window.bottomSheet.open(" in js
    assert "/manga/cards?" in js
    assert "IntersectionObserver" in js
    assert "/lamp" in js
    assert "wn-catalog--sheet" in js


def test_manga_title_lamp_renders_metadata_and_guided_badge() -> None:
    with (
        patch("app.api.manga.get_manga_info", AsyncMock(return_value=_title())),
        patch("app.api.manga._has_title_panels", AsyncMock(return_value=True)),
    ):
        resp = client.get("/manga/7965--chainsaw-man/lamp")

    assert resp.status_code == 200
    assert "Человек-бензопила" in resp.text
    assert 'href="/manga/7965--chainsaw-man"' in resp.text
    assert "Плавное чтение" in resp.text
