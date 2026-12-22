#!/usr/bin/env python3
"""Gate de la fase 1 (DDR-001): alta, check y rebuild reproducible sobre una raíz aislada.

    .venv/bin/python scripts/bench_pipeline.py --home /Volumes/EXTERNALSTG/Desarrollo/moodboard-bench/f1 -n 20

Genera fotos sintéticas tipo iPhone (12 MP, JPEG y HEIC, con GPS y XMP) en <home>/inbox, nunca
en moodboard/. Sale con 1 si se incumple algún umbral.
"""

from __future__ import annotations

import argparse
import random
import shutil
import sys
import time
from pathlib import Path

from PIL import ExifTags, Image, ImageDraw, ImageFilter
from pillow_heif import register_heif_opener

from mb import build, checks, images
from mb.config import PROJECT_ROOT, Config

register_heif_opener()

MAX_SECONDS_PER_IMAGE = 10.0  # una alta diaria (1 foto) debe caber de sobra en el minuto del DDR


def synth_photo(path: Path, seed: int, w: int, h: int) -> None:
    rnd = random.Random(seed)
    im = Image.linear_gradient("L").resize((w, h)).convert("RGB")
    draw = ImageDraw.Draw(im)
    for _ in range(40):
        x, y = rnd.randrange(w), rnd.randrange(h)
        r = rnd.randrange(w // 20, w // 4)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=tuple(rnd.randrange(256) for _ in range(3)))
    im = im.filter(ImageFilter.GaussianBlur(3))
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "Apple"
    exif[ExifTags.Base.Orientation] = rnd.choice([1, 1, 6])
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps[ExifTags.GPS.GPSLatitudeRef] = "N"
    gps[ExifTags.GPS.GPSLatitude] = (40.0, 25.0, float(seed % 60))
    fmt = "HEIF" if path.suffix.lower() == ".heic" else "JPEG"
    kwargs = {"exif": exif, "quality": 88}
    if fmt == "JPEG":
        kwargs["xmp"] = b'<x:xmpmeta xmlns:x="adobe:ns:meta/">private</x:xmpmeta>'
    im.save(path, fmt, **kwargs)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--home", type=Path, required=True)
    ap.add_argument("-n", type=int, default=20)
    ap.add_argument("--size", default="4032x3024")
    ap.add_argument("--no-rebuild", action="store_true", help="skip the rebuild check (large datasets)")
    args = ap.parse_args()
    home: Path = args.home.resolve()
    if PROJECT_ROOT in (home, *home.parents):
        sys.exit("refusing to benchmark inside moodboard/: use a home outside the repo")
    w, h = (int(v) for v in args.size.split("x"))
    if home.exists():
        shutil.rmtree(home)
    (home / "inbox").mkdir(parents=True)
    shutil.copytree(PROJECT_ROOT / "site", home / "site")
    shutil.copy(PROJECT_ROOT / "moodboard.toml", home / "moodboard.toml")
    cfg = Config.load(home=home)
    for i in range(args.n):
        synth_photo(cfg.inbox / f"IMG_{i:04d}.{'HEIC' if i % 4 == 0 else 'JPG'}", seed=i, w=w, h=h)

    fails: list[str] = []
    t0 = time.perf_counter()
    res = images.add(cfg)
    dt_add = time.perf_counter() - t0
    per = dt_add / max(1, args.n)
    print(f"add: {len(res.added)} added in {dt_add:.1f}s ({per:.2f}s/image), failed={res.failed}")
    if len(res.added) != args.n:
        fails.append(f"added {len(res.added)} of {args.n}")
    if per > MAX_SECONDS_PER_IMAGE:
        fails.append(f"{per:.2f}s/image > {MAX_SECONDS_PER_IMAGE}s")

    build.run(cfg)
    errors = checks.run(cfg)
    print(f"check: {len(errors)} error(s)")
    fails += errors
    if not args.no_rebuild:
        first = build.tree_hash(cfg.public)
        shutil.rmtree(cfg.public / "img")
        t0 = time.perf_counter()
        images.rebuild(cfg)
        print(f"rebuild: {time.perf_counter() - t0:.1f}s; tree {first[:12]} → {build.tree_hash(cfg.public)[:12]}")
        if build.tree_hash(cfg.public) != first:
            fails.append("rebuild is not byte-for-byte reproducible")
    leftovers = [p.name for p in cfg.inbox.iterdir()]
    if leftovers:
        fails.append(f"inbox not empty: {leftovers}")
    size = sum(p.stat().st_size for p in (cfg.public / "img").glob("*.webp"))
    print(f"derivatives: {size / 1e6:.1f} MB for {args.n} images")
    for f in fails:
        print(f"FAIL {f}")
    print("GATE F1:", "PASS" if not fails else "FAIL")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
