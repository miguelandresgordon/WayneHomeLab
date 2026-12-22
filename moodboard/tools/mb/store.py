"""data/items.json — source of truth for image metadata (in git; insertion order = add order)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mb.config import Config
from mb.fsutil import atomic_write_bytes

Item = dict[str, Any]


def items_path(cfg: Config) -> Path:
    return cfg.data / "items.json"


def load_items(cfg: Config) -> list[Item]:
    p = items_path(cfg)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []


def save_items(cfg: Config, items: list[Item]) -> None:
    data = json.dumps(items, ensure_ascii=False, indent=2) + "\n"
    atomic_write_bytes(items_path(cfg), data.encode("utf-8"))
