"""Manga section routes (wave 43, PR 382): catalog, search/filters, random."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import quote, urlencode

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from mangalib import Chapter, ChapterBranch, Page, Title, Volume
from psycopg import AsyncConnection
from psycopg import Error as PsycopgError
from psycopg_pool import PoolClosed, PoolTimeout
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app.auth.dependencies import get_current_user, require_current_user
from app.comment_attachment import (
    CommentAttachmentError,
    remove_comment_attachment,
    save_comment_attachment,
)
from app.db.activity import record_chapter_read
from app.db.connection import connection, get_connection, pool_stats
from app.db.manga_comment_reactions import (
    count_reactions_for_manga_comment,
    count_reactions_for_manga_target,
    toggle_manga_comment_reaction,
    user_reactions_for_manga_target,
)
from app.db.manga_comments import (
    MangaComment,
    count_manga_comments_by_page,
    count_manga_reviews,
    create_manga_comment,
    delete_manga_comment,
    edit_manga_comment,
    list_manga_comments,
)
from app.db.manga_panels import get_chapter_panels, has_manga_panels
from app.db.manga_progress import (
    MangaLibraryEntry,
    get_manga_entry,
    list_read_chapters,
    manga_library_slugs,
    record_manga_progress,
    set_in_library,
)
from app.db.users import User
from app.jobs.manga_export import (
    MangaExportQueueFullError,
    cancel_manga_export_job,
    estimate_manga_eta_seconds,
    get_manga_job,
    get_manga_job_file,
    get_manga_queue_position,
    manga_job_retry_in_seconds,
    mark_manga_job_delivered,
    record_manga_export_history,
    retry_manga_export_job,
    start_manga_export_job,
)
from app.markdown_render import render_comment_body
from app.services.exports import temp_export_path
from app.services.manga import (
    CHAPTER_DATA_TIMEOUT_S,
    MangaCatalogReferences,
    available_manga_export_formats,
    cover_url,
    download_manga_page,
    estimate_manga_title_size,
    get_manga_catalog_references,
    get_manga_chapter,
    get_manga_chapter_with_context,
    get_manga_info,
    get_manga_info_and_toc,
    is_webtoon_type,
    list_manga_catalog,
    pick_random_manga,
)
from app.services.manga_client import open_manga_client
from app.services.proxy_pool import sdk_priority
from app.services.relations import RelatedRelease, TitleRelations, manga_relations
from app.templating import templates
from app.translations import summarize_ambiguous_chapters, summarize_title_translations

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
class MangaCatalogSection:
    key: str
    title: str
    note: str
    sort: str


MANGA_SECTIONS: tuple[MangaCatalogSection, ...] = (
    MangaCatalogSection("fresh", "Свежие главы", "недавно обновлялись", "last_chapter_at"),
    MangaCatalogSection("popular", "Популярное", "больше всего просмотров", "views"),
    MangaCatalogSection("top", "Высокий рейтинг", "лучшие оценки", "rate_avg"),
    MangaCatalogSection("new", "Новинки", "недавно в каталоге", "created_at"),
)
_SECTIONS_BY_KEY = {s.key: s for s in MANGA_SECTIONS}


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
    return f"/catalog?kind=manga&{qs}" if qs else "/catalog?kind=manga"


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


async def render_manga_catalog_view(
    request: Request,
    user: User | None,
    *,
    query: str | None = None,
    sort: str | None = None,
    section: str | None = None,
    genres: list[int] | None = None,
    countries: list[int] | None = None,
    statuses: list[int] | None = None,
    min_chapters: str | None = None,
    page: int = 1,
    random_empty: bool = False,
    library_count: int | None = None,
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
    editorial = not filters.has_active_criteria
    active_section = (
        _SECTIONS_BY_KEY.get(section or "fresh", MANGA_SECTIONS[0]) if editorial else None
    )
    effective_sort = active_section.sort if active_section is not None else filters.sort
    page_data = await list_manga_catalog(
        page=page,
        query=filters.query or None,
        sort=effective_sort,
        genres=filters.genres,
        countries=filters.countries,
        statuses=filters.statuses,
        min_chapters=filters.min_chapters,
    )
    in_library: set[str] | None = None
    if user is not None:
        async with connection() as conn:
            in_library = await manga_library_slugs(conn, user.id)
        if library_count is None:
            library_count = len(in_library)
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
    cards_filters = _NormalizedFilters(
        query=filters.query,
        sort=effective_sort,
        default_sort=filters.default_sort,
        genres=filters.genres,
        countries=filters.countries,
        statuses=filters.statuses,
        min_chapters=filters.min_chapters,
    )
    random_qs = _cards_query_string(filters)
    random_href = f"/manga/random?{random_qs}" if filters.has_active_criteria else "/manga/random"

    return templates.TemplateResponse(
        request,
        "manga/catalog.html",
        {
            "active_nav": "library",
            "active_tab": "catalog",
            "catalog_kind": "manga",
            "library_count": library_count,
            "in_library": in_library,
            "editorial": editorial,
            "sections": MANGA_SECTIONS if editorial else (),
            "section": active_section,
            "listed_sort": effective_sort,
            "refs": refs,
            "filters": filters,
            "sort_options": MANGA_SORT_OPTIONS,
            "min_chapters_options": MANGA_MIN_CHAPTERS_OPTIONS,
            "items": items,
            "page": page_data.page,
            "has_next_page": page_data.has_next_page,
            "next_href": next_href,
            "cards_query": _cards_query_string(cards_filters),
            "criteria_chips": _build_criteria_chips(filters, refs),
            "genre_links": genre_links,
            "type_links": type_links,
            "all_types_href": all_types_href,
            "random_href": random_href,
            "random_empty": random_empty,
        },
    )


@router.get("")
async def manga_catalog(request: Request) -> RedirectResponse:
    """Redirect legacy /manga catalog entry into the unified /catalog?kind=manga."""
    rest = [(k, v) for k, v in request.query_params.multi_items() if k != "kind"]
    qs = urlencode([("kind", "manga"), *rest])
    return RedirectResponse(f"/catalog?{qs}", status_code=302)


@router.get("/cards")
async def manga_catalog_cards(
    request: Request,
    user: Annotated[User | None, Depends(get_current_user)],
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
    in_library: set[str] | None = None
    if user is not None:
        async with connection() as conn:
            in_library = await manga_library_slugs(conn, user.id)
    items = [_to_card(t) for t in page_data.items]
    response = templates.TemplateResponse(
        request,
        "manga/_catalog_cards.html",
        {"items": items, "in_library": in_library},
    )
    if page_data.has_next_page:
        response.headers["X-Next-Page"] = str(page_data.page + 1)
    return response


@dataclass(frozen=True)
class MangaLibraryViewItem:
    slug_url: str
    name: str
    cover_url: str | None
    type_label: str | None
    status_label: str | None
    last_read_volume: str | None
    last_read_number: str | None
    last_read_page: int
    last_read_page_total: int
    continue_href: str | None


class _MangaProgressPayload(BaseModel):
    volume: str = Field(min_length=1, max_length=32)
    number: str = Field(min_length=1, max_length=32)
    page: int = Field(ge=1, le=10000)
    total_pages: int = Field(default=0, ge=0, le=10000)


@router.get("/library")
async def manga_library_page() -> RedirectResponse:
    """Unified personal library redirect (Ranobe + Manga + Anime live together at /library)."""
    return RedirectResponse("/library?kind=manga", status_code=302)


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


@dataclass(frozen=True)
class MangaBranchItem:
    branch_id: int | None
    label: str
    date_label: str | None
    is_open: bool
    unlock_label: str | None
    href: str


@dataclass(frozen=True)
class MangaChapterItem:
    volume: str
    number: str
    name: str | None
    href: str
    is_open: bool
    unlock_label: str | None
    date_label: str | None
    open_branches_count: int
    total_branches_count: int
    branches: list[MangaBranchItem]
    selected_branch_id: int | None = None


@dataclass(frozen=True)
class MangaVolumeItem:
    number: str
    chapters: list[MangaChapterItem]
    open_count: int
    closed_count: int
    read_count: int = 0
    read_percent: int = 0
    done: bool = False
    is_current: bool = False


def _format_unlock(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return f"откроется {dt.strftime('%d.%m.%Y')}"


def _branch_label(branch: ChapterBranch) -> str:
    if branch.teams:
        return ", ".join(team.name for team in branch.teams)
    if branch.user and branch.user.username:
        return branch.user.username
    return "Перевод"


def _chapter_href(slug_url: str, volume: str, number: str, branch_id: int | None = None) -> str:
    slug_q = quote(slug_url, safe="")
    vol_q = quote(volume, safe="")
    num_q = quote(number, safe="")
    base = f"/manga/{slug_q}/chapters/{vol_q}/{num_q}"
    if branch_id is not None:
        return f"{base}?branch_id={branch_id}"
    return base


def _build_manga_chapter_item(
    slug_url: str,
    chapter: Chapter,
    *,
    preferred_branch_id: int | None = None,
) -> MangaChapterItem:
    branch_items: list[MangaBranchItem] = []
    for branch in chapter.branches:
        unlock = (
            _format_unlock(branch.restricted_view.expired_at)
            if branch.restricted_view and not branch.is_open
            else None
        )
        branch_items.append(
            MangaBranchItem(
                branch_id=branch.branch_id,
                label=_branch_label(branch),
                date_label=branch.created_at.strftime("%d.%m.%Y") if branch.created_at else None,
                is_open=branch.is_open,
                unlock_label=unlock,
                href=_chapter_href(slug_url, chapter.volume, chapter.number, branch.branch_id),
            )
        )

    open_branches = [b for b in branch_items if b.is_open]
    is_open = bool(open_branches) if branch_items else True

    unlock_label: str | None = None
    if not is_open:
        unlocks = [b.unlock_label for b in branch_items if b.unlock_label]
        unlock_label = unlocks[0] if unlocks else "Закрыта"

    # Never silently pick a translation when multiple open branches exist (CLAUDE.md rule):
    # leave branch_id unset unless the reader already chose a branch that is open here,
    # or only a single open branch exists among multiple branches.
    selected_branch_id: int | None = None
    if preferred_branch_id is not None:
        matched = next((b for b in open_branches if b.branch_id == preferred_branch_id), None)
        if matched is not None:
            selected_branch_id = matched.branch_id
    if selected_branch_id is None and len(open_branches) == 1 and len(branch_items) > 1:
        selected_branch_id = open_branches[0].branch_id

    href = _chapter_href(slug_url, chapter.volume, chapter.number, selected_branch_id)

    dates = [b.created_at for b in chapter.branches if b.created_at is not None]
    date_label = max(dates).strftime("%d.%m.%Y") if dates else None

    return MangaChapterItem(
        volume=chapter.volume,
        number=chapter.number,
        name=chapter.name,
        href=href,
        is_open=is_open,
        unlock_label=unlock_label,
        date_label=date_label,
        open_branches_count=len(open_branches),
        total_branches_count=len(branch_items),
        branches=branch_items,
        selected_branch_id=selected_branch_id,
    )


def _build_manga_volumes(
    slug_url: str,
    volumes: list[Volume],
    *,
    preferred_branch_id: int | None = None,
) -> list[MangaVolumeItem]:
    result: list[MangaVolumeItem] = []
    for vol in volumes:
        items = [
            _build_manga_chapter_item(slug_url, ch, preferred_branch_id=preferred_branch_id)
            for ch in vol.chapters
        ]
        open_count = sum(1 for item in items if item.is_open)
        result.append(
            MangaVolumeItem(
                number=vol.number,
                chapters=items,
                open_count=open_count,
                closed_count=len(items) - open_count,
            )
        )
    return result


def _relation_groups_for_manga(
    relations_obj,
) -> list[tuple[str, str, list[RelatedRelease]]]:
    groups = [
        ("novels", "Новеллы", relations_obj.novels),
        ("manga", "Манга", relations_obj.manga),
        ("anime", "Аниме", relations_obj.anime),
    ]
    return [(k, lbl, items) for k, lbl, items in groups if items]


@router.post("/{slug_url}/library/toggle")
async def toggle_manga_library(
    slug_url: str,
    user: Annotated[User, Depends(require_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    """Add or remove a manga from the signed-in user's personal manga library."""
    existing = await get_manga_entry(conn, user.id, slug_url)
    next_state = not (existing is not None and existing.in_library)
    entry = await set_in_library(conn, user.id, slug_url, in_library=next_state)
    return JSONResponse({"slug_url": entry.slug_url, "in_library": entry.in_library})


@router.post("/{slug_url}/progress")
async def save_manga_progress(
    slug_url: str,
    payload: _MangaProgressPayload,
    user: Annotated[User, Depends(require_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    """Persist page-level manga reading position (supports fetch and sendBeacon)."""
    entry, is_read = await record_manga_progress(
        conn,
        user_id=user.id,
        slug_url=slug_url,
        volume=payload.volume,
        number=payload.number,
        page=payload.page,
        total_pages=payload.total_pages,
    )
    return JSONResponse(
        {
            "slug_url": entry.slug_url,
            "volume": entry.last_read_volume,
            "number": entry.last_read_number,
            "page": entry.last_read_page,
            "total_pages": entry.last_read_page_total,
            "is_read": is_read,
        }
    )


@router.get("/{slug_url}/lamp")
async def manga_title_lamp(
    request: Request,
    slug_url: str,
    user: Annotated[User | None, Depends(get_current_user)],
) -> HTMLResponse:
    """Catalog spotlight lamp / mobile quick-view sheet for a manga title."""
    title = await get_manga_info(slug_url)
    in_library: set[str] | None = None
    if user is not None:
        async with connection() as conn:
            in_library = await manga_library_slugs(conn, user.id)
    has_ai_panels = await _has_title_panels(title.slug_url)
    return templates.TemplateResponse(
        request,
        "manga/_title_lamp.html",
        {
            "title": title,
            "cover_url": cover_url(title),
            "in_library": in_library,
            "has_ai_panels": has_ai_panels,
        },
    )


_RELATIONS_TIMEOUT_S = 5.0


async def _safe_manga_relations(slug_url: str) -> TitleRelations:
    """Bound optional related-releases lookup so a slow endpoint never stalls the title page."""
    try:
        return await asyncio.wait_for(manga_relations(slug_url), timeout=_RELATIONS_TIMEOUT_S)
    except TimeoutError:
        return TitleRelations()


@router.get("/{slug_url}")
async def manga_title_page(
    request: Request,
    slug_url: str,
    user: Annotated[User | None, Depends(get_current_user)],
) -> HTMLResponse:
    """Manga title page: Webnovells Lamp layout, volume shelf, chapters, related titles."""
    (title, volumes), related = await asyncio.gather(
        get_manga_info_and_toc(slug_url),
        _safe_manga_relations(slug_url),
    )
    entry: MangaLibraryEntry | None = None
    read_chapters: set[tuple[str, str]] = set()
    if user is not None:
        async with connection() as conn:
            entry = await get_manga_entry(conn, user.id, title.slug_url)
            read_chapters = await list_read_chapters(conn, user.id, title.slug_url)

    has_ai_panels = await _has_title_panels(title.slug_url)

    last_read_key = (
        (entry.last_read_volume, entry.last_read_number)
        if entry is not None and entry.last_read_volume and entry.last_read_number
        else None
    )
    raw_volumes = _build_manga_volumes(title.slug_url, volumes)
    volume_items: list[MangaVolumeItem] = []
    for vol in raw_volumes:
        ch_count = len(vol.chapters)
        r_count = sum(1 for ch in vol.chapters if (vol.number, ch.number) in read_chapters)
        r_pct = round(r_count * 100 / ch_count) if ch_count else 0
        is_cur = bool(last_read_key is not None and last_read_key[0] == vol.number)
        volume_items.append(
            MangaVolumeItem(
                number=vol.number,
                chapters=vol.chapters,
                open_count=vol.open_count,
                closed_count=vol.closed_count,
                read_count=r_count,
                read_percent=r_pct,
                done=bool(ch_count and r_count >= ch_count),
                is_current=is_cur,
            )
        )

    all_chapters = [ch for vol in volume_items for ch in vol.chapters]
    total_chapters = len(all_chapters)
    read_total = sum(vol.read_count for vol in volume_items)
    progress_percent = (
        round(read_total * 100 / total_chapters)
        if total_chapters and (read_total > 0 or last_read_key is not None)
        else None
    )
    longest_volume = max((len(vol.chapters) for vol in volume_items), default=1)
    start_volume = next((v for v in volume_items if v.is_current), None) or (
        volume_items[0] if volume_items else None
    )

    first_open = next((ch for ch in all_chapters if ch.is_open), None)
    main_name = title.rus_name or title.name
    sub_name = title.eng_name if title.eng_name and title.eng_name != main_name else None
    if sub_name is None and title.name != main_name:
        sub_name = title.name

    continue_href: str | None = None
    continue_label: str | None = None
    last_read_chapter: MangaChapterItem | None = None
    if entry is not None and entry.last_read_volume and entry.last_read_number:
        matched_ch = next(
            (
                ch
                for ch in all_chapters
                if ch.volume == entry.last_read_volume and ch.number == entry.last_read_number
            ),
            None,
        )
        last_read_chapter = matched_ch
        base = (
            matched_ch.href
            if matched_ch is not None
            else _chapter_href(title.slug_url, entry.last_read_volume, entry.last_read_number)
        )
        if entry.last_read_page > 1:
            sep = "&" if "?" in base else "?"
            continue_href = f"{base}{sep}page={entry.last_read_page}"
        else:
            continue_href = base
        page_hint = f" · стр. {entry.last_read_page}" if entry.last_read_page > 1 else ""
        continue_label = f"Продолжить · Глава {entry.last_read_number}{page_hint}"

    return templates.TemplateResponse(
        request,
        "manga/title.html",
        {
            "active_nav": "library",
            "strip_back_href": "/catalog?kind=manga",
            "title": title,
            "main_name": main_name,
            "sub_name": sub_name,
            "cover_url": cover_url(title),
            "is_webtoon": is_webtoon_type(title),
            "volumes": volume_items,
            "start_volume": start_volume,
            "longest_volume": longest_volume,
            "total_chapters": total_chapters,
            "open_chapters_count": sum(1 for ch in all_chapters if ch.is_open),
            "read_total": read_total,
            "progress_percent": progress_percent,
            "first_open": first_open,
            "last_read_chapter": last_read_chapter,
            "last_read_page": entry.last_read_page if entry is not None else 0,
            "relation_groups": _relation_groups_for_manga(related),
            "in_library": bool(entry is not None and entry.in_library),
            "read_chapters": read_chapters,
            "last_read_key": last_read_key,
            "continue_href": continue_href,
            "continue_label": continue_label,
            "export_formats": available_manga_export_formats(),
            "download_translations": summarize_title_translations(volumes, open_only=True),
            "has_ai_panels": has_ai_panels,
        },
    )


def _detect_image_media_type(data: bytes) -> str:
    """Detect real image MIME type from magic bytes (compress server may send JPEG for .png)."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[4:8] == b"ftyp" and b"avif" in data[8:16]:
        return "image/avif"
    return "application/octet-stream"


def _page_proxy_href(
    slug_url: str,
    volume: str,
    number: str,
    page_number: int,
    *,
    branch_id: int | None = None,
    server: str | None = None,
) -> str:
    slug_q = quote(slug_url, safe="")
    vol_q = quote(volume, safe="")
    num_q = quote(number, safe="")
    base = f"/manga/{slug_q}/chapters/{vol_q}/{num_q}/pages/{page_number}"
    params: list[tuple[str, str]] = []
    if branch_id is not None:
        params.append(("branch_id", str(branch_id)))
    if server is not None:
        params.append(("server", server))
    return f"{base}?{urlencode(params)}" if params else base


def _chapter_data_href(
    slug_url: str, volume: str, number: str, *, branch_id: int | None = None
) -> str:
    slug_q = quote(slug_url, safe="")
    vol_q = quote(volume, safe="")
    num_q = quote(number, safe="")
    base = f"/manga/{slug_q}/chapters/{vol_q}/{num_q}/data"
    return f"{base}?branch_id={branch_id}" if branch_id is not None else base


def _find_adjacent_open_chapters(
    slug_url: str,
    volumes: list[Volume],
    current_volume: str,
    current_number: str,
    *,
    preferred_branch_id: int | None = None,
) -> tuple[MangaChapterItem | None, MangaChapterItem | None, list[MangaChapterItem]]:
    vol_items = _build_manga_volumes(slug_url, volumes, preferred_branch_id=preferred_branch_id)
    flat = [ch for vol in vol_items for ch in vol.chapters]
    idx = next(
        (
            i
            for i, ch in enumerate(flat)
            if ch.volume == current_volume and ch.number == current_number
        ),
        None,
    )
    if idx is None:
        return None, None, flat
    prev_ch = next((flat[i] for i in range(idx - 1, -1, -1) if flat[i].is_open), None)
    next_ch = next((flat[i] for i in range(idx + 1, len(flat)) if flat[i].is_open), None)
    return prev_ch, next_ch, flat


async def _load_chapter_panels(
    slug_url: str, volume: str, number: str
) -> dict[str, list[list[float]]] | None:
    """Best-effort lookup of AI panel layouts; degrades to ``None`` if DB pool isn't open."""
    if pool_stats()[2] == 0:
        return None
    try:
        async with connection() as conn:
            layout = await get_chapter_panels(conn, slug_url, volume, number)
    except (PsycopgError, PoolClosed, PoolTimeout, RuntimeError):
        return None
    return layout.pages if layout is not None and layout.pages else None


async def _has_title_panels(slug_url: str) -> bool:
    """Best-effort check whether any chapter of ``slug_url`` has AI panel layouts."""
    if pool_stats()[2] == 0:
        return False
    try:
        async with connection() as conn:
            return await has_manga_panels(conn, slug_url)
    except (PsycopgError, PoolClosed, PoolTimeout, RuntimeError):
        return False


def _serialize_reader_pages(
    slug_url: str,
    volume: str,
    number: str,
    pages: list[Page],
    *,
    branch_id: int | None = None,
    panels_by_page: dict[str, list[list[float]]] | None = None,
) -> list[dict[str, object]]:
    serialized: list[dict[str, object]] = []
    for p in pages:
        w = p.width or 0
        h = p.height or 0
        item: dict[str, object] = {
            "number": p.number,
            "url": _page_proxy_href(slug_url, volume, number, p.number, branch_id=branch_id),
            "thumb_url": _page_proxy_href(
                slug_url, volume, number, p.number, branch_id=branch_id, server="crop"
            ),
            "width": w,
            "height": h,
            "is_spread": bool(w > 0 and h > 0 and w > h * 1.15),
        }
        if panels_by_page is not None:
            item["panels"] = panels_by_page.get(str(p.number), [])
        serialized.append(item)
    return serialized


@router.get("/{slug_url}/chapters/{volume}/{number}")
async def manga_chapter_reader(
    request: Request,
    slug_url: str,
    volume: int,
    number: str,
    user: Annotated[User | None, Depends(get_current_user)],
    branch_id: int | None = None,
    page: Annotated[int | None, Query(ge=1)] = None,
) -> HTMLResponse:
    """Advanced mobile-first & desktop manga reader."""
    title, volumes, chapter = await get_manga_chapter_with_context(
        slug_url, volume, number, branch_id=branch_id
    )
    prev_ch, next_ch, flat_chapters = _find_adjacent_open_chapters(
        title.slug_url,
        volumes,
        chapter.volume,
        chapter.number,
        preferred_branch_id=branch_id,
    )
    panels_by_page = await _load_chapter_panels(title.slug_url, chapter.volume, chapter.number)
    pages = _serialize_reader_pages(
        title.slug_url,
        chapter.volume,
        chapter.number,
        chapter.pages,
        branch_id=branch_id,
        panels_by_page=panels_by_page,
    )
    webtoon = is_webtoon_type(title)
    main_name = title.rus_name or title.name
    next_data_url = (
        _chapter_data_href(
            title.slug_url,
            next_ch.volume,
            next_ch.number,
            branch_id=next_ch.selected_branch_id,
        )
        if next_ch is not None
        else ""
    )

    saved_page: int | None = None
    if user is not None and pool_stats()[2] > 0:
        try:
            async with connection() as conn:
                if page is None:
                    entry = await get_manga_entry(conn, user.id, title.slug_url)
                    if (
                        entry is not None
                        and entry.last_read_volume == chapter.volume
                        and entry.last_read_number == chapter.number
                        and entry.last_read_page > 1
                    ):
                        saved_page = entry.last_read_page
                await record_chapter_read(
                    conn,
                    user.id,
                    title.slug_url,
                    str(chapter.volume),
                    str(chapter.number),
                    media_kind="manga",
                )
        except (PsycopgError, PoolClosed, PoolTimeout, RuntimeError):
            pass

    start_page = page if page is not None else (saved_page or 1)
    initial_page = min(start_page, len(pages)) if pages else 1

    return templates.TemplateResponse(
        request,
        "manga/reader.html",
        {
            "active_nav": "library",
            "title": title,
            "main_name": main_name,
            "chapter": chapter,
            "branch_id": branch_id,
            "pages": pages,
            "pages_json": _json_dumps_safe(pages),
            "prev_chapter": prev_ch,
            "next_chapter": next_ch,
            "next_data_url": next_data_url,
            "toc_chapters": [ch for ch in flat_chapters if ch.is_open],
            "default_mode": "webtoon" if webtoon else "paged",
            "default_direction": "ltr" if webtoon else "rtl",
            "initial_page": initial_page,
            "explicit_page": page is not None,
            "has_ai_panels": bool(panels_by_page),
            "title_href": f"/manga/{quote(title.slug_url, safe='')}",
            "export_formats": available_manga_export_formats(),
        },
    )


def _json_dumps_safe(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


@router.get("/{slug_url}/chapters/{volume}/{number}/data")
async def manga_chapter_data(
    slug_url: str,
    volume: int,
    number: str,
    user: Annotated[User | None, Depends(get_current_user)],
    branch_id: int | None = None,
) -> JSONResponse:
    """JSON chapter payload for seamless next-chapter loading in Webtoon mode."""
    try:
        title, volumes, chapter = await asyncio.wait_for(
            get_manga_chapter_with_context(slug_url, volume, number, branch_id=branch_id),
            timeout=CHAPTER_DATA_TIMEOUT_S,
        )
    except TimeoutError as exc:
        raise httpx.ReadTimeout(
            f"Timed out fetching manga chapter data {slug_url} {volume}/{number}"
        ) from exc
    if user is not None and pool_stats()[2] > 0:
        try:
            async with connection() as conn:
                await record_chapter_read(
                    conn,
                    user.id,
                    title.slug_url,
                    str(chapter.volume),
                    str(chapter.number),
                    media_kind="manga",
                )
        except (PsycopgError, PoolClosed, PoolTimeout, RuntimeError):
            pass
    _, next_ch, _ = _find_adjacent_open_chapters(
        title.slug_url,
        volumes,
        chapter.volume,
        chapter.number,
        preferred_branch_id=branch_id,
    )
    panels_by_page = await _load_chapter_panels(title.slug_url, chapter.volume, chapter.number)
    pages = _serialize_reader_pages(
        title.slug_url,
        chapter.volume,
        chapter.number,
        chapter.pages,
        branch_id=branch_id,
        panels_by_page=panels_by_page,
    )
    return JSONResponse(
        {
            "slug_url": title.slug_url,
            "volume": chapter.volume,
            "number": chapter.number,
            "name": chapter.name or "",
            "has_ai_panels": bool(panels_by_page),
            "chapter_url": _chapter_href(title.slug_url, chapter.volume, chapter.number, branch_id),
            "next_url": next_ch.href if next_ch is not None else "",
            "next_label": (
                f"Том {next_ch.volume} · Глава {next_ch.number}" if next_ch is not None else ""
            ),
            "next_data_url": (
                _chapter_data_href(
                    title.slug_url,
                    next_ch.volume,
                    next_ch.number,
                    branch_id=next_ch.selected_branch_id,
                )
                if next_ch is not None
                else ""
            ),
            "pages": pages,
        }
    )


_ALLOWED_PAGE_SERVERS = frozenset({"crop"})


@router.get("/{slug_url}/chapters/{volume}/{number}/pages/{page_number}")
async def manga_chapter_page_image(
    slug_url: str,
    volume: int,
    number: str,
    page_number: int,
    branch_id: int | None = None,
    server: str | None = None,
    retry: Annotated[int | None, Query(ge=1)] = None,
) -> Response:
    """Same-origin proxy for a single manga page image via ``MangaLib.download_page()``.

    Handles mangalib.me's Referer checks, DDoS-Guard fallback across image servers,
    429 pacing, strict CSP, and ISP reachability without exposing an open URL proxy.
    """
    if server is not None and server not in _ALLOWED_PAGE_SERVERS:
        raise HTTPException(status_code=400, detail="Недопустимый сервер изображений")
    chapter = await get_manga_chapter(slug_url, volume, number, branch_id=branch_id)
    target = next((p for p in chapter.pages if p.number == page_number), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Страница не найдена")
    if retry is not None:
        image_bytes = await download_manga_page(slug_url, target, server=server, fresh=True)
    else:
        image_bytes = await download_manga_page(slug_url, target, server=server)
    media_type = _detect_image_media_type(image_bytes)
    return Response(
        content=image_bytes,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


def _require_manga_export_format(fmt: str) -> str:
    cleaned = fmt.strip().lower()
    if cleaned not in available_manga_export_formats():
        raise HTTPException(status_code=400, detail="Неподдерживаемый формат экспорта")
    return cleaned


def _format_bytes(size: int) -> str:
    if size <= 0:
        return "0 Б"
    units = ("Б", "КБ", "МБ", "ГБ")
    val = float(size)
    idx = 0
    while val >= 1024 and idx < len(units) - 1:
        val /= 1024
        idx += 1
    return f"{val:.1f} {units[idx]}" if idx >= 2 else f"{round(val)} {units[idx]}"


@router.get("/{slug_url}/estimate-size")
async def manga_estimate_size(slug_url: str) -> JSONResponse:
    """Estimate total manga download size via SDK HEAD sampling (no image traffic)."""
    estimated = await estimate_manga_title_size(slug_url)
    return JSONResponse({"bytes": estimated, "formatted": _format_bytes(estimated)})


@router.get("/{slug_url}/chapters/{volume}/{number}/export")
async def export_manga_chapter(
    slug_url: str,
    volume: int,
    number: str,
    fmt: str = "cbz",
    branch_id: int | None = None,
) -> FileResponse:
    """Synchronous single-chapter export to CBZ or PDF (deletes temp file after sending)."""
    chosen_fmt = _require_manga_export_format(fmt)
    with temp_export_path(chosen_fmt) as path, sdk_priority("bulk"):
        async with open_manga_client(slug_url) as lib:
            chapter = await lib.get_chapter(volume=volume, number=number, branch_id=branch_id)
            await lib.export([chapter], fmt=chosen_fmt, path=path)
    return FileResponse(
        path,
        filename=f"{slug_url}--{volume}-{number}.{chosen_fmt}",
        headers={"X-Accel-Buffering": "no"},
        background=BackgroundTask(os.remove, path),
    )


@router.get("/{slug_url}/volumes/{volume}/export")
async def export_manga_volume(slug_url: str, volume: int, fmt: str = "cbz") -> FileResponse:
    """Synchronous single-volume export to CBZ or PDF."""
    chosen_fmt = _require_manga_export_format(fmt)
    with temp_export_path(chosen_fmt) as path, sdk_priority("bulk"):
        async with open_manga_client(slug_url) as lib:
            fetched = await lib.get_volume(volume)
            await lib.export(fetched.chapters, fmt=chosen_fmt, path=path)
    return FileResponse(
        path,
        filename=f"{slug_url}--volume-{volume}.{chosen_fmt}",
        headers={"X-Accel-Buffering": "no"},
        background=BackgroundTask(os.remove, path),
    )


class _MangaDownloadPayload(BaseModel):
    fmt: str = "cbz"
    branch_id: int | None = Field(default=None, ge=1)
    translation_index: int | None = Field(default=None, ge=0)


def _parse_manga_translation_int(raw: object, *, name: str, min_value: int) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise HTTPException(status_code=400, detail=f"Некорректный параметр {name}")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned:
            return None
        try:
            value = int(cleaned)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Некорректный параметр {name}") from exc
    else:
        raise HTTPException(status_code=400, detail=f"Некорректный параметр {name}")
    if value < min_value:
        raise HTTPException(status_code=400, detail=f"Некорректный параметр {name}")
    return value


@router.post("/{slug_url}/download")
async def start_manga_title_download(
    slug_url: str,
    payload: _MangaDownloadPayload,
    current_user: Annotated[User | None, Depends(get_current_user)] = None,
) -> JSONResponse:
    """Start a background job exporting all open chapters of a manga to CBZ or PDF."""
    chosen_fmt = _require_manga_export_format(payload.fmt)
    if payload.branch_id is not None and payload.translation_index is not None:
        raise HTTPException(
            status_code=400, detail="Укажите либо перевод (branch_id), либо вариант перевода"
        )
    user_id = current_user.id if current_user is not None else None
    try:
        job = start_manga_export_job(
            slug_url,
            chosen_fmt,
            branch_id=payload.branch_id,
            translation_index=payload.translation_index,
            user_id=user_id,
        )
    except MangaExportQueueFullError as exc:
        raise HTTPException(
            status_code=429,
            detail="Очередь скачивания манги заполнена, попробуйте чуть позже",
        ) from exc
    if job.cached and user_id is not None:
        await record_manga_export_history(job, "done", user_ids={user_id})
    slug_q = quote(slug_url, safe="")
    return JSONResponse(
        {
            "job_id": job.id,
            "status": job.status,
            "queue_position": get_manga_queue_position(job.id),
            "cached": job.cached,
            "ready": job.status == "done" and job.result_path is not None,
            "status_url": f"/manga/{slug_q}/download/{job.id}/status",
            "file_url": f"/manga/{slug_q}/download/{job.id}/file",
            "retry_url": f"/manga/{slug_q}/download/{job.id}/retry",
        },
        status_code=202,
    )


@router.post("/{slug_url}/download/{job_id}/retry")
async def retry_manga_title_download(
    request: Request,
    slug_url: str,
    job_id: str,
    current_user: Annotated[User | None, Depends(get_current_user)] = None,
) -> JSONResponse:
    """Resume a ``needs_translation`` manga export job in place with a chosen translation."""
    job = get_manga_job(job_id)
    if job is None or job.slug_url != slug_url:
        raise HTTPException(status_code=404, detail="Задача скачивания не найдена")
    if job.user_ids and (current_user is None or current_user.id not in job.user_ids):
        raise HTTPException(status_code=403, detail="Эта задача принадлежит другому пользователю")
    if job.status != "needs_translation":
        raise HTTPException(status_code=409, detail="Задача не ожидает выбора перевода")

    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        raw_body = await request.json()
        raw_data = raw_body if isinstance(raw_body, dict) else {}
    else:
        form = await request.form()
        raw_data = dict(form)

    branch_id = _parse_manga_translation_int(
        raw_data.get("branch_id"), name="branch_id", min_value=1
    )
    translation_index = _parse_manga_translation_int(
        raw_data.get("translation_index"), name="translation_index", min_value=0
    )
    if (branch_id is None) == (translation_index is None):
        raise HTTPException(status_code=400, detail="Выберите один перевод")

    retry_manga_export_job(job, branch_id=branch_id, translation_index=translation_index)
    if job.cached and current_user is not None:
        await record_manga_export_history(job, "done", user_ids={current_user.id})

    slug_q = quote(slug_url, safe="")
    return JSONResponse(
        {
            "job_id": job.id,
            "status": job.status,
            "queue_position": get_manga_queue_position(job.id),
            "cached": job.cached,
            "ready": job.status == "done" and job.result_path is not None,
            "status_url": f"/manga/{slug_q}/download/{job.id}/status",
            "file_url": f"/manga/{slug_q}/download/{job.id}/file",
            "retry_url": f"/manga/{slug_q}/download/{job.id}/retry",
        },
        status_code=202,
    )


@router.get("/{slug_url}/download/{job_id}/status")
async def manga_download_status(slug_url: str, job_id: str) -> JSONResponse:
    job = get_manga_job(job_id)
    if job is None or job.slug_url != slug_url:
        raise HTTPException(status_code=404, detail="Задача скачивания не найдена")
    slug_q = quote(slug_url, safe="")
    payload: dict[str, object] = {
        "job_id": job.id,
        "status": job.status,
        "queue_position": get_manga_queue_position(job.id),
        "completed": job.completed,
        "total": job.total,
        "eta_seconds": estimate_manga_eta_seconds(job),
        "error": job.error,
        "cached": job.cached,
        "ready": job.status == "done" and job.result_path is not None,
        "file_url": f"/manga/{slug_q}/download/{job.id}/file",
    }
    retry_in = manga_job_retry_in_seconds(job)
    if retry_in is not None:
        payload["retry_in_seconds"] = retry_in
        payload["pause_reason"] = job.pause_reason
    if job.status == "needs_translation":
        payload["translations"] = summarize_ambiguous_chapters(
            job.ambiguous_chapters
        ).to_json_dict()
        payload["retry_url"] = f"/manga/{slug_q}/download/{job.id}/retry"
    return JSONResponse(payload)


@router.post("/{slug_url}/download/{job_id}/cancel")
async def cancel_manga_title_download(
    slug_url: str,
    job_id: str,
    current_user: Annotated[User, Depends(require_current_user)],
) -> Response:
    job = get_manga_job(job_id)
    if job is None or job.slug_url != slug_url:
        raise HTTPException(status_code=404, detail="Задача скачивания не найдена")
    if cancel_manga_export_job(job.id, current_user.id):
        await record_manga_export_history(
            job, "cancelled", chapter_count=job.completed or None, user_ids={current_user.id}
        )
    return Response(status_code=204)


@router.get("/{slug_url}/download/{job_id}/file")
async def manga_download_file(
    slug_url: str,
    job_id: str,
    current_user: Annotated[User | None, Depends(get_current_user)] = None,
) -> FileResponse:
    job = get_manga_job(job_id)
    if job is None or job.slug_url != slug_url:
        raise HTTPException(status_code=404, detail="Файл не найден")
    path = get_manga_job_file(job)
    if path is None:
        raise HTTPException(status_code=404, detail="Файл ещё не готов или срок хранения истёк")
    mark_manga_job_delivered(job, current_user.id if current_user is not None else None)
    return FileResponse(
        path,
        filename=f"{slug_url}.{job.fmt}",
        headers={"X-Accel-Buffering": "no"},
    )


class _MangaCommentEditPayload(BaseModel):
    body: str = Field(max_length=4000)


class _MangaCommentReactionPayload(BaseModel):
    value: Literal[-1, 1]


def _require_manga_comment_author(request: Request, user: User | None) -> User:
    if user is None:
        if getattr(request.state, "active_ban", None) is not None:
            raise HTTPException(status_code=403, detail="Аккаунт заблокирован")
        raise HTTPException(status_code=401, detail="Войдите, чтобы оставлять комментарии")
    if not user.is_email_verified:
        raise HTTPException(
            status_code=403, detail="Подтвердите email, чтобы оставлять комментарии"
        )
    return user


def _sort_manga_comments(
    comments: list[MangaComment],
    *,
    sort: Literal["popular", "newest"],
    reaction_counts: dict[int, dict[str, int]],
) -> list[MangaComment]:
    if sort == "newest":
        return sorted(comments, key=lambda c: (c.created_at, c.id), reverse=True)
    return sorted(
        comments,
        key=lambda c: (
            int((reaction_counts.get(c.id) or {}).get("like", 0))
            - int((reaction_counts.get(c.id) or {}).get("dislike", 0)),
            c.created_at,
            c.id,
        ),
        reverse=True,
    )


def _serialize_manga_comment(
    comment: MangaComment,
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
        "page_number": comment.page_number,
        "panel_index": comment.panel_index,
        "body": comment.body,
        "body_raw": comment.body if (is_owner and not comment.is_deleted) else None,
        "body_html": render_comment_body(comment.body) if comment.body else "",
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
        "can_edit": is_owner and not comment.is_deleted and not comment.is_hidden,
        "can_delete": is_owner and not comment.is_deleted,
        "can_report": (
            viewer_user_id is not None
            and not is_owner
            and not comment.is_deleted
            and not comment.is_hidden
        ),
        "replies": [
            _serialize_manga_comment(
                reply,
                viewer_user_id=viewer_user_id,
                reaction_counts=reaction_counts,
                viewer_reactions=viewer_reactions,
            )
            for reply in comment.replies
        ],
    }


@router.get("/{slug_url}/chapters/{volume}/{number}/comments")
async def get_manga_comments_route(
    slug_url: str,
    volume: str,
    number: str,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
    page_number: Annotated[int, Query(ge=0, le=10000)] = 0,
    sort: Literal["popular", "newest"] = "popular",
) -> JSONResponse:
    """List threaded comments for a manga chapter (page_number=0) or specific page (>0)."""
    viewer_id = user.id if user is not None else None
    comments = await list_manga_comments(
        conn, slug_url, volume, number, page_number, viewer_user_id=viewer_id
    )
    by_page = await count_manga_comments_by_page(conn, slug_url, volume, number)
    reaction_counts: dict[int, dict[str, int]] = {}
    viewer_reactions: dict[int, int] = {}
    if hasattr(conn, "execute"):
        reaction_counts = await count_reactions_for_manga_target(
            conn, slug_url, volume, number, page_number
        )
        if viewer_id is not None:
            viewer_reactions = await user_reactions_for_manga_target(
                conn, viewer_id, slug_url, volume, number, page_number
            )
    sorted_comments = _sort_manga_comments(
        comments, sort=sort, reaction_counts=reaction_counts
    )
    chapter_count = by_page.get(0, 0)
    page_count = by_page.get(page_number, 0) if page_number > 0 else 0
    return JSONResponse(
        {
            "page_number": page_number,
            "sort": sort,
            "chapter_count": chapter_count,
            "page_count": page_count,
            "page_counts": {str(k): v for k, v in by_page.items()},
            "comments": [
                _serialize_manga_comment(
                    c,
                    viewer_user_id=viewer_id,
                    reaction_counts=reaction_counts,
                    viewer_reactions=viewer_reactions,
                )
                for c in sorted_comments
            ],
        }
    )


@router.post("/{slug_url}/chapters/{volume}/{number}/comments", status_code=201)
async def create_manga_comment_route(
    request: Request,
    slug_url: str,
    volume: str,
    number: str,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
    page_number: Annotated[int, Form(ge=0, le=10000)] = 0,
    panel_index: Annotated[str, Form(max_length=16)] = "",
    body: Annotated[str, Form(max_length=4000)] = "",
    parent_comment_id: Annotated[str, Form(max_length=32)] = "",
    attachment: Annotated[UploadFile | None, File()] = None,
) -> JSONResponse:
    """Post a new comment or reply on a manga chapter (0), page (>0), or frame (panel_index)."""
    author = _require_manga_comment_author(request, user)
    parent_id: int | None = None
    if parent_comment_id.strip():
        try:
            parent_id = int(parent_comment_id.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="Некорректный идентификатор родителя"
            ) from exc

    parsed_panel: int | None = None
    if panel_index.strip():
        try:
            parsed_panel = int(panel_index.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Некорректный номер кадра") from exc

    attachment_path: str | None = None
    attachment_kind: str | None = None
    if attachment is not None and attachment.filename:
        try:
            attachment_path, attachment_kind = await save_comment_attachment(attachment)
        except CommentAttachmentError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        created = await create_manga_comment(
            conn,
            user_id=author.id,
            slug_url=slug_url,
            volume=volume,
            number=number,
            page_number=page_number,
            panel_index=parsed_panel,
            body=body,
            parent_comment_id=parent_id,
            attachment_path=attachment_path,
            attachment_kind=attachment_kind,
        )
    except ValueError as exc:
        if attachment_path:
            remove_comment_attachment(attachment_path)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return JSONResponse(
        {"comment": _serialize_manga_comment(created, viewer_user_id=author.id)},
        status_code=201,
    )


@router.post("/{slug_url}/comments/{comment_id}/reaction")
async def react_manga_comment_route(
    request: Request,
    slug_url: str,
    comment_id: int,
    payload: _MangaCommentReactionPayload,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    """Toggle like (+1) or dislike (-1) on a manga comment or review."""
    if user is None:
        if getattr(request.state, "active_ban", None) is not None:
            raise HTTPException(status_code=403, detail="Аккаунт заблокирован")
        raise HTTPException(status_code=401, detail="Войдите, чтобы оценивать комментарии")
    try:
        mine = await toggle_manga_comment_reaction(
            conn, user_id=user.id, comment_id=comment_id, value=payload.value
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    counts = await count_reactions_for_manga_comment(conn, comment_id)
    return JSONResponse(
        {
            "comment_id": comment_id,
            "likes": counts["like"],
            "dislikes": counts["dislike"],
            "my_reaction": mine,
        }
    )


@router.get("/{slug_url}/reviews")
async def get_manga_reviews_route(
    slug_url: str,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
    sort: Literal["popular", "newest"] = "popular",
) -> JSONResponse:
    """List title-level manga reviews (stored with volume='', number='', page_number=0)."""
    viewer_id = user.id if user is not None else None
    reviews = await list_manga_comments(
        conn, slug_url, "", "", 0, viewer_user_id=viewer_id
    )
    total = await count_manga_reviews(conn, slug_url)
    reaction_counts: dict[int, dict[str, int]] = {}
    viewer_reactions: dict[int, int] = {}
    if hasattr(conn, "execute"):
        reaction_counts = await count_reactions_for_manga_target(conn, slug_url, "", "", 0)
        if viewer_id is not None:
            viewer_reactions = await user_reactions_for_manga_target(
                conn, viewer_id, slug_url, "", "", 0
            )
    sorted_reviews = _sort_manga_comments(
        reviews, sort=sort, reaction_counts=reaction_counts
    )
    return JSONResponse(
        {
            "sort": sort,
            "count": total,
            "reviews": [
                _serialize_manga_comment(
                    r,
                    viewer_user_id=viewer_id,
                    reaction_counts=reaction_counts,
                    viewer_reactions=viewer_reactions,
                )
                for r in sorted_reviews
            ],
        }
    )


@router.post("/{slug_url}/reviews", status_code=201)
async def create_manga_review_route(
    request: Request,
    slug_url: str,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
    body: Annotated[str, Form(max_length=4000)] = "",
    parent_comment_id: Annotated[str, Form(max_length=32)] = "",
) -> JSONResponse:
    """Post a new title-level review or reply to a review on a manga title."""
    author = _require_manga_comment_author(request, user)
    parent_id: int | None = None
    if parent_comment_id.strip():
        try:
            parent_id = int(parent_comment_id.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="Некорректный идентификатор родителя"
            ) from exc

    try:
        created = await create_manga_comment(
            conn,
            user_id=author.id,
            slug_url=slug_url,
            volume="",
            number="",
            page_number=0,
            body=body,
            parent_comment_id=parent_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return JSONResponse(
        {"review": _serialize_manga_comment(created, viewer_user_id=author.id)},
        status_code=201,
    )


@router.patch("/{slug_url}/comments/{comment_id}")
async def edit_manga_comment_route(
    request: Request,
    slug_url: str,
    comment_id: int,
    payload: _MangaCommentEditPayload,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    author = _require_manga_comment_author(request, user)
    try:
        updated = await edit_manga_comment(
            conn, comment_id=comment_id, user_id=author.id, body=payload.body
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse({"comment": _serialize_manga_comment(updated, viewer_user_id=author.id)})


@router.delete("/{slug_url}/comments/{comment_id}")
async def delete_manga_comment_route(
    request: Request,
    slug_url: str,
    comment_id: int,
    user: Annotated[User | None, Depends(get_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
) -> JSONResponse:
    author = _require_manga_comment_author(request, user)
    try:
        removed_attachment = await delete_manga_comment(
            conn, comment_id=comment_id, user_id=author.id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if removed_attachment:
        remove_comment_attachment(removed_attachment)
    return JSONResponse({"deleted": True, "id": comment_id})
