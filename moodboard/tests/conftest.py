"""Shared fixtures: an isolated MOODBOARD_HOME and synthetic photos with private metadata."""

from __future__ import annotations

import random
import shutil
from pathlib import Path

import pytest
from PIL import ExifTags, Image, ImageDraw

from mb.config import PROJECT_ROOT, Config

TOML = """
[images]
widths = [480, 960, 1600]
webp_quality = 82
page_size = 48
near_duplicate_distance = 6
"""


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / "inbox").mkdir()
    shutil.copytree(PROJECT_ROOT / "site", tmp_path / "site")
    (tmp_path / "moodboard.toml").write_text(TOML, encoding="utf-8")
    return tmp_path


@pytest.fixture
def cfg(home: Path) -> Config:
    return Config.load(home=home)


def make_photo(
    path: Path,
    w: int = 2000,
    h: int = 1500,
    seed: int = 1,
    *,
    gps: bool = True,
    orientation: int | None = None,
    fmt: str | None = None,
    quality: int = 90,
) -> Path:
    """Structured random image (so perceptual hashes differ by seed) with EXIF GPS + XMP."""
    rnd = random.Random(seed)
    im = Image.new("RGB", (w, h), tuple(rnd.randrange(256) for _ in range(3)))
    draw = ImageDraw.Draw(im)
    for _ in range(12):
        x0, y0 = rnd.randrange(w), rnd.randrange(h)
        x1, y1 = min(w, x0 + rnd.randrange(w // 2 + 1)), min(h, y0 + rnd.randrange(h // 2 + 1))
        draw.rectangle((x0, y0, x1, y1), fill=tuple(rnd.randrange(256) for _ in range(3)))
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "Apple"
    if orientation:
        exif[ExifTags.Base.Orientation] = orientation
    if gps:
        g = exif.get_ifd(ExifTags.IFD.GPSInfo)
        g[ExifTags.GPS.GPSLatitudeRef] = "N"
        g[ExifTags.GPS.GPSLatitude] = (40.0, 25.0, 0.0)
    path.parent.mkdir(parents=True, exist_ok=True)
    fmt = fmt or {".png": "PNG", ".heic": "HEIF", ".webp": "WEBP"}.get(path.suffix.lower(), "JPEG")
    kwargs: dict = {"exif": exif}
    if fmt in {"JPEG", "WEBP", "PNG"}:
        kwargs["xmp"] = b'<x:xmpmeta xmlns:x="adobe:ns:meta/">private</x:xmpmeta>'
    if fmt in {"JPEG", "WEBP", "HEIF"}:
        kwargs["quality"] = quality
    if fmt == "HEIF":
        import pillow_heif

        pillow_heif.register_heif_opener()
    im.save(path, fmt, **kwargs)
    return path
