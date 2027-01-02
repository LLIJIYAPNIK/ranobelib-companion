"""Resolve related Manga & Ranobe titles for an AniLiberty anime release.

AniLiberty's API provides anime franchises (seasons/movies/OVAs) but no direct cross-links
to MangaLib or RanobeLib. This service bridges the gap by:
1. Cleaning the anime's Russian/English titles (stripping season/part/movie suffixes).
2. Concurrently searching MangaLib and RanobeLib catalogs via their existing SDK services
   with strict normalized-name similarity scoring so unrelated results are rejected.
3. Enriching the strongest match with lib.social's official ``get_relations()`` graph
   (``app/services/relations.py``) so sequels, spin-offs, manga, and light novels appear
   together with real relation labels and internal ``/manga/...`` & ``/titles/...`` links.

Results are cached per release alias with in-flight coalescing and graceful degradation:
any upstream timeout or error returns an empty result without affecting the watch page.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx
from aniliberty import Release
from mangalib import MangaLibError
from mangalib import Title as MangaTitle
from ranobelib import RanobeLibError
from ranobelib.models import Title as RanobeTitle

from app.services.anime import _AsyncTTLCache
from app.services.catalog import get_catalog
from app.services.manga import cover_url as manga_cover_url
from app.services.manga import list_manga_catalog
from app.services.relations import RelatedRelease, TitleRelations, manga_relations, title_relations

logger = logging.getLogger(__name__)

_SEARCH_TIMEOUT_S = 5.0
_RELATIONS_TIMEOUT_S = 4.5
_MIN_MATCH_SCORE = 0.68
_MAX_ITEMS_PER_KIND = 8

_SEASON_SUFFIX_RE = re.compile(
    r"""
    (?:\s*[:\-–—/|]\s*|\s+)
    (?:
        \d+\s*(?:-?[яйео]?[йе]?\s*)?(?:сезон|часть|курс|фильм|глава|арка)
        | (?:сезон|часть|фильм|тв|tv|ova|ona|special|movie|part|cour|season)\s*\d*
        | \d+(?:st|nd|rd|th)\s+season
        | финальн(?:ый|ая)\s+сезон(?:\s*[:\-–—]?\s*часть\s*\d+)?
        | финал(?:\s*[:\-–—]?\s*часть\s*\d+)?
        | final\s+season(?:\s+part\s*\d+)?
        | (?:ii|iii|iv|v|vi)$
        | \d+$
    )
    \s*$
    """,
    re.IGNORECASE | re.VERBOSE,
)
_BRACKETS_RE = re.compile(r"\s*[\(\[\{][^)\]\}]*[\)\]\}]\s*")
_NON_ALNUM_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACES_RE = re.compile(r"\s+")

_STOP_WORDS = frozenset(
    {
        "the",
        "of",
        "no",
        "wa",
        "ga",
        "to",
        "ni",
        "wo",
        "in",
        "on",
        "a",
        "an",
        "and",
        "и",
        "в",
        "на",
        "с",
        "о",
        "к",
        "по",
        "из",
    }
)


@dataclass(frozen=True)
class AnimeRelatedItem:
    kind: str  # "manga" | "ranobe"
    kind_label: str  # "Манга" | "Ранобэ"
    name: str
    relation: str
    format: str | None
    status: str | None
    cover_url: str | None
    href: str | None
    site: str | None = None

    @property
    def external(self) -> bool:
        return self.site is not None

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "kind_label": self.kind_label,
            "name": self.name,
            "relation": self.relation,
            "format": self.format,
            "status": self.status,
            "cover_url": self.cover_url,
            "href": self.href,
            "site": self.site,
            "external": self.external,
        }


@dataclass(frozen=True)
class AnimeRelatedMedia:
    manga: list[AnimeRelatedItem] = field(default_factory=list)
    novels: list[AnimeRelatedItem] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.manga or self.novels)

    def to_dict(self) -> dict[str, object]:
        return {
            "manga": [item.to_dict() for item in self.manga],
            "novels": [item.to_dict() for item in self.novels],
        }


_anime_relations_cache: _AsyncTTLCache[AnimeRelatedMedia] = _AsyncTTLCache(
    max_items=256, max_ttl=1800.0
)


def clear_anime_relations_cache() -> None:
    """Clear in-memory cache of resolved manga/ranobe relations (primarily for tests)."""
    _anime_relations_cache.clear()


def clean_title_query(raw: str | None) -> str:
    """Strip parenthetical tags and trailing season/part markers from an anime title."""
    if not raw:
        return ""
    text = _BRACKETS_RE.sub(" ", raw).strip()
    # Apply up to 3 passes for chained suffixes like "2 сезон: Часть 2".
    for _ in range(3):
        updated = _SEASON_SUFFIX_RE.sub("", text).strip(" :-–—/|")
        if updated == text or len(updated) < 3:
            break
        text = updated
    return _SPACES_RE.sub(" ", text).strip()


def normalize_title(raw: str | None) -> str:
    """Lowercase, fold ``ё -> е``, strip punctuation and collapse whitespace."""
    cleaned = clean_title_query(raw)
    if not cleaned:
        return ""
    folded = cleaned.lower().replace("ё", "е")
    folded = _NON_ALNUM_RE.sub(" ", folded)
    return _SPACES_RE.sub(" ", folded).strip()


def _tokens(normalized: str) -> set[str]:
    parts = [p for p in normalized.split() if len(p) > 1]
    meaningful = {p for p in parts if p not in _STOP_WORDS}
    return meaningful or set(parts)


def title_similarity(candidate_names: list[str | None], target_names: list[str | None]) -> float:
    """Score similarity in ``[0.0, 1.0]`` across all name variants of a candidate & anime."""
    targets = [n for raw in target_names if (n := normalize_title(raw))]
    candidates = [n for raw in candidate_names if (n := normalize_title(raw))]
    if not targets or not candidates:
        return 0.0

    best = 0.0
    for target in targets:
        t_toks = _tokens(target)
        for cand in candidates:
            if cand == target:
                return 1.0
            shorter, longer = (cand, target) if len(cand) <= len(target) else (target, cand)
            if len(shorter) >= 5 and shorter in longer:
                ratio = len(shorter) / max(len(longer), 1)
                if ratio >= 0.52:
                    best = max(best, 0.82 + 0.14 * ratio)
            c_toks = _tokens(cand)
            if t_toks and c_toks:
                inter = len(t_toks & c_toks)
                if inter:
                    union = len(t_toks | c_toks)
                    jaccard = inter / union
                    contain = inter / min(len(t_toks), len(c_toks))
                    score = 0.65 * jaccard + 0.35 * contain
                    if len(t_toks) >= 2 and len(c_toks) >= 2 and inter < 2:
                        score *= 0.6
                    best = max(best, score)
    return best


def extract_search_queries(release: Release) -> list[str]:
    """Build ordered, deduplicated search queries from a release's names."""
    raw_names = [
        release.name.main,
        release.name.english,
        getattr(release.name, "alternative", None),
    ]
    queries: list[str] = []
    seen: set[str] = set()
    for raw in raw_names:
        q = clean_title_query(raw)
        key = q.lower()
        if len(q) >= 2 and key not in seen:
            seen.add(key)
            queries.append(q)
    return queries[:2]


async def _search_manga(queries: list[str]) -> list[MangaTitle]:
    for query in queries:
        try:
            page = await asyncio.wait_for(
                list_manga_catalog(page=1, query=query, sort="views"),
                timeout=_SEARCH_TIMEOUT_S,
            )
            if page.items:
                return list(page.items[:8])
        except (MangaLibError, httpx.TransportError, TimeoutError, RuntimeError):
            logger.debug("anime relations manga search failed for %r", query, exc_info=True)
    return []


async def _search_ranobe(queries: list[str]) -> list[RanobeTitle]:
    for query in queries:
        try:
            async with get_catalog() as catalog:
                page = await asyncio.wait_for(
                    catalog.list_titles(page=1, per_page=10, query=query, sort="views"),
                    timeout=_SEARCH_TIMEOUT_S,
                )
            if page.items:
                return list(page.items[:8])
        except (RanobeLibError, httpx.TransportError, TimeoutError, RuntimeError):
            logger.debug("anime relations ranobe search failed for %r", query, exc_info=True)
    return []


def _manga_item_from_title(title: MangaTitle) -> AnimeRelatedItem:
    name = title.rus_name or title.eng_name or title.name
    slug_q = quote(title.slug_url, safe="")
    return AnimeRelatedItem(
        kind="manga",
        kind_label="Манга",
        name=name,
        relation="Первоисточник / манга",
        format=title.type.label if getattr(title, "type", None) else "Манга",
        status=title.status.label if title.status else None,
        cover_url=manga_cover_url(title),
        href=f"/manga/{slug_q}",
    )


def _ranobe_item_from_title(title: RanobeTitle) -> AnimeRelatedItem:
    name = title.rus_name or title.eng_name or title.name
    slug_q = quote(title.slug_url, safe="")
    return AnimeRelatedItem(
        kind="ranobe",
        kind_label="Ранобэ",
        name=name,
        relation="Первоисточник / ранобэ",
        format=title.type.label if getattr(title, "type", None) else "Ранобэ",
        status=title.status.label if title.status else None,
        cover_url=title.cover.default or title.cover.md or title.cover.thumbnail,
        href=f"/titles/{slug_q}",
    )


def _item_from_relation(rel: RelatedRelease, *, kind: str) -> AnimeRelatedItem:
    return AnimeRelatedItem(
        kind=kind,
        kind_label="Манга" if kind == "manga" else "Ранобэ",
        name=rel.name,
        relation=rel.relation,
        format=rel.format,
        status=rel.status,
        cover_url=rel.cover_url,
        href=rel.href,
        site=rel.site,
    )


def _pick_best_match[T](
    candidates: list[T],
    target_names: list[str | None],
) -> tuple[T | None, float]:
    best_item: T | None = None
    best_score = 0.0
    for item in candidates:
        names = [
            getattr(item, "rus_name", None),
            getattr(item, "eng_name", None),
            getattr(item, "name", None),
        ]
        score = title_similarity(names, target_names)
        if score > best_score:
            best_score = score
            best_item = item
    if best_score < _MIN_MATCH_SCORE:
        return None, 0.0
    return best_item, best_score


def _merge_items(
    primary: AnimeRelatedItem | None,
    graph_items: list[RelatedRelease],
    *,
    kind: str,
) -> list[AnimeRelatedItem]:
    out: list[AnimeRelatedItem] = []
    seen_hrefs: set[str] = set()
    seen_names: set[str] = set()

    def _add(item: AnimeRelatedItem) -> None:
        if len(out) >= _MAX_ITEMS_PER_KIND:
            return
        href_key = (item.href or "").rstrip("/")
        name_key = normalize_title(item.name)
        if href_key and href_key in seen_hrefs:
            return
        if not href_key and name_key and name_key in seen_names:
            return
        if href_key:
            seen_hrefs.add(href_key)
        if name_key:
            seen_names.add(name_key)
        out.append(item)

    if primary is not None:
        _add(primary)
    for rel in graph_items:
        _add(_item_from_relation(rel, kind=kind))
    return out


async def _fetch_graph(
    best_manga: MangaTitle | None,
    best_ranobe: RanobeTitle | None,
) -> tuple[TitleRelations, TitleRelations]:
    async def _safe_manga(slug: str) -> TitleRelations:
        try:
            return await asyncio.wait_for(manga_relations(slug), timeout=_RELATIONS_TIMEOUT_S)
        except (TimeoutError, RuntimeError):
            return TitleRelations()

    async def _safe_ranobe(slug: str) -> TitleRelations:
        try:
            return await asyncio.wait_for(title_relations(slug), timeout=_RELATIONS_TIMEOUT_S)
        except (TimeoutError, RuntimeError):
            return TitleRelations()

    m_task = _safe_manga(best_manga.slug_url) if best_manga else asyncio.sleep(0, TitleRelations())
    r_task = (
        _safe_ranobe(best_ranobe.slug_url) if best_ranobe else asyncio.sleep(0, TitleRelations())
    )
    m_rel, r_rel = await asyncio.gather(m_task, r_task)
    return m_rel, r_rel


async def resolve_anime_relations(release: Release) -> AnimeRelatedMedia:
    """Resolve related Manga & Ranobe items for an AniLiberty release (cached)."""

    async def _load() -> AnimeRelatedMedia:
        queries = extract_search_queries(release)
        if not queries:
            return AnimeRelatedMedia()

        target_names = [
            release.name.main,
            release.name.english,
            getattr(release.name, "alternative", None),
        ]
        manga_candidates, ranobe_candidates = await asyncio.gather(
            _search_manga(queries),
            _search_ranobe(queries),
        )
        best_manga, _ = _pick_best_match(manga_candidates, target_names)
        best_ranobe, _ = _pick_best_match(ranobe_candidates, target_names)

        if best_manga is None and best_ranobe is None:
            return AnimeRelatedMedia()

        manga_graph, ranobe_graph = await _fetch_graph(best_manga, best_ranobe)

        combined_manga_rels = [*ranobe_graph.manga, *manga_graph.manga]
        combined_novel_rels = [*manga_graph.novels, *ranobe_graph.novels]

        manga_items = _merge_items(
            _manga_item_from_title(best_manga) if best_manga else None,
            combined_manga_rels,
            kind="manga",
        )
        novel_items = _merge_items(
            _ranobe_item_from_title(best_ranobe) if best_ranobe else None,
            combined_novel_rels,
            kind="ranobe",
        )
        return AnimeRelatedMedia(manga=manga_items, novels=novel_items)

    return await _anime_relations_cache.get_or_load(release.alias, _load)
