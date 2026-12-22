"""``check``: every invariant the published site must hold. Returns human-readable errors."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

from mb import manifest
from mb.config import Config
from mb.store import load_items

IMAGE_SUFFIXES = {".webp", ".jpg", ".jpeg", ".png", ".gif", ".avif", ".heic"}


def _metadata_leaks(public: Path) -> list[str]:
    errors = []
    for p in sorted(public.rglob("*")):
        if p.suffix.lower() not in IMAGE_SUFFIXES or not p.is_file():
            continue
        try:
            with Image.open(p) as im:
                leaked = sorted({"exif", "xmp", "icc_profile"} & set(im.info)) or (
                    ["exif"] if im.getexif() else []
                )
        except OSError as exc:
            errors.append(f"unreadable image in public: {p.relative_to(public)} ({exc})")
            continue
        if leaked:
            errors.append(f"metadata in public: {p.relative_to(public)} ({', '.join(leaked)})")
    return errors


def check_images(cfg: Config) -> list[str]:
    errors: list[str] = []
    try:
        items = load_items(cfg)
    except json.JSONDecodeError as exc:
        return [f"data/items.json is not valid JSON: {exc}"]
    ids = [it["id"] for it in items]
    if len(ids) != len(set(ids)):
        errors.append("duplicate ids in data/items.json")
    expected: set[str] = set()
    for it in items:
        if not (cfg.home / it["original"]).is_file():
            errors.append(f"missing original for {it['id']}: {it['original']}")
        expected |= {f"{it['id']}-{w}.webp" for w in it["widths"]}
    img = cfg.public / "img"
    present = {p.name for p in img.glob("*.webp")} if img.is_dir() else set()
    errors += [f"missing derivative: img/{n}" for n in sorted(expected - present)]
    errors += [f"orphan derivative: img/{n}" for n in sorted(present - expected)]
    errors += _metadata_leaks(cfg.public)

    index = cfg.public / "manifest" / "index.json"
    if items or index.exists():
        try:
            idx = json.loads(index.read_text(encoding="utf-8"))
            published = [
                e["id"]
                for page in idx["pages"]
                for e in json.loads((index.parent / page).read_text(encoding="utf-8"))
            ]
        except (OSError, json.JSONDecodeError, KeyError) as exc:
            return [*errors, f"manifest unreadable: {exc}"]
        if published != [it["id"] for it in manifest.ordered(items)]:
            errors.append("manifest out of sync with data/items.json (run make rebuild)")
    return errors


def run(cfg: Config) -> list[str]:
    return check_images(cfg)
