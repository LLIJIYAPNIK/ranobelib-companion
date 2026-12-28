"""End-to-end Postgres + ASGI tests for manga progress and library (migration 0037, PR 385)."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from mangalib import Chapter, Country, Label, Page, Title, Volume
from mangalib.models import Cover

from app.config import get_settings
from app.db.manga_progress import (
    get_manga_entry,
    list_manga_library,
    list_read_chapters,
    record_manga_progress,
    set_in_library,
)
from app.db.migrate import run_migrations
from app.db.users import create_user
from app.main import app
from app.services.relations import TitleRelations
from tests.auth_helpers import register
from tests.db_reset import fresh_connection, reset_app_database


def _sample_title() -> Title:
    return Title(
        id=7965,
        slug="chainsaw-man",
        slug_url="7965--chainsaw-man",
        name="Chainsaw Man",
        rus_name="Человек-бензопила",
        cover=Cover(default="https://cover.imglib.info/c.jpg"),
        type=Country(id=1, name="Манга"),
        status=Label(id=1, label="Онгоинг"),
        ageRestriction=Label(id=4, label="18+"),
    )


def _sample_chapter() -> Chapter:
    return Chapter(
        id=1,
        volume="1",
        number="2",
        name="Глава 2",
        pages=[
            Page(id=i, slug=i, image=f"{i}.jpg", url=f"//manga/x/{i}.jpg", width=800, height=1200)
            for i in range(1, 11)
        ],
    )


async def test_db_manga_library_and_page_progress_roundtrip() -> None:
    conn = await fresh_connection()
    try:
        await run_migrations(conn)
        user = await create_user(conn, "manga@example.com", "hashed-pw")

        # Progress recorded before adding to library keeps in_library=False
        entry, finished = await record_manga_progress(
            conn,
            user_id=user.id,
            slug_url="7965--chainsaw-man",
            volume="1",
            number="2",
            page=6,
            total_pages=10,
        )
        assert entry.in_library is False
        assert entry.last_read_page == 6
        assert finished is False
        assert await list_manga_library(conn, user.id) == []

        # Adding to library preserves last_read_page
        added = await set_in_library(conn, user.id, "7965--chainsaw-man", in_library=True)
        assert added.in_library is True
        assert added.last_read_page == 6
        assert [e.slug_url for e in await list_manga_library(conn, user.id)] == [
            "7965--chainsaw-man"
        ]

        # Reaching last page marks chapter read
        _, finished_end = await record_manga_progress(
            conn,
            user_id=user.id,
            slug_url="7965--chainsaw-man",
            volume="1",
            number="2",
            page=10,
            total_pages=10,
        )
        assert finished_end is True
        assert ("1", "2") in await list_read_chapters(conn, user.id, "7965--chainsaw-man")

        # Removing from library keeps progress intact
        removed = await set_in_library(conn, user.id, "7965--chainsaw-man", in_library=False)
        assert removed.in_library is False
        fetched = await get_manga_entry(conn, user.id, "7965--chainsaw-man")
        assert fetched is not None and fetched.last_read_page == 10
    finally:
        await conn.close()


@pytest.fixture
def signed_in_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
    reset_app_database(monkeypatch)
    get_settings.cache_clear()

    with TestClient(app) as test_client:
        register(test_client, "manga.reader@example.com")
        yield test_client

    get_settings.cache_clear()


def test_manga_progress_auto_resumes_page_and_library_view(signed_in_client: TestClient) -> None:
    title = _sample_title()
    ch = _sample_chapter()
    vols = [Volume(number="1", chapters=[ch])]

    assert signed_in_client.post("/manga/7965--chainsaw-man/library/toggle").json()[
        "in_library"
    ] is True
    assert (
        signed_in_client.post(
            "/manga/7965--chainsaw-man/progress",
            json={"volume": "1", "number": "2", "page": 7, "total_pages": 10},
        ).status_code
        == 200
    )

    with (
        patch("app.api.manga.get_manga_info_and_toc", AsyncMock(return_value=(title, vols))),
        patch("app.api.manga.manga_relations", AsyncMock(return_value=TitleRelations())),
    ):
        tp = signed_in_client.get("/manga/7965--chainsaw-man")
    assert tp.status_code == 200
    assert "Продолжить · Глава 2 · стр. 7" in tp.text
    assert "В библиотеке" in tp.text

    with patch(
        "app.api.manga.get_manga_chapter_with_context",
        AsyncMock(return_value=(title, vols, ch)),
    ):
        rd = signed_in_client.get("/manga/7965--chainsaw-man/chapters/1/2")
    assert rd.status_code == 200
    assert 'data-initial-page="7"' in rd.text

    with patch(
        "app.services.unified_library.get_manga_info_and_toc",
        AsyncMock(return_value=(title, vols)),
    ):
        lib = signed_in_client.get("/manga/library")
    assert lib.status_code == 200
    assert "Человек-бензопила" in lib.text
    assert "стр. 7 / 10" in lib.text
