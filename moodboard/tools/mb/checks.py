"""``check``: every invariant the published site must hold. Returns human-readable errors."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from PIL import Image

from mb import manifest, notes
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


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        for k, v in attrs:
            if k in {"href", "src"} and v:
                self.urls.append(v)
            if k == "srcset" and v:
                self.urls += [part.strip().split(" ")[0] for part in v.split(",")]


def _broken_links(public: Path) -> list[str]:
    root = public / "notes"
    errors = []
    for page in sorted(root.rglob("*.html")):
        parser = _Links()
        parser.feed(page.read_text(encoding="utf-8"))
        for url in parser.urls:
            if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:|^//|^#", url):
                continue
            path = url.split("#", 1)[0].split("?", 1)[0]
            base = str(public) if path.startswith("/") else os.path.dirname(page)
            target = Path(os.path.normpath(os.path.join(base, path.lstrip("/"))))
            if target.is_dir():
                target = target / "index.html"
            if not target.is_file():
                errors.append(f"broken link in {page.relative_to(public)}: {url}")
    return errors


def _git_head_note(path: Path) -> notes.NoteMeta | None:
    try:
        top = subprocess.run(
            ["git", "-C", str(path.parent), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        rel = path.resolve().relative_to(Path(top).resolve()).as_posix()
        text = subprocess.run(
            ["git", "-C", top, "show", f"HEAD:{rel}"], capture_output=True, text=True, check=True
        ).stdout
        meta, _ = notes.parse(text)
        return notes.NoteMeta.model_validate(meta)
    except (subprocess.CalledProcessError, OSError, ValueError, notes.NoteError):
        return None  # not in git, not committed yet, or unparsable in HEAD


def check_notes(cfg: Config) -> Report:
    rep = Report()
    all_notes, rep.errors = notes.load_notes(cfg)
    rep.errors += notes.duplicate_slugs(all_notes)
    image_ids = {it["id"] for it in load_items(cfg)}
    published = [n for n in all_notes if n.meta.status == "published"]
    for n in all_notes:
        problems = notes.site_problems(n, image_ids)
        if n.meta.status == "published":
            rep.errors += [f"{n.meta.id} (published): {p}" for p in problems]
            head = _git_head_note(n.path) if n.path else None
            if head and head.status == "published" and head.slug != n.meta.slug:
                rep.errors.append(
                    f"{n.meta.id}: slug of a published note changed {head.slug} → {n.meta.slug}"
                    " (published URLs must not break)"
                )
        else:
            rep.warnings += [f"{n.meta.id} ({n.meta.status}): {p}" for p in problems if "private" not in p]

    pub_slugs = {n.meta.slug for n in published}
    nroot = cfg.public / "notes"
    if nroot.is_dir():
        pages = {p.parent.name for p in nroot.glob("*/index.html") if p.parent.name != "tags"}
        rep.errors += [f"public/notes/{s}/ is not a published note" for s in sorted(pages - pub_slugs)]
        rep.errors += [f"published note not built: {s} (run make build)" for s in sorted(pub_slugs - pages)]
        rep.errors += _broken_links(cfg.public)
        html = "\n".join(p.read_text(encoding="utf-8") for p in nroot.rglob("*.html"))
        for n in all_notes:
            secrets_ = [n.meta.source] + ([n.meta.agent.model] if n.meta.agent else [])
            if any(s and s in html for s in secrets_):
                rep.errors.append(f"private field of {n.meta.id} (source/agent) leaked into public/notes")
        if re.search(r"\bsource:|\"agent\"|\bstatus:", html):
            rep.errors.append("front matter leaked into public/notes")
    elif pub_slugs:
        rep.errors.append("published notes not built (run make build)")

    mindex = cfg.public / "manifest" / "notes" / "index.json"
    if mindex.is_file():
        entries = json.loads(mindex.read_text(encoding="utf-8"))
        leaked = sorted({k for e in entries for k in e} - notes.PUBLIC_FIELDS)
        if leaked:
            rep.errors.append(f"private field leaked into manifest/notes/index.json: {', '.join(leaked)}")
        if {e.get("slug") for e in entries} != pub_slugs:
            rep.errors.append("manifest/notes/index.json out of sync with notes/ (run make build)")

    conflicts = (
        sorted((cfg.capture / "inbox").glob("*sync-conflict*")) if (cfg.capture / "inbox").is_dir() else []
    )
    rep.warnings += [f"Syncthing sync-conflict file in capture/inbox: {p.name}" for p in conflicts]

    stale = cfg.staging / "notes"
    if stale.is_dir():
        cutoff = time.time() - 14 * 86400
        rep.warnings += [
            f"staging proposal older than 14 days: {d.name}"
            for d in sorted(stale.iterdir())
            if d.stat().st_mtime < cutoff
        ]
    return rep


def report(cfg: Config) -> Report:
    rep = check_notes(cfg)
    return Report(check_images(cfg) + rep.errors, rep.warnings)


def run(cfg: Config) -> list[str]:
    return report(cfg).errors
