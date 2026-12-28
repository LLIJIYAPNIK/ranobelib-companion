"""Interactive local HTML previewer for Guided View and debug bounding-box inspection."""

from __future__ import annotations

import html
import json
import zipfile
from pathlib import Path
from typing import Any

from tools.manga_panels.cbz import CbzPageRef, inspect_cbz

_TEMPLATE_PATH = Path(__file__).with_name("preview_template.html")


def _select_sample_pages(
    pages: list[CbzPageRef],
    chapters_layout: dict[str, dict[str, list[list[float]]]],
    *,
    max_pages: int,
    chapter_filter: set[str] | None,
) -> list[CbzPageRef]:
    available = [
        p
        for p in pages
        if str(p.page_number) in chapters_layout.get(p.chapter_key, {})
        and (not chapter_filter or p.chapter_key in chapter_filter)
    ]
    if len(available) <= max_pages:
        return available
    step = (len(available) - 1) / max(1, max_pages - 1)
    chosen_indices = sorted({round(i * step) for i in range(max_pages)})
    return [available[i] for i in chosen_indices]


def build_interactive_preview(
    cbz_path: Path,
    layout: dict[str, Any],
    output_dir: Path,
    *,
    max_pages: int = 24,
    chapter_filter: set[str] | None = None,
) -> Path:
    """Extract sample pages and write a self-contained interactive Guided View HTML viewer."""
    meta = inspect_cbz(cbz_path)
    chapters_layout: dict[str, dict[str, list[list[float]]]] = layout.get("chapters", {})
    selected = _select_sample_pages(
        meta.pages, chapters_layout, max_pages=max_pages, chapter_filter=chapter_filter
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = output_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    preview_items: list[dict[str, Any]] = []
    with zipfile.ZipFile(cbz_path, "r") as archive:
        for order_idx, page in enumerate(selected, 1):
            ext = Path(page.member_name).suffix.lower() or ".jpg"
            rel_name = f"pages/{order_idx:04d}{ext}"
            (output_dir / rel_name).write_bytes(archive.read(page.member_name))
            panels = chapters_layout.get(page.chapter_key, {}).get(str(page.page_number), [])
            label = f"Том {page.volume} · Гл. {page.chapter_number} · Стр. {page.page_number}"
            preview_items.append(
                {
                    "src": rel_name,
                    "volume": page.volume,
                    "chapter": page.chapter_number,
                    "page": page.page_number,
                    "label": label,
                    "panels": panels,
                }
            )

    title_label = meta.series or layout.get("slug_url") or cbz_path.stem
    payload = {
        "title": title_label,
        "slug_url": layout.get("slug_url") or meta.slug_url or "",
        "model": layout.get("model") or "unknown",
        "direction": layout.get("direction") or meta.direction,
        "pages": preview_items,
    }
    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    safe_title = html.escape(title_label)
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html_text = template.replace("__TITLE__", safe_title).replace("__PAYLOAD_JSON__", safe_json)

    index_path = output_dir / "index.html"
    index_path.write_text(html_text, encoding="utf-8")
    return index_path
