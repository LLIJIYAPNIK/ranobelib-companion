"""Database layer and schema validation for AI-detected manga panel layouts."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from psycopg import AsyncConnection

from app.db.admin_data import _read_only

MAX_CHAPTERS_PER_UPLOAD = 2000
MAX_PAGES_PER_CHAPTER = 500
MAX_PANELS_PER_PAGE = 40


@dataclass(frozen=True)
class ChapterPanelLayout:
    slug_url: str
    volume: str
    number: str
    direction: str
    model_name: str
    pages: dict[str, list[list[float]]]  # str(page_number) -> [[x, y, w, h], ...]
    updated_at: str


@dataclass(frozen=True)
class MangaPanelSummary:
    slug_url: str
    direction: str
    model_name: str
    chapter_count: int
    page_count: int
    panel_count: int
    updated_at: str


@dataclass(frozen=True)
class ValidatedPanelUpload:
    slug_url: str
    direction: str
    model_name: str
    chapters: list[tuple[str, str, dict[str, list[list[float]]], int, int]]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def validate_panel_layout_payload(
    raw: Any,
    *,
    expected_slug_url: str | None = None,
) -> ValidatedPanelUpload:
    """Validate and normalize an uploaded ``.panels.json`` payload."""
    if not isinstance(raw, dict):
        raise ValueError("JSON разметки должен быть объектом")

    version = raw.get("version", 1)
    if version != 1:
        raise ValueError(f"Неподдерживаемая версия схемы разметки: {version!r}")

    slug_raw = expected_slug_url or raw.get("slug_url")
    if not isinstance(slug_raw, str) or not slug_raw.strip() or len(slug_raw.strip()) > 256:
        raise ValueError("Не указан корректный slug_url тайтла")
    slug_url = slug_raw.strip()

    direction_raw = str(raw.get("direction") or "rtl").strip().lower()
    if direction_raw not in ("rtl", "ltr"):
        raise ValueError("direction должен быть 'rtl' или 'ltr'")

    model_name = str(raw.get("model") or "").strip()[:128]

    chapters_raw = raw.get("chapters")
    if not isinstance(chapters_raw, dict) or not chapters_raw:
        raise ValueError("Поле chapters должно быть непустым объектом")
    if len(chapters_raw) > MAX_CHAPTERS_PER_UPLOAD:
        raise ValueError(f"Слишком много глав в одном файле (максимум {MAX_CHAPTERS_PER_UPLOAD})")

    validated_chapters: list[tuple[str, str, dict[str, list[list[float]]], int, int]] = []
    for ch_key, pages_raw in chapters_raw.items():
        if not isinstance(ch_key, str) or ":" not in ch_key:
            raise ValueError(f"Некорректный ключ главы {ch_key!r} (ожидается 'том:номер')")
        volume, number = ch_key.split(":", 1)
        volume = volume.strip()
        number = number.strip()
        if not volume or not number or len(volume) > 32 or len(number) > 32:
            raise ValueError(f"Некорректный том/номер главы: {ch_key!r}")

        if not isinstance(pages_raw, dict):
            raise ValueError(f"Страницы главы {ch_key!r} должны быть объектом")
        if len(pages_raw) > MAX_PAGES_PER_CHAPTER:
            raise ValueError(f"Слишком много страниц в главе {ch_key!r}")

        clean_pages: dict[str, list[list[float]]] = {}
        chapter_panels = 0
        for page_key, panels_raw in pages_raw.items():
            page_str = str(page_key).strip()
            if not page_str.isdigit() or int(page_str) < 1:
                raise ValueError(f"Некорректный номер страницы {page_key!r} в главе {ch_key!r}")
            if not isinstance(panels_raw, list) or len(panels_raw) > MAX_PANELS_PER_PAGE:
                raise ValueError(f"Некорректный список кадров на стр. {page_str} главы {ch_key!r}")

            clean_panels: list[list[float]] = []
            for box in panels_raw:
                if not isinstance(box, list) or len(box) != 4:
                    raise ValueError(f"Каждый кадр должен быть [x, y, w, h] (глава {ch_key!r})")
                try:
                    x, y, w, h = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"Координаты кадра должны быть числами ({ch_key!r})") from exc
                if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
                    raise ValueError(
                        f"Координаты кадра вне диапазона 0..1 (глава {ch_key!r}, стр. {page_str})"
                    )
                clean_panels.append([round(x, 4), round(y, 4), round(w, 4), round(h, 4)])
            clean_pages[page_str] = clean_panels
            chapter_panels += len(clean_panels)

        if clean_pages:
            validated_chapters.append(
                (volume, number, clean_pages, len(clean_pages), chapter_panels)
            )

    if not validated_chapters:
        raise ValueError("В разметке нет ни одной страницы с кадрами")

    return ValidatedPanelUpload(
        slug_url=slug_url,
        direction=direction_raw,
        model_name=model_name,
        chapters=validated_chapters,
    )


async def upsert_manga_panel_layout(
    conn: AsyncConnection,
    upload: ValidatedPanelUpload,
    *,
    replace_existing: bool = False,
) -> MangaPanelSummary:
    """Insert or update chapter panel layouts for ``upload.slug_url``."""
    now = _utc_now()
    if replace_existing:
        await conn.execute(
            "DELETE FROM manga_panel_layouts WHERE slug_url = %s",
            (upload.slug_url,),
        )

    rows = [
        (
            upload.slug_url,
            volume,
            number,
            upload.direction,
            upload.model_name,
            json.dumps(pages, separators=(",", ":")),
            page_count,
            panel_count,
            now,
        )
        for volume, number, pages, page_count, panel_count in upload.chapters
    ]
    async with conn.cursor() as cur:
        await cur.executemany(
            """
            INSERT INTO manga_panel_layouts (
                slug_url, volume, number, direction, model_name,
                pages_json, page_count, panel_count, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)
            ON CONFLICT (slug_url, volume, number) DO UPDATE SET
                direction = EXCLUDED.direction,
                model_name = EXCLUDED.model_name,
                pages_json = EXCLUDED.pages_json,
                page_count = EXCLUDED.page_count,
                panel_count = EXCLUDED.panel_count,
                updated_at = EXCLUDED.updated_at
            """,
            rows,
        )

    summary = await get_manga_panel_summary(conn, upload.slug_url)
    assert summary is not None
    return summary


async def get_chapter_panels(
    conn: AsyncConnection,
    slug_url: str,
    volume: str,
    number: str,
) -> ChapterPanelLayout | None:
    """Fetch AI panel layout for a single chapter, or ``None`` if not annotated."""
    cur = await conn.execute(
        """
        SELECT slug_url, volume, number, direction, model_name, pages_json, updated_at
        FROM manga_panel_layouts
        WHERE slug_url = %s AND volume = %s AND number = %s
        """,
        (slug_url, volume, number),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    pages_raw = row["pages_json"]
    if isinstance(pages_raw, str):
        pages_raw = json.loads(pages_raw)
    return ChapterPanelLayout(
        slug_url=row["slug_url"],
        volume=row["volume"],
        number=row["number"],
        direction=row["direction"],
        model_name=row["model_name"],
        pages=pages_raw if isinstance(pages_raw, dict) else {},
        updated_at=row["updated_at"],
    )


async def list_panel_enabled_slugs(conn: AsyncConnection, slug_urls: Sequence[str]) -> set[str]:
    """Return the subset of ``slug_urls`` that have at least one annotated chapter."""
    cleaned = [s for s in slug_urls if s]
    if not cleaned:
        return set()
    cur = await conn.execute(
        "SELECT DISTINCT slug_url FROM manga_panel_layouts WHERE slug_url = ANY(%s)",
        (cleaned,),
    )
    rows = await cur.fetchall()
    return {str(row["slug_url"]) for row in rows}


async def has_manga_panels(conn: AsyncConnection, slug_url: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM manga_panel_layouts WHERE slug_url = %s LIMIT 1",
        (slug_url,),
    )
    return (await cur.fetchone()) is not None


async def get_manga_panel_summary(conn: AsyncConnection, slug_url: str) -> MangaPanelSummary | None:
    cur = await conn.execute(
        """
        SELECT
            slug_url,
            MAX(direction) AS direction,
            MAX(model_name) AS model_name,
            COUNT(*) AS chapter_count,
            COALESCE(SUM(page_count), 0) AS page_count,
            COALESCE(SUM(panel_count), 0) AS panel_count,
            MAX(updated_at) AS updated_at
        FROM manga_panel_layouts
        WHERE slug_url = %s
        GROUP BY slug_url
        """,
        (slug_url,),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return MangaPanelSummary(
        slug_url=row["slug_url"],
        direction=row["direction"],
        model_name=row["model_name"],
        chapter_count=int(row["chapter_count"]),
        page_count=int(row["page_count"]),
        panel_count=int(row["panel_count"]),
        updated_at=row["updated_at"],
    )


async def list_manga_panel_summaries(conn: AsyncConnection) -> list[MangaPanelSummary]:
    async with _read_only(conn):
        cur = await conn.execute(
            """
            SELECT
                slug_url,
                MAX(direction) AS direction,
                MAX(model_name) AS model_name,
                COUNT(*) AS chapter_count,
                COALESCE(SUM(page_count), 0) AS page_count,
                COALESCE(SUM(panel_count), 0) AS panel_count,
                MAX(updated_at) AS updated_at
            FROM manga_panel_layouts
            GROUP BY slug_url
            ORDER BY MAX(updated_at) DESC, slug_url ASC
            """
        )
        rows = await cur.fetchall()
    return [
        MangaPanelSummary(
            slug_url=row["slug_url"],
            direction=row["direction"],
            model_name=row["model_name"],
            chapter_count=int(row["chapter_count"]),
            page_count=int(row["page_count"]),
            panel_count=int(row["panel_count"]),
            updated_at=row["updated_at"],
        )
        for row in rows
    ]


async def delete_manga_panel_layout(conn: AsyncConnection, slug_url: str) -> int:
    """Remove all stored chapter panel layouts for ``slug_url``; returns deleted chapter count."""
    cur = await conn.execute(
        "DELETE FROM manga_panel_layouts WHERE slug_url = %s",
        (slug_url,),
    )
    return cur.rowcount or 0
