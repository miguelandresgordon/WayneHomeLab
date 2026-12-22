"""DDR-002 F7: `edit:` captures (base hash + three-way merge), build --preview, deep link, real hook."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from mb import build, capture, notes
from mb.cli import main
from mb.config import PROJECT_ROOT, Config

from .conftest import make_photo
from .test_agent import Fake, reply

D = dt.date(2026, 12, 15)
BODY = "Primer párrafo sobre la luz.\n\nSegundo párrafo, casi naranja.\n\nTercer párrafo de cierre.\n"


def note(cfg: Config, status: str = "draft", refs: list[str] | None = None) -> notes.Note:
    n = notes.new_note(cfg, "Luz de invierno", today=D, tags=["luz"])
    meta = n.meta.model_copy(update={"status": status, "refs": refs or []})
    notes.save_note(cfg, notes.Note(meta, BODY))
    return notes.get(cfg, meta.id)


def edit(cfg: Config, nid: str, text: str, name: str = "20261216T090000-ed01.md", level: int = 0) -> None:
    inbox = cfg.capture / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    p = inbox / name
    p.write_text(f"---\nedit: {nid}\nnivel: {level}\n---\n{text}\n", encoding="utf-8")
    os.utime(p, (p.stat().st_mtime - 120, p.stat().st_mtime - 120))
    capture.ingest(cfg)


def staged(cfg: Config) -> list[Path]:
    root = cfg.staging / "notes"
    return (
        sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("_"))
        if root.is_dir()
        else []
    )


def report(d: Path) -> dict:
    return json.loads((d / "report.json").read_text(encoding="utf-8"))


# --- instructions --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("añade al final: y el suelo de barro", ("append", "y el suelo de barro")),
        ("Añade: otra idea", ("append", "otra idea")),
        ("cambia el título a: Luz baja", ("title", "Luz baja")),
        ("cambia el titulo a Luz baja", ("title", "Luz baja")),
        ("título: Luz baja", ("title", "Luz baja")),
        ("", ("tags", "")),
        ("reescribe el segundo párrafo más corto", (None, "reescribe el segundo párrafo más corto")),
    ],
)
def test_parse_instruction(text: str, expected: tuple) -> None:
    assert capture.parse_instruction(text) == expected


# --- edit proposals ------------------------------------------------------------------------


def test_append_edit_is_staged_with_base_hash_and_remapped_refs(cfg: Config) -> None:
    n = note(cfg, refs=["ffff0000"])
    base = (cfg.notes / f"{n.meta.id}.md").read_bytes()
    edit(cfg, n.meta.id, "añade al final: y el suelo de barro como @a1b2c3d4 #barro")
    res = capture.process(cfg, today=D, backend=None)
    (d,) = staged(cfg)
    assert res.proposed == [d.name] and d.name.startswith("e-")
    rep = report(d)
    assert rep["kind"] == "edit" and rep["target"] == n.meta.id and rep["instruction"] == "append"
    assert rep["base_sha256"] == hashlib.sha256(base).hexdigest() and rep["applicable"] is True
    assert (d / "base.md").read_bytes() == base
    p = notes.load_note_text((d / "proposal.md").read_text(encoding="utf-8"))
    assert p.meta.id == n.meta.id and p.meta.slug == n.meta.slug
    assert p.body == BODY + "\nY el suelo de barro como ⟦2⟧\n"
    assert p.meta.refs == ["ffff0000", "a1b2c3d4"] and p.meta.tags == ["luz", "barro"]
    assert capture.review(cfg)[0]["target"] == n.meta.id


def test_title_edit(cfg: Config) -> None:
    n = note(cfg)
    edit(cfg, n.meta.id, "cambia el título a: Luz baja de diciembre")
    capture.process(cfg, today=D, backend=None)
    (d,) = staged(cfg)
    p = notes.load_note_text((d / "proposal.md").read_text(encoding="utf-8"))
    assert p.meta.title == "Luz baja de diciembre" and p.meta.slug == n.meta.slug and p.body == BODY


def test_accept_on_unchanged_base_applies_and_keeps_status(cfg: Config) -> None:
    n = note(cfg, status="ready")
    edit(cfg, n.meta.id, "añade al final: otra idea")
    capture.process(cfg, today=D, backend=None)
    (d,) = staged(cfg)
    applied = capture.accept(cfg, d.name)
    assert applied.body.endswith("\nOtra idea\n") and applied.meta.status == "ready"
    assert notes.get(cfg, n.meta.id).body == applied.body
    assert staged(cfg) == [] and (cfg.staging / "notes" / "_applied" / d.name).is_dir()
    assert capture.process(cfg, today=D, backend=None).proposed == []  # never re-proposed


def test_stale_base_is_merged_three_way_when_changes_do_not_overlap(cfg: Config) -> None:
    n = note(cfg)
    edit(cfg, n.meta.id, "añade al final: otra idea")
    capture.process(cfg, today=D, backend=None)
    (d,) = staged(cfg)
    path = cfg.notes / f"{n.meta.id}.md"
    path.write_text(
        path.read_text(encoding="utf-8").replace("Primer párrafo", "Primer gran párrafo"), "utf-8"
    )
    applied = capture.accept(cfg, d.name)
    assert applied.body.startswith("Primer gran párrafo") and applied.body.endswith("\nOtra idea\n")
    assert report(cfg.staging / "notes" / "_applied" / d.name)["merged"] == "three-way"


def test_stale_base_with_conflict_is_not_applied(cfg: Config) -> None:
    n = note(cfg)
    edit(cfg, n.meta.id, "añade al final: otra idea")
    capture.process(cfg, today=D, backend=None)
    (d,) = staged(cfg)
    path = cfg.notes / f"{n.meta.id}.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nPárrafo escrito en el Mac.\n", encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(notes.NoteError, match="conflict"):
        capture.accept(cfg, d.name)
    assert path.read_bytes() == before
    rep = report(d)
    assert rep["conflict"] is True and (d / "conflict.md").read_text(encoding="utf-8").count("<<<<<<<") == 1


def test_edit_of_a_missing_note_is_skipped(cfg: Config) -> None:
    edit(cfg, "n-00000000", "añade al final: x")
    res = capture.process(cfg, today=D, backend=None)
    assert res.proposed == [] and "n-00000000" in res.skipped[0]


def test_unknown_instruction_without_agent_is_staged_as_not_applicable(cfg: Config) -> None:
    n = note(cfg)
    edit(cfg, n.meta.id, "reescribe el segundo párrafo más corto")
    capture.process(cfg, today=D, backend=None)
    (d,) = staged(cfg)
    rep = report(d)
    assert rep["applicable"] is False and any("no reconocida" in w for w in rep["warnings"])
    with pytest.raises(notes.NoteError, match="not applicable"):
        capture.accept(cfg, d.name)
    capture.reject(cfg, d.name)
    assert capture.process(cfg, today=D, backend=None).proposed == []


def test_agent_edit_is_guarded_against_the_note_plus_instruction(cfg: Config) -> None:
    n = note(cfg)
    edit(cfg, n.meta.id, "cambia casi naranja por casi rosa", level=1)
    fake = Fake(reply(BODY.replace("casi naranja", "casi rosa"), title="Luz de invierno"))
    capture.process(cfg, today=D, backend=fake)
    (d,) = staged(cfg)
    payload = json.loads(fake.calls[0][1])
    assert payload["modo"] == "edición" and payload["nota"]["body"] == BODY
    assert payload["instrucción"] == "cambia casi naranja por casi rosa"
    rep = report(d)
    assert rep["applicable"] is True and rep["instruction"] == "agent" and rep["level_applied"] == 1
    assert capture.accept(cfg, d.name).body == BODY.replace("casi naranja", "casi rosa")


@pytest.mark.parametrize(
    "bad",
    [
        BODY.replace("casi naranja", "casi rosa a las 10"),  # number from nowhere
        BODY.replace("Tercer párrafo de cierre.\n", ""),  # drops a third of the note
        BODY.replace("sobre la luz", "sin luz"),  # adds a negation the instruction did not
    ],
)
def test_agent_edit_that_adds_facts_or_drops_text_is_not_applicable(cfg: Config, bad: str) -> None:
    n = note(cfg)
    edit(cfg, n.meta.id, "cambia casi naranja por casi rosa", level=1)
    capture.process(cfg, today=D, backend=Fake(reply(bad, title="Luz de invierno")))
    (d,) = staged(cfg)
    rep = report(d)
    assert rep["applicable"] is False and rep["agent_issues"]


# --- preview -------------------------------------------------------------------------------


def test_preview_includes_ready_notes_and_never_touches_public(cfg: Config) -> None:
    make_photo(cfg.inbox / "a.jpg", 1200, 900)
    from mb import images

    img = images.add(cfg, today=D).added[0]
    n = note(cfg, status="ready", refs=[img])
    build.run(cfg)
    public_hash = build.tree_hash(cfg.public)
    build.run(cfg, preview=True)
    assert build.tree_hash(cfg.public) == public_hash
    assert not (cfg.public / "notes" / n.meta.slug).exists()
    page = (cfg.preview / "notes" / n.meta.slug / "index.html").read_text(encoding="utf-8")
    assert "Luz de invierno" in page and f"img/{img}-" in page
    assert sorted(p.name for p in (cfg.preview / "img").iterdir()) == sorted(
        p.name for p in (cfg.public / "img").iterdir()
    )
    idx = json.loads((cfg.preview / "manifest" / "notes" / "index.json").read_text(encoding="utf-8"))
    assert [e["slug"] for e in idx] == [n.meta.slug]


def test_preview_cli_and_make_target(home: Path, monkeypatch) -> None:
    monkeypatch.setenv("MOODBOARD_HOME", str(home))
    assert main(["build", "--preview"]) == 0
    assert (home / "preview" / "index.html").is_file()
    mk = (PROJECT_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "preview:" in mk and "build --preview" in mk and "--profile preview" in mk


# --- deep link -----------------------------------------------------------------------------


def test_moodboard_opens_the_viewer_from_a_hash_link() -> None:
    js = (PROJECT_ROOT / "site" / "app.js").read_text(encoding="utf-8")
    assert "location.hash" in js and "hashchange" in js


def test_note_figures_link_back_to_the_moodboard() -> None:
    tpl = (PROJECT_ROOT / "templates" / "notes" / "note.html").read_text(encoding="utf-8")
    assert "#{{ f.id }}" in tpl and "ver en el moodboard" in tpl


# --- the real pre-commit hook --------------------------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    mb = root / "moodboard"
    for name in ("tools", "site", "templates", "prompts"):
        shutil.copytree(PROJECT_ROOT / name, mb / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(PROJECT_ROOT / "moodboard.toml", mb / "moodboard.toml")
    (mb / ".venv").symlink_to(Path(sys.prefix))  # the project venv (editable mb); data root = this copy
    shutil.copytree(PROJECT_ROOT.parent / ".githooks", root / ".githooks")
    git = ["git", "-C", str(root)]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "config", "core.hooksPath", ".githooks"], check=True)
    subprocess.run([*git, "config", "user.email", "t@example.invalid"], check=True)
    subprocess.run([*git, "config", "user.name", "t"], check=True)
    return root


def _commit(repo: Path, env: dict) -> subprocess.CompletedProcess:
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    return subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "-m", "notes"], capture_output=True, text=True, env=env
    )


def test_real_hook_blocks_an_invalid_note_and_accepts_a_valid_one(repo: Path, tmp_path: Path) -> None:
    env = {**os.environ, "MOODBOARD_HOME": str(tmp_path / "elsewhere")}  # the hook must ignore this
    mb = repo / "moodboard"
    cfg = Config.load(home=mb)
    n = notes.new_note(cfg, "Nota válida", today=D)
    assert _commit(repo, env).returncode == 0
    bad = cfg.notes / f"{n.meta.id}.md"
    bad.write_text(bad.read_text(encoding="utf-8").replace("status: draft", "status: publicada"), "utf-8")
    r = _commit(repo, env)
    assert r.returncode != 0 and "ERROR" in r.stdout + r.stderr
