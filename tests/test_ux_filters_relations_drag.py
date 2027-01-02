"""Tests for:
1. Manga and anime catalog desktop filter popover positioning (matching ranobe catalog).
2. Related titles hover Lamp popover on manga and ranobe title pages.
3. Global horizontal mouse drag-to-scroll with gentle inertia.
"""

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from tests.test_title_relations_route import SEQUEL, TV, _relation, _RelationsClient

ROOT = Path(__file__).parents[1]
JS_DIR = ROOT / "app/static/js"
TEMPLATES_DIR = ROOT / "app/templates"
CSS = (ROOT / "app/static/css/app.css").read_text(encoding="utf-8")

client = TestClient(app, follow_redirects=False)


# ---------------------------------------------------------------------------
# 1. Manga and anime catalog desktop filter popover
# ---------------------------------------------------------------------------


def test_manga_catalog_filters_use_enhanced_desktop_popover() -> None:
    js = (JS_DIR / "manga-catalog.js").read_text(encoding="utf-8")

    assert 'drawer.classList.add("catalog-filters--enhanced")' in js
    assert "drawer.hidden = true" in js
    assert "function placeDrawer()" in js
    assert "toggleBtn.getBoundingClientRect()" in js
    assert 'drawer.classList.add("catalog-filters--closing")' in js
    assert "catalog-filters--open" not in js
    assert "drawer.contains(event.target)" in js
    assert "toggleBtn.contains(event.target)" in js
    assert "closeDrawer()" in js


def test_anime_catalog_filters_use_enhanced_desktop_popover() -> None:
    js = (JS_DIR / "anime-catalog.js").read_text(encoding="utf-8")

    assert 'drawer.classList.add("catalog-filters--enhanced")' in js
    assert "drawer.hidden = true" in js
    assert "function placeDrawer()" in js
    assert "toggleBtn.getBoundingClientRect()" in js
    assert 'drawer.classList.add("catalog-filters--closing")' in js
    assert "catalog-filters--open" not in js
    assert "drawer.contains(event.target)" in js
    assert "toggleBtn.contains(event.target)" in js
    assert "closeDrawer()" in js


def test_ranobe_catalog_filters_close_on_desktop_outside_click() -> None:
    js = (JS_DIR / "catalog-filters-toggle.js").read_text(encoding="utf-8")

    assert "panel.contains(event.target)" in js
    assert "toggle.contains(event.target)" in js
    assert "close();" in js


def test_manga_and_anime_catalog_templates_have_wn_catalog_class() -> None:
    for rel_path in ("manga/catalog.html", "anime/catalog.html"):
        html = (TEMPLATES_DIR / rel_path).read_text(encoding="utf-8")
        assert "wn-catalog" in html
        assert 'class="catalog-filters"' in html


# ---------------------------------------------------------------------------
# 2. Related titles hover Lamp preview
# ---------------------------------------------------------------------------


def test_relations_fragment_exposes_lamp_urls_and_metadata() -> None:
    internal_manga = _relation(
        "Адаптация",
        site=1,
        slug_url="620--dxd",
        name="DxD манга",
        type_label="Манга",
    )
    with patch(
        "app.services.client.RanobeLib",
        return_value=_RelationsClient([SEQUEL, internal_manga, TV]),
    ):
        response = client.get("/titles/6712--test-novel/relations")

    assert response.status_code == 200
    html = response.text
    assert 'data-role="relation-card"' in html
    assert 'data-lamp-url="/titles/22513--shin/lamp"' in html
    assert 'data-lamp-url="/manga/620--dxd/lamp"' in html
    assert 'data-lamp-url=""' in html
    assert 'data-rel-external="1"' in html
    assert 'data-rel-name="Истинная D×D"' in html
    assert 'data-rel-name="DxD манга"' in html


def test_title_pages_include_relations_lamp_script() -> None:
    for rel_path in ("title.html", "manga/title.html"):
        html = (TEMPLATES_DIR / rel_path).read_text(encoding="utf-8")
        assert "js/relations-lamp.js" in html


def test_relations_lamp_script_supports_popover_and_library_toggle() -> None:
    js = (JS_DIR / "relations-lamp.js").read_text(encoding="utf-8")

    assert 'pop.className = "cg-lamp rel-lamp-pop"' in js
    assert 'pop.dataset.role = "relations-lamp"' in js
    assert "fetchLamp(lampUrl)" in js
    assert "/manga/${encodeURIComponent(slug)}/library" in js
    assert "/library/${encodeURIComponent(slug)}/${wasOn ? \"remove\" : \"add\"}" in js
    assert 'wasOn ? "DELETE" : "POST"' in js
    assert "is-dragging" in js


def test_relations_lamp_css_defines_popover_and_glass_tokens() -> None:
    assert ".rel-lamp-pop {" in CSS
    assert "position: fixed;" in CSS
    assert ".rel-lamp-pop[hidden]" in CSS
    assert ".tp-rel__item.is-lamp-active" in CSS


def test_manga_title_js_wires_relations_overflow_arrows() -> None:
    js = (JS_DIR / "manga-title.js").read_text(encoding="utf-8")

    assert 'data-role="relations-prev"' in js
    assert 'data-role="relations-next"' in js
    assert "tp-rel--overflow" in js


# ---------------------------------------------------------------------------
# 3. Global horizontal mouse drag-to-scroll with inertia
# ---------------------------------------------------------------------------


def test_base_template_includes_global_drag_scroll_script() -> None:
    html = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")
    assert "js/drag-scroll.js" in html


def test_drag_scroll_script_contract_and_inertia() -> None:
    js = (JS_DIR / "drag-scroll.js").read_text(encoding="utf-8")

    assert "window.__wnDragScrollActive = true" in js
    assert "DRAG_THRESHOLD_PX = 5" in js
    assert "FRICTION_PER_16MS" in js
    assert "requestAnimationFrame" in js
    assert "prefers-reduced-motion: reduce" in js
    assert 'scrollSnapType = "none"' in js
    assert "wn-drag-scrolling" in js
    assert "wn-drag-scroll" in js
    assert "dragstart" in js


def test_local_drag_handlers_defer_to_global_drag_scroll() -> None:
    for filename in (
        "catalog-spotlight.js",
        "manga-catalog.js",
        "anime-catalog.js",
        "title-relations.js",
        "activity-calendar.js",
        "library-shelves.js",
    ):
        js = (JS_DIR / filename).read_text(encoding="utf-8")
        assert "window.__wnDragScrollActive" in js, filename


def test_drag_scroll_css_cursor_rules() -> None:
    assert ".wn-drag-scroll {" in CSS
    assert "html.wn-drag-scrolling," in CSS
    assert "cursor: grabbing !important;" in CSS
