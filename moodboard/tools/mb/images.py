"""DDR-001 image pipeline: add, rebuild, remove (+ the readiness rule used by ``watch``).

Every derivative is rebuilt from pixels only: orientation applied, converted to sRGB, and
saved as WebP with no EXIF, XMP or ICC. Originals keep their metadata but never leave
``originals/`` (outside git).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import hashlib
import io
import shutil
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import imagehash
from PIL import Image, ImageCms, ImageOps
from pillow_heif import register_heif_opener

from mb import manifest
from mb.config import Config
from mb.fsutil import atomic_write_bytes
from mb.store import Item, load_items, save_items

register_heif_opener()

SUPPORTED = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
EXT_CANONICAL = {".jpeg": ".jpg", ".heif": ".heic"}
_SRGB = ImageCms.createProfile("sRGB")


class ReferencedError(Exception):
    """The image is linked from one or more notes."""


@dataclass
class AddResult:
    added: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    near_duplicates: list[tuple[str, str, int]] = field(default_factory=list)  # (new, existing, distance)
    skipped: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class Processed:
    w: int
    h: int
    color: str
    phash: str
    widths: list[int]  # unique derivative widths actually written
    src_widths: list[int]  # width used for sm/md/lg (capped: never upscale)


# --- helpers ----------------------------------------------------------------------------


@contextlib.contextmanager
def locked(cfg: Config) -> Iterator[None]:
    """Serialise add/rebuild/remove (``make watch`` and a manual ``make add`` may overlap)."""
    cfg.cache.mkdir(parents=True, exist_ok=True)
    with open(cfg.cache / "moodboard.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def assign_id(sha: str, existing: dict[str, str]) -> str:
    """8 hex of the SHA-256; widened by 2 hex while a *different* image owns the prefix."""
    for n in range(8, 65, 2):
        cand = sha[:n]
        if existing.get(cand, sha) == sha:
            return cand
    raise ValueError(f"cannot assign an id to {sha}")


def candidates(inbox: Path) -> list[Path]:
    return sorted(p for p in inbox.iterdir() if p.is_file() and not p.name.startswith("."))


def ready_files(inbox: Path, settle: float, now: float | None = None) -> list[Path]:
    """Files untouched for ``settle`` seconds (a copy or a sync may still be writing the rest)."""
    now = time.time() if now is None else now
    return [p for p in candidates(inbox) if now - p.stat().st_mtime >= settle]


def _clean_pixels(path: Path) -> Image.Image:
    with Image.open(path) as src:
        src.load()
        im = ImageOps.exif_transpose(src)
        icc = src.info.get("icc_profile")
    has_alpha = im.mode in {"RGBA", "LA", "PA"} or (im.mode == "P" and "transparency" in im.info)
    im = im.convert("RGBA" if has_alpha else "RGB")
    if icc:
        with contextlib.suppress(ImageCms.PyCMSError, OSError):
            im = ImageCms.profileToProfile(
                im, ImageCms.ImageCmsProfile(io.BytesIO(icc)), _SRGB, outputMode=im.mode
            )
    return Image.frombytes(im.mode, im.size, im.tobytes())  # no info dict: nothing private survives


def _dominant_color(im: Image.Image) -> str:
    small = im.convert("RGB").resize((64, 64), Image.Resampling.BOX)
    q = small.quantize(colors=5, method=Image.Quantize.MEDIANCUT)
    _, neg_index = max((count, -i) for count, i in q.getcolors())  # most frequent; ties → lowest index
    i = -neg_index
    r, g, b = q.getpalette()[i * 3 : i * 3 + 3]
    return f"#{r:02x}{g:02x}{b:02x}"


def _webp(im: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "WEBP", quality=quality, method=6, exif=b"", xmp=b"", icc_profile=None)
    return buf.getvalue()


def process(cfg: Config, original: Path, image_id: str) -> Processed:
    opts = cfg.images
    im = _clean_pixels(original)
    widths = sorted(int(w) for w in opts["widths"])
    src_widths = [min(w, im.width) for w in widths]
    out = cfg.public / "img"
    largest = None
    for w in sorted(set(src_widths)):
        h = max(1, round(im.height * w / im.width))
        d = im if w == im.width else im.resize((w, h), Image.Resampling.LANCZOS)
        atomic_write_bytes(out / f"{image_id}-{w}.webp", _webp(d, int(opts["webp_quality"])))
        largest = d
    assert largest is not None
    return Processed(
        w=largest.width,
        h=largest.height,
        color=_dominant_color(im),
        phash=str(imagehash.phash(im.convert("RGB"))),
        widths=sorted(set(src_widths)),
        src_widths=src_widths,
    )


def _record(item: Item, p: Processed) -> Item:
    item.update(w=p.w, h=p.h, color=p.color, phash=p.phash, widths=p.widths, src_widths=p.src_widths)
    return item


def _unique_dest(directory: Path, name: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    dest, n = directory / name, 1
    while dest.exists():
        dest = directory / f"{Path(name).stem}-{n}{Path(name).suffix}"
        n += 1
    return dest


# --- commands ---------------------------------------------------------------------------


def add(cfg: Config, today: dt.date | None = None, files: list[Path] | None = None) -> AddResult:
    today = today or dt.date.today()
    res = AddResult()
    with locked(cfg):
        items = load_items(cfg)
        by_sha = {it["sha256"]: it for it in items}
        id_owner = {it["id"]: it["sha256"] for it in items}
        threshold = int(cfg.images["near_duplicate_distance"])
        for src in files if files is not None else candidates(cfg.inbox):
            ext = src.suffix.lower()
            if ext not in SUPPORTED:
                res.skipped.append(src.name)
                continue
            sha = sha256_file(src)
            if sha in by_sha:
                shutil.move(src, _unique_dest(cfg.trash / "duplicates", src.name))
                res.duplicates.append(src.name)
                continue
            image_id = assign_id(sha, id_owner)
            try:
                p = process(cfg, src, image_id)
            except (OSError, ValueError, SyntaxError) as exc:  # corrupt or truncated file: leave it
                res.failed.append((src.name, str(exc)))
                continue
            new_hash = imagehash.hex_to_hash(p.phash)
            for it in items:
                dist = new_hash - imagehash.hex_to_hash(it["phash"])
                if dist <= threshold:
                    res.near_duplicates.append((image_id, it["id"], int(dist)))
                    break
            rel = (
                Path("originals") / f"{today:%Y}" / f"{today:%m}" / f"{image_id}{EXT_CANONICAL.get(ext, ext)}"
            )
            (cfg.home / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(src, cfg.home / rel)
            item = _record(
                {"id": image_id, "sha256": sha, "added": today.isoformat(), "original": rel.as_posix()}, p
            )
            items.append(item)
            by_sha[sha], id_owner[image_id] = item, sha
            res.added.append(image_id)
        if res.added:
            save_items(cfg, items)
        manifest.publish(cfg, items=items)
    return res


def rebuild(cfg: Config) -> int:
    """Regenerate every derivative and the manifest from ``originals/`` + ``items.json``."""
    with locked(cfg):
        items = load_items(cfg)
        expected: set[str] = set()
        for it in items:
            _record(it, process(cfg, cfg.home / it["original"], it["id"]))
            expected |= {f"{it['id']}-{w}.webp" for w in it["widths"]}
        save_items(cfg, items)
        img = cfg.public / "img"
        for orphan in (p for p in img.glob("*.webp") if p.name not in expected) if img.is_dir() else ():
            orphan.unlink()
        manifest.publish(cfg, items=items)
    return len(items)


def remove(cfg: Config, image_id: str, force: bool = False) -> Item:
    """Retire an image: original to ``trash/`` (never deleted), derivatives unpublished.

    Refused while a note references it (``force=True`` overrides; ``check`` will then flag the
    broken ref, which blocks the build if the note is published).
    """
    from mb import notes

    referencing = [n.meta.id for n in notes.load_notes(cfg)[0] if image_id in n.meta.refs]
    if referencing and not force:
        raise ReferencedError(f"{image_id} is referenced by {', '.join(referencing)} (use --force)")
    with locked(cfg):
        items = load_items(cfg)
        try:
            victim = next(it for it in items if it["id"] == image_id)
        except StopIteration:
            raise KeyError(image_id) from None
        original = cfg.home / victim["original"]
        if original.exists():
            shutil.move(original, _unique_dest(cfg.trash, original.name))
        for w in victim["widths"]:
            (cfg.public / "img" / f"{image_id}-{w}.webp").unlink(missing_ok=True)
        items = [it for it in items if it["id"] != image_id]
        save_items(cfg, items)
        manifest.publish(cfg, items=items)
    return victim
