"""Paths and settings. Every data root hangs off ``home`` so tests and benchmarks never touch real data."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_NAME = "moodboard.toml"
IMAGE_DEFAULTS: dict[str, Any] = {
    "widths": [480, 960, 1600],
    "webp_quality": 82,
    "page_size": 48,
    "near_duplicate_distance": 6,
    "watch_settle_seconds": 3,
}
CAPTURE_DEFAULTS: dict[str, Any] = {
    "settle_seconds": 10,  # a group is ingested once its newest file is this old (Syncthing may still write)
    "default_level": 1,
}
AGENT_DEFAULTS: dict[str, Any] = {
    "backend": "ollama",  # "ollama" | "none"; "api" only with an explicit --backend api per run
    "endpoint": "http://127.0.0.1:11434",
    "model": "",  # empty → no agent (level 0) until the golden set picks one
    "temperature": 0,
    "num_ctx": 8192,
    "timeout_seconds": 180,
    "prompt": "prompts/notes-editor.v1.md",
    "edit_prompt": "prompts/notes-edit.v1.md",  # phase 7: edit: captures
    "examples": 3,  # published notes sent as voice examples
    "thresholds": {"level1": 0.75, "level2": 0.50},
    "api": {},  # [agent.api] endpoint (https, OpenAI-compatible) + model; key in MOODBOARD_API_KEY
}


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

    def section(self, name: str, defaults: dict[str, Any]) -> dict[str, Any]:
        return {**defaults, **self.settings.get(name, {})}

    @property
    def images(self) -> dict[str, Any]:
        return self.section("images", IMAGE_DEFAULTS)

    @property
    def capture_opts(self) -> dict[str, Any]:
        return self.section("capture", CAPTURE_DEFAULTS)

    @property
    def agent(self) -> dict[str, Any]:
        merged = self.section("agent", AGENT_DEFAULTS)
        merged["thresholds"] = {**AGENT_DEFAULTS["thresholds"], **merged.get("thresholds", {})}
        return merged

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

    def _code_dir(self, name: str) -> Path:
        """Templates and prompts are versioned code: a data home without them uses the project's."""
        own = self.home / name
        return own if own.is_dir() else PROJECT_ROOT / name

    @property
    def templates(self) -> Path:
        return self._code_dir("templates")

    @property
    def prompts(self) -> Path:
        return self._code_dir("prompts")
