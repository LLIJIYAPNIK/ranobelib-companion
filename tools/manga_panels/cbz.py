"""CBZ archive inspection and ComicInfo.xml chapter/page mapping."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"})
_BOOKMARK_RE = re.compile(r"^Том\s+(\S+)\s+Глава\s+(\S+)(?:\s+[—-]\s+.*)?$")
_NATURAL_RE = re.compile(r"(\d+)")


@dataclass(frozen=True)
class CbzPageRef:
    """One page image inside a CBZ mapped back to its site chapter/page coordinates."""

    archive_index: int
    member_name: str
    volume: str
    chapter_number: str
    page_number: int
    width: int | None = None
    height: int | None = None

    @property
    def chapter_key(self) -> str:
        return f"{self.volume}:{self.chapter_number}"


@dataclass(frozen=True)
class CbzMetadata:
    slug_url: str | None
    series: str | None
    direction: str  # "rtl" | "ltr"
    pages: list[CbzPageRef]


def _natural_sort_key(name: str) -> list[int | str]:
    return [int(part) if part.isdigit() else part.lower() for part in _NATURAL_RE.split(name)]


def _extract_slug_from_web(web_url: str | None) -> str | None:
    if not web_url:
        return None
    parts = [segment for segment in urlparse(web_url.strip()).path.split("/") if segment]
    return parts[-1] if parts else None


def _parse_bookmark(bookmark: str | None) -> tuple[str, str] | None:
    if not bookmark:
        return None
    match = _BOOKMARK_RE.match(bookmark.strip())
    if not match:
        return None
    return match.group(1), match.group(2)


def _int_or_none(raw: str | None) -> int | None:
    if raw and raw.strip().isdigit():
        return int(raw.strip())
    return None


def inspect_cbz(cbz_path: Path) -> CbzMetadata:
    """Read ``ComicInfo.xml`` (if present) and build the ordered page-to-chapter map."""
    with zipfile.ZipFile(cbz_path, "r") as archive:
        image_members = sorted(
            (
                name
                for name in archive.namelist()
                if not name.endswith("/") and Path(name).suffix.lower() in _IMAGE_EXTENSIONS
            ),
            key=_natural_sort_key,
        )

        comic_info_member = next(
            (name for name in archive.namelist() if Path(name).name.lower() == "comicinfo.xml"),
            None,
        )
        root: ET.Element | None = None
        if comic_info_member is not None:
            root = ET.fromstring(archive.read(comic_info_member))

    slug_url: str | None = None
    series: str | None = None
    direction = "rtl"
    default_volume = "1"
    default_chapter = "1"
    page_meta: dict[int, tuple[tuple[str, str] | None, int | None, int | None]] = {}

    if root is not None:
        slug_url = _extract_slug_from_web(root.findtext("Web"))
        series = (root.findtext("Series") or "").strip() or None
        manga_tag = (root.findtext("Manga") or "").strip().lower()
        if manga_tag:
            direction = "rtl" if "righttoleft" in manga_tag else "ltr"
        vol_text = (root.findtext("Volume") or "").strip()
        num_text = (root.findtext("Number") or "").strip()
        if vol_text:
            default_volume = vol_text
        if num_text:
            default_chapter = num_text

        pages_el = root.find("Pages")
        if pages_el is not None:
            for page_el in pages_el.findall("Page"):
                idx = _int_or_none(page_el.attrib.get("Image"))
                if idx is None:
                    continue
                bm = _parse_bookmark(page_el.attrib.get("Bookmark"))
                w = _int_or_none(page_el.attrib.get("ImageWidth"))
                h = _int_or_none(page_el.attrib.get("ImageHeight"))
                page_meta[idx] = (bm, w, h)

    current_vol = default_volume
    current_ch = default_chapter
    page_in_chapter = 0
    refs: list[CbzPageRef] = []

    for idx, member in enumerate(image_members):
        meta = page_meta.get(idx)
        bm = meta[0] if meta is not None else None
        width = meta[1] if meta is not None else None
        height = meta[2] if meta is not None else None
        if bm is not None:
            current_vol, current_ch = bm
            page_in_chapter = 1
        else:
            page_in_chapter += 1

        refs.append(
            CbzPageRef(
                archive_index=idx,
                member_name=member,
                volume=current_vol,
                chapter_number=current_ch,
                page_number=page_in_chapter,
                width=width,
                height=height,
            )
        )

    return CbzMetadata(slug_url=slug_url, series=series, direction=direction, pages=refs)
