from __future__ import annotations

from unittest.mock import AsyncMock, patch

from aniliberty import (
    AgeRating,
    Episode,
    ExternalRating,
    Franchise,
    FranchiseRelease,
    Genre,
    Image,
    ImageSet,
    NotFoundError,
    Release,
    ReleaseMember,
    ReleaseName,
    ReleaseRating,
    SkipRange,
    ValueDescription,
)
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app, raise_server_exceptions=False)


def _sample_release(*, with_episodes: bool = True, blocked_geo: bool = False) -> Release:
    episodes = (
        [
            Episode(
                id="ep-2",
                release_id=10297,
                ordinal=2,
                sort_order=2,
                name="Конец пути",
                duration=1450,
                opening=SkipRange(start=90, stop=180),
                ending=SkipRange(start=1320, stop=1410),
                hls_1080="https://cache.libria.fun/ep2-1080.m3u8",
                hls_720="https://cache.libria.fun/ep2-720.m3u8",
            ),
            Episode(
                id="ep-1",
                release_id=10297,
                ordinal=1.0,
                sort_order=1,
                name="Начало пути",
                duration=1440,
                opening=SkipRange(start=45, stop=135),
                hls_1080="https://cache.libria.fun/ep1-1080.m3u8",
                hls_720="https://cache.libria.fun/ep1-720.m3u8",
                hls_480="https://cache.libria.fun/ep1-480.m3u8",
            ),
            Episode(
                id="ep-special",
                release_id=10297,
                ordinal=2.5,
                sort_order=3,
                name="Спешл",
                duration=3725,
                hls_720="https://cache.libria.fun/ep2_5-720.m3u8",
            ),
        ]
        if with_episodes
        else []
    )
    return Release(
        id=10297,
        alias="sousou-no-frieren",
        name=ReleaseName(main="Провожающая в последний путь Фрирен", english="Frieren"),
        type=ValueDescription(value="TV", description="ТВ"),
        year=2023,
        season=ValueDescription(value="autumn", description="Осень"),
        poster=Image(
            preview="/storage/posters/frieren.jpg",
            optimized=ImageSet(preview="/storage/posters/frieren.webp"),
        ),
        description="История эльфийки Фрирен после победы над королём демонов.",
        notification="Новые серии выходят по пятницам.",
        age_rating=AgeRating(value="R16_PLUS", label="16+"),
        publish_day=ValueDescription(value=5, description="Пятница"),
        is_ongoing=False,
        is_in_production=False,
        is_blocked_by_geo=blocked_geo,
        is_blocked_by_copyrights=False,
        episodes_total=28,
        average_duration_of_episode=24,
        added_in_users_favorites=500,
        added_in_planned_collection=10,
        added_in_watched_collection=200,
        added_in_watching_collection=50,
        added_in_postponed_collection=5,
        added_in_abandoned_collection=1,
        shikimori=ExternalRating(id=52991, rating=9.14, votes=10000),
        rating=ReleaseRating(average=9.4, votes=1200),
        genres=[Genre(id=5, name="Фэнтези"), Genre(id=8, name="Приключения")],
        members=[
            ReleaseMember(
                id="m1",
                nickname="Lupin",
                role=ValueDescription(value="voicing", description="Озвучка"),
            ),
            ReleaseMember(
                id="m2",
                nickname="Silv",
                role=ValueDescription(value="voicing", description="Озвучка"),
            ),
        ],
        episodes=episodes,
    )


def _sample_franchise(current: Release) -> list[Franchise]:
    season2 = Release(
        id=20001,
        alias="sousou-no-frieren-2",
        name=ReleaseName(main="Фрирен 2 сезон"),
        type=ValueDescription(value="TV", description="ТВ"),
        year=2026,
        is_ongoing=True,
        is_in_production=True,
        is_blocked_by_geo=False,
        is_blocked_by_copyrights=False,
        episodes_total=12,
        added_in_users_favorites=10,
        added_in_planned_collection=1,
        added_in_watched_collection=0,
        added_in_watching_collection=5,
        added_in_postponed_collection=0,
        added_in_abandoned_collection=0,
    )
    return [
        Franchise(
            id="fr-1",
            name="Фрирен",
            first_year=2023,
            last_year=2026,
            total_duration="16 часов",
            franchise_releases=[
                FranchiseRelease(
                    id="fl-2",
                    franchise_id="fr-1",
                    release_id=season2.id,
                    sort_order=2,
                    release=season2,
                ),
                FranchiseRelease(
                    id="fl-1",
                    franchise_id="fr-1",
                    release_id=current.id,
                    sort_order=1,
                    release=current,
                ),
            ],
        )
    ]


def test_release_page_renders_metadata_sorted_episodes_hls_and_franchises() -> None:
    rel = _sample_release()
    franchises = _sample_franchise(rel)
    with (
        patch("app.api.anime.get_release", AsyncMock(return_value=rel)),
        patch("app.api.anime.get_release_franchises", AsyncMock(return_value=franchises)),
    ):
        response = client.get("/anime/sousou-no-frieren")

    assert response.status_code == 200
    html = response.text
    assert "Провожающая в последний путь Фрирен" in html
    assert "История эльфийки Фрирен" in html
    assert "Новые серии выходят по пятницам." in html
    assert 'href="/anime?genres=5"' in html
    assert "Lupin, Silv" in html
    assert "9.14" in html
    # First episode (sort_order=1, ordinal=1.0 -> "1") selected by default
    assert 'data-episode-id="ep-1"' in html
    assert 'data-episode-ordinal="1"' in html
    assert 'data-opening-start="45"' in html
    assert 'data-opening-stop="135"' in html
    assert "https://cache.libria.fun/ep1-1080.m3u8" in html
    assert 'data-next-episode-href="/anime/sousou-no-frieren?episode=2"' in html
    assert "24:00" in html
    assert "1:02:05" in html  # 3725s fractional episode 2.5
    assert "Серия 2.5" in html
    # Franchise rendered in sort_order with season labels, current highlighted and season 2 linked
    assert "Сезоны и фильмы" in html
    assert "1 сезон" in html
    assert "2 сезон" in html
    assert "Вы смотрите" in html
    assert 'href="/anime/sousou-no-frieren-2"' in html
    # Torrents must never be exposed
    assert "торрент" not in html.lower()
    assert ".torrent" not in html.lower()


def test_release_page_selects_episode_by_ordinal_or_uuid() -> None:
    rel = _sample_release()
    with (
        patch("app.api.anime.get_release", AsyncMock(return_value=rel)),
        patch("app.api.anime.get_release_franchises", AsyncMock(return_value=[])),
    ):
        by_ord = client.get("/anime/sousou-no-frieren?episode=2")
        by_uuid = client.get("/anime/sousou-no-frieren?episode=ep-special")

    assert by_ord.status_code == 200
    assert 'data-episode-id="ep-2"' in by_ord.text
    assert 'data-prev-episode-href="/anime/sousou-no-frieren?episode=1"' in by_ord.text
    assert 'data-next-episode-href="/anime/sousou-no-frieren?episode=2.5"' in by_ord.text
    assert 'data-ending-start="1320"' in by_ord.text
    assert 'data-ending-stop="1410"' in by_ord.text

    assert by_uuid.status_code == 200
    assert 'data-episode-id="ep-special"' in by_uuid.text
    assert 'data-episode-ordinal="2.5"' in by_uuid.text


def test_release_page_handles_empty_or_blocked_episodes_gracefully() -> None:
    rel_blocked = _sample_release(with_episodes=False, blocked_geo=True)
    with (
        patch("app.api.anime.get_release", AsyncMock(return_value=rel_blocked)),
        patch("app.api.anime.get_release_franchises", AsyncMock(return_value=[])),
    ):
        response = client.get("/anime/sousou-no-frieren")

    assert response.status_code == 200
    assert 'data-role="anime-player-empty"' in response.text
    assert "Недоступно в этом регионе" in response.text
    assert 'data-role="anime-franchises"' not in response.text


def test_release_page_not_found_maps_to_404_html() -> None:
    exc = NotFoundError(
        "Not found", status_code=404, method="GET", url="https://aniliberty.top/api/v1/x"
    )
    with patch("app.api.anime.get_release", AsyncMock(side_effect=exc)):
        response = client.get("/anime/nonexistent", headers={"Accept": "text/html"})

    assert response.status_code == 404
    assert "Аниме или серия не найдены" in response.text
