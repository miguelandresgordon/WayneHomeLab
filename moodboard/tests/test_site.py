"""DDR-001 F2 — frontend contract (static). Behaviour and performance: scripts/perf_gate.sh."""

from __future__ import annotations

import re
from html.parser import HTMLParser

from mb.config import PROJECT_ROOT

SITE = PROJECT_ROOT / "site"


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.skip = 0
        self.text: list[str] = []
        self.tags: list[tuple[str, dict]] = []

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        self.tags.append((tag, dict(attrs)))
        if tag in {"head", "script", "style", "noscript", "title"}:
            self.skip += 1

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag in {"head", "script", "style", "noscript", "title"}:
            self.skip -= 1

    def handle_data(self, data):  # noqa: ANN001
        if not self.skip and data.strip():
            self.text.append(data.strip())


def _html() -> _Text:
    p = _Text()
    p.feed((SITE / "index.html").read_text(encoding="utf-8"))
    return p


def _js() -> str:
    return (SITE / "app.js").read_text(encoding="utf-8")


def _css() -> str:
    return (SITE / "styles.css").read_text(encoding="utf-8")


def test_page_has_no_visible_text_nor_chrome() -> None:
    p = _html()
    assert p.text == [], f"visible text in index.html: {p.text}"
    assert not {t for t, _ in p.tags} & {"header", "footer", "nav", "h1", "button", "form"}


def test_page_loads_app_as_es_module_and_nothing_external() -> None:
    p = _html()
    scripts = [a for t, a in p.tags if t == "script"]
    assert scripts == [{"type": "module", "src": "app.js"}]
    urls = [a.get("src") or a.get("href") or "" for _, a in p.tags]
    assert not [u for u in urls if re.match(r"(https?:)?//", u)], "no CDN / external fonts"


def test_app_is_small_framework_free_and_uses_intersection_observer() -> None:
    js = _js()
    assert len(js.splitlines()) <= 200, "DDR-001: ~150 lines, no framework or bundler"
    assert "IntersectionObserver" in js
    assert not re.search(r"addEventListener\(\s*['\"]scroll", js), "no scroll listeners"
    assert "manifest/index.json" in js
    assert not re.search(r"^\s*import\s", js, re.M), "single module, no imports"


def test_images_reserve_space_and_load_lazily() -> None:
    js = _js()
    for attr in ("srcset", "sizes", "width", "height", "decoding", "loading"):
        assert re.search(rf"\b{attr}\b", js), attr
    assert re.search(r"loading\s*=\s*['\"]lazy|['\"]lazy['\"]", js)
    assert re.search(r"alt\s*=\s*['\"]['\"]", js), "decorative images: empty alt"
    assert re.search(r"background(Color)?", js), "dominant colour placeholder"


def test_lightbox_keyboard_navigation() -> None:
    js = _js()
    for key in ("Escape", "ArrowRight", "ArrowLeft"):
        assert key in js, key
    assert "src.lg" in js or ".lg" in js


def test_grid_columns_and_render_cost() -> None:
    css = _css()
    assert "display: grid" in css or "display:grid" in css
    cols = re.findall(r"grid-template-columns:\s*repeat\((\d)", css)
    assert {"2", "3", "4", "5"} <= set(cols), cols
    assert "object-fit: contain" in css
    assert "content-visibility: auto" in css and "contain-intrinsic-size" in css


def test_accessibility_basics() -> None:
    css = _css()
    assert "prefers-reduced-motion" in css
    assert ":focus-visible" in css
    js = _js()
    assert "tabIndex" in js or "tabindex" in js or "<a" in js or "createElement(\"a\")" in js
