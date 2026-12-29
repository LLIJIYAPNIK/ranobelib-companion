"""Route and UI tests for the Manga title page & cross-site relations (wave 43, PR 383)."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from mangalib import (
    Chapter,
    ChapterBranch,
    Country,
    Genre,
    Label,
    MultipleTranslationsError,
    RestrictedView,
    Title,
    TitleNotFoundError,
    Volume,
)
from mangalib.models import ChapterUser, Cover, Person, Team

from app.main import app
from app.services.relations import RelatedRelease, TitleRelations

client = TestClient(app, raise_server_exceptions=False)


def _sample_manga_title() -> Title:
    return Title(
        id=7965,
        slug="chainsaw-man",
        slug_url="7965--chainsaw-man",
        name="Chainsaw Man",
        rus_name="Человек-бензопила",
        eng_name="Chainsaw Man",
        cover=Cover(default="https://cover.imglib.info/uploads/cover/chainsaw/cover/default.jpg"),
        type=Country(id=1, name="Манга"),
        status=Label(id=1, label="Онгоинг"),
        ageRestriction=Label(id=4, label="18+"),
        release_date="2018",
        summary="Дэндзи мечтает о простой жизни.",
        genres=[Genre(id=1, name="Экшен")],
        authors=[Person(id=1, name="Тацуки Фудзимото", slug="fujimoto", slug_url="1--fujimoto")],
        teams=[Team(id=1, name="Team A", slug="team-a", slug_url="1--team-a")],
    )


def _branch(
    branch_id: int,
    team_name: str,
    *,
    is_open: bool = True,
    expired_at: datetime | None = None,
) -> ChapterBranch:
    return ChapterBranch(
        id=branch_id,
        branch_id=branch_id,
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        teams=[
            Team(
                id=branch_id,
                name=team_name,
                slug=f"team-{branch_id}",
                slug_url=f"{branch_id}--team-{branch_id}",
            )
        ],
        user=ChapterUser(id=branch_id, username=f"u{branch_id}"),
        restricted_view=None if is_open else RestrictedView(is_open=False, expired_at=expired_at),
    )


def _sample_volumes() -> list[Volume]:
    ch1 = Chapter(
        id=1,
        volume="1",
        number="1",
        name="Пёс и бензопила",
        branches_count=2,
        branches=[_branch(10, "Team A"), _branch(20, "Team B")],
    )
    ch2 = Chapter(
        id=2,
        volume="1",
        number="2",
        name="Ранний доступ",
        branches_count=1,
        branches=[
            _branch(
                30,
                "Team Paid",
                is_open=False,
                expired_at=datetime(2027, 1, 15, tzinfo=UTC),
            )
        ],
    )
    return [Volume(number="1", chapters=[ch1, ch2])]


def test_manga_title_page_renders_metadata_toc_closed_markers_and_relations() -> None:
    related = TitleRelations(
        novels=[
            RelatedRelease(
                name="Человек-бензопила: Новелла",
                relation="Спин-офф",
                format="Япония",
                status="Завершён",
                cover_url=None,
                href="/titles/100--chainsaw-novel",
                site=None,
            )
        ]
    )
    with (
        patch(
            "app.api.manga.get_manga_info_and_toc",
            AsyncMock(return_value=(_sample_manga_title(), _sample_volumes())),
        ),
        patch("app.api.manga.manga_relations", AsyncMock(return_value=related)),
    ):
        response = client.get("/manga/7965--chainsaw-man")

    assert response.status_code == 200
    html = response.text
    assert "Человек-бензопила" in html
    assert "Тацуки Фудзимото" in html
    assert 'href="/manga/7965--chainsaw-man/chapters/1/1"' in html
    # Multiple open branches must not silently pick branch_id on main link:
    assert "2 пер." in html
    assert 'href="/manga/7965--chainsaw-man/chapters/1/1?branch_id=10"' in html
    assert 'href="/manga/7965--chainsaw-man/chapters/1/1?branch_id=20"' in html
    # Closed / early-access chapter is marked locked with unlock date:
    assert 'data-role="manga-chapter-closed"' in html
    assert "откроется 15.01.2027" in html
    # Internal cross-link to novel:
    assert 'href="/titles/100--chainsaw-novel"' in html
    assert "static/js/manga-title.js" in html
    # Small title (1 open chapter) should not render the large-title export hint
    assert 'data-role="manga-large-title-hint"' not in html


def test_manga_title_page_shows_large_title_export_hint() -> None:
    big_vol = Volume(
        number="1",
        chapters=[Chapter(id=i, volume="1", number=str(i)) for i in range(1, 61)],
    )
    with (
        patch(
            "app.api.manga.get_manga_info_and_toc",
            AsyncMock(return_value=(_sample_manga_title(), [big_vol])),
        ),
        patch("app.api.manga.manga_relations", AsyncMock(return_value=TitleRelations())),
    ):
        response = client.get("/manga/7965--chainsaw-man")

    assert response.status_code == 200
    assert 'data-role="manga-large-title-hint"' in response.text
    assert "60 гл." in response.text


def test_manga_title_page_shows_guided_reading_badge_when_panels_exist() -> None:
    with (
        patch(
            "app.api.manga.get_manga_info_and_toc",
            AsyncMock(return_value=(_sample_manga_title(), _sample_volumes())),
        ),
        patch("app.api.manga.manga_relations", AsyncMock(return_value=TitleRelations())),
        patch("app.api.manga._has_title_panels", AsyncMock(return_value=True)),
    ):
        response = client.get("/manga/7965--chainsaw-man")

    assert response.status_code == 200
    assert 'data-role="manga-guided-badge"' in response.text
    assert "Плавное чтение" in response.text


def test_manga_title_page_404_on_not_found() -> None:
    with (
        patch(
            "app.api.manga.get_manga_info_and_toc",
            AsyncMock(side_effect=TitleNotFoundError("999--missing")),
        ),
        patch("app.api.manga.manga_relations", AsyncMock(return_value=TitleRelations())),
    ):
        response = client.get("/manga/999--missing", headers={"Accept": "text/html"})

    assert response.status_code == 404
    assert "Тайтл не найден" in response.text


def test_multiple_translations_error_on_manga_links_back_to_manga_page() -> None:
    from app.exceptions import register_exception_handlers
    from app.static_assets import STATIC_DIR

    tmp_app = FastAPI()
    tmp_app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    register_exception_handlers(tmp_app)

    @tmp_app.get("/manga/7965--chainsaw-man/chapters/1/1")
    async def _boom(request: Request) -> None:
        request.state.current_user = None
        raise MultipleTranslationsError(
            "7965--chainsaw-man",
            volume="1",
            number="1",
            branches=[
                _branch(10, "Team A"),
                _branch(20, "Team Closed", is_open=False),
            ],
        )

    res = TestClient(tmp_app, raise_server_exceptions=False).get(
        "/manga/7965--chainsaw-man/chapters/1/1", headers={"Accept": "text/html"}
    )
    assert res.status_code == 409
    assert 'href="/manga/7965--chainsaw-man"' in res.text
    assert 'href="/manga/7965--chainsaw-man/chapters/1/1?branch_id=10"' in res.text
    assert "Закрыта" in res.text


def test_manga_title_page_does_not_hang_when_relations_time_out(monkeypatch) -> None:
    import asyncio

    import app.api.manga as manga_api

    async def _slow_relations(_slug: str):
        await asyncio.sleep(5)
        return TitleRelations()

    monkeypatch.setattr(manga_api, "_RELATIONS_TIMEOUT_S", 0.05)
    with (
        patch(
            "app.api.manga.get_manga_info_and_toc",
            AsyncMock(return_value=(_sample_manga_title(), _sample_volumes())),
        ),
        patch("app.api.manga.manga_relations", _slow_relations),
    ):
        response = client.get("/manga/7965--chainsaw-man")

    assert response.status_code == 200
    assert "Человек-бензопила" in response.text
