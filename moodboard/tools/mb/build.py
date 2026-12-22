"""``build``: publish site/, the image manifest and the notebook into public/.

public/ is a read-only bind mount in the nginx container: it is never replaced, only its
contents change (per-file ``os.replace`` for site/; symlink swap for generated subtrees).
Notes are validated *before* anything is written: a broken published note blocks the build.
"""

from __future__ import annotations

import os
import shutil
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


def _mirror_images(src: Path, dst: Path) -> None:
    """preview/img mirrors public/img with hard links (same volume: no copies, no extra space)."""
    if not src.is_dir():
        return
    dst.mkdir(parents=True, exist_ok=True)
    wanted = {p.name for p in src.iterdir() if p.is_file()}
    for p in dst.iterdir():
        if p.name not in wanted:
            p.unlink()
    for name in sorted(wanted):
        target = dst / name
        if target.exists() and target.stat().st_ino == (src / name).stat().st_ino:
            continue
        target.unlink(missing_ok=True)
        try:
            os.link(src / name, target)
        except OSError:
            shutil.copy2(src / name, target)


def run(cfg: Config, out: Path | None = None, *, preview: bool = False) -> int:
    """public/ gets published notes; ``preview=True`` builds preview/ with ``ready`` ones too."""
    out = out or (cfg.preview if preview else cfg.public)
    statuses = {"published", "ready"} if preview else {"published"}
    items = load_items(cfg)
    image_ids = {it["id"] for it in items}
    all_notes, problems = notes.load_notes(cfg)
    problems += notes.duplicate_slugs(all_notes)
    shown = [n for n in all_notes if n.meta.status in statuses]
    for n in shown:
        problems += [f"{n.meta.id}: {p}" for p in notes.site_problems(n, image_ids)]
    if problems:
        raise BuildError("\n".join(problems))

    out.mkdir(parents=True, exist_ok=True)
    changed = _publish_site(cfg, out)
    if preview:
        _mirror_images(cfg.public / "img", out / "img")
    publish_tree(out, "notes", notes_site.render(cfg, shown, items))
    manifest.publish(cfg, out, items=items, published_notes=shown)
    return changed
