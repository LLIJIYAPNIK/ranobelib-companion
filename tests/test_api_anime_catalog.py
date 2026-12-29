from __future__ import annotations

from unittest.mock import AsyncMock, patch

from aniliberty import (
    AgeRating,
    Episode,
    Genre,
    Image,
    ImageSet,
    Page,
    RateLimitError,
    Release,
    ReleaseName,
    ScheduledRelease,
    ScheduleNow,
    SortingOption,
    ValueDescription,
)
from fastapi.testclient import TestClient

from app.main import app
from app.services.anime import CatalogReferences

client = TestClient(app, raise_server_exceptions=False)


def _refs() -> CatalogReferences:
    return CatalogReferences(
        genres=[Genre(id=1, name="Экшен"), Genre(id=5, name="Фэнтези")],
        types=[
            ValueDescription(value="TV", description="ТВ"),
            ValueDescription(value="MOVIE", description="Фильм"),
        ],
        seasons=[
            ValueDescription(value="winter", description="Зима"),
            ValueDescription(value="autumn", description="Осень"),
        ],
        years=[2023, 2024, 2025],
        age_ratings=[AgeRating(value="R16_PLUS", label="16+")],
        publish_statuses=[
            ValueDescription(value="IS_ONGOING", description="Онгоинг"),
            ValueDescription(value="IS_NOT_ONGOING", description="Завершён"),
        ],
        production_statuses=[
            ValueDescription(value="IS_IN_PRODUCTION", description="В работе"),
        ],
        sorting=[
            SortingOption(value="FRESH_AT_DESC", label="Обновлённые"),
            SortingOption(value="RATING_DESC", label="По рейтингу"),
        ],
    )


def _release(
    *,
    alias: str = "sousou-no-frieren",
    name: str = "Провожающая в последний путь Фрирен",
    release_id: int = 10297,
    is_ongoing: bool = True,
    publish_day: int = 5,
) -> Release:
    return Release(
        id=release_id,
        alias=alias,
        name=ReleaseName(main=name, english="Frieren"),
        type=ValueDescription(value="TV", description="ТВ"),
        year=2024,
        season=ValueDescription(value="autumn", description="Осень"),
        poster=Image(
            preview="/storage/posters/frieren.jpg",
            optimized=ImageSet(preview="/storage/posters/frieren.webp"),
        ),
        age_rating=AgeRating(value="R16_PLUS", label="16+"),
        publish_day=ValueDescription(value=publish_day, description="Пятница"),
        is_ongoing=is_ongoing,
        is_in_production=is_ongoing,
        is_blocked_by_geo=False,
        is_blocked_by_copyrights=False,
        episodes_total=28,
        added_in_users_favorites=100,
        added_in_planned_collection=10,
        added_in_watched_collection=20,
        added_in_watching_collection=30,
        added_in_postponed_collection=5,
        added_in_abandoned_collection=1,
        genres=[Genre(id=5, name="Фэнтези")],
    )


def test_anime_catalog_renders_cards_sidebar_active_and_filters() -> None:
    page = Page[Release](items=[_release()], page=1, limit=24, total=48, total_pages=2)
    with (
        patch("app.api.anime.get_catalog_references", AsyncMock(return_value=_refs())),
        patch("app.api.anime.list_catalog_releases", AsyncMock(return_value=page)) as mock_list,
    ):
        response = client.get("/anime")

    assert response.status_code == 200
    html = response.text
    assert 'href="/library" aria-current="page"' in html
    assert "Провожающая в последний путь Фрирен" in html
    assert (
        "/images/view?url=https%3A%2F%2Faniliberty.top%2Fstorage%2Fposters%2Ffrieren.webp" in html
    )
    assert 'href="/anime/sousou-no-frieren"' in html
    assert "48 релизов" in html
    assert 'data-next-page="2"' in html
    assert "static/js/anime-catalog.js" in html
    mock_list.assert_awaited_once_with(
        genres=[],
        types=[],
        seasons=[],
        year_from=None,
        year_to=None,
        search=None,
        sorting="FRESH_AT_DESC",
        age_ratings=[],
        publish_statuses=[],
        production_statuses=[],
        page=1,
        limit=24,
    )


def test_anime_catalog_normalizes_filters_swaps_years_and_renders_chips() -> None:
    page = Page[Release](items=[_release()], page=1, limit=24, total=1, total_pages=1)
    with (
        patch("app.api.anime.get_catalog_references", AsyncMock(return_value=_refs())),
        patch("app.api.anime.list_catalog_releases", AsyncMock(return_value=page)) as mock_list,
    ):
        response = client.get(
            "/anime?query=frieren&genres=5&genres=999&types=TV&types=BOGUS"
            "&year_from=2025&year_to=2023&sorting=RATING_DESC"
        )

    assert response.status_code == 200
    html = response.text
    assert 'data-role="anime-criteria"' in html
    assert "Поиск: «frieren»" in html
    assert "Фэнтези" in html
    assert "2023–2025 гг." in html
    assert "По рейтингу" in html
    mock_list.assert_awaited_once_with(
        genres=[5],
        types=["TV"],
        seasons=[],
        year_from=2023,
        year_to=2025,
        search="frieren",
        sorting="RATING_DESC",
        age_ratings=[],
        publish_statuses=[],
        production_statuses=[],
        page=1,
        limit=24,
    )


def test_anime_catalog_accepts_blank_year_inputs_from_html_form() -> None:
    page = Page[Release](items=[], page=1, limit=24, total=0, total_pages=0)
    with (
        patch("app.api.anime.get_catalog_references", AsyncMock(return_value=_refs())),
        patch("app.api.anime.list_catalog_releases", AsyncMock(return_value=page)),
    ):
        response = client.get("/anime?query=&year_from=&year_to=")

    assert response.status_code == 200
    assert 'data-role="anime-empty"' in response.text


def test_anime_cards_fragment_sets_next_page_header() -> None:
    page_more = Page[Release](items=[_release()], page=1, limit=24, total=48, total_pages=2)
    page_last = Page[Release](items=[_release()], page=2, limit=24, total=48, total_pages=2)

    with (
        patch("app.api.anime.get_catalog_references", AsyncMock(return_value=_refs())),
        patch("app.api.anime.list_catalog_releases", AsyncMock(return_value=page_more)),
    ):
        resp_more = client.get("/anime/cards?page=1")
    assert resp_more.status_code == 200
    assert resp_more.headers.get("X-Next-Page") == "2"
    assert 'data-role="anime-card"' in resp_more.text

    with (
        patch("app.api.anime.get_catalog_references", AsyncMock(return_value=_refs())),
        patch("app.api.anime.list_catalog_releases", AsyncMock(return_value=page_last)),
    ):
        resp_last = client.get("/anime/cards?page=2")
    assert resp_last.status_code == 200
    assert "X-Next-Page" not in resp_last.headers


def test_anime_random_redirects_to_release_or_fallback() -> None:
    with patch("app.api.anime.pick_random_release", AsyncMock(return_value=_release())):
        resp = client.get("/anime/random", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/anime/sousou-no-frieren"

    with patch("app.api.anime.pick_random_release", AsyncMock(return_value=None)):
        resp_empty = client.get("/anime/random", follow_redirects=False)
    assert resp_empty.status_code == 303
    assert resp_empty.headers["location"] == "/anime?random_empty=1"


def test_anime_schedule_renders_now_tabs_and_weekday_groups() -> None:
    rel_out = _release(alias="ep-out", name="Вышедшая серия", release_id=1, publish_day=1)
    rel_next = _release(alias="ep-next", name="Ожидаемая серия", release_id=2, publish_day=5)
    ep = Episode(id="e1", release_id=1, ordinal=12, sort_order=12, duration=1440)
    item_out = ScheduledRelease(
        release=rel_out,
        published_release_episode=ep,
        next_release_episode_number=13,
        full_season_is_released=False,
    )
    item_next = ScheduledRelease(
        release=rel_next,
        published_release_episode=None,
        next_release_episode_number=7,
        full_season_is_released=False,
    )
    now = ScheduleNow(today=[item_out], tomorrow=[item_next], yesterday=[])

    with (
        patch("app.api.anime.get_schedule_now", AsyncMock(return_value=now)),
        patch("app.api.anime.get_schedule_week", AsyncMock(return_value=[item_out, item_next])),
    ):
        response = client.get("/anime/schedule")

    assert response.status_code == 200
    html = response.text
    assert 'href="/library" aria-current="page"' in html
    assert "Вышедшая серия" in html
    assert "Серия 12 вышла" in html
    assert "Ожидаемая серия" in html
    assert "Ожидается серия 7" in html
    assert "Понедельник" in html
    assert "Пятница" in html
    assert html.count('data-role="anime-day-group"') == 7


def test_anime_catalog_surfaces_sdk_rate_limit_through_central_handler() -> None:
    exc = RateLimitError(
        "Too Many Requests",
        status_code=429,
        method="GET",
        url="https://aniliberty.top/api/v1/anime/catalog/releases",
    )
    with patch("app.api.anime.get_catalog_references", AsyncMock(side_effect=exc)):
        response = client.get("/anime", headers={"Accept": "text/html"})

    assert response.status_code == 429
    assert "AniLiberty сейчас ограничивает запросы" in response.text
