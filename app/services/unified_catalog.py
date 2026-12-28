"""Unified cross-format catalog & search composer (Ranobe + Manga + Anime).

Combines ``ranobelib``, ``mangalib``, and ``aniliberty`` listings into a single
transparent catalog feed (``/catalog``) and live search suggest (``/catalog/suggest``),
with automatic Russian genre-name mapping and graceful per-source degradation.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from aniliberty import AniLibertyError, Release
from mangalib import MangaLibError
from mangalib import Title as MangaTitle
from ranobelib.models import Title as RanobeTitle

from app.services.anime import get_catalog_references as get_anime_refs
from app.services.anime import list_catalog_releases, poster_url
from app.services.manga import cover_url as manga_cover_url
from app.services.manga import get_manga_catalog_references, list_manga_catalog

logger = logging.getLogger(__name__)

_SOURCE_TIMEOUT_S = 5.0

_GENRE_SYNONYMS: dict[str, str] = {
    "боевик": "экшен",
    "экшн": "экшен",
    "исэкай": "исекай",
    "сёнэн": "сенен",
    "сёнен": "сенен",
    "сёдзё": "седзе",
    "сёдзе": "седзе",
    "сэйнэн": "сейнен",
    "научная фантастика": "фантастика",
    "sci-fi": "фантастика",
    "триллер": "триллер",
}


def _norm_genre(name: str) -> str:
    cleaned = name.strip().lower().replace("ё", "е")
    return _GENRE_SYNONYMS.get(cleaned, cleaned)


_MANGA_SORT_MAP: dict[str, str] = {
    "last_chapter_at": "last_chapter_at",
    "created_at": "created_at",
    "views": "views",
    "chap_count": "chap_count",
    "rate_avg": "rate_avg",
    "name": "name",
}

_ANIME_SORT_MAP: dict[str, str] = {
    "last_chapter_at": "FRESH_AT_DESC",
    "created_at": "CREATED_AT_DESC",
    "views": "RATING_DESC",
    "chap_count": "RATING_DESC",
    "rate_avg": "RATING_DESC",
    "name": "FRESH_AT_DESC",
}


@dataclass(frozen=True)
class UnifiedCatalogCard:
    kind: str
    kind_label: str
    slug_url: str
    item_key: str
    name: str
    cover_url: str | None
    facts: str
    href: str
    lamp_url: str
    in_library: bool | None
    library_add_url: str
    library_add_method: str
    library_remove_url: str
    library_remove_method: str


def ranobe_title_to_unified(
    title: RanobeTitle, *, in_library: set[str] | None
) -> UnifiedCatalogCard:
    name = title.rus_name or title.name
    cover = title.cover.default or title.cover.md or title.cover.thumbnail
    facts = " · ".join(
        p
        for p in (
            title.status.label if title.status else None,
            title.country.name if title.country else None,
        )
        if p
    )
    slug_q = quote(title.slug_url, safe="")
    return UnifiedCatalogCard(
        kind="ranobe",
        kind_label="Ранобэ",
        slug_url=title.slug_url,
        item_key=title.slug_url,
        name=name,
        cover_url=cover,
        facts=facts,
        href=f"/titles/{title.slug_url}",
        lamp_url=f"/titles/{slug_q}/lamp",
        in_library=(title.slug_url in in_library) if in_library is not None else None,
        library_add_url=f"/library/{slug_q}/add",
        library_add_method="POST",
        library_remove_url=f"/library/{slug_q}/remove",
        library_remove_method="POST",
    )


def manga_title_to_unified(title: MangaTitle, *, in_library: set[str] | None) -> UnifiedCatalogCard:
    name = title.rus_name or title.name
    cover = manga_cover_url(title)
    facts = " · ".join(
        p
        for p in (
            title.status.label if title.status else None,
            title.country.name if title.country else None,
            f"{title.chapter_count} гл." if title.chapter_count else None,
        )
        if p
    )
    slug_q = quote(title.slug_url, safe="")
    return UnifiedCatalogCard(
        kind="manga",
        kind_label="Манга",
        slug_url=title.slug_url,
        item_key=f"manga:{title.slug_url}",
        name=name,
        cover_url=cover,
        facts=facts,
        href=f"/manga/{slug_q}",
        lamp_url=f"/manga/{slug_q}/lamp",
        in_library=(title.slug_url in in_library) if in_library is not None else None,
        library_add_url=f"/manga/{slug_q}/library",
        library_add_method="POST",
        library_remove_url=f"/manga/{slug_q}/library",
        library_remove_method="DELETE",
    )


def anime_release_to_unified(
    release: Release, *, in_library: set[str] | None
) -> UnifiedCatalogCard:
    name = release.name.main
    cover = poster_url(release.poster)
    type_label = (release.type.description or release.type.value) if release.type else None
    facts = " · ".join(
        p
        for p in (
            "Онгоинг" if release.is_ongoing else None,
            type_label,
            f"{release.episodes_total} эп." if release.episodes_total else None,
            str(release.year) if release.year else None,
        )
        if p
    )
    alias_q = quote(release.alias, safe="")
    return UnifiedCatalogCard(
        kind="anime",
        kind_label="Аниме",
        slug_url=release.alias,
        item_key=f"anime:{release.alias}",
        name=name,
        cover_url=cover,
        facts=facts,
        href=f"/anime/{alias_q}",
        lamp_url=f"/anime/{alias_q}/lamp",
        in_library=(release.alias in in_library) if in_library is not None else None,
        library_add_url=f"/anime/{alias_q}/library",
        library_add_method="POST",
        library_remove_url=f"/anime/{alias_q}/library",
        library_remove_method="DELETE",
    )


async def fetch_manga_unified_items(
    *,
    page: int,
    query: str | None,
    sort: str,
    genre_names: list[str],
    in_library: set[str] | None,
    limit: int = 12,
) -> tuple[list[UnifiedCatalogCard], bool]:
    """Fetch one page of manga cards mapped into ``UnifiedCatalogCard``."""
    try:
        manga_genres: list[int] = []
        if genre_names:
            refs = await asyncio.wait_for(get_manga_catalog_references(), timeout=_SOURCE_TIMEOUT_S)
            by_norm = {_norm_genre(g.name): g.id for g in refs.genres}
            manga_genres = [
                by_norm[_norm_genre(n)] for n in genre_names if _norm_genre(n) in by_norm
            ]
            if not manga_genres:
                return [], False

        manga_sort = _MANGA_SORT_MAP.get(sort, "last_chapter_at")
        page_data = await asyncio.wait_for(
            list_manga_catalog(
                page=page,
                query=query or None,
                sort=manga_sort,
                genres=manga_genres or None,
            ),
            timeout=_SOURCE_TIMEOUT_S,
        )
        cards = [manga_title_to_unified(t, in_library=in_library) for t in page_data.items[:limit]]
        return cards, bool(page_data.has_next_page)
    except (MangaLibError, httpx.TransportError, TimeoutError, RuntimeError):
        logger.debug("unified catalog manga source degraded", exc_info=True)
        return [], False


async def fetch_anime_unified_items(
    *,
    page: int,
    query: str | None,
    sort: str,
    genre_names: list[str],
    in_library: set[str] | None,
    limit: int = 12,
) -> tuple[list[UnifiedCatalogCard], bool]:
    """Fetch one page of anime cards mapped into ``UnifiedCatalogCard``."""
    try:
        anime_genres: list[int] = []
        if genre_names:
            refs = await asyncio.wait_for(get_anime_refs(), timeout=_SOURCE_TIMEOUT_S)
            by_norm = {_norm_genre(g.name): g.id for g in refs.genres}
            anime_genres = [
                by_norm[_norm_genre(n)] for n in genre_names if _norm_genre(n) in by_norm
            ]
            if not anime_genres:
                return [], False

        anime_sort = _ANIME_SORT_MAP.get(sort, "FRESH_AT_DESC")
        page_data = await asyncio.wait_for(
            list_catalog_releases(
                genres=anime_genres,
                search=query or None,
                sorting=anime_sort,
                page=page,
                limit=limit,
            ),
            timeout=_SOURCE_TIMEOUT_S,
        )
        cards = [
            anime_release_to_unified(r, in_library=in_library) for r in page_data.items[:limit]
        ]
        return cards, bool(page_data.has_next_page)
    except (AniLibertyError, httpx.TransportError, TimeoutError, RuntimeError):
        logger.debug("unified catalog anime source degraded", exc_info=True)
        return [], False


def interleave_unified_items(*groups: list[UnifiedCatalogCard]) -> list[UnifiedCatalogCard]:
    """Round-robin interleave non-empty format lists so all 3 formats feel seamlessly mixed."""
    queues = [list(g) for g in groups if g]
    out: list[UnifiedCatalogCard] = []
    idx = 0
    while any(queues):
        active = [q for q in queues if q]
        for q in active:
            out.append(q.pop(0))
        idx += 1
        if idx > 500:
            break
    return out


async def suggest_manga_items(query: str, limit: int = 3) -> list[dict[str, Any]]:
    cleaned = query.strip()
    if len(cleaned) < 2:
        return []
    try:
        page_data = await asyncio.wait_for(
            list_manga_catalog(page=1, query=cleaned, sort="views"),
            timeout=_SOURCE_TIMEOUT_S,
        )
    except (MangaLibError, httpx.TransportError, TimeoutError, RuntimeError):
        return []
    out: list[dict[str, Any]] = []
    for title in page_data.items[:limit]:
        name = title.rus_name or title.name
        facts = [
            title.status.label if title.status else None,
            title.country.name if title.country else None,
        ]
        out.append(
            {
                "slug_url": title.slug_url,
                "kind": "manga",
                "kind_label": "Манга",
                "url": f"/manga/{quote(title.slug_url, safe='')}",
                "name": name,
                "alt_names": list(
                    dict.fromkeys(n for n in (title.eng_name, title.name) if n and n != name)
                ),
                "cover": manga_cover_url(title),
                "meta": " · ".join(f for f in facts if f),
            }
        )
    return out


async def suggest_anime_items(query: str, limit: int = 3) -> list[dict[str, Any]]:
    cleaned = query.strip()
    if len(cleaned) < 2:
        return []
    try:
        page_data = await asyncio.wait_for(
            list_catalog_releases(search=cleaned, sorting="RATING_DESC", page=1, limit=limit),
            timeout=_SOURCE_TIMEOUT_S,
        )
    except (AniLibertyError, httpx.TransportError, TimeoutError, RuntimeError):
        return []
    out: list[dict[str, Any]] = []
    for rel in page_data.items[:limit]:
        name = rel.name.main
        type_label = (rel.type.description or rel.type.value) if rel.type else None
        facts = [
            "Онгоинг" if rel.is_ongoing else None,
            type_label,
            str(rel.year) if rel.year else None,
        ]
        out.append(
            {
                "slug_url": rel.alias,
                "kind": "anime",
                "kind_label": "Аниме",
                "url": f"/anime/{quote(rel.alias, safe='')}",
                "name": name,
                "alt_names": [rel.name.english]
                if rel.name.english and rel.name.english != name
                else [],
                "cover": poster_url(rel.poster),
                "meta": " · ".join(f for f in facts if f),
            }
        )
    return out


def interleave_suggestions(
    ranobe: list[dict[str, Any]],
    manga: list[dict[str, Any]],
    anime: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    queues = [list(ranobe), list(manga), list(anime)]
    out: list[dict[str, Any]] = []
    while len(out) < limit and any(queues):
        for q in queues:
            if q and len(out) < limit:
                out.append(q.pop(0))
    return out
