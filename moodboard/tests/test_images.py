"""DDR-001 F1 — image pipeline: add, rebuild, remove, check (and the watch readiness rule)."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

import pytest
from PIL import Image

from mb import build, checks, images
from mb.cli import main
from mb.config import Config

from .conftest import make_photo

TODAY = dt.date(2026, 12, 14)


def _items(cfg: Config) -> list[dict]:
    return json.loads((cfg.data / "items.json").read_text(encoding="utf-8"))


def _manifest(cfg: Config) -> dict:
    return json.loads((cfg.public / "manifest" / "index.json").read_text(encoding="utf-8"))


def _page(cfg: Config, n: int) -> list[dict]:
    return json.loads((cfg.public / "manifest" / f"page-{n:04d}.json").read_text(encoding="utf-8"))


def _inbox_left(cfg: Config) -> list[str]:
    return sorted(p.name for p in cfg.inbox.iterdir() if p.name != ".gitkeep")


# --- add ------------------------------------------------------------------------------


def test_add_registers_item_moves_original_and_empties_inbox(cfg: Config) -> None:
    src = make_photo(cfg.inbox / "IMG_0001.JPG")
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    res = images.add(cfg, today=TODAY)
    assert res.added == [sha[:8]]
    (item,) = _items(cfg)
    assert item["id"] == sha[:8] and item["sha256"] == sha and item["added"] == "2026-12-14"
    assert (cfg.home / item["original"]).read_bytes()[:2] == b"\xff\xd8"
    assert item["original"] == f"originals/2026/12/{sha[:8]}.jpg"
    assert _inbox_left(cfg) == []


def test_add_generates_three_webp_widths_without_upscaling(cfg: Config) -> None:
    make_photo(cfg.inbox / "big.jpg", 2000, 1500, seed=1)
    make_photo(cfg.inbox / "small.png", 700, 900, seed=2)
    images.add(cfg, today=TODAY)
    by_w = {Image.open(p).width for p in (cfg.public / "img").glob("*.webp")}
    assert {480, 960, 1600, 700} <= by_w and max(by_w) == 1600
    entries = {e["id"]: e for e in _page(cfg, 1)}
    small = next(e for e in entries.values() if e["w"] == 700)
    assert small["src"]["md"] == small["src"]["lg"] == f"img/{small['id']}-700.webp"
    assert (small["w"], small["h"]) == (700, 900)
    big = next(e for e in entries.values() if e["w"] == 1600)
    assert big["src"] == {k: f"img/{big['id']}-{w}.webp" for k, w in (("sm", 480), ("md", 960), ("lg", 1600))}
    assert big["h"] == 1200, "w/h are the largest derivative's dimensions"


def test_derivatives_carry_no_exif_gps_xmp_or_icc(cfg: Config) -> None:
    make_photo(cfg.inbox / "a.jpg", gps=True)
    images.add(cfg, today=TODAY)
    for p in (cfg.public / "img").glob("*.webp"):
        with Image.open(p) as im:
            assert not im.getexif(), p.name
            assert not {"exif", "xmp", "icc_profile"} & set(im.info), p.name
        raw = p.read_bytes()
        assert b"EXIF" not in raw and b"XMP " not in raw and b"ICCP" not in raw


def test_exif_orientation_is_applied_before_stripping(cfg: Config) -> None:
    make_photo(cfg.inbox / "rot.jpg", 1200, 600, orientation=6)  # 90° CW: landscape pixels, portrait photo
    images.add(cfg, today=TODAY)
    (e,) = _page(cfg, 1)
    assert e["h"] > e["w"]


def test_heic_from_iphone_is_accepted(cfg: Config) -> None:
    make_photo(cfg.inbox / "IMG_0002.HEIC", 1000, 800)
    res = images.add(cfg, today=TODAY)
    assert len(res.added) == 1
    assert _items(cfg)[0]["original"].endswith(".heic")


def test_exact_duplicate_is_rejected_to_trash(cfg: Config) -> None:
    src = make_photo(cfg.inbox / "a.jpg", seed=3)
    shutil.copy(src, cfg.inbox / "a-copy.jpg")
    res = images.add(cfg, today=TODAY)
    assert len(res.added) == 1 and len(res.duplicates) == 1
    assert len(_items(cfg)) == 1
    assert list((cfg.trash / "duplicates").iterdir())
    assert _inbox_left(cfg) == []


def test_near_duplicate_is_added_with_a_warning(cfg: Config) -> None:
    make_photo(cfg.inbox / "a.jpg", seed=4, quality=95)
    images.add(cfg, today=TODAY)
    make_photo(cfg.inbox / "a-reexport.jpg", seed=4, quality=60)
    res = images.add(cfg, today=TODAY)
    assert len(res.added) == 1
    assert res.near_duplicates and res.near_duplicates[0][1] == _items(cfg)[0]["id"]


def test_unsupported_files_stay_in_inbox(cfg: Config) -> None:
    (cfg.inbox / "notes.txt").write_text("hola", encoding="utf-8")
    (cfg.inbox / ".DS_Store").write_bytes(b"\0")
    res = images.add(cfg, today=TODAY)
    assert res.added == [] and res.skipped == ["notes.txt"]
    assert "notes.txt" in _inbox_left(cfg)


def test_dominant_color_is_hex(cfg: Config) -> None:
    make_photo(cfg.inbox / "a.jpg")
    images.add(cfg, today=TODAY)
    assert re.fullmatch(r"#[0-9a-f]{6}", _page(cfg, 1)[0]["color"])


def test_id_prefix_collision_extends_to_ten_hex() -> None:
    sha_a, sha_b = "abcdef12" + "0" * 56, "abcdef12" + "f" * 56
    assert images.assign_id(sha_a, {}) == "abcdef12"
    assert images.assign_id(sha_b, {"abcdef12": sha_a}) == "abcdef12ff"


# --- manifest -------------------------------------------------------------------------


def test_manifest_is_paginated_newest_first(cfg: Config) -> None:
    for i in range(30):
        make_photo(cfg.inbox / f"old-{i:02d}.png", 64, 48, seed=100 + i, gps=False)
    images.add(cfg, today=TODAY)
    for i in range(20):
        make_photo(cfg.inbox / f"new-{i:02d}.png", 64, 48, seed=200 + i, gps=False)
    images.add(cfg, today=TODAY + dt.timedelta(days=1))
    idx = _manifest(cfg)
    assert idx["count"] == 50 and idx["page_size"] == 48
    assert idx["pages"] == ["page-0001.json", "page-0002.json"]
    p1, p2 = _page(cfg, 1), _page(cfg, 2)
    assert len(p1) == 48 and len(p2) == 2
    assert p1[0]["added"] == "2026-12-15" and p2[-1]["added"] == "2026-12-14"
    ids = [e["id"] for e in p1 + p2]
    newest = [it["id"] for it in reversed(_items(cfg))]
    assert ids == newest, "same day: last added first"


def test_manifest_exposes_only_public_fields(cfg: Config) -> None:
    make_photo(cfg.inbox / "a.jpg")
    images.add(cfg, today=TODAY)
    (e,) = _page(cfg, 1)
    assert set(e) == {"id", "added", "w", "h", "color", "src"}
    blob = (cfg.public / "manifest" / "page-0001.json").read_text(encoding="utf-8")
    assert "originals/" not in blob and "sha256" not in blob and "phash" not in blob


def test_manifest_swap_is_atomic_and_keeps_public_inode(cfg: Config) -> None:
    make_photo(cfg.inbox / "a.jpg", seed=1)
    images.add(cfg, today=TODAY)
    inode = cfg.public.stat().st_ino
    link = cfg.public / "manifest"
    assert link.is_symlink() and not os.path.isabs(os.readlink(link))
    first = os.readlink(link)
    make_photo(cfg.inbox / "b.jpg", seed=2)
    images.add(cfg, today=TODAY)
    assert cfg.public.stat().st_ino == inode
    assert os.readlink(link) != first
    gens = sorted(p.name for p in (cfg.public / ".gen").iterdir() if p.name.startswith("manifest-"))
    assert len(gens) <= 2, gens


# --- rebuild / remove ------------------------------------------------------------------


def test_rebuild_is_byte_for_byte_reproducible(cfg: Config) -> None:
    for i in range(3):
        make_photo(cfg.inbox / f"{i}.jpg", 1700, 1000, seed=10 + i)
    images.add(cfg, today=TODAY)
    build.run(cfg)
    first = build.tree_hash(cfg.public)
    shutil.rmtree(cfg.public / "img")
    images.rebuild(cfg)
    assert build.tree_hash(cfg.public) == first
    images.rebuild(cfg)
    assert build.tree_hash(cfg.public) == first


def test_remove_moves_original_to_trash_and_unpublishes(cfg: Config) -> None:
    make_photo(cfg.inbox / "a.jpg", seed=1)
    make_photo(cfg.inbox / "b.jpg", seed=2)
    images.add(cfg, today=TODAY)
    victim = _items(cfg)[0]
    images.remove(cfg, victim["id"])
    assert [it["id"] for it in _items(cfg)] != [] and victim["id"] not in {it["id"] for it in _items(cfg)}
    assert (cfg.trash / Path(victim["original"]).name).is_file()
    assert not list((cfg.public / "img").glob(f"{victim['id']}-*"))
    assert victim["id"] not in {e["id"] for e in _page(cfg, 1)}


def test_remove_unknown_id_fails(cfg: Config) -> None:
    with pytest.raises(KeyError):
        images.remove(cfg, "deadbeef")


# --- check ----------------------------------------------------------------------------


def _populated(cfg: Config) -> dict:
    make_photo(cfg.inbox / "a.jpg", seed=1)
    images.add(cfg, today=TODAY)
    build.run(cfg)
    return _items(cfg)[0]


def test_check_is_green_after_add(cfg: Config) -> None:
    _populated(cfg)
    assert checks.run(cfg) == []


def test_check_flags_missing_derivative_and_orphans(cfg: Config) -> None:
    it = _populated(cfg)
    (cfg.public / "img" / f"{it['id']}-480.webp").unlink()
    Image.new("RGB", (8, 8)).save(cfg.public / "img" / "00000000-480.webp")
    errors = "\n".join(checks.run(cfg))
    assert f"{it['id']}-480.webp" in errors and "00000000-480.webp" in errors


def test_check_flags_missing_original(cfg: Config) -> None:
    it = _populated(cfg)
    (cfg.home / it["original"]).unlink()
    assert any("original" in e for e in checks.run(cfg))


def test_check_flags_metadata_leak_in_public(cfg: Config) -> None:
    it = _populated(cfg)
    make_photo(cfg.public / "img" / f"{it['id']}-480.webp", 480, 360, fmt="WEBP")
    assert any("metadata" in e for e in checks.run(cfg))


def test_check_flags_manifest_out_of_sync(cfg: Config) -> None:
    _populated(cfg)
    (cfg.data / "items.json").write_text("[]\n", encoding="utf-8")
    assert any("manifest" in e for e in checks.run(cfg))


# --- CLI + watch ----------------------------------------------------------------------


def test_cli_images_add_and_check_exit_codes(home: Path, monkeypatch) -> None:
    monkeypatch.setenv("MOODBOARD_HOME", str(home))
    make_photo(home / "inbox" / "a.jpg")
    assert main(["images", "add"]) == 0
    assert main(["build"]) == 0
    assert main(["check"]) == 0
    for p in (home / "public" / "img").glob("*-480.webp"):
        p.unlink()
    assert main(["check"]) == 1


def test_watch_only_takes_files_stable_for_the_settle_window(cfg: Config) -> None:
    fresh = make_photo(cfg.inbox / "fresh.jpg", 64, 48)
    old = make_photo(cfg.inbox / "old.jpg", 64, 48, seed=9)
    now = 1_000_000.0
    os.utime(old, (now - 30, now - 30))
    os.utime(fresh, (now - 1, now - 1))
    assert images.ready_files(cfg.inbox, settle=10, now=now) == [old]
