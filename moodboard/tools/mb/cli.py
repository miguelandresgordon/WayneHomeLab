"""Single entry point: ``python tools/moodboard.py <command>``."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

from mb import __version__, agent, build, capture, checks, images, notes, syncthing
from mb.config import Config


def _cmd_build(args: argparse.Namespace, cfg: Config) -> int:
    try:
        changed = build.run(cfg, preview=args.preview)
    except build.BuildError as exc:
        for line in str(exc).splitlines():
            print(f"ERROR {line}", file=sys.stderr)
        print("build: blocked, nothing published")
        return 1
    if args.preview:
        print(f"build: {changed} file(s) updated in {cfg.preview} (published + ready; 127.0.0.1:8081)")
        return 0
    print(f"build: {changed} file(s) updated in {cfg.public}")
    return _cmd_check(args, cfg)


def _cmd_check(args: argparse.Namespace, cfg: Config) -> int:
    rep = checks.report(cfg)
    for w in rep.warnings:
        print(f"WARN {w}")
    for e in rep.errors:
        print(f"ERROR {e}", file=sys.stderr)
    print(f"check: {'OK' if not rep.errors else f'{len(rep.errors)} error(s)'}")
    return 1 if rep.errors else 0


def _cmd_notes_new(args: argparse.Namespace, cfg: Config) -> int:
    tags = [t.strip() for t in (args.tags or "").split(",") if t.strip()]
    note = notes.new_note(cfg, args.title, tags=tags)
    print(f"created notes/{note.meta.id}.md (slug {note.meta.slug}, draft)")
    return 0


def _cmd_notes_publish(args: argparse.Namespace, cfg: Config) -> int:
    try:
        note = notes.publish(cfg, args.id)
    except notes.NoteError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    print(f"published {note.meta.id} → /notes/{note.meta.slug}/ (run make build)")
    return 0


def _cmd_notes_unpublish(args: argparse.Namespace, cfg: Config) -> int:
    try:
        note = notes.unpublish(cfg, args.id)
    except notes.NoteError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    print(f"unpublished {note.meta.id} (draft; run make build)")
    return 0


def _report(res: images.AddResult) -> None:
    for image_id in res.added:
        print(f"added {image_id}")
    for name in res.duplicates:
        print(f"WARN exact duplicate rejected → trash/duplicates/: {name}")
    for new, old, dist in res.near_duplicates:
        print(
            f"WARN near duplicate: {new} looks like {old} (distance {dist}); remove with make remove ID={new}"
        )
    for name in res.skipped:
        print(f"WARN unsupported file left in inbox/: {name}")
    for name, why in res.failed:
        print(f"ERROR could not process {name}: {why}", file=sys.stderr)


def _cmd_add(args: argparse.Namespace, cfg: Config) -> int:
    res = images.add(cfg)
    _report(res)
    print(f"add: {len(res.added)} added, {len(res.duplicates)} duplicate(s), {len(res.failed)} failed")
    return 1 if res.failed else 0


def _cmd_rebuild(args: argparse.Namespace, cfg: Config) -> int:
    print(f"rebuild: {images.rebuild(cfg)} image(s)")
    return 0


def _cmd_remove(args: argparse.Namespace, cfg: Config) -> int:
    try:
        victim = images.remove(cfg, args.id, force=args.force)
    except KeyError:
        print(f"ERROR unknown id {args.id}", file=sys.stderr)
        return 1
    except images.ReferencedError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    print(f"removed {victim['id']} (original moved to trash/)")
    return 0


def _watch(cfg: Config, do_images: bool, do_capture: bool, interval: float = 2.0) -> int:
    """Polling loop (cheap, and robust to Syncthing's temp-file dance): images and/or captures."""
    settle = float(cfg.images["watch_settle_seconds"])
    print(f"watch: {'inbox/ ' if do_images else ''}{'capture/inbox/' if do_capture else ''} (Ctrl+C to stop)")
    try:
        while True:
            if do_capture:
                ing = capture.ingest(cfg)
                for cid in ing.ingested:
                    print(f"ingested {cid}")
                for nid in capture.process(cfg).proposed:
                    print(f"proposal staging/notes/{nid}/ (make notes-review ID={nid})")
            if do_images and cfg.inbox.is_dir():
                ready = images.ready_files(cfg.inbox, settle)
                if ready:
                    _report(images.add(cfg, files=ready))
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


def _cmd_watch(args: argparse.Namespace, cfg: Config) -> int:
    return _watch(cfg, do_images=True, do_capture=args.command == "watch")


def _cmd_ingest(args: argparse.Namespace, cfg: Config) -> int:
    res = capture.ingest(cfg)
    for cid in res.ingested:
        print(f"ingested {cid}")
    for key in res.duplicates:
        print(f"WARN duplicate capture discarded: {key}")
    print(f"ingest: {len(res.ingested)} ingested, {len(res.duplicates)} duplicate(s)")
    return 0


def _cmd_process(args: argparse.Namespace, cfg: Config) -> int:
    try:
        backend, why = agent.backend_from_config(cfg, args.backend)
        res = capture.process(cfg, backend=backend, level=args.level)
    except agent.AgentError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    if backend is None:
        print(f"agent: {why} → level 0")
    for nid in res.proposed:
        print(f"proposal staging/notes/{nid}/")
    for msg in res.skipped:
        print(f"WARN skipped {msg}")
    print(f"process: {len(res.proposed)} proposal(s)")
    return 0


def _cmd_review(args: argparse.Namespace, cfg: Config) -> int:
    if args.id:
        d = cfg.staging / "notes" / args.id
        if not (d / "proposal.md").is_file():
            print(f"ERROR no proposal {args.id}", file=sys.stderr)
            return 1
        if shutil.which("code") and sys.stdout.isatty():
            subprocess.run(["code", "--diff", str(d / "raw.md"), str(d / "proposal.md")], check=False)
        else:
            print((d / "diff.patch").read_text(encoding="utf-8"))
        return 0
    rows = capture.review(cfg)
    for r in rows:
        print(f"{r['id']}  {r['title']}  ({r['source']})")
        for w in r["warnings"]:
            print(f"    · {w}")
    print(f"review: {len(rows)} proposal(s) pending")
    return 0


def _cmd_accept(args: argparse.Namespace, cfg: Config) -> int:
    try:
        note = capture.accept(cfg, args.id)
    except notes.NoteError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    print(f"accepted → notes/{note.meta.id}.md (draft)")
    return 0


def _cmd_reject(args: argparse.Namespace, cfg: Config) -> int:
    try:
        dest = capture.reject(cfg, args.id)
    except notes.NoteError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    print(f"rejected → {dest.relative_to(cfg.home)}")
    return 0


def _cmd_syncthing(args: argparse.Namespace, cfg: Config) -> int:
    folder = (cfg.capture / "inbox").resolve()
    try:
        api = syncthing.HttpAPI(*syncthing.local_gui(Path(args.config)))
        p = syncthing.plan(api, folder, args.phone_id, args.lan_ip, force_pin=args.force_pin)
    except (syncthing.SetupError, OSError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    for w in p.warnings:
        print(f"WARN {w}")
    for a in p.actions:
        print(f"{'APPLY' if args.apply else 'PLAN '} {a.kind} {a.method} {a.path}")
    if not p.actions:
        print("syncthing: nothing to do")
    elif args.apply:
        folder.mkdir(parents=True, exist_ok=True)
        syncthing.apply(api, p)
        print("syncthing: applied")
    else:
        print("syncthing: dry run (add --apply)")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="moodboard", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    bd = sub.add_parser("build", help="publish site/ and the manifest into public/, then check")
    bd.add_argument("--preview", action="store_true", help="preview/ with ready notes too (127.0.0.1:8081)")
    bd.set_defaults(func=_cmd_build)
    sub.add_parser("check", help="validate data/, originals/ and public/").set_defaults(func=_cmd_check)

    img = sub.add_parser("images", help="DDR-001 image pipeline").add_subparsers(
        dest="images_cmd", required=True
    )
    img.add_parser("add", help="process inbox/ and publish").set_defaults(func=_cmd_add)
    img.add_parser("rebuild", help="regenerate derivatives + manifest from originals/").set_defaults(
        func=_cmd_rebuild
    )
    rm = img.add_parser("remove", help="retire an image (original → trash/)")
    rm.add_argument("id")
    rm.add_argument("--force", action="store_true", help="remove even if notes reference it")
    rm.set_defaults(func=_cmd_remove)
    img.add_parser("watch", help="add new files as they settle in inbox/").set_defaults(func=_cmd_watch)
    sub.add_parser("watch", help="images inbox/ + capture/inbox/ (ingest + process)").set_defaults(
        func=_cmd_watch
    )

    nt = sub.add_parser("notes", help="DDR-002 notebook").add_subparsers(dest="notes_cmd", required=True)
    new = nt.add_parser("new", help="create a hand-written draft in notes/")
    new.add_argument("--title", required=True)
    new.add_argument("--tags", help="comma separated")
    new.set_defaults(func=_cmd_notes_new)
    nt.add_parser("ingest", help="capture/inbox/ → archive + ledger").set_defaults(func=_cmd_ingest)
    pr = nt.add_parser("process", help="archived captures → proposals in staging/ (agent + guards)")
    pr.add_argument("--level", type=int, choices=(0, 1, 2), help="default level for captures without nivel")
    pr.add_argument(
        "--backend", choices=("ollama", "none", "api"), help="api: remote, this run only, never for private"
    )
    pr.set_defaults(func=_cmd_process)
    rv = nt.add_parser("review", help="list proposals, or diff one")
    rv.add_argument("id", nargs="?")
    rv.set_defaults(func=_cmd_review)
    for name, func, help_ in (
        ("publish", _cmd_notes_publish, "ready → published (validates first)"),
        ("unpublish", _cmd_notes_unpublish, "published → draft"),
        ("accept", _cmd_accept, "proposal → notes/<id>.md as draft"),
        ("reject", _cmd_reject, "proposal → staging/notes/_rejected/"),
    ):
        sp = nt.add_parser(name, help=help_)
        sp.add_argument("id")
        sp.set_defaults(func=func)
    st = sub.add_parser("syncthing-setup", help="create the capture folder in the local Syncthing (dry run)")
    st.add_argument("--phone-id", required=True)
    st.add_argument("--lan-ip", required=True, help="phone's reserved LAN IP")
    st.add_argument("--config", default=str(syncthing.DEFAULT_CONFIG))
    st.add_argument("--force-pin", action="store_true")
    st.add_argument("--apply", action="store_true")
    st.set_defaults(func=_cmd_syncthing)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    return args.func(args, Config.load())


if __name__ == "__main__":
    sys.exit(main())
