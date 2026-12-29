"""Unified personal library & continue-reading/watching composer across Ranobe, Manga, and Anime.

Combines the three existing Postgres stores (``library_entries``, ``manga_library_entries``,
``anime_library_entries`` + ``anime_watch_progress``) into one coherent item shape for
``/library``, ``/`` (Home «Витрина»), and ``/continue`` without altering any SDK or DB schema.
"""

from __future__ import annotations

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
    list_manga_library,
    list_manga_reading_entries,
    list_read_chapters,
)
from app.db.users import User
from app.services.anime import get_release, poster_url
from app.services.client import open_client
from app.services.manga import cover_url as manga_cover_url
from app.services.manga import get_manga_info, get_manga_info_and_toc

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
    conn: AsyncConnection,
    user_id: int,
    entry: MangaLibraryEntry,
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
    read_count = 0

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

    try:
        read_set = await list_read_chapters(conn, user_id, entry.slug_url)
        read_count = len(read_set)
    except (PsycopgError, AttributeError):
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


async def manga_library_items_for_user(
    user: User,
    conn: AsyncConnection,
    *,
    include_reading_only: bool = False,
) -> list[dict[str, Any]]:
    """Build unified item dicts for a user's manga entries (graceful on mocked conns)."""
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
    return [await _build_manga_item(conn, user.id, entry) for entry in entries]


async def anime_library_items_for_user(
    user: User,
    conn: AsyncConnection,
    *,
    include_watching_only: bool = False,
) -> list[dict[str, Any]]:
    """Build unified item dicts for a user's anime library / watch progress."""
    if not hasattr(conn, "execute"):
        return []
    try:
        saved = await list_anime_library(conn, user.id)
        summaries = await list_user_anime_progress_summaries(conn, user.id)
    except (PsycopgError, AttributeError):
        return []

    items: list[dict[str, Any]] = []
    if include_watching_only:
        saved_map = {e.release_alias: e.added_at for e in saved}
        for alias, prog in summaries.items():
            items.append(
                await _build_anime_item(
                    alias,
                    added_at=saved_map.get(alias, prog.last_updated_at),
                    prog=prog,
                )
            )
    else:
        for entry in saved:
            items.append(
                await _build_anime_item(
                    entry.release_alias,
                    added_at=entry.added_at,
                    prog=summaries.get(entry.release_alias),
                )
            )
    items.sort(key=_activity_key, reverse=True)
    return items


async def merge_unified_library_items(
    ranobe_items: list[dict[str, Any]],
    user: User,
    conn: AsyncConnection,
) -> list[dict[str, Any]]:
    """Combine Ranobe + Manga + Anime library entries in most-recent-activity order."""
    enriched_ranobe = [enrich_ranobe_item(item) for item in ranobe_items]
    manga_items = await manga_library_items_for_user(user, conn, include_reading_only=False)
    anime_items = await anime_library_items_for_user(user, conn, include_watching_only=False)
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
    manga_reading = [
        item
        for item in await manga_library_items_for_user(user, conn, include_reading_only=True)
        if item["shelf"] != "done"
    ]
    anime_watching = [
        item
        for item in await anime_library_items_for_user(user, conn, include_watching_only=True)
        if item["shelf"] != "done"
    ]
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


async def currently_active_for_user(
    ranobe_items: list[dict[str, Any]],
    user: User,
    conn: AsyncConnection,
) -> dict[str, Any] | None:
    """Return the single most recently read/watched item across Ranobe, Manga, and Anime.

    Used by the profile hero («Читает сейчас» / «Смотрит сейчас»). Manga and Anime entries
    with recorded progress are included even when not bookmarked in the library, matching
    Home «Витрина» and ``/continue``.
    """
    candidates: list[dict[str, Any]] = []
    top_ranobe = next(
        (item for item in ranobe_items if item["entry"].last_read_at),
        None,
    )
    if top_ranobe is not None:
        candidates.append(
            top_ranobe if "kind" in top_ranobe else enrich_ranobe_item(top_ranobe)
        )

    manga_reading = await manga_library_items_for_user(user, conn, include_reading_only=True)
    if manga_reading:
        candidates.append(manga_reading[0])

    anime_watching = await anime_library_items_for_user(user, conn, include_watching_only=True)
    if anime_watching:
        candidates.append(anime_watching[0])

    if not candidates:
        return None
    candidates.sort(key=_read_only_key, reverse=True)
    return candidates[0]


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

    result: dict[int, dict[str, Any]] = {}
    for uid, (_ts, kind, data) in best.items():
        if kind == "ranobe":
            slug = data.slug_url
            name: str | None = None
            cover: str | None = None
            try:
                async with open_client(slug) as lib:
                    title = await lib.get_info()
                name = title.rus_name or title.name
                cover = title.cover.default or title.cover.md or title.cover.thumbnail
            except (RanobeLibError, httpx.TransportError, RuntimeError):
                pass
            vol, num = data.last_read_volume, data.last_read_number
            result[uid] = {
                "kind": "ranobe",
                "kind_label": MEDIA_KIND_LABELS["ranobe"],
                "slug_url": slug,
                "name": name or slug,
                "cover_url": cover,
                "href": f"/titles/{slug}",
                "chapter_label": f"Том {vol} · глава {num}" if vol and num else None,
                "verb": "Читает",
            }
        elif kind == "manga":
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
            result[uid] = {
                "kind": "manga",
                "kind_label": MEDIA_KIND_LABELS["manga"],
                "slug_url": slug,
                "name": name or slug,
                "cover_url": cover,
                "href": f"/manga/{quote(slug, safe='')}",
                "chapter_label": f"Том {vol} · глава {num}" if vol and num else None,
                "verb": "Читает",
            }
        else:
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
            result[uid] = {
                "kind": "anime",
                "kind_label": MEDIA_KIND_LABELS["anime"],
                "slug_url": alias,
                "name": name or alias,
                "cover_url": cover,
                "href": f"/anime/{quote(alias, safe='')}",
                "chapter_label": f"Серия {ep_ord}" if ep_ord else None,
                "verb": "Смотрит",
            }
    return result
