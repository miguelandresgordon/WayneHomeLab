"""Paths and settings. Every data root hangs off ``home`` so tests and benchmarks never touch real data."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_NAME = "moodboard.toml"


@dataclass(frozen=True)
class Config:
    home: Path
    settings: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, home: Path | None = None) -> Config:
        root = Path(home or os.environ.get("MOODBOARD_HOME") or PROJECT_ROOT).resolve()
        cfg_file = root / CONFIG_NAME
        settings = tomllib.loads(cfg_file.read_text(encoding="utf-8")) if cfg_file.is_file() else {}
        return cls(home=root, settings=settings)

    # --- DDR-001 (images) -------------------------------------------------
    @property
    def inbox(self) -> Path:
        return self.home / "inbox"

    @property
    def originals(self) -> Path:
        return self.home / "originals"

    @property
    def trash(self) -> Path:
        return self.home / "trash"

    @property
    def data(self) -> Path:
        return self.home / "data"

    @property
    def site(self) -> Path:
        return self.home / "site"

    @property
    def public(self) -> Path:
        return self.home / "public"

    @property
    def preview(self) -> Path:
        return self.home / "preview"

    @property
    def cache(self) -> Path:
        return self.home / ".cache"

    # --- DDR-002 (notes) --------------------------------------------------
    @property
    def notes(self) -> Path:
        return self.home / "notes"

    @property
    def capture(self) -> Path:
        return self.home / "capture"

    @property
    def staging(self) -> Path:
        return self.home / "staging"

    @property
    def templates(self) -> Path:
        return self.home / "templates"

    @property
    def prompts(self) -> Path:
        return self.home / "prompts"
