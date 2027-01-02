"""Regression tests for SVG icon geometry, consistency, and button alignment."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "app/templates"
CSS = (ROOT / "app/static/css/app.css").read_text(encoding="utf-8")


def _all_templates() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(TEMPLATES.rglob("*.html")))


def test_sidebar_settings_icon_is_centered_lucide_gear() -> None:
    base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    assert '<circle cx="12" cy="12" r="3"/><path d="M19.4 15' in base
    assert "M10.3 2.5" not in _all_templates()


def test_guest_login_icon_is_horizontally_centered() -> None:
    for rel in ("base.html", "anime/release.html"):
        html = (TEMPLATES / rel).read_text(encoding="utf-8")
        assert '<circle cx="12" cy="8" r="4"/><path d="M5 20a7 7 0 0 1 14 0"/>' in html
    assert "M9 11a3 3 0 1 0 0-6" not in _all_templates()


def test_defective_icons_replaced_with_centered_geometry() -> None:
    all_html = _all_templates()
    # Old home with roof/wall gap
    assert "M3 11.5 12 4l9 7.5M5.5 10v9" not in all_html
    # Old off-center flag
    assert "M5 21V4M5 4h11l-2 4 2 4H5" not in all_html
    # Old asymmetric offline cloud
    assert "M7 18a4.5 4.5 0 0 1-.6-8.96" not in all_html
    # Old mismatched bell-off
    assert "M8.5 5.5A6 6 0 0 1 18 11v4" not in all_html
    # Old off-center anime player fast-forward and PiP
    assert "M4 5.5v13L13 12" not in all_html
    assert 'x="3" y="4" width="18" height="14"' not in all_html


def test_unified_search_download_filter_and_trash_icons() -> None:
    all_html = _all_templates()
    # Old duplicate download variants removed
    assert "M12 4v11m0 0-4.5-4.5" not in all_html
    assert "M12 4v11M7 10l5 5 5-5M5 20h14" not in all_html
    # Old duplicate search variants removed
    assert '<circle cx="11" cy="11" r="7"/><path d="m16 16 4 4"/>' not in all_html
    assert "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4" not in all_html
    # Old duplicate filter variants removed
    assert "M4 6h16M7 12h10M10 18h4" not in all_html
    assert "M3 6h18M6 12h12M10 18h4" not in all_html
    # Unified filter funnel present in all 3 catalogs
    for rel in ("catalog.html", "manga/catalog.html", "anime/catalog.html"):
        assert "M3 6h18M7 12h10M10 18h4" in (TEMPLATES / rel).read_text(encoding="utf-8")


def test_hero_play_icon_has_explicit_fill_current_color() -> None:
    hero = (TEMPLATES / "_continue_reading_hero.html").read_text(encoding="utf-8")
    assert '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">' in hero


def test_top_nav_settings_button_is_square_centered() -> None:
    assert 'html[data-nav="top"] .sidebar__me .sidebar__link {' in CSS
    block_start = CSS.index('html[data-nav="top"] .sidebar__me .sidebar__link {')
    block = CSS[block_start : CSS.index("}", block_start)]
    assert "display: grid;" in block
    assert "place-items: center;" in block
    assert "width: 44px;" in block
    assert "height: 44px;" in block
    assert "padding: 0;" in block
