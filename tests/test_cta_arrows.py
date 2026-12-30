import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
TEMPLATES = ROOT / "app/templates"
CSS = (ROOT / "app/static/css/app.css").read_text(encoding="utf-8")


def test_jinja_has_no_rendered_text_arrows_or_ui_emojis() -> None:
    arrow_re = re.compile(r"[←→↗↘↖↙↑↓]")
    emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
    arrow_offenders: list[str] = []
    emoji_offenders: list[str] = []
    for path in sorted(TEMPLATES.rglob("*.html")):
        source = path.read_text(encoding="utf-8")
        rendered_source = re.sub(r"\{#.*?#\}", "", source, flags=re.S)
        rel = path.relative_to(TEMPLATES).as_posix()
        if arrow_re.search(rendered_source):
            arrow_offenders.append(rel)
        if emoji_re.search(rendered_source):
            emoji_offenders.append(rel)

    assert arrow_offenders == []
    assert emoji_offenders == []


def test_css_does_not_generate_a_textual_right_arrow() -> None:
    assert not re.search(r"content\s*:\s*[^;]*→", CSS)


def test_arrowless_links_keep_hover_and_focus_feedback() -> None:
    assert ".wn-home-section-head a:hover" in CSS
    assert ".wn-home-section-head a:focus-visible" in CSS
    assert ".wn-library-end__link:hover" in CSS
    assert ".wn-library-end__link:focus-visible" in CSS


def test_real_navigation_controls_remain_intact() -> None:
    base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    settings = (TEMPLATES / "settings_layout.html").read_text(encoding="utf-8")
    profile_friends = (TEMPLATES / "profile_friends.html").read_text(encoding="utf-8")
    library_switch = (ROOT / "app/static/js/library-switch.js").read_text(encoding="utf-8")

    assert 'class="sidebar__strip-back"' in base
    assert '<path d="M15 5l-7 7 7 7"/>' in base
    assert 'class="settings-back"' in settings
    assert "Назад к профилю" in profile_friends
    assert 'event.key === "ArrowRight"' in library_switch
    assert 'event.key === "ArrowLeft"' in library_switch
