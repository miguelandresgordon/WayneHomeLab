"""DDR-002 notebook: notes are Markdown + YAML front matter in ``notes/<id>.md`` (in git).

Only ``notes publish`` sets ``status: published``; ``accept`` (F5) always lands as ``draft``.
Private fields (``source``, ``agent``, ``private``, ``allow``) never reach ``public/``: the
site only ever sees :data:`PUBLIC_FIELDS`.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from mb import sensitive
from mb.config import Config
from mb.fsutil import atomic_write_bytes

PUBLIC_FIELDS = {"slug", "date", "title", "tags", "refs"}
MARKER = re.compile(r"⟦(\d+)⟧")  # inline ref placeholder: ⟦1⟧ → refs[0]

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=80)]
Tag = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=40)]
Ref = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{8}(?:[0-9a-f]{2}){0,2}$")]
SensitiveKind = Literal["email", "phone", "iban", "dni", "address", "plate"]


class NoteError(Exception):
    """A note cannot move to the requested state; the message says why."""


class AgentMeta(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    model: str
    prompt: str
    level: Literal[0, 1, 2]


class NoteMeta(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: Annotated[str, StringConstraints(pattern=r"^n-[0-9a-f]{8,12}$")]
    slug: Slug
    date: dt.date
    title: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    tags: Annotated[list[Tag], Field(max_length=5)] = []
    status: Literal["draft", "ready", "published"] = "draft"
    refs: list[Ref] = []
    published: dt.date | None = None
    # --- private: never published ---
    private: bool = False
    allow: list[SensitiveKind] = []
    source: str | None = None
    agent: AgentMeta | None = None


ALWAYS_WRITTEN = ("id", "slug", "date", "title", "tags", "status", "refs", "published")


@dataclass(frozen=True)
class Note:
    meta: NoteMeta
    body: str
    path: Path | None = None

    def public(self) -> dict:
        return {k: v for k, v in self.meta.model_dump(mode="json").items() if k in PUBLIC_FIELDS}


# --- (de)serialisation -------------------------------------------------------------------


def parse(text: str) -> tuple[dict, str]:
    if not text.startswith("---\n"):
        raise NoteError("missing front matter (file must start with ---)")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise NoteError("unterminated front matter")
    meta = yaml.safe_load(text[4:end]) or {}
    if not isinstance(meta, dict):
        raise NoteError("front matter is not a mapping")
    return meta, text[end + 5 :].lstrip("\n")


def _yaml_line(key: str, value: object) -> str:
    """``key: value`` with lists/mappings in flow style (``tags: [luz, interiores]``)."""
    opts = {"allow_unicode": True, "sort_keys": False, "width": 1000}
    if isinstance(value, list | dict):
        return f"{key}: " + yaml.safe_dump(value, default_flow_style=True, **opts).strip()
    return yaml.safe_dump({key: value}, default_flow_style=False, **opts).rstrip("\n")


def dump(note: Note) -> str:
    data = note.meta.model_dump(mode="python", exclude_none=False)
    defaults = {k: f.get_default(call_default_factory=True) for k, f in NoteMeta.model_fields.items()}
    lines = ["---"]
    for key in NoteMeta.model_fields:
        value = data[key]
        if key not in ALWAYS_WRITTEN and value == defaults[key]:
            continue
        lines.append(_yaml_line(key, value))
    body = note.body.strip("\n")
    return "\n".join([*lines, "---", "", body, ""]) if body else "\n".join([*lines, "---", ""])


def load_note_text(text: str, path: Path | None = None) -> Note:
    meta, body = parse(text)
    try:
        return Note(NoteMeta.model_validate(meta), body, path)
    except ValidationError as exc:
        raise NoteError(f"invalid front matter: {exc}") from None


def load_note(path: Path) -> Note:
    try:
        meta, body = parse(path.read_text(encoding="utf-8"))
        note = Note(NoteMeta.model_validate(meta), body, path)
    except (ValidationError, yaml.YAMLError) as exc:
        raise NoteError(f"{path.name}: invalid front matter: {exc}") from None
    except NoteError as exc:
        raise NoteError(f"{path.name}: {exc}") from None
    if note.meta.id != path.stem:
        raise NoteError(f"{path.name}: id {note.meta.id} does not match the file name")
    return note


def load_notes(cfg: Config) -> tuple[list[Note], list[str]]:
    out, errors = [], []
    for p in sorted(cfg.notes.glob("*.md")) if cfg.notes.is_dir() else ():
        try:
            out.append(load_note(p))
        except NoteError as exc:
            errors.append(str(exc))
    return out, errors


def save_note(cfg: Config, note: Note) -> Path:
    path = cfg.notes / f"{note.meta.id}.md"
    atomic_write_bytes(path, dump(note).encode("utf-8"))
    return path


def get(cfg: Config, note_id: str) -> Note:
    path = cfg.notes / f"{note_id}.md"
    if not path.is_file():
        raise NoteError(f"unknown note {note_id}")
    return load_note(path)


# --- ids and slugs ---------------------------------------------------------------------------


def slugify(title: str, max_len: int = 60) -> str:
    ascii_ = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")
    if len(slug) > max_len:
        slug = slug[:max_len].rsplit("-", 1)[0]
    return slug or "nota"


def unique_slug(base: str, taken: set[str]) -> str:
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug


def unique_id(seed: str, taken: set[str]) -> str:
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    for n in (8, 10, 12):
        if f"n-{digest[:n]}" not in taken:
            return f"n-{digest[:n]}"
    raise NoteError("could not allocate a note id")


def new_note(cfg: Config, title: str, today: dt.date | None = None, tags: list[str] | None = None) -> Note:
    """Hand-written note (no capture to hash): id from title + instant + randomness."""
    existing, _ = load_notes(cfg)
    nid = unique_id(f"{title}\0{time.time_ns()}\0{secrets.token_hex(8)}", {n.meta.id for n in existing})
    slug = unique_slug(slugify(title), {n.meta.slug for n in existing})
    meta = NoteMeta(id=nid, slug=slug, date=today or dt.date.today(), title=title, tags=tags or [])
    note = Note(meta, "")
    return Note(meta, "", save_note(cfg, note))


# --- validation shared by publish, build and check -------------------------------------------


def site_problems(note: Note, image_ids: set[str]) -> list[str]:
    """Why ``note`` may not be on the public site (empty list = fine)."""
    problems = []
    if note.meta.private:
        problems.append("is private (private: true)")
    missing = [r for r in note.meta.refs if r not in image_ids]
    if missing:
        problems.append(f"refs to unknown images: {', '.join(missing)}")
    bad_markers = sorted(
        {int(n) for n in MARKER.findall(note.body) if not 1 <= int(n) <= len(note.meta.refs)}
    )
    if bad_markers:
        problems.append(f"ref markers without a ref: {bad_markers}")
    kinds = sensitive.scan(f"{note.meta.title}\n{note.body}") - set(note.meta.allow)
    if kinds:
        names = ", ".join(sorted(kinds))
        problems.append(f"sensitive data ({names}); remove it or add allow: [{names}]")
    return problems


def duplicate_slugs(notes: list[Note]) -> list[str]:
    seen: dict[str, str] = {}
    errors = []
    for n in notes:
        if n.meta.slug in seen:
            errors.append(f"duplicate slug {n.meta.slug}: {seen[n.meta.slug]} and {n.meta.id}")
        seen.setdefault(n.meta.slug, n.meta.id)
    return errors


# --- state machine ---------------------------------------------------------------------------


def publish(cfg: Config, note_id: str, today: dt.date | None = None) -> Note:
    from mb.store import load_items

    note = get(cfg, note_id)
    if note.meta.status != "ready":
        raise NoteError(
            f"{note_id} is '{note.meta.status}': only 'ready' notes can be published (status: ready)"
        )
    all_notes, _ = load_notes(cfg)
    problems = site_problems(note, {it["id"] for it in load_items(cfg)})
    problems += [e for e in duplicate_slugs(all_notes) if f" {note.meta.slug}:" in e]
    if problems:
        raise NoteError(f"{note_id} cannot be published: " + "; ".join(problems))
    meta = note.meta.model_copy(
        update={"status": "published", "published": note.meta.published or today or dt.date.today()}
    )
    published = Note(meta, note.body)
    return Note(meta, note.body, save_note(cfg, published))


def unpublish(cfg: Config, note_id: str) -> Note:
    note = get(cfg, note_id)
    if note.meta.status != "published":
        raise NoteError(f"{note_id} is not published")
    meta = note.meta.model_copy(update={"status": "draft"})
    return Note(meta, note.body, save_note(cfg, Note(meta, note.body)))
