"""DDR-002 mobile capture: ingest from the synced inbox, level-0 proposals, review/accept/reject.

Write boundaries (enforced with :func:`mb.fsutil.write_scope`):

* ``ingest``  → ``capture/`` (archive, ledger, inbox deletes) and the image ``inbox/``
* ``process`` → ``staging/notes/`` and ``.cache/agent/`` only; ``notes/`` is read-only here
* ``accept``  → ``notes/`` (+ removing the proposal from ``staging/``)
"""

from __future__ import annotations

import contextlib
import datetime as dt
import difflib
import hashlib
import json
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import imagehash

from mb import agent, images, notes
from mb.config import Config
from mb.fsutil import append_line, atomic_write_bytes, guard, write_scope
from mb.store import load_items

NAME = re.compile(r"^(?P<prefix>(?P<ts>\d{8}T\d{6})-[a-z0-9]{4})(?P<rest>.*)$", re.IGNORECASE)
ATTACHMENT = re.compile(r"^(?:-\d+)?\.[A-Za-z0-9]+$")
TEXT_EXT = {".md", ".txt"}
TAG = re.compile(r"(?<![\w&/])#([^\s#@.,;:!?¡¿()\[\]«»\"']+)")
REF = re.compile(r"(?<![\w@])@([0-9a-f]{8}(?:[0-9a-f]{2}){0,2})\b")
DATE = re.compile(r"(?<![\w@])@(hoy|\d{4}-\d{2}-\d{2})\b")


# --- parsing + level 0 ---------------------------------------------------------------------


@dataclass
class Capture:
    text: str
    level: int = 1
    private: bool = False
    edit: str | None = None
    tags: list[str] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    candidate_dates: list[dt.date] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _front_matter(raw: str) -> tuple[dict, str, list[str]]:
    if not raw.startswith("---\n"):
        return {}, raw, []
    try:
        meta, body = notes.parse(raw)
    except (notes.NoteError, ValueError) as exc:
        return {}, raw, [f"front matter ignored: {exc}"]
    unknown = sorted(set(meta) - {"nivel", "level", "private", "edit"})
    return meta, body, [f"unknown front matter keys ignored: {', '.join(unknown)}"] if unknown else []


def parse_capture(raw: str, captured: dt.date, default_level: int = 1) -> Capture:
    """Deterministic extraction (no LLM): options, #tags, @refs → ⟦n⟧, @hoy/@date candidates."""
    meta, body, warnings = _front_matter(raw.replace("\r\n", "\n"))
    level = meta.get("nivel", meta.get("level", default_level))
    if level not in (0, 1, 2):
        warnings.append(f"nivel {level!r} not in 0/1/2: using {default_level}")
        level = default_level
    edit = meta.get("edit")
    if edit is not None and not re.fullmatch(r"n-[0-9a-f]{8,12}", str(edit)):
        warnings.append(f"edit {edit!r} is not a note id: ignored")
        edit = None

    tags: list[str] = []
    for t in TAG.findall(body):
        slug = notes.slugify(t)
        if slug not in tags:
            tags.append(slug)
    body = TAG.sub("", body)

    refs: list[str] = []

    def marker(m: re.Match[str]) -> str:
        if m.group(1) not in refs:
            refs.append(m.group(1))
        return f"⟦{refs.index(m.group(1)) + 1}⟧"

    body = REF.sub(marker, body)
    dates = [captured if d == "hoy" else dt.date.fromisoformat(d) for d in DATE.findall(body)]
    body = DATE.sub("", body)
    body = re.sub(r"[ \t]+(?=[,.;:!?]|$)", "", body, flags=re.M)
    return Capture(body, int(level), bool(meta.get("private", False)), edit, tags, refs, dates, warnings)


def _capitalise(paragraph: str) -> str:
    m = re.match(r"^(\W*)(\w)", paragraph)
    if not m or m.group(1).strip():  # list items, markers or quotes first: leave as written
        return paragraph
    return paragraph[: m.start(2)] + m.group(2).upper() + paragraph[m.end(2) :]


def normalize(text: str) -> str:
    """Level 0: whitespace, line breaks, «quotes» and initial capitals. Nothing else changes."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r'"([^"\n]+)"', r"«\1»", text)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    lines = [re.sub(r" +([,.;:!?)»])", r"\1", ln) for ln in lines]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")
    paragraphs = [_capitalise(p) for p in text.split("\n\n")]
    return "\n\n".join(paragraphs) + "\n" if text else ""


def title_from(text: str, max_len: int = 60) -> str:
    first = re.split(r"[.,;:!?\n—]", notes.MARKER.sub("", text).strip(), maxsplit=1)[0].strip()
    if len(first) > max_len:
        first = first[:max_len].rsplit(" ", 1)[0]
    first = first.strip() or "Nota"
    return first[0].upper() + first[1:]


def note_id_for(raw: str, taken: set[str]) -> str:
    """``n-`` + SHA-256 of the normalised capture (8 hex, widened on collision)."""
    digest = hashlib.sha256(raw.replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()
    for n in (8, 10, 12):
        if f"n-{digest[:n]}" not in taken:
            return f"n-{digest[:n]}"
    raise notes.NoteError("could not allocate a note id")


# --- ingest --------------------------------------------------------------------------------


@dataclass
class IngestResult:
    ingested: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    entries: list[dict[str, Any]] = field(default_factory=list)


def _ignored(name: str) -> bool:
    return (
        name.startswith((".", "~syncthing~")) or name.endswith((".tmp", ".partial")) or ".syncthing." in name
    )


def _group_key(name: str) -> str:
    m = NAME.match(name)
    if m and ATTACHMENT.match(m.group("rest")):
        return m.group("prefix")
    return name.rsplit(".", 1)[0]


def _captured(key: str, fallback: dt.date) -> dt.date:
    m = NAME.match(key)
    try:
        return dt.datetime.strptime(m.group("ts"), "%Y%m%dT%H%M%S").date() if m else fallback
    except ValueError:
        return fallback


def ledger(cfg: Config) -> list[dict[str, Any]]:
    p = cfg.capture / "ledger.jsonl"
    return (
        [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if p.is_file()
        else []
    )


def groups(inbox: Path) -> dict[str, list[Path]]:
    out: dict[str, list[Path]] = {}
    for p in sorted(inbox.iterdir()) if inbox.is_dir() else ():
        if p.is_file() and not _ignored(p.name):
            out.setdefault(_group_key(p.name), []).append(p)
    return out


def _group_sha(files: list[Path], key: str) -> str:
    h = hashlib.sha256()
    for f in sorted(files, key=lambda p: p.name[len(key) :]):  # content only: a renamed resend still dedupes
        h.update(f.name[len(key) :].encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def _resolve_photo(cfg: Config, photo: Path, items: list[dict], owners: dict[str, str]) -> tuple[str, str]:
    """('ref'|'candidate'|'pending', image id) for an attached photo."""
    sha = images.sha256_file(photo)
    for it in items:
        if it["sha256"] == sha:
            return "ref", it["id"]
    try:
        ph = imagehash.phash(images._clean_pixels(photo).convert("RGB"))
        threshold = int(cfg.images["near_duplicate_distance"])
        best = min(((ph - imagehash.hex_to_hash(it["phash"]), it["id"]) for it in items), default=None)
        if best and best[0] <= threshold:
            return "candidate", best[1]
    except (OSError, ValueError, SyntaxError):
        pass
    future = images.assign_id(sha, owners)
    owners[future] = sha
    shutil.copy2(photo, guard(cfg.inbox / photo.name))  # enters the moodboard at the next make add
    return "pending", future


def ingest(cfg: Config, now: float | None = None) -> IngestResult:
    now = time.time() if now is None else now
    settle = float(cfg.capture_opts["settle_seconds"])
    inbox, res = cfg.capture / "inbox", IngestResult()
    with write_scope(cfg.capture, cfg.inbox):
        seen = {e["sha256"] for e in ledger(cfg)}
        items = load_items(cfg)
        owners = {it["id"]: it["sha256"] for it in items}
        for key, files in groups(inbox).items():
            if now - max(f.stat().st_mtime for f in files) < settle:
                continue  # still syncing
            sha = _group_sha(files, key)
            if sha in seen:
                for f in files:
                    guard(f).unlink()
                res.duplicates.append(key)
                continue
            captured = _captured(key, dt.date.fromtimestamp(now))
            dest = cfg.capture / "archive" / f"{captured:%Y}" / f"{captured:%m}"
            dest.mkdir(parents=True, exist_ok=True)
            archived = []
            for f in files:
                target = images._unique_dest(dest, f.name)
                shutil.move(guard(f), guard(target))
                archived.append(target)
            texts = [a for a in archived if a.suffix.lower() in TEXT_EXT]
            photos = [a for a in archived if a.suffix.lower() in images.SUPPORTED]
            entry: dict[str, Any] = {
                "capture_id": f"c-{key}",
                "sha256": sha,
                "kind": "text" if texts else "photos",
                "captured": captured.isoformat(),
                "files": [a.relative_to(cfg.capture).as_posix() for a in archived],
                "text_file": texts[0].relative_to(cfg.capture).as_posix() if texts else None,
                "photo_refs": [],
                "photo_candidates": [],
                "pending_refs": [],
                "ingested": dt.datetime.fromtimestamp(now).isoformat(timespec="seconds"),
            }
            for photo in photos:
                kind, image_id = _resolve_photo(cfg, photo, items, owners)
                entry[
                    {"ref": "photo_refs", "candidate": "photo_candidates", "pending": "pending_refs"}[kind]
                ].append(image_id)
            append_line(cfg.capture / "ledger.jsonl", json.dumps(entry, ensure_ascii=False, sort_keys=True))
            seen.add(sha)
            res.ingested.append(entry["capture_id"])
            res.entries.append(entry)
    return res


# --- process (level 0; the agent plugs in here in phase 6) ---------------------------------


@dataclass
class ProcessResult:
    proposed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    agent_off: str | None = None  # why there is no agent this run (level 0 only)


def _proposals_dir(cfg: Config) -> Path:
    return cfg.staging / "notes"


def _known_sources(cfg: Config) -> dict[str, str | None]:
    """note id → source capture, across notes/, staging/ and rejected proposals."""
    known: dict[str, str | None] = {n.meta.id: n.meta.source for n in notes.load_notes(cfg)[0]}
    root = _proposals_dir(cfg)
    for proposal in (
        [*root.glob("*/proposal.md"), *root.glob("_rejected/*/proposal.md")] if root.is_dir() else []
    ):
        try:
            meta = notes.load_note_text(proposal.read_text(encoding="utf-8")).meta
            known[meta.id] = meta.source
        except notes.NoteError:
            known[proposal.parent.name] = None
    return known


def _staged_slugs(cfg: Config) -> set[str]:
    out = set()
    for proposal in _proposals_dir(cfg).glob("*/proposal.md") if _proposals_dir(cfg).is_dir() else []:
        with contextlib.suppress(notes.NoteError):
            out.add(notes.load_note_text(proposal.read_text(encoding="utf-8")).meta.slug)
    return out


def _diff(raw: str, proposal: str) -> str:
    return "".join(
        difflib.unified_diff(
            raw.splitlines(keepends=True), proposal.splitlines(keepends=True), "raw.md", "proposal.md"
        )
    )


# --- edit: captures (phase 7) ---------------------------------------------------------------

APPEND = re.compile(r"^\s*añad(?:e|ir)(?:\s+al\s+final)?\s*:\s*(?P<p>.+?)\s*$", re.IGNORECASE | re.DOTALL)
RETITLE = re.compile(
    r"^\s*(?:cambia(?:r)?\s+el\s+t[ií]tulo\s+a|t[ií]tulo)\s*:?\s+(?P<p>.+?)\s*$", re.IGNORECASE | re.DOTALL
)
NOT_UNDERSTOOD = (
    "instrucción no reconocida sin agente: usa «añade al final: …» o «cambia el título a: …», "
    "o edita la nota en el Mac (rechaza esta propuesta)"
)


def parse_instruction(text: str) -> tuple[str | None, str]:
    """Deterministic edit instructions: ('append'|'title'|'tags'|None, payload)."""
    text = text.strip()
    if not text:
        return "tags", ""
    if m := APPEND.match(text):
        return "append", m.group("p")
    if m := RETITLE.match(text):
        return "title", " ".join(m.group("p").split())
    return None, text


def _edit_captures(cfg: Config) -> set[str]:
    """Capture ids of edit proposals ever staged (pending, applied or rejected): never re-proposed."""
    root, seen = _proposals_dir(cfg), set()
    for rep in [*root.glob("*/report.json"), *root.glob("_*/*/report.json")] if root.is_dir() else []:
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(rep.read_text(encoding="utf-8"))
            if data.get("kind") == "edit":
                seen.add(data["capture_id"])
    return seen


def _process_edit(
    cfg: Config,
    entry: dict[str, Any],
    raw: str,
    c: Capture,
    editor: agent.Editor | None,
    vocabulary: list[str],
    res: ProcessResult,
) -> str | None:
    """Stage ``e-<hash>/`` with base.md (the note as it is now), proposal.md and the base hash."""
    path = cfg.notes / f"{c.edit}.md"
    if not path.is_file():
        res.skipped.append(f"{entry['capture_id']}: edit target {c.edit} not found in notes/")
        return None
    base = path.read_bytes()
    target = notes.load_note_text(base.decode("utf-8"))
    kind, payload = parse_instruction(c.text)

    refs, mapping = list(target.meta.refs), {}
    for k, ref in enumerate(c.refs, start=1):
        if ref not in refs:
            refs.append(ref)
        mapping[k] = refs.index(ref) + 1
    payload = notes.MARKER.sub(lambda m: f"⟦{mapping[int(m.group(1))]}⟧", payload)
    for ref in [*entry["photo_refs"], *entry["pending_refs"]]:
        if ref not in refs:
            refs.append(ref)
    tags = list(dict.fromkeys([*target.meta.tags, *c.tags]))
    title, body = target.meta.title, target.body
    warnings, applicable, out = list(c.warnings), True, None
    if kind == "append":
        body = body.rstrip("\n") + "\n\n" + normalize(payload)
    elif kind == "title":
        title = payload[:120]
    elif kind == "tags" and not c.tags:
        applicable = False
        warnings.append("instrucción vacía")
    elif kind is None and editor is not None and c.level > 0:
        out = editor.revise(title, body, payload, c.level, vocabulary=vocabulary, private=target.meta.private)
        warnings += out.warnings
        if out.accepted:
            kind, title, body = "agent", out.title, out.body
        else:
            applicable = False
            warnings.append(
                f"{out.issues[0]}: no se aplica"
                if out.issues
                else "propuesta del agente descartada: no se aplica"
            )
    elif kind is None:
        applicable = False
        warnings.append(NOT_UNDERSTOOD)
    if len(tags) > 5:
        warnings.append(f"only the first 5 tags kept: {', '.join(tags[5:])} dropped")

    meta = target.meta.model_copy(update={"title": title, "tags": tags[:5], "refs": refs})
    proposal = notes.dump(notes.Note(meta, body)) if applicable else base.decode("utf-8")
    eid = "e-" + hashlib.sha256(f"{entry['capture_id']}\0{raw}".encode()).hexdigest()[:8]
    applied = c.level if out is not None and out.accepted else 0
    report = {
        "kind": "edit",
        "capture_id": entry["capture_id"],
        "target": c.edit,
        "base_sha256": hashlib.sha256(base).hexdigest(),
        "instruction": kind,
        "applicable": applicable,
        "level_requested": c.level,
        "level_applied": applied,
        "backend": editor.backend.name if applied else None,
        "model": editor.backend.model if applied else None,
        "prompt": editor.edit_prompt if applied else None,
        "agent_issues": out.issues if out is not None else [],
        "changes": out.changes if applied else ([kind] if applicable else []),
        "doubts": out.doubts if out is not None else [],
        "sensitive": sorted(notes.sensitive.scan(f"{title}\n{body}")),
        "warnings": warnings,
        "conflict": False,
        "merged": None,
    }
    dest = _proposals_dir(cfg) / eid
    atomic_write_bytes(dest / "raw.md", raw.encode("utf-8"))
    atomic_write_bytes(dest / "base.md", base)
    atomic_write_bytes(dest / "proposal.md", proposal.encode("utf-8"))
    atomic_write_bytes(dest / "diff.patch", _diff(base.decode("utf-8"), proposal).encode("utf-8"))
    _write_report(dest, report)
    return eid


def _write_report(dest: Path, report: dict[str, Any]) -> None:
    atomic_write_bytes(
        dest / "report.json", (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode()
    )


def _voice(cfg: Config) -> tuple[list[str], list[str]]:
    """Tag vocabulary of the notebook and the newest published, non-private bodies as voice examples."""
    existing, _ = notes.load_notes(cfg)
    vocabulary = sorted({t for n in existing for t in n.meta.tags})
    published = sorted(
        (n for n in existing if n.meta.status == "published" and not n.meta.private),
        key=lambda n: (n.meta.published or n.meta.date, n.meta.id),
        reverse=True,
    )
    return vocabulary, [n.body[:1200] for n in published[: int(cfg.agent["examples"])]]


def process(
    cfg: Config,
    today: dt.date | None = None,
    *,
    backend: agent.Backend | None | str = "config",
    level: int | None = None,
) -> ProcessResult:
    """Archived captures without a proposal → ``staging/notes/<id>/``.

    ``backend="config"`` builds it from ``moodboard.toml``; ``None`` forces level 0. ``level``
    replaces the default level for captures that do not set ``nivel`` themselves.
    """
    res = ProcessResult()
    if backend == "config":
        backend, res.agent_off = agent.backend_from_config(cfg)
    elif backend is None:
        res.agent_off = "agent disabled"
    editor = agent.Editor(cfg, backend) if backend is not None else None
    default_level = int(cfg.capture_opts["default_level"]) if level is None else level
    items = load_items(cfg)
    vocabulary, examples = _voice(cfg)
    edits_seen = _edit_captures(cfg)
    with write_scope(cfg.staging, cfg.cache / "agent"):
        for entry in ledger(cfg):
            if entry["kind"] != "text":
                continue
            raw = (cfg.capture / entry["text_file"]).read_text(encoding="utf-8")
            if entry["capture_id"] in edits_seen:
                continue  # edit already proposed, applied or rejected
            known = _known_sources(cfg)
            nid = note_id_for(raw, {i for i, src in known.items() if src != entry["capture_id"]})
            if nid in known:
                continue  # already proposed, accepted or rejected
            captured = dt.date.fromisoformat(entry["captured"])
            c = parse_capture(raw, captured, default_level)
            if c.edit:
                eid = _process_edit(cfg, entry, raw, c, editor, vocabulary, res)
                if eid:
                    edits_seen.add(entry["capture_id"])
                    res.proposed.append(eid)
                continue
            body = normalize(c.text)
            refs = list(dict.fromkeys([*c.refs, *entry["photo_refs"], *entry["pending_refs"]]))
            dated = {d.isoformat() for d in c.candidate_dates}
            same_day = [it["id"] for it in items if it["added"] in dated]
            candidates = list(dict.fromkeys([*entry["photo_candidates"], *same_day]))
            taken = {n.meta.slug for n in notes.load_notes(cfg)[0]} | _staged_slugs(cfg)
            title = title_from(body)
            warnings = list(c.warnings)
            tags = list(c.tags)
            out = None
            if editor is not None and c.level > 0:
                out = editor.edit(body, c.level, vocabulary=vocabulary, examples=examples, private=c.private)
                warnings += out.warnings
                if out.accepted:
                    title, body = out.title, out.body
                    for t in out.tags_suggested:
                        slug = notes.slugify(t)
                        if slug and slug not in tags:
                            tags.append(slug)
                            if slug not in vocabulary:
                                warnings.append(f"etiqueta nueva sugerida: {slug}")
                elif out.issues and out.issues[0].startswith("agente no disponible"):
                    warnings.append(f"{out.issues[0]}: se usa el nivel 0")
                elif out.issues:
                    warnings.append("propuesta del agente descartada: se usa el nivel 0 (ver agent_issues)")
            applied = c.level if out is not None and out.accepted else 0
            if len(tags) > 5:
                warnings.append(f"only the first 5 tags kept: {', '.join(tags[5:])} dropped")
            meta = notes.NoteMeta(
                id=nid,
                slug=notes.unique_slug(notes.slugify(title), taken),
                date=captured,
                title=title,
                tags=tags[:5],
                status="draft",
                refs=refs,
                private=c.private,
                source=entry["capture_id"],
                agent=notes.AgentMeta(model=backend.model, prompt=editor.prompt, level=applied)
                if applied
                else None,
            )
            note = notes.Note(meta, body)
            kinds = sorted(notes.sensitive.scan(f"{title}\n{body}"))
            warnings += [f"sensitive: {k}" for k in kinds]
            warnings += [f"pending image (run make add): {r}" for r in entry["pending_refs"]]
            if candidates:
                warnings.append(f"candidate refs to confirm: {', '.join(candidates)}")
            if c.level > 0 and editor is None:
                warnings.append(f"level {c.level} requested; level 0 applied ({res.agent_off})")
            report = {
                "capture_id": entry["capture_id"],
                "level_requested": c.level,
                "level_applied": applied,
                "backend": backend.name if applied else None,
                "model": backend.model if applied else None,
                "prompt": editor.prompt if applied else None,
                "agent_tried": backend.name if out is not None else None,
                "agent_issues": out.issues if out is not None else [],
                "agent_cached": out.cached if out is not None else False,
                "agent_elapsed": out.elapsed if out is not None else None,
                "tags_suggested": out.tags_suggested if out is not None else [],
                "sensitive_hint": out.sensitive_hint if out is not None else False,
                "changes": out.changes if applied else ["normalización determinista (nivel 0)"],
                "doubts": out.doubts if applied else [],
                "candidates": candidates,
                "pending_refs": entry["pending_refs"],
                "sensitive": kinds,
                "warnings": warnings,
            }
            dest = _proposals_dir(cfg) / nid
            proposal = notes.dump(note)
            atomic_write_bytes(dest / "raw.md", raw.encode("utf-8"))
            atomic_write_bytes(dest / "proposal.md", proposal.encode("utf-8"))
            atomic_write_bytes(dest / "diff.patch", _diff(raw, proposal).encode("utf-8"))
            atomic_write_bytes(
                dest / "report.json",
                (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
            )
            res.proposed.append(nid)
    return res


# --- review / accept / reject --------------------------------------------------------------


def review(cfg: Config) -> list[dict[str, Any]]:
    rows = []
    root = _proposals_dir(cfg)
    for d in (
        sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("_"))
        if root.is_dir()
        else []
    ):
        rep = (
            json.loads((d / "report.json").read_text(encoding="utf-8"))
            if (d / "report.json").is_file()
            else {}
        )
        try:
            title = notes.load_note_text((d / "proposal.md").read_text(encoding="utf-8")).meta.title
        except (OSError, notes.NoteError) as exc:
            title = f"(invalid proposal: {exc})"
        rows.append(
            {
                "id": d.name,
                "title": title,
                "source": rep.get("capture_id"),
                "target": rep.get("target"),
                "warnings": rep.get("warnings", []),
            }
        )
    return rows


def _proposal(cfg: Config, nid: str) -> Path:
    d = _proposals_dir(cfg) / nid
    if not (d / "proposal.md").is_file():
        raise notes.NoteError(f"no proposal {nid} in staging/notes/")
    return d


def accept(cfg: Config, nid: str) -> notes.Note:
    """Proposal → ``notes/<id>.md``, always as ``draft`` whatever the proposal says (edits: see below)."""
    if nid.startswith("e-"):
        return _accept_edit(cfg, nid)
    d = _proposal(cfg, nid)
    if (cfg.notes / f"{nid}.md").exists():
        raise notes.NoteError(f"notes/{nid}.md already exists")
    note = notes.load_note_text((d / "proposal.md").read_text(encoding="utf-8"))
    if note.meta.id != nid:
        raise notes.NoteError(f"proposal id {note.meta.id} does not match {nid}")
    meta = note.meta.model_copy(update={"status": "draft", "published": None})
    with write_scope(cfg.notes, cfg.staging):
        path = notes.save_note(cfg, notes.Note(meta, note.body))
        shutil.rmtree(guard(d))
    return notes.Note(meta, note.body, path)


def _accept_edit(cfg: Config, eid: str) -> notes.Note:
    """Apply an edit: as is if the note is unchanged since the capture, else ``git merge-file``.

    A conflict leaves the note untouched, writes ``conflict.md`` next to the proposal and raises.
    """
    d = _proposal(cfg, eid)
    rep = json.loads((d / "report.json").read_text(encoding="utf-8"))
    if not rep.get("applicable"):
        raise notes.NoteError(f"{eid} is not applicable (see report.json): reject it")
    path = cfg.notes / f"{rep['target']}.md"
    if not path.is_file():
        raise notes.NoteError(f"notes/{rep['target']}.md no longer exists")
    current = path.read_bytes()
    with write_scope(cfg.notes, cfg.staging):
        if hashlib.sha256(current).hexdigest() == rep["base_sha256"]:
            merged, how = (d / "proposal.md").read_bytes(), "base unchanged"
        else:
            labels = ["-L", "nota actual", "-L", "base", "-L", "propuesta"]
            r = subprocess.run(
                ["git", "merge-file", "-p", *labels, str(path), str(d / "base.md"), str(d / "proposal.md")],
                capture_output=True,
                check=False,
            )
            if not 0 <= r.returncode <= 127:
                raise notes.NoteError(f"git merge-file failed: {r.stderr.decode(errors='replace').strip()}")
            if r.returncode:
                atomic_write_bytes(d / "conflict.md", r.stdout)
                _write_report(d, {**rep, "conflict": True})
                raise notes.NoteError(
                    f"{eid}: notes/{rep['target']}.md changed since the capture and the edit conflicts "
                    f"(staging/notes/{eid}/conflict.md): edit the note by hand or reject"
                )
            merged, how = r.stdout, "three-way"
        note = notes.load_note_text(merged.decode("utf-8"))
        old = notes.load_note_text(current.decode("utf-8"))
        if note.meta.id != old.meta.id or note.meta.slug != old.meta.slug:
            raise notes.NoteError(f"{eid}: the merge would change the note id or slug")
        saved = notes.save_note(cfg, note)
        _write_report(d, {**rep, "merged": how})
        dest = _proposals_dir(cfg) / "_applied" / eid
        if dest.exists():
            shutil.rmtree(guard(dest))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(guard(d), guard(dest))
    return notes.Note(note.meta, note.body, saved)


def reject(cfg: Config, nid: str) -> Path:
    d = _proposal(cfg, nid)
    dest = _proposals_dir(cfg) / "_rejected" / nid
    with write_scope(cfg.staging):
        if dest.exists():
            shutil.rmtree(guard(dest))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(guard(d), guard(dest))
    return dest
