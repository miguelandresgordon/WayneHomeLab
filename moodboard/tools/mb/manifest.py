"""Public manifest: manifest/index.json + page-NNNN.json, newest first (DDR-001)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mb.config import Config
from mb.fsutil import publish_tree
from mb.store import Item, load_items

SIZE_KEYS = ("sm", "md", "lg")


def public_entry(item: Item) -> dict[str, Any]:
    """Whitelist: nothing private (sha256, phash, original path) ever reaches public/."""
    return {
        "id": item["id"],
        "added": item["added"],
        "w": item["w"],
        "h": item["h"],
        "color": item["color"],
        "src": {k: f"img/{item['id']}-{w}.webp" for k, w in zip(SIZE_KEYS, item["src_widths"], strict=True)},
    }


def ordered(items: list[Item]) -> list[Item]:
    """Newest ``added`` first; within a day, last added first (insertion order is preserved in git)."""
    return [it for _, it in sorted(enumerate(items), key=lambda t: (t[1]["added"], t[0]), reverse=True)]


def _dump(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def render(items: list[Item], page_size: int) -> dict[str, bytes]:
    entries = [public_entry(it) for it in ordered(items)]
    pages = [entries[i : i + page_size] for i in range(0, len(entries), page_size)]
    names = [f"page-{n:04d}.json" for n in range(1, len(pages) + 1)]
    files = {name: _dump(page) for name, page in zip(names, pages, strict=True)}
    files["index.json"] = _dump({"version": 1, "count": len(entries), "page_size": page_size, "pages": names})
    return files


def publish(
    cfg: Config,
    out: Path | None = None,
    items: list[Item] | None = None,
    published_notes: list | None = None,
) -> Path:
    from mb import notes, notes_site

    items = load_items(cfg) if items is None else items
    if published_notes is None:  # image commands: reuse whatever notes are valid and published
        published_notes = [n for n in notes.load_notes(cfg)[0] if n.meta.status == "published"]
    files = render(items, int(cfg.images["page_size"])) | notes_site.manifest_files(published_notes)
    return publish_tree(out or cfg.public, "manifest", files)
