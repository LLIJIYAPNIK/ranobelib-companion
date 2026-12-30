from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aniliberty import Episode, Release, ReleaseName
from fastapi import Request
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from app.db.anime_comments import AnimeComment
from app.db.connection import get_connection
from app.db.users import User
from app.main import app
from app.services.anime_relations import (
    AnimeRelatedItem,
    AnimeRelatedMedia,
    clean_title_query,
    clear_anime_relations_cache,
    extract_search_queries,
    resolve_anime_relations,
    title_similarity,
)
from app.services.relations import RelatedRelease, TitleRelations

ROOT = Path(__file__).resolve().parents[1]


def _user(*, user_id: int = 7, verified: bool = True) -> User:
    return User(
        id=user_id,
        email="viewer@example.com",
        password_hash="x",
        created_at="2026-01-01T00:00:00+00:00",
        nickname="Viewer",
        email_verified_at="2026-01-01T00:00:00+00:00" if verified else None,
    )


def _sample_release(*, alias: str = "sousou-no-frieren-2") -> Release:
    return Release(
        id=20001,
        alias=alias,
        name=ReleaseName(
            main="Провожающая в последний путь Фрирен 2 сезон",
            english="Frieren: Beyond Journey's End Season 2",
        ),
        is_ongoing=True,
        is_in_production=False,
        is_blocked_by_geo=False,
        is_blocked_by_copyrights=False,
        added_in_users_favorites=10,
        added_in_planned_collection=1,
        added_in_watched_collection=2,
        added_in_watching_collection=3,
        added_in_postponed_collection=0,
        added_in_abandoned_collection=0,
        episodes=[
            Episode(
                id="ep-1",
                release_id=20001,
                ordinal=1,
                sort_order=1,
                name="Начало пути",
                duration=1440,
                hls_1080="https://cache.libria.fun/1080.m3u8",
            ),
            Episode(
                id="ep-2",
                release_id=20001,
                ordinal=2,
                sort_order=2,
                name="Продолжение",
                duration=1450,
                hls_1080="https://cache.libria.fun/1080-2.m3u8",
            ),
        ],
    )


def test_clean_title_query_and_similarity_matching() -> None:
    assert clean_title_query("Провожающая в последний путь Фрирен 2 сезон") == (
        "Провожающая в последний путь Фрирен"
    )
    assert clean_title_query("Jujutsu Kaisen 2nd Season") == "Jujutsu Kaisen"
    assert clean_title_query("Атака титанов: Финальный сезон Часть 2") == "Атака титанов"
    assert clean_title_query("Клинок, рассекающий демонов (ТВ-3)") == (
        "Клинок, рассекающий демонов"
    )

    rel = _sample_release()
    queries = extract_search_queries(rel)
    assert queries[0] == "Провожающая в последний путь Фрирен"
    assert queries[1] == "Frieren: Beyond Journey's End"

    assert title_similarity(
        ["Провожающая в последний путь Фрирен", "Sousou no Frieren"],
        ["Провожающая в последний путь Фрирен 2 сезон", "Frieren"],
    ) >= 0.9
    assert title_similarity(
        ["Совершенно другая история про космос", "Space Opera"],
        ["Провожающая в последний путь Фрирен", "Frieren"],
    ) < 0.4


async def test_resolve_anime_relations_merges_search_and_libsocial_graph() -> None:
    clear_anime_relations_cache()
    rel = _sample_release()

    fake_manga = SimpleNamespace(
        slug_url="49505--sousou-no-frieren",
        rus_name="Провожающая в последний путь Фрирен",
        eng_name="Frieren: Beyond Journey's End",
        name="Sousou no Frieren",
        type=SimpleNamespace(label="Манга"),
        status=SimpleNamespace(label="Онгоинг"),
        cover=SimpleNamespace(default="https://img/frieren-m.jpg", md=None, thumbnail=None),
    )
    fake_manga_page = SimpleNamespace(items=[fake_manga])

    fake_graph = TitleRelations(
        novels=[
            RelatedRelease(
                name="Фрирен: Прелюдия (Ранобэ)",
                relation="Побочная история",
                format="Ранобэ",
                status="Завершён",
                cover_url="https://img/frieren-n.jpg",
                href="/titles/999--frieren-prelude",
                site=None,
            )
        ],
        manga=[
            RelatedRelease(
                name="Фрирен: Антология",
                relation="Спин-офф",
                format="Манга",
                status="Завершён",
                cover_url="https://img/frieren-anth.jpg",
                href="/manga/50001--frieren-anthology",
                site=None,
            )
        ],
    )

    @asynccontextmanager
    async def _empty_catalog():
        yield SimpleNamespace(
            list_titles=AsyncMock(return_value=SimpleNamespace(items=[]))
        )

    with (
        patch(
            "app.services.anime_relations.list_manga_catalog",
            AsyncMock(return_value=fake_manga_page),
        ),
        patch("app.services.anime_relations.get_catalog", _empty_catalog),
        patch("app.services.anime_relations.manga_relations", AsyncMock(return_value=fake_graph)),
    ):
        result = await resolve_anime_relations(rel)

    assert len(result.manga) == 2
    assert result.manga[0].href == "/manga/49505--sousou-no-frieren"
    assert result.manga[1].href == "/manga/50001--frieren-anthology"
    assert len(result.novels) == 1
    assert result.novels[0].href == "/titles/999--frieren-prelude"
    assert result.novels[0].kind == "ranobe"


def test_anime_relations_endpoint_returns_json() -> None:
    rel = _sample_release()
    media = AnimeRelatedMedia(
        manga=[
            AnimeRelatedItem(
                kind="manga",
                kind_label="Манга",
                name="Фрирен",
                relation="Первоисточник",
                format="Манга",
                status="Онгоинг",
                cover_url="https://img/m.jpg",
                href="/manga/49505--sousou-no-frieren",
            )
        ],
        novels=[
            AnimeRelatedItem(
                kind="ranobe",
                kind_label="Ранобэ",
                name="Фрирен: Прелюдия",
                relation="Спин-офф",
                format="Ранобэ",
                status="Завершён",
                cover_url="https://img/n.jpg",
                href="/titles/999--frieren-prelude",
            )
        ],
    )
    client = TestClient(app, raise_server_exceptions=False)
    with (
        patch("app.api.anime.get_release", AsyncMock(return_value=rel)),
        patch("app.api.anime.resolve_anime_relations", AsyncMock(return_value=media)),
    ):
        resp = client.get("/anime/sousou-no-frieren-2/relations")

    assert resp.status_code == 200
    data = resp.json()
    assert data["manga"][0]["href"] == "/manga/49505--sousou-no-frieren"
    assert data["novels"][0]["href"] == "/titles/999--frieren-prelude"


def test_anime_comment_reaction_endpoint_and_popular_sorting() -> None:
    viewer = _user(user_id=7)

    class _FakeConn:
        async def execute(self, *_a, **_kw):  # pragma: no cover - patched below
            raise AssertionError("not expected")

    async def _fake_conn():
        yield _FakeConn()

    def _override_user(request: Request) -> User:
        request.state.current_user = viewer
        request.state.ban_notice = None
        return viewer

    c_old_pop = AnimeComment(
        id=1,
        user_id=10,
        author="Alice",
        release_alias="sousou-no-frieren",
        episode_id="ep-1",
        body="Классный момент на 12:34!",
        created_at="2026-01-01T10:00:00+00:00",
        parent_comment_id=None,
        avatar_url=None,
        avatar_initials="AL",
    )
    c_new_zero = AnimeComment(
        id=2,
        user_id=11,
        author="Bob",
        release_alias="sousou-no-frieren",
        episode_id="ep-1",
        body="Свежий комментарий",
        created_at="2026-01-02T10:00:00+00:00",
        parent_comment_id=None,
        avatar_url=None,
        avatar_initials="BO",
    )

    app.dependency_overrides[get_connection] = _fake_conn
    try:
        client = TestClient(app, raise_server_exceptions=False)
        # Guest cannot react
        guest_res = client.post("/anime/sousou-no-frieren/comments/1/reaction", json={"value": 1})
        assert guest_res.status_code == 401

        app.dependency_overrides[get_current_user] = _override_user
        with (
            patch(
                "app.api.anime.toggle_anime_comment_reaction",
                AsyncMock(return_value=1),
            ),
            patch(
                "app.api.anime.count_reactions_for_anime_comment",
                AsyncMock(return_value={"like": 5, "dislike": 0}),
            ),
        ):
            react_res = client.post(
                "/anime/sousou-no-frieren/comments/1/reaction",
                json={"value": 1},
            )
        assert react_res.status_code == 200
        assert react_res.json() == {
            "comment_id": 1,
            "likes": 5,
            "dislikes": 0,
            "my_reaction": 1,
        }

        counts_map = {1: {"like": 5, "dislike": 0}, 2: {"like": 0, "dislike": 0}}
        with (
            patch(
                "app.api.anime.list_anime_comments",
                AsyncMock(return_value=[c_old_pop, c_new_zero]),
            ),
            patch("app.api.anime.count_anime_comments", AsyncMock(side_effect=[0, 2, 0, 2])),
            patch(
                "app.api.anime.count_reactions_for_anime_target",
                AsyncMock(return_value=counts_map),
            ),
            patch(
                "app.api.anime.user_reactions_for_anime_target",
                AsyncMock(return_value={1: 1}),
            ),
        ):
            pop_res = client.get(
                "/anime/sousou-no-frieren/comments?scope=episode&episode_id=ep-1&sort=popular"
            )
            new_res = client.get(
                "/anime/sousou-no-frieren/comments?scope=episode&episode_id=ep-1&sort=newest"
            )

        assert pop_res.status_code == 200
        pop_items = pop_res.json()["comments"]
        assert [c["id"] for c in pop_items] == [1, 2]
        assert pop_items[0]["likes"] == 5
        assert pop_items[0]["my_reaction"] == 1

        assert new_res.status_code == 200
        assert [c["id"] for c in new_res.json()["comments"]] == [2, 1]
    finally:
        app.dependency_overrides.clear()


def test_redesigned_watch_page_renders_youtube_layout_and_migration_exists() -> None:
    rel = _sample_release()
    client = TestClient(app, raise_server_exceptions=False)
    with (
        patch("app.api.anime.get_release", AsyncMock(return_value=rel)),
        patch("app.api.anime.get_release_franchises", AsyncMock(return_value=[])),
    ):
        res = client.get("/anime/sousou-no-frieren-2")

    assert res.status_code == 200
    html = res.text
    for marker in (
        'class="anime-watch-body"',
        'data-role="anime-watch-layout"',
        'data-role="ap-settings-btn-top"',
        'data-role="anime-feed"',
        'data-role="an-feed-chips"',
        'data-role="an-feed-reviews"',
        'data-role="anime-relations-quick"',
        'data-role="anime-relations-rail"',
        'data-role="anime-desc-box"',
        'data-role="anime-desc-toggle-inline"',
        'class="an-meta-grid"',
        'class="an-channel-row"',
        'class="an-action-strip"',
        'data-role="ac-teaser"',
        'data-role="ac-sheet-close"',
        'data-role="anime-episode-sort"',
        'data-role="ac-sort-btn"',
        "<span>Рецензии</span>",
    ):
        assert marker in html

    assert "<span>К релизу</span>" not in html
    assert 'data-role="ac-scope-tab"' not in html
    assert 'data-role="ac-sheet-grabber"' in html

    ddl = (ROOT / "app/db/migrations/0045_anime_comment_reactions.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE anime_comment_reactions" in ddl
    assert "REFERENCES anime_comments(id)" in ddl


def test_franchise_season_label_formatting_and_seed_review_catalogue() -> None:
    from app.api.anime import _season_label_for_entry
    from app.db.seed_reviews import _SEED_REVIEWS

    assert _season_label_for_entry("Эта фарфоровая кукла влюбилась", "TV", "ТВ", 1, 0) == "1 сезон"
    assert (
        _season_label_for_entry("Эта фарфоровая кукла влюбилась 2", "TV", "ТВ", 2, 0)
        == "2 сезон"
    )
    assert _season_label_for_entry("Фрирен 2 сезон", "TV", "ТВ", 1, 0) == "2 сезон"
    assert _season_label_for_entry("Фильм", "MOVIE", "Фильм", 1, 1) == "Фильм"
    assert _season_label_for_entry("Спешл", "OVA", "OVA", 1, 0) == "OVA"

    s1_reviews = [r for r in _SEED_REVIEWS if r.release_alias == "sono-bisque-doll-wa-koi-wo-suru"]
    s2_reviews = [
        r for r in _SEED_REVIEWS if r.release_alias == "sono-bisque-doll-wa-koi-wo-suru-season-2"
    ]
    assert len(s1_reviews) == 4
    assert len(s2_reviews) == 2
    assert all(len(r.body) > 120 for r in _SEED_REVIEWS)


def test_anime_comment_composer_placeholder_is_simple() -> None:
    rel = _sample_release()
    viewer = _user(user_id=7, verified=True)

    def _override_user(request: Request) -> User:
        request.state.current_user = viewer
        request.state.ban_notice = None
        return viewer

    @asynccontextmanager
    async def _fake_conn_cm():
        yield object()

    app.dependency_overrides[get_current_user] = _override_user
    try:
        client = TestClient(app, raise_server_exceptions=False)
        with (
            patch("app.api.anime.get_release", AsyncMock(return_value=rel)),
            patch("app.api.anime.get_release_franchises", AsyncMock(return_value=[])),
            patch("app.api.anime.connection", _fake_conn_cm),
            patch("app.api.anime.list_release_progress", AsyncMock(return_value=[])),
            patch("app.api.anime.get_anime_library_entry", AsyncMock(return_value=None)),
        ):
            res = client.get("/anime/sousou-no-frieren-2")
    finally:
        app.dependency_overrides.clear()

    assert res.status_code == 200
    assert 'placeholder="Введите текст"' in res.text
