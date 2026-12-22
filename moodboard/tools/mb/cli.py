"""Single entry point: ``python tools/moodboard.py <command>``."""

from __future__ import annotations

import argparse
import sys
import time

from mb import __version__, build, checks, images, notes
from mb.config import Config


def _cmd_build(args: argparse.Namespace, cfg: Config) -> int:
    try:
        changed = build.run(cfg)
    except build.BuildError as exc:
        for line in str(exc).splitlines():
            print(f"ERROR {line}", file=sys.stderr)
        print("build: blocked, nothing published")
        return 1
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


def _cmd_watch(args: argparse.Namespace, cfg: Config) -> int:
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    settle = float(cfg.images["watch_settle_seconds"])
    dirty = {"inbox": True}

    class Handler(FileSystemEventHandler):
        def on_any_event(self, event) -> None:  # noqa: ANN001 - watchdog API
            dirty["inbox"] = True

    cfg.inbox.mkdir(parents=True, exist_ok=True)
    observer = Observer()
    observer.schedule(Handler(), str(cfg.inbox), recursive=False)
    observer.start()
    print(f"watch: {cfg.inbox} (Ctrl+C to stop)")
    try:
        while True:
            time.sleep(1)
            if not dirty["inbox"]:
                continue
            pending = images.candidates(cfg.inbox)
            ready = images.ready_files(cfg.inbox, settle)
            dirty["inbox"] = len(ready) < len(pending)  # keep polling until the rest settles
            if ready:
                _report(images.add(cfg, files=ready))
    except KeyboardInterrupt:
        pass
    finally:
        observer.stop()
        observer.join()
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="moodboard", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("build", help="publish site/ and the manifest into public/, then check").set_defaults(
        func=_cmd_build
    )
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

    nt = sub.add_parser("notes", help="DDR-002 notebook").add_subparsers(dest="notes_cmd", required=True)
    new = nt.add_parser("new", help="create a hand-written draft in notes/")
    new.add_argument("--title", required=True)
    new.add_argument("--tags", help="comma separated")
    new.set_defaults(func=_cmd_notes_new)
    for name, func, help_ in (
        ("publish", _cmd_notes_publish, "ready → published (validates first)"),
        ("unpublish", _cmd_notes_unpublish, "published → draft"),
    ):
        sp = nt.add_parser(name, help=help_)
        sp.add_argument("id")
        sp.set_defaults(func=func)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    return args.func(args, Config.load())


if __name__ == "__main__":
    sys.exit(main())
