"""Skeleton build: site/ is published into public/ without replacing public/ itself (bind mount)."""

from __future__ import annotations

from pathlib import Path

from mb import build
from mb.config import Config


def _cfg(tmp_path: Path) -> Config:
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<!doctype html><title>mb</title>\n", encoding="utf-8")
    (site / "styles.css").write_text("body{margin:0}\n", encoding="utf-8")
    return Config.load(home=tmp_path)


def test_build_copies_site_into_public(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    build.run(cfg)
    assert (cfg.public / "index.html").read_text(encoding="utf-8").startswith("<!doctype html>")
    assert (cfg.public / "styles.css").is_file()


def test_build_keeps_public_inode_so_the_bind_mount_sees_updates(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    build.run(cfg)
    inode = cfg.public.stat().st_ino
    (cfg.site / "index.html").write_text("<!doctype html><title>v2</title>\n", encoding="utf-8")
    build.run(cfg)
    assert cfg.public.stat().st_ino == inode
    assert "v2" in (cfg.public / "index.html").read_text(encoding="utf-8")


def test_build_is_byte_for_byte_reproducible(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    build.run(cfg)
    first = build.tree_hash(cfg.public)
    build.run(cfg)
    assert build.tree_hash(cfg.public) == first


def test_build_leaves_no_temp_files(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    build.run(cfg)
    assert not [p for p in cfg.public.rglob("*") if ".tmp" in p.name]


def test_config_paths_resolve_under_home_override(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MOODBOARD_HOME", str(tmp_path))
    cfg = Config.load()
    assert cfg.home == tmp_path
    assert cfg.public == tmp_path / "public"
    assert cfg.inbox == tmp_path / "inbox"
    assert cfg.originals == tmp_path / "originals"
