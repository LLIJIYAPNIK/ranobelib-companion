"""Catalog layout parity (Ranobe == Manga == Anime), infinite scroll, and mobile fit tests."""

from __future__ import annotations

import json
import shutil
import subprocess
from functools import cache
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aniliberty import (
    AgeRating,
    Image,
    ImageSet,
    Release,
    ReleaseName,
    SortingOption,
    ValueDescription,
)
from aniliberty import Genre as AnimeGenre
from aniliberty import Page as AnimePage
from fastapi.testclient import TestClient
from mangalib import CatalogPage as MangaCatalogPage
from mangalib import Country as MangaCountry
from mangalib import Genre as MangaGenre
from mangalib import Label as MangaLabel
from mangalib import Title as MangaTitle
from mangalib.models import Cover as MangaCover

from app.main import app
from app.services.anime import CatalogReferences as AnimeRefs
from app.services.manga import MangaCatalogReferences as MangaRefs

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "app/static/css/app.css").read_text(encoding="utf-8")
HARNESS = ROOT / "tests/js/catalog_media_scroll_harness.mjs"
client = TestClient(app, raise_server_exceptions=False)


def _manga_refs() -> MangaRefs:
    return MangaRefs(
        genres=[MangaGenre(id=1, name="Экшен")],
        types=[MangaCountry(id=1, name="Манга")],
        statuses=[MangaLabel(id=1, label="Онгоинг")],
    )


def _manga_title() -> MangaTitle:
    return MangaTitle(
        id=7965,
        slug="chainsaw-man",
        slug_url="7965--chainsaw-man",
        name="Chainsaw Man",
        rus_name="Человек-бензопила",
        cover=MangaCover(default="https://cover.imglib.info/c.jpg"),
        type=MangaCountry(id=1, name="Манга"),
        status=MangaLabel(id=1, label="Онгоинг"),
        ageRestriction=MangaLabel(id=3, label="16+"),
        release_date="2018",
        chapter_count=180,
    )


def _anime_refs() -> AnimeRefs:
    return AnimeRefs(
        genres=[AnimeGenre(id=5, name="Фэнтези")],
        types=[ValueDescription(value="TV", description="ТВ")],
        seasons=[ValueDescription(value="autumn", description="Осень")],
        years=[2024, 2025],
        age_ratings=[AgeRating(value="R16_PLUS", label="16+")],
        publish_statuses=[ValueDescription(value="IS_ONGOING", description="Онгоинг")],
        production_statuses=[ValueDescription(value="IS_IN_PRODUCTION", description="В озвучке")],
        sorting=[SortingOption(value="FRESH_AT_DESC", label="Обновлённые")],
    )


def _anime_release() -> Release:
    return Release(
        id=10297,
        alias="sousou-no-frieren",
        name=ReleaseName(main="Фрирен", english="Frieren"),
        type=ValueDescription(value="TV", description="ТВ"),
        year=2024,
        season=ValueDescription(value="autumn", description="Осень"),
        poster=Image(preview="/p.jpg", optimized=ImageSet(preview="/p.webp")),
        age_rating=AgeRating(value="R16_PLUS", label="16+"),
        publish_day=ValueDescription(value=5, description="Пятница"),
        is_ongoing=True,
        is_in_production=True,
        is_blocked_by_geo=False,
        is_blocked_by_copyrights=False,
        episodes_total=28,
        added_in_users_favorites=10,
        added_in_planned_collection=1,
        added_in_watched_collection=2,
        added_in_watching_collection=3,
        added_in_postponed_collection=0,
        added_in_abandoned_collection=0,
        genres=[AnimeGenre(id=5, name="Фэнтези")],
    )


# --- 1. Template parity with Ranobe catalog -------------------------------------------


def test_manga_catalog_matches_ranobe_layout_and_infinite_scroll() -> None:
    page = MangaCatalogPage(items=[_manga_title()], page=1, has_next_page=True)
    with (
        patch("app.api.manga.get_manga_catalog_references", AsyncMock(return_value=_manga_refs())),
        patch("app.api.manga.list_manga_catalog", AsyncMock(return_value=page)),
    ):
        html = client.get("/catalog?kind=manga").text

    # Infinite scroll & end-of-feed parity
    assert 'data-role="catalog-scroll-header"' in html
    assert 'data-role="catalog-sentinel"' in html
    assert 'data-role="catalog-loading"' in html
    assert 'data-role="catalog-load-error"' in html
    assert 'data-role="catalog-end"' in html
    assert 'data-role="catalog-back-to-top"' in html
    assert 'data-role="manga-load-more"' not in html
    # Unified Lamp, collapsible filters, and mobile bottom sheet
    assert 'data-role="manga-lamp-art"' in html
    assert 'data-role="manga-lamp-in"' in html
    assert 'data-role="catalog-filters-section"' in html
    assert 'data-role="manga-filters-sheet"' in html
    assert 'action="/catalog"' in html
    assert "js/catalog-header-scroll.js" in html
    assert "js/catalog-back-to-top.js" in html
    assert "js/catalog-filters-accordion.js" in html
    assert "js/custom-dropdown.js" in html
    assert "js/library-tabs-swipe.js" in html


def test_anime_catalog_matches_ranobe_layout_and_infinite_scroll() -> None:
    page = AnimePage[Release](items=[_anime_release()], page=1, limit=24, total=48, total_pages=2)
    with (
        patch("app.api.anime.get_catalog_references", AsyncMock(return_value=_anime_refs())),
        patch("app.api.anime.list_catalog_releases", AsyncMock(return_value=page)),
    ):
        html = client.get("/catalog?kind=anime").text

    # Infinite scroll & end-of-feed parity
    assert 'data-role="catalog-scroll-header"' in html
    assert 'data-role="catalog-sentinel"' in html
    assert 'data-role="catalog-loading"' in html
    assert 'data-role="catalog-load-error"' in html
    assert 'data-role="catalog-end"' in html
    assert 'data-role="catalog-back-to-top"' in html
    assert 'data-role="anime-load-more"' not in html
    # Unified Lamp (ambient art + fade container), collapsible .catalog-filters & .catalog-sheet
    assert 'data-role="anime-lamp-art"' in html
    assert 'data-role="anime-lamp-in"' in html
    assert 'class="catalog-filters"' in html
    assert 'class="an-filters"' not in html
    assert 'data-role="catalog-filters-section"' in html
    assert 'data-role="anime-filters-sheet"' in html
    assert "js/catalog-header-scroll.js" in html
    assert "js/catalog-back-to-top.js" in html
    assert "js/catalog-filters-accordion.js" in html
    assert "js/custom-dropdown.js" in html
    assert "js/library-tabs-swipe.js" in html
    assert "js/library-switch.js" in html


# --- 2. Node.js infinite scroll behavioral tests for Manga & Anime --------------------


@cache
def _run_scroll_scenarios(kind: str) -> dict[str, dict[str, Any]]:
    script = ROOT / "app/static/js" / f"{kind}-catalog.js"
    completed = subprocess.run(
        ["node", str(HARNESS), str(script), kind],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=60,
    )
    return json.loads(completed.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
@pytest.mark.parametrize("kind", ["manga", "anime"])
def test_media_catalog_infinite_scroll_advances_pages_and_reveals_end(kind: str) -> None:
    res = _run_scroll_scenarios(kind)["success"]
    assert res["rootMargin"] == "800px 0px"
    assert len(res["fetched"]) == 2
    assert f"/{kind}/cards?" in res["fetched"][0] and "page=2" in res["fetched"][0]
    assert f"/{kind}/cards?" in res["fetched"][1] and "page=3" in res["fetched"][1]
    assert res["loadingSeen"] == ["Загружаем ещё…", "Загружаем ещё…"]
    assert res["appended"] == 2
    assert res["observing"] is False
    assert res["endShown"] is True
    assert res["log"][-1]["status"] == ""
    assert res["log"][-1]["busy"] is None


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
@pytest.mark.parametrize("kind", ["manga", "anime"])
def test_media_catalog_infinite_scroll_retries_cleanly_after_error(kind: str) -> None:
    res = _run_scroll_scenarios(kind)["networkFailureThenRetry"]
    after_fail, after_scroll, after_retry = res["log"]
    assert after_fail["error"] and after_fail["retry"]
    assert after_scroll["error"]
    assert len(res["fetched"]) == 2
    assert res["fetched"][0] == res["fetched"][1]
    assert after_retry["error"] is False
    assert res["appended"] == 1
    assert res["observing"] is True
    assert res["endShown"] is False

    srv = _run_scroll_scenarios(kind)["serverError"]
    assert srv["log"][0]["error"] is True
    assert srv["endShown"] is False


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
@pytest.mark.parametrize("kind", ["manga", "anime"])
def test_media_catalog_infinite_scroll_preserves_query_filters(kind: str) -> None:
    (url,) = _run_scroll_scenarios(kind)["queryPreserved"]["fetched"]
    assert "section=ongoing" in url
    assert "genres=5" in url
    assert "page=2" in url


# --- 3. Mobile button-fit CSS guardrails (320px–480px) --------------------------------


def test_mobile_button_fit_guardrails_present_in_css() -> None:
    guard_block = CSS.split("Mobile Button & Control Fit Guardrails", 1)[1]
    # Quick-view bottom sheet stacks CTA + library button on <= 480px so labels never clip.
    assert ".cg-sheet .cg-lamp__actions {" in guard_block
    assert "grid-template-columns: minmax(0, 1fr);" in guard_block
    assert ".cg-sheet .cg-lamp__actions .hm-go .hm-go__label {" in guard_block
    assert "white-space: normal;" in guard_block
    # Cookie notice stacks buttons cleanly on <= 400px.
    assert ".cookie-notice__actions {" in guard_block
    assert ".cookie-notice__btn {" in guard_block
    # Format bar, mobile toolbar, filter options, and infinite scroll plates fit narrow phones.
    assert ".cg-kinds__tab {" in guard_block
    assert ".catalog-sheet__option {" in guard_block
    assert ".catalog-feed-error {" in guard_block
    assert ".catalog-feed-end__actions {" in guard_block
    assert ".an-stage__nav-btn {" in guard_block
