"""Render the published notebook: /notes/ HTML (Jinja2) and manifest/notes/*.json.

Pure function of (published notes, data/items.json, templates): no timestamps, stable order,
so the same ``notes/`` always yields the same bytes.
"""

from __future__ import annotations

import json
import re
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markdown_it import MarkdownIt
from markupsafe import Markup

from mb.config import Config
from mb.notes import MARKER, Note
from mb.store import Item

MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_TOKEN = "MBREFTOKEN{}X"


def ordered(notes: list[Note]) -> list[Note]:
    """Reverse chronological (a diary is read backwards); slug breaks ties."""
    return sorted(sorted(notes, key=lambda n: n.meta.slug), key=lambda n: n.meta.date, reverse=True)


def _dump(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def manifest_files(published: list[Note]) -> dict[str, bytes]:
    notes = ordered(published)
    by_image: dict[str, list[str]] = {}
    for n in notes:
        for ref in n.meta.refs:
            by_image.setdefault(ref, []).append(n.meta.slug)
    return {
        "notes/index.json": _dump([n.public() for n in notes]),
        "notes/by-image.json": _dump(dict(sorted(by_image.items()))),
    }


# --- markdown ----------------------------------------------------------------------------


def _safe_link(url: str) -> bool:
    """Only http(s) and internal links (relative, root-relative or #fragment)."""
    url = url.strip()
    if url.startswith("//"):
        return False
    return bool(re.match(r"^https?://", url, re.I)) or not _SCHEME.match(url)


def _link_open(self, tokens, idx, options, env):  # noqa: ANN001 - markdown-it renderer API
    if re.match(r"^https?://", tokens[idx].attrGet("href") or "", re.I):
        tokens[idx].attrSet("rel", "noopener noreferrer nofollow")
    return self.renderToken(tokens, idx, options, env)


def markdown() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False})
    md.disable("image")  # no third-party images inside a note: only linked moodboard images
    md.validateLink = _safe_link
    md.add_render_rule("link_open", _link_open)
    return md


def render_body(md: MarkdownIt, note: Note) -> Markup:
    text = MARKER.sub(lambda m: _TOKEN.format(m.group(1)), note.body)
    html = md.render(text)
    for i, ref in enumerate(note.meta.refs, start=1):
        link = f'<sup class="ref"><a href="#img-{ref}" aria-label="imagen {i}">{i}</a></sup>'
        html = html.replace(_TOKEN.format(i), link)
    return Markup(html)  # noqa: S704 - markdown-it with html disabled escapes the source


# --- pages -------------------------------------------------------------------------------


def human_date(d) -> str:  # noqa: ANN001
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def _figures(note: Note, items: dict[str, Item], root: str) -> list[dict[str, Any]]:
    figs = []
    for i, ref in enumerate(note.meta.refs, start=1):
        it = items[ref]
        widths = sorted(set(it["src_widths"]))
        figs.append(
            {
                "id": ref,
                "n": i,
                "w": it["w"],
                "h": it["h"],
                "color": it["color"],
                "src": f"{root}img/{ref}-{it['src_widths'][1]}.webp",
                "lg": f"{root}img/{ref}-{it['src_widths'][2]}.webp",
                "srcset": ", ".join(f"{root}img/{ref}-{w}.webp {w}w" for w in widths),
            }
        )
    return figs


def render(cfg: Config, published: list[Note], items: list[Item]) -> dict[str, bytes]:
    env = Environment(
        loader=FileSystemLoader(cfg.templates / "notes"),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters["human_date"] = human_date
    md = markdown()
    by_id = {it["id"]: it for it in items}
    notes = ordered(published)
    files: dict[str, bytes] = {"notes.css": (cfg.templates / "notes" / "notes.css").read_bytes()}

    def page(template: str, path: str, notes_root: str, **ctx: Any) -> None:
        html = env.get_template(template).render(notes_root=notes_root, **ctx)
        files[path] = html.encode("utf-8")

    page("index.html", "index.html", "", notes=notes)
    for n in notes:
        page(
            "note.html",
            f"{n.meta.slug}/index.html",
            "../",
            note=n,
            body=render_body(md, n),
            figures=_figures(n, by_id, "../../"),
        )
    tags = sorted({t for n in notes for t in n.meta.tags})
    for tag in tags:
        tagged = [n for n in notes if tag in n.meta.tags]
        page("tag.html", f"tags/{tag}/index.html", "../../", tag=tag, notes=tagged)
    return files
