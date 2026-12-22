"""DDR-002 F5 — mobile capture without agent: parse, ingest, level-0 process, review/accept/reject."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

import pytest

from mb import capture, checks, images, notes
from mb.cli import main
from mb.config import Config
from mb.fsutil import WriteScopeError, atomic_write_bytes, write_scope

from .conftest import make_photo

D = dt.date(2026, 12, 15)
OLD = time.time() - 120


def cap(cfg: Config, name: str, text: str, *, age: float = 120) -> Path:
    inbox = cfg.capture / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    p = inbox / name
    p.write_text(text, encoding="utf-8")
    t = time.time() - age
    os.utime(p, (t, t))
    return p


def staged(cfg: Config) -> list[Path]:
    root = cfg.staging / "notes"
    return (
        sorted(d for d in root.iterdir() if d.is_dir() and not d.name.startswith("_"))
        if root.is_dir()
        else []
    )


# --- parsing + level 0 ---------------------------------------------------------------------


def test_parse_extracts_tags_refs_dates_and_options() -> None:
    raw = (
        "---\nnivel: 2\nprivate: true\n---\n"
        "luz de invierno en el salon, entra casi horizontal a las 9 como en @a1b2c3d4 #luz #interiores\n"
        "y lo mismo que @hoy y @2026-12-14\n"
    )
    c = capture.parse_capture(raw, captured=D)
    assert c.level == 2 and c.private is True and c.edit is None
    assert c.tags == ["luz", "interiores"]
    assert c.refs == ["a1b2c3d4"]
    assert c.candidate_dates == [D, dt.date(2026, 12, 14)]
    assert "⟦1⟧" in c.text and "@a1b2c3d4" not in c.text
    assert "#luz" not in c.text and "@hoy" not in c.text
    assert "a las 9" in c.text


def test_parse_defaults_without_front_matter() -> None:
    c = capture.parse_capture("hola\n", captured=D)
    assert (c.level, c.private, c.edit, c.tags, c.refs) == (1, False, None, [], [])


def test_level0_normalises_whitespace_quotes_and_capitals() -> None:
    raw = 'luz   de invierno ,  "como siempre"  \r\n\r\n\r\n\r\notra  idea\n'
    out = capture.normalize(raw)
    assert out == "Luz de invierno, «como siempre»\n\nOtra idea\n"
    assert capture.normalize(out) == out


def test_title_is_the_first_phrase() -> None:
    assert (
        capture.title_from("Luz de invierno, entra casi horizontal a las nueve. Y más.") == "Luz de invierno"
    )
    long = "una frase muy larga sin puntuación que sigue y sigue durante muchas palabras más de la cuenta"
    assert len(capture.title_from(long)) <= 60 and capture.title_from(long).startswith("Una frase")


# --- ingest --------------------------------------------------------------------------------


def test_ingest_archives_settled_group_and_writes_ledger(cfg: Config) -> None:
    cap(cfg, "20261215T081204-k3p9.md", "luz de invierno #luz\n")
    res = capture.ingest(cfg)
    assert res.ingested == ["c-20261215T081204-k3p9"]
    assert (cfg.capture / "archive" / "2026" / "12" / "20261215T081204-k3p9.md").is_file()
    assert not list((cfg.capture / "inbox").iterdir()), "deleting is the ack to the phone"
    (line,) = (cfg.capture / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    rec = json.loads(line)
    assert rec["capture_id"] == "c-20261215T081204-k3p9" and len(rec["sha256"]) == 64
    assert rec["files"] == ["archive/2026/12/20261215T081204-k3p9.md"]


def test_ingest_ignores_partial_and_temporary_files(cfg: Config) -> None:
    cap(cfg, "20261215T090000-aaaa.md", "recién llegada\n", age=1)
    cap(cfg, ".20261215T090100-bbbb.md", "oculta\n")
    cap(cfg, "20261215T090200-cccc.md.tmp", "temp\n")
    cap(cfg, ".syncthing.20261215T090300-dddd.md.tmp", "syncthing\n")
    cap(cfg, "~syncthing~20261215T090400-eeee.md.tmp", "syncthing win\n")
    assert capture.ingest(cfg).ingested == []
    assert len(list((cfg.capture / "inbox").iterdir())) == 5


def test_group_waits_for_its_slowest_file(cfg: Config) -> None:
    cap(cfg, "20261215T091000-ffff.md", "con foto\n")
    make_photo(cfg.capture / "inbox" / "20261215T091000-ffff-1.jpg", 64, 48)  # mtime = now
    assert capture.ingest(cfg).ingested == []


def test_duplicate_capture_is_discarded(cfg: Config) -> None:
    cap(cfg, "20261215T081204-k3p9.md", "misma idea\n")
    capture.ingest(cfg)
    cap(cfg, "20261215T081204-k3p9.md", "misma idea\n")
    cap(cfg, "20261215T100000-zzzz.md", "misma idea\n")
    res = capture.ingest(cfg)
    assert res.ingested == [] and len(res.duplicates) == 2
    assert len((cfg.capture / "ledger.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    assert not list((cfg.capture / "inbox").iterdir())


def test_sync_conflict_file_becomes_a_new_capture(cfg: Config) -> None:
    cap(cfg, "20261215T081204-k3p9.sync-conflict-20261215-090000-ABCDEFG.md", "versión en conflicto\n")
    assert len(capture.ingest(cfg).ingested) == 1


def test_attached_photos_resolve_to_refs(cfg: Config) -> None:
    make_photo(cfg.inbox / "known.jpg", 800, 600, seed=1)
    known_bytes = (cfg.inbox / "known.jpg").read_bytes()
    make_photo(cfg.inbox / "similar.jpg", 800, 600, seed=2, quality=95)
    assert len(images.add(cfg, today=D).added) == 2
    items = json.loads((cfg.data / "items.json").read_text(encoding="utf-8"))
    known_id = next(it["id"] for it in items if it["sha256"] == hashlib.sha256(known_bytes).hexdigest())
    similar_id = next(it["id"] for it in items if it["id"] != known_id)
    cap(cfg, "20261215T120000-pppp.md", "tres fotos\n")
    inbox = cfg.capture / "inbox"
    (inbox / "20261215T120000-pppp-1.jpg").write_bytes(known_bytes)
    make_photo(inbox / "20261215T120000-pppp-2.jpg", 800, 600, seed=2, quality=60)  # re-encoded: pHash only
    make_photo(inbox / "20261215T120000-pppp-3.heic", 640, 480, seed=99)  # brand new
    for p in inbox.iterdir():
        os.utime(p, (OLD, OLD))
    res = capture.ingest(cfg)
    (entry,) = res.entries
    assert entry["photo_refs"] == [known_id]
    assert entry["photo_candidates"] == [similar_id]
    new_sha = images.sha256_file(cfg.inbox / "20261215T120000-pppp-3.heic")
    assert entry["pending_refs"] == [new_sha[:8]], "linked to the id it will get at the next make add"
    assert [p.name for p in cfg.inbox.iterdir() if p.name != ".gitkeep"] == ["20261215T120000-pppp-3.heic"]


def test_photo_only_capture_feeds_the_moodboard_inbox(cfg: Config) -> None:
    inbox = cfg.capture / "inbox"
    inbox.mkdir(parents=True)
    make_photo(inbox / "20261215T130000-qqqq-1.jpg", 320, 240, seed=7)
    os.utime(inbox / "20261215T130000-qqqq-1.jpg", (OLD, OLD))
    res = capture.ingest(cfg)
    assert res.entries[0]["kind"] == "photos"
    assert (cfg.inbox / "20261215T130000-qqqq-1.jpg").is_file()
    capture.process(cfg, today=D)
    assert staged(cfg) == []


# --- process (level 0) --------------------------------------------------------------------


def test_process_stages_a_level0_proposal(cfg: Config) -> None:
    cap(
        cfg,
        "20261215T081204-k3p9.md",
        "---\nprivate: true\n---\nluz  de invierno, entra a las 9 #luz #interiores\n",
    )
    capture.ingest(cfg)
    res = capture.process(cfg, today=D)
    (d,) = staged(cfg)
    assert res.proposed == [d.name]
    assert (d / "raw.md").read_text(encoding="utf-8").endswith("#luz #interiores\n")
    note = notes.load_note_text((d / "proposal.md").read_text(encoding="utf-8"))
    assert note.meta.id == d.name and note.meta.status == "draft"
    assert note.meta.source == "c-20261215T081204-k3p9" and note.meta.private is True
    assert note.meta.tags == ["luz", "interiores"] and note.meta.date == D
    assert note.body == "Luz de invierno, entra a las 9\n"
    rep = json.loads((d / "report.json").read_text(encoding="utf-8"))
    assert rep["level_requested"] == 1 and rep["level_applied"] == 0
    assert "diff" not in rep and (d / "diff.patch").read_text(encoding="utf-8").startswith("---")


def test_process_note_id_hashes_the_normalised_capture(cfg: Config) -> None:
    cap(cfg, "20261215T081204-k3p9.md", "idea\n")
    capture.ingest(cfg)
    capture.process(cfg, today=D)
    (d,) = staged(cfg)
    assert d.name == capture.note_id_for("idea\n", set())


def test_process_is_idempotent_and_respects_accept_and_reject(cfg: Config) -> None:
    cap(cfg, "20261215T081204-aaaa.md", "primera idea\n")
    cap(cfg, "20261215T081205-bbbb.md", "segunda idea\n")
    capture.ingest(cfg)
    capture.process(cfg, today=D)
    assert capture.process(cfg, today=D).proposed == []
    first, second = staged(cfg)
    capture.accept(cfg, first.name)
    capture.reject(cfg, second.name)
    assert capture.process(cfg, today=D).proposed == []
    assert staged(cfg) == []


def test_process_slug_is_unique_against_notes_and_staging(cfg: Config) -> None:
    for i, name in enumerate(("20261215T081204-aaaa.md", "20261215T081205-bbbb.md")):
        cap(cfg, name, f"luz de invierno {'.' * (i + 1)}\n")
    capture.ingest(cfg)
    capture.process(cfg, today=D)
    slugs = sorted(notes.load_note_text((d / "proposal.md").read_text()).meta.slug for d in staged(cfg))
    assert slugs == ["luz-de-invierno", "luz-de-invierno-2"]


def test_write_scope_blocks_writes_outside_allowed_roots(cfg: Config) -> None:
    with write_scope(cfg.staging):
        atomic_write_bytes(cfg.staging / "ok.txt", b"ok")
        with pytest.raises(WriteScopeError):
            atomic_write_bytes(cfg.notes / "n-00000000.md", b"nope")
    assert not (cfg.notes / "n-00000000.md").exists()


# --- review / accept / reject -----------------------------------------------------------


def _one_proposal(cfg: Config) -> Path:
    cap(cfg, "20261215T081204-k3p9.md", "llámame al 612345678 para lo de la luz\n")
    capture.ingest(cfg)
    capture.process(cfg, today=D)
    return staged(cfg)[0]


def test_accept_forces_draft_and_refuses_to_overwrite(cfg: Config) -> None:
    d = _one_proposal(cfg)
    text = (d / "proposal.md").read_text(encoding="utf-8").replace("status: draft", "status: published")
    (d / "proposal.md").write_text(text, encoding="utf-8")
    nid = d.name
    note = capture.accept(cfg, nid)
    assert note.meta.status == "draft" and (cfg.notes / f"{nid}.md").is_file()
    assert not d.exists()
    assert (cfg.capture / "archive" / "2026" / "12" / "20261215T081204-k3p9.md").is_file()


def test_accept_refuses_existing_note(cfg: Config) -> None:
    d = _one_proposal(cfg)
    copy = cfg.staging / "notes" / "copy"
    shutil.copytree(d, copy)
    capture.accept(cfg, d.name)
    shutil.move(copy, d)
    with pytest.raises(notes.NoteError, match="exists"):
        capture.accept(cfg, d.name)


def test_reject_archives_the_proposal(cfg: Config) -> None:
    d = _one_proposal(cfg)
    capture.reject(cfg, d.name)
    assert (cfg.staging / "notes" / "_rejected" / d.name / "proposal.md").is_file()


def test_review_lists_proposals_with_warnings(cfg: Config) -> None:
    d = _one_proposal(cfg)
    (row,) = capture.review(cfg)
    assert row["id"] == d.name and "sensitive: phone" in row["warnings"]


def test_check_warns_about_sync_conflicts(cfg: Config) -> None:
    cap(cfg, "x.sync-conflict-20261215-090000-ABCDEFG.md", "conflicto\n", age=1)
    assert any("sync-conflict" in w for w in checks.report(cfg).warnings)


def test_cli_capture_flow(home: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("MOODBOARD_HOME", str(home))
    cfg = Config.load()
    cap(cfg, "20261215T081204-k3p9.md", "una idea #idea\n")
    assert main(["notes", "ingest"]) == 0
    assert main(["notes", "process"]) == 0
    nid = staged(cfg)[0].name
    assert main(["notes", "review"]) == 0
    assert nid in capsys.readouterr().out
    assert main(["notes", "accept", nid]) == 0
    assert main(["notes", "accept", nid]) == 1
    assert (home / "notes" / f"{nid}.md").is_file()
