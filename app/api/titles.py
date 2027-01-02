"""Title pages: fetch metadata and render reading details."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from ranobelib import RanobeLibError

from app.auth.dependencies import get_current_user
from app.db.connection import connection
from app.db.library import get_entry
from app.db.users import User
from app.reading_progress import reading_progress_percent
from app.recent_titles import remember
from app.services.client import open_client
from app.services.client import open_client as _default_open_client
from app.services.exports import available_export_formats
from app.services.relations import title_relations
from app.services.titles import cached_title_info, cached_title_info_and_toc
from app.templating import templates
from app.title_contents import translators, volume_views
from app.translations import summarize_title_translations

router = APIRouter(prefix="/titles")


@router.get("/{slug_url}")
async def show_title(request: Request, slug_url: str, finished: bool = False) -> HTMLResponse:
    """PR 203: renders immediately with a skeleton, no SDK call here at all - the real
    content (get_info()/get_table_of_contents(), moved to title_data() below) is fetched
    separately by title-content-load.js once the page has already painted, instead of this
    route blocking on ranobelib.me (a cache miss can take a noticeable moment) before the
    visitor sees anything past their browser's own tab-loading indicator."""
    return templates.TemplateResponse(
        request,
        "title.html",
        {
            "slug_url": slug_url,
            # PR 75: tap-to-read's own "past the last paragraph of the last chapter" tap
            # lands here with ?finished=1 - a plain query flag, not persisted state, so a
            # reload/bookmark of this same URL won't keep showing the notice forever.
            "finished": finished,
        },
    )


@router.get("/{slug_url}/data", response_model=None)
async def title_data(
    request: Request,
    slug_url: str,
    current_user: Annotated[User | None, Depends(get_current_user)],
) -> HTMLResponse:
    """PR 203: the get_info()/get_table_of_contents() calls show_title() used to make
    synchronously before returning any HTML - moved here so show_title() itself can render
    its skeleton immediately, with title-content-load.js's own fetch() to this route
    filling it in a beat later. Same _title_content.html context show_title() used to
    build for the whole page; a RanobeLibError here (e.g. TitleNotFoundError) goes through
    the same central exception handler as always, just answered as JSON by default (this
    is a fetch() call, not a page navigation - see _wants_html() in app/exceptions.py) for
    title-content-load.js to read `detail` from and show in place of the skeleton."""
    if open_client is _default_open_client:
        title, volumes = await cached_title_info_and_toc(slug_url)
    else:
        async with open_client(slug_url) as lib:
            title = await lib.get_info()
            volumes = await lib.get_table_of_contents()
    cover_url = title.cover.default or title.cover.md or title.cover.thumbnail
    library_entry = None
    if current_user is not None:
        # conn is checked out here, not taken as a route-level Depends(get_connection)
        # parameter, so an anonymous visitor never checks one out of the pool at all (see
        # get_current_user()'s own docstring for the same reasoning).
        async with connection() as conn:
            library_entry = await get_entry(conn, current_user.id, title.slug_url)
    progress_percent = (
        reading_progress_percent(
            volumes, library_entry.last_read_volume, library_entry.last_read_number
        )
        if library_entry is not None
        else None
    )
    # PR 205: aggregated once here instead of re-checked per chapter in the template - how
    # many chapters have more than one translation, and the largest branches_count among
    # them (the number of options the "перевод по умолчанию" dropdown below needs). Pure
    # counting over volumes/chapters get_table_of_contents() already returned, not a new
    # SDK call or any parsing of ranobelib.me's own data.
    ambiguous_branch_counts = [
        chapter.branches_count
        for volume in volumes
        for chapter in volume.chapters
        if chapter.branches_count > 1
    ]
    # PR 253: the hero's primary CTA («Читать · Глава 1» / «Продолжить · Глава N»), its
    # progress line and the TOC's read/current markers all need a position in the same
    # SDK chapter order reading_progress_percent() measures against - looked up once here
    # rather than searched for again in the template.
    chapters = [chapter for volume in volumes for chapter in volume.chapters]
    positions = [
        (volume.number, chapter.number) for volume in volumes for chapter in volume.chapters
    ]
    last_read = (
        (library_entry.last_read_volume, library_entry.last_read_number)
        if library_entry is not None
        else None
    )
    current_index = positions.index(last_read) if last_read in positions else None
    # The «Лампа» contents (app/title_contents.py): each volume's reading state and its
    # chapters with the read run and a long tail folded; and, for a title with nothing to
    # choose between, who translated how many chapters.
    contents = volume_views(volumes, current_index, date.today())
    response = templates.TemplateResponse(
        request,
        "_title_content.html",
        {
            "title": title,
            "cover_url": cover_url,
            "volumes": volumes,
            "export_formats": available_export_formats(),
            "in_library": library_entry is not None,
            "progress_percent": progress_percent,
            "last_read_volume": (
                library_entry.last_read_volume if library_entry is not None else None
            ),
            "last_read_number": (
                library_entry.last_read_number if library_entry is not None else None
            ),
            "chapter_total": len(chapters),
            "first_chapter": chapters[0] if chapters else None,
            "current_chapter": chapters[current_index] if current_index is not None else None,
            "current_chapter_index": current_index,
            # PR 372: «Вы остановились» - the reader's chapter and the two after it, at the
            # top of the reading column, so the way back in doesn't wait under the
            # description, the related releases and the shelf.
            "next_chapters": (
                chapters[current_index + 1 : current_index + 3] if current_index is not None else []
            ),
            "ambiguous_chapter_count": len(ambiguous_branch_counts),
            "max_branches": max(ambiguous_branch_counts, default=0),
            "download_translations": summarize_title_translations(volumes),
            "default_translation_index": (
                library_entry.default_translation_index if library_entry is not None else None
            ),
            "contents": contents,
            "longest_volume": max((v.chapter_count for v in contents), default=0),
            "translators": translators(volumes) if not ambiguous_branch_counts else [],
        },
    )
    remember(
        response,
        request,
        slug_url=title.slug_url,
        name=title.rus_name or title.name,
        cover_url=cover_url,
    )
    return response


@router.get("/{slug_url}/quickview", response_model=None)
async def title_quickview(request: Request, slug_url: str) -> HTMLResponse:
    """PR 117: just the metadata markup, no base.html - what the "quick view" eye icon
    on a title card (_title_card.html) fetches into its modal (title-quickview.js).
    Reuses the exact same open_client()/get_info() call show_title() makes above - no new
    metadata-assembly logic - just skips get_table_of_contents(), since the modal only
    shows the summary/badges/credits already available from get_info(), not the chapter
    list.
    """
    if open_client is _default_open_client:
        title = await cached_title_info(slug_url)
    else:
        async with open_client(slug_url) as lib:
            title = await lib.get_info()
    cover_url = title.cover.default or title.cover.md or title.cover.thumbnail
    return templates.TemplateResponse(
        request,
        "_title_quickview.html",
        {"title": title, "cover_url": cover_url},
    )


@router.get("/{slug_url}/lamp", response_model=None)
async def title_lamp(
    request: Request,
    slug_url: str,
    user: Annotated[User | None, Depends(get_current_user)],
) -> HTMLResponse:
    """The catalog's lamp (catalog-spotlight.js): what a catalog card can't say about the
    title pointed at - genres, chapters, the story - with «Открыть тайтл» and «В
    библиотеку»; on phones the same markup fills the title's bottom sheet. The same one
    open_client()/get_info() call as title_quickview() above, one title at a time and
    kept by the SDK cache - never one per card of a page."""
    if open_client is _default_open_client:
        title = await cached_title_info(slug_url)
    else:
        async with open_client(slug_url) as lib:
            title = await lib.get_info()
    in_library = None
    if user is not None:
        async with connection() as conn:
            in_library = {slug_url} if await get_entry(conn, user.id, slug_url) else set()
    return templates.TemplateResponse(
        request,
        "_title_lamp.html",
        {
            "title": title,
            "cover_url": title.cover.default or title.cover.md or title.cover.thumbnail,
            "in_library": in_library,
        },
    )


@router.get("/{slug_url}/relations", response_model=None)
async def title_relations_fragment(request: Request, slug_url: str) -> HTMLResponse:
    """PR 361: the title page's «Связанные релизы» - fetched by title-relations.js once the
    page's content is in, so get_relations() never holds up the first render. 204 when
    there is nothing to show (no relations, or they couldn't be fetched - see
    title_relations()), and the page simply goes without the section."""
    related = await title_relations(slug_url)
    if not related:
        return HTMLResponse(status_code=204)
    # PR 371: adaptations first - an anime or a manga of a novel is the news, so its tab is
    # the one that opens; the novels' sequels and spin-offs follow.
    groups = [
        (key, label, items)
        for key, label, items in (
            ("anime", "Аниме", related.anime),
            ("manga", "Манга", related.manga),
            ("novels", "Новеллы", related.novels),
        )
        if items
    ]
    return templates.TemplateResponse(request, "_title_relations.html", {"groups": groups})


@router.get("/{slug_url}/translations")
async def title_translations(slug_url: str) -> JSONResponse:
    """Available translation branches for pre-download selection on /downloads."""
    if open_client is _default_open_client:
        _, volumes = await cached_title_info_and_toc(slug_url)
    else:
        async with open_client(slug_url) as lib:
            volumes = await lib.get_table_of_contents()
    summary = summarize_title_translations(volumes)
    return JSONResponse(summary.to_json_dict())


@router.get("/{slug_url}/size-estimate")
async def title_size_estimate(slug_url: str) -> dict[str, str | None]:
    """PR 43: `estimate_title_size()` samples several chapters' content, which can take
    a few seconds - fetched by the title page's own JS after the page has already
    rendered (title-size-estimate.js), instead of blocking `show_title()` on it.
    """
    async with open_client(slug_url) as lib:
        try:
            estimated_size = await lib.estimate_title_size()
        except RanobeLibError:
            # A sampled chapter failing (rate limit, needs auth, ...) shouldn't fail the
            # estimate outright - just omit it.
            estimated_size = 0
    return {"label": _format_size(estimated_size) if estimated_size else None}


def _format_size(size_bytes: int) -> str:
    """Human-readable rendering of `RanobeLib.estimate_title_size()`'s byte estimate -
    display-only web-layer formatting, not part of the estimate itself (see
    ranobelib.sizing's own docstring for why the estimate is approximate)."""
    size = float(size_bytes)
    for unit in ("Б", "КБ", "МБ"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "Б" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} ГБ"
