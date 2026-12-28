"""Unit tests for the local AI manga panel markup & Guided View preview toolkit."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from PIL import Image

from tools.manga_panels.cbz import inspect_cbz
from tools.manga_panels.detectors import RawPageDetection
from tools.manga_panels.pipeline import _write_json_atomic, generate_cbz_layout
from tools.manga_panels.postprocess import (
    expand_panels_for_speech_bubbles,
    process_page_detections,
    sort_panels_reading_order,
)
from tools.manga_panels.preview import build_interactive_preview


def _jpeg_bytes(width: int = 800, height: int = 1200) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(240, 240, 240)).save(buf, format="JPEG")
    return buf.getvalue()


def _make_sample_cbz(path: Path) -> Path:
    comic_info = """<?xml version='1.0' encoding='utf-8'?>
<ComicInfo>
  <Series>Клинок, рассекающий демонов</Series>
  <Web>https://mangalib.me/ru/manga/3595--kimetsu-no-yaiba</Web>
  <Manga>YesAndRightToLeft</Manga>
  <Pages>
    <Page Image="0" ImageWidth="800" ImageHeight="1200" Bookmark="Том 1 Глава 1 — Жестокость" />
    <Page Image="1" ImageWidth="800" ImageHeight="1200" />
    <Page Image="2" ImageWidth="1600" ImageHeight="1100" Bookmark="Том 1 Глава 2.5 — Тест" />
  </Pages>
</ComicInfo>
"""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("0001.jpg", _jpeg_bytes(800, 1200))
        zf.writestr("0002.jpg", _jpeg_bytes(800, 1200))
        zf.writestr("0003.jpg", _jpeg_bytes(1600, 1100))
        zf.writestr("ComicInfo.xml", comic_info)
    return path


def test_inspect_cbz_reads_comicinfo_slug_direction_and_chapter_bookmarks(tmp_path: Path) -> None:
    cbz = _make_sample_cbz(tmp_path / "kimetsu.cbz")
    meta = inspect_cbz(cbz)

    assert meta.slug_url == "3595--kimetsu-no-yaiba"
    assert meta.series == "Клинок, рассекающий демонов"
    assert meta.direction == "rtl"
    assert [(p.chapter_key, p.page_number, p.member_name) for p in meta.pages] == [
        ("1:1", 1, "0001.jpg"),
        ("1:1", 2, "0002.jpg"),
        ("1:2.5", 1, "0003.jpg"),
    ]


def test_rtl_xy_cut_handles_tall_right_panel_next_to_two_stacked_left_panels() -> None:
    # Classic manga layout:
    #   [ left_top   ] [           ]
    #   [ left_bot   ] [ tall_right]
    #   [      bottom_wide         ]
    tall_right = (420.0, 20.0, 780.0, 700.0)
    left_top = (20.0, 20.0, 400.0, 340.0)
    left_bot = (20.0, 360.0, 400.0, 700.0)
    bottom_wide = (20.0, 720.0, 780.0, 1180.0)

    ordered = sort_panels_reading_order(
        [bottom_wide, left_bot, left_top, tall_right], 800, 1200, direction="rtl"
    )
    assert ordered == [tall_right, left_top, left_bot, bottom_wide]

    # LTR should read left column (top->bot) first, then tall_right, then bottom_wide
    ordered_ltr = sort_panels_reading_order(
        [bottom_wide, left_bot, left_top, tall_right], 800, 1200, direction="ltr"
    )
    assert ordered_ltr == [left_top, left_bot, tall_right, bottom_wide]


def test_bubble_expansion_pads_panel_for_spilling_speech_bubble() -> None:
    panel = (400.0, 100.0, 760.0, 400.0)
    spilling_bubble = (370.0, 120.0, 460.0, 220.0)  # spills 30px past left edge

    expanded = expand_panels_for_speech_bubbles([panel], [spilling_bubble], 800, 1200)
    assert expanded[0][0] <= 370.0
    assert expanded[0][2] == 760.0


def test_process_page_detections_handles_empty_spread_and_single_page() -> None:
    assert process_page_detections([], [], 800, 1200, direction="rtl") == [[0.0, 0.0, 1.0, 1.0]]
    assert process_page_detections([], [], 1600, 1100, direction="rtl") == [
        [0.5, 0.0, 0.5, 1.0],
        [0.0, 0.0, 0.5, 1.0],
    ]


class _FakeDetector:
    model_name = "fake-magi"

    def __init__(self) -> None:
        self.calls = 0

    def detect_batch(self, images: list[Image.Image]) -> list[RawPageDetection]:
        self.calls += len(images)
        out: list[RawPageDetection] = []
        for img in images:
            w, h = img.width, img.height
            out.append(
                RawPageDetection(
                    width=w,
                    height=h,
                    panels=[
                        [w * 0.52, h * 0.04, w * 0.96, h * 0.48],
                        [w * 0.04, h * 0.04, w * 0.48, h * 0.48],
                        [w * 0.04, h * 0.52, w * 0.96, h * 0.96],
                    ],
                    texts=[],
                )
            )
        return out


def test_pipeline_generates_json_resumes_and_builds_interactive_preview(tmp_path: Path) -> None:
    cbz = _make_sample_cbz(tmp_path / "kimetsu.cbz")
    out_json = tmp_path / "kimetsu.panels.json"
    detector = _FakeDetector()

    payload = generate_cbz_layout(cbz, detector, out_json, batch_size=2)
    assert detector.calls == 3
    assert payload["slug_url"] == "3595--kimetsu-no-yaiba"
    assert payload["direction"] == "rtl"
    assert set(payload["chapters"].keys()) == {"1:1", "1:2.5"}
    assert len(payload["chapters"]["1:1"]["1"]) == 3
    assert json.loads(out_json.read_text(encoding="utf-8")) == payload

    # Resuming an already-complete layout does zero additional detector calls
    detector2 = _FakeDetector()
    generate_cbz_layout(cbz, detector2, out_json, resume=True)
    assert detector2.calls == 0

    # Interactive Guided View preview HTML + extracted page images
    preview_dir = tmp_path / "preview"
    index_html = build_interactive_preview(cbz, payload, preview_dir, max_pages=10)
    assert index_html.is_file()
    html_text = index_html.read_text(encoding="utf-8")
    assert "Плавная манга" in html_text
    assert "3595--kimetsu-no-yaiba" in html_text
    assert len(list((preview_dir / "pages").glob("*.jpg"))) == 3


def test_write_json_atomic_retries_transient_permission_error(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "layout.panels.json"
    real_replace = Path.replace
    attempts = 0

    def flaky_replace(self: Path, dst: Path) -> Path:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError("transient antivirus lock")
        return real_replace(self, dst)

    monkeypatch.setattr(Path, "replace", flaky_replace)
    monkeypatch.setattr("tools.manga_panels.pipeline.time.sleep", lambda _: None)

    _write_json_atomic(target, {"ok": True})
    assert attempts == 3
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}
