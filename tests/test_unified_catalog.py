from __future__ import annotations

from unittest.mock import AsyncMock, patch

from aniliberty import (
    AgeRating,
    Image,
    ImageSet,
    Release,
    ReleaseName,
    ValueDescription,
)
from aniliberty import (
    Genre as AnimeGenre,
)
from aniliberty import (
    Page as AnimePage,
)
from fastapi.testclient import TestClient
from mangalib import CatalogPage as MangaCatalogPage
from mangalib import Country as MangaCountry
from mangalib import Genre as MangaGenre
from mangalib import Label as MangaLabel
from mangalib import Title as MangaTitle
from mangalib.models import Cover as MangaCover
from ranobelib import CatalogPage
from ranobelib.models import Cover, Genre, Label, Title

from app.main import app
from app.services.anime import CatalogReferences as AnimeRefs
from app.services.manga import MangaCatalogReferences
from app.services.unified_catalog import (
    anime_release_to_unified,
    fetch_anime_unified_items,
    fetch_manga_unified_items,
    manga_title_to_unified,
)

client = TestClient(app, raise_server_exceptions=False)


class _FakeRanobeCatalog:
    def __init__(self, items: list[Title], genres: list[Genre] | None = None) -> None:
        self._items = items
        self._genres = genres or []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def list_titles(self, **_kwargs):
        return CatalogPage(items=self._items, page=1, has_next_page=False)

    async def list_genres(self):
        return self._genres

    async def list_countries(self):
        return []

    async def list_statuses(self):
        return []


def _ranobe(idx: int, name: str) -> Title:
    return Title(
        id=idx,
        name=name,
        rus_name=name,
        slug=f"ranobe-{idx}",
        slug_url=f"{idx}--ranobe-{idx}",
        cover=Cover(),
        age_restriction=Label(id=0, label="16+"),
        status=Label(id=1, label="Онгоинг"),
    )


def _manga(idx: int, name: str) -> MangaTitle:
    return MangaTitle(
        id=idx,
        name=name,
        rus_name=name,
        slug=f"manga-{idx}",
        slug_url=f"{idx}--manga-{idx}",
        cover=MangaCover(default="https://cdn.example/m.jpg"),
        country=MangaCountry(id=1, name="Манга"),
        status=MangaLabel(id=1, label="Онгоинг"),
        age_restriction=MangaLabel(id=0, label="16+"),
        chapter_count=42,
    )


def _anime(idx: int, name: str, alias: str) -> Release:
    return Release(
        id=idx,
        alias=alias,
        name=ReleaseName(main=name, english=name),
        type=ValueDescription(value="TV", description="ТВ"),
        year=2025,
        poster=Image(preview="/p.jpg", optimized=ImageSet(preview="/p.webp")),
        age_rating=AgeRating(value="R16_PLUS", label="16+"),
        is_ongoing=True,
        is_in_production=True,
        is_blocked_by_geo=False,
        is_blocked_by_copyrights=False,
        episodes_total=12,
        added_in_users_favorites=10,
        added_in_planned_collection=1,
        added_in_watched_collection=1,
        added_in_watching_collection=1,
        added_in_postponed_collection=0,
        added_in_abandoned_collection=0,
    )


def test_unified_catalog_interleaves_ranobe_manga_and_anime_cards() -> None:
    ranobe_items = [_ranobe(1, "Ранобэ Альфа")]
    manga_card = manga_title_to_unified(_manga(2, "Манга Бета"), in_library=None)
    anime_card = anime_release_to_unified(_anime(3, "Аниме Гамма", "anime-gamma"), in_library=None)

    with (
        patch("app.services.catalog.Catalog", return_value=_FakeRanobeCatalog(ranobe_items)),
        patch(
            "app.api.library.fetch_manga_unified_items",
            AsyncMock(return_value=([manga_card], True)),
        ),
        patch(
            "app.api.library.fetch_anime_unified_items",
            AsyncMock(return_value=([anime_card], False)),
        ),
    ):
        res = client.get("/catalog")

    assert res.status_code == 200
    html = res.text
    assert 'data-role="catalog-kind-bar"' in html
    assert "Ранобэ Альфа" in html
    assert "Манга Бета" in html
    assert "Аниме Гамма" in html
    assert 'data-lamp-url="/manga/2--manga-2/lamp"' in html
    assert 'data-lamp-url="/anime/anime-gamma/lamp"' in html
    assert "lb-kind--manga" in html
    assert "lb-kind--anime" in html


def test_unified_suggest_combines_ranobe_manga_and_anime() -> None:
    ranobe_items = [_ranobe(1, "Клинок Ранобэ")]
    manga_sug = [
        {
            "slug_url": "3595--kimetsu",
            "kind": "manga",
            "kind_label": "Манга",
            "url": "/manga/3595--kimetsu",
            "name": "Клинок Манга",
            "alt_names": [],
            "cover": None,
            "meta": "Завершён · Манга",
        }
    ]
    anime_sug = [
        {
            "slug_url": "kimetsu-no-yaiba",
            "kind": "anime",
            "kind_label": "Аниме",
            "url": "/anime/kimetsu-no-yaiba",
            "name": "Клинок Аниме",
            "alt_names": [],
            "cover": None,
            "meta": "ТВ · 2019",
        }
    ]
    with (
        patch("app.api.library.suggest_titles", AsyncMock(return_value=ranobe_items)),
        patch("app.api.library.suggest_manga_items", AsyncMock(return_value=manga_sug)),
        patch("app.api.library.suggest_anime_items", AsyncMock(return_value=anime_sug)),
    ):
        res = client.get("/catalog/suggest", params={"query": "Клинок", "limit": 6})

    assert res.status_code == 200
    payload = res.json()
    assert [it["kind"] for it in payload["items"]] == ["ranobe", "manga", "anime"]
    assert [it["kind_label"] for it in payload["items"]] == ["Ранобэ", "Манга", "Аниме"]


async def test_cross_source_genre_mapping_matches_russian_synonyms() -> None:
    manga_refs = MangaCatalogReferences(
        genres=[MangaGenre(id=10, name="Экшен"), MangaGenre(id=20, name="Фэнтези")],
        types=[],
        statuses=[],
    )
    anime_refs = AnimeRefs(
        genres=[AnimeGenre(id=101, name="Экшен"), AnimeGenre(id=202, name="Фэнтези")],
        types=[],
        seasons=[],
        years=[],
        age_ratings=[],
        publish_statuses=[],
        production_statuses=[],
        sorting=[],
    )
    m_page = MangaCatalogPage(items=[_manga(1, "Тест")], page=1, has_next_page=False)
    a_page = AnimePage[Release](
        items=[_anime(1, "Тест", "test")], page=1, limit=12, total=1, total_pages=1
    )
    with (
        patch(
            "app.services.unified_catalog.get_manga_catalog_references",
            AsyncMock(return_value=manga_refs),
        ),
        patch(
            "app.services.unified_catalog.list_manga_catalog",
            AsyncMock(return_value=m_page),
        ) as mock_manga,
        patch(
            "app.services.unified_catalog.get_anime_refs",
            AsyncMock(return_value=anime_refs),
        ),
        patch(
            "app.services.unified_catalog.list_catalog_releases",
            AsyncMock(return_value=a_page),
        ) as mock_anime,
    ):
        m_cards, _ = await fetch_manga_unified_items(
            page=1, query=None, sort="last_chapter_at", genre_names=["Боевик"], in_library=None
        )
        a_cards, _ = await fetch_anime_unified_items(
            page=1, query=None, sort="last_chapter_at", genre_names=["Боевик"], in_library=None
        )

    assert len(m_cards) == 1
    assert len(a_cards) == 1
    assert mock_manga.await_args.kwargs["genres"] == [10]
    assert mock_anime.await_args.kwargs["genres"] == [101]


def test_legacy_manga_and_anime_catalog_routes_redirect_to_unified_catalog() -> None:
    r_manga = client.get("/manga?query=kimetsu&genres=5", follow_redirects=False)
    assert r_manga.status_code == 302
    assert r_manga.headers["location"] == "/catalog?kind=manga&query=kimetsu&genres=5"

    r_anime = client.get("/anime?query=frieren&sorting=RATING_DESC", follow_redirects=False)
    assert r_anime.status_code == 302
    assert r_anime.headers["location"] == "/catalog?kind=anime&query=frieren&sorting=RATING_DESC"


def test_sidebar_hides_separate_manga_and_anime_links() -> None:
    res = client.get("/")
    assert res.status_code == 200
    nav = res.text[
        res.text.index('class="sidebar__nav"') : res.text.index('class="sidebar__account"')
    ]
    assert 'href="/library"' in nav
    assert 'href="/manga"' not in nav
    assert 'href="/anime"' not in nav
