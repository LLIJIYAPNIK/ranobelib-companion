"""Unified personal library & continue-reading/watching composer across Ranobe, Manga, and Anime.

Combines the three existing Postgres stores (``library_entries``, ``manga_library_entries``,
``anime_library_entries`` + ``anime_watch_progress``) into one coherent item shape for
``/library``, ``/`` (Home «Витрина»), and ``/continue`` without altering any SDK or DB schema.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from aniliberty import AniLibertyError
from mangalib import MangaLibError
from psycopg import AsyncConnection
from psycopg import Error as PsycopgError
from ranobelib import RanobeLibError

from app.db.anime_library import list_anime_library
from app.db.anime_progress import AnimeReleaseProgressSummary, list_user_anime_progress_summaries
from app.db.library import get_currently_reading_entries, list_entries
from app.db.manga_progress import (
    MangaLibraryEntry,
    count_read_chapters_by_slug,
    list_manga_library,
    list_manga_reading_entries,
)
from app.db.users import User
from app.request_metrics import track_db_timing
from app.services.anime import get_release, poster_url
from app.services.client import open_client
from app.services.client import open_client as _default_open_client
from app.services.manga import cover_url as manga_cover_url
from app.services.manga import get_manga_info, get_manga_info_and_toc
from app.services.titles import cached_title_info

logger = logging.getLogger(__name__)

MEDIA_KIND_LABELS: dict[str, str] = {
    "ranobe": "Ранобэ",
    "manga": "Манга",
    "anime": "Аниме",
}


@dataclass(frozen=True)
class UnifiedMediaEntry:
    """Duck-type compatible with ``LibraryEntry`` for shared templates and sorting."""

    slug_url: str
    added_at: str
    last_read_at: str | None = None
    last_read_volume: str | None = None
    last_read_number: str | None = None
    last_read_page: int = 0
    last_read_page_total: int = 0


def _activity_key(item: dict[str, Any]) -> str:
    entry = item["entry"]
    return (entry.last_read_at or entry.added_at or "") if entry is not None else ""


def _read_only_key(item: dict[str, Any]) -> str:
    entry = item["entry"]
    return (entry.last_read_at or "") if entry is not None else ""


def enrich_ranobe_item(item: dict[str, Any]) -> dict[str, Any]:
    """Attach unified-media metadata to an existing Ranobe library item dict."""
    entry = item["entry"]
    slug = getattr(entry, "slug_url", "") or ""
    slug_q = quote(slug, safe="")
    href = f"/titles/{slug}" if slug else "/titles"
    vol = getattr(entry, "last_read_volume", None)
    num = getattr(entry, "last_read_number", None)
    continue_href: str | None = None
    continue_sub: str | None = None
    if slug and vol is not None and num is not None:
        continue_href = (
            f"{href}/chapters/{quote(str(vol), safe='')}/{quote(str(num), safe='')}"
        )
        continue_sub = f"Глава {num}"
    return {
        **item,
        "kind": "ranobe",
        "kind_label": MEDIA_KIND_LABELS["ranobe"],
        "item_key": slug,
        "href": href,
        "toc_href": f"{href}#title-panel-toc",
        "continue_href": continue_href,
        "continue_label": "Читать дальше",
        "continue_sub": continue_sub,
        "start_label": "Начать читать",
        "remove_url": f"/library/{slug_q}/remove" if slug else "",
        "remove_method": "POST",
    }


async def _build_manga_item(
    conn: AsyncConnection | None,
    user_id: int,
    entry: MangaLibraryEntry,
    *,
    read_count: int | None = None,
) -> dict[str, Any]:
    slug_q = quote(entry.slug_url, safe="")
    href = f"/manga/{slug_q}"
    name = entry.slug_url
    cover: str | None = None
    summary: str | None = None
    status_label: str | None = None
    total_chapters = 0
    first_open_href: str | None = None
    first_open_sub: str | None = None

    try:
        title, volumes = await get_manga_info_and_toc(entry.slug_url)
        name = title.rus_name or title.name
        cover = manga_cover_url(title)
        summary = title.summary
        status_label = title.status.label if title.status else None
        open_chapters = [
            ch for vol in volumes for ch in vol.chapters if getattr(ch, "is_open", True)
        ]
        total_chapters = len(open_chapters)
        if open_chapters:
            first_ch = open_chapters[0]
            first_open_href = (
                f"{href}/chapters/{quote(str(first_ch.volume), safe='')}/"
                f"{quote(str(first_ch.number), safe='')}"
            )
            first_open_sub = f"Глава {first_ch.number}"
    except (MangaLibError, httpx.TransportError, RuntimeError):
        logger.debug("manga metadata lookup degraded for %s", entry.slug_url)

    if read_count is None:
        if conn is not None:
            try:
                counts = await count_read_chapters_by_slug(conn, user_id, [entry.slug_url])
                read_count = counts.get(entry.slug_url, 0)
            except (PsycopgError, AttributeError):
                read_count = 0
        else:
            read_count = 0

    continue_href: str | None = None
    continue_sub: str | None = None
    if entry.last_read_volume and entry.last_read_number:
        base = (
            f"{href}/chapters/{quote(str(entry.last_read_volume), safe='')}/"
            f"{quote(str(entry.last_read_number), safe='')}"
        )
        continue_href = f"{base}?page={entry.last_read_page}" if entry.last_read_page > 1 else base
        page_hint = f" · стр. {entry.last_read_page}" if entry.last_read_page > 1 else ""
        continue_sub = f"Глава {entry.last_read_number}{page_hint}"

    if entry.last_read_at is None:
        shelf = "new"
        progress_percent: int | None = None
    elif total_chapters > 0 and read_count >= total_chapters:
        shelf = "done"
        progress_percent = 100
    else:
        shelf = "reading"
        if total_chapters > 0 and read_count > 0:
            progress_percent = min(99, round((read_count / total_chapters) * 100))
        elif entry.page_percent > 0:
            progress_percent = entry.page_percent
        else:
            progress_percent = 0

    meta_parts: list[str] = []
    if shelf == "new":
        if status_label:
            meta_parts.append(status_label)
        if total_chapters:
            meta_parts.append(f"{total_chapters} гл.")
        meta_line = " · ".join(meta_parts) if meta_parts else "Ещё не начинали"
    elif shelf == "done":
        meta_line = f"Дочитано · {total_chapters} гл." if total_chapters else "Дочитано"
    else:
        if status_label:
            meta_parts.append(status_label)
        if entry.last_read_volume and entry.last_read_number:
            pos = f"Том {entry.last_read_volume} · Глава {entry.last_read_number}"
            if entry.last_read_page > 1:
                if entry.last_read_page_total > 0:
                    pos += f" · стр. {entry.last_read_page} / {entry.last_read_page_total}"
                else:
                    pos += f" · стр. {entry.last_read_page}"
            meta_parts.append(pos)
        if total_chapters:
            meta_parts.append(f"{read_count} из {total_chapters} гл.")
        meta_line = " · ".join(meta_parts)

    wrapped = UnifiedMediaEntry(
        slug_url=f"manga:{entry.slug_url}",
        added_at=entry.added_at,
        last_read_at=entry.last_read_at,
        last_read_volume=entry.last_read_volume,
        last_read_number=entry.last_read_number,
        last_read_page=entry.last_read_page,
        last_read_page_total=entry.last_read_page_total,
    )
    return {
        "entry": wrapped,
        "kind": "manga",
        "kind_label": MEDIA_KIND_LABELS["manga"],
        "item_key": wrapped.slug_url,
        "raw_id": entry.slug_url,
        "name": name,
        "cover_url": cover,
        "summary": summary,
        "status_label": status_label,
        "total_units": total_chapters,
        "done_units": read_count,
        "progress_percent": progress_percent,
        "shelf": shelf,
        "meta_line": meta_line,
        "href": href,
        "toc_href": f"{href}#manga-chapters",
        "continue_href": continue_href or first_open_href or href,
        "continue_label": "Читать дальше",
        "continue_sub": continue_sub or first_open_sub or "к чтению",
        "start_href": first_open_href or href,
        "start_label": "Начать читать",
        "start_sub": first_open_sub or "страница манги",
        "remove_url": f"/manga/{slug_q}/library",
        "remove_method": "DELETE",
    }


async def _build_anime_item(
    alias: str,
    *,
    added_at: str,
    prog: AnimeReleaseProgressSummary | None,
) -> dict[str, Any]:
    alias_q = quote(alias, safe="")
    href = f"/anime/{alias_q}"
    name = alias
    cover: str | None = None
    summary: str | None = None
    status_label: str | None = None
    total_episodes = 0
    next_ep_ordinal: str | None = None

    try:
        release = await get_release(alias)
        name = release.name.main
        cover = poster_url(release.poster)
        summary = release.description
        status_label = "Онгоинг" if release.is_ongoing else "Завершён"
        sorted_eps = sorted(release.episodes, key=lambda ep: (ep.sort_order, ep.ordinal))
        total_episodes = release.episodes_total or len(sorted_eps)
        if prog is not None and prog.last_is_watched and sorted_eps:
            for idx, ep in enumerate(sorted_eps):
                if ep.id == prog.last_episode_id and idx + 1 < len(sorted_eps):
                    ord_val = sorted_eps[idx + 1].ordinal
                    next_ep_ordinal = (
                        str(int(ord_val))
                        if isinstance(ord_val, float) and ord_val.is_integer()
                        else str(ord_val)
                    )
                    break
    except (AniLibertyError, httpx.TransportError, RuntimeError):
        logger.debug("anime metadata lookup degraded for %s", alias)

    watched = prog.watched_episodes if prog is not None else 0
    last_watched_at = prog.last_updated_at if prog is not None else None

    if prog is None:
        shelf = "new"
        progress_percent: int | None = None
    elif total_episodes > 0 and watched >= total_episodes:
        shelf = "done"
        progress_percent = 100
    else:
        shelf = "reading"
        if total_episodes > 0 and watched > 0:
            progress_percent = min(99, round((watched / total_episodes) * 100))
        elif prog.last_duration_seconds > 0:
            progress_percent = min(
                99, round((prog.last_position_seconds / prog.last_duration_seconds) * 100)
            )
        else:
            progress_percent = 0

    if prog is not None:
        target_ord = next_ep_ordinal or prog.last_episode_ordinal
        continue_href = f"{href}?episode={quote(target_ord, safe='')}"
        continue_sub = f"Серия {target_ord}"
    else:
        continue_href = href
        continue_sub = "Серия 1"

    meta_parts: list[str] = []
    if shelf == "new":
        if status_label:
            meta_parts.append(status_label)
        if total_episodes:
            meta_parts.append(f"{total_episodes} эп.")
        meta_line = " · ".join(meta_parts) if meta_parts else "Ещё не начинали"
    elif shelf == "done":
        meta_line = f"Просмотрено · {total_episodes} эп." if total_episodes else "Просмотрено"
    else:
        if status_label:
            meta_parts.append(status_label)
        if prog is not None:
            meta_parts.append(f"Серия {prog.last_episode_ordinal}")
        if total_episodes:
            meta_parts.append(f"{watched} из {total_episodes} эп.")
        meta_line = " · ".join(meta_parts)

    wrapped = UnifiedMediaEntry(
        slug_url=f"anime:{alias}",
        added_at=added_at,
        last_read_at=last_watched_at,
        last_read_volume="1" if prog is not None else None,
        last_read_number=prog.last_episode_ordinal if prog is not None else None,
    )
    return {
        "entry": wrapped,
        "kind": "anime",
        "kind_label": MEDIA_KIND_LABELS["anime"],
        "item_key": wrapped.slug_url,
        "raw_id": alias,
        "name": name,
        "cover_url": cover,
        "summary": summary,
        "status_label": status_label,
        "total_units": total_episodes,
        "done_units": watched,
        "progress_percent": progress_percent,
        "shelf": shelf,
        "meta_line": meta_line,
        "href": href,
        "toc_href": f"{href}#anime-episodes-heading",
        "continue_href": continue_href,
        "continue_label": "Смотреть дальше",
        "continue_sub": continue_sub,
        "start_href": href,
        "start_label": "Начать смотреть",
        "start_sub": "с 1 серии",
        "remove_url": f"/anime/{alias_q}/library",
        "remove_method": "DELETE",
    }


async def _load_manga_rows(
    user: User,
    conn: AsyncConnection,
    *,
    include_reading_only: bool = False,
) -> list[tuple[MangaLibraryEntry, int]]:
    if not hasattr(conn, "execute"):
        return []
    try:
        entries = (
            await list_manga_reading_entries(conn, user.id)
            if include_reading_only
            else await list_manga_library(conn, user.id)
        )
    except (PsycopgError, AttributeError):
        return []
    if not entries:
        return []
    try:
        counts = await count_read_chapters_by_slug(
            conn, user.id, [entry.slug_url for entry in entries]
        )
    except (PsycopgError, AttributeError):
        counts = {}
    return [(entry, counts.get(entry.slug_url, 0)) for entry in entries]


async def _enrich_manga_rows(
    user_id: int,
    rows: list[tuple[MangaLibraryEntry, int]],
) -> list[dict[str, Any]]:
    if not rows:
        return []
    sem = asyncio.Semaphore(6)

    async def _one(entry: MangaLibraryEntry, read_count: int) -> dict[str, Any]:
        async with sem:
            return await _build_manga_item(None, user_id, entry, read_count=read_count)

    return list(await asyncio.gather(*(_one(entry, count) for entry, count in rows)))


async def manga_library_items_for_user(
    user: User,
    conn: AsyncConnection,
    *,
    include_reading_only: bool = False,
) -> list[dict[str, Any]]:
    """Build unified item dicts for a user's manga entries (graceful on mocked conns)."""
    rows = await _load_manga_rows(user, conn, include_reading_only=include_reading_only)
    return await _enrich_manga_rows(user.id, rows)


async def _load_anime_specs(
    user: User,
    conn: AsyncConnection,
    *,
    include_watching_only: bool = False,
) -> list[tuple[str, str, AnimeReleaseProgressSummary | None]]:
    if not hasattr(conn, "execute"):
        return []
    try:
        saved = await list_anime_library(conn, user.id)
        summaries = await list_user_anime_progress_summaries(conn, user.id)
    except (PsycopgError, AttributeError):
        return []

    if include_watching_only:
        saved_map = {e.release_alias: e.added_at for e in saved}
        return [
            (alias, saved_map.get(alias, prog.last_updated_at), prog)
            for alias, prog in summaries.items()
        ]
    return [
        (entry.release_alias, entry.added_at, summaries.get(entry.release_alias))
        for entry in saved
    ]


async def _enrich_anime_specs(
    specs: list[tuple[str, str, AnimeReleaseProgressSummary | None]],
) -> list[dict[str, Any]]:
    if not specs:
        return []
    sem = asyncio.Semaphore(6)

    async def _one(
        alias: str, added_at: str, prog: AnimeReleaseProgressSummary | None
    ) -> dict[str, Any]:
        async with sem:
            return await _build_anime_item(alias, added_at=added_at, prog=prog)

    items = list(await asyncio.gather(*(_one(a, added, p) for a, added, p in specs)))
    items.sort(key=_activity_key, reverse=True)
    return items


async def anime_library_items_for_user(
    user: User,
    conn: AsyncConnection,
    *,
    include_watching_only: bool = False,
) -> list[dict[str, Any]]:
    """Build unified item dicts for a user's anime library / watch progress."""
    specs = await _load_anime_specs(user, conn, include_watching_only=include_watching_only)
    return await _enrich_anime_specs(specs)


async def merge_unified_library_items(
    ranobe_items: list[dict[str, Any]],
    user: User,
    conn: AsyncConnection,
) -> list[dict[str, Any]]:
    """Combine Ranobe + Manga + Anime library entries in most-recent-activity order."""
    enriched_ranobe = [enrich_ranobe_item(item) for item in ranobe_items]
    # Read DB rows sequentially on the single connection first, then enrich SDK data in parallel.
    manga_rows = await _load_manga_rows(user, conn, include_reading_only=False)
    anime_specs = await _load_anime_specs(user, conn, include_watching_only=False)
    manga_items, anime_items = await asyncio.gather(
        _enrich_manga_rows(user.id, manga_rows),
        _enrich_anime_specs(anime_specs),
    )
    if not manga_items and not anime_items:
        return enriched_ranobe
    combined = [*enriched_ranobe, *manga_items, *anime_items]
    combined.sort(key=_activity_key, reverse=True)
    return combined


async def merge_unified_home_reading(
    ranobe_reading: list[dict[str, Any]],
    user: User,
    conn: AsyncConnection,
    *,
    limit: int = 9,
) -> list[dict[str, Any]]:
    """Combine active in-progress Ranobe + Manga + Anime for Home «Витрина»."""
    enriched_ranobe = [enrich_ranobe_item(item) for item in ranobe_reading]
    manga_rows = await _load_manga_rows(user, conn, include_reading_only=True)
    anime_specs = await _load_anime_specs(user, conn, include_watching_only=True)
    raw_manga, raw_anime = await asyncio.gather(
        _enrich_manga_rows(user.id, manga_rows),
        _enrich_anime_specs(anime_specs),
    )
    manga_reading = [item for item in raw_manga if item["shelf"] != "done"]
    anime_watching = [item for item in raw_anime if item["shelf"] != "done"]
    if not manga_reading and not anime_watching:
        return enriched_ranobe[:limit]
    combined = [*enriched_ranobe, *manga_reading, *anime_watching]
    combined.sort(key=_read_only_key, reverse=True)
    return combined[:limit]


async def latest_continue_href(
    user: User,
    conn: AsyncConnection,
    *,
    ranobe_entries: list[Any] | None = None,
) -> str | None:
    """Return the most recently touched chapter/page/episode URL across Ranobe, Manga, and Anime."""
    candidates: list[tuple[str, str]] = []

    entries = ranobe_entries if ranobe_entries is not None else await list_entries(conn, user.id)
    ranobe_top = next(
        (e for e in entries if e.last_read_volume is not None and e.last_read_at), None
    )
    if ranobe_top is None:
        ranobe_top = next((e for e in entries if e.last_read_volume is not None), None)
    if ranobe_top is not None:
        href = (
            f"/titles/{quote(ranobe_top.slug_url)}/chapters/"
            f"{quote(ranobe_top.last_read_volume or '')}/{quote(ranobe_top.last_read_number or '')}"
        )
        candidates.append((ranobe_top.last_read_at or ranobe_top.added_at or "", href))

    if hasattr(conn, "execute"):
        try:
            manga_reading = await list_manga_reading_entries(conn, user.id)
            if manga_reading:
                m = manga_reading[0]
                base = (
                    f"/manga/{quote(m.slug_url, safe='')}/chapters/"
                    f"{quote(str(m.last_read_volume), safe='')}/"
                    f"{quote(str(m.last_read_number), safe='')}"
                )
                m_href = f"{base}?page={m.last_read_page}" if m.last_read_page > 1 else base
                candidates.append((m.last_read_at or m.added_at or "", m_href))
        except (PsycopgError, AttributeError):
            pass

        try:
            anime_summaries = await list_user_anime_progress_summaries(conn, user.id)
            if anime_summaries:
                top_anime = max(anime_summaries.values(), key=lambda s: s.last_updated_at)
                a_href = (
                    f"/anime/{quote(top_anime.release_alias, safe='')}?"
                    f"episode={quote(top_anime.last_episode_ordinal, safe='')}"
                )
                candidates.append((top_anime.last_updated_at, a_href))
        except (PsycopgError, AttributeError):
            pass

    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return candidates[0][1]


async def build_profile_library_preview(
    user: User,
    conn: AsyncConnection,
    *,
    active_kind: str = "all",
    limit: int = 10,
    ranobe_enricher: Any,
) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, Any] | None]:
    """Build only the top ``limit`` library preview items + exact per-kind counts +
    single ``currently_active`` hero item for ``/profile``.

    Avoids calling the SDK for the user's entire library when ``/profile`` only displays
    up to ``limit`` (10) preview covers: sorts all DB rows first, slices to ``limit``,
    and enriches only those preview entries (plus at most 1 hero item if not in the top 10).
    """
    async with track_db_timing():
        ranobe_entries = await list_entries(conn, user.id)
        manga_entries: list[MangaLibraryEntry] = []
        manga_reading_entries: list[MangaLibraryEntry] = []
        anime_saved: list[Any] = []
        anime_summaries: dict[str, AnimeReleaseProgressSummary] = {}

        if hasattr(conn, "execute"):
            try:
                manga_entries = await list_manga_library(conn, user.id)
                manga_reading_entries = await list_manga_reading_entries(conn, user.id)
            except (PsycopgError, AttributeError):
                manga_entries = []
                manga_reading_entries = []
            try:
                anime_saved = await list_anime_library(conn, user.id)
                anime_summaries = await list_user_anime_progress_summaries(conn, user.id)
            except (PsycopgError, AttributeError):
                anime_saved = []
                anime_summaries = {}

    kind_counts = {
        "all": len(ranobe_entries) + len(manga_entries) + len(anime_saved),
        "ranobe": len(ranobe_entries),
        "manga": len(manga_entries),
        "anime": len(anime_saved),
    }

    # Build lightweight DB candidate list: (activity_ts, kind, raw_id, payload)
    candidates: list[tuple[str, str, str, Any]] = []
    if active_kind in ("all", "ranobe"):
        for e in ranobe_entries:
            candidates.append((e.last_read_at or e.added_at or "", "ranobe", e.slug_url, e))
    if active_kind in ("all", "manga"):
        for m in manga_entries:
            candidates.append((m.last_read_at or m.added_at or "", "manga", m.slug_url, m))
    if active_kind in ("all", "anime"):
        for a in anime_saved:
            prog = anime_summaries.get(a.release_alias)
            ts = (prog.last_updated_at if prog is not None else None) or a.added_at or ""
            candidates.append((ts, "anime", a.release_alias, (a.release_alias, a.added_at, prog)))

    candidates.sort(key=lambda c: c[0], reverse=True)
    selected = candidates[:limit]

    # Pick the single most recently read/watched item across all 3 formats by DB timestamps.
    best_ts = ""
    best_hero: tuple[str, str, Any] | None = None
    top_ranobe_entry = next((e for e in ranobe_entries if e.last_read_at), None)
    if top_ranobe_entry is not None and top_ranobe_entry.last_read_at:
        best_ts = top_ranobe_entry.last_read_at
        best_hero = ("ranobe", top_ranobe_entry.slug_url, top_ranobe_entry)
    if manga_reading_entries:
        top_m = manga_reading_entries[0]
        m_ts = str(top_m.last_read_at or "")
        if m_ts > best_ts:
            best_ts = m_ts
            best_hero = ("manga", top_m.slug_url, top_m)
    if anime_summaries:
        top_alias, top_prog = max(
            anime_summaries.items(), key=lambda pair: pair[1].last_updated_at
        )
        if top_prog.last_updated_at > best_ts:
            best_ts = top_prog.last_updated_at
            best_hero = ("anime", top_alias, (top_alias, top_prog.last_updated_at, top_prog))

    # Collect the minimal DB-backed sets to enrich (preview + optional hero if outside preview).
    ranobe_to_enrich: list[Any] = [c[3] for c in selected if c[1] == "ranobe"]
    manga_to_enrich: list[MangaLibraryEntry] = [c[3] for c in selected if c[1] == "manga"]
    anime_to_enrich: list[tuple[str, str, AnimeReleaseProgressSummary | None]] = [
        c[3] for c in selected if c[1] == "anime"
    ]

    selected_keys = {(c[1], c[2]) for c in selected}
    if best_hero is not None and (best_hero[0], best_hero[1]) not in selected_keys:
        if best_hero[0] == "ranobe":
            ranobe_to_enrich.append(best_hero[2])
        elif best_hero[0] == "manga":
            manga_to_enrich.append(best_hero[2])
        else:
            anime_to_enrich.append(best_hero[2])

    # Read manga read-chapter counts in one batched query BEFORE parallel SDK enrichment.
    if manga_to_enrich:
        try:
            manga_counts = await count_read_chapters_by_slug(
                conn, user.id, [entry.slug_url for entry in manga_to_enrich]
            )
        except (PsycopgError, AttributeError):
            manga_counts = {}
        manga_rows = [(entry, manga_counts.get(entry.slug_url, 0)) for entry in manga_to_enrich]
    else:
        manga_rows = []

    ranobe_enriched_raw, manga_enriched, anime_enriched = await asyncio.gather(
        ranobe_enricher(user, conn, entries=ranobe_to_enrich)
        if ranobe_to_enrich
        else asyncio.sleep(0, result=[]),
        _enrich_manga_rows(user.id, manga_rows),
        _enrich_anime_specs(anime_to_enrich),
    )

    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in ranobe_enriched_raw:
        item = raw if "kind" in raw else enrich_ranobe_item(raw)
        by_key[("ranobe", item["entry"].slug_url)] = item
    for item in manga_enriched:
        by_key[("manga", str(item["raw_id"]))] = item
    for item in anime_enriched:
        by_key[("anime", str(item["raw_id"]))] = item

    preview = [by_key[(c[1], c[2])] for c in selected if (c[1], c[2]) in by_key]
    currently_active = (
        by_key.get((best_hero[0], best_hero[1])) if best_hero is not None else None
    )
    return preview, kind_counts, currently_active


async def currently_active_for_user(
    ranobe_items: list[dict[str, Any]],
    user: User,
    conn: AsyncConnection,
    *,
    preloaded_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Return the single most recently read/watched item across Ranobe, Manga, and Anime.

    Compares DB timestamps first and only enriches the single winning item (or reuses it
    directly from ``preloaded_items``), avoiding redundant SDK lookups across the user's
    entire manga/anime history.
    """
    preloaded_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    if preloaded_items:
        for item in preloaded_items:
            kind = str(item.get("kind", "ranobe"))
            raw_id = str(item.get("raw_id") or getattr(item.get("entry"), "slug_url", ""))
            if raw_id:
                preloaded_by_key[(kind, raw_id)] = item

    best_ts = ""
    best_kind: str | None = None
    best_payload: Any = None

    top_ranobe = next(
        (item for item in ranobe_items if item["entry"].last_read_at),
        None,
    )
    if top_ranobe is not None:
        ts = str(top_ranobe["entry"].last_read_at or "")
        if ts:
            best_ts = ts
            best_kind = "ranobe"
            best_payload = top_ranobe

    if hasattr(conn, "execute"):
        try:
            manga_reading = await list_manga_reading_entries(conn, user.id)
            if manga_reading:
                top_manga = manga_reading[0]
                m_ts = str(top_manga.last_read_at or "")
                if m_ts > best_ts:
                    best_ts = m_ts
                    best_kind = "manga"
                    best_payload = top_manga
        except (PsycopgError, AttributeError):
            pass

        try:
            anime_summaries = await list_user_anime_progress_summaries(conn, user.id)
            if anime_summaries:
                top_anime_alias, top_anime_prog = max(
                    anime_summaries.items(), key=lambda pair: pair[1].last_updated_at
                )
                if top_anime_prog.last_updated_at > best_ts:
                    best_ts = top_anime_prog.last_updated_at
                    best_kind = "anime"
                    best_payload = (top_anime_alias, top_anime_prog)
        except (PsycopgError, AttributeError):
            pass

    if best_kind is None:
        return None
    if best_kind == "ranobe":
        return (
            best_payload
            if "kind" in best_payload
            else enrich_ranobe_item(best_payload)
        )
    if best_kind == "manga":
        reused = preloaded_by_key.get(("manga", best_payload.slug_url))
        if reused is not None:
            return reused
        return await _build_manga_item(conn, user.id, best_payload)

    alias, prog = best_payload
    reused = preloaded_by_key.get(("anime", alias))
    if reused is not None:
        return reused
    return await _build_anime_item(alias, added_at=prog.last_updated_at, prog=prog)


async def currently_active_for_users(
    user_ids: list[int],
    conn: AsyncConnection,
) -> dict[int, dict[str, Any]]:
    """Return each user's single most recent reading/watching activity across Ranobe,
    Manga, and Anime (batched DB lookups, at most one SDK lookup per user)."""
    if not user_ids:
        return {}

    ranobe_entries = await get_currently_reading_entries(conn, user_ids)
    # Candidate tuple per user: (timestamp, kind, row_data)
    best: dict[int, tuple[str, str, Any]] = {}
    for uid, entry in ranobe_entries.items():
        ts = entry.last_read_at or ""
        if ts:
            best[uid] = (ts, "ranobe", entry)

    if hasattr(conn, "execute"):
        try:
            cursor = await conn.execute(
                "SELECT DISTINCT ON (user_id) user_id, slug_url, last_read_volume, "
                "last_read_number, last_read_page, last_read_at "
                "FROM manga_library_entries "
                "WHERE user_id = ANY(%s) AND last_read_at IS NOT NULL "
                "AND last_read_volume IS NOT NULL "
                "ORDER BY user_id, last_read_at DESC",
                (user_ids,),
            )
            for row in await cursor.fetchall():
                uid = row["user_id"]
                ts = row["last_read_at"] or ""
                if ts and (uid not in best or ts > best[uid][0]):
                    best[uid] = (ts, "manga", row)
        except (PsycopgError, AttributeError):
            pass

        try:
            cursor = await conn.execute(
                "SELECT DISTINCT ON (user_id) user_id, release_alias, episode_id, "
                "episode_ordinal, updated_at "
                "FROM anime_watch_progress "
                "WHERE user_id = ANY(%s) "
                "ORDER BY user_id, updated_at DESC",
                (user_ids,),
            )
            for row in await cursor.fetchall():
                uid = row["user_id"]
                ts = row["updated_at"] or ""
                if ts and (uid not in best or ts > best[uid][0]):
                    best[uid] = (ts, "anime", row)
        except (PsycopgError, AttributeError):
            pass

    sem = asyncio.Semaphore(6)

    async def _resolve_user(
        uid: int, kind: str, data: Any
    ) -> tuple[int, dict[str, Any]]:
        async with sem:
            if kind == "ranobe":
                slug = data.slug_url
                name: str | None = None
                cover: str | None = None
                try:
                    if open_client is _default_open_client:
                        title = await cached_title_info(slug)
                    else:
                        async with open_client(slug) as lib:
                            title = await lib.get_info()
                    name = title.rus_name or title.name
                    cover = title.cover.default or title.cover.md or title.cover.thumbnail
                except (RanobeLibError, httpx.TransportError, RuntimeError):
                    pass
                vol, num = data.last_read_volume, data.last_read_number
                return (
                    uid,
                    {
                        "kind": "ranobe",
                        "kind_label": MEDIA_KIND_LABELS["ranobe"],
                        "slug_url": slug,
                        "name": name or slug,
                        "cover_url": cover,
                        "href": f"/titles/{slug}",
                        "chapter_label": f"Том {vol} · глава {num}" if vol and num else None,
                        "verb": "Читает",
                    },
                )
            if kind == "manga":
                slug = data["slug_url"]
                name = None
                cover = None
                try:
                    m_title = await get_manga_info(slug)
                    name = m_title.rus_name or m_title.name
                    cover = manga_cover_url(m_title)
                except (MangaLibError, httpx.TransportError, RuntimeError):
                    pass
                vol, num = data["last_read_volume"], data["last_read_number"]
                return (
                    uid,
                    {
                        "kind": "manga",
                        "kind_label": MEDIA_KIND_LABELS["manga"],
                        "slug_url": slug,
                        "name": name or slug,
                        "cover_url": cover,
                        "href": f"/manga/{quote(slug, safe='')}",
                        "chapter_label": f"Том {vol} · глава {num}" if vol and num else None,
                        "verb": "Читает",
                    },
                )
            alias = data["release_alias"]
            name = None
            cover = None
            try:
                release = await get_release(alias)
                name = release.name.main
                cover = poster_url(release.poster)
            except (AniLibertyError, httpx.TransportError, RuntimeError):
                pass
            ep_ord = data["episode_ordinal"]
            return (
                uid,
                {
                    "kind": "anime",
                    "kind_label": MEDIA_KIND_LABELS["anime"],
                    "slug_url": alias,
                    "name": name or alias,
                    "cover_url": cover,
                    "href": f"/anime/{quote(alias, safe='')}",
                    "chapter_label": f"Серия {ep_ord}" if ep_ord else None,
                    "verb": "Смотрит",
                },
            )

    resolved = await asyncio.gather(
        *(_resolve_user(uid, kind, data) for uid, (_ts, kind, data) in best.items())
    )
    return dict(resolved)
