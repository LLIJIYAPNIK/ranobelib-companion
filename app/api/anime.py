"""Anime section routes (wave 42, PR 372): catalog, search/filters, random, schedule."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Annotated, Literal
from urllib.parse import urlencode

from aniliberty import Episode, Franchise, Release, ScheduledRelease
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from app.auth.dependencies import get_current_user, require_current_user
from app.comment_attachment import (
    CommentAttachmentError,
    remove_comment_attachment,
    save_comment_attachment,
)
from app.db.anime_comments import (
    AnimeComment,
    count_anime_comments,
    create_anime_comment,
    delete_anime_comment,
    edit_anime_comment,
    list_anime_comments,
)
from app.db.anime_progress import (
    AnimeEpisodeProgress,
    list_release_progress,
    set_episode_watched,
    upsert_progress,
)
from app.db.connection import connection, get_connection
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
from app.templating import templates
from app.timezones import local_today, user_timezone

router = APIRouter(prefix="/anime")

_CATALOG_LIMIT = 24
_DEFAULT_SORTING = "FRESH_AT_DESC"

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


def _serialize_anime_comment(
    comment: AnimeComment, *, viewer_user_id: int | None
) -> dict[str, object]:
    is_owner = viewer_user_id is not None and comment.user_id == viewer_user_id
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
        "replies": [
            _serialize_anime_comment(reply, viewer_user_id=viewer_user_id)
            for reply in comment.replies
        ],
    }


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
    return f"/anime?{qs}" if qs else "/anime"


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


@router.get("")
async def anime_catalog(
    request: Request,
    query: str | None = None,
    sorting: str | None = None,
    genres: Annotated[list[int] | None, Query()] = None,
    types: Annotated[list[str] | None, Query()] = None,
    seasons: Annotated[list[str] | None, Query()] = None,
    age_ratings: Annotated[list[str] | None, Query()] = None,
    publish_statuses: Annotated[list[str] | None, Query()] = None,
    production_statuses: Annotated[list[str] | None, Query()] = None,
    year_from: str | None = None,
    year_to: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    random_empty: bool = False,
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
    page_data = await list_catalog_releases(
        genres=filters.genres,
        types=filters.types,
        seasons=filters.seasons,
        year_from=filters.year_from,
        year_to=filters.year_to,
        search=filters.query or None,
        sorting=filters.sorting,
        age_ratings=filters.age_ratings,
        publish_statuses=filters.publish_statuses,
        production_statuses=filters.production_statuses,
        page=page,
        limit=_CATALOG_LIMIT,
    )
    items = [_to_card(r) for r in page_data.items]
    genre_links = {
        g.id: (
            _catalog_href(filters, drop_genre=g.id)
            if g.id in filters.genres
            else _catalog_href(filters, add_genre=g.id)
        )
        for g in refs.genres
    }
    next_href = (
        _catalog_href(filters, page=page_data.page + 1) if page_data.has_next_page else None
    )
    cards_query = _catalog_href(filters).partition("?")[2]
    years_desc = sorted(refs.years, reverse=True)

    return templates.TemplateResponse(
        request,
        "anime/catalog.html",
        {
            "active_nav": "anime",
            "active_tab": "catalog",
            "items": items,
            "page": page_data.page,
            "total": page_data.total,
            "total_pages": page_data.total_pages,
            "has_next_page": page_data.has_next_page,
            "next_href": next_href,
            "cards_query": cards_query,
            "refs": refs,
            "years_desc": years_desc,
            "filters": filters,
            "criteria_chips": _build_criteria_chips(filters, refs),
            "genre_links": genre_links,
            "random_empty": random_empty,
        },
    )


@router.get("/cards")
async def anime_catalog_cards(
    request: Request,
    query: str | None = None,
    sorting: str | None = None,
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
    page_data = await list_catalog_releases(
        genres=filters.genres,
        types=filters.types,
        seasons=filters.seasons,
        year_from=filters.year_from,
        year_to=filters.year_to,
        search=filters.query or None,
        sorting=filters.sorting,
        age_ratings=filters.age_ratings,
        publish_statuses=filters.publish_statuses,
        production_statuses=filters.production_statuses,
        page=page,
        limit=_CATALOG_LIMIT,
    )
    items = [_to_card(r) for r in page_data.items]
    response = templates.TemplateResponse(
        request,
        "anime/_catalog_cards.html",
        {"items": items},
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
            "active_nav": "anime",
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
        groups.append(
            FranchiseGroupView(
                name=franchise.name,
                years_label=years_label,
                total_duration=franchise.total_duration,
                items=[
                    FranchiseEntryItem(
                        alias=entry.release.alias,
                        name=entry.release.name.main,
                        cover_url=poster_url(entry.release.poster),
                        year=entry.release.year,
                        type_label=(
                            entry.release.type.description if entry.release.type else None
                        ),
                        episodes_total=entry.release.episodes_total,
                        sort_order=entry.sort_order,
                        is_current=(entry.release.id == current_release_id),
                    )
                    for entry in entries
                ],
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


def _build_master_m3u8(sources: list[tuple[str, str]]) -> str:
    """Build a minimal RFC 8216 master playlist uniting AniLiberty's per-quality streams."""
    lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
    for label, url in sources:
        bandwidth, resolution = _HLS_VARIANT_META.get(label, (2_000_000, "1280x720"))
        lines.append(
            f'#EXT-X-STREAM-INF:BANDWIDTH={bandwidth},RESOLUTION={resolution},NAME="{label}"'
        )
        lines.append(url)
    return "\n".join(lines) + "\n"


@router.get("/{alias}/episodes/{episode_id}/master.m3u8")
async def anime_episode_master_playlist(alias: str, episode_id: str) -> Response:
    """Virtual master HLS manifest enabling ABR ('Авто') in both hls.js and Safari."""
    episode = await get_episode(episode_id)
    if episode.release is not None and episode.release.alias != alias:
        raise HTTPException(status_code=404, detail="Серия не найдена")
    sources = episode_hls_sources(episode)
    if not sources:
        raise HTTPException(status_code=404, detail="HLS-потоки для серии недоступны")
    return Response(
        content=_build_master_m3u8(sources),
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-store"},
    )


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
    return JSONResponse(
        {
            "episode_id": entry.episode_id,
            "is_watched": entry.is_watched,
            "progress_percent": entry.progress_percent,
        }
    )


@router.get("/{alias}/comments")
async def get_anime_comments_route(
    alias: str,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
    scope: Literal["episode", "release"] = "episode",
    episode_id: str = "",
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
    return JSONResponse(
        {
            "scope": scope,
            "episode_id": target_episode_id,
            "release_count": release_count,
            "episode_count": episode_count,
            "comments": [
                _serialize_anime_comment(c, viewer_user_id=viewer_id) for c in comments
            ],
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
    if user is not None:
        async with connection() as conn:
            progress_rows = await list_release_progress(conn, user.id, release.alias)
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
        (
            bg.preview_url or bg.src_url
            for bg in release.background_covers
            if bg.preview_url or bg.src_url
        ),
        cover_url,
    )
    franchises = _build_franchise_groups(franchises_raw, release.id)
    team_groups = _group_members(release)
    watched_count = sum(1 for item in episodes if item.is_watched)

    return templates.TemplateResponse(
        request,
        "anime/release.html",
        {
            "active_nav": "anime",
            "strip_back_href": "/anime",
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
            "explicit_episode": bool(episode),
        },
    )
