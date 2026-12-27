"""Anime section routes (wave 42, PR 372): catalog, search/filters, random, schedule."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode

from aniliberty import Release, ScheduledRelease
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.auth.dependencies import get_current_user
from app.db.users import User
from app.services.anime import (
    CatalogReferences,
    get_catalog_references,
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
