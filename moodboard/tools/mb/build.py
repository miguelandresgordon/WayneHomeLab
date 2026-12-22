"""``build``: publish site/, the image manifest and the notebook into public/.

public/ is a read-only bind mount in the nginx container: it is never replaced, only its
contents change (per-file ``os.replace`` for site/; symlink swap for generated subtrees).
Notes are validated *before* anything is written: a broken published note blocks the build.
"""

from __future__ import annotations

from pathlib import Path

from mb import manifest, notes, notes_site
from mb.config import Config
from mb.fsutil import atomic_write_bytes, publish_tree, tree_hash
from mb.store import load_items

__all__ = ["BuildError", "run", "tree_hash"]


class BuildError(Exception):
    """Validation failed; nothing was published."""


def _publish_site(cfg: Config, out: Path) -> int:
    changed = 0
    for src in sorted(p for p in cfg.site.rglob("*") if p.is_file()):
        changed += atomic_write_bytes(out / src.relative_to(cfg.site), src.read_bytes())
    return changed


def run(cfg: Config, out: Path | None = None) -> int:
    out = out or cfg.public
    items = load_items(cfg)
    image_ids = {it["id"] for it in items}
    all_notes, problems = notes.load_notes(cfg)
    problems += notes.duplicate_slugs(all_notes)
    published = [n for n in all_notes if n.meta.status == "published"]
    for n in published:
        problems += [f"{n.meta.id}: {p}" for p in notes.site_problems(n, image_ids)]
    if problems:
        raise BuildError("\n".join(problems))

    out.mkdir(parents=True, exist_ok=True)
    changed = _publish_site(cfg, out)
    publish_tree(out, "notes", notes_site.render(cfg, published, items))
    manifest.publish(cfg, out, items=items, published_notes=published)
    return changed
