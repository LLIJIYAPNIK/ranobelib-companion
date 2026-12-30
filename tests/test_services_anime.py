from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aniliberty import (
    AgeRating,
    Episode,
    Franchise,
    Genre,
    Image,
    ImageSet,
    Page,
    Release,
    ReleaseName,
    ScheduledRelease,
    ScheduleNow,
    ServerError,
    SortingOption,
    ValueDescription,
)

from app.config import get_settings
from app.services import anime
from app.services.anime_client import (
    DEFAULT_ANILIBERTY_SITE_ORIGIN,
    anime_site_origin,
    get_anime_client,
    open_anime_client,
)


def _sample_release(*, alias: str = "sousou-no-frieren", release_id: int = 10297) -> Release:
    return Release(
        id=release_id,
        alias=alias,
        name=ReleaseName(main="Провожающая в последний путь Фрирен", english="Frieren"),
        is_ongoing=False,
        is_in_production=False,
        is_blocked_by_geo=False,
        is_blocked_by_copyrights=False,
        added_in_users_favorites=100,
        added_in_planned_collection=10,
        added_in_watched_collection=20,
        added_in_watching_collection=30,
        added_in_postponed_collection=5,
        added_in_abandoned_collection=1,
    )


def _sample_episode() -> Episode:
    return Episode(
        id="ep-uuid-1",
        release_id=10297,
        ordinal=1,
        sort_order=1,
        duration=1440,
        hls_1080="https://cache.libria.fun/1080.m3u8",
        hls_720="https://cache.libria.fun/720.m3u8",
        hls_480="https://cache.libria.fun/480.m3u8",
    )


def _patch_open_client(fake_client: object):
    @asynccontextmanager
    async def _fake_open():
        yield fake_client

    return patch("app.services.anime.open_anime_client", _fake_open)


# --- anime_client.py ------------------------------------------------------------------


def test_get_anime_client_uses_sdk_default_when_base_url_unset(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("ANILIBERTY_BASE_URL", raising=False)
    monkeypatch.setenv("ANILIBERTY_CACHE_DIR", str(tmp_path / "acache"))
    monkeypatch.setenv("ANILIBERTY_CACHE_TTL_SECONDS", "900")
    get_settings.cache_clear()

    with patch("app.services.anime_client.AniLiberty") as mock_cls:
        get_anime_client()

    mock_cls.assert_called_once_with(cache_dir=tmp_path / "acache", cache_ttl=900.0)
    get_settings.cache_clear()


def test_get_anime_client_passes_configured_base_url(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("ANILIBERTY_BASE_URL", "https://anilibria.top/api/v1")
    monkeypatch.setenv("ANILIBERTY_CACHE_DIR", str(tmp_path / "acache"))
    monkeypatch.setenv("ANILIBERTY_CACHE_TTL_SECONDS", "1800")
    get_settings.cache_clear()

    with patch("app.services.anime_client.AniLiberty") as mock_cls:
        get_anime_client()

    mock_cls.assert_called_once_with(
        base_url="https://anilibria.top/api/v1",
        cache_dir=tmp_path / "acache",
        cache_ttl=1800.0,
    )
    get_settings.cache_clear()


async def test_open_anime_client_yields_client() -> None:
    class _FakeClient:
        async def __aenter__(self) -> _FakeClient:
            return self

        async def __aexit__(self, *exc_info: object) -> bool:
            return False

    fake = _FakeClient()
    with patch("app.services.anime_client.get_anime_client", return_value=fake):
        async with open_anime_client() as client:
            assert client is fake


def test_anime_site_origin_default_and_mirror(monkeypatch) -> None:
    monkeypatch.delenv("ANILIBERTY_BASE_URL", raising=False)
    get_settings.cache_clear()
    assert anime_site_origin() == DEFAULT_ANILIBERTY_SITE_ORIGIN

    monkeypatch.setenv("ANILIBERTY_BASE_URL", "https://anilibria.top/api/v1")
    get_settings.cache_clear()
    assert anime_site_origin() == "https://anilibria.top"

    monkeypatch.setenv("ANILIBERTY_BASE_URL", "not-a-valid-url")
    get_settings.cache_clear()
    assert anime_site_origin() == DEFAULT_ANILIBERTY_SITE_ORIGIN

    get_settings.cache_clear()


# --- anime.py -------------------------------------------------------------------------


async def test_get_catalog_references_fetches_and_caches(monkeypatch) -> None:
    anime.clear_references_cache()
    monkeypatch.setenv("ANILIBERTY_CACHE_TTL_SECONDS", "600")
    get_settings.cache_clear()

    refs_mock = SimpleNamespace(
        genres=AsyncMock(return_value=[Genre(id=1, name="Экшен")]),
        types=AsyncMock(return_value=[ValueDescription(value="TV", description="ТВ")]),
        seasons=AsyncMock(return_value=[ValueDescription(value="winter", description="Зима")]),
        years=AsyncMock(return_value=[2024, 2025]),
        age_ratings=AsyncMock(return_value=[AgeRating(value="R16_PLUS", label="16+")]),
        publish_statuses=AsyncMock(
            return_value=[ValueDescription(value="IS_ONGOING", description="Онгоинг")]
        ),
        production_statuses=AsyncMock(
            return_value=[ValueDescription(value="IS_IN_PRODUCTION", description="В работе")]
        ),
        sorting=AsyncMock(
            return_value=[SortingOption(value="FRESH_AT_DESC", label="Обновлённые")]
        ),
    )
    fake_client = SimpleNamespace(catalog=SimpleNamespace(references=refs_mock))

    with _patch_open_client(fake_client):
        first = await anime.get_catalog_references()
        second = await anime.get_catalog_references()

    assert first == second
    assert first.genres[0].name == "Экшен"
    assert first.years == [2024, 2025]
    refs_mock.genres.assert_awaited_once()

    anime.clear_references_cache()
    get_settings.cache_clear()


async def test_list_catalog_releases_delegates_clean_filters() -> None:
    expected = Page[Release](items=[_sample_release()], page=1, limit=24, total=1, total_pages=1)
    releases_mock = AsyncMock(return_value=expected)
    fake_client = SimpleNamespace(catalog=SimpleNamespace(releases=releases_mock))

    with _patch_open_client(fake_client):
        result = await anime.list_catalog_releases(
            genres=[1, 2],
            types=["TV"],
            search="  frieren  ",
            sorting="RATING_DESC",
            page=1,
            limit=24,
        )

    assert result is expected
    releases_mock.assert_awaited_once_with(
        genres=[1, 2],
        types=["TV"],
        seasons=None,
        year_from=None,
        year_to=None,
        search="frieren",
        sorting="RATING_DESC",
        age_ratings=None,
        publish_statuses=None,
        production_statuses=None,
        page=1,
        limit=24,
    )


async def test_search_anime_releases_skips_blank_query() -> None:
    search_mock = AsyncMock()
    fake_client = SimpleNamespace(app=SimpleNamespace(search_releases=search_mock))

    with _patch_open_client(fake_client):
        assert await anime.search_anime_releases("   ") == []

    search_mock.assert_not_awaited()


async def test_search_latest_random_release_episode_and_schedule() -> None:
    rel = _sample_release()
    ep = _sample_episode()
    sched_now = ScheduleNow(
        today=[
            ScheduledRelease(
                release=rel, next_release_episode_number=2, full_season_is_released=False
            )
        ]
    )
    sched_week = list(sched_now.today)

    fake_client = SimpleNamespace(
        app=SimpleNamespace(search_releases=AsyncMock(return_value=[rel])),
        releases=SimpleNamespace(
            latest=AsyncMock(return_value=[rel]),
            random=AsyncMock(return_value=[rel]),
            get=AsyncMock(return_value=rel),
        ),
        episodes=SimpleNamespace(get=AsyncMock(return_value=ep)),
        schedule=SimpleNamespace(
            now=AsyncMock(return_value=sched_now),
            week=AsyncMock(return_value=sched_week),
        ),
    )

    with _patch_open_client(fake_client):
        assert await anime.search_anime_releases("frieren") == [rel]
        assert await anime.get_latest_releases(limit=5) == [rel]
        assert await anime.pick_random_release() == rel
        assert await anime.get_release("sousou-no-frieren") == rel
        assert await anime.get_episode("ep-uuid-1") == ep
        assert await anime.get_schedule_now() == sched_now
        assert await anime.get_schedule_week() == sched_week


async def test_pick_random_release_returns_none_on_empty_list() -> None:
    fake_client = SimpleNamespace(releases=SimpleNamespace(random=AsyncMock(return_value=[])))
    with _patch_open_client(fake_client):
        assert await anime.pick_random_release() is None


async def test_get_release_franchises_returns_data_and_degrades_on_error() -> None:
    franchise = Franchise(id="fr-1", name="Фрирен")
    fake_ok = SimpleNamespace(
        franchises=SimpleNamespace(for_release=AsyncMock(return_value=[franchise]))
    )
    with _patch_open_client(fake_ok):
        assert await anime.get_release_franchises(10297) == [franchise]

    anime.clear_references_cache()
    fake_err = SimpleNamespace(
        franchises=SimpleNamespace(
            for_release=AsyncMock(
                side_effect=ServerError(
                    "502", status_code=502, method="GET", url="https://aniliberty.top/api/v1/x"
                )
            )
        )
    )
    with _patch_open_client(fake_err):
        assert await anime.get_release_franchises(_sample_release()) == []


def test_poster_url_prefers_optimized_preview_then_fallbacks() -> None:
    assert anime.raw_poster_url(None) is None
    assert anime.poster_url(None) is None

    img_opt = Image(
        src="/storage/orig.jpg",
        preview="/storage/prev.jpg",
        optimized=ImageSet(src="/storage/orig.webp", preview="/storage/prev.webp"),
    )
    assert anime.raw_poster_url(img_opt) == "https://aniliberty.top/storage/prev.webp"
    assert (
        anime.poster_url(img_opt)
        == "/images/view?url=https%3A%2F%2Faniliberty.top%2Fstorage%2Fprev.webp"
    )

    img_plain = Image(src="/storage/orig.jpg", thumbnail="/storage/thumb.jpg")
    assert anime.raw_poster_url(img_plain) == "https://aniliberty.top/storage/orig.jpg"
    assert (
        anime.poster_url(img_plain)
        == "/images/view?url=https%3A%2F%2Faniliberty.top%2Fstorage%2Forig.jpg"
    )


def test_episode_hls_sources_orders_highest_first_and_skips_missing() -> None:
    ep = Episode(
        id="ep-2",
        release_id=1,
        ordinal=2,
        sort_order=2,
        duration=1200,
        hls_1080=None,
        hls_720="https://cache.libria.fun/720.m3u8",
        hls_480="https://cache.libria.fun/480.m3u8",
    )
    assert anime.episode_hls_sources(ep) == [
        ("720p", "https://cache.libria.fun/720.m3u8"),
        ("480p", "https://cache.libria.fun/480.m3u8"),
    ]
