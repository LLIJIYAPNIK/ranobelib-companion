"""Personal library: add/remove a title, list what's in it (the "Читаю" tab)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from psycopg import AsyncConnection
from psycopg import Error as PsycopgError
from ranobelib import RanobeLibError
from ranobelib.models import Genre, Label

from app.auth.dependencies import get_current_user, require_current_user
from app.book_focus import BookFocus, book_focus
from app.config import get_settings
from app.db.anime_library import anime_library_aliases
from app.db.connection import connection, get_connection
from app.db.library import (
    LibraryEntry,
    add_entry,
    get_currently_reading_entries,
    get_entry,
    library_slugs,
    list_entries,
    remove_entry,
    set_default_translation_index,
)
from app.db.manga_progress import manga_library_slugs
from app.db.user_titles import UserTitle, list_user_titles
from app.db.users import User
from app.reading_progress import reading_progress_percent
from app.services.catalog import (
    SEARCH_SORT,
    get_catalog,
    list_catalog_titles,
    list_countries,
    list_genres,
    list_statuses,
    pick_random_title,
    suggest_titles,
)
from app.services.client import open_client
from app.services.client import open_client as _default_open_client
from app.services.titles import TitleDetails, cached_title_info, cached_title_info_and_toc
from app.services.unified_catalog import (
    fetch_anime_unified_items,
    fetch_manga_unified_items,
    interleave_suggestions,
    interleave_unified_items,
    ranobe_title_to_unified,
    suggest_anime_items,
    suggest_manga_items,
)
from app.services.unified_library import enrich_ranobe_item, merge_unified_library_items
from app.templating import templates

router = APIRouter(prefix="/library")
# PR 292 (wave 36): the catalog is its own top-level page now, next to /library rather
# than under it - its handlers live here with the rest of the library/catalog code.
catalog_router = APIRouter(prefix="/catalog")

# Catalog.list_titles()'s own known-accepted `sort` values (see its docstring - the SDK
# doesn't validate `sort` itself, so this is only for the dropdown, not enforced here).
DEFAULT_CATALOG_SORT = "last_chapter_at"
CATALOG_SORT_OPTIONS = {
    "last_chapter_at": "По обновлению",
    "name": "По названию",
    "created_at": "По дате добавления",
    "views": "По просмотрам",
    "chap_count": "По числу глав",
    "rate_avg": "По рейтингу",
    "random": "Случайно",
}


def _default_sort(query: str | None) -> str:
    """Issue 399: the sort when none was picked - by popularity (SEARCH_SORT) for a
    search by name, by the last chapter (DEFAULT_CATALOG_SORT) for the listing itself."""
    return SEARCH_SORT if (query or "").strip() else DEFAULT_CATALOG_SORT


# PR 303: the «Количество глав» thresholds - CatalogDesktop/CatalogMobile's own presets,
# a UI choice like the sort labels above, not domain data. Sent as `min_chapters`
# (Catalog.list_titles(min_chapters=...), SDK >=0.12.0); 0 is «Любое», no filter.
CATALOG_MIN_CHAPTERS_OPTIONS = (100, 500, 1000)


@dataclass(frozen=True)
class CatalogSection:
    """One of the catalog's sections («Разделы»): with nothing asked, the catalog opens
    on one of these - each one a plain Catalog.list_titles() listing, cut its own way. A
    UI choice like the sort labels above, not domain data."""

    key: str
    title: str
    note: str
    sort: str
    statuses: tuple[int, ...] = ()
    min_chapters: int = 0


DEFAULT_CATALOG_SECTION = "fresh"
# «Завершённые» filters by the status list_statuses() labels «Завершён» - found by its
# label there rather than a hardcoded id; with no such status the section isn't offered.
_FINISHED_STATUS_LABEL = "Завершён"
_LONG_READ_CHAPTERS = 500


def _catalog_sections(all_statuses: list[Label]) -> list[CatalogSection]:
    finished = tuple(s.id for s in all_statuses if s.label == _FINISHED_STATUS_LABEL)
    sections = [
        CatalogSection(
            "fresh", "Свежие обновления", "по дате последней главы", DEFAULT_CATALOG_SORT
        ),
        CatalogSection("new", "Новое в каталоге", "по дате добавления", "created_at"),
    ]
    if finished:
        sections.append(
            CatalogSection("done", "Завершённые", "можно читать до конца", "views", finished)
        )
    sections.append(
        CatalogSection(
            "long",
            "Надолго",
            f"от {_LONG_READ_CHAPTERS} глав",
            "chap_count",
            min_chapters=_LONG_READ_CHAPTERS,
        )
    )
    return sections


def _is_editorial(
    query: str | None,
    sort: str,
    genres: list[int],
    countries: list[int],
    tags: list[int],
    statuses: list[int],
    min_chapters: int,
) -> bool:
    """PR 295 (Catalog handoff.md): the catalog's default "editorial" mode - no search,
    the default sort and no filter - shows the sections («Разделы»); anything else is the
    "results" mode, a plain listing of exactly what was asked for plus the criteria chips."""
    return (
        not (query or "").strip()
        and sort == DEFAULT_CATALOG_SORT
        and not genres
        and not countries
        and not tags
        and not statuses
        and not min_chapters
    )


@router.get("", response_model=None)
async def show_library(
    request: Request,
    user: Annotated[User | None, Depends(get_current_user)],
    tab: str | None = None,
    kind: str | None = None,
) -> HTMLResponse | RedirectResponse:
    """Viewing the library page itself doesn't require an account - only an anonymous
    visitor can't have a personal reading list, so that's the one thing the page won't
    show them (library.html prompts them to log in/register instead of the list). conn is
    checked out below, not taken as a route-level Depends(get_connection) parameter, so an
    anonymous visitor never checks one out of the pool at all (see get_current_user()'s
    own docstring for the same reasoning).

    `tab` is no longer a view of this page (PR 293, Catalog handoff.md): old links keep
    working through a redirect - `?tab=all` to the catalog (any other query parameters
    kept), every other value (`reading`, `favorites`, `fav`, ...) to the plain library."""
    if tab is not None:
        if tab == "all":
            rest = [(k, v) for k, v in request.query_params.multi_items() if k != "tab"]
            url = f"/catalog?{urlencode(rest)}" if rest else "/catalog"
            return RedirectResponse(url=url, status_code=301)
        return RedirectResponse(url="/library", status_code=301)
    active_kind = kind if kind in ("ranobe", "manga", "anime") else "all"
    if user is None:
        # A guest has no library to count - the switch renders without a number.
        context = {
            **_library_context([], {}, active_kind=active_kind),
            "library_count": None,
        }
        return templates.TemplateResponse(request, "library.html", context)
    async with connection() as conn:
        ranobe_items = await library_items_for_user(user, conn)
        items = await merge_unified_library_items(ranobe_items, user, conn)
        user_titles = (
            await list_user_titles(conn, user.id) if get_settings().user_titles_enabled else []
        )
    # Each Ranobe book's place among its chapters (and so which shelf it stands on):
    # Manga and Anime items already carry their computed shelf & progress.
    ranobe_focus_items = [item for item in items if item.get("kind", "ranobe") == "ranobe"]
    sem = asyncio.Semaphore(8)

    async def _bounded_focus(item: dict[str, object]) -> BookFocus | None:
        async with sem:
            return await book_focus(item, limit=0)

    focus_results = await asyncio.gather(*(_bounded_focus(item) for item in ranobe_focus_items))
    focus = {
        item["entry"].slug_url: result  # type: ignore[union-attr]
        for item, result in zip(ranobe_focus_items, focus_results, strict=True)
    }
    return templates.TemplateResponse(
        request,
        "library.html",
        _library_context(items, focus, user_titles=user_titles, active_kind=active_kind),
    )


@router.get("/favorites")
async def redirect_favorites() -> RedirectResponse:
    """The old "Избранное" page address (PR 293) - the plain library now."""
    return RedirectResponse(url="/library", status_code=301)


@router.get("/catalog")
@router.get("/catalog/page")
@router.get("/catalog/random")
async def redirect_old_catalog(request: Request) -> RedirectResponse:
    """The catalog's addresses before PR 292 moved it to /catalog - same path minus the
    /library prefix, with the query string passed through untouched (filters, search,
    sort and page all survive)."""
    path = request.url.path.removeprefix("/library")
    query = request.url.query
    return RedirectResponse(url=f"{path}?{query}" if query else path, status_code=301)


# «Полки»: the library's shelves, in this order. A title stands on exactly one.
LIBRARY_SHELVES = (("reading", "Читаю"), ("new", "Не начаты"), ("done", "Дочитаны"))


def _shelf_of(entry: LibraryEntry, focus: BookFocus | None) -> str:
    """Never opened - «Не начаты»; on the last chapter there is - «Дочитаны» (an ongoing
    title goes back to «Читаю» by itself once a new chapter comes out); otherwise «Читаю».
    Without the SDK's chapters (ranobelib.me unreachable) an opened title stays in «Читаю»."""
    if entry.last_read_volume is None:
        return "new"
    if focus is not None and focus.finished:
        return "done"
    return "reading"


def _library_context(
    items: list[dict[str, object]],
    focus: dict[str, BookFocus | None],
    user_titles: list[UserTitle] | None = None,
    active_kind: str = "all",
) -> dict[str, object]:
    """The unified library page's context (Ranobe + Manga + Anime) in "most recently
    touched first" order: «Полки» - the titles on shelves by progress, each shelf keeping
    that order (the page filters by format/shelf and re-sorts on the client)."""
    today = datetime.now(UTC).date()
    shelves: dict[str, list[dict[str, object]]] = {key: [] for key, _ in LIBRARY_SHELVES}
    kind_counts = {"all": len(items), "ranobe": 0, "manga": 0, "anime": 0}
    for raw_item in items:
        item = raw_item if "kind" in raw_item else enrich_ranobe_item(raw_item)
        kind = str(item.get("kind", "ranobe"))
        if kind in kind_counts:
            kind_counts[kind] += 1
        entry = item["entry"]
        book = focus.get(entry.slug_url) if kind == "ranobe" else None  # type: ignore[union-attr]
        shelf = (
            str(item["shelf"])
            if kind != "ranobe" and item.get("shelf") in shelves
            else _shelf_of(entry, book)  # type: ignore[arg-type]
        )
        shelves[shelf].append(
            {
                **item,
                "focus": book,
                "shelf": shelf,
                "last_read_label": _last_read_label(entry.last_read_at, today, kind=kind),  # type: ignore[union-attr]
                "added_label": _added_label(entry.added_at, today),  # type: ignore[union-attr]
            }
        )
    return {
        "active_nav": "library",
        "active_tab": "library",
        "active_kind": active_kind,
        "kind_counts": kind_counts,
        "items": items,
        "shelves": [
            {"key": key, "title": title, "titles": shelves[key]} for key, title in LIBRARY_SHELVES
        ],
        # PR 294: the «Библиотека» switch item counts every title, started or not.
        "library_count": len(items),
        "user_titles": user_titles or [],
    }


_MONTHS_GENITIVE = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)


def _last_read_label(
    last_read_at: str | None, today: date, *, kind: str = "ranobe"
) -> str | None:
    """The line under a "Читаю" card: "Читали сегодня" / "Смотрели сегодня" etc."""
    if last_read_at is None:
        return None
    read_at = datetime.fromisoformat(last_read_at)
    if read_at.tzinfo is None:
        read_at = read_at.replace(tzinfo=UTC)
    read_on = read_at.astimezone(UTC).date()
    verb_today = "Смотрели сегодня" if kind == "anime" else "Читали сегодня"
    verb_yesterday = "Смотрели вчера" if kind == "anime" else "Читали вчера"
    verb_date = "Последний просмотр" if kind == "anime" else "Последнее чтение"
    if read_on == today:
        return verb_today
    if read_on == today - timedelta(days=1):
        return verb_yesterday
    label = f"{verb_date} {read_on.day} {_MONTHS_GENITIVE[read_on.month - 1]}"
    if read_on.year != today.year:
        label += f" {read_on.year}"
    return label


def _added_label(added_at: str, today: date) -> str:
    """The line under a «Не начаты» book: "Добавлен сегодня", "Добавлен вчера" or
    "Добавлен 25 октября" - the same UTC calendar dates as _last_read_label()."""
    added = datetime.fromisoformat(added_at)
    if added.tzinfo is None:
        added = added.replace(tzinfo=UTC)
    added_on = added.astimezone(UTC).date()
    if added_on == today:
        return "Добавлен сегодня"
    if added_on == today - timedelta(days=1):
        return "Добавлен вчера"
    label = f"Добавлен {added_on.day} {_MONTHS_GENITIVE[added_on.month - 1]}"
    if added_on.year != today.year:
        label += f" {added_on.year}"
    return label


def _parse_int_list(values: list[str]) -> list[int]:
    out: list[int] = []
    for raw in values:
        try:
            out.append(int(raw))
        except (TypeError, ValueError):
            continue
    return out


def _parse_non_negative_int(raw: str | None) -> int:
    if raw is None or not raw.strip():
        return 0
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Некорректное число глав") from exc
    if val < 0:
        raise HTTPException(status_code=422, detail="Число глав не может быть отрицательным")
    return val


async def _unified_library_sets(
    user: User | None,
) -> tuple[set[str] | None, set[str] | None, set[str] | None, int | None]:
    """Return ``(ranobe_slugs, manga_slugs, anime_aliases, total_count)`` for ``user``."""
    if user is None:
        return None, None, None, None
    ranobe_set: set[str] | None = None
    manga_set: set[str] = set()
    anime_set: set[str] = set()
    try:
        async with connection() as conn:
            ranobe_set = await library_slugs(conn, user.id)
            if hasattr(conn, "execute"):
                manga_set = await manga_library_slugs(conn, user.id)
                anime_set = await anime_library_aliases(conn, user.id)
    except (PsycopgError, AttributeError, RuntimeError):
        if ranobe_set is None:
            ranobe_set = await _in_library(user)
    if ranobe_set is None:
        return None, None, None, None
    total = len(ranobe_set) + len(manga_set) + len(anime_set)
    return ranobe_set, manga_set, anime_set, total


@catalog_router.get("", response_model=None)
async def show_catalog(
    request: Request,
    user: Annotated[User | None, Depends(get_current_user)],
    kind: str | None = None,
    query: str | None = None,
    sort: str | None = None,
    genres: Annotated[list[int] | None, Query()] = None,
    countries: Annotated[list[int] | None, Query()] = None,
    tags: Annotated[list[int] | None, Query()] = None,
    statuses: Annotated[list[int] | None, Query()] = None,
    min_chapters: str | None = None,
    tag_name: str | None = None,
    section: str = DEFAULT_CATALOG_SECTION,
    page: Annotated[int, Query(ge=1)] = 1,
    random_empty: bool = False,
) -> Response:
    """Unified transparent catalog across Ranobe, Manga, and Anime.

    ``kind`` selects the view: ``all`` (default mixed wall + cross-source search and genre
    mapping), ``ranobe``, ``manga``, or ``anime``. Legacy ``/manga`` and ``/anime`` routes
    redirect here with ``kind=manga`` / ``kind=anime``.
    """
    in_library, manga_in_library, anime_in_library, library_count = await _unified_library_sets(
        user
    )

    if kind == "manga":
        from app.api.manga import render_manga_catalog_view

        qp = request.query_params
        return await render_manga_catalog_view(
            request,
            user,
            query=qp.get("query"),
            sort=qp.get("sort"),
            section=qp.get("section"),
            genres=_parse_int_list(qp.getlist("genres")) or None,
            countries=_parse_int_list(qp.getlist("countries")) or None,
            statuses=_parse_int_list(qp.getlist("statuses")) or None,
            min_chapters=qp.get("min_chapters"),
            page=page,
            random_empty=random_empty,
            library_count=library_count,
        )

    if kind == "anime":
        from app.api.anime import render_anime_catalog_view

        qp = request.query_params
        return await render_anime_catalog_view(
            request,
            user,
            query=qp.get("query"),
            sorting=qp.get("sorting"),
            section=qp.get("section"),
            genres=_parse_int_list(qp.getlist("genres")) or None,
            types=qp.getlist("types") or None,
            seasons=qp.getlist("seasons") or None,
            age_ratings=qp.getlist("age_ratings") or None,
            publish_statuses=qp.getlist("publish_statuses") or None,
            production_statuses=qp.getlist("production_statuses") or None,
            year_from=qp.get("year_from"),
            year_to=qp.get("year_to"),
            page=page,
            random_empty=random_empty,
            library_count=library_count,
        )

    min_chapters_int = _parse_non_negative_int(min_chapters)
    genres = genres or []
    countries = countries or []
    tags = tags or []
    statuses = statuses or []
    # Issue 399: no sort given (or an empty one) is "the default for what's asked" - most
    # viewed first for a search, the last chapter for the listing; a picked one stays.
    default_sort = _default_sort(query)
    sort_picked = bool(sort)
    sort = sort or default_sort
    if sort == "random":
        params = _catalog_filter_params(
            query, genres, countries, tags, tag_name, statuses, min_chapters_int
        )
        return RedirectResponse(url=f"/catalog/random?{urlencode(params)}", status_code=303)

    all_genres, all_countries, all_statuses = await asyncio.gather(
        list_genres(),
        list_countries(),
        list_statuses(),
    )
    editorial = _is_editorial(query, sort, genres, countries, tags, statuses, min_chapters_int)
    sections = _catalog_sections(all_statuses)
    current = next((s for s in sections if s.key == section), sections[0]) if editorial else None
    listed = {
        "sort": current.sort if current else sort,
        "statuses": list(current.statuses) if current else statuses,
        "min_chapters": current.min_chapters if current else min_chapters_int,
    }
    sort_kept = sort_picked or (current is not None and current.key != DEFAULT_CATALOG_SECTION)

    has_ranobe_only_filters = bool(countries or tags or statuses or min_chapters_int)
    catalog_kind = "ranobe" if (kind == "ranobe" or has_ranobe_only_filters) else "all"

    genre_names_by_id = {genre.id: genre.name for genre in all_genres}
    country_names_by_id = {c.id: c.name for c in all_countries}
    selected_tag_names = (
        [tag_name] if len(tags) == 1 and tag_name else [str(t) for t in tags]
    )
    selected_genre_names = [genre_names_by_id.get(g, str(g)) for g in genres]
    selected_country_names = [country_names_by_id.get(c, str(c)) for c in countries]
    status_labels_by_id = {s.id: s.label for s in all_statuses}
    selected_status_labels = [status_labels_by_id.get(s, str(s)) for s in statuses]

    async def _fetch_ranobe():
        async with get_catalog() as catalog:
            return await list_catalog_titles(
                catalog,
                page=page,
                query=query or None,
                sort=listed["sort"],
                genres=genres,
                countries=countries,
                tags=tags,
                statuses=listed["statuses"],
                min_chapters=listed["min_chapters"] or None,
            )

    if catalog_kind == "all":
        result, (manga_cards, manga_next), (anime_cards, anime_next) = await asyncio.gather(
            _fetch_ranobe(),
            fetch_manga_unified_items(
                page=page,
                query=query or None,
                sort=listed["sort"],
                genre_names=selected_genre_names,
                in_library=manga_in_library,
            ),
            fetch_anime_unified_items(
                page=page,
                query=query or None,
                sort=listed["sort"],
                genre_names=selected_genre_names,
                in_library=anime_in_library,
            ),
        )
        ranobe_cards = [ranobe_title_to_unified(t, in_library=in_library) for t in result.items]
        items: list[object] = list(interleave_unified_items(ranobe_cards, manga_cards, anime_cards))
        has_next_page = bool(result.has_next_page or manga_next or anime_next)
        show_kind_badge = bool(manga_cards or anime_cards)
    else:
        result = await _fetch_ranobe()
        items = [ranobe_title_to_unified(t, in_library=in_library) for t in result.items]
        has_next_page = bool(result.has_next_page)
        show_kind_badge = False

    return templates.TemplateResponse(
        request,
        "catalog.html",
        {
            "active_nav": "library",
            "active_tab": "catalog",
            "catalog_kind": catalog_kind,
            "show_kind_badge": show_kind_badge,
            "items": items,
            "has_next_page": has_next_page,
            "page": page,
            "sections": sections if editorial else [],
            "section": current,
            "listed": listed,
            "genre_links": _genre_links(
                all_genres,
                query,
                sort,
                default_sort,
                genres,
                countries,
                tags,
                tag_name,
                statuses,
                min_chapters_int,
            ),
            "random_params": urlencode(
                _catalog_filter_params(
                    query, genres, countries, tags, tag_name, statuses, min_chapters_int
                )
            ),
            "query": query,
            "sort": sort,
            "default_sort": default_sort,
            "sort_kept": sort_kept,
            "sort_options": CATALOG_SORT_OPTIONS,
            "all_genres": all_genres,
            "genres": genres,
            "selected_genre_names": selected_genre_names,
            "all_countries": all_countries,
            "countries": countries,
            "selected_country_names": selected_country_names,
            "all_statuses": all_statuses,
            "statuses": statuses,
            "min_chapters": min_chapters_int,
            "min_chapters_options": CATALOG_MIN_CHAPTERS_OPTIONS,
            "tags": tags,
            "selected_tag_names": selected_tag_names,
            "tag_name": tag_name,
            "random_empty": random_empty,
            "editorial": editorial,
            "criteria_chips": []
            if editorial
            else _criteria_chips(
                query=query,
                sort=sort,
                default_sort=default_sort,
                genres=genres,
                countries=countries,
                tags=tags,
                tag_name=tag_name,
                statuses=statuses,
                min_chapters=min_chapters_int,
                status_labels=selected_status_labels,
                genre_names=selected_genre_names,
                country_names=selected_country_names,
                tag_names=selected_tag_names,
            ),
            "library_count": library_count,
            "in_library": in_library,
        },
    )


@catalog_router.get("/suggest")
async def suggest_catalog_titles(
    query: str = "",
    limit: Annotated[int, Query(ge=1, le=10)] = 8,
    kind: Literal["all", "ranobe", "manga", "anime"] = "all",
) -> JSONResponse:
    """Issue 394 + Unified Search: live suggestions across Ranobe, Manga, and Anime."""
    cleaned = query.strip()

    def _build_ranobe_items(titles: list, *, include_kind: bool) -> list[dict[str, object]]:
        out: list[dict[str, object]] = []
        for title in titles:
            name = title.rus_name or title.name
            facts = [
                title.status.label if title.status else None,
                title.country.name if title.country else None,
            ]
            item_dict: dict[str, object] = {
                "slug_url": title.slug_url,
                "url": f"/titles/{title.slug_url}",
                "name": name,
                "alt_names": list(
                    dict.fromkeys(n for n in (title.eng_name, title.name) if n and n != name)
                ),
                "cover": title.cover.thumbnail or title.cover.md or title.cover.default,
                "meta": " · ".join(f for f in facts if f),
            }
            if include_kind:
                item_dict["kind"] = "ranobe"
                item_dict["kind_label"] = "Ранобэ"
            out.append(item_dict)
        return out

    if kind == "manga":
        items: list[dict[str, object]] = list(await suggest_manga_items(query, limit))
        all_url = f"/catalog?{urlencode({'kind': 'manga', 'query': cleaned})}"
    elif kind == "anime":
        items = list(await suggest_anime_items(query, limit))
        all_url = f"/catalog?{urlencode({'kind': 'anime', 'query': cleaned})}"
    elif kind == "ranobe":
        titles = await suggest_titles(query, limit)
        items = _build_ranobe_items(titles, include_kind=False)[:limit]
        all_url = f"/catalog?{urlencode({'kind': 'ranobe', 'query': cleaned})}"
    else:
        titles, manga_items, anime_items = await asyncio.gather(
            suggest_titles(query, limit),
            suggest_manga_items(query, min(4, limit)),
            suggest_anime_items(query, min(4, limit)),
        )
        has_other_kinds = bool(manga_items or anime_items)
        ranobe_items = _build_ranobe_items(titles, include_kind=has_other_kinds)
        items = (
            interleave_suggestions(ranobe_items, manga_items, anime_items, limit)
            if has_other_kinds
            else ranobe_items[:limit]
        )
        all_url = f"/catalog?{urlencode({'query': cleaned})}"

    return JSONResponse(
        {
            "query": cleaned,
            "kind": kind,
            "items": items,
            "all_url": all_url,
        },
        headers={"Cache-Control": "private, max-age=60"},
    )


@catalog_router.get("/random")
async def random_catalog_title(
    query: str | None = None,
    genres: Annotated[list[int] | None, Query()] = None,
    countries: Annotated[list[int] | None, Query()] = None,
    tags: Annotated[list[int] | None, Query()] = None,
    statuses: Annotated[list[int] | None, Query()] = None,
    min_chapters: Annotated[int, Query(ge=0)] = 0,
    tag_name: str | None = None,
) -> RedirectResponse:
    """PR 230, "Случайно": straight to one random title matching the current filters,
    not the catalog list reshuffled (what `sort=random` alone gives - Ошибка 6). If the
    filters match nothing, back to the catalog with those same filters and a
    "nothing found" notice (`random_empty`) instead of an error page."""
    genres = genres or []
    countries = countries or []
    tags = tags or []
    statuses = statuses or []
    async with get_catalog() as catalog:
        title = await pick_random_title(
            catalog,
            query=query or None,
            genres=genres,
            countries=countries,
            tags=tags,
            statuses=statuses,
            min_chapters=min_chapters or None,
        )
    if title is not None:
        return RedirectResponse(url=f"/titles/{title.slug_url}", status_code=303)
    params = _catalog_filter_params(
        query, genres, countries, tags, tag_name, statuses, min_chapters
    )
    params.append(("random_empty", "1"))
    return RedirectResponse(url=f"/catalog?{urlencode(params)}", status_code=303)


def _criteria_chips(
    *,
    query: str | None,
    sort: str,
    default_sort: str,
    genres: list[int],
    countries: list[int],
    tags: list[int],
    tag_name: str | None,
    statuses: list[int],
    min_chapters: int,
    status_labels: list[str],
    genre_names: list[str],
    country_names: list[str],
    tag_names: list[str],
) -> list[dict[str, str]]:
    """PR 295: the results mode's row of active criteria (Catalog handoff.md) - search,
    a non-default sort, each status and the chapter threshold (PR 303), each genre,
    country and tag. Each chip links to /catalog with every criterion but its own, so a
    click drops just that one; with none left the catalog is back in the editorial mode."""
    criteria: list[tuple[str, list[tuple[str, str | int]]]] = []
    if (query or "").strip():
        criteria.append((f"«{query.strip()}»", [("query", query.strip())]))  # type: ignore[union-attr]
    # A sort other than the default for what's asked (issue 399: by popularity for a
    # search) - dropping its chip goes back to that default.
    if sort != default_sort:
        criteria.append((CATALOG_SORT_OPTIONS.get(sort, sort), [("sort", sort)]))
    criteria += [
        (label, [("statuses", s)]) for s, label in zip(statuses, status_labels, strict=True)
    ]
    if min_chapters:
        criteria.append((f"от {min_chapters} глав", [("min_chapters", min_chapters)]))
    criteria += [(name, [("genres", g)]) for g, name in zip(genres, genre_names, strict=True)]
    criteria += [
        (name, [("countries", c)]) for c, name in zip(countries, country_names, strict=True)
    ]
    # tag_name only names a lone tag (see show_catalog) - it goes with that tag's chip.
    tag_extra: list[tuple[str, str | int]] = (
        [("tag_name", tag_name)] if tag_name and len(tags) == 1 else []
    )
    criteria += [
        (name, [("tags", t), *tag_extra]) for t, name in zip(tags, tag_names, strict=True)
    ]
    chips = []
    for index, (label, _) in enumerate(criteria):
        rest = [param for i, (_, params) in enumerate(criteria) if i != index for param in params]
        href = f"/catalog?{urlencode(rest)}" if rest else "/catalog"
        chips.append({"label": label, "href": href})
    return chips


def _genre_links(
    all_genres: list[Genre],
    query: str | None,
    sort: str,
    default_sort: str,
    genres: list[int],
    countries: list[int],
    tags: list[int],
    tag_name: str | None,
    statuses: list[int],
    min_chapters: int,
) -> dict[int, str]:
    """The genre bar: for each genre, the catalog with that genre added - or dropped,
    if it is on already - and every other criterion as it is."""
    base: list[tuple[str, str | int]] = [("sort", sort)] if sort != default_sort else []
    links = {}
    for genre in all_genres:
        chosen = [g for g in genres if g != genre.id] if genre.id in genres else [*genres, genre.id]
        params = base + _catalog_filter_params(
            query, chosen, countries, tags, tag_name, statuses, min_chapters
        )
        links[genre.id] = f"/catalog?{urlencode(params)}" if params else "/catalog"
    return links


def _catalog_filter_params(
    query: str | None,
    genres: list[int],
    countries: list[int],
    tags: list[int],
    tag_name: str | None,
    statuses: list[int],
    min_chapters: int,
) -> list[tuple[str, str | int]]:
    params: list[tuple[str, str | int]] = []
    if query:
        params.append(("query", query))
    params += [("genres", g) for g in genres]
    params += [("countries", c) for c in countries]
    params += [("tags", t) for t in tags]
    params += [("statuses", s) for s in statuses]
    if min_chapters:
        params.append(("min_chapters", min_chapters))
    if tag_name:
        params.append(("tag_name", tag_name))
    return params


async def _in_library(user: User | None) -> set[str] | None:
    """PR 298: the slug_urls already in the visitor's library - the «В библиотеку» /
    «В библиотеке» state of each catalog card; None for a guest (no toggle, a login
    link). Checked out only for a logged-in visitor (same reasoning as show_library)."""
    if user is None:
        return None
    async with connection() as conn:
        return await library_slugs(conn, user.id)


@catalog_router.get("/page", response_model=None)
async def catalog_page_fragment(
    request: Request,
    user: Annotated[User | None, Depends(get_current_user)],
    kind: str | None = None,
    query: str | None = None,
    sort: str | None = None,
    genres: Annotated[list[int] | None, Query()] = None,
    countries: Annotated[list[int] | None, Query()] = None,
    tags: Annotated[list[int] | None, Query()] = None,
    statuses: Annotated[list[int] | None, Query()] = None,
    min_chapters: Annotated[int, Query(ge=0)] = 0,
    page: Annotated[int, Query(ge=1)] = 1,
) -> Response:
    """Just the card markup, no base.html - what catalog-scroll.js fetches and appends."""
    effective_sort = sort or _default_sort(query)
    in_library, manga_in_library, anime_in_library, _ = await _unified_library_sets(user)
    use_unified = kind != "ranobe" and not (countries or tags or statuses or min_chapters)

    async def _fetch_ranobe():
        async with get_catalog() as catalog:
            return await list_catalog_titles(
                catalog,
                page=page,
                query=query or None,
                sort=effective_sort,
                genres=genres or [],
                countries=countries or [],
                tags=tags or [],
                statuses=statuses or [],
                min_chapters=min_chapters or None,
            )

    if use_unified:
        selected_genre_names: list[str] = []
        if genres:
            all_genres = await list_genres()
            by_id = {g.id: g.name for g in all_genres}
            selected_genre_names = [by_id[g] for g in genres if g in by_id]
        result, (manga_cards, manga_next), (anime_cards, anime_next) = await asyncio.gather(
            _fetch_ranobe(),
            fetch_manga_unified_items(
                page=page,
                query=query or None,
                sort=effective_sort,
                genre_names=selected_genre_names,
                in_library=manga_in_library,
            ),
            fetch_anime_unified_items(
                page=page,
                query=query or None,
                sort=effective_sort,
                genre_names=selected_genre_names,
                in_library=anime_in_library,
            ),
        )
        ranobe_cards = [ranobe_title_to_unified(t, in_library=in_library) for t in result.items]
        cards = list(interleave_unified_items(ranobe_cards, manga_cards, anime_cards))
        has_next = bool(result.has_next_page or manga_next or anime_next)
        show_kind_badge = bool(manga_cards or anime_cards)
    else:
        result = await _fetch_ranobe()
        cards = [ranobe_title_to_unified(t, in_library=in_library) for t in result.items]
        has_next = bool(result.has_next_page)
        show_kind_badge = False

    response = templates.TemplateResponse(
        request,
        "_catalog_cards.html",
        {
            "items": cards,
            "in_library": in_library,
            "show_kind_badge": show_kind_badge,
        },
    )
    response.headers["X-Has-Next-Page"] = "true" if has_next else "false"
    return response


def _wants_json(request: Request) -> bool:
    """PR 298: the library card menu and the catalog's «В библиотеку» toggle call add /
    remove with fetch() and `Accept: application/json` - they get the new state back
    instead of the redirect a plain form post follows."""
    return "application/json" in request.headers.get("accept", "")


@router.post("/{slug_url}/add", response_model=None)
async def add_to_library(
    request: Request,
    slug_url: str,
    user: Annotated[User, Depends(require_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
    next: Annotated[str | None, Form()] = None,
) -> Response:
    async with open_client(slug_url) as lib:
        await lib.get_info()  # 404s via the usual TitleNotFoundError mapping if bogus
    await add_entry(conn, user.id, slug_url)
    if _wants_json(request):
        return JSONResponse({"in_library": True})
    return RedirectResponse(url=_safe_next(next, f"/titles/{slug_url}"), status_code=303)


@router.post("/{slug_url}/remove", response_model=None)
async def remove_from_library(
    request: Request,
    slug_url: str,
    user: Annotated[User, Depends(require_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
    next: Annotated[str | None, Form()] = None,
) -> Response:
    await remove_entry(conn, user.id, slug_url)
    if _wants_json(request):
        return JSONResponse({"in_library": False})
    return RedirectResponse(url=_safe_next(next, "/library"), status_code=303)


@router.post("/{slug_url}/default-translation")
async def set_title_default_translation(
    slug_url: str,
    user: Annotated[User, Depends(require_current_user)],
    conn: Annotated[AsyncConnection, Depends(get_connection)],
    translation_index: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """The dropdown next to .title-credits's "N глав несколько переводов" note (PR 205) -
    an empty `translation_index` (the "Спрашивать каждый раз" option) clears the saved
    default back to None, same as never having set one. Requires the title already being
    in the library (404 otherwise) - there's nowhere else to persist
    this per-user choice, see set_default_translation_index()'s own docstring."""
    entry = await get_entry(conn, user.id, slug_url)
    if entry is None:
        raise HTTPException(status_code=404, detail="Тайтл не в библиотеке")
    if translation_index == "":
        parsed_index = None
    else:
        try:
            parsed_index = int(translation_index)
        except ValueError:
            raise HTTPException(status_code=422, detail="Некорректный вариант перевода") from None
    await set_default_translation_index(conn, user.id, slug_url, parsed_index)
    return RedirectResponse(url=f"/titles/{slug_url}", status_code=303)


def _safe_next(next_url: str | None, default: str) -> str:
    """Only a same-site path is accepted as a redirect target - `next` comes straight
    from the request body, so anything else (an absolute URL, `//evil.example`) would be
    an open redirect."""
    if next_url and next_url.startswith("/") and not next_url.startswith("//"):
        return next_url
    return default


async def library_items_for_user(
    user: User,
    conn: AsyncConnection,
    *,
    entries: list[LibraryEntry] | None = None,
) -> list[dict[str, object]]:
    """Each entry's display name/cover/reading-progress, fetched fresh through the SDK
    (backed by both the SDK disk cache and short in-memory title/TOC cache) rather than
    stored in our own DB, which would duplicate SDK response data. A title that's gone/
    unreachable on ranobelib.me doesn't take the whole page down with it - it just renders
    with its slug_url as a fallback label instead of a name, and no cover/progress.

    Public (not prefixed `_`) so app/api/profile.py (PR 122) can reuse it for the "Читает
    сейчас"/"Библиотека" sections on a profile page, instead of re-fetching the same SDK
    data through a second code path.
    """
    if entries is None:
        entries = await list_entries(conn, user.id)
    if not entries:
        return []

    sem = asyncio.Semaphore(8)
    use_cache = open_client is _default_open_client

    async def _enrich(entry: LibraryEntry) -> dict[str, object]:
        name: str | None = None
        cover_url: str | None = None
        progress_percent: int | None = None
        prefetched_details: TitleDetails | None = None
        async with sem:
            try:
                if use_cache:
                    if entry.last_read_volume is not None:
                        title, volumes = await cached_title_info_and_toc(entry.slug_url)
                        name = title.rus_name or title.name
                        cover_url = title.cover.default or title.cover.md or title.cover.thumbnail
                        progress_percent = reading_progress_percent(
                            volumes, entry.last_read_volume, entry.last_read_number
                        )
                        prefetched_details = TitleDetails(
                            name=name,
                            cover_url=cover_url,
                            status=title.status.label if title.status else None,
                            volumes=volumes,
                            summary=title.summary,
                        )
                    else:
                        title = await cached_title_info(entry.slug_url)
                        name = title.rus_name or title.name
                        cover_url = title.cover.default or title.cover.md or title.cover.thumbnail
                else:
                    async with open_client(entry.slug_url) as lib:
                        title = await lib.get_info()
                        name = title.rus_name or title.name
                        cover_url = title.cover.default or title.cover.md or title.cover.thumbnail
                        # Only worth the extra fetch once there's a recorded position to place -
                        # nothing to compute a percentage against for a never-opened entry.
                        if entry.last_read_volume is not None:
                            volumes = await lib.get_table_of_contents()
                            progress_percent = reading_progress_percent(
                                volumes, entry.last_read_volume, entry.last_read_number
                            )
                            prefetched_details = TitleDetails(
                                name=name,
                                cover_url=cover_url,
                                status=title.status.label if title.status else None,
                                volumes=volumes,
                                summary=title.summary,
                            )
            except RanobeLibError:
                pass
        item: dict[str, object] = {
            "entry": entry,
            "name": name,
            "cover_url": cover_url,
            "progress_percent": progress_percent,
        }
        if prefetched_details is not None:
            item["_title_details"] = prefetched_details
        return item

    return list(await asyncio.gather(*(_enrich(entry) for entry in entries)))


async def currently_reading_for_users(
    user_ids: list[int], conn: AsyncConnection
) -> dict[int, dict[str, LibraryEntry | str | int | None]]:
    """What each of these users (a viewer's friends, PR 200) is currently reading, keyed by
    user_id - the same per-entry name/cover/progress enrichment library_items_for_user()
    does for one user's whole library, just for a single "currently reading" entry across
    many users at once. The DB lookup itself is batched (one query via
    get_currently_reading_entries(), not N of them); the SDK enrichment loop below still
    makes one call per distinct entry, same as library_items_for_user()'s own loop - there's
    no bulk "get_info for many titles" in the SDK to batch that part with. A user_id with
    nothing currently being read is simply absent from the returned dict.
    """
    entries = await get_currently_reading_entries(conn, user_ids)
    result: dict[int, dict[str, LibraryEntry | str | int | None]] = {}
    for user_id, entry in entries.items():
        name: str | None = None
        cover_url: str | None = None
        progress_percent: int | None = None
        try:
            async with open_client(entry.slug_url) as lib:
                title = await lib.get_info()
                name = title.rus_name or title.name
                cover_url = title.cover.default or title.cover.md or title.cover.thumbnail
                if entry.last_read_volume is not None:
                    volumes = await lib.get_table_of_contents()
                    progress_percent = reading_progress_percent(
                        volumes, entry.last_read_volume, entry.last_read_number
                    )
        except RanobeLibError:
            pass
        result[user_id] = {
            "entry": entry,
            "name": name,
            "cover_url": cover_url,
            "progress_percent": progress_percent,
        }
    return result
