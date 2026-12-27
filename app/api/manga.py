"""Manga section routes (wave 43, PR 382): catalog, search/filters, random."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from mangalib import Title

from app.services.manga import (
    MangaCatalogReferences,
    cover_url,
    get_manga_catalog_references,
    list_manga_catalog,
    pick_random_manga,
)
from app.templating import templates

router = APIRouter(prefix="/manga")

DEFAULT_MANGA_SORT = "last_chapter_at"
SEARCH_MANGA_SORT = "views"

MANGA_SORT_OPTIONS: tuple[tuple[str, str], ...] = (
    ("last_chapter_at", "По обновлению"),
    ("views", "По просмотрам"),
    ("rate_avg", "По рейтингу"),
    ("chap_count", "По числу глав"),
    ("created_at", "По дате добавления"),
    ("name", "По названию"),
)
_VALID_SORTS = {key for key, _ in MANGA_SORT_OPTIONS}
_SORT_LABELS = dict(MANGA_SORT_OPTIONS)

MANGA_MIN_CHAPTERS_OPTIONS: tuple[int, ...] = (50, 100, 300)


@dataclass(frozen=True)
class MangaCard:
    slug_url: str
    name: str
    alt_name: str | None
    cover_url: str | None
    type_label: str | None
    status_label: str | None
    age_label: str | None
    release_year: str | None
    chapter_count: int | None
    is_ongoing: bool


@dataclass(frozen=True)
class CriteriaChip:
    label: str
    href: str


@dataclass(frozen=True)
class _NormalizedFilters:
    query: str
    sort: str
    default_sort: str
    genres: list[int]
    countries: list[int]
    statuses: list[int]
    min_chapters: int | None

    @property
    def active_filter_count(self) -> int:
        return (
            len(self.genres)
            + len(self.countries)
            + len(self.statuses)
            + (1 if self.min_chapters else 0)
        )

    @property
    def has_active_criteria(self) -> bool:
        return bool(self.query or self.active_filter_count or self.sort != self.default_sort)


def _to_card(title: Title) -> MangaCard:
    main_name = title.rus_name or title.name
    alt_name = title.eng_name if title.eng_name and title.eng_name != main_name else None
    if alt_name is None and title.name != main_name:
        alt_name = title.name
    status_label = title.status.label if title.status else None
    is_ongoing = bool(status_label and "онгоинг" in status_label.lower())
    return MangaCard(
        slug_url=title.slug_url,
        name=main_name,
        alt_name=alt_name,
        cover_url=cover_url(title),
        type_label=title.country.name if title.country else None,
        status_label=status_label,
        age_label=title.age_restriction.label if title.age_restriction else None,
        release_year=title.release_date,
        chapter_count=title.chapter_count,
        is_ongoing=is_ongoing,
    )


def _dedupe_valid(raw: list[int] | None, valid: set[int]) -> list[int]:
    if not raw:
        return []
    seen: set[int] = set()
    result: list[int] = []
    for item in raw:
        if item in valid and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _parse_min_chapters(raw: str | None) -> int | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        val = int(cleaned)
    except ValueError:
        return None
    return val if val > 0 else None


def _normalize_filters(
    refs: MangaCatalogReferences,
    *,
    query: str | None,
    sort: str | None,
    genres: list[int] | None,
    countries: list[int] | None,
    statuses: list[int] | None,
    min_chapters: str | None,
) -> _NormalizedFilters:
    cleaned_query = (query or "").strip()
    default_sort = SEARCH_MANGA_SORT if cleaned_query else DEFAULT_MANGA_SORT
    chosen_sort = sort if sort in _VALID_SORTS else default_sort
    return _NormalizedFilters(
        query=cleaned_query,
        sort=chosen_sort,
        default_sort=default_sort,
        genres=_dedupe_valid(genres, {g.id for g in refs.genres}),
        countries=_dedupe_valid(countries, {t.id for t in refs.types}),
        statuses=_dedupe_valid(statuses, {s.id for s in refs.statuses}),
        min_chapters=_parse_min_chapters(min_chapters),
    )


def _catalog_href(
    filters: _NormalizedFilters,
    *,
    drop_query: bool = False,
    drop_sort: bool = False,
    drop_genre: int | None = None,
    add_genre: int | None = None,
    drop_country: int | None = None,
    only_country: int | None = None,
    clear_countries: bool = False,
    drop_status: int | None = None,
    drop_min_chapters: bool = False,
    page: int | None = None,
) -> str:
    params: list[tuple[str, str]] = []
    if filters.query and not drop_query:
        params.append(("query", filters.query))
    if not drop_sort and filters.sort != filters.default_sort:
        params.append(("sort", filters.sort))

    genre_list = [g for g in filters.genres if g != drop_genre]
    if add_genre is not None and add_genre not in genre_list:
        genre_list.append(add_genre)
    for g in genre_list:
        params.append(("genres", str(g)))

    if clear_countries:
        country_list: list[int] = []
    elif only_country is not None:
        country_list = [only_country]
    else:
        country_list = [c for c in filters.countries if c != drop_country]
    for c in country_list:
        params.append(("countries", str(c)))

    for s in filters.statuses:
        if s != drop_status:
            params.append(("statuses", str(s)))

    if filters.min_chapters and not drop_min_chapters:
        params.append(("min_chapters", str(filters.min_chapters)))
    if page is not None and page > 1:
        params.append(("page", str(page)))
    qs = urlencode(params)
    return f"/manga?{qs}" if qs else "/manga"


def _build_criteria_chips(
    filters: _NormalizedFilters, refs: MangaCatalogReferences
) -> list[CriteriaChip]:
    chips: list[CriteriaChip] = []
    if filters.query:
        chips.append(
            CriteriaChip(
                label=f"Поиск: «{filters.query}»",
                href=_catalog_href(filters, drop_query=True),
            )
        )
    if filters.sort != filters.default_sort:
        chips.append(
            CriteriaChip(
                label=_SORT_LABELS.get(filters.sort, filters.sort),
                href=_catalog_href(filters, drop_sort=True),
            )
        )
    type_names = {t.id: t.name for t in refs.types}
    for cid in filters.countries:
        chips.append(
            CriteriaChip(
                label=type_names.get(cid, str(cid)),
                href=_catalog_href(filters, drop_country=cid),
            )
        )
    status_names = {s.id: s.label for s in refs.statuses}
    for sid in filters.statuses:
        chips.append(
            CriteriaChip(
                label=status_names.get(sid, str(sid)),
                href=_catalog_href(filters, drop_status=sid),
            )
        )
    if filters.min_chapters:
        chips.append(
            CriteriaChip(
                label=f"От {filters.min_chapters} гл.",
                href=_catalog_href(filters, drop_min_chapters=True),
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
    return chips


def _cards_query_string(filters: _NormalizedFilters) -> str:
    params: list[tuple[str, str]] = [("sort", filters.sort)]
    if filters.query:
        params.append(("query", filters.query))
    for g in filters.genres:
        params.append(("genres", str(g)))
    for c in filters.countries:
        params.append(("countries", str(c)))
    for s in filters.statuses:
        params.append(("statuses", str(s)))
    if filters.min_chapters:
        params.append(("min_chapters", str(filters.min_chapters)))
    return urlencode(params)


@router.get("")
async def manga_catalog(
    request: Request,
    query: str | None = None,
    sort: str | None = None,
    genres: Annotated[list[int] | None, Query()] = None,
    countries: Annotated[list[int] | None, Query()] = None,
    statuses: Annotated[list[int] | None, Query()] = None,
    min_chapters: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    random_empty: bool = False,
) -> HTMLResponse:
    refs = await get_manga_catalog_references()
    filters = _normalize_filters(
        refs,
        query=query,
        sort=sort,
        genres=genres,
        countries=countries,
        statuses=statuses,
        min_chapters=min_chapters,
    )
    page_data = await list_manga_catalog(
        page=page,
        query=filters.query or None,
        sort=filters.sort,
        genres=filters.genres,
        countries=filters.countries,
        statuses=filters.statuses,
        min_chapters=filters.min_chapters,
    )
    items = [_to_card(t) for t in page_data.items]
    genre_links = {
        g.id: (
            _catalog_href(filters, drop_genre=g.id)
            if g.id in filters.genres
            else _catalog_href(filters, add_genre=g.id)
        )
        for g in refs.genres
    }
    type_links = {
        t.id: (
            _catalog_href(filters, clear_countries=True)
            if filters.countries == [t.id]
            else _catalog_href(filters, only_country=t.id)
        )
        for t in refs.types
    }
    all_types_href = _catalog_href(filters, clear_countries=True)
    next_href = _catalog_href(filters, page=page + 1) if page_data.has_next_page else None
    random_qs = _cards_query_string(filters)
    random_href = f"/manga/random?{random_qs}" if filters.has_active_criteria else "/manga/random"

    return templates.TemplateResponse(
        request,
        "manga/catalog.html",
        {
            "active_nav": "manga",
            "refs": refs,
            "filters": filters,
            "sort_options": MANGA_SORT_OPTIONS,
            "min_chapters_options": MANGA_MIN_CHAPTERS_OPTIONS,
            "items": items,
            "page": page_data.page,
            "has_next_page": page_data.has_next_page,
            "next_href": next_href,
            "cards_query": _cards_query_string(filters),
            "criteria_chips": _build_criteria_chips(filters, refs),
            "genre_links": genre_links,
            "type_links": type_links,
            "all_types_href": all_types_href,
            "random_href": random_href,
            "random_empty": random_empty,
        },
    )


@router.get("/cards")
async def manga_catalog_cards(
    request: Request,
    query: str | None = None,
    sort: str | None = None,
    genres: Annotated[list[int] | None, Query()] = None,
    countries: Annotated[list[int] | None, Query()] = None,
    statuses: Annotated[list[int] | None, Query()] = None,
    min_chapters: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
) -> HTMLResponse:
    refs = await get_manga_catalog_references()
    filters = _normalize_filters(
        refs,
        query=query,
        sort=sort,
        genres=genres,
        countries=countries,
        statuses=statuses,
        min_chapters=min_chapters,
    )
    page_data = await list_manga_catalog(
        page=page,
        query=filters.query or None,
        sort=filters.sort,
        genres=filters.genres,
        countries=filters.countries,
        statuses=filters.statuses,
        min_chapters=filters.min_chapters,
    )
    items = [_to_card(t) for t in page_data.items]
    response = templates.TemplateResponse(
        request,
        "manga/_catalog_cards.html",
        {"items": items},
    )
    if page_data.has_next_page:
        response.headers["X-Next-Page"] = str(page_data.page + 1)
    return response


@router.get("/random")
async def manga_random(
    query: str | None = None,
    genres: Annotated[list[int] | None, Query()] = None,
    countries: Annotated[list[int] | None, Query()] = None,
    statuses: Annotated[list[int] | None, Query()] = None,
    min_chapters: str | None = None,
) -> RedirectResponse:
    refs = await get_manga_catalog_references()
    filters = _normalize_filters(
        refs,
        query=query,
        sort=None,
        genres=genres,
        countries=countries,
        statuses=statuses,
        min_chapters=min_chapters,
    )
    title = await pick_random_manga(
        query=filters.query or None,
        genres=filters.genres,
        countries=filters.countries,
        statuses=filters.statuses,
        min_chapters=filters.min_chapters,
    )
    if title is None:
        return RedirectResponse("/manga?random_empty=1", status_code=303)
    return RedirectResponse(f"/manga/{title.slug_url}", status_code=303)
