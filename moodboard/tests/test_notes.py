"""DDR-002 F4 — static notebook: schema, state machine, build of /notes/, extended check."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from mb import build, checks, images, notes, sensitive
from mb.cli import main
from mb.config import Config

from .conftest import make_photo

D = dt.date(2026, 12, 15)


def write_note(cfg: Config, nid: str = "n-3f9a1c07", body: str = "Texto de la nota.\n", **meta) -> Path:
    fm = {
        "id": nid,
        "slug": "luz-de-invierno",
        "date": "2026-12-15",
        "title": "Luz de invierno",
        "tags": ["luz", "interiores"],
        "status": "draft",
        "refs": [],
        "published": None,
        **meta,
    }
    lines = ["---"]
    for k, v in fm.items():
        lines.append(f"{k}: {json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v}")
    lines += ["---", "", body]
    cfg.notes.mkdir(parents=True, exist_ok=True)
    p = cfg.notes / f"{nid}.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def one_image(cfg: Config) -> str:
    make_photo(cfg.inbox / "a.jpg", 1200, 900)
    return images.add(cfg, today=D).added[0]


def published(cfg: Config, **kw) -> Path:
    kw.setdefault("status", "published")
    kw.setdefault("published", "2026-12-15")
    return write_note(cfg, **kw)


def notes_html(cfg: Config) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted((cfg.public / "notes").rglob("*.html")))


# --- schema -----------------------------------------------------------------------------


def test_schema_is_strict() -> None:
    base = dict(id="n-3f9a1c07", slug="a-b", date=D, title="T")
    assert notes.NoteMeta(**base).status == "draft"
    with pytest.raises(ValidationError):
        notes.NoteMeta(**base, colour="red")  # extra="forbid"
    with pytest.raises(ValidationError):
        notes.NoteMeta(**{**base, "id": "3f9a1c07"})
    with pytest.raises(ValidationError):
        notes.NoteMeta(**{**base, "slug": "Luz de invierno"})
    with pytest.raises(ValidationError):
        notes.NoteMeta(**base, status="public")
    with pytest.raises(ValidationError):
        notes.NoteMeta(**base, tags=["a", "b", "c", "d", "e", "f"])
    m = notes.NoteMeta(**base, private=True, allow=["email"], refs=["a1b2c3d4", "a1b2c3d4ff"])
    assert m.private and m.allow == ["email"]


def test_public_fields_whitelist() -> None:
    assert {"slug", "date", "title", "tags", "refs"} == notes.PUBLIC_FIELDS


def test_load_roundtrip_is_byte_stable(cfg: Config) -> None:
    p = write_note(cfg, agent={"model": "m", "prompt": "notes-editor.v1", "level": 1}, source="c-x")
    note = notes.load_note(p)
    notes.save_note(cfg, note)
    first = p.read_bytes()
    notes.save_note(cfg, notes.load_note(p))
    assert p.read_bytes() == first
    assert notes.load_note(p).body.strip() == "Texto de la nota."


def test_id_must_match_file_name(cfg: Config) -> None:
    p = write_note(cfg)
    p.rename(cfg.notes / "n-00000000.md")
    _, errors = notes.load_notes(cfg)
    assert any("n-00000000" in e for e in errors)


# --- new / publish / unpublish ------------------------------------------------------------


def test_slugify_ascii_kebab() -> None:
    assert notes.slugify("Luz de invierno en el salón — ¡ya!") == "luz-de-invierno-en-el-salon-ya"


def test_new_note_is_a_draft_with_hashed_id_and_unique_slug(cfg: Config) -> None:
    a = notes.new_note(cfg, "Luz de invierno", today=D)
    b = notes.new_note(cfg, "Luz de invierno", today=D)
    assert re.fullmatch(r"n-[0-9a-f]{8}", a.meta.id) and a.meta.id != b.meta.id
    assert a.meta.status == "draft" and a.meta.date == D
    assert (a.meta.slug, b.meta.slug) == ("luz-de-invierno", "luz-de-invierno-2")
    assert (cfg.notes / f"{a.meta.id}.md").is_file()


def test_publish_requires_ready(cfg: Config) -> None:
    write_note(cfg)
    with pytest.raises(notes.NoteError, match="ready"):
        notes.publish(cfg, "n-3f9a1c07", today=D)


def test_publish_sets_status_and_date(cfg: Config) -> None:
    write_note(cfg, status="ready")
    n = notes.publish(cfg, "n-3f9a1c07", today=D)
    assert n.meta.status == "published" and n.meta.published == D
    assert notes.load_note(cfg.notes / "n-3f9a1c07.md").meta.status == "published"


def test_publish_refuses_private_broken_refs_and_sensitive_data(cfg: Config) -> None:
    write_note(cfg, status="ready", private=True)
    with pytest.raises(notes.NoteError, match="private"):
        notes.publish(cfg, "n-3f9a1c07", today=D)
    write_note(cfg, status="ready", refs=["deadbeef"])
    with pytest.raises(notes.NoteError, match="deadbeef"):
        notes.publish(cfg, "n-3f9a1c07", today=D)
    write_note(cfg, status="ready", body="Escríbeme a ana@example.com\n")
    with pytest.raises(notes.NoteError, match="email"):
        notes.publish(cfg, "n-3f9a1c07", today=D)
    write_note(cfg, status="ready", body="Escríbeme a ana@example.com\n", allow=["email"])
    assert notes.publish(cfg, "n-3f9a1c07", today=D).meta.status == "published"


def test_unpublish_returns_to_draft(cfg: Config) -> None:
    published(cfg)
    assert notes.unpublish(cfg, "n-3f9a1c07").meta.status == "draft"


# --- sensitive scanner ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("mi correo es ana.lopez@example.com", "email"),
        ("llámame al +34 612 345 678", "phone"),
        ("llámame al 612345678", "phone"),
        ("IBAN ES91 2100 0418 4502 0005 1332", "iban"),
        ("DNI 12345678Z", "dni"),
        ("NIE X1234567L", "dni"),
        ("vive en la Calle Mayor 12, 3º", "address"),
        ("el coche 1234 BCD", "plate"),
    ],
)
def test_sensitive_scanner_detects(text: str, kind: str) -> None:
    assert kind in sensitive.scan(text)


@pytest.mark.parametrize(
    "text", ["a las 9 entra la luz", "el 2026-12-15", "3 fotos de 1600 px", "DNI 12345678A", "ref @a1b2c3d4"]
)
def test_sensitive_scanner_no_false_positives(text: str) -> None:
    assert sensitive.scan(text) == set()


# --- build ------------------------------------------------------------------------------


def test_build_publishes_only_published_notes(cfg: Config) -> None:
    published(cfg)
    write_note(cfg, nid="n-00000001", slug="borrador", title="Borrador")
    write_note(cfg, nid="n-00000002", slug="casi", title="Casi", status="ready")
    build.run(cfg)
    assert (cfg.public / "notes" / "luz-de-invierno" / "index.html").is_file()
    assert not (cfg.public / "notes" / "borrador").exists()
    assert not (cfg.public / "notes" / "casi").exists()
    idx = (cfg.public / "notes" / "index.html").read_text(encoding="utf-8")
    assert "Luz de invierno" in idx and "Borrador" not in idx and "Casi" not in idx
    assert (cfg.public / "notes" / "tags" / "luz" / "index.html").is_file()
    assert (cfg.public / "notes" / "notes.css").is_file()


def test_notes_manifest_exposes_only_public_fields(cfg: Config) -> None:
    iid = one_image(cfg)
    published(
        cfg, refs=[iid], source="c-20261215T081204-k3p9", agent={"model": "qwen", "prompt": "p", "level": 1}
    )
    build.run(cfg)
    idx = json.loads((cfg.public / "manifest" / "notes" / "index.json").read_text(encoding="utf-8"))
    assert [set(e) for e in idx] == [notes.PUBLIC_FIELDS]
    assert idx[0]["date"] == "2026-12-15"
    by_image = json.loads((cfg.public / "manifest" / "notes" / "by-image.json").read_text(encoding="utf-8"))
    assert by_image == {iid: ["luz-de-invierno"]}
    html = notes_html(cfg)
    assert "c-20261215T081204-k3p9" not in html and "qwen" not in html and "draft" not in html


def test_image_add_keeps_notes_manifest(cfg: Config) -> None:
    published(cfg)
    build.run(cfg)
    one_image(cfg)
    assert (cfg.public / "manifest" / "notes" / "index.json").is_file()


def test_markdown_is_safe(cfg: Config) -> None:
    body = "<script>alert(1)</script>\n\n[x](javascript:alert(1)) [y](https://example.org) [z](/notes/)\n"
    published(cfg, body=body)
    build.run(cfg)
    html = (cfg.public / "notes" / "luz-de-invierno" / "index.html").read_text(encoding="utf-8")
    assert "<script>alert" not in html and "&lt;script&gt;" in html
    assert 'href="javascript:' not in html
    assert re.search(r'<a href="https://example.org" rel="[^"]*noopener[^"]*"', html)
    assert '<a href="/notes/"' in html


def test_ref_markers_and_linked_images(cfg: Config) -> None:
    iid = one_image(cfg)
    published(cfg, refs=[iid], body="Entra casi horizontal, como en ⟦1⟧.\n")
    build.run(cfg)
    html = (cfg.public / "notes" / "luz-de-invierno" / "index.html").read_text(encoding="utf-8")
    assert f'href="#img-{iid}"' in html and "⟦" not in html
    fig = re.search(rf'<figure id="img-{iid}".*?</figure>', html, re.S).group(0)
    assert 'alt=""' in fig and "srcset=" in fig and 'width="' in fig and 'height="' in fig
    assert f"../../img/{iid}-960.webp" in fig and 'loading="lazy"' in fig
    assert checks.run(cfg) == []


def test_notes_pages_load_no_app_js_and_moodboard_no_notes_css(cfg: Config) -> None:
    published(cfg)
    build.run(cfg)
    assert "app.js" not in notes_html(cfg)
    assert "notes.css" not in (cfg.public / "index.html").read_text(encoding="utf-8")


def test_build_is_reproducible_and_swaps_atomically(cfg: Config) -> None:
    published(cfg)
    build.run(cfg)
    inode, first = cfg.public.stat().st_ino, build.tree_hash(cfg.public)
    assert (cfg.public / "notes").is_symlink()
    build.run(cfg)
    assert build.tree_hash(cfg.public) == first and cfg.public.stat().st_ino == inode


def test_broken_ref_in_published_note_blocks_the_build(cfg: Config) -> None:
    published(cfg)
    build.run(cfg)
    before = os.readlink(cfg.public / "notes")
    published(cfg, refs=["deadbeef"])
    with pytest.raises(build.BuildError, match="deadbeef"):
        build.run(cfg)
    assert os.readlink(cfg.public / "notes") == before


def test_broken_ref_in_draft_is_only_a_warning(cfg: Config) -> None:
    write_note(cfg, refs=["deadbeef"])
    build.run(cfg)
    rep = checks.report(cfg)
    assert rep.errors == [] and any("deadbeef" in w for w in rep.warnings)


# --- check ------------------------------------------------------------------------------


def test_check_catches_a_draft_smuggled_into_public(cfg: Config) -> None:
    published(cfg)
    write_note(cfg, nid="n-00000001", slug="borrador", title="Borrador")
    build.run(cfg)
    leak = cfg.public / "notes" / "borrador" / "index.html"
    leak.parent.mkdir()
    leak.write_text("<!doctype html><title>x</title>", encoding="utf-8")
    assert any("borrador" in e for e in checks.run(cfg))


def test_check_catches_private_field_leaks(cfg: Config) -> None:
    published(cfg, source="c-20261215T081204-k3p9")
    build.run(cfg)
    m = cfg.public / "manifest" / "notes" / "index.json"
    data = json.loads(m.read_text(encoding="utf-8"))
    data[0]["source"] = "c-20261215T081204-k3p9"
    m.write_text(json.dumps(data), encoding="utf-8")
    assert any("source" in e for e in checks.run(cfg))


def test_check_catches_sensitive_data_in_published_notes(cfg: Config) -> None:
    published(cfg, body="Llama al 612345678\n")
    assert any("phone" in e for e in checks.run(cfg))


def test_check_catches_broken_internal_links(cfg: Config) -> None:
    published(cfg, body="[otra](../no-existe/)\n")
    build.run(cfg)
    assert any("no-existe" in e for e in checks.run(cfg))


def test_check_catches_duplicate_slugs(cfg: Config) -> None:
    write_note(cfg)
    write_note(cfg, nid="n-00000001")
    assert any("slug" in e for e in checks.run(cfg))


def test_check_forbids_renaming_a_published_slug(cfg: Config) -> None:
    git = [
        "git",
        "-C",
        str(cfg.home),
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "-c",
        "commit.gpgsign=false",
    ]
    subprocess.run([*git, "init", "-q"], check=True)
    published(cfg)
    subprocess.run([*git, "add", "notes"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "n"], check=True)
    assert not [e for e in checks.run(cfg) if "slug" in e]
    published(cfg, slug="otra-cosa")
    assert any("slug" in e and "luz-de-invierno" in e for e in checks.run(cfg))


# --- images remove + CLI ---------------------------------------------------------------------


def test_images_remove_refuses_when_a_note_refs_it(cfg: Config) -> None:
    iid = one_image(cfg)
    write_note(cfg, refs=[iid])
    with pytest.raises(images.ReferencedError, match="n-3f9a1c07"):
        images.remove(cfg, iid)
    images.remove(cfg, iid, force=True)


def test_cli_notes_flow(home: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("MOODBOARD_HOME", str(home))
    assert main(["notes", "new", "--title", "Primera nota"]) == 0
    nid = re.search(r"n-[0-9a-f]{8}", capsys.readouterr().out).group(0)
    assert main(["notes", "publish", nid]) == 1  # still a draft
    p = home / "notes" / f"{nid}.md"
    p.write_text(p.read_text(encoding="utf-8").replace("status: draft", "status: ready"), encoding="utf-8")
    assert main(["notes", "publish", nid]) == 0
    assert main(["build"]) == 0
    assert (home / "public" / "notes" / "primera-nota" / "index.html").is_file()
    assert main(["notes", "unpublish", nid]) == 0
    assert main(["build"]) == 0
    assert not (home / "public" / "notes" / "primera-nota").exists()
