"""Batch CBZ-to-JSON panel markup pipeline with checkpoint/resume support."""

from __future__ import annotations

import io
import json
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PIL import Image

from tools.manga_panels.cbz import CbzPageRef, inspect_cbz
from tools.manga_panels.detectors import PanelDetector
from tools.manga_panels.postprocess import process_page_detections

SCHEMA_VERSION = 1


def _load_existing_chapters(path: Path) -> dict[str, dict[str, list[list[float]]]]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    chapters = data.get("chapters")
    return chapters if isinstance(chapters, dict) else {}


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    # On Windows, antivirus/IDE indexers can transiently lock the destination file for a few ms.
    for attempt in range(6):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.1 * (attempt + 1))


def generate_cbz_layout(
    cbz_path: Path,
    detector: PanelDetector,
    output_path: Path,
    *,
    slug_override: str | None = None,
    direction_override: str | None = None,
    batch_size: int = 4,
    limit: int | None = None,
    chapter_filter: set[str] | None = None,
    sort_mode: str = "xycut",
    resume: bool = True,
    checkpoint_every: int = 64,
    on_progress: Callable[[int, int, float], None] | None = None,
) -> dict[str, Any]:
    """Run ``detector`` over pages in ``cbz_path`` and write normalized panel JSON."""
    meta = inspect_cbz(cbz_path)
    slug_url = slug_override or meta.slug_url or cbz_path.stem
    direction = direction_override or meta.direction

    target_pages: list[CbzPageRef] = meta.pages
    if chapter_filter:
        target_pages = [p for p in target_pages if p.chapter_key in chapter_filter]
    if limit is not None and limit > 0:
        target_pages = target_pages[:limit]

    checkpoint_path = output_path.with_suffix(".partial.json")
    chapters: dict[str, dict[str, list[list[float]]]] = {}
    if resume:
        chapters = _load_existing_chapters(checkpoint_path) or _load_existing_chapters(output_path)

    pending: list[CbzPageRef] = [
        p for p in target_pages if str(p.page_number) not in chapters.get(p.chapter_key, {})
    ]

    total = len(target_pages)
    done_count = total - len(pending)
    started = time.monotonic()

    def _build_payload() -> dict[str, Any]:
        return {
            "version": SCHEMA_VERSION,
            "slug_url": slug_url,
            "series": meta.series,
            "direction": direction,
            "model": detector.model_name,
            "chapters": chapters,
        }

    if on_progress is not None:
        on_progress(done_count, total, 0.0)

    since_checkpoint = 0
    step = max(1, batch_size)
    with zipfile.ZipFile(cbz_path, "r") as archive:
        for start in range(0, len(pending), step):
            batch_refs = pending[start : start + step]
            pil_images: list[Image.Image] = []
            for ref in batch_refs:
                raw_bytes = archive.read(ref.member_name)
                img = Image.open(io.BytesIO(raw_bytes))
                img.load()
                pil_images.append(img)

            detections = detector.detect_batch(pil_images)
            for ref, det in zip(batch_refs, detections, strict=True):
                normalized = process_page_detections(
                    det.panels,
                    det.texts,
                    det.width,
                    det.height,
                    direction=direction,
                    sort_mode=sort_mode,
                )
                chapters.setdefault(ref.chapter_key, {})[str(ref.page_number)] = normalized

            for img in pil_images:
                img.close()

            done_count += len(batch_refs)
            since_checkpoint += len(batch_refs)
            if on_progress is not None:
                on_progress(done_count, total, time.monotonic() - started)

            if checkpoint_every > 0 and since_checkpoint >= checkpoint_every:
                _write_json_atomic(checkpoint_path, _build_payload())
                since_checkpoint = 0

    payload = _build_payload()
    _write_json_atomic(output_path, payload)
    checkpoint_path.unlink(missing_ok=True)
    return payload
