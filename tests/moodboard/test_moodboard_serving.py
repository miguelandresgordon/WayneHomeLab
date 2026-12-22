"""Moodboard F1 — nginx never serves the generation store (public/.gen/) or any dotfile directly."""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_nginx_denies_dotfiles_and_generation_store() -> None:
    conf = (REPO / "moodboard" / "nginx.conf").read_text(encoding="utf-8")
    assert re.search(r"location ~ /\\\.\s*\{[^}]*(deny all|return 404)", conf), "deny /.gen/ and dotfiles"


def test_makefile_exposes_image_commands() -> None:
    mk = (REPO / "moodboard" / "Makefile").read_text(encoding="utf-8")
    for target in ("add:", "rebuild:", "remove:", "watch:", "check:"):
        assert re.search(rf"^{target}", mk, re.M), target
    assert "images remove $(ID)" in mk
