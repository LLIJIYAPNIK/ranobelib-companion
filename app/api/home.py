"""GET / — the search/open-title landing page."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from ranobelib import RanobeLibError

from app.api.activity import ActivitySummary, build_activity_summary
from app.api.library import library_items_for_user
from app.auth.dependencies import get_current_user
from app.book_focus import book_focus
from app.db.connection import connection
from app.db.library import get_entries_by_slugs, list_entries
from app.db.users import User
from app.reading_progress import reading_progress_percent
from app.recent_titles import forget, read_recent
from app.services.catalog import popular_titles
from app.services.client import open_client
from app.services.client import open_client as _default_open_client
from app.services.titles import cached_title_info_and_toc
from app.services.unified_library import latest_continue_href, merge_unified_home_reading
from app.templating import templates

router = APIRouter()

_POPULAR_LIMIT = 12
# Titles with reading progress the home page carries: the book on the go plus the rest
# of «Читаю».
_READING_LIMIT = 9


@dataclass(frozen=True)
class HomeDashboard:
    """The signed-in dashboard sections introduced by PR 273.

    All values come from the existing library and activity stores. The home page only
    composes them; it doesn't create a second progress or activity model.
    """

    reading: list[dict[str, object]]
    summary: ActivitySummary

    @property
    def hero(self) -> dict[str, object] | None:
        return self.reading[0] if self.reading else None


@router.get("/")
async def home(
    request: Request,
    user: Annotated[User | None, Depends(get_current_user)],
) -> HTMLResponse:
    dashboard = await _home_dashboard(user)
    hero = dashboard.hero if dashboard else None
    # «Популярное» is the way in for a guest and for a reader with nothing read yet.
    popular = await popular_titles(_POPULAR_LIMIT) if hero is None else []
    # «Витрина» shows any book on the shelf in depth once it's brought forward, so each
    # gets its description and chapters ahead - reusing pre-fetched details from
    # library_items_for_user() when present and resolving any remainder concurrently.
    ranobe_reading_items = [
        item
        for item in (dashboard.reading if dashboard else [])
        if item.get("kind", "ranobe") == "ranobe"
    ]
    focus_values = await asyncio.gather(*(book_focus(item) for item in ranobe_reading_items))
    focus = {
        item["entry"].slug_url: value  # type: ignore[attr-defined]
        for item, value in zip(ranobe_reading_items, focus_values, strict=True)
    }
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "active_nav": "home",
            "focus": focus,
            "dashboard": dashboard,
            # The library home shows what's being read; «Недавние» are for the rest.
            "recent": await _recent_with_progress(request, user) if hero is None else [],
            "popular": [
                {
                    "slug_url": title.slug_url,
                    "name": title.rus_name or title.name,
                    "cover_url": title.cover.default or title.cover.md or title.cover.thumbnail,
                }
                for title in popular
            ],
        },
    )


async def _home_dashboard(user: User | None) -> HomeDashboard | None:
    """Build the authenticated home dashboard across Ranobe, Manga, and Anime."""
    if user is None:
        return None
    async with connection() as conn:
        library_items = await library_items_for_user(user, conn)
        ranobe_reading = [
            item
            for item in library_items
            if item["entry"].last_read_at is not None  # type: ignore[union-attr]
        ]
        reading = await merge_unified_home_reading(
            ranobe_reading, user, conn, limit=_READING_LIMIT
        )
        return HomeDashboard(
            reading=reading,
            summary=await build_activity_summary(user, conn),
        )


@router.get("/continue", include_in_schema=False)
async def continue_reading(
    user: Annotated[User | None, Depends(get_current_user)],
) -> RedirectResponse:
    """PR 336: «Продолжить» - the app icon's shortcut (manifest.webmanifest). Redirects
    to the most recently read/watched item across Ranobe, Manga, and Anime, or /catalog."""
    target = "/catalog"
    if user is not None:
        async with connection() as conn:
            ranobe_entries = await list_entries(conn, user.id)
            found = await latest_continue_href(user, conn, ranobe_entries=ranobe_entries)
        if found:
            target = found
    return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store"})


@router.post("/recent/{slug_url}/forget", response_model=None)
async def forget_recent_title(request: Request, slug_url: str) -> Response:
    """The "×" on a "Недавние" card (PR 69) - rewrites the cookie without this entry and
    returns 204 so recent-titles-forget.js can just drop the card from the page, no
    reload needed."""
    response = Response(status_code=204)
    forget(response, request, slug_url=slug_url)
    return response


async def _recent_with_progress(
    request: Request, user: User | None
) -> list[dict[str, str | int | None]]:
    """"Недавние" entries, each with a `progress_percent` alongside the usual `slug_url`/
    `name`/`cover_url` (see recent_titles.read_recent) - PR 68.

    Only computed for a logged-in user whose personal library (PR 14) has a matching
    `LibraryEntry` with recorded progress: an anonymous visitor has no `LibraryEntry` to
    match against at all, and a title only ever opened from the description page (never
    read) has no recorded position either. Neither case is a reason to start a parallel
    progress store on top of the one PR 27 already reads from `db/library.py`. conn is
    checked out here, not taken as a route-level Depends(get_connection) parameter, so an
    anonymous request never checks one out of the pool at all (see get_current_user()'s
    own docstring for the same reasoning).
    """
    recent = read_recent(request)
    if user is None or not recent:
        return [dict(item, progress_percent=None) for item in recent]
    async with connection() as conn:
        entries_by_slug = await get_entries_by_slugs(
            conn, user.id, [item["slug_url"] for item in recent]
        )

    sem = asyncio.Semaphore(6)

    async def _progress_for(item: dict[str, str | None]) -> dict[str, str | int | None]:
        progress_percent = None
        slug = item["slug_url"]
        entry = entries_by_slug.get(slug) if slug else None
        if entry is not None and entry.last_read_volume is not None and slug:
            async with sem:
                try:
                    if open_client is _default_open_client:
                        _, volumes = await cached_title_info_and_toc(slug)
                    else:
                        async with open_client(slug) as lib:
                            volumes = await lib.get_table_of_contents()
                    progress_percent = reading_progress_percent(
                        volumes, entry.last_read_volume, entry.last_read_number
                    )
                except RanobeLibError:
                    pass
        return dict(item, progress_percent=progress_percent)

    return list(await asyncio.gather(*(_progress_for(item) for item in recent)))
