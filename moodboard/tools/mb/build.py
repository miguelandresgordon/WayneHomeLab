"""``build``: publish site/ (and, in later phases, notes) into public/.

public/ is a read-only bind mount in the nginx container: it is never replaced, only its
contents change (per-file ``os.replace`` here; symlink swap for generated subtrees later).
"""

from __future__ import annotations

from pathlib import Path

from mb import manifest
from mb.config import Config
from mb.fsutil import atomic_write_bytes, tree_hash

__all__ = ["run", "tree_hash"]


def _publish_site(cfg: Config, out: Path) -> int:
    changed = 0
    for src in sorted(p for p in cfg.site.rglob("*") if p.is_file()):
        changed += atomic_write_bytes(out / src.relative_to(cfg.site), src.read_bytes())
    return changed


def run(cfg: Config, out: Path | None = None) -> int:
    out = out or cfg.public
    out.mkdir(parents=True, exist_ok=True)
    changed = _publish_site(cfg, out)
    manifest.publish(cfg, out)  # content-addressed: a no-op when nothing changed
    return changed
