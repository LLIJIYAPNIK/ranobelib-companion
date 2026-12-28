"""Command-line interface for generating and previewing AI manga panel layouts."""

from __future__ import annotations

import argparse
import getpass
import gzip
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from tools.manga_panels.detectors import create_detector
from tools.manga_panels.pipeline import generate_cbz_layout
from tools.manga_panels.preview import build_interactive_preview


def _parse_chapters(raw: str | None) -> set[str] | None:
    if not raw:
        return None
    items = {part.strip() for part in raw.split(",") if part.strip()}
    return items or None


def _print_progress(done: int, total: int, elapsed: float) -> None:
    if total <= 0:
        return
    pct = (done / total) * 100.0
    rate = done / elapsed if elapsed > 0.1 and done > 0 else 0.0
    eta = (total - done) / rate if rate > 0 else 0.0
    eta_str = f"{eta:.0f}s" if eta < 60 else f"{eta / 60:.1f}m"
    sys.stdout.write(
        f"\r[{done}/{total}] {pct:5.1f}% | {rate:4.2f} pages/s | ETA: {eta_str}   "
    )
    sys.stdout.flush()
    if done >= total:
        sys.stdout.write("\n")
        sys.stdout.flush()


def _cmd_generate(args: argparse.Namespace) -> int:
    cbz_path = Path(args.cbz).expanduser().resolve()
    if not cbz_path.is_file():
        print(f"Error: CBZ file not found: {cbz_path}", file=sys.stderr)
        return 1

    output_path = (
        Path(args.output).expanduser().resolve()
        if args.output
        else Path("tools/manga_panels/output") / f"{cbz_path.stem}.panels.json"
    )

    print(f"Loading backend={args.backend!r} (device={args.device})...")
    detector = create_detector(
        args.backend,
        device=args.device,
        model_id=args.model_id,
        fp16=not args.no_fp16,
    )
    print(f"Model ready: {detector.model_name}")

    chapter_filter = _parse_chapters(args.chapters)
    payload = generate_cbz_layout(
        cbz_path,
        detector,
        output_path,
        slug_override=args.slug,
        direction_override=args.direction,
        batch_size=args.batch_size,
        limit=args.limit,
        chapter_filter=chapter_filter,
        sort_mode=args.sort_mode,
        resume=not args.no_resume,
        on_progress=_print_progress,
    )
    total_pages = sum(len(pages) for pages in payload["chapters"].values())
    size_kb = output_path.stat().st_size / 1024
    print(
        f"Saved {output_path} ({len(payload['chapters'])} chapters, "
        f"{total_pages} pages, {size_kb:.1f} KB)"
    )

    if args.preview_dir:
        preview_dir = Path(args.preview_dir).expanduser().resolve()
        index_path = build_interactive_preview(
            cbz_path,
            payload,
            preview_dir,
            max_pages=args.preview_pages,
            chapter_filter=chapter_filter,
        )
        print(f"Interactive Guided View preview: {index_path}")
    return 0


def _cmd_preview(args: argparse.Namespace) -> int:
    cbz_path = Path(args.cbz).expanduser().resolve()
    json_path = Path(args.layout).expanduser().resolve()
    output_dir = Path(args.output).expanduser().resolve()

    if not cbz_path.is_file():
        print(f"Error: CBZ file not found: {cbz_path}", file=sys.stderr)
        return 1
    if not json_path.is_file():
        print(f"Error: JSON layout not found: {json_path}", file=sys.stderr)
        return 1

    layout = json.loads(json_path.read_text(encoding="utf-8"))
    index_path = build_interactive_preview(
        cbz_path,
        layout,
        output_dir,
        max_pages=args.pages,
        chapter_filter=_parse_chapters(args.chapters),
    )
    print(f"Interactive Guided View preview ready: {index_path}")
    return 0


def upload_layout_json(
    json_path: Path,
    *,
    base_url: str,
    admin_password: str,
    slug_override: str | None = None,
    replace: bool = False,
) -> dict[str, object]:
    """Gzip-compress and upload a ``.panels.json`` file to the site's admin API."""
    raw_bytes = json_path.read_bytes()
    data = json.loads(raw_bytes.decode("utf-8"))
    slug_url = (slug_override or data.get("slug_url") or "").strip()
    if not slug_url:
        raise ValueError("slug_url missing from JSON; pass --slug explicitly")

    compressed = gzip.compress(raw_bytes, compresslevel=6)
    slug_q = urllib.parse.quote(slug_url, safe="")
    url = f"{base_url.rstrip('/')}/admin/api/manga/{slug_q}/panels"
    if replace:
        url += "?replace=true"

    req = urllib.request.Request(
        url,
        data=compressed,
        method="POST",
        headers={
            "Authorization": f"Bearer {admin_password}",
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _cmd_upload(args: argparse.Namespace) -> int:
    json_path = Path(args.layout).expanduser().resolve()
    if not json_path.is_file():
        print(f"Error: JSON layout not found: {json_path}", file=sys.stderr)
        return 1

    password = args.password or os.environ.get("ADMIN_PASSWORD", "").strip()
    if not password:
        password = getpass.getpass("ADMIN_PASSWORD: ").strip()
    if not password:
        print("Error: ADMIN_PASSWORD is required", file=sys.stderr)
        return 1

    raw_kb = json_path.stat().st_size / 1024
    print(f"Uploading {json_path.name} ({raw_kb:.1f} KB raw, gzipped) -> {args.url}...")
    try:
        res = upload_layout_json(
            json_path,
            base_url=args.url,
            admin_password=password,
            slug_override=args.slug,
            replace=args.replace,
        )
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"Upload failed: HTTP {exc.code}: {body}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Upload failed: {exc}", file=sys.stderr)
        return 1

    print(
        f"OK! {res.get('slug_url')}: {res.get('chapter_count')} chapters, "
        f"{res.get('page_count')} pages, {res.get('panel_count')} panels "
        f"(updated {res.get('updated_at')})"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.manga_panels",
        description="Local AI manga panel detector and Guided View HTML previewer.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="Detect panels in a CBZ archive and save JSON.")
    gen.add_argument("cbz", help="Path to the exported .cbz archive.")
    gen.add_argument("-o", "--output", help="Output .json path.")
    gen.add_argument(
        "--backend",
        choices=("magi", "yolo"),
        default="magi",
        help="Detector backend: 'magi' (best quality) or 'yolo' (fastest).",
    )
    gen.add_argument("--model-id", help="Override HuggingFace repo ID or local weights path.")
    gen.add_argument("--device", default="auto", help="cuda, cpu, or auto (default).")
    gen.add_argument("--batch-size", type=int, default=4, help="Pages per GPU batch (default: 4).")
    gen.add_argument("--no-fp16", action="store_true", help="Disable FP16 autocast on CUDA.")
    gen.add_argument("--slug", help="Override slug_url instead of reading ComicInfo.xml.")
    gen.add_argument("--direction", choices=("rtl", "ltr"), help="Override reading direction.")
    gen.add_argument(
        "--sort-mode",
        choices=("xycut", "model"),
        default="xycut",
        help="Reading order sorting: 'xycut' (recursive RTL/LTR) or 'model' (keep model order).",
    )
    gen.add_argument("--limit", type=int, help="Process only the first N pages (quick test).")
    gen.add_argument(
        "--chapters",
        help="Comma-separated volume:chapter keys to process, e.g. '1:1,1:2'.",
    )
    gen.add_argument(
        "--no-resume", action="store_true", help="Ignore existing partial checkpoints."
    )
    gen.add_argument("--preview-dir", help="Also generate an interactive HTML preview here.")
    gen.add_argument(
        "--preview-pages",
        type=int,
        default=24,
        help="Max pages to include in preview (default: 24).",
    )
    gen.set_defaults(func=_cmd_generate)

    prev = sub.add_parser("preview", help="Build interactive HTML preview from CBZ + JSON.")
    prev.add_argument("cbz", help="Path to the .cbz archive.")
    prev.add_argument("layout", help="Path to the generated .panels.json file.")
    prev.add_argument("-o", "--output", required=True, help="Output directory for preview HTML.")
    prev.add_argument("--pages", type=int, default=24, help="Max sample pages (default: 24).")
    prev.add_argument("--chapters", help="Comma-separated volume:chapter keys to preview.")
    prev.set_defaults(func=_cmd_preview)

    up = sub.add_parser("upload", help="Upload generated .panels.json to the web server.")
    up.add_argument("layout", help="Path to the .panels.json file.")
    up.add_argument(
        "--url",
        default="https://webnovells.ru",
        help="Site base URL (default: https://webnovells.ru).",
    )
    up.add_argument(
        "--password",
        help="ADMIN_PASSWORD (if omitted, reads $ADMIN_PASSWORD or prompts securely).",
    )
    up.add_argument("--slug", help="Override slug_url from the JSON file.")
    up.add_argument(
        "--replace",
        action="store_true",
        help="Replace all existing chapters for this title instead of incremental upsert.",
    )
    up.set_defaults(func=_cmd_upload)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
