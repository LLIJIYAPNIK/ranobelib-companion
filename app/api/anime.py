"""Anime section routes (wave 42, PR 372): catalog, search/filters, random, schedule."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated, Literal
from urllib.parse import quote, urlencode, urljoin, urlsplit

import httpx
from aniliberty import Episode, Franchise, Release, ScheduledRelease
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from psycopg import AsyncConnection
from psycopg import Error as PsycopgError
from psycopg_pool import PoolClosed, PoolTimeout
from pydantic import BaseModel, Field

from app.auth.dependencies import get_current_user, require_current_user
from app.comment_attachment import (
    CommentAttachmentError,
    remove_comment_attachment,
    save_comment_attachment,
)
from app.config import get_settings
from app.db.activity import record_episode_watch
from app.db.anime_comment_reactions import (
    count_reactions_for_anime_comment,
    count_reactions_for_anime_target,
    toggle_anime_comment_reaction,
    user_reactions_for_anime_target,
)
from app.db.anime_comments import (
    AnimeComment,
    count_anime_comments,
    create_anime_comment,
    delete_anime_comment,
    edit_anime_comment,
    list_anime_comments,
)
from app.db.anime_library import (
    anime_library_aliases,
    get_anime_library_entry,
    set_anime_in_library,
)
from app.db.anime_progress import (
    AnimeEpisodeProgress,
    list_release_progress,
    set_episode_watched,
    upsert_progress,
)
from app.db.connection import connection, get_connection, pool_stats
from app.db.users import User
from app.markdown_render import render_comment_body
from app.services.anime import (
    CatalogReferences,
    episode_hls_sources,
    get_catalog_references,
    get_episode,
    get_release,
    get_release_franchises,
    get_schedule_now,
    get_schedule_week,
    list_catalog_releases,
    pick_random_release,
    poster_url,
)
from app.services.anime_client import anime_site_origin
from app.services.anime_relations import resolve_anime_relations
from app.templating import templates
from app.timezones import local_today, user_timezone

router = APIRouter(prefix="/anime")

_CATALOG_LIMIT = 24
_DEFAULT_SORTING = "FRESH_AT_DESC"


@dataclass(frozen=True)
class AnimeCatalogSection:
    key: str
    title: str
    note: str
    sorting: str
    publish_statuses: tuple[str, ...] = ()
    types: tuple[str, ...] = ()


_DEFAULT_ANIME_SECTION = "fresh"
_ANIME_SECTIONS: tuple[AnimeCatalogSection, ...] = (
    AnimeCatalogSection("fresh", "Свежие обновления", "новые серии и релизы", _DEFAULT_SORTING),
    AnimeCatalogSection("rating", "Высокий рейтинг", "лучшие оценки зрителей", "RATING_DESC"),
    AnimeCatalogSection(
        "ongoing",
        "Онгоинги",
        "выходят прямо сейчас",
        _DEFAULT_SORTING,
        publish_statuses=("IS_ONGOING",),
    ),
    AnimeCatalogSection(
        "movies",
        "Фильмы",
        "полнометражное аниме",
        "RATING_DESC",
        types=("MOVIE",),
    ),
)


def _anime_sections_for(refs: CatalogReferences) -> list[AnimeCatalogSection]:
    valid_sorts = {opt.value for opt in refs.sorting}
    valid_pub = {s.value for s in refs.publish_statuses}
    valid_types = {t.value for t in refs.types}
    out: list[AnimeCatalogSection] = []
    for sec in _ANIME_SECTIONS:
        if sec.sorting != _DEFAULT_SORTING and valid_sorts and sec.sorting not in valid_sorts:
            continue
        if sec.publish_statuses and any(s not in valid_pub for s in sec.publish_statuses):
            continue
        if sec.types and any(t not in valid_types for t in sec.types):
            continue
        out.append(sec)
    return out or [_ANIME_SECTIONS[0]]


async def _anime_library_aliases_for(user: User | None) -> set[str] | None:
    """Return the signed-in user's saved anime aliases, or ``None`` for guests."""
    if user is None:
        return None
    if pool_stats()[2] == 0:
        return set()
    try:
        async with connection() as conn:
            return await anime_library_aliases(conn, user.id)
    except (PsycopgError, PoolClosed, PoolTimeout, RuntimeError):
        return set()

_WEEKDAYS: tuple[tuple[int, str, str], ...] = (
    (1, "Понедельник", "Пн"),
    (2, "Вторник", "Вт"),
    (3, "Среда", "Ср"),
    (4, "Четверг", "Чт"),
    (5, "Пятница", "Пт"),
    (6, "Суббота", "Сб"),
    (7, "Воскресенье", "Вс"),
)


@dataclass(frozen=True)
class AnimeCard:
    alias: str
    name: str
    english_name: str | None
    cover_url: str | None
    type_label: str | None
    year: int | None
    season_label: str | None
    episodes_total: int | None
    is_ongoing: bool
    age_label: str | None
    genres: tuple[str, ...]


@dataclass(frozen=True)
class ScheduleCard:
    card: AnimeCard
    published_episode_ordinal: int | float | None
    next_episode_number: int | None
    full_season_is_released: bool


@dataclass(frozen=True)
class ScheduleDayGroup:
    day_num: int
    label: str
    short_label: str
    items: list[ScheduleCard]
    is_today: bool


@dataclass(frozen=True)
class CriteriaChip:
    label: str
    href: str


@dataclass(frozen=True)
class EpisodeViewItem:
    id: str
    ordinal_label: str
    name: str | None
    duration_seconds: int
    duration_label: str
    preview_url: str | None
    hls_sources: tuple[tuple[str, str], ...]
    hls_sources_json: str
    master_hls_url: str | None
    opening_start: int | None
    opening_stop: int | None
    ending_start: int | None
    ending_stop: int | None
    href: str
    is_current: bool
    saved_position: int = 0
    is_watched: bool = False
    progress_percent: int = 0


class _ProgressPayload(BaseModel):
    episode_id: str = Field(min_length=1, max_length=128)
    episode_ordinal: str = Field(min_length=1, max_length=32)
    position_seconds: int = Field(ge=0, le=86400)
    duration_seconds: int = Field(default=0, ge=0, le=86400)
    is_watched: bool = False


class _WatchedPayload(BaseModel):
    episode_ordinal: str = Field(min_length=1, max_length=32)
    watched: bool
    duration_seconds: int = Field(default=0, ge=0, le=86400)


class _CommentEditPayload(BaseModel):
    body: str = Field(max_length=4000)


class _CommentReactionPayload(BaseModel):
    value: Literal[1, -1]


def _serialize_anime_comment(
    comment: AnimeComment,
    *,
    viewer_user_id: int | None,
    reaction_counts: dict[int, dict[str, int]] | None = None,
    viewer_reactions: dict[int, int] | None = None,
) -> dict[str, object]:
    is_owner = viewer_user_id is not None and comment.user_id == viewer_user_id
    counts = (reaction_counts or {}).get(comment.id) or {}
    likes = int(counts.get("like", 0))
    dislikes = int(counts.get("dislike", 0))
    my_reaction = (viewer_reactions or {}).get(comment.id)
    return {
        "id": comment.id,
        "user_id": comment.user_id,
        "author": comment.author,
        "avatar_url": comment.avatar_url,
        "avatar_initials": comment.avatar_initials,
        "body_html": render_comment_body(comment.body) if comment.body else "",
        "body_raw": comment.body if (is_owner and not comment.is_deleted) else None,
        "created_at": comment.created_at,
        "updated_at": comment.updated_at,
        "parent_comment_id": comment.parent_comment_id,
        "attachment_url": comment.attachment_url,
        "attachment_kind": comment.attachment_kind,
        "is_deleted": comment.is_deleted,
        "is_hidden": comment.is_hidden,
        "is_owner": is_owner,
        "likes": likes,
        "dislikes": dislikes,
        "my_reaction": my_reaction,
        "replies": [
            _serialize_anime_comment(
                reply,
                viewer_user_id=viewer_user_id,
                reaction_counts=reaction_counts,
                viewer_reactions=viewer_reactions,
            )
            for reply in comment.replies
        ],
    }


def _count_tree_replies(comment: AnimeComment) -> int:
    total = len(comment.replies)
    for child in comment.replies:
        total += _count_tree_replies(child)
    return total


def _sort_top_level_comments(
    comments: list[AnimeComment],
    *,
    sort: Literal["popular", "newest", "oldest"],
    reaction_counts: dict[int, dict[str, int]],
) -> list[AnimeComment]:
    if sort == "oldest":
        return list(comments)
    if sort == "newest":
        return sorted(comments, key=lambda c: (c.created_at, c.id), reverse=True)

    # YouTube-style "popular": net score -> likes -> reply activity -> newest.
    # Timsort is stable, so ties on score and timestamp keep their original order.
    def _pop_key(c: AnimeComment) -> tuple[int, int, int, str]:
        counts = reaction_counts.get(c.id) or {}
        likes = int(counts.get("like", 0))
        dislikes = int(counts.get("dislike", 0))
        return (likes - dislikes, likes, _count_tree_replies(c), c.created_at)

    return sorted(comments, key=_pop_key, reverse=True)


def _require_comment_author(request: Request, user: User | None) -> User:
    if user is None:
        if getattr(request.state, "active_ban", None) is not None:
            raise HTTPException(status_code=403, detail="Аккаунт заблокирован")
        raise HTTPException(status_code=401, detail="Войдите, чтобы комментировать")
    if not user.is_email_verified:
        raise HTTPException(status_code=403, detail="Подтвердите email, чтобы комментировать")
    return user


@dataclass(frozen=True)
class FranchiseEntryItem:
    alias: str
    name: str
    season_label: str
    cover_url: str | None
    year: int | None
    type_label: str | None
    episodes_total: int | None
    sort_order: int
    is_current: bool


@dataclass(frozen=True)
class FranchiseGroupView:
    name: str
    years_label: str | None
    total_duration: str | None
    items: list[FranchiseEntryItem]


@dataclass(frozen=True)
class TeamRoleGroup:
    role: str
    members: list[str]


@dataclass(frozen=True)
class _NormalizedFilters:
    query: str
    sorting: str | None
    default_sorting: str | None
    genres: list[int]
    types: list[str]
    seasons: list[str]
    age_ratings: list[str]
    publish_statuses: list[str]
    production_statuses: list[str]
    year_from: int | None
    year_to: int | None

    @property
    def active_filter_count(self) -> int:
        year_count = 1 if (self.year_from is not None or self.year_to is not None) else 0
        return (
            len(self.genres)
            + len(self.types)
            + len(self.seasons)
            + len(self.age_ratings)
            + len(self.publish_statuses)
            + len(self.production_statuses)
            + year_count
        )

    @property
    def has_active_criteria(self) -> bool:
        return bool(
            self.query
            or self.active_filter_count
            or (self.sorting and self.sorting != self.default_sorting)
        )


def _to_card(release: Release) -> AnimeCard:
    return AnimeCard(
        alias=release.alias,
        name=release.name.main,
        english_name=release.name.english,
        cover_url=poster_url(release.poster),
        type_label=release.type.description if release.type else None,
        year=release.year,
        season_label=release.season.description if release.season else None,
        episodes_total=release.episodes_total,
        is_ongoing=release.is_ongoing,
        age_label=release.age_rating.label if release.age_rating else None,
        genres=tuple(g.name for g in release.genres[:3]),
    )


def _to_schedule_card(item: ScheduledRelease) -> ScheduleCard:
    published = item.published_release_episode
    return ScheduleCard(
        card=_to_card(item.release),
        published_episode_ordinal=published.ordinal if published else None,
        next_episode_number=item.next_release_episode_number,
        full_season_is_released=item.full_season_is_released,
    )


def _parse_optional_year(raw: str | None) -> int | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        year = int(cleaned)
    except ValueError:
        return None
    return year if 1900 <= year <= 2100 else None


def _dedupe_valid[T](raw: list[T] | None, valid: set[T]) -> list[T]:
    if not raw:
        return []
    seen: set[T] = set()
    result: list[T] = []
    for item in raw:
        if item in valid and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _normalize_filters(
    refs: CatalogReferences,
    *,
    query: str | None,
    sorting: str | None,
    genres: list[int] | None,
    types: list[str] | None,
    seasons: list[str] | None,
    age_ratings: list[str] | None,
    publish_statuses: list[str] | None,
    production_statuses: list[str] | None,
    year_from: str | None,
    year_to: str | None,
) -> _NormalizedFilters:
    valid_sorting = {opt.value for opt in refs.sorting}
    default_sorting = (
        _DEFAULT_SORTING
        if _DEFAULT_SORTING in valid_sorting
        else (refs.sorting[0].value if refs.sorting else None)
    )
    chosen_sorting = sorting if sorting in valid_sorting else default_sorting

    parsed_from = _parse_optional_year(year_from)
    parsed_to = _parse_optional_year(year_to)
    if parsed_from is not None and parsed_to is not None and parsed_from > parsed_to:
        parsed_from, parsed_to = parsed_to, parsed_from

    return _NormalizedFilters(
        query=(query or "").strip(),
        sorting=chosen_sorting,
        default_sorting=default_sorting,
        genres=_dedupe_valid(genres, {g.id for g in refs.genres}),
        types=_dedupe_valid(types, {t.value for t in refs.types}),
        seasons=_dedupe_valid(seasons, {s.value for s in refs.seasons}),
        age_ratings=_dedupe_valid(age_ratings, {a.value for a in refs.age_ratings}),
        publish_statuses=_dedupe_valid(
            publish_statuses, {s.value for s in refs.publish_statuses}
        ),
        production_statuses=_dedupe_valid(
            production_statuses, {s.value for s in refs.production_statuses}
        ),
        year_from=parsed_from,
        year_to=parsed_to,
    )


def _catalog_href(
    filters: _NormalizedFilters,
    *,
    drop_query: bool = False,
    drop_sorting: bool = False,
    drop_genre: int | None = None,
    add_genre: int | None = None,
    drop_type: str | None = None,
    drop_season: str | None = None,
    drop_age_rating: str | None = None,
    drop_publish_status: str | None = None,
    drop_production_status: str | None = None,
    drop_years: bool = False,
    page: int | None = None,
) -> str:
    params: list[tuple[str, str]] = []
    if filters.query and not drop_query:
        params.append(("query", filters.query))
    if (
        filters.sorting
        and not drop_sorting
        and filters.sorting != filters.default_sorting
    ):
        params.append(("sorting", filters.sorting))
    genre_list = [g for g in filters.genres if g != drop_genre]
    if add_genre is not None and add_genre not in genre_list:
        genre_list.append(add_genre)
    for g in genre_list:
        params.append(("genres", str(g)))
    for t in filters.types:
        if t != drop_type:
            params.append(("types", t))
    for s in filters.seasons:
        if s != drop_season:
            params.append(("seasons", s))
    for a in filters.age_ratings:
        if a != drop_age_rating:
            params.append(("age_ratings", a))
    for ps in filters.publish_statuses:
        if ps != drop_publish_status:
            params.append(("publish_statuses", ps))
    for prs in filters.production_statuses:
        if prs != drop_production_status:
            params.append(("production_statuses", prs))
    if not drop_years:
        if filters.year_from is not None:
            params.append(("year_from", str(filters.year_from)))
        if filters.year_to is not None:
            params.append(("year_to", str(filters.year_to)))
    if page is not None and page > 1:
        params.append(("page", str(page)))
    qs = urlencode(params)
    return f"/catalog?kind=anime&{qs}" if qs else "/catalog?kind=anime"


def _build_criteria_chips(
    filters: _NormalizedFilters, refs: CatalogReferences
) -> list[CriteriaChip]:
    chips: list[CriteriaChip] = []
    if filters.query:
        chips.append(
            CriteriaChip(
                label=f"Поиск: «{filters.query}»",
                href=_catalog_href(filters, drop_query=True),
            )
        )
    if filters.sorting and filters.sorting != filters.default_sorting:
        sort_labels = {opt.value: (opt.label or opt.value) for opt in refs.sorting}
        chips.append(
            CriteriaChip(
                label=sort_labels.get(filters.sorting, filters.sorting),
                href=_catalog_href(filters, drop_sorting=True),
            )
        )
    genre_names = {g.id: g.name for g in refs.genres}
    for gid in filters.genres:
        chips.append(
            CriteriaChip(
                label=genre_names.get(gid, str(gid)),
                href=_catalog_href(filters, drop_genre=gid),
            )
        )
    type_labels = {t.value: (t.description or t.value) for t in refs.types}
    for val in filters.types:
        chips.append(
            CriteriaChip(
                label=type_labels.get(val, val),
                href=_catalog_href(filters, drop_type=val),
            )
        )
    season_labels = {s.value: (s.description or s.value) for s in refs.seasons}
    for val in filters.seasons:
        chips.append(
            CriteriaChip(
                label=season_labels.get(val, val),
                href=_catalog_href(filters, drop_season=val),
            )
        )
    age_labels = {a.value: (a.label or a.description or a.value) for a in refs.age_ratings}
    for val in filters.age_ratings:
        chips.append(
            CriteriaChip(
                label=age_labels.get(val, val),
                href=_catalog_href(filters, drop_age_rating=val),
            )
        )
    pub_labels = {s.value: (s.description or s.value) for s in refs.publish_statuses}
    for val in filters.publish_statuses:
        chips.append(
            CriteriaChip(
                label=pub_labels.get(val, val),
                href=_catalog_href(filters, drop_publish_status=val),
            )
        )
    prod_labels = {s.value: (s.description or s.value) for s in refs.production_statuses}
    for val in filters.production_statuses:
        chips.append(
            CriteriaChip(
                label=prod_labels.get(val, val),
                href=_catalog_href(filters, drop_production_status=val),
            )
        )
    if filters.year_from is not None or filters.year_to is not None:
        if filters.year_from is not None and filters.year_to is not None:
            year_label = (
                f"{filters.year_from} г."
                if filters.year_from == filters.year_to
                else f"{filters.year_from}–{filters.year_to} гг."
            )
        elif filters.year_from is not None:
            year_label = f"от {filters.year_from} г."
        else:
            year_label = f"до {filters.year_to} г."
        chips.append(CriteriaChip(label=year_label, href=_catalog_href(filters, drop_years=True)))
    return chips


async def render_anime_catalog_view(
    request: Request,
    user: User | None,
    *,
    query: str | None = None,
    sorting: str | None = None,
    section: str | None = None,
    genres: list[int] | None = None,
    types: list[str] | None = None,
    seasons: list[str] | None = None,
    age_ratings: list[str] | None = None,
    publish_statuses: list[str] | None = None,
    production_statuses: list[str] | None = None,
    year_from: str | None = None,
    year_to: str | None = None,
    page: int = 1,
    random_empty: bool = False,
    library_count: int | None = None,
) -> HTMLResponse:
    refs = await get_catalog_references()
    filters = _normalize_filters(
        refs,
        query=query,
        sorting=sorting,
        genres=genres,
        types=types,
        seasons=seasons,
        age_ratings=age_ratings,
        publish_statuses=publish_statuses,
        production_statuses=production_statuses,
        year_from=year_from,
        year_to=year_to,
    )
    editorial = not filters.has_active_criteria
    sections = _anime_sections_for(refs) if editorial else []
    active_section: AnimeCatalogSection | None = None
    if editorial and sections:
        active_section = next((s for s in sections if s.key == section), sections[0])

    listed_sorting = active_section.sorting if active_section is not None else filters.sorting
    listed_pub = (
        list(active_section.publish_statuses)
        if active_section is not None and active_section.publish_statuses
        else filters.publish_statuses
    )
    listed_types = (
        list(active_section.types)
        if active_section is not None and active_section.types
        else filters.types
    )

    page_data = await list_catalog_releases(
        genres=filters.genres,
        types=listed_types,
        seasons=filters.seasons,
        year_from=filters.year_from,
        year_to=filters.year_to,
        search=filters.query or None,
        sorting=listed_sorting,
        age_ratings=filters.age_ratings,
        publish_statuses=listed_pub,
        production_statuses=filters.production_statuses,
        page=page,
        limit=_CATALOG_LIMIT,
    )
    items = [_to_card(r) for r in page_data.items]
    in_library = await _anime_library_aliases_for(user)
    genre_links = {
        g.id: (
            _catalog_href(filters, drop_genre=g.id)
            if g.id in filters.genres
            else _catalog_href(filters, add_genre=g.id)
        )
        for g in refs.genres
    }
    section_extra = (
        f"section={active_section.key}"
        if active_section is not None and active_section.key != _DEFAULT_ANIME_SECTION
        else ""
    )
    base_cards_query = _catalog_href(filters).partition("?")[2]
    # Strip kind=anime from /anime/cards query string since /anime/cards is anime-only
    cards_parts = [p for p in base_cards_query.split("&") if p and p != "kind=anime"]
    if editorial and section_extra:
        cards_parts.append(section_extra)
    cards_query = "&".join(cards_parts)
    if page_data.has_next_page:
        if editorial and section_extra:
            next_href: str | None = f"/catalog?kind=anime&{section_extra}&page={page_data.page + 1}"
        else:
            next_href = _catalog_href(filters, page=page_data.page + 1)
    else:
        next_href = None
    years_desc = sorted(refs.years, reverse=True)

    return templates.TemplateResponse(
        request,
        "anime/catalog.html",
        {
            "active_nav": "library",
            "active_tab": "catalog",
            "catalog_kind": "anime",
            "library_count": library_count,
            "items": items,
            "in_library": in_library,
            "page": page_data.page,
            "total": page_data.total,
            "total_pages": page_data.total_pages,
            "has_next_page": page_data.has_next_page,
            "next_href": next_href,
            "cards_query": cards_query,
            "refs": refs,
            "years_desc": years_desc,
            "filters": filters,
            "editorial": editorial,
            "sections": sections,
            "section": active_section,
            "listed_sorting": listed_sorting,
            "criteria_chips": _build_criteria_chips(filters, refs),
            "genre_links": genre_links,
            "random_empty": random_empty,
        },
    )


@router.get("")
async def anime_catalog(request: Request) -> RedirectResponse:
    """Redirect legacy /anime catalog entry into the unified /catalog?kind=anime."""
    rest = [(k, v) for k, v in request.query_params.multi_items() if k != "kind"]
    qs = urlencode([("kind", "anime"), *rest])
    return RedirectResponse(f"/catalog?{qs}", status_code=302)


@router.get("/cards")
async def anime_catalog_cards(
    request: Request,
    user: Annotated[User | None, Depends(get_current_user)],
    query: str | None = None,
    sorting: str | None = None,
    section: str | None = None,
    genres: Annotated[list[int] | None, Query()] = None,
    types: Annotated[list[str] | None, Query()] = None,
    seasons: Annotated[list[str] | None, Query()] = None,
    age_ratings: Annotated[list[str] | None, Query()] = None,
    publish_statuses: Annotated[list[str] | None, Query()] = None,
    production_statuses: Annotated[list[str] | None, Query()] = None,
    year_from: str | None = None,
    year_to: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
) -> HTMLResponse:
    refs = await get_catalog_references()
    filters = _normalize_filters(
        refs,
        query=query,
        sorting=sorting,
        genres=genres,
        types=types,
        seasons=seasons,
        age_ratings=age_ratings,
        publish_statuses=publish_statuses,
        production_statuses=production_statuses,
        year_from=year_from,
        year_to=year_to,
    )
    active_section: AnimeCatalogSection | None = None
    if not filters.has_active_criteria and section:
        sections = _anime_sections_for(refs)
        active_section = next((s for s in sections if s.key == section), None)

    listed_sorting = active_section.sorting if active_section is not None else filters.sorting
    listed_pub = (
        list(active_section.publish_statuses)
        if active_section is not None and active_section.publish_statuses
        else filters.publish_statuses
    )
    listed_types = (
        list(active_section.types)
        if active_section is not None and active_section.types
        else filters.types
    )

    page_data = await list_catalog_releases(
        genres=filters.genres,
        types=listed_types,
        seasons=filters.seasons,
        year_from=filters.year_from,
        year_to=filters.year_to,
        search=filters.query or None,
        sorting=listed_sorting,
        age_ratings=filters.age_ratings,
        publish_statuses=listed_pub,
        production_statuses=filters.production_statuses,
        page=page,
        limit=_CATALOG_LIMIT,
    )
    items = [_to_card(r) for r in page_data.items]
    in_library = await _anime_library_aliases_for(user)
    response = templates.TemplateResponse(
        request,
        "anime/_catalog_cards.html",
        {"items": items, "in_library": in_library},
    )
    if page_data.has_next_page:
        response.headers["X-Next-Page"] = str(page_data.page + 1)
    return response


@router.get("/random")
async def anime_random() -> RedirectResponse:
    release = await pick_random_release()
    if release is None:
        return RedirectResponse("/anime?random_empty=1", status_code=303)
    return RedirectResponse(f"/anime/{release.alias}", status_code=303)


_ALLOWED_HLS_BASE_HOSTS = ("libria.fun",)
_HLS_MAX_REDIRECTS = 3
_HLS_MAX_PLAYLIST_BYTES = 2 * 1024 * 1024
_HLS_CHUNK_SIZE = 65_536
_HLS_URI_ATTR_RE = re.compile(r'URI="([^"]+)"')


def build_hls_proxy_http_client() -> httpx.AsyncClient:
    """Pooled HTTP client used by /anime/hls/proxy to reuse TLS sessions to AniLiberty CDN."""
    return httpx.AsyncClient(
        limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
        timeout=httpx.Timeout(connect=10.0, read=25.0, write=15.0, pool=10.0),
    )


def _allowed_hls_hosts() -> tuple[str, ...]:
    origin_host = (urlsplit(anime_site_origin()).hostname or "").lower()
    if origin_host and origin_host not in _ALLOWED_HLS_BASE_HOSTS:
        return (*_ALLOWED_HLS_BASE_HOSTS, origin_host)
    return _ALLOWED_HLS_BASE_HOSTS


def _is_allowed_hls_url(url: str) -> bool:
    """Strict allowlist for AniLiberty HLS CDN hosts (HTTPS only, no credentials/ports)."""
    parsed = urlsplit(url)
    if parsed.scheme != "https":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.port not in (None, 443):
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return any(
        host == allowed or host.endswith(f".{allowed}") for allowed in _allowed_hls_hosts()
    )


def _sign_hls_proxy_url(url: str) -> str:
    key = get_settings().session_secret_key.encode()
    return hmac.new(key, f"hls-proxy:{url}".encode(), hashlib.sha256).hexdigest()[:32]


def _verify_hls_proxy_sig(url: str, sig: str) -> bool:
    if not sig:
        return False
    return hmac.compare_digest(_sign_hls_proxy_url(url), sig)


def _hls_proxy_href(url: str) -> str:
    return f"/anime/hls/proxy?url={quote(url, safe='')}&sig={_sign_hls_proxy_url(url)}"


def _rewrite_m3u8(text: str, base_url: str) -> str:
    """Rewrite playlist segment/key/map URIs to signed same-origin proxy URLs."""

    def _replace_attr_uri(match: re.Match[str]) -> str:
        resolved = urljoin(base_url, match.group(1))
        if not _is_allowed_hls_url(resolved):
            return match.group(0)
        return f'URI="{_hls_proxy_href(resolved)}"'

    out: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            out.append(raw_line)
            continue
        if line.startswith("#"):
            out.append(_HLS_URI_ATTR_RE.sub(_replace_attr_uri, raw_line))
            continue
        resolved = urljoin(base_url, line)
        if not _is_allowed_hls_url(resolved):
            raise HTTPException(status_code=502, detail="Недопустимый адрес сегмента в плейлисте")
        out.append(_hls_proxy_href(resolved))
    return "\n".join(out) + "\n"


async def _open_hls_upstream(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
) -> tuple[httpx.Response, str]:
    current = url
    for _ in range(_HLS_MAX_REDIRECTS + 1):
        if not _is_allowed_hls_url(current):
            raise HTTPException(status_code=502, detail="Недопустимый адрес HLS-потока")
        try:
            req = client.build_request("GET", current, headers=headers)
            resp = await client.send(req, stream=True, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail="Не удалось загрузить HLS-поток") from exc
        if resp.status_code in {301, 302, 303, 307, 308}:
            location = resp.headers.get("location")
            await resp.aclose()
            if not location:
                raise HTTPException(status_code=502, detail="Не удалось загрузить HLS-поток")
            current = urljoin(current, location)
            continue
        if resp.status_code >= 400:
            await resp.aclose()
            raise HTTPException(status_code=502, detail="Не удалось загрузить HLS-поток")
        return resp, current
    raise HTTPException(status_code=502, detail="Слишком много перенаправлений HLS-потока")


@router.get("/hls/proxy")
async def anime_hls_proxy(
    request: Request,
    url: Annotated[str, Query()],
    sig: Annotated[str, Query()] = "",
) -> Response:
    """Signed same-origin streaming proxy for AniLiberty HLS playlists and .ts segments.

    Visitors whose ISP stalls/blocks direct connections to Cloudflare/Hetzner
    (cache.libria.fun / cache-cloud*.libria.fun) fall back to this route automatically.
    Protected by both a strict HTTPS *.libria.fun allowlist (checked on every redirect
    hop) and an HMAC signature minted only by our own manifest endpoints.
    """
    if not _is_allowed_hls_url(url):
        raise HTTPException(status_code=400, detail="Недопустимый адрес HLS-потока")
    if not _verify_hls_proxy_sig(url, sig):
        raise HTTPException(status_code=403, detail="Недействительная подпись HLS-потока")

    pooled_client: httpx.AsyncClient | None = getattr(request.app.state, "hls_http_client", None)
    owns_client = pooled_client is None or pooled_client.is_closed
    client = build_hls_proxy_http_client() if owns_client else pooled_client
    assert client is not None

    is_playlist_url = urlsplit(url).path.lower().endswith(".m3u8")
    upstream_headers: dict[str, str] = {}
    if not is_playlist_url:
        upstream_headers["Accept-Encoding"] = "identity"
        range_header = request.headers.get("range")
        if range_header:
            upstream_headers["Range"] = range_header

    try:
        upstream, final_url = await _open_hls_upstream(client, url, upstream_headers)
    except BaseException:
        if owns_client:
            await client.aclose()
        raise

    raw_ct = upstream.headers.get("content-type", "")
    ct_lower = raw_ct.split(";", 1)[0].strip().lower()
    is_playlist = is_playlist_url or "mpegurl" in ct_lower

    if is_playlist:
        try:
            chunks: list[bytes] = []
            total = 0
            async for chunk in upstream.aiter_bytes(chunk_size=_HLS_CHUNK_SIZE):
                total += len(chunk)
                if total > _HLS_MAX_PLAYLIST_BYTES:
                    raise HTTPException(status_code=502, detail="Плейлист HLS слишком большой")
                chunks.append(chunk)
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=502, detail="Не удалось загрузить плейлист HLS"
            ) from exc
        finally:
            await upstream.aclose()
            if owns_client:
                await client.aclose()
        rewritten = _rewrite_m3u8(b"".join(chunks).decode("utf-8", errors="replace"), final_url)
        return Response(
            content=rewritten,
            media_type="application/vnd.apple.mpegurl",
            headers={"Cache-Control": "private, max-age=30", "X-Accel-Buffering": "no"},
        )

    out_headers: dict[str, str] = {
        "Cache-Control": "private, max-age=300",
        "X-Accel-Buffering": "no",
    }
    for header_name in ("content-length", "content-range", "accept-ranges"):
        val = upstream.headers.get(header_name)
        if val:
            out_headers[header_name] = val

    async def _stream_body() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=_HLS_CHUNK_SIZE):
                yield chunk
        finally:
            await upstream.aclose()
            if owns_client:
                await client.aclose()

    return StreamingResponse(
        _stream_body(),
        status_code=upstream.status_code,
        media_type=ct_lower or "video/mp2t",
        headers=out_headers,
    )


@router.get("/schedule")
async def anime_schedule(
    request: Request,
    user: Annotated[User | None, Depends(get_current_user)],
) -> HTMLResponse:
    schedule_now, schedule_week = await asyncio.gather(
        get_schedule_now(),
        get_schedule_week(),
    )
    tz = user_timezone(user.timezone if user else None)
    today_num = local_today(tz).isoweekday()

    by_day: dict[int, list[ScheduleCard]] = {num: [] for num, _, _ in _WEEKDAYS}
    for item in schedule_week:
        day_val = item.release.publish_day.value if item.release.publish_day else None
        if day_val in by_day:
            by_day[day_val].append(_to_schedule_card(item))

    week_groups = [
        ScheduleDayGroup(
            day_num=num,
            label=label,
            short_label=short_label,
            items=by_day[num],
            is_today=(num == today_num),
        )
        for num, label, short_label in _WEEKDAYS
    ]
    now_tabs = [
        ("today", "Сегодня", [_to_schedule_card(i) for i in schedule_now.today]),
        ("tomorrow", "Завтра", [_to_schedule_card(i) for i in schedule_now.tomorrow]),
        ("yesterday", "Вчера", [_to_schedule_card(i) for i in schedule_now.yesterday]),
    ]
    ambient_cover = next(
        (
            sc.card.cover_url
            for _, _, group_items in now_tabs
            for sc in group_items
            if sc.card.cover_url
        ),
        next(
            (sc.card.cover_url for g in week_groups for sc in g.items if sc.card.cover_url),
            None,
        ),
    )

    return templates.TemplateResponse(
        request,
        "anime/schedule.html",
        {
            "active_nav": "library",
            "active_tab": "schedule",
            "now_tabs": now_tabs,
            "week_groups": week_groups,
            "today_num": today_num,
            "ambient_cover": ambient_cover,
        },
    )


def _format_ordinal(ordinal: int | float) -> str:
    if isinstance(ordinal, float) and ordinal.is_integer():
        return str(int(ordinal))
    return str(ordinal)


def _format_duration(seconds: int) -> str:
    if seconds <= 0:
        return ""
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _pick_current_episode(episodes: list[Episode], requested: str | None) -> Episode | None:
    if not episodes:
        return None
    if requested:
        needle = requested.strip()
        for ep in episodes:
            if ep.id == needle or _format_ordinal(ep.ordinal) == needle:
                return ep
    return episodes[0]


def _build_episode_items(
    alias: str,
    episodes: list[Episode],
    current_id: str | None,
    progress_by_episode: dict[str, AnimeEpisodeProgress] | None = None,
) -> list[EpisodeViewItem]:
    progress_map = progress_by_episode or {}
    items: list[EpisodeViewItem] = []
    for ep in episodes:
        ordinal_label = _format_ordinal(ep.ordinal)
        sources = tuple(episode_hls_sources(ep))
        hls_payload = [{"label": label, "url": url} for label, url in sources]
        prog = progress_map.get(ep.id)
        items.append(
            EpisodeViewItem(
                id=ep.id,
                ordinal_label=ordinal_label,
                name=ep.name or ep.name_english,
                duration_seconds=ep.duration,
                duration_label=_format_duration(ep.duration),
                preview_url=poster_url(ep.preview),
                hls_sources=sources,
                hls_sources_json=json.dumps(hls_payload, ensure_ascii=False),
                master_hls_url=(
                    f"/anime/{alias}/episodes/{ep.id}/master.m3u8" if sources else None
                ),
                opening_start=ep.opening.start if ep.opening else None,
                opening_stop=ep.opening.stop if ep.opening else None,
                ending_start=ep.ending.start if ep.ending else None,
                ending_stop=ep.ending.stop if ep.ending else None,
                href=f"/anime/{alias}?episode={ordinal_label}",
                is_current=(ep.id == current_id),
                saved_position=prog.position_seconds if prog else 0,
                is_watched=prog.is_watched if prog else False,
                progress_percent=prog.progress_percent if prog else 0,
            )
        )
    return items


_EXPLICIT_SEASON_RE = re.compile(
    r"(?:(?P<num>\d+)\s*(?:-?[яйео]?[йе]?\s*)?сезон|season\s*(?P<en>\d+)|\s+(?P<tail>[2-9]|1[0-9])$)",
    re.IGNORECASE,
)


def _season_label_for_entry(
    name: str,
    type_value: str | None,
    type_desc: str | None,
    tv_index: int,
    movie_index: int,
) -> str:
    kind = (type_value or "").upper()
    if kind == "MOVIE":
        return f"Фильм {movie_index}" if movie_index > 1 else "Фильм"
    if kind in {"OVA", "ONA", "SPECIAL", "OAD", "WEB"}:
        return type_desc or kind
    match = _EXPLICIT_SEASON_RE.search(name.strip())
    if match:
        num = match.group("num") or match.group("en") or match.group("tail")
        if num:
            return f"{int(num)} сезон"
    return f"{tv_index} сезон"


def _build_franchise_groups(
    franchises: list[Franchise], current_release_id: int
) -> list[FranchiseGroupView]:
    groups: list[FranchiseGroupView] = []
    for franchise in franchises:
        entries = sorted(franchise.franchise_releases, key=lambda fr: fr.sort_order)
        if not entries:
            continue
        if franchise.first_year and franchise.last_year:
            years_label = (
                str(franchise.first_year)
                if franchise.first_year == franchise.last_year
                else f"{franchise.first_year}–{franchise.last_year}"
            )
        elif franchise.first_year or franchise.last_year:
            years_label = str(franchise.first_year or franchise.last_year)
        else:
            years_label = None
        items: list[FranchiseEntryItem] = []
        tv_count = 0
        movie_count = 0
        for entry in entries:
            type_val = entry.release.type.value if entry.release.type else None
            type_desc = entry.release.type.description if entry.release.type else None
            if (type_val or "").upper() == "MOVIE":
                movie_count += 1
            elif (type_val or "").upper() not in {"OVA", "ONA", "SPECIAL", "OAD", "WEB"}:
                tv_count += 1
            season_label = _season_label_for_entry(
                entry.release.name.main,
                type_val,
                type_desc,
                max(1, tv_count),
                max(1, movie_count),
            )
            items.append(
                FranchiseEntryItem(
                    alias=entry.release.alias,
                    name=entry.release.name.main,
                    season_label=season_label,
                    cover_url=poster_url(entry.release.poster),
                    year=entry.release.year,
                    type_label=type_desc,
                    episodes_total=entry.release.episodes_total,
                    sort_order=entry.sort_order,
                    is_current=(entry.release.id == current_release_id),
                )
            )
        groups.append(
            FranchiseGroupView(
                name=franchise.name,
                years_label=years_label,
                total_duration=franchise.total_duration,
                items=items,
            )
        )
    return groups


def _group_members(release: Release) -> list[TeamRoleGroup]:
    by_role: dict[str, list[str]] = {}
    for member in release.members:
        role_label = (
            (member.role.description or member.role.value) if member.role else "Участники"
        )
        names = by_role.setdefault(role_label, [])
        if member.nickname not in names:
            names.append(member.nickname)
    return [TeamRoleGroup(role=role, members=names) for role, names in by_role.items()]


_HLS_VARIANT_META: dict[str, tuple[int, str]] = {
    "1080p": (4_500_000, "1920x1080"),
    "720p": (2_400_000, "1280x720"),
    "480p": (1_100_000, "854x480"),
}


def _build_master_m3u8(sources: list[tuple[str, str]], *, proxy: bool = False) -> str:
    """Build a minimal RFC 8216 master playlist uniting AniLiberty's per-quality streams."""
    lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
    for label, url in sources:
        bandwidth, resolution = _HLS_VARIANT_META.get(label, (2_000_000, "1280x720"))
        lines.append(
            f'#EXT-X-STREAM-INF:BANDWIDTH={bandwidth},RESOLUTION={resolution},NAME="{label}"'
        )
        lines.append(_hls_proxy_href(url) if proxy and _is_allowed_hls_url(url) else url)
    return "\n".join(lines) + "\n"


@router.get("/{alias}/episodes/{episode_id}/master.m3u8")
async def anime_episode_master_playlist(
    alias: str,
    episode_id: str,
    proxy: bool = False,
) -> Response:
    """Virtual master HLS manifest enabling ABR ('Авто') in both hls.js and Safari."""
    episode = await get_episode(episode_id)
    if episode.release is not None and episode.release.alias != alias:
        raise HTTPException(status_code=404, detail="Серия не найдена")
    sources = episode_hls_sources(episode)
    if not sources:
        raise HTTPException(status_code=404, detail="HLS-потоки для серии недоступны")
    return Response(
        content=_build_master_m3u8(sources, proxy=proxy),
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-store"},
    )


@router.post("/{alias}/library")
async def add_anime_to_library(
    alias: str,
    user: Annotated[User, Depends(require_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    """Add an anime release to the signed-in visitor's personal library."""
    entry = await set_anime_in_library(conn, user.id, alias, in_library=True)
    return JSONResponse({"release_alias": entry.release_alias, "in_library": entry.in_library})


@router.delete("/{alias}/library")
async def remove_anime_from_library(
    alias: str,
    user: Annotated[User, Depends(require_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    """Remove an anime release from the personal library without erasing watch progress."""
    entry = await set_anime_in_library(conn, user.id, alias, in_library=False)
    return JSONResponse({"release_alias": entry.release_alias, "in_library": entry.in_library})


@router.get("/{alias}/lamp")
async def anime_lamp(
    request: Request,
    alias: str,
    user: Annotated[User | None, Depends(get_current_user)],
) -> HTMLResponse:
    """Catalog Lamp fragment for an anime release (matching /titles & /manga lamp)."""
    release = await get_release(alias)
    in_library = await _anime_library_aliases_for(user)
    return templates.TemplateResponse(
        request,
        "anime/_title_lamp.html",
        {
            "release": release,
            "cover_url": poster_url(release.poster),
            "in_library": in_library,
        },
    )


_ANIME_WATCH_MIN_SECONDS = 15


def _anime_episode_event_id(alias: str, episode_id: str, user: User) -> str:
    """Deterministic per-episode, per-user-local-day id so repeated 10s progress ticks
    record at most one episode_watch event for the same episode on the same day."""
    today_iso = local_today(user_timezone(user.timezone)).isoformat()
    return f"ep:{alias}:{episode_id}:{today_iso}"


@router.post("/{alias}/progress")
async def save_anime_progress(
    alias: str,
    payload: _ProgressPayload,
    user: Annotated[User, Depends(require_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    """Save the signed-in visitor's playback position for an episode (fetch or sendBeacon)."""
    entry = await upsert_progress(
        conn,
        user_id=user.id,
        release_alias=alias,
        episode_id=payload.episode_id,
        episode_ordinal=payload.episode_ordinal,
        position_seconds=payload.position_seconds,
        duration_seconds=payload.duration_seconds,
        is_watched=payload.is_watched,
    )
    if (entry.is_watched or entry.position_seconds >= _ANIME_WATCH_MIN_SECONDS) and hasattr(
        conn, "execute"
    ):
        await record_episode_watch(
            conn,
            user.id,
            alias,
            entry.episode_ordinal,
            event_id=_anime_episode_event_id(alias, entry.episode_id, user),
        )
    return JSONResponse(
        {
            "episode_id": entry.episode_id,
            "position_seconds": entry.position_seconds,
            "duration_seconds": entry.duration_seconds,
            "is_watched": entry.is_watched,
            "progress_percent": entry.progress_percent,
        }
    )


@router.post("/{alias}/episodes/{episode_id}/watched")
async def toggle_anime_episode_watched(
    alias: str,
    episode_id: str,
    payload: _WatchedPayload,
    user: Annotated[User, Depends(require_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    """Explicitly mark or unmark an episode as watched."""
    entry = await set_episode_watched(
        conn,
        user_id=user.id,
        release_alias=alias,
        episode_id=episode_id,
        episode_ordinal=payload.episode_ordinal,
        watched=payload.watched,
        duration_seconds=payload.duration_seconds,
    )
    if entry.is_watched and hasattr(conn, "execute"):
        await record_episode_watch(
            conn,
            user.id,
            alias,
            entry.episode_ordinal,
            event_id=_anime_episode_event_id(alias, entry.episode_id, user),
        )
    return JSONResponse(
        {
            "episode_id": entry.episode_id,
            "is_watched": entry.is_watched,
            "progress_percent": entry.progress_percent,
        }
    )


@router.get("/{alias}/relations")
async def get_anime_relations_route(alias: str) -> JSONResponse:
    """Resolve related Manga & Ranobe titles for an anime release (async, cached)."""
    release = await get_release(alias)
    related = await resolve_anime_relations(release)
    return JSONResponse(
        related.to_dict(),
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/{alias}/comments")
async def get_anime_comments_route(
    alias: str,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
    scope: Literal["episode", "release"] = "episode",
    episode_id: str = "",
    sort: Literal["popular", "newest", "oldest"] = "popular",
) -> JSONResponse:
    """List threaded comments for an anime release or a specific episode."""
    clean_ep = episode_id.strip()
    if scope == "episode" and not clean_ep:
        raise HTTPException(status_code=400, detail="Укажите episode_id для комментариев к серии")
    target_episode_id = clean_ep if scope == "episode" else ""
    viewer_id = user.id if user is not None else None
    comments = await list_anime_comments(
        conn, alias, target_episode_id, viewer_user_id=viewer_id
    )
    release_count = await count_anime_comments(conn, alias, "")
    episode_count = await count_anime_comments(conn, alias, clean_ep) if clean_ep else 0

    reaction_counts: dict[int, dict[str, int]] = {}
    viewer_reactions: dict[int, int] = {}
    if hasattr(conn, "execute"):
        reaction_counts = await count_reactions_for_anime_target(conn, alias, target_episode_id)
        if viewer_id is not None:
            viewer_reactions = await user_reactions_for_anime_target(
                conn, viewer_id, alias, target_episode_id
            )

    sorted_comments = _sort_top_level_comments(
        comments, sort=sort, reaction_counts=reaction_counts
    )
    return JSONResponse(
        {
            "scope": scope,
            "sort": sort,
            "episode_id": target_episode_id,
            "release_count": release_count,
            "episode_count": episode_count,
            "comments": [
                _serialize_anime_comment(
                    c,
                    viewer_user_id=viewer_id,
                    reaction_counts=reaction_counts,
                    viewer_reactions=viewer_reactions,
                )
                for c in sorted_comments
            ],
        }
    )


@router.post("/{alias}/comments/{comment_id}/reaction")
async def react_anime_comment_route(
    request: Request,
    alias: str,
    comment_id: int,
    payload: _CommentReactionPayload,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    """Toggle like (+1) or dislike (-1) on an anime comment (YouTube-style)."""
    if user is None:
        if getattr(request.state, "active_ban", None) is not None:
            raise HTTPException(status_code=403, detail="Аккаунт заблокирован")
        raise HTTPException(status_code=401, detail="Войдите, чтобы оценивать комментарии")
    try:
        mine = await toggle_anime_comment_reaction(
            conn, user_id=user.id, comment_id=comment_id, value=payload.value
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    counts = await count_reactions_for_anime_comment(conn, comment_id)
    return JSONResponse(
        {
            "comment_id": comment_id,
            "likes": counts["like"],
            "dislikes": counts["dislike"],
            "my_reaction": mine,
        }
    )


@router.post("/{alias}/comments", status_code=201)
async def create_anime_comment_route(
    request: Request,
    alias: str,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
    scope: Annotated[Literal["episode", "release"], Form()] = "episode",
    episode_id: Annotated[str, Form(max_length=128)] = "",
    body: Annotated[str, Form(max_length=4000)] = "",
    parent_comment_id: Annotated[str, Form(max_length=32)] = "",
    attachment: Annotated[UploadFile | None, File()] = None,
) -> JSONResponse:
    """Post a new comment or reply on an anime release or episode."""
    author = _require_comment_author(request, user)
    clean_ep = episode_id.strip()
    if scope == "episode" and not clean_ep:
        raise HTTPException(status_code=400, detail="Укажите episode_id для комментариев к серии")
    target_episode_id = clean_ep if scope == "episode" else ""

    parsed_parent: int | None = None
    if parent_comment_id.strip():
        try:
            parsed_parent = int(parent_comment_id.strip())
        except ValueError:
            raise HTTPException(status_code=400, detail="Некорректный parent_comment_id") from None

    attachment_path: str | None = None
    attachment_kind: str | None = None
    if attachment is not None and attachment.filename:
        try:
            attachment_path, attachment_kind = await save_comment_attachment(attachment)
        except CommentAttachmentError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    try:
        created = await create_anime_comment(
            conn,
            user_id=author.id,
            release_alias=alias,
            episode_id=target_episode_id,
            body=body,
            parent_comment_id=parsed_parent,
            attachment_path=attachment_path,
            attachment_kind=attachment_kind,
        )
    except ValueError as exc:
        if attachment_path:
            remove_comment_attachment(attachment_path)
        raise HTTPException(status_code=400, detail=str(exc)) from None

    return JSONResponse(
        _serialize_anime_comment(created, viewer_user_id=author.id),
        status_code=201,
    )


@router.patch("/{alias}/comments/{comment_id}")
async def edit_anime_comment_route(
    request: Request,
    alias: str,
    comment_id: int,
    payload: _CommentEditPayload,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    """Owner-only edit of an anime comment."""
    author = _require_comment_author(request, user)
    try:
        updated = await edit_anime_comment(
            conn, comment_id=comment_id, user_id=author.id, body=payload.body
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return JSONResponse(_serialize_anime_comment(updated, viewer_user_id=author.id))


@router.delete("/{alias}/comments/{comment_id}")
async def delete_anime_comment_route(
    request: Request,
    alias: str,
    comment_id: int,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    """Owner-only soft delete of an anime comment."""
    author = _require_comment_author(request, user)
    try:
        removed_attachment = await delete_anime_comment(
            conn, comment_id=comment_id, user_id=author.id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    if removed_attachment:
        remove_comment_attachment(removed_attachment)
    return JSONResponse({"id": comment_id, "is_deleted": True})


@router.get("/{alias}")
async def anime_release_page(
    request: Request,
    alias: str,
    user: Annotated[User | None, Depends(get_current_user)],
    episode: str | None = None,
) -> HTMLResponse:
    release = await get_release(alias)
    franchises_raw = await get_release_franchises(release)

    progress_rows: list[AnimeEpisodeProgress] = []
    in_library = False
    if user is not None:
        async with connection() as conn:
            progress_rows = await list_release_progress(conn, user.id, release.alias)
            if hasattr(conn, "execute"):
                lib_entry = await get_anime_library_entry(conn, user.id, release.alias)
                in_library = bool(lib_entry is not None and lib_entry.in_library)
    progress_by_episode = {row.episode_id: row for row in progress_rows}

    sorted_episodes = sorted(release.episodes, key=lambda ep: (ep.sort_order, ep.ordinal))
    requested_episode = episode or (progress_rows[0].episode_id if progress_rows else None)
    selected = _pick_current_episode(sorted_episodes, requested_episode)
    episodes = _build_episode_items(
        release.alias,
        sorted_episodes,
        selected.id if selected else None,
        progress_by_episode,
    )

    current_episode: EpisodeViewItem | None = None
    prev_episode: EpisodeViewItem | None = None
    next_episode: EpisodeViewItem | None = None
    for idx, item in enumerate(episodes):
        if item.is_current:
            current_episode = item
            if idx > 0:
                prev_episode = episodes[idx - 1]
            if idx + 1 < len(episodes):
                next_episode = episodes[idx + 1]
            break

    cover_url = poster_url(release.poster)
    bg_cover = next(
        (url for bg in release.background_covers if (url := poster_url(bg))),
        cover_url,
    )
    franchises = _build_franchise_groups(franchises_raw, release.id)
    team_groups = _group_members(release)
    watched_count = sum(1 for item in episodes if item.is_watched)

    return templates.TemplateResponse(
        request,
        "anime/release.html",
        {
            "active_nav": "library",
            "strip_back_href": "/catalog?kind=anime",
            "release": release,
            "cover_url": cover_url,
            "ambient_cover": bg_cover,
            "episodes": episodes,
            "current_episode": current_episode,
            "prev_episode": prev_episode,
            "next_episode": next_episode,
            "franchises": franchises,
            "team_groups": team_groups,
            "watched_count": watched_count,
            "in_library": in_library,
            "explicit_episode": bool(episode),
        },
    )
